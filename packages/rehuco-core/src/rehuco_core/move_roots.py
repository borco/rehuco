"""What a changed or removed root means for a record's move (#772, [[appendices.task-queue#root-change]]).

Split from :mod:`~rehuco_core.move_record_job`, whose job answers with it.
"""

from pathlib import Path
from typing import Protocol
from uuid import UUID

from .move_phases import MovePhase
from .tasks import JobRoot, RootChange


class RootsOfMove(Protocol):  # pylint: disable=too-few-public-methods
    """What of a move says which roots it names and whether it did anything yet."""

    source_root: UUID | None
    destination_root: UUID | None
    phase: MovePhase

    @property
    def partial(self) -> Path | None:
        """Where its unfinished copy lies, or ``None``."""


def roots_of_move(move: RootsOfMove) -> tuple[JobRoot, ...]:
    """The roots a move names: it goes on whatever becomes of the one it leaves, and of the one it goes to once it did
    anything; before that, it stays unless it is chosen to go.

    :param move: the move.
    :returns: the roots, the destination first.
    """
    waiting = move.phase is MovePhase.SOURCE and move.partial is None
    ends: list[JobRoot] = []
    if move.destination_root is not None:
        change = RootChange.KEEP if waiting else RootChange.CONTINUE
        ends.append(JobRoot(move.destination_root, change, until_started=True))
    if move.source_root is not None:
        ends.append(JobRoot(move.source_root, RootChange.CONTINUE))
    return tuple(ends)
