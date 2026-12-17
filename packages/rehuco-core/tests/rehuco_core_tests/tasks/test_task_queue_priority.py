"""Tests for task priorities (#763, [[appendices.task-queue#priority]]): the lowest number of a chain runs first, of
equal numbers the topmost row, and a queued 0 asks the running job of another number to give way.

Kept apart from `test_task_queue.py`, whose fakes and fixtures it imports, because that module is past its size cap.
"""

from collections.abc import Callable
from threading import Event
from time import sleep
from typing import Final

from pytest import mark
from rehuco_core import (
    PRIORITY_BACKGROUND,
    PRIORITY_DEFAULT,
    PRIORITY_LOW,
    PRIORITY_URGENT,
    JobControl,
    JobPaused,
    JobState,
    JobStatus,
    JobWaiting,
    TaskQueue,
)
from rehuco_core.tasks.task_queue import STOPPED_FOR_MESSAGE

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

URGENT_LABEL: Final = "verify"
"""The label of the job of priority 0 every test below queues."""

STOPPED_FOR: Final = STOPPED_FOR_MESSAGE.format(label=URGENT_LABEL)
"""The message of a job that gave way to it."""

NOT_YET: Final = 0.05
"""How long a test watches for something that must not happen, in seconds."""


# region Sample classes


class YieldingJob(SampleJob):
    """A job that resumes where it stopped and checkpoints until released -- one that gives way when asked.

    Each run counts itself in :attr:`runs`, then waits on :attr:`gate` before its first checkpoint, so a test can
    put a request in place before the job looks at any.

    :param label: the job's label.
    :param priority: its number.
    :param gated: whether its runs wait on :attr:`gate`; open from the start otherwise.
    """

    def __init__(self, label: str = "copy", priority: int = PRIORITY_DEFAULT, gated: bool = False) -> None:
        super().__init__(label)
        self.resumes_where_it_stopped = True
        self.priority = priority
        self.gate: Final = Event()
        self.release: Final = Event()
        self.runs = 0
        if not gated:
            self.gate.set()

    def run(self, control: JobControl) -> None:
        """Count the run, wait on the gate, then checkpoint until released.

        :param control: unused.
        """
        del control
        self.runs += 1
        self.gate.wait(TIMEOUT)
        while not self.release.is_set():
            self.checkpoint()
            sleep(0.001)
        self.checkpoint()


class UnwindingJob(YieldingJob):
    """A :class:`YieldingJob` that holds inside its unwind from a pause, so a test can act between the job's raise and
    the engine's recording of it -- the unlocked step, where nothing but the hook decides the order."""

    def __init__(self) -> None:
        super().__init__()
        self.unwinding: Final = Event()
        self.let_go: Final = Event()

    def run(self, control: JobControl) -> None:
        """Run, and hold once on the way out of a pause.

        :param control: unused.
        :raises JobPaused: as the run raised it.
        """
        try:
            super().run(control)
        except JobPaused:
            if not self.unwinding.is_set():
                self.unwinding.set()
                self.let_go.wait(TIMEOUT)
            raise


class WaitingJob(SampleJob):
    """A job that always waits a minute -- a 0 whose share does not answer.

    :param label: the job's label.
    """

    def __init__(self, label: str = URGENT_LABEL) -> None:
        super().__init__(label)
        self.priority = PRIORITY_URGENT

    def run(self, control: JobControl) -> None:
        """Wait.

        :param control: unused.
        :raises JobWaiting: always.
        """
        del control
        raise JobWaiting("The share does not answer.", 60.0)


def urgent(order: list[str] | None = None) -> RecordingJob:
    """A job of priority 0 that records when it ran.

    :param order: where it appends its label as it finishes.
    :returns: the job.
    """
    job = RecordingJob(URGENT_LABEL, order)
    job.priority = PRIORITY_URGENT
    return job


def statuses_of(listener: RecordingListener, serial: int) -> list[JobStatus]:
    """Every status one job was reported with, in order.

    :param listener: the attached listener.
    :param serial: which job.
    :returns: its statuses.
    """
    return [status for status in list(listener.updated) if status.serial == serial]


def state_of(queue: TaskQueue, serial: int) -> JobState:
    """The state one job is in now.

    :param queue: the queue.
    :param serial: which job.
    :returns: its state.
    """
    return next(status.state for status in queue.jobs() if status.serial == serial)


# endregion

# region Which job runs next


