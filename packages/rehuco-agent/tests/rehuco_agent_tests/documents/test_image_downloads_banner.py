"""Tests for what `ImageDownloads` shows on the document's banner, and in what order (#73), what the reader may send
away from it, and what it writes to the log itself, where no banner will (#709).

Kept apart from `test_image_downloads.py`, whose fakes and fixtures it imports, so that module stays under its size
cap.
"""

import logging
from collections.abc import Hashable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Final, override

from borco_core.logging import LogScope
from borco_pyside.widgets import MessageBannerSeverity
from pytest import mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.documents.image_downloads import READ_FAILURE
from rehuco_agent.fields.image_organizer import ImageOrganizer
from rehuco_agent.scraping.image_download_job import DOWNLOAD_FAILURE

from .test_image_downloads import (  # noqa: F401  # pylint: disable=unused-import
    OWNER_LOGGER,
    PAGE_DROP,
    PAGE_URL,
    PATH,
    URL,
    WAIT_TIMEOUT_MS,
    FakeRegistry,
    FakeScraper,
    downloads,
    fixture_organizer,
    model,
    shown,
    warning,
)

MOVED_PATH: Final = Path("/fake/library/sculpting/moved.rehu")
"""Where a document is moved to while its work is in flight."""

type ScopedRecord = tuple[int, str, tuple[Hashable, ...]]
"""A record as :class:`ScopedRecords` keeps it: its level, its message, and what it is about."""


class ScopedRecords(logging.Handler):
    """Keeps every record it is handed with what it is about -- resolved in ``emit``, the one place that is correct:
    a handler runs on the thread that logged, inside the scopes open there ([[appendices.logging#scopes]]).

    :param records: the list each record is appended to, as a :data:`ScopedRecord`.
    """

    def __init__(self, records: list[ScopedRecord]) -> None:
        super().__init__()
        self.__records: Final = records

    @override
    def emit(self, record: logging.LogRecord) -> None:
        """Keep the record's level, message and scopes.

        :param record: the record handled.
        """
        self.__records.append((record.levelno, record.getMessage(), LogScope.of(record)))


@contextmanager
def scoped_records(logger: str) -> Iterator[list[ScopedRecord]]:
    """Collect what ``logger`` writes inside the block, with what each record is about.

    :param logger: the logger's name.
    :returns: the records, filled while the block runs.
    """
    records: list[ScopedRecord] = []
    handler = ScopedRecords(records)
    target = logging.getLogger(logger)
    target.addHandler(handler)
    try:
        yield records
    finally:
        target.removeHandler(handler)


# region notice ordering


@mark.usefixtures("qapp")
def test_notice_shows_the_page_row_before_the_download_row(organizer: ImageOrganizer) -> None:
    """Both a busy page scrape and a busy download can stand at once; the page row leads (#73).

    **Test steps:**

    * submit a page scrape and a plain download, both held by executors that never run
    * verify the notice carries both rows, page first
    """

    class NeverRunningExecutor:  # pylint: disable=missing-class-docstring,missing-function-docstring,too-few-public-methods
        def submit(self, job: object) -> None:
            del job

    image_downloads = downloads(
        model(), organizer, registry=FakeRegistry({PAGE_URL: FakeScraper()}), executor=NeverRunningExecutor()
    )

    image_downloads.submit_page(PAGE_DROP)
    image_downloads.submit(URL, None)

    assert len(image_downloads.notice) == 2
    assert "page" in image_downloads.notice[0].text.lower()


