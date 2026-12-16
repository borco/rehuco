"""A move's pending step read off the disk after a crash (#736): whether it was taken, what it left half made finished.

Split from :mod:`~rehuco_core.move_record_job`, whose module is at pylint's line cap (#743).
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from borco_core import Presence

from .checksum_record import ChecksumRecordError
from .move_ends import DESTINATION_SIDE, MoveEnds
from .move_pending import MoveStep, PendingStep
from .move_phases import MoveMode, MovePhase
from .move_places import MovePlaces
from .move_promote import detach_promoted, settle_promote
from .move_record_reservation import ReservedMove, found_again
from .rename_coordination import RenameCoordinator
from .tasks import JobFailed
from .verified_copy import VerifiedCopyError


# the move's own members, one for one: a protocol so this module never imports the job it serves
# pylint: disable-next=too-few-public-methods
class SettledMove(ReservedMove, Protocol):
    """What of a move settling its pending step reads and follows, beside its reservation's members."""

    pending: PendingStep | None
    mode: MoveMode
    phase: MovePhase


def renamed_and_refused(move: SettledMove, error: Exception) -> bool:
    """Whether ``error`` is the check after a rename refusing the record, both ends answering: a verdict, or a checksum
    record this build cannot read (#719).

    :param move: the move.
    :param error: what its phase failed with.
    :returns: whether the move is over, the record renamed.
    """
    refusal = isinstance(error, (VerifiedCopyError, ChecksumRecordError))
    return move.mode is MoveMode.RENAME and move.phase is MovePhase.TARGET and refusal


def step_taken(  # pylint: disable=too-many-arguments
    move: SettledMove,
    pending: PendingStep,
    path: Path,
    *,
    places: MovePlaces,
    source: dict[str, Any],
    coordinator: RenameCoordinator,
    presence: Callable[[Path], Presence],
) -> bool:
    """Say whether a step a crash left pending was taken, finishing a promote it left half made (#737).

    :param move: the move.
    :param pending: its step.
    :param path: the record's ``.rehu`` where the saved move has it.
    :param places: where its ends are on this machine.
    :param source: the source end as the state writes it down.
    :param coordinator: the rename barrier.
    :param presence: how a path is asked whether it is there.
    :returns: whether it was; one not taken is simply taken again by its phase.
    :raises JobWaiting: an end does not answer, so the disk cannot say yet; the step stays pending.
    :raises JobFailed: a root is not mapped on this machine, or a file record's rename was left half made.
    """
    destination = places.destination()
    if pending.step is MoveStep.PROMOTE:
        places.settle_name(presence)  # where the copy is staged, asked before the disk is (#739)
        # read off the disk, finishing a file record's set or the detach a crash left half made (#737)
        try:
            taken = settle_promote(
                move,
                path,
                destination,
                places.temporary_folder(),
                places.holder(source),
                presence=presence,
                detach=lambda landed: detach_promoted(coordinator, path, landed),
            )
            if taken is False and move.reservation is not None:
                found_again(move, places.root_folder())  # cleared before the crash, or carried by a split
        except OSError as error:
            places.ends(presence).wait(error=error)
            raise
    else:
        taken = places.taken(path, presence)
    if taken is None:
        places.ends(presence).wait()
        raise MoveEnds.waiting(DESTINATION_SIDE, destination, None)
    if taken and (split := pending.split(path)) is not None:
        raise JobFailed(split)
    return taken
