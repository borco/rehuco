"""Tests for a job that leaves something behind when it stops, and for one not to be run again, as the queue treats them
(#743)."""

from collections.abc import Callable

from pytest import LogCaptureFixture, mark
from rehuco_core import JobCanceled, JobControl, JobState, TaskQueue

from .test_task_queue import (  # noqa: F401  # pylint: disable=unused-import
    RecordingListener,
    SampleJob,
    listener_fixture,
    queue_fixture,
    settles_fixture,
    wait_for_state,
)


class LeavingJob(SampleJob):
    """A job that ends as told, and leaves what it is told.

    :param ends: what its run ends with, or ``None`` to finish.
    :param left: what it left behind.
    """

    def __init__(self, ends: Exception | None, left: str | None) -> None:
        super().__init__("leaving")
        self.left = left
        self.tell: Callable[[], None] = lambda: None
        self.runs = 0
        self.again = True
        self.__ends = ends

    @property
    def retryable(self) -> bool:
        """Whether it is to be run again."""
        return self.again

    @property
    def left_behind(self) -> str | None:
        """What it left; asked with :attr:`left` set to ``"broken"``, it raises."""
        if self.left == "broken":
            raise RuntimeError("no")
        return self.left

    def watch_left(self, told: Callable[[], None]) -> None:
        """Hear whom to tell.

        :param told: to be called.
        """
        self.tell = told

    def run(self, control: JobControl) -> None:
        """End as told.

        :param control: unused.
        """
        del control
        self.runs += 1
        if self.__ends is not None:
            raise self.__ends


@mark.parametrize(
    ("ends", "state"),
    [(RuntimeError("no"), JobState.FAILED), (JobCanceled("leaving"), JobState.CANCELED)],
    ids=["failed", "canceled"],
)
def test_a_row_says_what_its_job_left_behind(
    queue: TaskQueue, listener: RecordingListener, ends: Exception, state: JobState
) -> None:
    """A failed or canceled job's row carries what stayed, and is not clean.

    **Test steps:**

    * run a job that ends so, leaving something, and one leaving nothing
    * check the first's row says it and is not clean, and the second's is clean
    """
    first, second = queue.enqueue(LeavingJob(ends, "left behind: a")), queue.enqueue(LeavingJob(ends, None))
    assert wait_for_state(listener, first, state) and wait_for_state(listener, second, state)

    assert [(row.summary, row.clean) for row in queue.jobs()] == [("left behind: a", False), (None, True)]


def test_a_row_follows_what_its_job_says_later(queue: TaskQueue, listener: RecordingListener) -> None:
    """A job that takes back what it left on a thread of its own tells the queue, which reads it again; a row gone, or
    whose job is done, is not touched.

    **Test steps:**

    * cancel a paused job, then have it say it left something, then that it did not
    * check its row followed both, announced once each
    * remove the row, have a finished job and the removed one tell the queue, and check nothing came of it
    """
    job, done = LeavingJob(None, None), LeavingJob(None, "nothing to say")
    queue.pause()
    serial = queue.enqueue(job)
    queue.cancel(serial)
    assert queue.jobs()[0].clean

    heard = []
    for left in ("left behind: a", "left behind: a", None):
        job.left = left
        job.tell()
        heard.append((queue.jobs()[0].summary, queue.jobs()[0].clean))
    assert heard == [("left behind: a", False), ("left behind: a", False), (None, True)]

    queue.remove(serial)
    queue.resume()
    finished = queue.enqueue(done)
    assert wait_for_state(listener, finished, JobState.DONE)
    job.tell()
    done.tell()
    assert [(row.serial, row.summary, row.clean) for row in queue.jobs()] == [(finished, None, True)]


def test_a_job_that_cannot_say_what_it_left_is_logged(
    queue: TaskQueue, listener: RecordingListener, caplog: LogCaptureFixture
) -> None:
    """A job whose answer raises costs its own sentence, never its state.

    **Test steps:**

    * run a job that fails and then raises when asked what it left
    * check it failed, its row clean, and the log says so
    """
    serial = queue.enqueue(LeavingJob(RuntimeError("no"), "broken"))
    assert wait_for_state(listener, serial, JobState.FAILED)

    assert queue.jobs()[0].clean
    assert "What a task left behind could not be read" in caplog.text


def test_a_job_not_to_be_run_again_is_not_retried(
    queue: TaskQueue, listener: RecordingListener, settles: Callable[[Callable[[], bool]], None]
) -> None:
    """A retry does nothing to a job that says it is not to be run again, and its row says so.

    **Test steps:**

    * fail a job, say it is not to be run again, and retry it
    * check its row says it is not retryable, and it ran once
    * say it is, retry it, and check it ran again
    """
    job = LeavingJob(RuntimeError("no"), None)
    serial = queue.enqueue(job)
    assert wait_for_state(listener, serial, JobState.FAILED)
    job.again = False

    queue.retry(serial)
    assert (queue.jobs()[0].retryable, queue.jobs()[0].state, job.runs) == (False, JobState.FAILED, 1)

    job.again = True
    queue.retry(serial)
    settles(lambda: job.runs == 2)
