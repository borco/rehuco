"""Tests for the scan's license check (#725): what it reads, whom it asks the cache about, and which records it checks.

The cache's queries are the core's tests and the checking of a record is `test_license_refresh_job.py`'s: both stand in.
"""

from pathlib import Path
from unittest.mock import Mock
from uuid import UUID

from pytest import fixture, raises
from rehuco_agent.scraping.library_license_check import check_library_licenses
from rehuco_agent.scraping.library_site import StoreOfflineError
from rehuco_agent.scraping.license_refresh_job import LicenseRecords, RecordLicenses
from rehuco_core import CatalogCache

ROOT_ID = UUID(int=3)
"""The scanned root."""

EULA = "https://www.fab.com/eula"
"""A license address the cache names."""

CC = "https://creativecommons.org/licenses/by/4.0"
"""A second one."""


class Check:  # pylint: disable=too-few-public-methods  # a bundle of stand-ins
    """One check and the stand-ins it drives: the catalog's cache, what checks a record, what reads a license address
    (one text per address, hashed ``hash of <address>``), the scan's stop point and the check itself.

    :param folder: the root's folder.
    """

    def __init__(self, folder: Path) -> None:
        self.cache = Mock(spec=CatalogCache)
        self.cache.license_urls.return_value = []
        self.cache.due_license_checks.return_value = {}
        self.records = Mock(spec=LicenseRecords)
        self.texts: dict[str, Mock] = {}
        self.read = Mock(side_effect=lambda url: self.texts.setdefault(url, Mock(source_hash=f"hash of {url}")))
        self.checkpoint = Mock()
        self.folder = folder

    def run(self) -> None:
        """Run the check."""
        check_library_licenses(
            self.cache,
            ROOT_ID,
            self.folder,
            records=self.records,
            read_text=self.read,
            checkpoint=self.checkpoint,
        )


@fixture(name="check")
def fixture_check(tmp_path: Path) -> Check:
    """A check over a root's folder, the cache naming nothing.

    :param tmp_path: the root's folder.
    :returns: the check and its stand-ins.
    """
    return Check(tmp_path)


def test_a_root_with_no_license_address_reads_nothing_and_writes_nothing(check: Check) -> None:
    """**Test steps:**

    * run a check over a cache naming no address
    * verify nothing was read, and no record was checked
    """
    check.run()

    check.read.assert_not_called()
    check.records.check.assert_not_called()


def test_each_address_is_read_once_and_the_cache_is_asked_by_the_hashes(check: Check) -> None:
    """**Test steps:**

    * have the cache name two addresses
    * run the check
    * verify each was read once, and the cache was asked which are due by their hashes
    """
    check.cache.license_urls.return_value = [CC, EULA]

    check.run()

    assert [call.args for call in check.read.call_args_list] == [(CC,), (EULA,)]
    check.cache.due_license_checks.assert_called_once_with(ROOT_ID, {CC: f"hash of {CC}", EULA: f"hash of {EULA}"})


def test_an_address_with_no_text_is_left_out_of_what_the_cache_is_asked(check: Check) -> None:
    """**Test steps:**

    * have the cache name two addresses, one the store knows no text for
    * run the check
    * verify the cache was asked about the other alone
    """
    check.cache.license_urls.return_value = [CC, EULA]
    check.read.side_effect = lambda url: None if url == CC else Mock(source_hash="h")

    check.run()

    check.cache.due_license_checks.assert_called_once_with(ROOT_ID, {EULA: "h"})


def test_each_due_record_is_checked_by_its_place_under_the_root(check: Check, tmp_path: Path) -> None:
    """**Test steps:**

    * have the cache name an address and two due records, one in a bucket folder
    * run the check
    * verify each record was checked with its absolute path, its licenses, and the texts read
    """
    check.cache.license_urls.return_value = [EULA]
    check.cache.due_license_checks.return_value = {
        "a/info.rehu": {"fab-standard": EULA},
        "b/c/info.rehu": {"fab-standard": EULA, "fab-other": EULA},
    }

    check.run()

    texts = {EULA: check.texts[EULA]}
    assert [call.args for call in check.records.check.call_args_list] == [
        (RecordLicenses(tmp_path / "a" / "info.rehu", {"fab-standard": EULA}), texts),
        (RecordLicenses(tmp_path / "b" / "c" / "info.rehu", {"fab-standard": EULA, "fab-other": EULA}), texts),
    ]


def test_the_scan_may_stop_between_two_reads_and_two_records(check: Check) -> None:
    """**Test steps:**

    * have the cache name two addresses and two due records
    * run the check
    * verify the scan's stop point was passed before each read and each record
    """
    check.cache.license_urls.return_value = [CC, EULA]
    check.cache.due_license_checks.return_value = {"a/info.rehu": {"x": EULA}, "b/info.rehu": {"x": EULA}}

    check.run()

    assert check.checkpoint.call_count == 4


def test_a_store_that_does_not_answer_ends_the_pass_before_any_record(check: Check) -> None:
    """**Test steps:**

    * have the cache name an address the store does not answer for
    * run the check
    * verify it raised, and the cache was never asked which records are due
    """
    check.cache.license_urls.return_value = [EULA]
    check.read.side_effect = StoreOfflineError("Fab does not answer.")

    with raises(StoreOfflineError):
        check.run()

    check.cache.due_license_checks.assert_not_called()
