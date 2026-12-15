"""Where each end of a record's move is on this machine (#339): its roots' folders, the folder the record lands in,
the destination root's temporary folder and the copy's staged folder in it (#737), and the copy written there.

Every answer is read afresh from the host the app lends (:class:`~rehuco_core.record_move_host.RecordMoveHost`), since a
root may be mapped elsewhere, or its temporary folder renamed, while the move waits.

Split from :mod:`~rehuco_core.move_record_job`, whose module is at pylint's line cap. It reads the move's own members
(:class:`PlacedMove`), as the job has them.
"""

from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Any, Final, Protocol
from uuid import UUID

from borco_core import Presence

from .checksum_trust import ChecksumTrust
from .move_cleanup import MoveCleanup
from .move_ends import DESTINATION_SIDE, MoveEnds
from .move_promote import Promotion, staged_place
from .move_record_state import STATE_SOURCE_KEY, STATE_SOURCE_ROOT_KEY
from .move_reservation import MoveReservation
from .record_move_host import DESTINATION_UNMAPPED_REASON, RecordMoveHost
from .rehumove_file import RehumoveHolder
from .rename_coordination import RenameCoordinator
from .staged_copy import StagedCopy
from .tasks import JobFailed
from .temporary_folders import DEFAULT_TEMPORARY_FOLDER_NAMING
from .verified_copy import SourceListing, VerifiedCopy


# the move's own members, one for one: a protocol so this module never imports the job it serves
# pylint: disable-next=too-few-public-methods
class PlacedMove(Protocol):
    """What of a move its places are read from."""

    label: str
    source_root: UUID | None
    destination_root: UUID | None
    into: PurePosixPath
    new_name: str
    record_id: str
    excluded_patterns: tuple[str, ...]
    cleanup: MoveCleanup | None
    reservation: MoveReservation | None
    staged: StagedCopy | None

    @property
    def source(self) -> Path | None:
        """The record, as it is now."""


class MovePlaces:
    """The places of one move, as this machine finds them.

    :param move: the move.
    :param host: what the app lends the move.
    :param coordinator: the rename barrier its copy reads through.
    """

    def __init__(self, move: PlacedMove, host: RecordMoveHost, coordinator: RenameCoordinator) -> None:
        self.__move: Final = move
        self.__host: Final = host
        self.__coordinator: Final = coordinator

    def root(self) -> Path | None:
        """The destination root's folder; ``None`` when this machine does not map it."""
        root_id = self.__move.destination_root
        return None if root_id is None else self.__host.root_folder(root_id)

    def root_folder(self) -> Path:
        """The destination root's folder.

        :returns: the folder.
        :raises JobFailed: the root is not mapped here.
        """
        root = self.root()
        if root is None:
            raise JobFailed(DESTINATION_UNMAPPED_REASON)
        return root

    def destination(self) -> Path:
        """The folder the record lands in.

        :returns: the folder.
        :raises JobFailed: its root is not mapped here.
        """
        return self.root_folder().joinpath(*self.__move.into.parts)

    def source_root_folder(self) -> Path | None:
        """The source root's folder, or ``None`` for a record under no root, or one this machine does not map."""
        root_id = self.__move.source_root
        return None if root_id is None else self.__host.root_folder(root_id)

    def temporary(self) -> Path | None:
        """The destination root's temporary folder (#735), its name asked each time; ``None`` when the root is
        unmapped."""
        root_id, root = self.__move.destination_root, self.root()
        if root_id is None or root is None:
            return None
        return root / (self.__host.temporary_folder(root_id) or DEFAULT_TEMPORARY_FOLDER_NAMING.default())

    def temporary_folder(self) -> Path:
        """The destination root's temporary folder (:meth:`temporary`).

        :returns: the folder.
        :raises JobFailed: the root is not mapped here.
        """
        temporary = self.temporary()
        if temporary is None:
            raise JobFailed(DESTINATION_UNMAPPED_REASON)
        return temporary

    def staged_folder(self) -> Path | None:
        """The folder the copy is staged in; ``None`` for a copy made at its place, or when the root is unmapped."""
        temporary, staged = self.temporary(), self.__move.staged
        return None if temporary is None or staged is None else staged.folder(temporary)

    def ends(self, presence: Callable[[Path], Presence]) -> MoveEnds:
        """Each end of the move by the folder it is asked through: a root's folder, or for a record under no root the
        folder its own entry is in. Once the original stopped being a record its place is the cleanup's, since the
        record itself is followed to the copy.

        :param presence: how a path is asked whether it is there.
        :returns: the ends this machine can name.
        """
        cleanup = self.__move.cleanup
        if cleanup is not None:
            source: Path | None = Path(cleanup.root if cleanup.root is not None else cleanup.left)
        elif (source := self.source_root_folder()) is None and (path := self.__move.source) is not None:
            source = MoveEnds.entry_folder(path)
        return MoveEnds(source, self.root(), presence)

    def destination_answers(self, presence: Callable[[Path], Presence]) -> bool:
        """Whether the destination's share or drive answers; one this machine cannot name is taken to.

        :param presence: how a path is asked whether it is there.
        :returns: whether it answers.
        """
        return self.ends(presence).offline(DESTINATION_SIDE) is None

    def copy(self, record: Path) -> VerifiedCopy:
        """The copy of the record: into its staged folder (#737), or straight to its place for a copy saved before.

        :param record: the record's ``.rehu``, as it is now.
        :returns: the copy, built afresh.
        :raises JobFailed: the destination root is not mapped here.
        """
        move = self.__move
        if move.staged is None:
            into, name, reserved = self.destination(), move.new_name, move.reservation is not None
        else:
            (into, name), reserved = staged_place(move.staged, self.temporary_folder(), record, move.new_name), True
        return VerifiedCopy(
            record,
            into,
            name,
            coordinator=self.__coordinator,
            excluded_patterns=move.excluded_patterns,
            reserved=reserved,
        )

    def promotion(
        self, copy: VerifiedCopy, listing: SourceListing, source: dict[str, Any], trust: ChecksumTrust
    ) -> Promotion | None:
        """The step putting the staged copy in its place (#737).

        :param copy: the copy.
        :param listing: what it was reconciled against.
        :param source: the source end as the state writes it down.
        :param trust: where this machine has verified which record.
        :returns: the step; ``None`` for a copy made at its place.
        :raises JobFailed: the destination root is not mapped here.
        """
        staged = self.__move.staged
        if staged is None:
            return None
        return Promotion(
            copy,
            listing,
            staged,
            self.temporary_folder(),
            self.destination(),
            move=self.__move,
            holder=self.holder(source),
            trust=trust,
        )

    def holder(self, source: dict[str, Any]) -> RehumoveHolder:
        """What the staged folder's ``.rehumove`` says (:meth:`~rehuco_core.StagedCopy.holder`).

        :param source: the source end as the state writes it down.
        :returns: the holder.
        :raises ValueError: the move has no staged copy.
        """
        staged = self.__move.staged
        if staged is None:
            raise ValueError("A move copying straight to its place has no staged folder.")
        return staged.holder(
            record_id=self.__move.record_id, source_root=source[STATE_SOURCE_ROOT_KEY], source=source[STATE_SOURCE_KEY]
        )
