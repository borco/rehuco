"""Tests for the step, speed and remaining time a running job says, carried on its status (#738)."""

from typing import Final

from rehuco_core import JobControl, JobState, JobStatus, TaskQueue

from .test_task_queue import (  # noqa: F401  # pylint: disable=unused-import
    RecordingListener,
    SampleJob,
    listener_fixture,
    queue_fixture,
    wait_for_state,
)

STEP: Final = "copying"


class SteppingJob(SampleJob):
    """A job that reports a first step, then works in a second one, and ends as it is told to.

    :param error: what the first run's second step ends with, or ``None`` to finish.
    """

    def __init__(self, error: Exception | None = None) -> None:
        super().__init__("stepping")
        self.__error = error

    def run(self, control: JobControl) -> None:
        """Report one step whole, then part of the next with its speed.

        :param control: the engine's face to this job.
        """
        control.begin("checking")
        control.report(10, 10)
        control.begin(STEP)
        control.report(3, 10)
        control.pace(2.0, 3.5)
        if self.__error is not None:
            error, self.__error = self.__error, None
            raise error


def figures(status: JobStatus) -> tuple[str | None, int, int | None, float | None, float | None]:
    """What a status says of the step.

    :param status: the status.
    :returns: the step, the units done and expected, the rate and the remaining time.
    """
    return status.step, status.done, status.total, status.rate, status.remaining


def test_a_step_is_carried_and_starts_its_figures_over(queue: TaskQueue, listener: RecordingListener) -> None:
    """Listeners see each step begin with nothing done, then its own figures; a done job is in no step.

    **Test steps:**

    * run a job of two steps and keep what its running row said
    * check the second step began from nothing and then carried its figures and its speed
    * check the done row names no step and no speed
    """
    serial = queue.enqueue(SteppingJob())
    assert wait_for_state(listener, serial, JobState.DONE)

    running = [figures(status) for status in listener.updated if status.state is JobState.RUNNING]
    assert running[-3:] == [(STEP, 0, None, None, None), (STEP, 3, 10, None, None), (STEP, 3, 10, 2.0, 3.5)]
    assert figures(queue.jobs()[0]) == (None, 3, 10, None, None)


def test_a_failed_job_keeps_its_step_without_a_speed_until_it_is_retried(
    queue: TaskQueue, listener: RecordingListener
) -> None:
    """A job that stopped says where, but is not going at any speed; a retry starts with neither.

    **Test steps:**

    * run a job failing in its second step
    * check its row names the step and no speed
    * retry it and check the queued row names no step
    """
    serial = queue.enqueue(SteppingJob(OSError("gone")))
    assert wait_for_state(listener, serial, JobState.FAILED)
    assert figures(queue.jobs()[0]) == (STEP, 3, 10, None, None)

    queue.retry(serial)

    assert wait_for_state(listener, serial, JobState.DONE)
    queued = next(status for status in listener.updated if status.state is JobState.QUEUED)
    assert figures(queued) == (None, 0, None, None, None)
