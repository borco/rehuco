"""Tests for :class:`~rehuco_agent.tasks.QuitJob`, the scheduled quit's row (#770): what it still waits for, what its
row says, and its run on a real queue.
"""

from collections.abc import Callable, Iterator
from dataclasses import replace
from threading import Event
from time import monotonic, sleep
from typing import Final

from pytest import fixture, mark
from pytest_mock import MockerFixture
from rehuco_agent.tasks import QuitJob
from rehuco_agent.tasks.quit_job import COUNTING_DOWN_STEP, QUIT_JOB_LABEL
from rehuco_core import JobState, JobStatus, TaskQueue

from rehuco_agent_tests.tasks.test_task_queue_model import GatedJob

TIMEOUT: Final = 5.0
"""How long a test waits for the worker before calling it a failure, in seconds."""


# region Sample classes


def status(serial: int, state: JobState, parent: int | None = None, label: str = "") -> JobStatus:
    """A row as the queue would show it.

    :param serial: its serial.
    :param state: its state.
    :param parent: the job it waits for, or ``None``.
    :param label: its label; ``task <serial>`` when empty.
    :returns: the status.
    """
    return JobStatus(serial=serial, label=label or f"task {serial}", state=state, parent=parent)


class Due:
    """Hears a quit say its wait is over, and keeps the rounds it said so for."""

    def __init__(self) -> None:
        self.rounds: Final[list[int]] = []
        self.__heard: Final = Event()

    def __call__(self, job: QuitJob, waited: int) -> None:
        """Stand in for the scheduler's word across threads.

        :param job: the quit.
        :param waited: the round its wait was for.
        """
        del job
        self.rounds.append(waited)
        self.__heard.set()

    def wait(self, timeout: float) -> bool:
        """Wait for the quit to say so.

        :param timeout: how long, in seconds.
        :returns: whether it did.
        """
        return self.__heard.wait(timeout)

    def is_set(self) -> bool:
        """Whether the quit said so.

        :returns: whether it did.
        """
        return self.__heard.is_set()


def state_of(queue: TaskQueue, serial: int) -> JobState | None:
    """The state one job is in now.

    :param queue: the queue.
    :param serial: which job.
    :returns: its state, or ``None`` when no row has that serial.
    """
    return next((found.state for found in queue.jobs() if found.serial == serial), None)


def wait_for(predicate: Callable[[], bool]) -> bool:
    """Wait, at most :data:`TIMEOUT`, for something the worker does on its own.

    :param predicate: what must come to hold.
    :returns: whether it did.
    """
    deadline = monotonic() + TIMEOUT
    while monotonic() < deadline:
        if predicate():
            return True
        sleep(0.005)
    return predicate()


# endregion

# region Fixtures


@fixture(name="queue")
def queue_fixture() -> Iterator[TaskQueue]:
    """A fresh, real `TaskQueue`, shut down after the test.

    :returns: the queue.
    """
    built = TaskQueue()
    yield built
    built.shutdown(timeout=TIMEOUT)


# endregion

# region What is left


@mark.parametrize("state", [JobState.DONE, JobState.FAILED, JobState.CANCELED, JobState.PAUSED, JobState.WAITING])
def test_a_job_that_ended_any_way_is_not_waited_for(state: JobState) -> None:
    """Done, failed, canceled, paused or waiting: the quit waits for none of them.

    **Test steps:**

    * ask what is left of one row in that state, named and not
    * verify nothing is
    """
    rows = [status(1, state)]

    assert not QuitJob.left(rows, None, starts=True, me=None)
    assert not QuitJob.left(rows, frozenset({1}), starts=True, me=None)


def test_a_running_job_is_waited_for_only_when_named() -> None:
    """Finish and Quit names the jobs it waits for; another running job is not one of them.

    **Test steps:**

    * ask what is left of two running rows, one named
    * verify only that one is, and both when none is named
    """
    rows = [status(1, JobState.RUNNING), status(2, JobState.RUNNING)]

    assert [found.serial for found in QuitJob.left(rows, frozenset({2}), starts=True, me=None)] == [2]
    assert [found.serial for found in QuitJob.left(rows, None, starts=True, me=None)] == [1, 2]


def test_a_queued_job_is_waited_for_only_while_the_queue_starts_its_jobs() -> None:
    """Held starts mean a queued row never runs, so nothing waits for it.

    **Test steps:**

    * ask what is left of one queued row, with starts on and off
    """
    rows = [status(1, JobState.QUEUED)]

    assert [found.serial for found in QuitJob.left(rows, None, starts=True, me=None)] == [1]
    assert not QuitJob.left(rows, None, starts=False, me=None)


