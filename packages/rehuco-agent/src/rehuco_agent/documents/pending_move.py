"""The move a record has pending, read off the task queue ([[mounts-and-storage#staged-move]], #740).

**One move per record**: a new destination replaces a move that has copied nothing, and is refused while one that has
copied something, or is at its last step, is there. What a move has done is asked of its job, never of its row or its
label: the journal names each file before its first byte is written, so an empty one means nothing was copied.

**A failed move is pending too, until its row is cleared**: a Retry would still take the record where it says. One
whose record already reached its place is not: there is only the original's remainder left for it.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path, PurePosixPath

from rehuco_core import (
    DETACHED_PHASES,
    RECORD_MOVE_KIND,
    JobState,
    JobStatus,
    MoveMode,
    MovePhase,
    MoveRecordJob,
    StopRequest,
    TaskQueue,
    path_key,
    unresolve_buckets,
)

from .name_suggestion_model import RootDestination


class MoveStanding(Enum):
    """What of a pending move a new destination would undo."""

    COPIED_NOTHING = auto()
    """Queued, or still checking the original: it can be replaced."""

    COPIED = auto()
    """Its copy has begun, whole or not."""

    FINISHING = auto()
    """Its last step is being taken, or its record is at its place already."""


@dataclass(frozen=True, slots=True)
class PendingMove:
    """One move of a record that is in the queue and not over.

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
    def canceling(self) -> bool:
        """Whether it was told to cancel and has not stopped yet: it takes the record nowhere any more."""
        return self.status.stop_requested is StopRequest.CANCEL

    @property
    def landed(self) -> bool:
        """Whether the record is at its new place already."""
        phase = self.job.phase
        return phase in DETACHED_PHASES or (self.job.mode is MoveMode.RENAME and phase is MovePhase.TARGET)

    @property
    def standing(self) -> MoveStanding:
        """What a new destination would undo, as the job is now."""
        if self.landed or self.job.pending is not None:
            return MoveStanding.FINISHING
        journal = self.job.journal
        return MoveStanding.COPIED if journal.written or journal.made else MoveStanding.COPIED_NOTHING

    def __place(self) -> PurePosixPath:
        """Where it goes under its root, without the buckets it read."""
        relative, _bucketed = unresolve_buckets(self.job.into / self.job.new_name, self.job.chains)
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

    def __holds_around(self, place: RootDestination) -> bool:
        """Whether ``place`` is inside the folder this move reserved, which goes whole when it is given back.

        :param place: the place.
        :returns: whether it is.
        """
        reservation, landing = self.job.reservation, self.job.landing
        if reservation is None or not reservation.folder_record or landing is None:
            return False
        return landing in place.root.joinpath(*place.relative.parts).parents

    def keeps_out(self, place: RootDestination) -> str | None:
        """Why this move cannot be replaced by one to ``place``.

        :param place: the new destination.
        :returns: the sentence, or ``None`` when it can.
        """
        label, standing, reason = self.status.label, self.standing, None
        if standing is MoveStanding.FINISHING:
            reason = f'"{label}" failed at its last step.' if self.failed else f'"{label}" is finishing.'
        elif standing is MoveStanding.COPIED:
            reason = f'"{label}" failed, and its copy was kept.' if self.failed else f'"{label}" has started copying.'
        elif self.failed and self.job.reservation is not None and self.goes_to(place):
            reason = f'"{label}" failed, and still holds that place.'
        elif self.__holds_around(place):
            reason = f'it is inside the place "{label}" holds.'
        if reason is None:
            return None
        if self.failed:
            return f"{reason} Retry or clear it in the Tasks dock first."
        if standing is MoveStanding.FINISHING:
            return f"{reason} Wait until it has."
        return f"{reason} Cancel it in the Tasks dock first, or let it finish."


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


def pending_moves(queue: TaskQueue, record: Path | None) -> tuple[PendingMove, ...]:
    """Every move of ``record`` in the queue that is not over, in the queue's order.

    :param queue: the queue.
    :param record: the record's path, ``None`` for a document with none.
    :returns: the moves; more than one only for a queue saved before #740, or a canceled move that was retried.
    """
    found: list[PendingMove] = []
    for status in queue.jobs():
        if status.kind != RECORD_MOVE_KIND or status.state in (JobState.DONE, JobState.CANCELED):
            continue
        job = move_of(queue, status.serial, record)
        if job is None:
            continue
        move = PendingMove(status, job)
        if not (move.failed and move.landed):
            found.append(move)
    return tuple(found)


def standing_moves(queue: TaskQueue, record: Path | None) -> tuple[PendingMove, ...]:
    """The moves of ``record`` a new destination is judged against: the pending ones, but for those canceled and still
    stopping, which a new move simply follows.

    :param queue: the queue.
    :param record: the record's path.
    :returns: the moves.
    """
    return tuple(move for move in pending_moves(queue, record) if not move.canceling)


def shown_move(moves: Iterable[PendingMove]) -> PendingMove | None:
    """The one move a record shows: the last queued, one still going before a failed one.

    :param moves: the record's moves, in the queue's order.
    :returns: it, or ``None`` when there is none.
    """
    return max(enumerate(moves), key=lambda item: (not item[1].failed, item[0]), default=(0, None))[1]


def replacing_refused(moves: Iterable[PendingMove], place: RootDestination) -> str | None:
    """Why a move to ``place`` cannot replace the record's own.

    :param moves: the record's moves.
    :param place: the new destination.
    :returns: the first reason, or ``None`` when every one can be replaced.
    """
    return next((reason for move in moves if (reason := move.keeps_out(place)) is not None), None)


def already_going(moves: Iterable[PendingMove], place: RootDestination) -> PendingMove | None:
    """The move still going that takes the record to ``place``.

    :param moves: the record's moves.
    :param place: the destination asked for.
    :returns: it, or ``None``. Asking again changes nothing when it is the record's only move.
    """
    return next((move for move in moves if not move.failed and move.goes_to(place)), None)
