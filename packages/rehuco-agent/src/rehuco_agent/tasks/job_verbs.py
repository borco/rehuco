"""What can be done to the rows of the task queue, one rule for the Tasks dock's controls and for a job's menu shown
elsewhere (#741, [[appendices.task-queue#dock]]).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Self

from rehuco_core import FINISHED_JOB_STATES, MOVABLE_JOB_STATES, JobState, JobStatus, TaskQueue

from .task_row_delegate import UNCLEAN_DONE, TaskRowKey, status_key
from .task_rows_filter import is_pending_save

RETRIABLE_KEYS: Final[frozenset[TaskRowKey]] = frozenset({JobState.FAILED, JobState.CANCELED, UNCLEAN_DONE})
"""The rows Retry is offered on -- a finished job that can be run again.

A clean ``DONE`` is deliberately absent: retrying it is not *wrong*, but offering it as a control invites
re-running work that succeeded ([[appendices.task-queue#kept]] frames retry as the recovery for a
failure or a cancelation). A done job that is not clean is offered (#712): it left something to act on, and the job
decides what running it again does -- a move removes only what its cleanup left. **A job may say it is not to be run
again** (#743, :attr:`~rehuco_core.JobStatus.retryable`), whatever its row: a move another place was chosen over."""

PAUSABLE_STATES: Final = frozenset({JobState.QUEUED, JobState.RUNNING, JobState.WAITING})
"""The states Pause acts on: anything not yet finished that is not already held.

``WAITING`` is among them (#497): the engine's own bulk pause leaves a waiting job alone, but pointing at one
and pausing it is how a reader stops a save from retrying by itself."""

TRY_NOW_TEXT: Final = "Try Now"
TRY_NOW_TOOLTIP: Final = "Try the selected waiting jobs again now, rather than when their wait ends."
"""What Resume says when everything it would act on is waiting (#497): a waiting job was never held, so
*resuming* it reads as undoing a pause nobody asked for; what the engine does is try it at once."""


def can_cancel(status: JobStatus) -> bool:
    """Whether Cancel has something to act on: a job not over, and not past the point where a cancel takes anything
    back (#742, :attr:`~rehuco_core.JobStatus.cancelable`).

    :param status: the row.
    :returns: whether it does.
    """
    return status.state not in FINISHED_JOB_STATES and status.cancelable


def cancelable_serials(queue: TaskQueue, serials: Sequence[int]) -> list[int]:
    """The rows among ``serials`` a Cancel acts on, as the queue has them now.

    :param queue: the queue.
    :param serials: the rows.
    :returns: them, in the order given.
    """
    cancelable = {status.serial for status in queue.jobs() if can_cancel(status)}
    return [serial for serial in serials if serial in cancelable]


def movable_serials(queue: TaskQueue, statuses: Sequence[JobStatus]) -> list[int]:
    """The rows among ``statuses`` to move: those whose state permits it, but for the ones that travel with a parent
    among them (#767) -- moved again on their own, they would change places among their siblings.

    :param queue: the queue, asked whose child each row is.
    :param statuses: the selected rows.
    :returns: their serials, in the order given.
    """
    movable = [status.serial for status in statuses if status.state in MOVABLE_JOB_STATES]
    parents = {status.serial: status.parent for status in queue.jobs()}
    chosen = set(movable)
    kept: list[int] = []
    for serial in movable:
        above = parents.get(serial)
        while above is not None and above not in chosen:
            above = parents.get(above)
        if above is None:
            kept.append(serial)
    return kept


def move_by(queue: TaskQueue, serials: Sequence[int], delta: int) -> None:
    """Move ``serials`` (in view order) by ``delta`` positions, the selection keeping its order (#773).

    Re-reads the queue's own order before each move: a prior move in the same batch has already shifted everyone
    else's index, and moving off a snapshot taken before the batch started would send a row somewhere the queue never
    agreed to.

    A row the queue left where it was (under the running row, at the end, below its parent) stays, and so does every
    selected row pressed against it or against what travels with it: moved on, it would swap places with it. **The
    row a move goes past** is the one above, or the first one below that does not travel with the row moved: its own
    children go with it.

    :param queue: the queue.
    :param serials: the rows to move.
    :param delta: ``-1`` for Up, ``1`` for Down.
    """
    stuck: set[int] = set()
    for serial in serials if delta < 0 else reversed(serials):
        jobs = queue.jobs()
        parents = {status.serial: status.parent for status in jobs}

        def travels_with(row: int | None, holders: set[int], parents: dict[int, int | None] = parents) -> bool:
            while row is not None and row not in holders:
                row = parents.get(row)
            return row is not None

        order = [status.serial for status in jobs]
        current = order.index(serial)
        others = order[:current][::-1] if delta < 0 else order[current + 1 :]
        passed = next((row for row in others if not travels_with(row, {serial})), None)
        if travels_with(passed, stuck):
            stuck.add(serial)
            continue
        queue.move(serial, max(0, current + delta))
        if [status.serial for status in queue.jobs()].index(serial) == current:
            stuck.add(serial)


@dataclass(frozen=True, slots=True)
class JobVerbs:
    """Which controls have something to act on over some rows.

    :param pause: whether Pause does.
    :param resume: whether Resume does.
    :param try_now: whether all Resume would act on is waiting, so it reads :data:`TRY_NOW_TEXT`.
    :param cancel: whether Cancel does.
    :param retry: whether Retry does.
    :param clear: whether Clear does.
    """

    pause: bool
    resume: bool
    try_now: bool
    cancel: bool
    retry: bool
    clear: bool

    @classmethod
    def over(cls, statuses: Sequence[JobStatus]) -> Self:
        """The controls for ``statuses``.

        :param statuses: the rows.
        :returns: what applies; nothing over no rows.
        """
        states = {status.state for status in statuses}
        resumable = [
            status
            for status in statuses
            if status.state in {JobState.PAUSED, JobState.WAITING}
            or (status.state is JobState.RUNNING and status.stop_requested is not None)
        ]
        return cls(
            pause=bool(states & PAUSABLE_STATES),
            resume=bool(resumable),
            try_now=bool(resumable) and all(status.state is JobState.WAITING for status in resumable),
            cancel=any(can_cancel(status) for status in statuses),
            retry=bool(statuses)
            and all(status.retryable and status_key(status) in RETRIABLE_KEYS for status in statuses),
            # an unfinished job leaves by Cancel, which asks what it asks (#634); a save not landed goes to its owner
            clear=bool(statuses)
            and all(status.state in FINISHED_JOB_STATES or is_pending_save(status) for status in statuses),
        )
