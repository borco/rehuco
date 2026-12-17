"""How a record moves and where a move is (#339): kept by the move, so a stopped one comes back to its phase.

Split from :mod:`~rehuco_core.move_record_job`, which runs the phases.
"""

from enum import StrEnum
from typing import Final


class MoveMode(StrEnum):
    """How a record gets to its new place."""

    RENAME = "rename"
    """One volume: renamed, verified before and after when the setting for the volume says so."""

    COPY = "copy"
    """Another volume: copied, the copy verified, the original removed only then."""


class MovePhase(StrEnum):
    """Where a move is; kept, so a stopped move comes back to it."""

    SOURCE = "source"
    """The record is checked, and verified when it must be."""

    MOVE = "move"
    """The files are copied, or the record renamed."""

    TARGET = "target"
    """The record is checked where it now is."""

    FINISH = "finish"
    """A copy's original is brought level with it, then stops being a record."""

    CLEANUP = "cleanup"
    """What is left of a copy's original is removed."""

    SPLIT = "split"
    """The buckets a bucketed place went into are settled (#680)."""

    DONE = "done"
    """Nothing is left to do."""


COPYING_PHASES: Final = frozenset({MovePhase.SOURCE, MovePhase.MOVE, MovePhase.TARGET, MovePhase.FINISH})
"""The phases a copy's files can be at the destination while the original is whole: what a cancel takes back. The
source check is one of them for a retried move, which starts over from it with its copy kept."""

DETACHED_PHASES: Final = frozenset({MovePhase.CLEANUP, MovePhase.SPLIT, MovePhase.DONE})
"""The phases after the record left its original place: a copy's are past its point of no return (#738)."""


class MoveProgressStep(StrEnum):
    """What a move is doing, as its row says it (:attr:`~rehuco_core.JobStatus.step`, #738)."""

    CHECKING_ORIGINAL = "checking the original"
    COPYING = "copying"
    CHECKING_COPY = "checking the copy"
    """Also while the original is compared with the copy and the copy is put in its place."""

    CHECKING_MOVED = "checking the moved record"
    """A rename's check after it, where there is no copy to speak of."""

    REMOVING_ORIGINAL = "removing the original"


def progress_step(phase: MovePhase, mode: MoveMode) -> MoveProgressStep | None:
    """What a move in a phase says it is doing.

    :param phase: the phase.
    :param mode: the move's.
    :returns: the step; ``None`` for a rename being made and for the buckets settled after a move.
    """
    copies = mode is MoveMode.COPY
    match phase:
        case MovePhase.SOURCE:
            return MoveProgressStep.CHECKING_ORIGINAL
        case MovePhase.MOVE:
            return MoveProgressStep.COPYING if copies else None
        case MovePhase.TARGET | MovePhase.FINISH:
            return MoveProgressStep.CHECKING_COPY if copies else MoveProgressStep.CHECKING_MOVED
        case MovePhase.CLEANUP:
            return MoveProgressStep.REMOVING_ORIGINAL
        case _:
            return None


def landed_phase(chains: tuple[object, ...]) -> MovePhase:
    """The phase after the record is at its place: its buckets settled, when it went into any.

    :param chains: the buckets the place went into (:attr:`~rehuco_core.MoveRecordJob.chains`).
    :returns: :attr:`MovePhase.SPLIT` or :attr:`MovePhase.DONE`.
    """
    return MovePhase.SPLIT if chains else MovePhase.DONE
