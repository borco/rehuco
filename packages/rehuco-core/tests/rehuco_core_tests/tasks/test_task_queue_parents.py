"""Tests for parent jobs (#765, [[appendices.task-queue#parent]]): a job queued with a parent never starts before that
parent has succeeded, keeps a number no lower than its parent's and a row below it, and goes when a parent that has not
succeeded is removed.

Kept apart from `test_task_queue.py`, whose fakes and fixtures it imports, because that module is past its size cap.
"""

from collections.abc import Callable
from time import sleep
from typing import Final

import pytest
from pytest import mark
from rehuco_core import (
    PRIORITY_BACKGROUND,
    PRIORITY_DEFAULT,
    PRIORITY_LOW,
    PRIORITY_URGENT,
    JobControl,
    JobState,
    JobStatus,
    TaskQueue,
)
from rehuco_core.tasks.task_queue import WAITING_FOR_MESSAGE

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
from .test_task_queue_priority import NOT_YET, YieldingJob, state_of, statuses_of

PARENT_LABEL: Final = "convert"
"""The label of the parent most tests below queue."""

WAITING_FOR: Final = WAITING_FOR_MESSAGE.format(label=PARENT_LABEL)
"""The message of a job held by it."""

# region Sample classes


class FailingOnceJob(SampleJob):
    """A job that fails its first run and succeeds on the next -- a parent the user retries.

    :param label: the job's label.
    :param order: where it appends its label as it succeeds.
    """

    def __init__(self, label: str = PARENT_LABEL, order: list[str] | None = None) -> None:
        super().__init__(label)
        self.__order: Final = order
        self.runs = 0

    def run(self, control: JobControl) -> None:
        """Fail the first time, then succeed.

        :param control: unused.
        :raises RuntimeError: on the first run.
        """
        del control
        self.runs += 1
        if self.runs == 1:
            raise RuntimeError("the disk went away")
        if self.__order is not None:
            self.__order.append(self.label)


# endregion

# region Helpers


def job(label: str, order: list[str] | None = None, priority: int = PRIORITY_DEFAULT) -> RecordingJob:
    """A job that records when it ran.

    :param label: its label.
    :param order: where it appends its label as it finishes.
    :param priority: its number.
    :returns: the job.
    """
    made = RecordingJob(label, order)
    made.priority = priority
    return made


def held_chain(queue: TaskQueue) -> GatedJob:
    """Hold the disk chain with a running job, so what is queued behind it waits.

    :param queue: the queue.
    :returns: the running job, to let go.
    """
    gate = GatedJob()
    queue.enqueue(gate)
    assert gate.entered.wait(TIMEOUT)
    return gate


def status_of(queue: TaskQueue, serial: int) -> JobStatus:
    """One job's status now.

    :param queue: the queue.
    :param serial: which job.
    :returns: its status.
    """
    return next(status for status in queue.jobs() if status.serial == serial)


def labels(queue: TaskQueue) -> list[str]:
    """The rows' labels, in the queue's order.

    :param queue: the queue.
    :returns: the labels.
    """
    return [status.label for status in queue.jobs()]


# endregion

# region A child waits for its parent


def test_a_child_waits_for_its_parent_in_another_chain_then_runs_and_is_let_go(
    queue: TaskQueue, listener: RecordingListener, settles: Callable[[Callable[[], bool]], None]
) -> None:
    """A child whose own chain is free still waits, *Waiting for:* its parent, and runs once the parent succeeded.

    **Test steps:**

    * queue a parent behind a running job, and a child of it that runs in a line of its own
    * verify the child stays queued, waiting for the parent and saying so
    * let the chain go
    * verify the parent ran first, and the child was let go -- no parent, no message -- and ran
    """
    gate = held_chain(queue)
    order: list[str] = []
    parent = queue.enqueue(job(PARENT_LABEL, order))
    unchained = job("check", order)
    unchained.chain = None

    child = queue.enqueue(unchained, parent=parent)

    sleep(NOT_YET)
    held = status_of(queue, child)
    assert (held.state, held.parent, held.message) == (JobState.QUEUED, parent, WAITING_FOR)
    gate.release.set()
    settles(lambda: order == [PARENT_LABEL, "check"])
    assert wait_for_state(listener, child, JobState.DONE)
    let_go = [status for status in statuses_of(listener, child) if status.state is JobState.QUEUED]
    assert [(status.parent, status.message) for status in let_go] == [(None, None)]


