"""Tests for the license check that ends a library scan's run (#725): when it runs, what it reads, whom it hands the
records the cache names to, and what its counts say.

Everything the scan drives stands in, as in :mod:`test_library_scan_job`, whose fixtures and helpers are imported by
name; the records' checking is `test_license_refresh_job.py`'s and the cache's queries are the core's.
"""

from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from pytest import raises
from pytest_mock import MockerFixture
from rehuco_agent.scraping import library_scan_job as job_module
from rehuco_agent.scraping.library_scan_job import LibraryScanJob
from rehuco_agent.scraping.library_site import StoreOfflineError, StorePausedError
from rehuco_agent.scraping.license_refresh_job import LicenseRefreshResult, RecordLicenses
from rehuco_core import DEFAULT_RENAME_COORDINATOR, JobControl, JobOutcome, JobPaused, JobWaiting

from rehuco_agent_tests.scraping.test_library_scan_job import (  # noqa: F401  # pylint: disable=unused-import
    NEW,
    ROOT_ID,
    Store,
    fixture_store,
    job_of,
    target,
)

EULA = "https://www.fab.com/eula"
"""The address a record's Standard License states."""


@pytest.fixture(name="records")
def fixture_records(mocker: MockerFixture) -> Mock:
    """What checks and writes a record's licenses, stood in for: the class the scan builds, with its one instance.

    :param mocker: pytest-mock fixture.
    :returns: the class; its ``return_value`` is the instance.
    """
    return mocker.patch.object(job_module, "LicenseRecords")


def due(store: Store, *paths: str) -> None:
    """Have the cache hold the Standard License at its address for each record, due to be checked.

    :param store: the stand-ins.
    :param paths: the records' root-relative paths.
    """
    store.cache.license_urls.return_value = [EULA]
    store.cache.due_license_checks.return_value = {path: {"fab-standard": EULA} for path in paths}
    store.session.license_path.return_value = "license/standard"
    store.session.read_license.return_value = Mock(source_hash="h1")


def test_the_check_reads_each_license_once_with_the_text_the_walk_read(
    store: Store, tmp_path: Path, records: Mock
) -> None:
    """The text a new item's record was written from is the one its address is checked against: the store is asked once.

    **Test steps:**

    * list one new item, and have the cache name one license address
    * run the scan
    * verify the license was read once, though the walk and the check both needed it
    * verify the cache was asked which are due, by the hash of that text
    """
    store.entries = [NEW]
    due(store)

    job_of(store, target(tmp_path)).run(Mock(spec=JobControl))

    store.session.license_path.assert_called_once_with(EULA)
    store.session.read_license.assert_called_once_with("license/standard")
    store.cache.due_license_checks.assert_called_once_with(ROOT_ID, {EULA: "h1"})
    records.return_value.check.assert_not_called()


def test_each_record_the_cache_names_is_checked_with_the_texts_read(
    store: Store, tmp_path: Path, records: Mock
) -> None:
    """A due record is checked under its place in the root, by the licenses and addresses the cache named.

    **Test steps:**

    * have the cache name two due records
    * run the scan
    * verify each was checked, by its absolute path, with the text read at the address
    * verify the checks were made under the identity and the rename barrier the scan writes with
    """
    due(store, "a/info.rehu", "b/c/info.rehu")

    job_of(store, target(tmp_path)).run(Mock(spec=JobControl))

    texts = {EULA: store.session.read_license.return_value}
    root = tmp_path / "root"
    assert [call.args for call in records.return_value.check.call_args_list] == [
        (RecordLicenses(root / "a" / "info.rehu", {"fab-standard": EULA}), texts),
        (RecordLicenses(root / "b" / "c" / "info.rehu", {"fab-standard": EULA}), texts),
    ]
    assert records.call_args.args[:2] == ("me", DEFAULT_RENAME_COORDINATOR)


def test_an_address_the_store_knows_no_text_for_is_never_asked_about(store: Store, tmp_path: Path) -> None:
    """A record whose license the store has no reader for is left as it is, and nothing is read for it.

    **Test steps:**

    * have the cache name an address the session knows no path for
    * run the scan
    * verify nothing was read, and the cache was asked about no hash
    """
    store.cache.license_urls.return_value = ["https://example.com/terms"]
    store.session.license_path.return_value = None

    job_of(store, target(tmp_path)).run(Mock(spec=JobControl))

    store.session.read_license.assert_not_called()
    store.cache.due_license_checks.assert_called_once_with(ROOT_ID, {})


