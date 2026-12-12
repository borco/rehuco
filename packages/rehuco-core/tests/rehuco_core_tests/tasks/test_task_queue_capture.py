"""Tests for a running job handing its state over from its own run (#736).

Kept apart from `test_task_queue.py`, whose listener and fixtures it imports, so that module does not grow: the subject
is one seam, :meth:`~rehuco_core.JobControl.capture`, and who hears it.
"""

import logging
from threading import Event
from typing import Any, Final

import pytest
from pytest import fixture
from rehuco_core import (
    JobControl,
    JobState,
    JobStatus,
    PersistingTaskQueueListener,
    TaskJobBase,
    TaskQueue,
    TaskQueueItem,
)

from .test_task_queue import (  # noqa: F401  # pylint: disable=unused-import
    TIMEOUT,
    RecordingListener,
    listener_fixture,
    queue_fixture,
    wait_for_state,
)

CURSOR: Final = 3
"""How far the capturing job below has got when it hands its state over."""

UNITS: Final = 10
"""How far it says it will go."""


# region Sample classes


class CapturingJob(TaskJobBase):
    """A job that gets a little way, hands its state over, and waits to be let go.

    Held twice, so a test can act before the capture (:attr:`go`) and after it (:attr:`release`).

    :param label: the job's label.
    """

    resumes_where_it_stopped = True

    def __init__(self, label: str = "capturing") -> None:
        super().__init__()
        self.label = label
        self.cursor = 0
        self.answer: bool | None = None
        """What the engine answered the capture with; ``None`` before it was asked."""
        self.entered: Final = Event()
        self.go: Final = Event()
        self.captured: Final = Event()
        self.release: Final = Event()

    def run(self, control: JobControl) -> None:
        """Announce, wait, move the cursor on, hand the state over, then wait again.

        :param control: the engine's face to this job.
        """
        self.entered.set()
        self.go.wait(TIMEOUT)
        self.cursor = CURSOR
        control.report(CURSOR, UNITS)
        self.answer = control.capture()
        self.captured.set()
        self.release.wait(TIMEOUT)


class PersistedCapturingJob(CapturingJob):
    """The capturing job, written down: its state is its cursor."""

    kind = "capturing"

    def validate(self) -> str | None:
        """Accept every start.

        :returns: ``None``.
        """
        return None

    def capture_state(self) -> dict[str, Any]:
        """Hand over the cursor.

        :returns: the state to write down.
        """
        return {"cursor": self.cursor}

    def restore_state(self, state: dict[str, Any]) -> None:
        """Take the cursor back.

        :param state: what :meth:`capture_state` wrote.
        """
        self.cursor = int(state["cursor"])


class KeepingListener(RecordingListener):
    """A listener that keeps the queue on disk: it writes the queue down each time it hears a capture.

    :param queue: the queue it writes down.
    """

    def __init__(self, queue: TaskQueue) -> None:
        super().__init__()
        self.__queue: Final = queue
        self.captured: Final[list[JobStatus]] = []
        self.written: Final[list[tuple[TaskQueueItem, ...]]] = []
        self.wrote = True
        """What it answers a capture with: whether the queue is on disk."""
        self.broken = False
        """Whether it fails outright when told of a capture."""

    def job_captured(self, status: JobStatus) -> bool:
        """Record the capture, and what the queue would write down at that moment.

        :param status: the job as it now is.
        :returns: :attr:`wrote`.
        :raises OSError: :attr:`broken` is set.
        """
        self.captured.append(status)
        if self.broken:
            raise OSError("the disk is full")
        self.written.append(self.__queue.serialize())
        return self.wrote


# endregion


@fixture(name="keeping")
def keeping_fixture(queue: TaskQueue) -> KeepingListener:
    """A listener keeping the queue under test on disk, attached.

    :param queue: the queue under test.
    :returns: the listener.
    """
    keeping = KeepingListener(queue)
    queue.add_listener(keeping)
    return keeping


# region Capturing a running job


def test_a_listener_keeping_the_queue_is_one_and_a_plain_one_is_not() -> None:
    """Only the listener that keeps the queue on disk is told of a capture: the engine asks which it is.

    **Test steps:**

    * check a keeping listener satisfies the protocol and a plain recording one does not
    """
    assert isinstance(KeepingListener(TaskQueue()), PersistingTaskQueueListener)
    assert not isinstance(RecordingListener(), PersistingTaskQueueListener)