@mark.parametrize(("asked", "queued"), [(PRIORITY_URGENT, PRIORITY_LOW), (PRIORITY_BACKGROUND, PRIORITY_BACKGROUND)])
def test_a_child_is_queued_with_its_parents_number_or_a_greater_one(queue: TaskQueue, asked: int, queued: int) -> None:
    """A child never has the higher priority: a lower number is raised to its parent's.

    **Test steps:**

    * queue a 10 behind a running job, and a child of it asked for with 0 or with 15
    * verify the child's number is 10 or 15
    """
    gate = held_chain(queue)
    parent = queue.enqueue(job(PARENT_LABEL, priority=PRIORITY_LOW))

    child = queue.enqueue(job("check", priority=asked), parent=parent)

    assert status_of(queue, child).priority == queued
    gate.release.set()


def test_a_parent_that_has_already_succeeded_holds_nothing(
    queue: TaskQueue, listener: RecordingListener, settles: Callable[[Callable[[], bool]], None]
) -> None:
    """A child queued after its parent is done runs as any job does.

    **Test steps:**

    * run a job to its end
    * queue a child of it
    * verify the child names no parent and runs
    """
    parent = queue.enqueue(job(PARENT_LABEL))
    settles(lambda: state_of(queue, parent) is JobState.DONE)

    child = queue.enqueue(job("check"), parent=parent)

    assert wait_for_state(listener, child, JobState.DONE)
    assert all(status.parent is None for status in statuses_of(listener, child))


def test_a_parent_not_in_the_queue_is_refused(queue: TaskQueue) -> None:
    """A serial naming no job is a caller's mistake, and nothing is queued.

    **Test steps:**

    * queue a job with a parent no row has
    * verify it raises and the queue is still empty
    """
    with pytest.raises(ValueError, match="not in the queue"):
        queue.enqueue(job("check"), parent=41)

    assert not queue.jobs()


def test_a_held_child_holds_nobody(queue: TaskQueue, listener: RecordingListener) -> None:
    """A 0 held by its parent stops no running job, and the 5 queued after it runs before it.

    **Test steps:**

    * run a job that would give way, and queue a 0 behind it, then pause that 0
    * queue a child of the paused 0, itself a 0, and a 5 after it
    * let the running job go
    * verify it ran once to its end, the 5 ran too, and the child is still waiting
    """
    copy = YieldingJob(gated=True)
    serial = queue.enqueue(copy)
    assert wait_for_state(listener, serial, JobState.RUNNING)
    parent = queue.enqueue(job(PARENT_LABEL, priority=PRIORITY_URGENT))
    queue.pause_job(parent)
    child = queue.enqueue(job("check", priority=PRIORITY_URGENT), parent=parent)
    after = queue.enqueue(job("after"))

    copy.gate.set()
    copy.release.set()

    assert wait_for_state(listener, after, JobState.DONE)
    assert copy.runs == 1
    assert (state_of(queue, child), status_of(queue, child).message) == (JobState.QUEUED, WAITING_FOR)