def test_the_last_failure_is_suppressed_while_a_second_download_is_in_flight(
    qtbot: QtBot, mocker: MockerFixture, organizer: ImageOrganizer
) -> None:
    """A last failure is suppressed while another download is still running -- the same *busy beats
    last-outcome* ordering `.ScrapeActions.notice` uses (#73).

    **Test steps:**

    * fail one download synchronously, then submit a second one held forever in flight
    * verify the notice shows only the busy row, not the earlier failure
    """

    class OnceThenNeverExecutor:  # pylint: disable=missing-function-docstring,too-few-public-methods
        """Runs the first job it is given (so it fails synchronously); holds every later one pending."""

        def __init__(self) -> None:
            self.__ran_once = False

        def submit(self, job: object) -> None:
            if not self.__ran_once:
                self.__ran_once = True
                job.run()  # type: ignore[attr-defined]

    mocker.patch("rehuco_agent.scraping.image_download_job.acquire", side_effect=OSError("network down"))
    executor = OnceThenNeverExecutor()
    image_downloads = downloads(model(), organizer, executor=executor)

    with qtbot.waitSignal(image_downloads.changed, timeout=WAIT_TIMEOUT_MS):
        image_downloads.submit("https://x/fails.jpg", None)
    qtbot.wait(20)
    assert shown(image_downloads) == [warning(DOWNLOAD_FAILURE.format(url="https://x/fails.jpg", error="network down"))]

    image_downloads.submit(URL, None)

    assert len(image_downloads.notice) == 1
    assert image_downloads.notice[0].severity == MessageBannerSeverity.INFO


# endregion

# region dismissing a failure


def test_a_failure_s_own_dismiss_sends_away_only_that_failure(
    qtbot: QtBot, mocker: MockerFixture, organizer: ImageOrganizer
) -> None:
    """A failure's banner carries a dismiss that forgets that failure alone, and the banner is rebuilt without it
    (#709).

    **Test steps:**

    * drop two files that fail to read two different ways
    * call the first notice's own dismiss, waiting for ``changed``
    * verify only the second failure is left on the banner
    """
    mocker.patch(
        "rehuco_agent.documents.image_downloads.acquire",
        side_effect=[OSError("one unreadable"), OSError("two unreadable")],
    )
    image_downloads = downloads(model(), organizer)
    image_downloads.acquire_local([Path("/fake/one.jpg"), Path("/fake/two.jpg")])
    notices = image_downloads.notice
    assert len(notices) == 2
    first, second = notices[0], notices[1]
    assert first.dismiss is not None

    with qtbot.waitSignal(image_downloads.changed, timeout=WAIT_TIMEOUT_MS):
        first.dismiss()

    assert second.text == READ_FAILURE.format(error="two unreadable")
    assert shown(image_downloads) == [warning(second.text)]


def test_dismissing_a_failure_no_longer_standing_changes_nothing(
    qtbot: QtBot, mocker: MockerFixture, organizer: ImageOrganizer
) -> None:
    """A dismiss arriving for a failure already gone -- sent away twice, or replaced by the next batch -- leaves the
    banner as it is and says nothing changed (#709).

    **Test steps:**

    * drop a file that fails to read, and dismiss its failure
    * dismiss the same failure again
    * verify ``changed`` did not fire and the banner is still clear
    """
    mocker.patch("rehuco_agent.documents.image_downloads.acquire", side_effect=OSError("unreadable"))
    image_downloads = downloads(model(), organizer)
    image_downloads.acquire_local([Path("/fake/one.jpg")])
    failure = READ_FAILURE.format(error="unreadable")
    image_downloads.dismiss_failure(failure)

    with qtbot.assertNotEmitted(image_downloads.changed):
        image_downloads.dismiss_failure(failure)

    assert not image_downloads.notice


# endregion

# region what is written where no banner will show it


