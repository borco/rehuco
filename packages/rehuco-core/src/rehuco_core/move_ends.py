"""A move's two ends, and the wait for one that does not answer (#339).

Split from :mod:`~rehuco_core.move_record_job`, whose module is at pylint's line cap (#736). The job says which folder
each end is asked through, and how a folder is asked; this says which end is off and words the wait.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Final

from borco_core import Presence, device_of

from .resource_scoping import is_directory_scoped
from .save_record_job import OFFLINE_RETRY_SECONDS
from .tasks import JobWaiting
from .verified_copy import VerifiedCopyError

SOURCE_SIDE: Final = "source"
DESTINATION_SIDE: Final = "destination"
"""A move's two ends, as a waiting row names the one that does not answer."""

SAVE_PENDING_RETRY: Final = 1.0
"""How long a move waits before looking again for a save of its record to land, in seconds."""

UNSAVED_RETRY: Final = 5.0
"""How long a move waits before trying again to have the task queue written down, in seconds (#736)."""


class MoveEnds:
    """Each end of a move by the folder it is asked through: a root's folder, or for a record under no root the
    folder its own entry is in -- which the move itself never takes away.

    :param source: the folder the source is asked through; ``None`` when this machine cannot name one.
    :param destination: the folder the destination is asked through; ``None`` likewise.
    :param presence: how a folder is asked whether its share or drive answers.
    """

    def __init__(self, source: Path | None, destination: Path | None, presence: Callable[[Path], Presence]) -> None:
        ends = ((SOURCE_SIDE, source), (DESTINATION_SIDE, destination))
        self.__ends: Final = [(side, folder) for side, folder in ends if folder is not None]
        self.__presence: Final = presence

    def offline(self, *sides: str) -> tuple[str, Path] | None:
        """The first end among ``sides`` whose share or drive does not answer.

        :param sides: :data:`SOURCE_SIDE`, :data:`DESTINATION_SIDE`, or both; none asks both.
        :returns: the end and the folder asked, or ``None`` when every one asked answers or none could be asked.
        """
        for side, folder in self.__ends:
            if (not sides or side in sides) and self.__presence(folder) is Presence.OFFLINE:
                return side, folder
        return None

    def wait(self, *sides: str, error: OSError | None = None) -> None:
        """Make a failure, or a step about to be taken, a wait when an end does not answer.

        :param sides: the ends to ask, as :meth:`offline` takes them.
        :param error: what a phase failed with; ``None`` for a step that has not failed.
        :raises JobWaiting: an end does not answer; with every one asked answering, nothing is raised.
        """
        offline = self.offline(*sides)
        if offline is not None:
            raise self.waiting(*offline, error) from error

    @staticmethod
    def entry_folder(record: Path) -> Path:
        """The folder a record's own entry is in: the one holding its folder, or holding its files.

        :param record: the record's ``.rehu``.
        :returns: that folder.
        """
        return record.parent.parent if is_directory_scoped(record) else record.parent

    @staticmethod
    def waiting(side: str, folder: Path, error: OSError | None) -> JobWaiting:
        """The wait for an end that does not answer, named by its server or its drive.

        :param side: the end.
        :param folder: the folder it was asked through.
        :param error: what the phase failed with, said after; left out for a check's refusal, whose sentence would
            claim a verdict it could not reach, and for none.
        :returns: the wait to raise.
        """
        device = device_of(folder)
        reason = f"Waiting for the {side}: {device.host or device.root} does not answer."
        if error is not None and not isinstance(error, VerifiedCopyError):
            reason = f"{reason} ({error})"
        return JobWaiting(reason, OFFLINE_RETRY_SECONDS)
