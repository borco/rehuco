"""Tests for what a queue does for a job that holds something while its row is in the queue (#744).

A move reserves its place when it is queued: its enqueuer has the queue written before the reservation is made
(:meth:`~rehuco_core.TaskQueue.keep`), and the job gives the place back when its finished row is cleared
(:class:`~rehuco_core.ReleasableTaskJob`). Kept apart from `test_task_queue.py`, whose fakes and fixtures it imports,
because that module is past its size cap.
"""

import logging
from typing import Final

from pytest import LogCaptureFixture, fixture, mark
from rehuco_core import JobControl, JobState, ReleasableTaskJob, TaskQueue

from .test_task_queue import (  # noqa: F401  # pylint: disable=unused-import
    RecordingJob,
    RecordingListener,
    listener_fixture,
    queue_fixture,
    wait_for_state,
)
from .test_task_queue_abandon import busy_fixture  # noqa: F401  # pylint: disable=unused-import
from .test_task_queue_capture import KeepingListener, PersistedCapturingJob

# region Sample classes


class HoldingJob(RecordingJob):
    """A job that runs to completion, or fails, and counts how often it was told to give back what it holds.

    :param label: the job's label.
    :param fails: whether running it fails.
    :param release_fails: whether being told raises.
    """

    def __init__(self, label: str = "holding", *, fails: bool = False, release_fails: bool = False) -> None:
        super().__init__(label)
        self.released = 0
        self.__fails: Final = fails
        self.__release_fails: Final = release_fails

    def run(self, control: JobControl) -> None:
        """Run to completion, or fail.

        :param control: the engine's face to this job.
        :raises RuntimeError: when built to fail.
        """
        super().run(control)
        if self.__fails:
            raise RuntimeError("it went wrong")

    def release(self) -> None:
        """Count the call.

        :raises RuntimeError: when built to fail being told.
        """
        self.released += 1
        if self.__release_fails:
            raise RuntimeError("nothing could be given back")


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


# region Giving back on removal


def test_a_job_with_the_method_is_one_and_a_plain_job_is_not() -> None:
    """The protocol is structural: having ``release`` is what opts a job in.

    **Test steps:**

    * check a job with the method against the protocol, then one without
    """
    assert isinstance(HoldingJob(), ReleasableTaskJob)
    assert not isinstance(RecordingJob("plain"), ReleasableTaskJob)


@mark.parametrize("fails", [False, True], ids=["done", "failed"])
def test_a_finished_job_removed_is_told_to_give_back_once(
    queue: TaskQueue, listener: RecordingListener, fails: bool
) -> None:
    """A finished row cleared tells its job to give back what it holds, once, whether it succeeded or failed.

    **Test steps:**

    * run a holding job to its end, and check it was not told while its row stayed
    * remove its row, then remove it again
    * check it was told once
    """
    job = HoldingJob(fails=fails)
    serial = queue.enqueue(job)
    assert wait_for_state(listener, serial, JobState.FAILED if fails else JobState.DONE)
    assert job.released == 0

    queue.remove(serial)
    queue.remove(serial)

    assert job.released == 1


def test_a_finished_job_that_holds_nothing_is_removed_quietly(
    queue: TaskQueue, listener: RecordingListener, caplog: LogCaptureFixture
) -> None:
    """A finished job without ``release`` holds nothing, so its row goes with nothing to tell and nothing logged.

    **Test steps:**

    * run a plain job to its end, and remove its row
    * check the queue no longer holds it, and nothing was logged
    """
    serial = queue.enqueue(RecordingJob("plain"))
    assert wait_for_state(listener, serial, JobState.DONE)

    with caplog.at_level(logging.WARNING):
        queue.remove(serial)

    assert queue.job(serial) is None
    assert not caplog.records


@mark.usefixtures("busy")
def test_an_unfinished_job_removed_is_not_told_to_give_back(queue: TaskQueue) -> None:
    """A job removed before it finished is given up on (:class:`~rehuco_core.AbandonableTaskJob`), not released.

    **Test steps:**

    * enqueue a holding job behind a running one, and remove it
    * check it was never told to give back
    """
    job = HoldingJob()
    serial = queue.enqueue(job)

    queue.remove(serial)

    assert job.released == 0


def test_a_job_that_fails_to_give_back_is_logged_and_removed(
    queue: TaskQueue, listener: RecordingListener, caplog: LogCaptureFixture
) -> None:
    """What a job raises while giving back is logged; its row still goes.

    **Test steps:**

    * run a holding job that fails to give back, and remove its row
    * check the failure was logged naming the job, and the queue no longer holds it
    """
    job = HoldingJob("Moving Intro", release_fails=True)
    serial = queue.enqueue(job)
    assert wait_for_state(listener, serial, JobState.DONE)

    with caplog.at_level(logging.ERROR):
        queue.remove(serial)

    assert job.released == 1
    assert "Moving Intro could not give back what it held." in caplog.text
    assert queue.job(serial) is None


# endregion

# region Keeping a queued job


@mark.usefixtures("busy")
def test_a_queued_job_kept_is_written_with_the_state_it_hands_over(queue: TaskQueue, keeping: KeepingListener) -> None:
    """Keeping a queued job takes its state now, and has whoever keeps the queue on disk write it.

    **Test steps:**

    * enqueue a written-down job behind a running one, and move its cursor on by hand
    * keep it
    * check it answered written, and the queue was written with the new cursor
    """
    job = PersistedCapturingJob()
    serial = queue.enqueue(job)
    job.cursor = 5

    assert queue.keep(serial) is True

    assert [status.serial for status in keeping.captured] == [serial]
    assert [item["state"] for item in keeping.written[-1] if item["state"] is not None] == [{"cursor": 5}]


@mark.usefixtures("busy")
@mark.parametrize("broken", [False, True], ids=["not written", "failed"])
def test_a_queued_job_that_could_not_be_written_is_not_kept(
    queue: TaskQueue, keeping: KeepingListener, broken: bool
) -> None:
    """A queue its keeper could not write -- it said so, or failed -- answers that the job was not kept.

    **Test steps:**

    * enqueue a written-down job behind a running one, and break the listener keeping the queue
    * keep it
    * check it answered not kept
    """
    serial = queue.enqueue(PersistedCapturingJob())
    keeping.wrote = False
    keeping.broken = broken

    assert queue.keep(serial) is False


def test_a_job_no_longer_in_the_queue_is_not_kept(queue: TaskQueue, keeping: KeepingListener) -> None:
    """Keeping a serial the queue does not hold answers not kept, and tells nobody.

    **Test steps:**

    * keep a serial nothing was enqueued as
    * check it answered not kept, and the listener heard nothing
    """
    assert queue.keep(7) is False
    assert not keeping.captured


@mark.usefixtures("busy")
def test_a_job_that_is_never_written_down_is_kept_as_it_is(queue: TaskQueue, keeping: KeepingListener) -> None:
    """A job the queue does not write down has nothing to keep, so keeping it never stands in its way.

    **Test steps:**

    * enqueue a job that is not written down behind a running one, and keep it
    * check it answered kept, and the listener heard nothing
    """
    serial = queue.enqueue(RecordingJob("plain"))

    assert queue.keep(serial) is True
    assert not keeping.captured


# endregion
