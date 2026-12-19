"""Tests for what counts as work already in the queue (#766)."""

# Test names describe the row found; docstrings carry the steps.
from collections.abc import Generator
from datetime import timedelta
from pathlib import Path
from typing import Final
from uuid import UUID

from pytest import fixture, mark, param
from rehuco_agent.tasks import AlreadyQueued
from rehuco_core import (
    PRIORITY_BACKGROUND,
    PRIORITY_DEFAULT,
    PRIORITY_URGENT,
    GenerateChecksumsJob,
    ScanCatalogRootJob,
    TaskJob,
    TaskQueue,
    VerifyChecksumsJob,
)

from rehuco_agent_tests.documents.test_checksum_actions import GATE_LABEL, GATE_TIMEOUT, GateJob

CACHE: Final = Path.cwd() / "fake" / "cache.rehudb"
ROOT: Final = Path.cwd() / "fake" / "root"
ROOT_ID: Final = UUID("a41b9c3d-0000-4000-8000-000000000001")
RECORD: Final = ROOT / "Sculpting" / "info.rehu"


# region Sample classes


@fixture(name="queue")
def fixture_queue() -> Generator[TaskQueue]:
    """A real queue whose worker is held by a gate, so no job a test queues ever starts: the gate gives way to
    nobody, a job of priority 0 included."""
    queue = TaskQueue()
    gate = GateJob()
    queue.enqueue(gate)
    assert gate.entered.wait(GATE_TIMEOUT), "the gate job never reached the worker"
    yield queue
    gate.let_finish()
    queue.shutdown()


def held(queue: TaskQueue, job: TaskJob) -> int:
    """Queue ``job`` behind the gate, where it waits."""
    return queue.enqueue(job)


def scan(cache: Path = CACHE, folder: Path = ROOT, label: str = "tutorials") -> ScanCatalogRootJob:
    """A root scan over ``folder``."""
    return ScanCatalogRootJob(cache, ROOT_ID, folder, root_label=label)


# endregion


# region AlreadyQueued tests


def test_a_whole_record_run_is_found_by_the_record_whatever_its_label(queue: TaskQueue) -> None:
    """The import wizard and a document label one record differently.

    **Test steps:**

    * hold an import's check labeled one way
    * look for a document's verify of the same record labeled another
    * verify it is found
    """
    serial = held(queue, VerifyChecksumsJob(RECORD, label="Verify checksums - Sculpting"))

    assert AlreadyQueued.find(queue, VerifyChecksumsJob(RECORD, label="Verify checksums - Sculpting/")) == serial


@mark.parametrize(
    "asked",
    [
        param(GenerateChecksumsJob(RECORD), id="another kind of run"),
        param(VerifyChecksumsJob(ROOT / "Other" / "info.rehu"), id="another record"),
        param(VerifyChecksumsJob(RECORD, only=("a.mp4",)), id="a selection"),
    ],
)
def test_a_run_that_is_not_the_same_work_is_not_found(queue: TaskQueue, asked: TaskJob) -> None:
    """Only the same kind of whole run over the same record is one.

    **Test steps:**

    * hold a whole verify
    * look for a different piece of work
    * verify nothing is found
    """
    held(queue, VerifyChecksumsJob(RECORD))

    assert AlreadyQueued.find(queue, asked) is None


def test_a_full_verify_is_not_met_by_one_that_skips_the_recently_checked(queue: TaskQueue) -> None:
    """A full verify is always a full verify; a request for the old ones alone is met by a full one.

    **Test steps:**

    * hold a verify that skips what was checked in the last days
    * verify a full verify of the record finds nothing, and another skipping one finds the row
    * hold the full verify too and verify a skipping one now finds that newer row
    """
    skipping = held(queue, VerifyChecksumsJob(RECORD, stale_after=timedelta(days=30)))

    assert AlreadyQueued.find(queue, VerifyChecksumsJob(RECORD)) is None
    assert AlreadyQueued.find(queue, VerifyChecksumsJob(RECORD, stale_after=timedelta(days=30))) == skipping

    full = held(queue, VerifyChecksumsJob(RECORD))

    assert AlreadyQueued.find(queue, VerifyChecksumsJob(RECORD, stale_after=timedelta(days=30))) == full


