"""Tests for what a restart keeps of a job's priority and of whose hold it is in (#763,
[[appendices.task-queue#priority]]).

Kept apart from `test_task_queue_persistence.py`, whose fakes and fixtures it imports, so that module stays under its
size cap: the number is written beside the row's label, and a paused row someone held is marked ``held``.
"""

from pytest import mark
from rehuco_core import (
    PRIORITY_DEFAULT,
    PRIORITY_LOW,
    PRIORITY_URGENT,
    JobState,
    TaskJobRegistry,
    TaskQueue,
    TaskQueueItem,
)

from .test_task_queue_persistence import (  # noqa: F401  # pylint: disable=unused-import
    TIMEOUT,
    CounterJob,
    queue_fixture,
    registry_fixture,
)


def held_counter(queue: TaskQueue, priority: int = PRIORITY_DEFAULT) -> tuple[CounterJob, int]:
    """Hold the chain with a running counter, and queue another behind it.

    :param queue: the queue.
    :param priority: the queued one's number.
    :returns: the running one, to let go, and the queued one's serial.
    """
    gate = CounterJob("gate", hold_after=1)
    queue.enqueue(gate)
    assert gate.reached.wait(TIMEOUT)
    job = CounterJob("behind")
    job.priority = priority
    return gate, queue.enqueue(job)


def item_of(items: tuple[TaskQueueItem, ...], label: str) -> TaskQueueItem:
    """The saved item of one row.

    :param items: what the queue wrote.
    :param label: the row's label.
    :returns: its item.
    """
    return next(item for item in items if item["label"] == label)


def test_the_number_is_written_down(queue: TaskQueue) -> None:
    """Every row is written with its number.

    **Test steps:**

    * queue a 10 behind a running job
    * verify both rows are written with their numbers
    """
    gate, _ = held_counter(queue, PRIORITY_LOW)

    items = queue.serialize()

    assert [(item["label"], item.get("priority")) for item in items] == [("gate", 5), ("behind", 10)]
    gate.release.set()


@mark.parametrize(
    ("saved", "restored"),
    [(0, 0), (15, 15), (None, 5), ("0", 5), (True, 5), (-1, 5), (2.0, 5)],
)
def test_the_number_comes_back_and_a_missing_or_bad_one_reads_as_5(
    queue: TaskQueue, registry: TaskJobRegistry, saved: object, restored: int
) -> None:
    """A file from before #763, or one edited by hand, reads as the default.

    **Test steps:**

    * restore an item with a number, without one, or with one that is no number a job can have
    * verify the row's number
    """
    item: TaskQueueItem = {"kind": "counter", "label": "saved", "job_state": "done", "state": {"cursor": 0}}
    if saved is not None:
        item["priority"] = saved  # type: ignore[typeddict-item]  # pyright: ignore[reportGeneralTypeIssues]

    queue.restore([item], registry)

    assert queue.jobs()[0].priority == restored


def test_held_is_written_only_for_a_pause_someone_asked(queue: TaskQueue) -> None:
    """The quit's pause is the app's and is not marked; the user's, of the queue or of one row, is.

    **Test steps:**

    * pause the queue as the app: verify the queued row is not marked held
    * pause it by hand: verify it is
    """
    gate, serial = held_counter(queue)
    queue.pause(by_app=True)
    assert "held" not in item_of(queue.serialize(), "behind")

    queue.pause_job(serial)

    assert item_of(queue.serialize(), "behind").get("held") is True
    gate.release.set()


@mark.parametrize(
    ("job_state", "held", "after"),
    [
        ("paused", None, JobState.QUEUED),
        ("queued", None, JobState.QUEUED),
        ("running", None, JobState.QUEUED),
        ("paused", True, JobState.PAUSED),
    ],
)
def test_after_a_restart_lowering_a_priority_lifts_only_the_restarts_hold(
    queue: TaskQueue, registry: TaskJobRegistry, job_state: str, held: bool | None, after: JobState
) -> None:
    """A row restored held by the restart goes back in line when its priority is lowered; one someone held stays held.

    **Test steps:**

    * restore an unfinished row, held, the way a quit or a crash left it, or as someone paused it
    * lower its priority
    * verify it is written as it was saved, then is back in line, or still paused
    """
    item: TaskQueueItem = {"kind": "counter", "label": "saved", "job_state": job_state, "state": {"cursor": 0}}
    if held is not None:
        item["held"] = held
    (serial,) = queue.restore([item], registry)
    assert queue.jobs()[0].state is JobState.PAUSED
    assert queue.serialize()[0].get("held") is held

    assert queue.lower_priority(serial, PRIORITY_URGENT)

    if after is JobState.PAUSED:
        assert queue.jobs()[0].state is JobState.PAUSED
    else:
        assert queue.jobs()[0].state is not JobState.PAUSED  # back in line, and may well have run by now
