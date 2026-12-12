"""The step of a move that cannot be taken back, written down before it is taken (#736): the original stopping being
a record -- for a staged copy, in the one step that promotes the copy to its place (#737) -- and the rename.

Both change the disk first and the saved queue after, so a crash between the two leaves a saved move that reads as
*before the step* over a disk that is after it. The move therefore says which step it is about to take, has that
saved, and only then takes it; one restored with a step still pending looks at the disk to find out which side of it
the crash fell on. A promote is read off the disk by :func:`~rehuco_core.move_promote.settle_promote`, which may also
finish what the crash left half made.

Split from :mod:`~rehuco_core.move_record_job`, whose module is at pylint's line cap.
"""

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

from borco_core import Presence

from .checksum_record import checksum_record_path
from .move_cleanup import MoveCleanup
from .rehu_rename import files_of_record
from .resource_scoping import is_directory_scoped
from .verified_copy import name_list

PENDING_STEP_KEY: Final = "step"
PENDING_CLEANUP_KEY: Final = "cleanup"
"""The keys a :class:`PendingStep` writes itself down under."""


class MoveStep(StrEnum):
    """A step of a move that changes the disk before the saved queue can say so."""

    DETACH = "detach"
    """A copy's original stops being a record: its ``.rehu`` is removed."""

    RENAME = "rename"
    """The record is renamed to its new place."""

    PROMOTE = "promote"
    """A staged copy is renamed into its place and its original stops being a record, in one step (#737); read off
    the disk by :func:`~rehuco_core.move_promote.promote_state`."""


@dataclass(frozen=True, slots=True)
class PendingStep:
    """A step a move said it was about to take, kept until the move knows it was taken or was not.

    :param step: which step.
    :param cleanup: what is left of the original once it is detached; ``None`` for a rename, which leaves nothing.
    """

    step: MoveStep
    cleanup: MoveCleanup | None = None

    def to_state(self) -> dict[str, Any]:
        """This step as JSON primitives.

        :returns: the state.
        """
        return {
            PENDING_STEP_KEY: self.step.value,
            PENDING_CLEANUP_KEY: None if self.cleanup is None else self.cleanup.to_state(),
        }

    @classmethod
    def from_state(cls, state: Any) -> PendingStep | None:
        """A step from what :meth:`to_state` wrote.

        :param state: the saved value; ``None`` for a move with no step pending.
        :returns: the step, or ``None``.
        :raises ValueError: the value is not the shape written, or names a detach with nothing to clean up after.
        """
        if state is None:
            return None
        if not isinstance(state, dict) or state.get(PENDING_STEP_KEY) not in tuple(MoveStep):
            raise ValueError("A saved move's pending step is not one a move takes.")
        step = MoveStep(state[PENDING_STEP_KEY])
        cleanup = MoveCleanup.from_state(state.get(PENDING_CLEANUP_KEY))
        if (cleanup is None) is (step is not MoveStep.RENAME):
            raise ValueError("A saved move's pending step does not go with its cleanup.")
        return cls(step, cleanup)

    def split(self, record: Path) -> str | None:
        """Why a step found taken is only half taken: a file record is renamed a file at a time, its ``.rehu``
        first, so a crash part-way leaves the rest of its files where they were, under their old names.

        :param record: the record's ``.rehu`` where it was.
        :returns: the sentence to fail with, or ``None`` when nothing of the record is left there.
        """
        if self.step is not MoveStep.RENAME or is_directory_scoped(record) or not record.parent.is_dir():
            return None
        names = [entry.name for entry in record.parent.iterdir() if not entry.is_dir()]
        left = sorted(files_of_record(names, record.name))
        if not left:
            return None
        return (
            f"The record was being renamed when the app stopped: {name_list(left)} of it "
            f"{'is' if len(left) == 1 else 'are'} still in {record.parent}. Move what is left to the record's new "
            f"place under its new name, then retry."
        )

    @staticmethod
    def unchecked(landed: Path) -> bool:
        """Whether a record whose rename a crash interrupted must be checked where it landed, whatever its setting:
        a file record's checksum entries are renamed after its files, so its record may still name the old ones.

        :param landed: the record's ``.rehu`` at its new place.
        :returns: ``True`` for a file record that has a checksum record there.
        """
        return not is_directory_scoped(landed) and checksum_record_path(landed).is_file()

    @staticmethod
    def landing(record: Path, destination: Path, name: str) -> Path:
        """Where a record's ``.rehu`` is once it moved: inside its new folder for a folder record, renamed for a file
        one.

        :param record: the record's ``.rehu`` where it was.
        :param destination: the folder its own entry lands in.
        :param name: its name there.
        :returns: the ``.rehu`` at its new place.
        """
        if is_directory_scoped(record):
            return destination / name / record.name
        return destination / (name + record.suffix)

    @classmethod
    def taken(
        cls, record: Path, destination: Path | None, name: str, presence: Callable[[Path], Presence]
    ) -> bool | None:
        """Whether a step was taken, read off the disk: the record is gone from where it was, and is where it was
        going. A record still where it was has not moved, whatever is at the other end -- a copy's is there before
        its original is detached.

        :param record: the record's ``.rehu`` where it was.
        :param destination: the folder its own entry lands in; ``None`` when this machine cannot name it.
        :param name: its name there.
        :param presence: how a path is asked whether it is there.
        :returns: ``True`` or ``False``; ``None`` when an end that matters does not answer or cannot be named, so
            nothing can be said yet. ``False`` too for a record at neither end, which no step of a move explains.
        """
        here = presence(record)
        if here is Presence.PRESENT:
            return False
        if here is Presence.OFFLINE or destination is None:
            return None
        there = presence(cls.landing(record, destination, name))
        return None if there is Presence.OFFLINE else there is Presence.PRESENT
