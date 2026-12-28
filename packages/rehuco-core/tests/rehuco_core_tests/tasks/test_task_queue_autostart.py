"""Tests for :attr:`~rehuco_core.TaskQueue.autostart` (#770, [[appendices.task-queue#teardown]]): turned off, no job
starts and every row keeps its state, a running job runs on, and a job enqueued with ``always_starts`` starts all the
same.

Kept apart from `test_task_queue.py`, whose fakes and fixtures it imports, because that module is past its size cap.
On the frozen clock of `test_task_queue_waiting.py`, so a waiting row is due when the test says so.
"""

from time import monotonic, sleep

import pytest
from rehuco_core import PRIORITY_URGENT, JobState, JobStatus, TaskQueue
from rehuco_core.tasks import task_queue as task_queue_module

from .test_task_queue import (  # noqa: F401  # pylint: disable=unused-import
    TIMEOUT,
    GatedJob,
    RecordingJob,
    RecordingListener,
    listener_fixture,
    wait_for_state,
)
from .test_task_queue_chains import ChainedJob, lane_workers
from .test_task_queue_priority import YieldingJob, state_of
from .test_task_queue_waiting import (  # noqa: F401  # pylint: disable=unused-import
    LANE,
    NOT_YET,
    SHORT_WAIT,
    FrozenClock,
    WaitingJob,
    clock_fixture,
    queue_fixture,
)

# region Sample classes


def wait_for_state_within(listener: RecordingListener, serial: int, state: JobState) -> bool:
    """Watch for something that must not happen, for :data:`NOT_YET`.

    :param listener: the attached listener.
    :param serial: which job.
    :param state: the state that must not be reported.
    :returns: whether it was reported.
    """
    deadline = monotonic() + NOT_YET
    while monotonic() < deadline:
        if state in listener.states_of(serial):
            return True
        sleep(0.001)
    return state in listener.states_of(serial)


# endregion

# region Holding starts


def test_a_new_queue_starts_its_jobs(queue: TaskQueue) -> None:
    """``autostart`` is on until someone turns it off, and turning it off pauses nothing.

    **Test steps:**

    * read it on a new queue
    * turn it off with a job queued, and verify the queue does not read as paused
    """
    assert queue.autostart
    gate = GatedJob()
    queue.enqueue(gate)
    assert gate.entered.wait(TIMEOUT)
    queue.enqueue(RecordingJob("queued"))

    queue.autostart = False

    assert not queue.autostart
    assert not queue.paused
    gate.release.set()


