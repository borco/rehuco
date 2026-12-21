"""Tests for lowering the priority of a job already in the queue (#763, [[appendices.task-queue#priority]]): no row is
added, the one there takes the lower number, and a hold only the app placed is lifted.

Kept apart from `test_task_queue.py`, whose fakes and fixtures it imports, because that module is past its size cap.
"""

from threading import Event
from typing import Final

from rehuco_core import (
    PRIORITY_BACKGROUND,
    PRIORITY_DEFAULT,
    PRIORITY_LOW,
    PRIORITY_URGENT,
    JobControl,
    JobPaused,
    JobState,
    TaskQueue,
)

from .test_task_queue import (  # noqa: F401  # pylint: disable=unused-import
    TIMEOUT,
    GatedJob,
    RecordingJob,
    RecordingListener,
    SampleJob,
    listener_fixture,
    queue_fixture,
    wait_for_state,
)
from .test_task_queue_priority import UnwindingJob, WaitingJob, YieldingJob, urgent

# region Sample classes


class ReasonedPauseJob(SampleJob):
    """A job that pauses itself saying why, once let go -- so a test can ask something of it while it still runs."""

    REASON: Final = "The root's file cannot be read."

    def __init__(self) -> None:
        super().__init__("rebalance")
        self.started: Final = Event()
        self.let_go: Final = Event()

    def run(self, control: JobControl) -> None:
        """Wait to be let go, then pause, saying why.

        :param control: unused.
        :raises JobPaused: always, with :attr:`REASON`.
        """
        del control
        self.started.set()
        self.let_go.wait(TIMEOUT)
        raise JobPaused(self.REASON)


# endregion

# region Helpers


def held_behind_a_gate(queue: TaskQueue, priority: int = PRIORITY_DEFAULT) -> tuple[GatedJob, int]:
    """Hold the chain with a running job, and queue one behind it.

    :param queue: the queue.
    :param priority: the queued job's number.
    :returns: the running job, to let go, and the queued one's serial.
    """
    gate = GatedJob()
    queue.enqueue(gate)
    assert gate.entered.wait(TIMEOUT)
    job = RecordingJob("behind")
    job.priority = priority
    return gate, queue.enqueue(job)


def status_of(queue: TaskQueue, serial: int) -> tuple[JobState, int]:
    """One job's state and number now.

    :param queue: the queue.
    :param serial: which job.
    :returns: the two.
    """
    status = next(status for status in queue.jobs() if status.serial == serial)
    return status.state, status.priority


# endregion

# region Lowering a priority tests


def test_the_row_takes_the_lower_of_the_two_numbers(queue: TaskQueue, listener: RecordingListener) -> None:
    """Wanted with more urgency the row runs sooner; wanted with less it keeps its number. No row is added.

    **Test steps:**

    * queue a 10 behind a running job
    * lower its priority to 15, then to 5
    * verify it stayed 10, then became 5, still one row, and the change was announced
    """
    gate, serial = held_behind_a_gate(queue, PRIORITY_LOW)

    assert queue.lower_priority(serial, PRIORITY_BACKGROUND)
    assert status_of(queue, serial) == (JobState.QUEUED, PRIORITY_LOW)
    assert queue.lower_priority(serial, PRIORITY_DEFAULT)

    assert status_of(queue, serial) == (JobState.QUEUED, PRIORITY_DEFAULT)
    assert len(queue.jobs()) == 2
    assert listener.updated[-1].priority == PRIORITY_DEFAULT
    gate.release.set()


def test_a_row_the_app_held_goes_back_in_line(queue: TaskQueue, listener: RecordingListener) -> None:
    """The pause a quit asks is the app's, so lowering the row's priority puts it back in line.

    **Test steps:**

    * queue a job behind a running one, then pause the queue as the app
    * lower the queued job's priority
    * verify it is queued again, and runs once the chain is free
    """
    gate, serial = held_behind_a_gate(queue)
    queue.pause(by_app=True)
    assert status_of(queue, serial)[0] is JobState.PAUSED

    assert queue.lower_priority(serial, PRIORITY_DEFAULT)

    assert status_of(queue, serial)[0] is JobState.QUEUED
    gate.release.set()
    assert wait_for_state(listener, serial, JobState.DONE)


def test_a_row_someone_held_stays_held(queue: TaskQueue) -> None:
    """A pause someone asked, of the row or of the queue, is lifted only by a resume.

    **Test steps:**

    * hold one queued job by the queue's pause and another by its own, both as the user
    * lower each one's priority to 0
    * verify both stay paused, with the lower number
    """
    gate, by_queue = held_behind_a_gate(queue)
    queue.pause()
    by_row = queue.enqueue(RecordingJob("second"))
    queue.pause_job(by_row)

    assert queue.lower_priority(by_queue, PRIORITY_URGENT)
    assert queue.lower_priority(by_row, PRIORITY_URGENT)

    assert status_of(queue, by_queue) == (JobState.PAUSED, PRIORITY_URGENT)
    assert status_of(queue, by_row) == (JobState.PAUSED, PRIORITY_URGENT)
    gate.release.set()


def test_a_row_the_app_held_and_someone_then_paused_stays_held(queue: TaskQueue) -> None:
    """A pause asked of a row the app held makes the hold the user's.

    **Test steps:**

    * pause the queue as the app, then pause the queued job by hand
    * lower its priority
    * verify it stays paused
    """
    gate, serial = held_behind_a_gate(queue)
    queue.pause(by_app=True)
    queue.pause_job(serial)

    assert queue.lower_priority(serial, PRIORITY_DEFAULT)

    assert status_of(queue, serial)[0] is JobState.PAUSED
    gate.release.set()


