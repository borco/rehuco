"""Tests for the license texts a dropped result carries, held on the record (#703, [[assets#licenses]]).

Kept apart from `test_scrape_actions.py`, whose fakes and fixtures it imports, so that module stays under its size cap;
its autouse fixture is imported by name so it runs here too.
"""

import logging
from datetime import date
from typing import Final

from pytest import LogCaptureFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.documents.image_downloads import ImageDownloads
from rehuco_agent.scraping.results import ScrapedLicenseText, ScrapeResult
from rehuco_core import LicenseTerms, LicenseTermsSet

from .test_scrape_actions import (  # noqa: F401  # pylint: disable=unused-import
    FakeScraper,
    actions,
    delete_built_actions,
    drop,
    fixture_image_downloads,
    model,
    resolve,
)

LICENSES: Final = [{"license": "fab-standard", "url": "https://www.fab.com/eula"}]
"""What a Fab drop's result names."""

SCRAPED: Final = ScrapedLicenseText("Standard License", "https://www.fab.com/eula", "The terms.")


def result_with_text(fields: dict[str, object] | None = None) -> ScrapeResult:
    """A result naming :data:`LICENSES` and carrying a text for the one of them.

    :param fields: the fields, :data:`LICENSES` alone when ``None``.
    :returns: the result.
    """
    return ScrapeResult(
        fields={"licenses": LICENSES} if fields is None else fields,
        description=None,
        images=(),
        license_terms={"fab-standard": SCRAPED},
    )


def test_a_text_the_record_has_none_for_is_held_and_dirties_it(qtbot: QtBot, image_downloads: ImageDownloads) -> None:
    """A text the result carries for a license the record has none for is held as a preset's is, for the next Save.

    **Test steps:**

    * drop a page whose result names a license and carries its text onto an asset document
    * verify the record holds that text, read today, from the address the result gave
    """
    doc_model = model("asset")

    resolve(qtbot, actions(doc_model, FakeScraper(result=result_with_text()), image_downloads), drop())

    held = doc_model.license_terms
    assert held is not None
    assert held.get("fab-standard") == LicenseTerms(
        "Standard License", "https://www.fab.com/eula", date.today(), "The terms."
    )
    assert doc_model.dirty is True


def test_a_text_the_record_already_has_is_kept(
    qtbot: QtBot, image_downloads: ImageDownloads, caplog: LogCaptureFixture
) -> None:
    """A license the record has a text for keeps it, saved or typed: replacing one is *Refresh License*'s.

    **Test steps:**

    * give an asset document a text for the license, and drop a page whose result carries another for it
    * verify the record still holds its own text, and one info line says so
    """
    doc_model = model("asset")
    own = LicenseTerms("Mine", None, date(2026, 1, 2), "Typed.")
    doc_model.license_terms = LicenseTermsSet().with_terms("fab-standard", own)
    caplog.set_level(logging.INFO)

    resolve(qtbot, actions(doc_model, FakeScraper(result=result_with_text()), image_downloads), drop())

    assert doc_model.license_terms is not None
    assert doc_model.license_terms.get("fab-standard") == own
    assert "The license fab-standard keeps the text it has." in caplog.text


def test_a_text_for_a_license_the_record_does_not_hold_is_dropped(
    qtbot: QtBot, image_downloads: ImageDownloads
) -> None:
    """A text whose license is not among the ones written onto the record is left out.

    **Test steps:**

    * drop a page whose result carries a text but names no license onto an asset document
    * verify the record holds no license text
    """
    doc_model = model("asset")

    resolve(qtbot, actions(doc_model, FakeScraper(result=result_with_text({"title": "T"})), image_downloads), drop())

    assert doc_model.license_terms is None