def test_a_record_the_check_wrote_is_entered_in_the_cache(
    store: Store, tmp_path: Path, records: Mock, caplog: pytest.LogCaptureFixture
) -> None:
    """The records are read into the cache as the check writes them, so the next query sees them as they are; one the
    cache places under no root is said so.

    **Test steps:**

    * run the scan, and hand the record the check wrote to what it was built with
    * verify the cache's updater entered it
    * have the cache refuse it, and hand it again
    * verify a warning names it
    """
    job_of(store, target(tmp_path)).run(Mock(spec=JobControl))
    written = records.call_args.args[3]
    record = tmp_path / "a" / "info.rehu"

    written(record)

    store.updater.upsert.assert_called_once_with(record)
    store.updater.upsert.return_value = False
    written(record)
    assert "the catalog places it under no root" in caplog.text


def test_what_the_check_counted_is_said_after_what_the_walk_did(store: Store, tmp_path: Path, records: Mock) -> None:
    """The outcome says the licenses' results after the items', in the words *Refresh License* uses.

    **Test steps:**

    * have the check count three licenses changed at the store and one matching it
    * run the scan over nothing new
    * verify the outcome says the items, then the licenses
    """
    due(store, "a/info.rehu")
    job = job_of(store, target(tmp_path))
    records.side_effect = lambda _username, _coordinator, counts, _written: (
        counts.update({LicenseRefreshResult.DIFFERENT: 3, LicenseRefreshResult.MATCHED: 1}) or records.return_value
    )

    job.run(Mock(spec=JobControl))

    assert job.outcome == JobOutcome(
        "0 added, 0 already there; licenses: 3 changed at the store, 1 matching the store's text"
    )


def test_the_license_counts_come_back_with_the_scan(store: Store, tmp_path: Path, records: Mock) -> None:
    """The counts survive a restart with the rest of the scan's.

    **Test steps:**

    * run a scan whose check counted a license
    * restore a bare job from its state
    * verify the restored job reports the same outcome
    """
    due(store, "a/info.rehu")
    records.side_effect = lambda _username, _coordinator, counts, _written: (
        counts.update({LicenseRefreshResult.EDITED: 2}) or records.return_value
    )
    original = job_of(store, target(tmp_path))
    original.run(Mock(spec=JobControl))

    restored = LibraryScanJob(lambda key: store.site if key == "fab" else None)
    restored.restore_state(original.capture_state())

    assert (
        restored.outcome
        == original.outcome
        == JobOutcome("0 added, 0 already there; licenses: 2 edited, unlike the store's")
    )


def test_a_scan_saved_before_the_license_counts_restores_with_none(store: Store, tmp_path: Path) -> None:
    """A state with no license counts is a scan that checked none.

    **Test steps:**

    * restore a bare job from a state of a scan's counts with no ``licenses``
    * verify its outcome says only the items
    """
    original = job_of(store, target(tmp_path))
    original.run(Mock(spec=JobControl))
    state = original.capture_state()
    state["counts"] = {"added": 1, "present": 2, "gone": 0}

    restored = LibraryScanJob(lambda key: store.site if key == "fab" else None)
    restored.restore_state(state)

    assert restored.outcome == JobOutcome("1 added, 2 already there")


@pytest.mark.parametrize(
    "licenses",
    [
        pytest.param([], id="not-a-mapping"),
        pytest.param({"NO_SUCH_RESULT": 1}, id="an-unknown-result"),
        pytest.param({"EDITED": "1"}, id="a-count-not-a-number"),
        pytest.param({"EDITED": True}, id="a-count-that-is-a-flag"),
    ],
)
def test_license_counts_this_class_did_not_write_are_refused(licenses: object) -> None:
    """A queue file someone edited is refused rather than restored half-built.

    **Test steps:**

    * restore a bare job from a state whose license counts are mistyped
    * verify it is refused
    """
    state = {
        "site": "fab",
        "root": str(ROOT_ID),
        "root_label": "Assets",
        "root_file": "r.rehuroot",
        "cache": "c.rehudb",
        "counts": {"added": 0, "present": 0, "gone": 0, "licenses": licenses},
    }

    with raises(ValueError):
        LibraryScanJob(lambda _key: None).restore_state(state)