def test_the_lowest_number_runs_first_and_of_equal_numbers_the_topmost(
    queue: TaskQueue, settles: Callable[[Callable[[], bool]], None]
) -> None:
    """A 0 at the end of the list runs before every 5 above it; rows of one number keep their order.

    **Test steps:**

    * hold the chain with a job that cannot give way
    * queue jobs of 5, 10, 0, 5, 15 and 0, in that order, then let the chain go
    * verify the two 0s ran first, then the 5s, the 10 and the 15, each number in row order
    """
    gate = GatedJob()
    queue.enqueue(gate)
    assert gate.entered.wait(TIMEOUT)
    order: list[str] = []
    for label, priority in (
        ("a5", PRIORITY_DEFAULT),
        ("b10", PRIORITY_LOW),
        ("c0", PRIORITY_URGENT),
        ("d5", PRIORITY_DEFAULT),
        ("e15", PRIORITY_BACKGROUND),
        ("f0", PRIORITY_URGENT),
    ):
        job = RecordingJob(label, order)
        job.priority = priority
        queue.enqueue(job)

    gate.release.set()

    expected = ["c0", "f0", "a5", "d5", "b10", "e15"]
    settles(lambda: order == expected)


def test_moving_a_job_to_the_top_changes_its_turn_among_its_own_number_only(
    queue: TaskQueue, settles: Callable[[Callable[[], bool]], None]
) -> None:
    """Rows stay where they are put, and a move counts among the jobs of one number.

    **Test steps:**

    * hold the chain, then queue a 0 and two 5s
    * move the second 5 to the top, then let the chain go
    * verify the 0 still ran first, and the moved 5 before the other
    """
    gate = GatedJob()
    queue.enqueue(gate)
    assert gate.entered.wait(TIMEOUT)
    order: list[str] = []
    queue.enqueue(urgent(order))
    queue.enqueue(RecordingJob("first5", order))
    moved = queue.enqueue(RecordingJob("second5", order))

    queue.move(moved, 0)
    gate.release.set()

    settles(lambda: order == [URGENT_LABEL, "second5", "first5"])
    assert [status.label for status in queue.jobs()] == ["gated", "second5", URGENT_LABEL, "first5"]


def test_a_status_carries_the_number_its_job_was_queued_with(queue: TaskQueue) -> None:
    """The number is read once, as the job is queued, and every status carries it; a job given none is a 5.

    **Test steps:**

    * queue a job of 10 and one given no number
    * verify their statuses say 10 and 5
    """
    gate = GatedJob()
    gate.priority = PRIORITY_LOW
    queue.enqueue(gate)
    queue.enqueue(RecordingJob("plain"))

    assert [status.priority for status in queue.jobs()] == [PRIORITY_LOW, PRIORITY_DEFAULT]
    gate.release.set()


# endregion

# region Priority 0 stops the running job


def test_a_queued_0_stops_the_running_job_which_goes_back_in_line_and_on_after_it(
    queue: TaskQueue, listener: RecordingListener, settles: Callable[[Callable[[], bool]], None]
) -> None:
    """The running 5 stops at its next checkpoint, comes back queued with *Stopped for:*, and runs again after the 0.

    **Test steps:**

    * run a job that resumes where it stopped
    * queue a 0 in its chain
    * verify the 0 runs, the job was queued with the reason meanwhile, and runs again with the reason gone
    * verify the queue never read as paused
    """
    copy = YieldingJob()
    serial = queue.enqueue(copy)
    assert wait_for_state(listener, serial, JobState.RUNNING)
    order: list[str] = []

    queue.enqueue(urgent(order))

    settles(lambda: order == [URGENT_LABEL] and copy.runs == 2)
    stopped = [status for status in statuses_of(listener, serial) if status.state is JobState.QUEUED]
    assert [status.message for status in stopped] == [STOPPED_FOR]
    assert statuses_of(listener, serial)[-1].state is JobState.RUNNING
    assert statuses_of(listener, serial)[-1].message is None
    copy.release.set()
    assert wait_for_state(listener, serial, JobState.DONE)
    assert not listener.paused


def test_one_0_never_stops_another(
    queue: TaskQueue, listener: RecordingListener, settles: Callable[[Callable[[], bool]], None]
) -> None:
    """Two 0s run from the top down.

    **Test steps:**

    * run a job of 0 that would give way if asked
    * queue another 0
    * verify the first runs to its end, once, and the second after it
    """
    first = YieldingJob("first", priority=PRIORITY_URGENT)
    serial = queue.enqueue(first)
    assert wait_for_state(listener, serial, JobState.RUNNING)
    order: list[str] = []
    queue.enqueue(urgent(order))

    sleep(NOT_YET)
    assert state_of(queue, serial) is JobState.RUNNING
    first.release.set()

    settles(lambda: order == [URGENT_LABEL])
    assert first.runs == 1
    assert JobState.QUEUED not in listener.states_of(serial)[1:]