def test_a_0_let_go_by_its_parent_stops_the_running_job_of_its_chain(
    queue: TaskQueue, listener: RecordingListener, settles: Callable[[Callable[[], bool]], None]
) -> None:
    """Held, a 0 stops nobody; once its parent succeeded it is a 0 like any other.

    **Test steps:**

    * run a job that would give way in the disk chain
    * queue a 0 child of a 0 parent that runs in a line of its own, held until let go
    * verify the running job is not stopped while the parent is held
    * let the parent go
    * verify the child ran and the running job gave way to it, once
    """
    copy = YieldingJob()
    serial = queue.enqueue(copy)
    assert wait_for_state(listener, serial, JobState.RUNNING)
    parent_job = GatedJob(PARENT_LABEL)
    parent_job.chain = None
    parent_job.priority = PRIORITY_URGENT  # a child is no lower than its parent
    parent = queue.enqueue(parent_job)
    assert parent_job.entered.wait(TIMEOUT)
    order: list[str] = []
    child = queue.enqueue(job("check", order, PRIORITY_URGENT), parent=parent)
    sleep(NOT_YET)
    assert copy.runs == 1 and state_of(queue, serial) is JobState.RUNNING

    parent_job.release.set()

    settles(lambda: order == ["check"] and copy.runs == 2)
    assert state_of(queue, child) is JobState.DONE
    copy.release.set()
    assert wait_for_state(listener, serial, JobState.DONE)


@mark.parametrize("stopped", ["fail", "cancel"])
def test_a_parent_that_failed_or_was_canceled_holds_its_children_until_it_succeeds(
    queue: TaskQueue,
    listener: RecordingListener,
    settles: Callable[[Callable[[], bool]], None],
    stopped: str,
) -> None:
    """The children stay queued, not paused, and run by themselves once the parent is retried and succeeds.

    **Test steps:**

    * queue a parent and a child of it behind a running job
    * let the parent fail its run, or cancel it before it runs
    * verify the child is still queued and waiting
    * retry the parent
    * verify the parent, then the child, ran
    """
    gate = held_chain(queue)
    order: list[str] = []
    flaky = FailingOnceJob(order=order)
    if stopped == "cancel":
        flaky.runs = 1  # its one run is the retried one
    parent = queue.enqueue(flaky)
    child = queue.enqueue(job("check", order), parent=parent)
    if stopped == "cancel":
        queue.cancel(parent)
    gate.release.set()
    settles(lambda: state_of(queue, parent) in (JobState.FAILED, JobState.CANCELED))
    sleep(NOT_YET)
    assert (state_of(queue, child), status_of(queue, child).message) == (JobState.QUEUED, WAITING_FOR)

    queue.retry(parent)

    settles(lambda: order == [PARENT_LABEL, "check"])
    assert JobState.PAUSED not in listener.states_of(child)


def test_resume_on_a_paused_child_puts_it_back_in_line_where_it_still_waits(
    queue: TaskQueue, settles: Callable[[Callable[[], bool]], None]
) -> None:
    """Pausing a child holds it as any job; resuming it queues it again, still waiting for its parent.

    **Test steps:**

    * queue a parent and a child of it behind a running job
    * pause the child, then resume it
    * verify it is queued and waiting
    * let the chain go
    * verify the parent ran first
    """
    gate = held_chain(queue)
    order: list[str] = []
    parent = queue.enqueue(job(PARENT_LABEL, order))
    child = queue.enqueue(job("check", order), parent=parent)
    queue.pause_job(child)
    assert (state_of(queue, child), status_of(queue, child).message) == (JobState.PAUSED, None)

    queue.resume_job(child)

    assert (state_of(queue, child), status_of(queue, child).message) == (JobState.QUEUED, WAITING_FOR)
    gate.release.set()
    settles(lambda: order == [PARENT_LABEL, "check"])


def test_a_renamed_parent_is_named_on_its_childrens_rows(queue: TaskQueue, listener: RecordingListener) -> None:
    """A child says whom it waits for by the parent's label of the moment.

    **Test steps:**

    * queue a parent and a child of it behind a running job
    * rename the parent and tell the queue
    * verify the child's row was announced waiting for the new label
    """
    gate = held_chain(queue)
    named = job(PARENT_LABEL)
    parent = queue.enqueue(named)
    child = queue.enqueue(job("check"), parent=parent)

    named.label = "convert again"
    queue.resync_label(parent)

    assert statuses_of(listener, child)[-1].message == WAITING_FOR_MESSAGE.format(label="convert again")
    gate.release.set()


# endregion

# region Lowering a child's priority