def test_a_page_failure_for_a_moved_document_is_logged_where_it_was_asked(
    qtbot: QtBot, organizer: ImageOrganizer
) -> None:
    """A page scrape failing after its document moved shows on no banner -- the document is elsewhere now -- so the
    failure is written as a warning by `ImageDownloads` itself, about the record it was asked for (#709).

    **Test steps:**

    * submit a page no scraper matches, through an executor that moves the document before running it
    * wait until `ImageDownloads` writes a record
    * verify it is one warning naming the host, scoped to the path the page was submitted from
    * verify the banner, read at the new path, is clear
    """
    doc_model = model()

    class MovingExecutor:  # pylint: disable=missing-class-docstring,missing-function-docstring,too-few-public-methods
        def submit(self, job: object) -> None:
            doc_model.path = MOVED_PATH
            job.run()  # type: ignore[attr-defined]

    image_downloads = downloads(doc_model, organizer, registry=FakeRegistry({}), executor=MovingExecutor())

    with scoped_records(OWNER_LOGGER) as records:
        image_downloads.submit_page(PAGE_DROP)
        qtbot.waitUntil(lambda: any(level >= logging.WARNING for level, _, _ in records), timeout=WAIT_TIMEOUT_MS)

    assert [record for record in records if record[0] >= logging.WARNING] == [
        (logging.WARNING, f"No scraper matches example.com ({PAGE_URL}).", (PATH,))
    ]
    assert not image_downloads.notice


def test_a_download_failure_for_a_moved_document_is_logged_where_it_was_asked(
    qtbot: QtBot, mocker: MockerFixture, organizer: ImageOrganizer
) -> None:
    """A download failing after its document moved shows on no banner, so the failure is written as a warning by
    `ImageDownloads` itself, in its banner's words, about the record it was asked for (#709).

    **Test steps:**

    * submit a download that fails, through an executor that moves the document before running it
    * wait until `ImageDownloads` writes a record
    * verify it is one warning naming the URL and the error, scoped to the path the download was submitted from
    * verify the banner, read at the new path, is clear
    """
    mocker.patch("rehuco_agent.scraping.image_download_job.acquire", side_effect=OSError("network down"))
    doc_model = model()

    class MovingExecutor:  # pylint: disable=missing-class-docstring,missing-function-docstring,too-few-public-methods
        def submit(self, job: object) -> None:
            doc_model.path = MOVED_PATH
            job.run()  # type: ignore[attr-defined]

    image_downloads = downloads(doc_model, organizer, executor=MovingExecutor())

    with scoped_records(OWNER_LOGGER) as records:
        image_downloads.submit(URL, None)
        qtbot.waitUntil(lambda: any(level >= logging.WARNING for level, _, _ in records), timeout=WAIT_TIMEOUT_MS)

    assert [record for record in records if record[0] >= logging.WARNING] == [
        (logging.WARNING, DOWNLOAD_FAILURE.format(url=URL, error="network down"), (PATH,))
    ]
    assert not image_downloads.notice


def test_failures_landing_after_the_document_closed_are_logged(
    qtbot: QtBot, mocker: MockerFixture, organizer: ImageOrganizer
) -> None:
    """A download and a page scrape failing after their document closed show on no banner, so `ImageDownloads` writes
    each itself: a failure is never left unrecorded (#709).

    **Test steps:**

    * submit a failing download and a page no scraper matches, through an executor that holds both jobs
    * detach, as a closing document does, then run both held jobs
    * verify `ImageDownloads` wrote one warning for each
    """
    mocker.patch("rehuco_agent.scraping.image_download_job.acquire", side_effect=OSError("network down"))
    held: list[object] = []

    class HoldingExecutor:  # pylint: disable=missing-class-docstring,missing-function-docstring,too-few-public-methods
        def submit(self, job: object) -> None:
            held.append(job)

    image_downloads = downloads(model(), organizer, registry=FakeRegistry({}), executor=HoldingExecutor())
    image_downloads.submit(URL, None)
    image_downloads.submit_page(PAGE_DROP)
    image_downloads.detach()

    with scoped_records(OWNER_LOGGER) as records:
        for job in held:
            job.run()  # type: ignore[attr-defined]
        qtbot.waitUntil(lambda: sum(level >= logging.WARNING for level, _, _ in records) == 2, timeout=WAIT_TIMEOUT_MS)

    assert sorted(message for level, message, _ in records if level >= logging.WARNING) == sorted(
        [DOWNLOAD_FAILURE.format(url=URL, error="network down"), f"No scraper matches example.com ({PAGE_URL})."]
    )


# endregion
