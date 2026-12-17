"""Tests for a job that stops being cancelable, as the queue treats it (#738)."""

from collections.abc import Iterator
from contextlib import suppress
from threading import Event
from typing import Final

from pytest import fixture, mark, param
from rehuco_core import JobControl, JobPaused, JobState, JobWaiting, StopRequest, TaskQueue

from .test_task_queue import (  # noqa: F401  # pylint: disable=unused-import
    TIMEOUT,
    RecordingListener,
    SampleJob,
    listener_fixture,
    queue_fixture,
    wait_for_state,
)
from .test_task_queue_chains import A_CHAIN, CHAINS

IDLE_ENDS: Final = [
    param(JobPaused, JobState.PAUSED, id="paused"),
    param(lambda: JobWaiting("the share is away", 600), JobState.WAITING, id="waiting"),
]
"""How a run ends with work left, and the state it leaves the job in; the wait is longer than any test."""


class DetachingJob(SampleJob):
    """A job past its point of no return from the start, unless a test says otherwise; held until let go.

    :param ends: what its first run ends with, or ``None`` to finish.
    """

    def __init__(self, ends: Exception | None = None) -> None:
        super().__init__("detaching")
        self.detached = True
        self.abandoned = 0
        self.entered: Final = Event()
        self.release: Final = Event()
        self.__ends = ends

    @property
    def cancelable(self) -> bool:
        """Whether a cancel can still take anything back."""
        return super().cancelable and not self.detached

    def abandon(self) -> None:
        """Count being given up on."""
        self.abandoned += 1

    def run(self, control: JobControl) -> None:
        """Wait to be let go, then end the first run as told and finish the next.

        :param control: the engine's face to this job.
        """
        del control
        self.entered.set()
        self.release.wait(TIMEOUT)
        if self.__ends is not None:
            ends, self.__ends = self.__ends, None
            raise ends
        self.checkpoint()


class SteppingJob(SampleJob):
    """A job that takes one step no cancel can undo, the step failing, held inside the step and again after it."""

    def __init__(self) -> None:
        super().__init__("stepping")
        self.inside: Final = Event()
        self.fail: Final = Event()
        self.after: Final = Event()
        self.release: Final = Event()

    def run(self, control: JobControl) -> None:
        """Take the step and fail it, then go on.

        :param control: the engine's face to this job.
        """
        with suppress(OSError), self.point_of_no_return(control.changed):
            self.inside.set()
            self.fail.wait(TIMEOUT)
            raise OSError("the original changed")
        self.after.set()
        self.release.wait(TIMEOUT)


def test_a_running_job_past_the_point_refuses_a_cancel(queue: TaskQueue, listener: RecordingListener) -> None:
    """A refused cancel leaves the row as it was, and the job ends done.

    **Test steps:**

    * run a job past the point and cancel it
    * check the cancel was refused, and the row says it is not cancelable and nothing was asked of it
    * let it go and check it ends done
    """
    job = DetachingJob()
    serial = queue.enqueue(job)
    assert job.entered.wait(TIMEOUT)

    assert queue.cancel(serial) is False

    (status,) = queue.jobs()
    assert (status.cancelable, status.state, status.stop_requested) == (False, JobState.RUNNING, None)
    job.release.set()
    assert wait_for_state(listener, serial, JobState.DONE)


def test_a_refused_cancel_leaves_a_pending_pause_standing(queue: TaskQueue, listener: RecordingListener) -> None:
    """A pause stays allowed past the point, and a cancel after it does not replace it.

    **Test steps:**

    * pause a running job past the point, then cancel it
    * let it go and check it paused; resume it and check it ends done
    """
    job = DetachingJob()
    serial = queue.enqueue(job)
    assert job.entered.wait(TIMEOUT)
    queue.pause_job(serial)

    assert queue.cancel(serial) is False

    assert queue.jobs()[0].stop_requested is StopRequest.PAUSE
    job.release.set()
    assert wait_for_state(listener, serial, JobState.PAUSED)
    queue.resume_job(serial)
    assert wait_for_state(listener, serial, JobState.DONE)


@mark.parametrize(("ends", "state"), IDLE_ENDS)
def test_an_idle_job_past_the_point_is_not_canceled_but_can_be_removed(
    queue: TaskQueue, listener: RecordingListener, ends: type[Exception], state: JobState
) -> None:
    """A paused or waiting job past the point keeps its state when canceled, and is told only when its row is removed.

    **Test steps:**

    * run a job past the point that ends paused, or waiting for a long time, and cancel it
    * check the cancel was refused, the row unchanged and the job not told it was given up on
    * remove the row and check the job was told once
    """
    job = DetachingJob(ends())
    job.release.set()
    serial = queue.enqueue(job)
    assert wait_for_state(listener, serial, state)
    before = queue.jobs()

    assert queue.cancel(serial) is False

    assert (queue.jobs(), job.abandoned) == (before, 0)
    queue.remove(serial)
    assert (queue.jobs(), job.abandoned) == ((), 1)