def test_a_waiting_row_stays_waiting(queue: TaskQueue, listener: RecordingListener) -> None:
    """Its wait is its own: lowering its priority lowers its number and leaves it waiting.

    **Test steps:**

    * queue a job that waits, and let it wait
    * lower its priority
    * verify it still waits
    """
    serial = queue.enqueue(WaitingJob("waits"))
    assert wait_for_state(listener, serial, JobState.WAITING)

    assert queue.lower_priority(serial, PRIORITY_URGENT)

    assert status_of(queue, serial) == (JobState.WAITING, PRIORITY_URGENT)


def test_a_running_row_takes_the_lower_number_so_a_0_queued_later_does_not_stop_it(
    queue: TaskQueue, listener: RecordingListener
) -> None:
    """A Verify pressed on a record whose background verify runs makes that run a 0, and one 0 never stops another.

    **Test steps:**

    * run a 10 that gives way when asked
    * lower its priority to 0, then queue a 0 in its chain and let the running one finish
    * verify it was a 0, announced as one, and ran once, without giving way
    """
    copy = YieldingJob(priority=PRIORITY_LOW)
    serial = queue.enqueue(copy)
    assert wait_for_state(listener, serial, JobState.RUNNING)

    assert queue.lower_priority(serial, PRIORITY_URGENT)
    assert status_of(queue, serial) == (JobState.RUNNING, PRIORITY_URGENT)
    assert listener.updated[-1].priority == PRIORITY_URGENT
    queue.enqueue(urgent())
    copy.release.set()  # the last checkpoint after the loop sees any give-way the 0 asked for

    assert wait_for_state(listener, serial, JobState.DONE)
    assert copy.runs == 1


def test_a_finished_or_missing_row_answers_false(queue: TaskQueue, listener: RecordingListener) -> None:
    """A row that is over, or gone, is no request to merge into: the caller queues a new one.

    **Test steps:**

    * run a job to its end
    * lower its priority, and that of a serial nothing has
    * verify both answer ``False``, and nothing changed
    """
    serial = queue.enqueue(RecordingJob("done"))
    assert wait_for_state(listener, serial, JobState.DONE)

    assert not queue.lower_priority(serial, PRIORITY_URGENT)
    assert not queue.lower_priority(serial + 100, PRIORITY_URGENT)

    assert status_of(queue, serial) == (JobState.DONE, PRIORITY_DEFAULT)


def test_a_pause_taken_back_too_late_leaves_only_the_apps_hold(queue: TaskQueue, listener: RecordingListener) -> None:
    """The user's last word was Resume, so the hold the quit then asks is the app's alone.

    **Test steps:**

    * pause a running job by hand and hold it inside its unwind
    * resume it, too late, then pause the queue as the app, and let the unwind finish
    * lower its priority
    * verify it goes back in line and runs to its end
    """
    job = UnwindingJob()
    serial = queue.enqueue(job)
    assert wait_for_state(listener, serial, JobState.RUNNING)
    queue.pause_job(serial)
    assert job.unwinding.wait(TIMEOUT)
    assert not queue.resume_job(serial)
    queue.pause(by_app=True)
    job.let_go.set()
    assert wait_for_state(listener, serial, JobState.PAUSED)
    assert not listener.updated[-1].held

    assert queue.lower_priority(serial, PRIORITY_DEFAULT)

    job.release.set()
    assert wait_for_state(listener, serial, JobState.DONE)


def test_a_job_that_paused_itself_saying_why_stays_held_whoever_asked_meanwhile(
    queue: TaskQueue, listener: RecordingListener
) -> None:
    """A pause the job gave a reason for is held as one someone asked is, even with the quit's pause asked over it.

    **Test steps:**

    * run a job that pauses itself saying why, and pause the queue as the app while it runs
    * let it pause, then lower its priority
    * verify it stays paused, held, with its reason
    """
    job = ReasonedPauseJob()
    serial = queue.enqueue(job)
    assert job.started.wait(TIMEOUT)
    queue.pause(by_app=True)
    job.let_go.set()
    assert wait_for_state(listener, serial, JobState.PAUSED)

    assert queue.lower_priority(serial, PRIORITY_DEFAULT)

    status = next(status for status in queue.jobs() if status.serial == serial)
    assert (status.state, status.message, status.held) == (JobState.PAUSED, ReasonedPauseJob.REASON, True)


def test_a_hold_that_becomes_someones_is_announced(queue: TaskQueue, listener: RecordingListener) -> None:
    """Whose hold a row is in is written down, so a change of it is told, as a change of state is.

    **Test steps:**

    * hold two queued jobs by the app's pause
    * pause one by hand, then pause the queue as the user
    * verify each change was announced as held
    """
    gate, first = held_behind_a_gate(queue)
    second = queue.enqueue(RecordingJob("second"))
    queue.pause(by_app=True)
    assert [status.held for status in queue.jobs()[1:]] == [False, False]
    before = len(listener.updated)

    queue.pause_job(first)
    queue.pause()

    told = [(status.serial, status.held) for status in listener.updated[before:] if status.state is JobState.PAUSED]
    assert told == [(first, True), (second, True)]
    gate.release.set()
