"""How a move's split moves what it moves (#680): each record and each folder through the rename barrier, on the job's
own thread (#635), so the cache, an open document and a playing video follow it as they follow any rename.

Split from :mod:`~rehuco_core.move_record_job`, whose split phase lends it to :class:`~rehuco_core.BucketSplitter`.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Final

from .prefix_buckets import records_beneath
from .rehu_rename import RehuRenamer
from .rehumove_file import is_rehumove_name
from .rename_coordination import RenameCoordinator


class RecordBucketMover:
    """A :class:`~rehuco_core.BucketMover` that renames through the barrier, on the caller's thread.

    What a move raises leaves through here as the rename raised it: a lock held elsewhere
    (:class:`~rehuco_core.RecordLockedError`) or a reader that did not let go
    (:class:`~rehuco_core.RenameYieldTimeout`), for the job to wait on.

    :param coordinator: the rename barrier.
    :param checkpoint: called before each move; what it raises -- a pause, a cancel -- stops the moves before the next
        one starts.
    """

    def __init__(self, coordinator: RenameCoordinator, checkpoint: Callable[[], None]) -> None:
        self.__coordinator: Final = coordinator
        self.__checkpoint: Final = checkpoint

    def move_record(self, record: Path, into: Path) -> None:
        """Move a file record and its sidecars into a folder, keeping its name -- or a move's ``<stem>.rehumove`` and
        what its copy wrote beside it (#744), a record to come: renamed as one set, with nobody holding a path in it to
        tell.

        :param record: its ``.rehu``, or the reservation.
        :param into: the folder, made when missing.
        """
        self.__checkpoint()
        if is_rehumove_name(record.name):
            RehuRenamer(record, record.stem, into=into).rename()
            return
        self.__coordinator.rename(record, record.stem, into=into)

    def move_folder(self, folder: Path, into: Path, name: str) -> None:
        """Move a folder whole, its records listed first.

        :param folder: the folder.
        :param into: the folder it lands in, made when missing.
        :param name: its name there.
        """
        records = records_beneath(folder)
        self.__checkpoint()
        self.__coordinator.move_folder(folder, into, name, records)
