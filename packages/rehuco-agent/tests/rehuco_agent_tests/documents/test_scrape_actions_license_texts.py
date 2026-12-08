"""Tests for the license texts a dropped result carries, held on the record or checked against the one it keeps (#703,
#724, [[assets#licenses]]).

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

EULA_URL: Final = "https://www.fab.com/eula"

SCRAPED: Final = ScrapedLicenseText("Standard License", EULA_URL, "The terms.", "store-hash")
"""The text a drop reads, with the hash of the store's text today."""

SAVED: Final = LicenseTerms("Standard License", EULA_URL, date(2026, 1, 2), "Older terms.")
"""A text the record kept from the store."""

STORE_TEXT_KEPT: Final = LicenseTerms("Standard License", EULA_URL, date(2026, 1, 2), "The  terms.")
"""A saved text that reads as :data:`SCRAPED`'s, but for its whitespace."""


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
    * verify the record holds that text, read today, from the address the result gave, its entry the store's hash as
      its original's, unflagged
    """
    doc_model = model("asset")

    resolve(qtbot, actions(doc_model, FakeScraper(result=result_with_text()), image_downloads), drop())

    held = doc_model.license_terms
    assert held is not None
    assert held.get("fab-standard") == LicenseTerms("Standard License", EULA_URL, date.today(), "The terms.")
    assert doc_model.licenses == [AssetLicense("fab-standard", EULA_URL, "store-hash", False)]
    assert doc_model.dirty is True


def test_a_text_typed_for_the_item_that_reads_as_the_stores_becomes_the_stores(
    qtbot: QtBot, image_downloads: ImageDownloads
) -> None:
    """A typed text that is the store's, but for its whitespace, is held as read from the store (#725): with its
    address, its entry holding the store's hash.

    **Test steps:**

    * give an asset document a typed text reading as the one a dropped page's result carries, spaced otherwise
    * verify the record holds the store's text with its address, and its entry the store's hash, unflagged
    """
    doc_model = model("asset")
    own = LicenseTerms("Mine", None, date(2026, 1, 2), "The   terms.\n")
    doc_model.license_terms = LicenseTermsSet().with_terms("fab-standard", own)

    resolve(qtbot, actions(doc_model, FakeScraper(result=result_with_text()), image_downloads), drop())

    assert doc_model.license_terms is not None
    assert doc_model.license_terms.get("fab-standard") == LicenseTerms(
        "Standard License", EULA_URL, date.today(), "The terms."
    )
    assert doc_model.licenses == [AssetLicense("fab-standard", EULA_URL, "store-hash", False)]


def test_a_text_typed_for_the_item_unlike_the_stores_is_kept(
    qtbot: QtBot, image_downloads: ImageDownloads, caplog: LogCaptureFixture
) -> None:
    """A text with no ``url`` was written for this item alone: unless it reads as the store's, nothing at the store
    is its original.

    **Test steps:**

    * give an asset document a typed text for the license, and drop a page whose result carries another for it
    * verify the record still holds its own text, its entry no hash, and one info line says so
    """
    doc_model = model("asset")
    own = LicenseTerms("Mine", None, date(2026, 1, 2), "Typed.")
    doc_model.license_terms = LicenseTermsSet().with_terms("fab-standard", own)
    caplog.set_level(logging.INFO)

    resolve(qtbot, actions(doc_model, FakeScraper(result=result_with_text()), image_downloads), drop())

    assert doc_model.license_terms is not None
    assert doc_model.license_terms.get("fab-standard") == own
    assert doc_model.licenses == [AssetLicense("fab-standard", EULA_URL)]
    assert "The license fab-standard keeps the text written for this item." in caplog.text


@mark.parametrize(
    ("original_hash", "changed", "kept", "expected"),
    [
        param("store-hash", False, SAVED, AssetLicense("fab-standard", EULA_URL, "store-hash"), id="the same text"),
        param("old-hash", False, SAVED, AssetLicense("fab-standard", EULA_URL, "old-hash", True), id="a changed text"),
        param("store-hash", True, SAVED, AssetLicense("fab-standard", EULA_URL, "store-hash"), id="changed back"),
        param(None, False, SAVED, AssetLicense("fab-standard", EULA_URL, None, True), id="no hash, another text"),
        param(
            None, True, STORE_TEXT_KEPT, AssetLicense("fab-standard", EULA_URL, "store-hash"), id="no hash, the store's"
        ),
    ],
)
def test_a_text_kept_from_the_store_is_checked_and_never_replaced(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    qtbot: QtBot,
    image_downloads: ImageDownloads,
    original_hash: str | None,
    changed: bool,
    kept: LicenseTerms,
    expected: AssetLicense,
) -> None:
    """A drop checks a kept text as a refresh does (#724): it flags one the store changed, and clears the flag of one
    changed back. One with no hash -- edited, or kept before the hash was -- is checked by its text: today's hash,
    unflagged, when it reads as the store's, flagged otherwise.

    **Test steps:**

    * give an asset document the license with a store's text and a hash and flag
    * drop a page whose result carries the store's text today
    * verify the record keeps its text and its entry is as checked
    """
    doc_model = model("asset")
    doc_model.licenses = [AssetLicense("fab-standard", EULA_URL, original_hash, changed)]
    doc_model.license_terms = LicenseTermsSet().with_terms("fab-standard", kept)

    resolve(qtbot, actions(doc_model, FakeScraper(result=result_with_text()), image_downloads), drop())

    assert doc_model.licenses == [expected]
    assert doc_model.license_terms is not None
    assert doc_model.license_terms.get("fab-standard") == kept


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
    * verify the record holds the typed one first and the named one after it, with the hash of the text read for it
    """
    doc_model = model("asset")
    doc_model.licenses = [AssetLicense("mine")]

    resolve(qtbot, actions(doc_model, FakeScraper(result=result_with_text()), image_downloads), drop())

    assert doc_model.licenses == [AssetLicense("mine"), AssetLicense("fab-standard", EULA_URL, "store-hash", False)]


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
    * verify the record holds the text, its entry the store's hash
    """
    doc_model = model("asset")
    doc_model.licenses = [AssetLicense("fab-standard", EULA_URL)]

    resolve(qtbot, actions(doc_model, FakeScraper(result=result_with_text()), image_downloads), drop())

    assert doc_model.license_terms is not None
    assert doc_model.license_terms.get("fab-standard") is not None
    assert doc_model.licenses == [AssetLicense("fab-standard", EULA_URL, "store-hash", False)]


def test_a_held_license_whose_text_is_blank_takes_the_text(qtbot: QtBot, image_downloads: ImageDownloads) -> None:
    """A text of whitespace alone is no text (#725): the license holds the one read, as one that never had any.

    **Test steps:**

    * give an asset document the license with a url and a typed text of whitespace alone
    * drop a page whose result names the license and carries its text
    * verify the record holds the text read, with its address, and its entry the store's hash
    """
    doc_model = model("asset")
    doc_model.licenses = [AssetLicense("fab-standard", EULA_URL)]
    doc_model.license_terms = LicenseTermsSet().with_terms(
        "fab-standard", LicenseTerms("Mine", None, date(2026, 1, 2), " \n ")
    )

    resolve(qtbot, actions(doc_model, FakeScraper(result=result_with_text()), image_downloads), drop())

    assert doc_model.license_terms is not None
    assert doc_model.license_terms.get("fab-standard") == LicenseTerms(
        "Standard License", EULA_URL, date.today(), "The terms."
    )
    assert doc_model.licenses == [AssetLicense("fab-standard", EULA_URL, "store-hash", False)]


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
