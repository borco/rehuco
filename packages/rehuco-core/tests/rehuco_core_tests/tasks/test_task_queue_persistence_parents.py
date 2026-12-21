"""Tests for what a restart keeps of parent jobs (#765, [[appendices.task-queue#parent]]): every row is written with a
uid, a child with its parent's, and a child whose parent does not come back is dropped with it.

Kept apart from `test_task_queue_persistence.py`, whose fakes and fixtures it imports, so that module stays under its
size cap.
"""

import logging
from collections.abc import Callable
from time import sleep

import pytest
from pytest import mark
from rehuco_core import PRIORITY_LOW, PRIORITY_URGENT, JobState, TaskJobRegistry, TaskQueue, TaskQueueItem

from .test_task_queue_persistence import (  # noqa: F401  # pylint: disable=unused-import
    CounterJob,
    queue_fixture,
    registry_fixture,
    settles_fixture,
)
from .test_task_queue_persistence_priority import held_counter, item_of
from .test_task_queue_priority import NOT_YET

# region Helpers


def item(label: str, job_state: str = "queued", uid: str | None = None, parent: str | None = None) -> TaskQueueItem:
    """A saved counter's item.

    :param label: its label.
    :param job_state: the state it was written in.
    :param uid: its uid, or ``None`` for an item from before #765.
    :param parent: its parent's uid, or ``None``.
    :returns: the item.
    """
    made: TaskQueueItem = {"kind": "counter", "label": label, "job_state": job_state, "state": {"cursor": 0}}
    if uid is not None:
        made["uid"] = uid
    if parent is not None:
        made["parent"] = parent
    return made


# endregion

# region Writing


def test_every_row_is_written_with_a_uid_and_a_child_with_its_parents(queue: TaskQueue) -> None:
    """A serial starts again at each launch, so the link is written by uid.

    **Test steps:**

    * queue a parent and a child of it behind a running job
    * verify every row has a uid of its own, the child names its parent's, and no other row names one
    """
    gate, parent = held_counter(queue)
    queue.enqueue(CounterJob("check"), parent=parent)

    items = queue.serialize()

    uids = [saved.get("uid") for saved in items]
    assert all(isinstance(uid, str) and uid for uid in uids) and len(set(uids)) == 3
    assert item_of(items, "check").get("parent") == item_of(items, "behind").get("uid")
    assert "parent" not in item_of(items, "behind") and "parent" not in item_of(items, "gate")
    gate.release.set()


def test_a_parent_that_succeeded_is_written_without_its_children(
    queue: TaskQueue, settles: Callable[[Callable[[], bool]], None]
) -> None:
    """The link is dropped as the parent succeeds.

    **Test steps:**

    * queue a parent and a paused child of it behind a running job, and let the chain go
    * verify, once the parent is done, the child is written with no parent
    """
    gate, parent = held_counter(queue)
    child = queue.enqueue(CounterJob("check"), parent=parent)
    queue.pause_job(child)
    gate.release.set()
    settles(lambda: queue.jobs()[1].state is JobState.DONE)

    assert "parent" not in item_of(queue.serialize(), "check")


def test_a_parent_lowered_for_its_child_is_written_with_the_lower_number(queue: TaskQueue) -> None:
    """Lowering a child's priority lowers the job it waits for, and the file says so (#771).

    **Test steps:**

    * queue a 10 and a 10 child of it behind a running job
    * lower the child's priority to 0
    * verify both are written as 0s
    """
    gate, parent = held_counter(queue, PRIORITY_LOW)
    child = CounterJob("check")
    child.priority = PRIORITY_LOW
    queue.lower_priority(queue.enqueue(child, parent=parent), PRIORITY_URGENT)

    items = queue.serialize()

    assert [item_of(items, label).get("priority") for label in ("behind", "check")] == [PRIORITY_URGENT] * 2
    gate.release.set()


# endregion

# region Restoring


