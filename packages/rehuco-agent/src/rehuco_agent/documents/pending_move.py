"""The moves a record has in the task queue ([[mounts-and-storage#staged-move]], #740).

**One move per record**: a new destination replaces every other move of the record that has not yet touched the
original, whatever it has copied and whatever state its row is in -- queued, running, paused, failed or canceled. Each
is canceled, what it copied removed, and then its row taken off the queue (:func:`drop`) -- **unless something stayed
behind**, or it could not be undone: the row stays then, saying what, and can be cleared but not retried (#743).
**But one that copied something is sent there instead** when the place is on its copy's volume (:func:`redirected`,
#743): the same row, its copy kept, whatever its state but canceled. **A move whose record is at its new place already
is left alone**: only the original's remainder is left for it, and the new move starts from where the record now is.

Where a move's record is, and what the move has done, is asked of its job, never of its row or its label.
"""

import logging
import threading
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Final

from rehuco_core import (
    DETACHED_PHASES,
    FINISHED_JOB_STATES,
    RECORD_MOVE_KIND,
    JobState,
    JobStatus,
    MoveMode,
    MovePhase,
    MoveRecordJob,
    StopRequest,
    TaskQueue,
    path_key,
    same_volume,
    unresolve_buckets,
)

from .name_suggestion_model import RootDestination

LOG: Final = logging.getLogger(__name__)

SETTLE_POLL: Final = 0.02
"""How often a replaced move is looked at for having taken its copy back, in seconds."""


@dataclass(frozen=True, slots=True)
class PendingMove:
    """One move of a record that is in the queue and not done.

    :param status: its row, as it was when read.
    :param job: the move.
    """

    status: JobStatus
    job: MoveRecordJob

    @property
    def failed(self) -> bool:
        """Whether it stopped for good, unless it is retried."""
        return self.status.state is JobState.FAILED

    @property
    def stopped(self) -> bool:
        """Whether its row is over, failed or canceled, and only a Retry would run it again."""
        return self.status.state in FINISHED_JOB_STATES

    @property
    def canceling(self) -> bool:
        """Whether it was told to cancel and has not stopped yet: it takes the record nowhere any more."""
        return self.status.stop_requested is StopRequest.CANCEL

    @property
    def arrived(self) -> bool:
        """Whether the record is at its new place already."""
        phase = self.job.phase
        return phase in DETACHED_PHASES or (self.job.mode is MoveMode.RENAME and phase is MovePhase.TARGET)

    @property
    def landed(self) -> bool:
        """Whether the record is at its new place already, or a step that puts it there is unsettled."""
        return self.arrived or self.job.pending is not None

    @property
    def holding(self) -> bool:
        """Whether it still holds a place or a copy, to be given back."""
        return self.job.reservation is not None or self.job.partial is not None

    @property
    def over(self) -> bool:
        """Whether another place was chosen over it and it holds nothing any more: its row is there only to say what it
        left behind (#743)."""
        return self.job.replaced and self.stopped and not self.holding

    @property
    def canceled(self) -> bool:
        """Whether it was canceled and its row not cleared: nothing is going to its place any more."""
        return self.status.state is JobState.CANCELED

    @property
    def target(self) -> PurePosixPath:
        """Where it goes under its root, in the buckets it read; without them while they are not read
        (``job.bucketed`` names their levels)."""
        return self.job.into / self.job.new_name

    @property
    def going(self) -> bool:
        """Whether it still takes the record somewhere: not over, not told to cancel, no other place chosen over it, the
        record not there yet."""
        return not (self.stopped or self.canceling or self.job.replaced or self.landed)

    def __place(self) -> PurePosixPath:
        """Where it goes under its root, without the buckets it read."""
        relative, _bucketed = unresolve_buckets(self.target, self.job.chains)
        return relative

    def goes_to(self, place: RootDestination) -> bool:
        """Whether this move takes the record to ``place``, whatever buckets it has read since.

        :param place: the place, as the path row offers it.
        :returns: whether it is the same one.
        """
        return self.job.destination_root == place.root_id and path_key(str(self.__place())) == path_key(
            str(place.relative)
        )

    def goes_beside(self, place: RootDestination) -> bool:
        """Whether this move takes the record into the folder ``place`` is in, under any name.

        :param place: the place.
        :returns: whether the two differ by the name at most.
        """
        return self.job.destination_root == place.root_id and path_key(str(self.__place().parent)) == path_key(
            str(place.relative.parent)
        )

    def in_the_way(self, place: RootDestination) -> bool:
        """Whether this move holds ``place``, or a folder ``place`` is inside: it gives that back before a move to
        ``place`` can reserve it.

        :param place: the new destination.
        :returns: whether it does.
        """
        reservation, landing = self.job.reservation, self.job.landing
        if reservation is None:
            return False
        inside = reservation.folder_record and landing in place.root.joinpath(*place.relative.parts).parents
        return self.goes_to(place) or inside


def move_of(queue: TaskQueue, serial: int, record: Path | None) -> MoveRecordJob | None:
    """The move of ``record`` a row stands for.

    Where a move's record is now is asked of the job: its row may still name the place it left.

    :param queue: the queue.
    :param serial: the row's serial.
    :param record: the record's path, ``None`` for a document with none.
    :returns: it, or ``None`` when the row is gone, is no move, or is another record's.
    """
    job = queue.job(serial)
    return job if record is not None and isinstance(job, MoveRecordJob) and job.source == record else None