def test_lowering_a_childs_priority_lowers_the_jobs_it_waits_for(queue: TaskQueue, listener: RecordingListener) -> None:
    """A Verify pressed on a record still being imported makes the import a 0 too (#771), and each row is announced,
    so whoever keeps the queue on disk writes its new number.

    **Test steps:**

    * queue a 10, a 10 child of it and a 10 child of that, behind a running job
    * lower the youngest one's priority to 0
    * verify all three are 0s, and each was announced as one, from the topmost down: a child is never written below
      its parent
    """
    gate = held_chain(queue)
    grandparent = queue.enqueue(job("scan", priority=PRIORITY_LOW))
    parent = queue.enqueue(job(PARENT_LABEL, priority=PRIORITY_LOW), parent=grandparent)
    child = queue.enqueue(job("check", priority=PRIORITY_LOW), parent=parent)

    assert queue.lower_priority(child, PRIORITY_URGENT)

    chain = (grandparent, parent, child)
    assert [status_of(queue, serial).priority for serial in chain] == [PRIORITY_URGENT] * 3
    assert [status.serial for status in listener.updated if status.priority == PRIORITY_URGENT] == list(chain)
    gate.release.set()


def test_the_other_children_of_the_jobs_a_child_waits_for_keep_their_numbers(queue: TaskQueue) -> None:
    """Only the jobs the child waits for are lowered.

    **Test steps:**

    * queue a 10 with two 10 children, one of which has two 10 children, behind a running job
    * lower the priority of one of the youngest to 0
    * verify its parent's other child, and that one's other child, are still 10s
    """
    gate = held_chain(queue)
    grandparent = queue.enqueue(job("scan", priority=PRIORITY_LOW))
    parent = queue.enqueue(job(PARENT_LABEL, priority=PRIORITY_LOW), parent=grandparent)
    sibling = queue.enqueue(job("other", priority=PRIORITY_LOW), parent=grandparent)
    child = queue.enqueue(job("check", priority=PRIORITY_LOW), parent=parent)
    twin = queue.enqueue(job("other check", priority=PRIORITY_LOW), parent=parent)

    assert queue.lower_priority(child, PRIORITY_URGENT)

    assert (status_of(queue, sibling).priority, status_of(queue, twin).priority) == (PRIORITY_LOW, PRIORITY_LOW)
    assert status_of(queue, parent).priority == PRIORITY_URGENT
    gate.release.set()


def test_a_parent_already_at_a_lower_number_is_left_as_it_is(queue: TaskQueue, listener: RecordingListener) -> None:
    """Lowering a priority never raises a number.

    **Test steps:**

    * queue a 5 and a 15 child of it behind a running job
    * lower the child's priority to 10
    * verify the parent is still a 5 and was not announced again, and the child is a 10
    """
    gate = held_chain(queue)
    parent = queue.enqueue(job(PARENT_LABEL, priority=PRIORITY_DEFAULT))
    child = queue.enqueue(job("check", priority=PRIORITY_BACKGROUND), parent=parent)
    announced = len(statuses_of(listener, parent))

    assert queue.lower_priority(child, PRIORITY_LOW)

    assert (status_of(queue, parent).priority, status_of(queue, child).priority) == (PRIORITY_DEFAULT, PRIORITY_LOW)
    assert len(statuses_of(listener, parent)) == announced
    gate.release.set()


def test_a_running_parent_takes_the_number_too_and_keeps_it_once_paused(
    queue: TaskQueue, listener: RecordingListener, settles: Callable[[Callable[[], bool]], None]
) -> None:
    """What was asked for is not lost when the running parent stops: paused, it is still a 0, and so is its child.

    **Test steps:**

    * run a 10, and queue a 15 child of it
    * lower the child's priority to 0
    * verify both are 0s, and the parent was announced as one
    * pause the parent and let it reach its checkpoint
    * verify it is paused as a 0, and its child is still a 0
    """
    gate = GatedJob()
    gate.priority = PRIORITY_LOW
    parent = queue.enqueue(gate)
    assert gate.entered.wait(TIMEOUT)
    child = queue.enqueue(job("check", priority=PRIORITY_BACKGROUND), parent=parent)

    assert queue.lower_priority(child, PRIORITY_URGENT)

    assert (status_of(queue, parent).priority, status_of(queue, child).priority) == (PRIORITY_URGENT, PRIORITY_URGENT)
    assert statuses_of(listener, parent)[-1].priority == PRIORITY_URGENT
    queue.pause_job(parent)
    gate.release.set()
    settles(lambda: state_of(queue, parent) is JobState.PAUSED)
    assert (status_of(queue, parent).priority, status_of(queue, child).priority) == (PRIORITY_URGENT, PRIORITY_URGENT)
    queue.cancel(parent)