def test_a_child_comes_back_waiting_for_its_parent(
    queue: TaskQueue, registry: TaskJobRegistry, settles: Callable[[Callable[[], bool]], None]
) -> None:
    """A queue written and restored keeps the link, and the child still waits.

    **Test steps:**

    * queue a 10 and a child of it behind a running job, and write the queue
    * restore it into a fresh queue, held
    * verify the child names its parent and has its number
    * resume the child alone: verify it stays queued
    * resume the parent: verify both end done
    """
    gate, parent = held_counter(queue, PRIORITY_LOW)
    queue.enqueue(CounterJob("check"), parent=parent)
    items = queue.serialize()
    gate.release.set()

    restored = TaskQueue()
    try:
        serials = restored.restore(items, registry)
        back_parent, back_child = serials[1], serials[2]
        child_status = restored.jobs()[2]
        assert (child_status.parent, child_status.priority) == (back_parent, PRIORITY_LOW)

        restored.resume_job(back_child)
        sleep(NOT_YET)
        assert restored.jobs()[2].state is JobState.QUEUED

        restored.resume_job(back_parent)
        settles(lambda: [status.state for status in restored.jobs()[1:]] == [JobState.DONE, JobState.DONE])
    finally:
        restored.shutdown()


def unnamed_parent() -> TaskQueueItem:
    """A child whose ``parent`` is no uid at all, as only a hand would write it.

    :returns: its item.
    """
    made = item("check", uid="c")
    made["parent"] = 3  # type: ignore[typeddict-item]  # pyright: ignore[reportGeneralTypeIssues]
    return made


@mark.parametrize(
    ("items", "survivors"),
    [
        # the parent's kind is gone
        ([{**item("convert", uid="p"), "kind": "gone"}, item("check", uid="c", parent="p")], ["other"]),
        # the parent is written below its child, or never was
        ([item("check", uid="c", parent="p"), item("convert", uid="p")], ["convert", "other"]),
        # what names the parent is no uid
        ([unnamed_parent()], ["other"]),
    ],
)
def test_a_child_whose_parent_does_not_come_back_is_dropped_with_its_children_and_counted(
    queue: TaskQueue,
    registry: TaskJobRegistry,
    caplog: pytest.LogCaptureFixture,
    items: list[TaskQueueItem],
    survivors: list[str],
) -> None:
    """It could never run, so it goes, its children too, all counted in the one line the other drops are.

    **Test steps:**

    * restore a child whose parent does not come back above it, a child of that child, and one more job
    * verify only the jobs that wait for nobody missing came back, and the line counts the drops
    """
    saved = [*items, item("deeper", parent="c"), item("other")]

    with caplog.at_level(logging.WARNING):
        queue.restore(saved, registry)

    assert [status.label for status in queue.jobs()] == survivors
    assert f"{len(saved) - len(survivors)} saved task(s) could not be restored" in caplog.text


def test_a_parent_that_comes_back_done_holds_nothing(queue: TaskQueue, registry: TaskJobRegistry) -> None:
    """A file naming a parent that succeeded, as only a hand would write it, links nothing.

    **Test steps:**

    * restore a done parent and a child of it
    * verify the child names no parent
    """
    queue.restore([item("convert", "done", uid="p"), item("check", uid="c", parent="p")], registry)

    assert queue.jobs()[1].parent is None


def test_a_file_from_before_765_gives_each_job_a_uid_and_no_parent(queue: TaskQueue, registry: TaskJobRegistry) -> None:
    """Its rows name neither, and come back as they were, each with an identity of its own.

    **Test steps:**

    * restore two items with no uid, and two that name the same one
    * verify all four came back, none waiting for another, and each is written with a uid of its own
    """
    queue.restore([item("first"), item("second"), item("third", uid="u"), item("fourth", uid="u")], registry)

    assert [status.parent for status in queue.jobs()] == [None] * 4
    uids = [saved.get("uid") for saved in queue.serialize()]
    assert len(set(uids)) == 4 and uids[2] == "u"


# endregion