def test_a_selection_in_the_queue_does_not_stand_for_a_whole_run(queue: TaskQueue) -> None:
    """A run over some files leaves the rest unchecked.

    **Test steps:**

    * hold a selection verify
    * look for the whole record's verify
    * verify nothing is found
    """
    held(queue, VerifyChecksumsJob(RECORD, only=("a.mp4",)))

    assert AlreadyQueued.find(queue, VerifyChecksumsJob(RECORD)) is None


def test_a_scan_is_found_by_cache_root_and_folder_not_by_label(queue: TaskQueue) -> None:
    """A root renamed in the catalog is still the same scan.

    **Test steps:**

    * hold a scan labeled one way
    * look for the same cache, root and folder labeled another
    * verify it is found
    """
    serial = held(queue, scan(label="old"))

    assert AlreadyQueued.find(queue, scan(label="new")) == serial


@mark.parametrize(
    "asked",
    [
        param(scan(cache=CACHE.with_name("other.rehudb")), id="another cache"),
        param(scan(folder=ROOT / "moved"), id="another folder"),
    ],
)
def test_a_scan_of_another_cache_or_folder_is_not_found(queue: TaskQueue, asked: TaskJob) -> None:
    """Each of the three names must match.

    **Test steps:**

    * hold a scan
    * look for one differing in one of the three
    * verify nothing is found
    """
    held(queue, scan())

    assert AlreadyQueued.find(queue, asked) is None


def test_the_newest_matching_scan_takes_the_request(queue: TaskQueue) -> None:
    """The scan queued after a clear is the one later requests join (#717).

    **Test steps:**

    * hold two scans of one root
    * look for another
    * verify the second is found
    """
    held(queue, scan())
    newest = held(queue, scan())

    assert AlreadyQueued.find(queue, scan()) == newest


def test_asking_again_lowers_the_number_of_the_row_there(queue: TaskQueue) -> None:
    """No row is added, and the one there takes the lower of the two numbers.

    **Test steps:**

    * hold a background scan
    * ask again for it at the default priority, then at a higher number
    * verify one row, at the default priority
    """
    job = scan()
    job.priority = PRIORITY_BACKGROUND
    held(queue, job)
    urgent = scan()
    urgent.priority = PRIORITY_DEFAULT

    assert AlreadyQueued.ask_again(queue, urgent)
    urgent.priority = PRIORITY_BACKGROUND
    assert AlreadyQueued.ask_again(queue, urgent)

    assert [status.priority for status in queue.jobs() if status.label != GATE_LABEL] == [PRIORITY_DEFAULT]


def test_a_finished_row_is_asked_for_again_as_a_new_one(queue: TaskQueue) -> None:
    """A canceled run stands for nothing.

    **Test steps:**

    * hold a verify and cancel it
    * ask again at an urgent priority
    * verify the answer is to queue a new one
    """
    serial = held(queue, VerifyChecksumsJob(RECORD))
    queue.cancel(serial)
    job = VerifyChecksumsJob(RECORD)
    job.priority = PRIORITY_URGENT

    assert not AlreadyQueued.ask_again(queue, job)


def test_joining_a_row_names_the_job_that_took_the_request(queue: TaskQueue) -> None:
    """A surface that shows what its runs found follows the job it joined.

    **Test steps:**

    * hold a check of a record, then join it with another check of the same record
    * verify the held job is the one named, and its row took the lower priority
    * join with a check of another record: verify there is nothing to join
    """
    waiting = VerifyChecksumsJob(RECORD)
    serial = held(queue, waiting)
    asked = VerifyChecksumsJob(RECORD)
    asked.priority = PRIORITY_URGENT

    assert AlreadyQueued.join(queue, asked) is waiting
    assert next(status for status in queue.jobs() if status.serial == serial).priority == PRIORITY_URGENT
    assert AlreadyQueued.join(queue, VerifyChecksumsJob(ROOT / "Other" / "info.rehu")) is None


# endregion
