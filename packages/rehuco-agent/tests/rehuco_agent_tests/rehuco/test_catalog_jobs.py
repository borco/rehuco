"""Tests for CatalogJobs: the jobs one open catalog put on the task queue, and the moment each ended (#717).

The queue is real and its cache a mock, so a clear runs on the worker over nothing.
"""

from pathlib import Path
from unittest.mock import MagicMock
from uuid import UUID, uuid4

from pytestqt.qtbot import QtBot
from rehuco_agent.rehuco.catalog_jobs import CatalogJobs
from rehuco_core import (
    PRIORITY_BACKGROUND,
    PRIORITY_DEFAULT,
    ClearCatalogRootJob,
    RemoveCatalogRootJob,
    ScanCatalogRootJob,
    TaskQueue,
)

from .test_catalog_docks import (  # noqa: F401  # pylint: disable=unused-import
    TUTORIALS,
    GateJob,
    fixture_cache,
    fixture_queue,
)

CACHE: Path = Path("/fake/cache.sqlite")
ROOT_ID: UUID = uuid4()


def test_a_clear_that_ended_is_announced_once_and_a_removal_never(
    qtbot: QtBot, queue: TaskQueue, cache: MagicMock
) -> None:
    """The jobs an end is said of are the scans and the clears; a removal beside them is followed and not announced.

    **Test steps:**

    * enqueue a removal and then a clear of one root, and wait for what is announced
    * verify one announcement carrying the clear alone, and that the clear reached the cache
    """
    jobs = CatalogJobs(queue)
    clear = ClearCatalogRootJob(CACHE, ROOT_ID, root_label="tutorials")

    with qtbot.waitSignal(jobs.ended, timeout=10_000) as announced:
        jobs.enqueue(RemoveCatalogRootJob(CACHE, uuid4(), root_label="other"), TUTORIALS)
        jobs.enqueue(clear, TUTORIALS)

    assert announced.args is not None
    assert announced.args[0] == [clear]
    cache.clear_root.assert_called_once_with(ROOT_ID)
    jobs.detach()


def test_a_scan_asked_for_twice_is_queued_once(qtbot: QtBot, queue: TaskQueue) -> None:
    """A scan of a folder that is already waiting is not asked again, so one root never has two waiting.

    **Test steps:**

    * hold the queue and enqueue a scan of a root twice
    * verify the queue holds the gate and one scan
    """
    jobs = CatalogJobs(queue)
    gate = GateJob()
    queue.enqueue(gate)
    assert gate.entered.wait(10)
    for _ in range(2):
        jobs.enqueue(ScanCatalogRootJob(CACHE, ROOT_ID, TUTORIALS, root_label="tutorials"), TUTORIALS)

    assert len(queue.jobs()) == 2

    gate.let_finish()
    qtbot.waitUntil(lambda: all(status.state.value in ("done", "failed") for status in queue.jobs()), timeout=10_000)
    jobs.detach()


def test_a_forgotten_job_is_not_announced(qtbot: QtBot, queue: TaskQueue, cache: MagicMock) -> None:
    """Once the catalog's file is closed, what it enqueued says nothing when it ends.

    **Test steps:**

    * hold the queue, enqueue a clear, forget the jobs, and release the queue
    * verify the clear ran and nothing was announced
    """
    jobs = CatalogJobs(queue)
    gate = GateJob()
    queue.enqueue(gate)
    assert gate.entered.wait(10)
    jobs.enqueue(ClearCatalogRootJob(CACHE, ROOT_ID, root_label="tutorials"), TUTORIALS)
    jobs.forget()

    with qtbot.assertNotEmitted(jobs.ended, wait=300):
        gate.let_finish()
        qtbot.waitUntil(lambda: cache.clear_root.called, timeout=10_000)
    jobs.detach()


def test_the_end_of_a_scan_found_in_the_queue_is_heard(qtbot: QtBot, queue: TaskQueue) -> None:
    """A scan restored after a restart, asked for again, is tracked, so the catalog reads its rows when it ends (#766).

    **Test steps:**

    * hold the queue and queue a scan the catalog did not ask for
    * ask the catalog for the same scan at a more urgent priority
    * verify one row took that priority, then cancel it and verify the catalog said it ended
    """
    gate = GateJob()
    queue.enqueue(gate)
    assert gate.entered.wait(10)
    restored = ScanCatalogRootJob(CACHE, ROOT_ID, TUTORIALS, root_label="tutorials")
    restored.priority = PRIORITY_BACKGROUND
    serial = queue.enqueue(restored)
    jobs = CatalogJobs(queue)
    asked = ScanCatalogRootJob(CACHE, ROOT_ID, TUTORIALS, root_label="tutorials")
    asked.priority = PRIORITY_DEFAULT

    jobs.enqueue(asked, TUTORIALS)

    assert [(status.serial, status.priority) for status in queue.jobs()[1:]] == [(serial, PRIORITY_DEFAULT)]
    with qtbot.waitSignal(jobs.ended, timeout=10_000) as announced:
        queue.cancel(serial)
    assert announced.args is not None
    assert announced.args[0] == [restored]
    gate.let_finish()
    jobs.detach()
