"""Tests for the license texts a dropped Fab listing reads (#703, [[assets#licenses]]); the reader of a text is
`conftest.py`'s mock, tested on its own in `test_fab_license_texts.py`."""

from datetime import date
from typing import cast
from unittest.mock import Mock

from pytest import LogCaptureFixture
from rehuco_agent.scraping.library_site import StoreLicenseText, StoreOfflineError
from rehuco_agent.scraping.results import ScrapedLicenseText
from rehuco_agent.scraping.sites.fab import Fab
from rehuco_core import LicenseTerms

from .test_fab_owned_license import (
    LISTING_URL,
    ONE_TIER_LISTING,
    SITE,
    fetcher_for,
    state_sample,
)

EULA: StoreLicenseText = StoreLicenseText(
    LicenseTerms("Standard License", f"{SITE}/eula", date(2026, 11, 29), "The terms."), "eula-hash"
)
CC: StoreLicenseText = StoreLicenseText(
    LicenseTerms("CC BY", "https://creativecommons.org/licenses/by/4.0/legalcode.txt", date(2026, 11, 29), "CC."),
    "cc-hash",
)


def test_each_owned_license_gets_its_text(fab_license_texts: Mock) -> None:
    """The licenses an account owns a listing under each carry the text read from the path naming it.

    **Test steps:**

    * scrape a listing with a state owning its Personal and UEFN tiers, the reader answering the Standard License
    * verify the result carries the text with its hash under both ids, and the reader was asked for each tier's path
    """
    fab_license_texts.return_value.read.return_value = EULA

    result = Fab().scrape_url(LISTING_URL, fetcher_for(state_sample("state-owned-two-tiers")))

    scraped = ScrapedLicenseText("Standard License", f"{SITE}/eula", "The terms.", "eula-hash")
    assert result.license_terms == {"fab-standard": scraped, "fab-uefn-reference-only": scraped}
    asked = sorted(call.args[0] for call in fab_license_texts.return_value.read.call_args_list)
    assert asked == ["license/standard/reference-only", "license/standard/reference-plus-source"]


def test_a_listing_with_no_owned_state_reads_no_text(fab_license_texts: Mock) -> None:
    """A scrape that cannot read the state names no license, so it reads no text: the one tier a listing offers is
    not owned, and its address is not asked for (#723).

    **Test steps:**

    * scrape a listing offering only Creative Commons BY, its state refused
    * verify the result holds no license and no text, and the reader was never asked
    """
    fab_license_texts.return_value.read.return_value = CC
    url = f"{SITE}/listings/{ONE_TIER_LISTING['uid']}"

    result = Fab().scrape_url(url, fetcher_for({"detail": "no"}, ONE_TIER_LISTING))

    fab_license_texts.return_value.read.assert_not_called()
    assert "licenses" not in result.fields
    assert not result.license_terms


def test_a_license_with_no_text_adds_none(fab_license_texts: Mock) -> None:
    """The Marketplace license states no text, so the reader's ``None`` leaves it out.

    **Test steps:**

    * scrape a listing with a state owning the Marketplace license
    * verify the result carries no text
    """
    state = {"acquired": True, "ownership": [{"slug": "legacy-uem", "path": "license/legacy/uem"}]}
    url = f"{SITE}/listings/{ONE_TIER_LISTING['uid']}"

    result = Fab().scrape_url(url, fetcher_for(state, ONE_TIER_LISTING))

    assert not result.license_terms
    fab_license_texts.return_value.read.assert_called_once_with("license/legacy/uem")


def test_a_text_that_cannot_be_read_costs_only_that_text(fab_license_texts: Mock, caplog: LogCaptureFixture) -> None:
    """One text failing costs itself and a warning, never the scrape or another license's text.

    **Test steps:**

    * scrape a listing owned under a Standard and a CC BY tier, the Standard text unreadable
    * verify the result holds the CC text, the licenses and one warning naming the Standard license
    """

    def read(path: str) -> StoreLicenseText:
        if path.startswith("license/standard/"):
            raise StoreOfflineError("Fab does not answer")
        return CC

    fab_license_texts.return_value.read.side_effect = read
    state = {
        "acquired": True,
        "ownership": [
            {"slug": "personal", "path": "license/standard/reference-plus-source"},
            {"slug": "cc-by", "path": "license/cc/cc-by"},
        ],
    }

    result = Fab().scrape_url(LISTING_URL, fetcher_for(state))

    assert [entry["license"] for entry in cast(list[dict[str, str]], result.fields["licenses"])] == [
        "fab-standard",
        "cc-by-4.0",
    ]
    assert list(result.license_terms) == ["cc-by-4.0"]
    warnings = [
        record.getMessage()
        for record in caplog.records
        if record.levelname == "WARNING" and "text of the license" in record.getMessage()
    ]
    assert len(warnings) == 1
    assert "fab-standard" in warnings[0]


def test_the_library_scan_s_listing_read_reads_no_text(fab_license_texts: Mock) -> None:
    """The scan reads each distinct text itself, once per run, so the listing read it uses asks for none.

    **Test steps:**

    * scrape a listing through ``scrape_listing`` offering one license
    * verify no text was read and the result carries none
    """
    url = f"{SITE}/listings/{ONE_TIER_LISTING['uid']}"

    result = Fab().scrape_listing(url, fetcher_for({"detail": "no"}, ONE_TIER_LISTING))

    fab_license_texts.return_value.read.assert_not_called()
    assert not result.license_terms
