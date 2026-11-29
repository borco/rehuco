"""Tests for what the reader may send away from `ScrapeActions`' banner, and what it writes to the log itself, where no
banner will (#709).

Kept apart from `test_scrape_actions.py`, whose fakes and fixtures it imports, so that module stays under its size
cap; its autouse fixture is imported by name so it runs here too.
"""

import logging
from typing import Final

from borco_pyside.widgets import MessageBannerSeverity
from pytestqt.qtbot import QtBot
from rehuco_agent.documents.image_downloads import ImageDownloads

from .test_image_downloads_banner import scoped_records
from .test_scrape_actions import (  # noqa: F401  # pylint: disable=unused-import
    PATH,
    URL,
    WAIT_TIMEOUT_MS,
    FakeFetcher,
    FakeRegistry,
    HoldingExecutor,
    actions,
    build_actions,
    delete_built_actions,
    drop,
    fixture_image_downloads,
    model,
    resolve,
)

OWNER_LOGGER: Final = "rehuco_agent.documents.scrape_actions"
"""The logger `ScrapeActions` writes its own records to, apart from the banner's."""

NO_SCRAPER: Final = f"No scraper matches example.com ({URL})."
"""The failure a drop no scraper matches ends with."""

# region dismissing the last failure


def test_the_last_failure_s_dismiss_clears_the_banner(qtbot: QtBot, image_downloads: ImageDownloads) -> None:
    """The last failure's banner carries a dismiss that forgets it, and the banner is rebuilt empty (#709).

    **Test steps:**

    * drop a page no scraper matches and wait until it resolves
    * verify the banner is one warning, saying so, that the reader may dismiss
    * call its dismiss, waiting for ``changed``
    * verify the banner is empty
    """
    doc_actions = actions(model(), None, image_downloads)
    resolve(qtbot, doc_actions, drop())
    notices = doc_actions.notice
    assert [(notice.severity, notice.text) for notice in notices] == [(MessageBannerSeverity.WARNING, NO_SCRAPER)]
    notice = notices[0]
    assert notice.dismiss is not None

    with qtbot.waitSignal(doc_actions.changed, timeout=WAIT_TIMEOUT_MS):
        notice.dismiss()

    assert not doc_actions.notice


def test_dismissing_with_no_failure_standing_changes_nothing(qtbot: QtBot, image_downloads: ImageDownloads) -> None:
    """A dismiss arriving once the failure is already gone leaves the banner as it is and says nothing changed
    (#709).

    **Test steps:**

    * drop a page no scraper matches, wait until it resolves, and dismiss its failure
    * dismiss again
    * verify ``changed`` did not fire and the banner is still empty
    """
    doc_actions = actions(model(), None, image_downloads)
    resolve(qtbot, doc_actions, drop())
    doc_actions.dismiss_failure()

    with qtbot.assertNotEmitted(doc_actions.changed):
        doc_actions.dismiss_failure()

    assert not doc_actions.notice


# endregion

# region what is written where no banner will show it


def test_a_failure_for_a_moved_document_is_logged_where_it_was_dropped(
    qtbot: QtBot, image_downloads: ImageDownloads
) -> None:
    """A scrape failing after its document moved shows on no banner -- the document is elsewhere now -- so the
    failure is written as a warning by `ScrapeActions` itself, about the record it was dropped on (#709).

    **Test steps:**

    * drop a page no scraper matches, through an executor that holds the job, and wait until it holds one
    * move the document, then run the held job and wait until `ScrapeActions` writes a warning
    * verify it is the one warning, naming the host, scoped to the path the page was dropped on
    * verify the banner is empty
    """
    doc_model = model()
    executor = HoldingExecutor()
    doc_actions = build_actions(doc_model, FakeRegistry({}), executor, FakeFetcher(), image_downloads)
    doc_actions.submit(drop())
    qtbot.waitUntil(lambda: bool(executor.jobs), timeout=WAIT_TIMEOUT_MS)
    doc_model.path = PATH.parent / "moved.rehu"

    with scoped_records(OWNER_LOGGER) as records:
        executor.run_next()
        qtbot.waitUntil(lambda: any(level >= logging.WARNING for level, _, _ in records), timeout=WAIT_TIMEOUT_MS)

    assert [record for record in records if record[0] >= logging.WARNING] == [(logging.WARNING, NO_SCRAPER, (PATH,))]
    assert not doc_actions.notice


def test_a_failure_landing_after_its_document_closed_is_logged(qtbot: QtBot, image_downloads: ImageDownloads) -> None:
    """A scrape failing after its document closed shows on no banner, so `ScrapeActions` writes it itself: a failure
    is never left unrecorded (#709).

    **Test steps:**

    * drop a page no scraper matches, through an executor that holds the job, and wait until it holds one
    * detach the actions, as a closing document does, then run the held job
    * verify `ScrapeActions` wrote the one warning, naming the host
    """
    executor = HoldingExecutor()
    doc_actions = build_actions(model(), FakeRegistry({}), executor, FakeFetcher(), image_downloads)
    doc_actions.submit(drop())
    qtbot.waitUntil(lambda: bool(executor.jobs), timeout=WAIT_TIMEOUT_MS)
    doc_actions.detach()

    with scoped_records(OWNER_LOGGER) as records:
        executor.run_next()
        qtbot.waitUntil(lambda: any(level >= logging.WARNING for level, _, _ in records), timeout=WAIT_TIMEOUT_MS)

    assert [(level, message) for level, message, _ in records if level >= logging.WARNING] == [
        (logging.WARNING, NO_SCRAPER)
    ]


# endregion