def test_a_canceled_parent_takes_the_number_and_stays_canceled(queue: TaskQueue) -> None:
    """Nothing is retried for it: the number is there for when someone does.

    **Test steps:**

    * queue a 10 and a 10 child of it behind a running job, and cancel the parent
    * lower the child's priority to 0
    * verify the parent is still canceled, as a 0, and the child waits for it, as a 0
    """
    gate = held_chain(queue)
    parent = queue.enqueue(job(PARENT_LABEL, priority=PRIORITY_LOW))
    child = queue.enqueue(job("check", priority=PRIORITY_LOW), parent=parent)
    queue.cancel(parent)

    assert queue.lower_priority(child, PRIORITY_URGENT)

    assert (state_of(queue, parent), status_of(queue, parent).priority) == (JobState.CANCELED, PRIORITY_URGENT)
    assert (state_of(queue, child), status_of(queue, child).priority) == (JobState.QUEUED, PRIORITY_URGENT)
    gate.release.set()


def test_a_parent_brought_to_0_makes_the_running_job_give_way(
    queue: TaskQueue, settles: Callable[[Callable[[], bool]], None]
) -> None:
    """The import runs at once, then its check, then the job that gave way goes on.

    **Test steps:**

    * run a 5 that gives way when asked, and queue a 10 with a 10 child of it
    * lower the child's priority to 0
    * verify the parent ran, then the child, while the 5 waited, and that the 5 runs again
    """
    copy = YieldingJob()
    queue.enqueue(copy)
    settles(lambda: copy.runs == 1)
    order: list[str] = []
    parent = queue.enqueue(job(PARENT_LABEL, order, PRIORITY_LOW))
    child = queue.enqueue(job("check", order, PRIORITY_LOW), parent=parent)

    assert queue.lower_priority(child, PRIORITY_URGENT)

    settles(lambda: order == [PARENT_LABEL, "check"] and copy.runs == 2)
    copy.release.set()


def test_a_child_someone_paused_still_makes_its_parent_a_0(
    queue: TaskQueue, settles: Callable[[Callable[[], bool]], None]
) -> None:
    """Asking again lowers the jobs a child waits for whatever state the child is in (the owner's word, #771): the
    parent runs at once, and the child stays paused, as a 0.

    **Test steps:**

    * run a 5 that gives way when asked, queue a 10 with a 10 child of it, and pause the child by hand
    * lower the child's priority to 0
    * verify the parent ran while the 5 waited, and the child is still paused, as a 0
    """
    copy = YieldingJob()
    queue.enqueue(copy)
    settles(lambda: copy.runs == 1)
    order: list[str] = []
    parent = queue.enqueue(job(PARENT_LABEL, order, PRIORITY_LOW))
    child = queue.enqueue(job("check", order, PRIORITY_LOW), parent=parent)
    queue.pause_job(child)

    assert queue.lower_priority(child, PRIORITY_URGENT)

    settles(lambda: order == [PARENT_LABEL] and copy.runs == 2)
    assert (state_of(queue, child), status_of(queue, child).priority) == (JobState.PAUSED, PRIORITY_URGENT)
    copy.release.set()


