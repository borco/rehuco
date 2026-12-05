"""Tests for the license texts a dropped result carries, held on the record (#703, [[assets#licenses]]).

Kept apart from `test_scrape_actions.py`, whose fakes and fixtures it imports, so that module stays under its size cap;
its autouse fixture is imported by name so it runs here too.
"""

import logging
from datetime import date
from typing import Final

from pytest import LogCaptureFixture, mark, param
from pytestqt.qtbot import QtBot
from rehuco_agent.documents.image_downloads import ImageDownloads
from rehuco_agent.scraping.results import ScrapedLicenseText, ScrapeResult
from rehuco_core import AssetLicense, LicenseTerms, LicenseTermsSet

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


def test_a_drop_only_adds_the_licenses_the_result_names(qtbot: QtBot, image_downloads: ImageDownloads) -> None:
    """A license the record holds keeps its place, whatever the result names; an owned one it lacks is appended (#723).

    **Test steps:**

    * give an asset document a license typed by hand, and drop a page whose result names another
    * verify the record holds the typed one first and the named one after it
    """
    doc_model = model("asset")
    doc_model.licenses = [AssetLicense("mine")]

    resolve(qtbot, actions(doc_model, FakeScraper(result=result_with_text()), image_downloads), drop())

    assert doc_model.licenses == [AssetLicense("mine"), AssetLicense("fab-standard", "https://www.fab.com/eula")]


def test_a_result_naming_no_license_leaves_the_held_ones(qtbot: QtBot, image_downloads: ImageDownloads) -> None:
    """A drop that could not read what the account owns names no license, and takes none off the record (#723).

    **Test steps:**

    * give an asset document a license, and drop a page whose result names none
    * verify the record still holds it
    """
    doc_model = model("asset")
    doc_model.licenses = [AssetLicense("mine")]

    resolve(qtbot, actions(doc_model, FakeScraper(result=result_with_text({"title": "T"})), image_downloads), drop())

    assert doc_model.licenses == [AssetLicense("mine")]


def test_a_held_license_takes_the_url_when_the_text_matches(qtbot: QtBot, image_downloads: ImageDownloads) -> None:
    """A held license with no ``url`` takes the owned one's when the text read there is the record's saved text,
    whitespace aside (#723).

    **Test steps:**

    * give an asset document the license with no url and its text, the same words laid out differently
    * drop a page whose result names the license with a url and carries the text
    * verify the record's license has the url and keeps its text
    """
    doc_model = model("asset")
    doc_model.licenses = [AssetLicense("fab-standard")]
    own = LicenseTerms("Mine", None, date(2026, 1, 2), "The   terms.\n")
    doc_model.license_terms = LicenseTermsSet().with_terms("fab-standard", own)

    resolve(qtbot, actions(doc_model, FakeScraper(result=result_with_text()), image_downloads), drop())

    assert doc_model.licenses == [AssetLicense("fab-standard", "https://www.fab.com/eula")]
    assert doc_model.license_terms is not None
    assert doc_model.license_terms.get("fab-standard") == own


@mark.parametrize(
    "saved",
    [param("Other words.", id="a text that differs"), param(None, id="no saved text")],
)
def test_a_held_license_keeps_no_url_unless_the_text_matches(
    qtbot: QtBot, image_downloads: ImageDownloads, saved: str | None
) -> None:
    """A held license with no ``url`` is left alone when its saved text differs from the one read, or it has none
    (#723).

    **Test steps:**

    * give an asset document the license with no url, with a text that differs or with none
    * drop a page whose result names the license with a url and carries its text
    * verify the license still has no url, and the text it had or none: a text held here would fill the url at the
      next drop
    """
    doc_model = model("asset")
    doc_model.licenses = [AssetLicense("fab-standard")]
    if saved is not None:
        doc_model.license_terms = LicenseTermsSet().with_terms(
            "fab-standard", LicenseTerms("Mine", None, date(2026, 1, 2), saved)
        )

    resolve(qtbot, actions(doc_model, FakeScraper(result=result_with_text()), image_downloads), drop())

    assert doc_model.licenses == [AssetLicense("fab-standard")]
    held = doc_model.license_terms
    terms = None if held is None else held.get("fab-standard")
    assert (None if terms is None else terms.text) == saved


def test_a_held_license_with_a_url_and_no_text_takes_the_text(qtbot: QtBot, image_downloads: ImageDownloads) -> None:
    """A held license that names its ``url`` but has no text holds the one read, as before (#703).

    **Test steps:**

    * give an asset document the license with a url and no text
    * drop a page whose result names the license and carries its text
    * verify the record holds the text
    """
    doc_model = model("asset")
    doc_model.licenses = [AssetLicense("fab-standard", "https://www.fab.com/eula")]

    resolve(qtbot, actions(doc_model, FakeScraper(result=result_with_text()), image_downloads), drop())

    assert doc_model.license_terms is not None
    assert doc_model.license_terms.get("fab-standard") is not None


def test_a_held_license_keeps_its_own_url(qtbot: QtBot, image_downloads: ImageDownloads) -> None:
    """A held license with a ``url`` keeps it, even where the text matches and the owned one's differs (#723).

    **Test steps:**

    * give an asset document the license with a url of its own and the text the result carries
    * drop a page whose result names the license with another url
    * verify the license keeps its own url
    """
    doc_model = model("asset")
    doc_model.licenses = [AssetLicense("fab-standard", "https://example.test/mine")]
    doc_model.license_terms = LicenseTermsSet().with_terms(
        "fab-standard", LicenseTerms("Mine", None, date(2026, 1, 2), "The terms.")
    )

    resolve(qtbot, actions(doc_model, FakeScraper(result=result_with_text()), image_downloads), drop())

    assert doc_model.licenses == [AssetLicense("fab-standard", "https://example.test/mine")]