@mark.parametrize("taken_out", ["cancel", "remove", "pause_job"])
def test_a_0_taken_out_of_line_before_the_job_stopped_takes_the_asking_back(
    queue: TaskQueue, listener: RecordingListener, taken_out: str
) -> None:
    """A 0 canceled, removed or paused before the running job looked takes the request back, and the job goes on.

    **Test steps:**

    * run a job held before its first checkpoint, and queue a 0 behind it
    * cancel, remove or pause the 0, then let the job go
    * verify it ran to its end in its one run
    """
    copy = YieldingJob(gated=True)
    serial = queue.enqueue(copy)
    assert wait_for_state(listener, serial, JobState.RUNNING)
    zero = queue.enqueue(urgent())

    getattr(queue, taken_out)(zero)
    copy.gate.set()
    copy.release.set()

    assert wait_for_state(listener, serial, JobState.DONE)
    assert copy.runs == 1


@mark.parametrize("hold", ["pause_job", "fail"])
def test_a_0_that_cannot_start_stops_nobody_and_holds_nobody_back(
    queue: TaskQueue, listener: RecordingListener, hold: str
) -> None:
    """A paused or failed 0 is as if it were not in line.

    **Test steps:**

    * hold the chain with a job that cannot give way, and queue a 0 behind it
    * pause or fail the 0, then queue a 5 and let the chain go
    * verify the 5 runs to its end in one run, and the 0 is still held
    """
    gate = GatedJob()
    queue.enqueue(gate)
    assert gate.entered.wait(TIMEOUT)
    zero = queue.enqueue(urgent())
    if hold == "fail":
        queue.fail(zero, "The record is gone.")
    else:
        queue.pause_job(zero)
    copy = YieldingJob()
    serial = queue.enqueue(copy)

    gate.release.set()
    assert wait_for_state(listener, serial, JobState.RUNNING)
    sleep(NOT_YET)
    copy.release.set()

    assert wait_for_state(listener, serial, JobState.DONE)
    assert copy.runs == 1
    assert state_of(queue, zero) in (JobState.PAUSED, JobState.FAILED)


def test_a_0_that_waits_holds_nobody_up_and_try_now_stops_the_job_again(
    queue: TaskQueue, listener: RecordingListener, settles: Callable[[Callable[[], bool]], None]
) -> None:
    """A waiting 0 stops nobody; *Try Now* puts it back in line, and the running job gives way to it.

    **Test steps:**

    * hold the chain, queue a 0 that waits, then a 5, and let the chain go
    * verify the 0 waits and the 5 runs
    * resume the 0 (*Try Now*): verify the 5 gave way to it, and is back in line
    """
    gate = GatedJob()
    queue.enqueue(gate)
    assert gate.entered.wait(TIMEOUT)
    zero = queue.enqueue(WaitingJob())
    copy = YieldingJob()
    serial = queue.enqueue(copy)

    gate.release.set()
    assert wait_for_state(listener, zero, JobState.WAITING)
    assert wait_for_state(listener, serial, JobState.RUNNING)
    sleep(NOT_YET)
    assert copy.runs == 1

    queue.resume_job(zero)

    settles(lambda: copy.runs == 2)
    assert STOPPED_FOR in [status.message for status in statuses_of(listener, serial)]
    copy.release.set()
    assert wait_for_state(listener, serial, JobState.DONE)


@mark.parametrize(("hold", "ask_again"), [("pause_job", "resume_job"), ("fail", "retry")])
def test_resume_and_retry_on_a_0_ask_the_running_job_again(
    queue: TaskQueue,
    listener: RecordingListener,
    hold: str,
    ask_again: str,
    settles: Callable[[Callable[[], bool]], None],
) -> None:
    """Resume and Retry on a 0 queue it, so the running job is asked to give way.

    **Test steps:**

    * hold the chain, queue a 0, pause or fail it, then queue a 5 and let it run
    * resume or retry the 0
    * verify the 5 gave way, the 0 ran, and the 5 went on after it
    """
    gate = GatedJob()
    queue.enqueue(gate)
    assert gate.entered.wait(TIMEOUT)
    order: list[str] = []
    zero = queue.enqueue(urgent(order))
    if hold == "fail":
        queue.fail(zero, "The record is gone.")
    else:
        queue.pause_job(zero)
    copy = YieldingJob()
    serial = queue.enqueue(copy)
    gate.release.set()
    assert wait_for_state(listener, serial, JobState.RUNNING)

    getattr(queue, ask_again)(zero)

    settles(lambda: order == [URGENT_LABEL] and copy.runs == 2)
    copy.release.set()
    assert wait_for_state(listener, serial, JobState.DONE)