def test_a_store_that_does_not_answer_the_check_makes_the_scan_wait(store: Store, tmp_path: Path) -> None:
    """A text that cannot be read ends the pass as a listing that cannot be read ends the walk: the scan waits, and the
    next run asks the cache again.

    **Test steps:**

    * have the cache name an address whose text the store does not answer for
    * run the scan
    * verify it waits with the store's reason
    """
    due(store)
    store.session.read_license.side_effect = StoreOfflineError("Fab does not answer.")

    with raises(JobWaiting, match="Fab does not answer."):
        job_of(store, target(tmp_path)).run(Mock(spec=JobControl))


def test_a_scan_that_stops_before_the_check_asks_the_cache_nothing(store: Store, tmp_path: Path) -> None:
    """A walk that pauses never reaches the check, which the next run does from the cache.

    **Test steps:**

    * make the session's first question meet a challenge
    * run the scan
    * verify it paused and the cache was asked nothing about licenses
    """
    store.session.check.side_effect = StorePausedError("Fab asks for a challenge.", "https://fab.example/challenge")

    with raises(JobPaused):
        job_of(store, target(tmp_path)).run(Mock(spec=JobControl))

    store.cache.license_urls.assert_not_called()


@pytest.mark.usefixtures("records")
def test_the_persona_is_offered_to_a_drop_between_two_records(store: Store, tmp_path: Path) -> None:
    """A check of thousands of records must not keep a dropped URL waiting: the persona is given up between two
    records as it is between two items.

    **Test steps:**

    * have the cache name two due records, and list nothing new
    * run the scan
    * verify the persona was offered before the read and before each record
    """
    due(store, "a/info.rehu", "b/info.rehu")

    job_of(store, target(tmp_path)).run(Mock(spec=JobControl))

    assert store.lease.yield_if_wanted.call_count == 3


def test_a_root_removed_during_the_check_pauses_it_before_the_next_record(
    store: Store, tmp_path: Path, records: Mock
) -> None:
    """The check stops writing where no catalog lists the records, as the walk does.

    **Test steps:**

    * have the cache name two due records, the catalog losing the root as the first is checked
    * run the scan
    * verify it paused naming the root, and the second record was not checked
    """
    due(store, "a/info.rehu", "b/info.rehu")
    records.return_value.check.side_effect = lambda *_: setattr(store.cache.roots, "return_value", ())

    with raises(JobPaused, match="Assets was removed from the catalog"):
        job_of(store, target(tmp_path)).run(Mock(spec=JobControl))

    assert records.return_value.check.call_count == 1


@pytest.mark.parametrize(
    "paths",
    [
        pytest.param(("a/info.rehu", "b/info.rehu"), id="before-the-next-record"),
        pytest.param(("a/info.rehu",), id="after-the-last-record"),
    ],
)
def test_a_root_gone_quiet_during_the_check_makes_the_scan_wait(
    store: Store, tmp_path: Path, records: Mock, paths: tuple[str, ...]
) -> None:
    """A share that drops mid-check is waited for, never counted record by record: once a record is out of reach the
    root is asked, and a root that does not answer waits the scan -- after the last record too, so the run does not end
    done with its records unchecked.

    **Test steps:**

    * have the cache name the due records, the first counted out of reach and the root then not answering
    * run the scan
    * verify it waits, and no record after the first was checked
    """
    due(store, *paths)
    counts: list[Any] = []
    records.side_effect = lambda _username, _coordinator, licenses, _written: (
        counts.append(licenses) or records.return_value
    )

    def out_of_reach(*_: object) -> bool:
        counts[0][LicenseRefreshResult.OFFLINE] += 1
        store.writer.root_folder.side_effect = JobWaiting("Waiting for the root: nas does not answer.", 60.0)
        return False

    records.return_value.check.side_effect = out_of_reach

    with raises(JobWaiting, match="nas does not answer"):
        job_of(store, target(tmp_path)).run(Mock(spec=JobControl))

    assert records.return_value.check.call_count == 1


def test_a_record_out_of_reach_under_a_root_that_answers_does_not_stop_the_check(
    store: Store, tmp_path: Path, records: Mock
) -> None:
    """One record that cannot be reached is counted, and the rest are still checked.

    **Test steps:**

    * have the cache name two due records, the first counted out of reach, the root answering
    * run the scan
    * verify both records were checked
    """
    due(store, "a/info.rehu", "b/info.rehu")
    counts: list[Any] = []
    records.side_effect = lambda _username, _coordinator, licenses, _written: (
        counts.append(licenses) or records.return_value
    )
    records.return_value.check.side_effect = lambda *_: counts[0].update({LicenseRefreshResult.OFFLINE: 1})

    job_of(store, target(tmp_path)).run(Mock(spec=JobControl))

    assert records.return_value.check.call_count == 2