def test_a_running_job_s_capture_is_what_the_queue_writes_down(queue: TaskQueue, keeping: KeepingListener) -> None:
    """A state a running job hands over is written as that job, with the progress of the same moment, while it still
    runs -- not the state it was enqueued with.

    **Test steps:**

    * enqueue a written-down job, let it move its cursor on and capture, and hold it there
    * verify the listener keeping the queue heard the capture, and wrote the job running at its new cursor and progress
    * verify the queue writes the same while the job still runs, then let it go
    """
    job = PersistedCapturingJob()
    serial = queue.enqueue(job)
    job.go.set()
    assert job.captured.wait(TIMEOUT)

    try:
        assert [status.serial for status in keeping.captured] == [serial]
        ((item,),) = keeping.written
        assert (item["job_state"], item["state"], item.get("done"), item.get("total")) == (
            JobState.RUNNING.value,
            {"cursor": CURSOR},
            CURSOR,
            UNITS,
        )
        assert queue.serialize() == (item,)
        assert job.answer is True
    finally:
        job.release.set()
    assert wait_for_state(keeping, serial, JobState.DONE)


def test_a_listener_that_does_not_keep_the_queue_is_not_told(
    queue: TaskQueue, listener: RecordingListener, caplog: pytest.LogCaptureFixture
) -> None:
    """A capture changes no row, so a listener that only draws rows is never told -- and is not called and failed.

    **Test steps:**

    * attach a plain recording listener, and run a written-down job that captures
    * verify the job finished and nothing was logged as a failing listener
    """
    job = PersistedCapturingJob()
    job.go.set()
    job.release.set()

    with caplog.at_level(logging.ERROR):
        serial = queue.enqueue(job)
        assert wait_for_state(listener, serial, JobState.DONE)

    assert job.captured.is_set()
    assert job.answer is True
    assert not caplog.records


def test_a_job_that_is_not_written_down_captures_nothing(queue: TaskQueue, keeping: KeepingListener) -> None:
    """A job that opted out of being written down may still ask; nothing is captured or announced.

    **Test steps:**

    * run a job that is not persistable and captures
    * verify it finished and the listener keeping the queue heard nothing
    """
    job = CapturingJob()
    job.go.set()
    job.release.set()

    serial = queue.enqueue(job)

    assert wait_for_state(keeping, serial, JobState.DONE)
    assert not keeping.captured
    assert job.answer is True


def test_a_job_removed_while_running_is_not_captured(queue: TaskQueue, keeping: KeepingListener) -> None:
    """A job whose row is gone is no longer written down, so its capture is neither taken nor announced.

    **Test steps:**

    * start a written-down job and hold it before it captures
    * remove it, then let it capture and finish
    * verify the listener keeping the queue heard no capture
    """
    job = PersistedCapturingJob()
    queue.enqueue(job)
    assert job.entered.wait(TIMEOUT)

    queue.remove(queue.jobs()[0].serial)
    job.go.set()
    job.release.set()

    assert job.captured.wait(TIMEOUT)
    assert not keeping.captured
    assert job.answer is True
    assert queue.wait_until_idle()


def test_a_queue_that_could_not_be_written_is_said_to_the_job(queue: TaskQueue, keeping: KeepingListener) -> None:
    """A job is told when the listener keeping the queue could not write it, so it can wait rather than make
    something a crash would not find named.

    **Test steps:**

    * make the listener keeping the queue answer that it wrote nothing, and run a written-down job that captures
    * verify the listener was told and the job was answered ``False``
    """
    keeping.wrote = False
    job = PersistedCapturingJob()
    job.go.set()
    job.release.set()

    serial = queue.enqueue(job)

    assert wait_for_state(keeping, serial, JobState.DONE)
    assert len(keeping.captured) == 1
    assert job.answer is False


def test_a_keeper_that_fails_counts_as_not_written(
    queue: TaskQueue, keeping: KeepingListener, caplog: pytest.LogCaptureFixture
) -> None:
    """A listener keeping the queue that fails while being told wrote nothing: the failure is logged, as any
    listener's is, and the job is answered ``False``.

    **Test steps:**

    * make the listener keeping the queue raise when told of a capture, and run a written-down job that captures
    * verify the job finished, was answered ``False``, and the failing listener was logged
    """
    keeping.broken = True
    job = PersistedCapturingJob()
    job.go.set()
    job.release.set()

    with caplog.at_level(logging.ERROR):
        serial = queue.enqueue(job)
        assert wait_for_state(keeping, serial, JobState.DONE)

    assert job.answer is False
    assert "listener failed" in caplog.text


# endregion