@mark.parametrize(("asked", "ended"), [("pause_job", JobState.PAUSED), ("cancel", JobState.CANCELED)])
def test_what_the_user_asks_wins_over_giving_way(
    queue: TaskQueue,
    listener: RecordingListener,
    asked: str,
    ended: JobState,
    settles: Callable[[Callable[[], bool]], None],
) -> None:
    """A pause holds the job and a cancel cancels it, whatever it was asked to give way for.

    **Test steps:**

    * run a job held before its first checkpoint, and queue a 0 behind it
    * pause or cancel the job, then let it go
    * verify it ended paused or canceled, not back in line, and the 0 ran
    """
    copy = YieldingJob(gated=True)
    serial = queue.enqueue(copy)
    assert wait_for_state(listener, serial, JobState.RUNNING)
    order: list[str] = []
    queue.enqueue(urgent(order))

    getattr(queue, asked)(serial)
    copy.gate.set()

    assert wait_for_state(listener, serial, ended)
    settles(lambda: order == [URGENT_LABEL])
    assert JobState.QUEUED not in listener.states_of(serial)[1:]
    assert state_of(queue, serial) is ended


def test_a_job_that_would_start_over_finishes_first(
    queue: TaskQueue, listener: RecordingListener, settles: Callable[[Callable[[], bool]], None]
) -> None:
    """Only a job that resumes where it stopped gives way; one that would start over finishes, and the 0 runs next.

    **Test steps:**

    * run a job that starts over when stopped, and queue a 0 behind it
    * let the job go
    * verify it finished without going back in line, and the 0 ran after it
    """
    gate = GatedJob()
    serial = queue.enqueue(gate)
    assert gate.entered.wait(TIMEOUT)
    order: list[str] = []
    queue.enqueue(urgent(order))

    gate.release.set()

    settles(lambda: order == [URGENT_LABEL])
    assert listener.states_of(serial) == [JobState.RUNNING, JobState.DONE]
    assert gate.finished


def test_the_reason_goes_when_the_stopped_job_is_paused(queue: TaskQueue, listener: RecordingListener) -> None:
    """*Stopped for:* names why a queued job is not running; a held one says nothing of it.

    **Test steps:**

    * stop a job for a 0 that is held mid-run
    * pause the stopped job
    * verify it is paused, with no message
    """
    copy = YieldingJob()
    serial = queue.enqueue(copy)
    assert wait_for_state(listener, serial, JobState.RUNNING)
    zero = YieldingJob(URGENT_LABEL, priority=PRIORITY_URGENT)
    zero_serial = queue.enqueue(zero)
    assert wait_for_state(listener, zero_serial, JobState.RUNNING)
    assert statuses_of(listener, serial)[-1].message == STOPPED_FOR

    queue.pause_job(serial)

    assert statuses_of(listener, serial)[-1].state is JobState.PAUSED
    assert statuses_of(listener, serial)[-1].message is None
    zero.release.set()
    copy.release.set()
    queue.resume_job(serial)
    assert wait_for_state(listener, serial, JobState.DONE)


def test_a_0_taken_out_as_the_job_unwinds_still_leaves_it_back_in_line(
    queue: TaskQueue, listener: RecordingListener, settles: Callable[[Callable[[], bool]], None]
) -> None:
    """A request taken back after the job acted on it is too late: the job is queued, never paused, and goes on.

    **Test steps:**

    * run a job that holds inside its unwind, and queue a 0 behind it
    * once it is unwinding for the 0, cancel the 0, then let the unwind finish
    * verify the job was queued with the reason, never paused, and ran again to its end
    """
    copy = UnwindingJob()
    serial = queue.enqueue(copy)
    assert wait_for_state(listener, serial, JobState.RUNNING)
    zero = queue.enqueue(urgent())
    assert copy.unwinding.wait(TIMEOUT)

    queue.cancel(zero)
    copy.let_go.set()

    settles(lambda: copy.runs == 2)
    assert JobState.PAUSED not in listener.states_of(serial)
    assert STOPPED_FOR in [status.message for status in statuses_of(listener, serial)]
    copy.release.set()
    assert wait_for_state(listener, serial, JobState.DONE)


# endregion
