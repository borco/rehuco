"""Tests for how a failed job is logged (#719): a failure the code expects is one line, a bug keeps its traceback.

Kept apart from `test_task_queue.py`, whose fakes and fixtures it imports, because that module is past its size cap.
"""

import logging
from collections.abc import Callable
from typing import Final

import pytest
from rehuco_core import JobControl, JobFailed, JobState, TaskQueue

from .test_task_queue import (  # noqa: F401  # pylint: disable=unused-import
    TIMEOUT,
    GatedJob,
    RecordingJob,
    RecordingListener,
    SampleJob,
    listener_fixture,
    queue_fixture,
    settles_fixture,
    wait_for_state,
)

LABEL: Final = "raising"
"""The label of every job below, which its failure line names."""


class RaisingJob(SampleJob):
    """A job that raises the exception it was given, having done nothing.

    :param error: what its run raises.
    """

    def __init__(self, error: Exception) -> None:
        super().__init__(LABEL)
        self.__error: Final = error

    def run(self, control: JobControl) -> None:
        """Raise the error.

        :param control: unused; the failure happens before any work would.
        :raises Exception: the error it was given, always.
        """
        del control
        raise self.__error


def failure_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """The records the engine wrote about a failed job.

    :param caplog: pytest's log capture.
    :returns: every record whose message starts as a failure line does.
    """
    return [record for record in caplog.records if record.getMessage().startswith("Task failed:")]


@pytest.mark.parametrize(
    ("error", "row"),
    [
        (PermissionError("Access is denied"), "PermissionError: Access is denied"),
        (
            JobFailed("The root this record moves to is not mapped on this machine."),
            "JobFailed: The root this record moves to is not mapped on this machine.",
        ),
    ],
)
def test_a_failure_the_code_expects_is_one_line_without_a_traceback(
    queue: TaskQueue,
    listener: RecordingListener,
    caplog: pytest.LogCaptureFixture,
    error: Exception,
    row: str,
) -> None:
    """An ``OSError`` -- the disk refusing -- or a ``JobFailed`` -- the job refusing -- is a result, not a crash: one
    ERROR line naming the job and the message, no traceback; the row failed with the message.

    **Test steps:**

    * enqueue a job raising the expected failure, with error-level capture on
    * wait for it to be reported failed
    * verify one ERROR record names the job and the message and carries no exception
    * verify the row's message is the failure's type and message
    """
    with caplog.at_level(logging.ERROR):
        serial = queue.enqueue(RaisingJob(error))
        assert wait_for_state(listener, serial, JobState.FAILED)

    records = failure_records(caplog)
    assert [(record.levelno, record.getMessage(), record.exc_info) for record in records] == [
        (logging.ERROR, f"Task failed: {LABEL} -- {error}", None)
    ]
    assert [status.message for status in queue.jobs() if status.serial == serial] == [row]


def test_a_bug_keeps_its_traceback(
    queue: TaskQueue, listener: RecordingListener, caplog: pytest.LogCaptureFixture
) -> None:
    """Any other exception is a bug in rehuco: logged at ERROR with its traceback, to be fixed, never quieted; the row
    failed with the message.

    **Test steps:**

    * enqueue a job raising a ``TypeError``, with error-level capture on
    * wait for it to be reported failed
    * verify one ERROR record names the job and carries the exception
    * verify the row's message is the exception's type and message
    """
    bug = TypeError("unsupported operand")
    with caplog.at_level(logging.ERROR):
        serial = queue.enqueue(RaisingJob(bug))
        assert wait_for_state(listener, serial, JobState.FAILED)

    records = failure_records(caplog)
    assert [(record.levelno, record.getMessage()) for record in records] == [(logging.ERROR, f"Task failed: {LABEL}")]
    exc_info = records[0].exc_info
    assert exc_info is not None
    assert exc_info[1] is bug
    assert [status.message for status in queue.jobs() if status.serial == serial] == ["TypeError: unsupported operand"]


def test_a_job_still_queued_is_failed_at_once_while_another_runs(
    queue: TaskQueue, settles: Callable[[Callable[[], bool]], None]
) -> None:
    """A cause its enqueuer found before the job ran shows at once rather than when its turn comes, kept and retryable
    like any failure (#739).

    **Test steps:**

    * hold one job running, enqueue another, and fail that with a sentence
    * verify it is failed with the sentence while the first still runs, and never ran
    * let the first go, retry the other, and verify it ran
    """
    order: list[str] = []
    held, waiting = GatedJob(), RecordingJob("waiting", order)
    queue.enqueue(held)
    assert held.entered.wait(TIMEOUT)
    serial = queue.enqueue(waiting)

    assert queue.fail(serial, "Its root's file could not be written.")

    failed = queue.jobs()[1]
    assert (failed.state, failed.message) == (JobState.FAILED, "Its root's file could not be written.")
    assert queue.jobs()[0].state is JobState.RUNNING
    held.release.set()
    settles(lambda: queue.jobs()[0].state is JobState.DONE)
    assert not order
    queue.retry(serial)
    settles(lambda: queue.jobs()[1].state is JobState.DONE)
    assert order == ["waiting"]


def test_a_job_no_longer_queued_is_not_failed_from_outside(queue: TaskQueue) -> None:
    """A job that started meets the cause itself, and one the queue does not hold has nothing to fail.

    **Test steps:**

    * hold a job running and fail it, then fail a serial that was never given
    * verify both answer that nothing was done, and the job still runs
    """
    held = GatedJob()
    serial = queue.enqueue(held)
    assert held.entered.wait(TIMEOUT)

    assert not queue.fail(serial, "Too late.")
    assert not queue.fail(serial + 1, "Nobody.")

    assert queue.jobs()[0].state is JobState.RUNNING
    held.release.set()