def test_a_parent_the_app_held_goes_back_in_line_with_its_child(queue: TaskQueue) -> None:
    """The pause a quit asks is the app's, so lowering a child's priority puts the jobs it waits for back in line too.

    **Test steps:**

    * queue a 10 and a 10 child of it behind a running job, then pause the queue as the app
    * lower the child's priority to 0
    * verify both are queued again, as 0s
    """
    gate = held_chain(queue)
    parent = queue.enqueue(job(PARENT_LABEL, priority=PRIORITY_LOW))
    child = queue.enqueue(job("check", priority=PRIORITY_LOW), parent=parent)
    queue.pause(by_app=True)
    assert state_of(queue, parent) is JobState.PAUSED

    assert queue.lower_priority(child, PRIORITY_URGENT)

    assert [(state_of(queue, serial), status_of(queue, serial).priority) for serial in (parent, child)] == [
        (JobState.QUEUED, PRIORITY_URGENT)
    ] * 2
    gate.release.set()


def test_a_parent_someone_paused_stays_paused_with_the_lower_number(queue: TaskQueue) -> None:
    """A hold someone asked for is theirs to lift.

    **Test steps:**

    * queue a 10 and a 10 child of it behind a running job, and pause the parent by hand
    * lower the child's priority to 0
    * verify the parent is still paused, as a 0, and the child waits for it, as a 0
    """
    gate = held_chain(queue)
    parent = queue.enqueue(job(PARENT_LABEL, priority=PRIORITY_LOW))
    child = queue.enqueue(job("check", priority=PRIORITY_LOW), parent=parent)
    queue.pause_job(parent)

    assert queue.lower_priority(child, PRIORITY_URGENT)

    assert (state_of(queue, parent), status_of(queue, parent).priority) == (JobState.PAUSED, PRIORITY_URGENT)
    assert (status_of(queue, child).message, status_of(queue, child).priority) == (WAITING_FOR, PRIORITY_URGENT)
    gate.release.set()


# endregion

# region Rows


def test_a_child_moved_up_stops_right_below_its_parent(queue: TaskQueue, listener: RecordingListener) -> None:
    """A child's row is never above its parent's.

    **Test steps:**

    * queue a parent, another job, and a child of the parent, behind a running job
    * move the child to the top
    * verify it stands right below its parent
    """
    gate = held_chain(queue)
    parent = queue.enqueue(job(PARENT_LABEL))
    queue.enqueue(job("other"))
    child = queue.enqueue(job("check"), parent=parent)

    queue.move(child, 0)

    assert labels(queue) == ["gated", PARENT_LABEL, "check", "other"]
    assert len(listener.reordered) == 1
    gate.release.set()


def test_a_child_right_below_its_parent_moved_up_does_not_move(queue: TaskQueue, listener: RecordingListener) -> None:
    """Nothing changed, so nothing is announced.

    **Test steps:**

    * queue a parent and a child of it behind a running job
    * move the child to the top
    * verify the order is unchanged and no reorder was announced
    """
    gate = held_chain(queue)
    parent = queue.enqueue(job(PARENT_LABEL))
    child = queue.enqueue(job("check"), parent=parent)

    queue.move(child, 0)

    assert labels(queue) == ["gated", PARENT_LABEL, "check"]
    assert not listener.reordered
    gate.release.set()


def test_a_child_stays_below_a_failed_parent_that_stands_below_every_movable_row(queue: TaskQueue) -> None:
    """A parent past the rows that can move still bounds its child.

    **Test steps:**

    * queue a job, a parent and a child of it behind a running job, and fail the parent
    * move the child to the top
    * verify it still stands below its parent
    """
    gate = held_chain(queue)
    queue.enqueue(job("other"))
    parent = queue.enqueue(job(PARENT_LABEL))
    child = queue.enqueue(job("check"), parent=parent)
    queue.fail(parent, "The record is gone.")

    queue.move(child, 0)

    assert labels(queue) == ["gated", "other", PARENT_LABEL, "check"]
    gate.release.set()