@mark.parametrize(("ends", "state"), IDLE_ENDS)
def test_a_cancel_taken_before_the_point_does_not_cancel_a_job_found_past_it(
    queue: TaskQueue, listener: RecordingListener, ends: type[Exception], state: JobState
) -> None:
    """A cancel the job took and then went past obeying does not turn its pause or its wait into a cancel: the work
    left is finished on the next run.

    **Test steps:**

    * cancel a running job still cancelable, then let it find itself past the point and end paused, or waiting
    * check the row is in that state with nothing asked of it
    * resume it and check it ends done
    """
    job = DetachingJob(ends())
    job.detached = False
    serial = queue.enqueue(job)
    assert job.entered.wait(TIMEOUT)
    assert queue.cancel(serial) is True
    job.detached = True
    job.release.set()

    assert wait_for_state(listener, serial, state)
    assert queue.jobs()[0].stop_requested is None
    queue.resume_job(serial)
    assert wait_for_state(listener, serial, JobState.DONE)


@mark.parametrize(("ends", "state"), IDLE_ENDS)
def test_a_cancel_overtaking_a_pause_or_a_wait_gives_the_job_up(
    queue: TaskQueue, listener: RecordingListener, ends: type[Exception], state: JobState
) -> None:
    """A cancel landing after the run ended paused, or waiting, but before the engine wrote that down, cancels the
    row and tells the job it was given up on: its run ended before the cancel came, so it took nothing back (#769).

    **Test steps:**

    * cancel a running job still cancelable, then let its run end paused, or waiting
    * check the row is canceled, not in that state, and the job was told once
    """
    job = DetachingJob(ends())
    job.detached = False
    serial = queue.enqueue(job)
    assert job.entered.wait(TIMEOUT)
    assert queue.cancel(serial) is True

    job.release.set()

    assert wait_for_state(listener, serial, JobState.CANCELED)
    assert state not in listener.states_of(serial)
    assert job.abandoned == 1


def test_a_row_follows_a_step_no_cancel_can_undo(queue: TaskQueue, listener: RecordingListener) -> None:
    """The row says the job cannot be canceled as the step begins, and can again as a failed step ends, with no
    report from the job between (#769).

    **Test steps:**

    * run a job into its step and check the last row the listener was told of
    * fail the step and check the last row again, the job still running
    """
    job = SteppingJob()
    serial = queue.enqueue(job)
    assert job.inside.wait(TIMEOUT)

    assert (listener.updated[-1].serial, listener.updated[-1].cancelable) == (serial, False)
    job.fail.set()
    assert job.after.wait(TIMEOUT)
    assert (listener.updated[-1].state, listener.updated[-1].cancelable) == (JobState.RUNNING, True)
    job.release.set()
    assert wait_for_state(listener, serial, JobState.DONE)


@fixture(name="chained")
def chained_fixture() -> Iterator[TaskQueue]:
    """A queue whose jobs can be told apart by chain, shut down when the test ends.

    :yields: the queue.
    """
    queue = TaskQueue(CHAINS)
    yield queue
    queue.shutdown()


@mark.parametrize(
    ("ends", "told"),
    [
        param(JobPaused(), 1, id="paused"),
        param(JobWaiting("the share is away", 600), 1, id="waiting"),
        param(OSError("the place is taken"), 1, id="failed"),
        param(None, 0, id="done"),
    ],
)
def test_a_job_removed_while_it_refused_the_cancel_is_given_up_on_when_it_leaves_work(
    chained: TaskQueue, ends: Exception | None, told: int
) -> None:
    """A row removed while its job refuses the cancel leaves nobody to resume or retry it: a run that then ends with
    work left tells the job it was given up on, and one that finishes does not.

    **Test steps:**

    * run a job past the point, remove its row, and let the run end
    * run another job of its chain, so the first's end is recorded
    * check how often the first was told
    """
    job, after = DetachingJob(ends), DetachingJob()
    job.chain = after.chain = A_CHAIN
    serial = chained.enqueue(job)
    assert job.entered.wait(TIMEOUT)
    chained.remove(serial)
    assert job.abandoned == 0

    job.release.set()
    chained.enqueue(after)
    assert after.entered.wait(TIMEOUT)

    assert job.abandoned == told
    after.release.set()


def test_a_cancel_of_nothing_says_so(queue: TaskQueue, listener: RecordingListener) -> None:
    """A job not in the queue, and one that has finished, take no cancel.

    **Test steps:**

    * cancel a serial belonging to nothing, then a finished job
    * check both answer that nothing was asked
    """
    assert queue.cancel(99) is False
    job = DetachingJob()
    job.release.set()
    serial = queue.enqueue(job)
    assert wait_for_state(listener, serial, JobState.DONE)
    assert queue.cancel(serial) is False