def moves_of(queue: TaskQueue, record: Path | None) -> tuple[PendingMove, ...]:
    """Every move of ``record`` in the queue that is not done, in the queue's order: failed and canceled rows too.

    :param queue: the queue.
    :param record: the record's path, ``None`` for a document with none.
    :returns: the moves.
    """
    found: list[PendingMove] = []
    for status in queue.jobs():
        if status.kind != RECORD_MOVE_KIND or status.state is JobState.DONE:
            continue
        job = move_of(queue, status.serial, record)
        if job is not None:
            found.append(PendingMove(status, job))
    return tuple(found)


def replaced(moves: Iterable[PendingMove]) -> tuple[PendingMove, ...]:
    """The moves a new destination replaces: all but those whose record is at its new place already, and those replaced
    before that hold nothing any more.

    :param moves: the record's moves.
    :returns: the ones to drop.
    """
    return tuple(move for move in moves if not (move.landed or move.over))


def shown_move(moves: Iterable[PendingMove]) -> PendingMove | None:
    """The one move a record shows as pending: the last queued, one still running before a failed one. A canceled row,
    a failed one whose record already landed, and one another place was chosen over, are not pending.

    :param moves: the record's moves, in the queue's order.
    :returns: it, or ``None`` when there is none.
    """
    pending = [
        move
        for move in moves
        if not (move.status.state is JobState.CANCELED or move.job.replaced or (move.failed and move.landed))
    ]
    return max(enumerate(pending), key=lambda item: (not item[1].failed, item[0]), default=(0, None))[1]


def button_move(moves: Sequence[PendingMove]) -> PendingMove | None:
    """The one move the path row's task button stands for (#741): the pending one (:func:`shown_move`), else the last
    canceled one whose row is still there, which takes the record nowhere but can be retried or cleared.

    :param moves: the record's moves, in the queue's order.
    :returns: it, or ``None`` when there is none.
    """
    canceled = [move for move in moves if move.status.state is JobState.CANCELED and not move.job.replaced]
    return shown_move(moves) or (canceled[-1] if canceled else None)


def already_going(moves: Iterable[PendingMove], place: RootDestination) -> PendingMove | None:
    """The move that is taking the record to ``place``.

    :param moves: the record's moves.
    :param place: the destination asked for.
    :returns: it, or ``None``: asking for ``place`` again changes nothing when there is one.
    """
    return next((move for move in moves if move.going and move.goes_to(place)), None)


def redirected(moves: Iterable[PendingMove], place: RootDestination) -> PendingMove | None:
    """The move whose copy is sent to ``place`` rather than made again (#743): the record's pending one, when it has
    copied something and its copy can be renamed there, on one volume with it.

    :param moves: the record's moves, in the queue's order.
    :param place: the destination asked for.
    :returns: it, or ``None``: the place is another move's to go to.
    """
    kept = [move for move in moves if not (move.canceled or move.canceling) and move.job.redirectable]
    move = shown_move(kept)
    staged = None if move is None else move.job.partial
    return move if staged is not None and same_volume(staged, place.root) else None


def drop(queue: TaskQueue, moves: Sequence[PendingMove]) -> tuple[PendingMove, ...]:
    """Take moves another place was chosen over off the queue (#740): each is canceled, what it copied removed -- a
    copy kept by an earlier cancel too -- and its reservation given back, on the job's own threads. **Its row goes once
    that is done and left nothing** (:func:`settle_replaced`, #743), and until then it cannot be run again.

    :param queue: the queue.
    :param moves: the moves.
    :returns: those that stayed: each refused the cancel, its record about to be at its new place.
    """
    stayed: list[PendingMove] = []
    for move in moves:
        serial = move.status.serial
        move.job.keep_partial(False)
        move.job.replaced = True  # first, so a run the cancel stops has it written down before undoing anything
        taken = not move.stopped and queue.cancel(serial)
        if not taken and move.landed:
            move.job.replaced = False
            stayed.append(move)
            continue
        if not taken:  # over already: failed, or canceled, with whatever copy it was told to keep
            move.job.discard_partial()
        LOG.info("%s was replaced: another place was chosen.", move.status.label)
        threading.Thread(target=settle_replaced, args=(queue, move), name="move-replaced", daemon=True).start()
    return tuple(stayed)


def finish_replaced(queue: TaskQueue) -> None:
    """Take up, after a restart, each replaced move a quit or a crash stopped while it took its copy back (#743).

    :param queue: the queue, just restored.
    """
    moves = [
        PendingMove(status, job)
        for status in queue.jobs()
        if isinstance(job := queue.job(status.serial), MoveRecordJob)
    ]
    drop(queue, [move for move in moves if move.job.replaced and (move.holding or move.job.left_behind is None)])


def settle_replaced(queue: TaskQueue, move: PendingMove) -> None:
    """Wait for a replaced move to take its copy back, however long that takes, then take its row off the queue; one
    that left something behind, or could not be undone, keeps it, saying what (#743). On a thread of its own.

    :param queue: the queue.
    :param move: the move, canceled or over.
    """
    serial, asked = move.status.serial, False
    while True:
        state = next((status.state for status in queue.jobs() if status.serial == serial), None)
        if state is None:
            return  # cleared by hand meanwhile
        if state in FINISHED_JOB_STATES and not move.job.undoing:
            if asked or not move.holding or move.job.left_behind is not None:
                break
            asked = True
            move.job.discard_partial()  # its run was ending for another reason as the cancel came, so undid nothing
        time.sleep(SETTLE_POLL)
    if move.job.left_behind is None and not move.holding:
        queue.remove(serial)
    else:
        queue.resync_left(serial)