@mark.parametrize(("moved", "index"), [("first", 1), ("first", 0), ("last", 3), ("last", 99)])
def test_a_row_already_at_the_end_of_the_movable_rows_stays_beside_a_finished_one(
    queue: TaskQueue, listener: RecordingListener, moved: str, index: int
) -> None:
    """Up on the topmost movable row, or Down on the lowest, never sends it across a finished row the other way.

    **Test steps:**

    * queue a job, a canceled job and another job behind a running job
    * move the first one up, or to where it is; move the last one down, or to where it is
    * verify nothing moved and no reorder was announced
    """
    gate = held_chain(queue)
    serials = {label: queue.enqueue(job(label)) for label in ("first", "canceled", "last")}
    queue.cancel(serials["canceled"])

    queue.move(serials[moved], index)

    assert labels(queue) == ["gated", "first", "canceled", "last"]
    assert not listener.reordered
    gate.release.set()


@mark.parametrize(
    ("index", "expected"),
    [
        (99, ["gated", "other", "last", PARENT_LABEL, "check", "deeper"]),
        (1, [PARENT_LABEL, "check", "deeper", "other", "last"]),
    ],
)
def test_a_moved_parent_takes_its_children_and_theirs_along_in_the_order_they_had(
    queue: TaskQueue, index: int, expected: list[str]
) -> None:
    """Moved up or down, a parent's children and theirs follow right below it.

    **Test steps:**

    * queue a parent, another job, a child of the parent, a child of that child and a last job, behind a running job
    * move the parent to the bottom, or -- from there -- back to the top
    * verify the three stand together, in the order they had
    """
    gate = held_chain(queue)
    parent = queue.enqueue(job(PARENT_LABEL))
    queue.enqueue(job("other"))
    child = queue.enqueue(job("check"), parent=parent)
    queue.enqueue(job("deeper"), parent=child)
    queue.enqueue(job("last"))
    if index == 1:
        queue.move(parent, 99)

    queue.move(parent, index)

    assert labels(queue) == (expected if index == 99 else ["gated", *expected])
    gate.release.set()


# endregion

# region Removing


def test_removing_a_parent_removes_its_children_and_theirs(queue: TaskQueue, listener: RecordingListener) -> None:
    """They could never run, so they go with it, and the queue names them first.

    **Test steps:**

    * queue a parent, a child, a child of that child and another job, behind a running job
    * ask which jobs go with the parent, and with the parent and its child
    * remove the parent
    * verify the answers named the descendants only, and all three went in one removal
    """
    gate = held_chain(queue)
    parent = queue.enqueue(job(PARENT_LABEL))
    child = queue.enqueue(job("check"), parent=parent)
    deeper = queue.enqueue(job("deeper"), parent=child)
    queue.enqueue(job("other"))

    assert queue.removed_with(parent) == (child, deeper)
    assert queue.removed_with(parent, child, 99) == (deeper,)

    queue.remove(parent)

    assert listener.removed == [(parent, child, deeper)]
    assert labels(queue) == ["gated", "other"]
    gate.release.set()


def test_removing_a_child_leaves_its_parent(queue: TaskQueue) -> None:
    """Only what a removed job holds goes with it.

    **Test steps:**

    * queue a parent and a child of it behind a running job
    * remove the child
    * verify the parent is still queued
    """
    gate = held_chain(queue)
    parent = queue.enqueue(job(PARENT_LABEL))
    child = queue.enqueue(job("check"), parent=parent)

    assert queue.removed_with(child) == ()
    queue.remove(child)

    assert labels(queue) == ["gated", PARENT_LABEL]
    gate.release.set()


def test_a_parent_that_succeeded_is_removed_alone(
    queue: TaskQueue, listener: RecordingListener, settles: Callable[[Callable[[], bool]], None]
) -> None:
    """Its children were let go, so clearing its finished row touches none of them.

    **Test steps:**

    * run a parent with a paused child of it
    * once the parent is done, remove it
    * verify the child is still there
    """
    gate = held_chain(queue)
    parent = queue.enqueue(job(PARENT_LABEL))
    child = queue.enqueue(job("check"), parent=parent)
    queue.pause_job(child)
    gate.release.set()
    settles(lambda: state_of(queue, parent) is JobState.DONE)

    assert queue.removed_with(parent) == ()
    queue.remove(parent)

    assert [status.serial for status in queue.jobs()][-1] == child
    assert listener.removed == [(parent,)]


# endregion