@mark.parametrize(
    ("parent_state", "waited"),
    [
        (JobState.RUNNING, True),
        (JobState.QUEUED, True),
        (JobState.FAILED, False),
        (JobState.PAUSED, False),
        (JobState.WAITING, False),
    ],
)
def test_a_child_is_waited_for_while_its_parent_is_bound_to_run(parent_state: JobState, waited: bool) -> None:
    """A child of a failed, paused or waiting parent never starts, so the quit does not wait for it.

    **Test steps:**

    * ask what is left of a queued child under a grandparent running and a parent in each state
    * verify the child is left exactly when its parent is still to run
    """
    rows = [status(1, JobState.RUNNING), status(2, parent_state, parent=1), status(3, JobState.QUEUED, parent=2)]

    left = [found.serial for found in QuitJob.left(rows, frozenset({3}), starts=True, me=None)]

    assert left == ([3] if waited else [])


def test_the_quit_never_waits_for_itself() -> None:
    """Its own row runs, and is no reason to wait.

    **Test steps:**

    * ask what is left with the quit's own running row among the rows
    """
    assert not QuitJob.left([status(7, JobState.RUNNING)], None, starts=True, me=7)


def test_the_row_names_the_running_job_first_and_counts_the_rest() -> None:
    """*Waiting for: <label>*, and *and N more* when there are more.

    **Test steps:**

    * ask for the step of one row, then of a queued and a running one
    """
    assert QuitJob.step([status(1, JobState.RUNNING, label="Move")]) == "waiting for: Move"
    two = [status(1, JobState.QUEUED, label="Verify"), status(2, JobState.RUNNING, label="Move")]
    assert QuitJob.step(two) == "waiting for: Move and 1 more"


# endregion

# region Running


def test_it_waits_for_the_running_job_then_is_due_and_runs_on_until_let_go(queue: TaskQueue) -> None:
    """The row runs beside the job it waits for, says so, and once that job has ended runs on until it is let
    go.

    **Test steps:**

    * run a held job, and queue the quit waiting for it
    * verify the quit's row says what it waits for and is not due
    * let the job go and verify the quit is due, and still running
    * let the quit go and verify its row is done
    """
    gate = GatedJob("Move")
    held = queue.enqueue(gate)
    assert gate.entered.wait(TIMEOUT)
    due = Due()
    quit_job = QuitJob(queue, {held}, due)

    serial = queue.enqueue(quit_job, always_starts=True)

    assert wait_for(lambda: any(found.step == "waiting for: Move" for found in queue.jobs()))
    assert not due.is_set()
    assert queue.jobs()[-1].label == QUIT_JOB_LABEL
    gate.let_finish()
    assert due.wait(TIMEOUT)
    assert wait_for(lambda: any(found.step == COUNTING_DOWN_STEP for found in queue.jobs()))
    assert state_of(queue, serial) is JobState.RUNNING
    assert due.rounds == [0]

    quit_job.release()

    assert wait_for(lambda: state_of(queue, serial) is JobState.DONE)


def test_retargeted_to_nothing_it_still_waits_for_a_running_job(queue: TaskQueue) -> None:
    """Waiting for nothing is no countdown over a running job: the quit holds starts and waits for what runs.

    **Test steps:**

    * run a held job, and the quit waiting for it
    * retarget the quit to nothing, and verify it is not due while the job runs, and the target was kept
    * let the job go and verify the quit is due
    """
    gate = GatedJob("Move")
    held = queue.enqueue(gate)
    assert gate.entered.wait(TIMEOUT)
    due = Due()
    quit_job = QuitJob(queue, {held}, due)
    queue.enqueue(quit_job, always_starts=True)
    assert wait_for(lambda: any(found.step for found in queue.jobs()))

    quit_job.wait_for(())

    assert not due.wait(0.3)
    assert quit_job.waits_for == frozenset()
    gate.let_finish()
    assert due.wait(TIMEOUT)


@mark.parametrize("stop", ["pause_job", "cancel"])
def test_a_pause_or_cancel_is_obeyed_and_the_quit_is_not_due(queue: TaskQueue, stop: str) -> None:
    """The quit stops as asked, and never says it is due.

    **Test steps:**

    * run a held job, and the quit waiting for it
    * pause or cancel the quit, and verify its row ends paused or canceled, not due
    """
    gate = GatedJob("Move")
    held = queue.enqueue(gate)
    assert gate.entered.wait(TIMEOUT)
    due = Due()
    serial = queue.enqueue(QuitJob(queue, {held}, due), always_starts=True)
    assert wait_for(lambda: state_of(queue, serial) is JobState.RUNNING)

    getattr(queue, stop)(serial)

    expected = JobState.PAUSED if stop == "pause_job" else JobState.CANCELED
    assert wait_for(lambda: state_of(queue, serial) is expected)
    assert not due.is_set()
    gate.let_finish()