def test_nothing_starts_while_off_and_the_running_job_runs_on(
    queue: TaskQueue, listener: RecordingListener, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The running job finishes, the ones queued stay queued, and go once starts are back on.

    The job outside the held one's lane is queued only once starts are off: nothing else holds it back, so
    ``autostart`` promises nothing about it before that.

    **Test steps:**

    * shorten the idle wait, run a held job and queue one behind it in its lane
    * turn ``autostart`` off, queue one outside the lane and let the held job go
    * verify it finished, both queued ones are still queued and its lane's worker has gone idle
    * turn ``autostart`` on and verify both run
    """
    monkeypatch.setattr(task_queue_module, "WORKER_IDLE_SECONDS", 0.001)
    gate = ChainedJob("held", LANE)
    running = queue.enqueue(gate)
    assert gate.entered.wait(TIMEOUT)
    queued_in_lane = queue.enqueue(ChainedJob("behind", LANE))

    queue.autostart = False
    queued = queue.enqueue(RecordingJob("queued"))
    gate.release.set()

    assert wait_for_state(listener, running, JobState.DONE)
    for worker in lane_workers(LANE):
        worker.join(TIMEOUT)
    assert not lane_workers(LANE)
    assert state_of(queue, queued) is JobState.QUEUED
    assert state_of(queue, queued_in_lane) is JobState.QUEUED

    queue.autostart = True

    assert wait_for_state(listener, queued, JobState.DONE)
    assert wait_for_state(listener, queued_in_lane, JobState.RUNNING)
    job = queue.job(queued_in_lane)
    assert isinstance(job, ChainedJob)
    job.release.set()
    assert wait_for_state(listener, queued_in_lane, JobState.DONE)


def test_a_waiting_row_stays_waiting_past_its_wait_until_starts_are_back(
    queue: TaskQueue, listener: RecordingListener, clock: FrozenClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A wait that ends while starts are held leaves the row waiting, with its reason, rather than queued.

    **Test steps:**

    * shorten the idle wait, and run a job that waits
    * turn ``autostart`` off, move the clock past the wait
    * verify the row is still waiting and the job was not run again, and the lane's worker has gone
    * turn ``autostart`` on and verify the job runs again and finishes
    """
    monkeypatch.setattr(task_queue_module, "WORKER_IDLE_SECONDS", 0.001)
    job = WaitingJob()
    serial = queue.enqueue(job)
    assert wait_for_state(listener, serial, JobState.WAITING)

    queue.autostart = False
    clock.advance(SHORT_WAIT)

    for worker in lane_workers(LANE):
        worker.join(TIMEOUT)
    assert not lane_workers(LANE)
    assert not job.reran.wait(NOT_YET)
    assert state_of(queue, serial) is JobState.WAITING
    assert JobState.QUEUED not in listener.states_of(serial)

    queue.autostart = True

    assert wait_for_state(listener, serial, JobState.DONE)
    assert job.runs == 2


def test_a_job_that_always_starts_runs_while_starts_are_held(queue: TaskQueue, listener: RecordingListener) -> None:
    """The exemption is the job's alone: one queued beside it still waits.

    **Test steps:**

    * turn ``autostart`` off
    * queue a plain job and one that always starts
    * verify the second finishes and the first stays queued
    """
    queue.autostart = False

    held = queue.enqueue(RecordingJob("held"))
    exempt = queue.enqueue(RecordingJob("quit"), always_starts=True)

    assert wait_for_state(listener, exempt, JobState.DONE)
    assert not wait_for_state_within(listener, held, JobState.RUNNING)
    assert state_of(queue, held) is JobState.QUEUED


# endregion

# region Holding starts in one step


def test_starts_are_held_in_one_step_only_when_the_rows_say_so(queue: TaskQueue) -> None:
    """``hold_starts_if`` shows the rows and holds starts only on a yes; the look may read the queue again.

    **Test steps:**

    * queue a job and let it finish
    * ask with a look that says no, and verify starts are not held
    * ask with a look reading ``autostart`` and the rows, and verify starts are held
    """
    serial = queue.enqueue(RecordingJob("done"))
    assert queue.wait_until_idle(5.0)
    seen: list[tuple[int, ...]] = []

    def no(rows: tuple[JobStatus, ...]) -> bool:
        seen.append(tuple(row.serial for row in rows))
        return False

    assert not queue.hold_starts_if(no)
    assert queue.autostart
    assert seen == [(serial,)]

    assert queue.hold_starts_if(lambda rows: queue.autostart and len(rows) == 1)
    assert not queue.autostart


# endregion

# region Giving way


def test_a_0_queued_while_starts_are_held_stops_nobody(queue: TaskQueue, listener: RecordingListener) -> None:
    """The running job is not asked to give way to a job that cannot start, so it runs to its end in one run.

    **Test steps:**

    * run a job that gives way when asked
    * turn ``autostart`` off and queue a 0 in its chain
    * verify the job is still running, then let it go and verify it finished in its one run
    """
    copy = YieldingJob()
    serial = queue.enqueue(copy)
    assert wait_for_state(listener, serial, JobState.RUNNING)
    queue.autostart = False

    zero = RecordingJob("verify")
    zero.priority = PRIORITY_URGENT
    queue.enqueue(zero)

    assert not wait_for_state_within(listener, serial, JobState.QUEUED)
    copy.release.set()
    assert wait_for_state(listener, serial, JobState.DONE)
    assert copy.runs == 1


def test_turning_starts_off_takes_back_a_give_way_already_asked(queue: TaskQueue, listener: RecordingListener) -> None:
    """A job asked to give way before it looked is let go on when starts are held.

    **Test steps:**

    * run a job held before its first checkpoint, and queue a 0 behind it, which asks it to give way
    * turn ``autostart`` off, then let the job go
    * verify it ran to its end in its one run
    """
    copy = YieldingJob(gated=True)
    serial = queue.enqueue(copy)
    assert wait_for_state(listener, serial, JobState.RUNNING)
    zero = RecordingJob("verify")
    zero.priority = PRIORITY_URGENT
    queue.enqueue(zero)

    queue.autostart = False
    copy.gate.set()
    copy.release.set()

    assert wait_for_state(listener, serial, JobState.DONE)
    assert copy.runs == 1


# endregion