def test_while_starts_are_held_every_running_job_is_waited_for() -> None:
    """A job started while the quit was paused runs on once starts are held again, so it is waited for, named or not.

    **Test steps:**

    * ask what is left of a running row not named, with starts on and with starts held
    """
    rows = [status(1, JobState.RUNNING)]

    assert not QuitJob.left(rows, frozenset(), starts=True, me=None)
    assert [found.serial for found in QuitJob.left(rows, frozenset(), starts=False, me=None)] == [1]


def test_starts_are_held_before_it_is_due(queue: TaskQueue) -> None:
    """Under Finish All nothing holds starts while the quit waits; it holds them itself before saying it is due, so no
    job starts between its last look and the countdown.

    **Test steps:**

    * queue the quit waiting for every job, on a queue starting its jobs
    * verify it is due, and the queue no longer starts its jobs
    """
    due = Due()

    queue.enqueue(QuitJob(queue, None, due), always_starts=True)

    assert due.wait(TIMEOUT)
    assert not queue.autostart


def test_a_quit_whose_row_is_gone_never_holds_starts(mocker: MockerFixture, queue: TaskQueue) -> None:
    """A cleared row is a quit called off: with nothing left to wait for it still holds no start, and is not due.

    **Test steps:**

    * make the queue answer that no row holds the quit, as once it is cleared
    * queue the quit waiting for nothing, and let it look
    * queue another job, let it end and clear it, and verify the quit looked again each time
    * verify starts are not held; cancel it, and verify it was never due
    """
    mocker.patch.object(queue, "job", return_value=None)
    looks = mocker.spy(queue, "hold_starts_if")
    due = Due()
    serial = queue.enqueue(QuitJob(queue, (), due), always_starts=True)
    assert wait_for(lambda: looks.call_count >= 1)

    gate = GatedJob("Verify")
    other = queue.enqueue(gate)
    gate.let_finish()
    assert wait_for(lambda: state_of(queue, other) is JobState.DONE)
    looked = looks.call_count
    queue.remove(other)

    assert wait_for(lambda: looks.call_count > looked)
    assert queue.autostart
    queue.cancel(serial)
    assert wait_for(lambda: state_of(queue, serial) is JobState.CANCELED)
    assert not due.is_set()


def test_retargeted_after_its_wait_was_over_it_waits_again(queue: TaskQueue) -> None:
    """A quit whose wait was over is not over for good: retargeted, it waits for what it is told now, and says it is
    due for the new round.

    **Test steps:**

    * queue the quit waiting for nothing, and wait for it to be due
    * run a held job, give starts back, and retarget the quit to every job
    * verify it is not due again while the job runs, and is, for the next round, once the job has ended
    """
    due = Due()
    quit_job = QuitJob(queue, (), due)
    queue.enqueue(quit_job, always_starts=True)
    assert wait_for(lambda: due.rounds == [0])
    queue.autostart = True
    gate = GatedJob("Verify")
    queue.enqueue(gate)
    assert gate.entered.wait(TIMEOUT)

    quit_job.wait_for(None)

    assert wait_for(lambda: any(found.step == "waiting for: Verify" for found in queue.jobs()))
    assert due.rounds == [0]
    gate.let_finish()
    assert wait_for(lambda: due.rounds == [0, 1])
    assert not queue.autostart
    quit_job.release()


def test_a_pause_is_obeyed_once_its_wait_is_over(queue: TaskQueue) -> None:
    """Under the countdown the row still obeys a pause: a queue shut down is not kept waiting.

    **Test steps:**

    * queue the quit waiting for nothing, and wait for it to be due
    * pause its row, and verify it ends paused
    """
    due = Due()
    serial = queue.enqueue(QuitJob(queue, (), due), always_starts=True)
    assert due.wait(TIMEOUT)

    queue.pause_job(serial)

    assert wait_for(lambda: state_of(queue, serial) is JobState.PAUSED)


def test_a_job_that_starts_despite_the_hold_is_waited_for_while_starts_are_held() -> None:
    """A save made while the quit holds every other start is to land first: queued, it is still to end, named or not;
    a plain queued job is not.

    **Test steps:**

    * ask what is left, with starts held and nothing named, of a queued job that always starts and one that does not
    * verify the same job is not waited for, unnamed, while the queue starts its jobs
    """
    rows = [replace(status(1, JobState.QUEUED), always_starts=True), status(2, JobState.QUEUED)]

    assert [found.serial for found in QuitJob.left(rows, frozenset(), starts=False, me=None)] == [1]
    assert not QuitJob.left(rows, frozenset(), starts=True, me=None)


def test_a_child_whose_parent_row_is_gone_is_waited_for() -> None:
    """A parent no row holds any more holds nothing: its queued child is bound to run.

    **Test steps:**

    * ask what is left of a queued child naming a parent that is not among the rows
    """
    rows = [status(3, JobState.QUEUED, parent=2)]

    assert [found.serial for found in QuitJob.left(rows, None, starts=True, me=None)] == [3]


# endregion
