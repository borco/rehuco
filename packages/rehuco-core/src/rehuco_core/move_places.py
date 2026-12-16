"""Where each end of a record's move is on this machine (#339): its roots' folders, the folder the record lands in,
the destination root's temporary folder and the copy's staged folder in it (#737), and the copy written there.

Every answer is read afresh from the host the app lends (:class:`~rehuco_core.record_move_host.RecordMoveHost`), since a
root may be mapped elsewhere while the move waits. **The temporary folder's name is read from the root's ``.rehuroot``**
(#739), as each run starts and again as the staged folder is made: it may be renamed while the move waits, and a move
resumed with its catalog closed, or another open, still finds its copy. The host's answer stands in for a root whose
file is not known. **The staged folder may be in another root than the destination's** (#743): a move sent to another
place keeps its copy where it was started, so the temporary folder, its name and its file are that root's.

Split from :mod:`~rehuco_core.move_record_job`, whose module is at pylint's line cap. It reads the move's own members
(:class:`PlacedMove`), as the job has them.
"""

import logging
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Any, Final, Protocol
from uuid import UUID

from borco_core import Presence

from .checksum_trust import ChecksumTrust
from .move_cleanup import MoveCleanup
from .move_ends import DESTINATION_SIDE, MoveEnds
from .move_left_behind import LeftBehind
from .move_owed import OwedPlace
from .move_pending import MoveStep, PendingStep
from .move_promote import PromoteState, Promotion, promote_state, staged_place
from .move_record_state import STATE_SOURCE_KEY, STATE_SOURCE_ROOT_KEY
from .move_reservation import MoveReservation
from .record_move_host import DESTINATION_UNMAPPED_REASON, RecordMoveHost
from .rehumove_file import RehumoveHolder
from .rehuroot_file import RehurootChangedError
from .rename_coordination import RenameCoordinator
from .root_temporary_folder import settled_temporary_folder, stored_temporary_folder
from .staged_copy import StagedCopy
from .tasks import JobFailed
from .temporary_folders import DEFAULT_TEMPORARY_FOLDER_NAMING
from .verified_copy import SourceListing, VerifiedCopy

LOG: Final = logging.getLogger(__name__)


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
    owed: tuple[OwedPlace, ...]
    staged: StagedCopy | None
    pending: PendingStep | None
    root_file: Path | None

    @property
    def source(self) -> Path | None:
        """The record, as it is now."""


# pylint: disable-next=too-many-public-methods  # one question per place, each asked by its name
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
        self.__names: Final[dict[UUID, str | None]] = {}
        """Each root's temporary folder's name as its file last had it; none until read, ``None`` when it names none."""

    def root(self) -> Path | None:
        """The destination root's folder; ``None`` when this machine does not map it."""
        return self.folder_of(self.__move.destination_root)

    def folder_of(self, root_id: UUID | None) -> Path | None:
        """Where this machine finds a root.

        :param root_id: the root, or ``None`` for none.
        :returns: its folder; ``None`` when this machine does not map it.
        """
        return None if root_id is None else self.__host.root_folder(root_id)

    def file_of(self, root_id: UUID) -> Path | None:
        """A root's ``.rehuroot``, as the open catalog has it.

        :param root_id: the root.
        :returns: the file; ``None`` for a root the catalog does not list.
        """
        return self.__host.root_file(root_id)

    @property
    def staging_root(self) -> UUID | None:
        """The root whose temporary folder the copy is staged in: the destination's, unless the move was sent to another
        root since (#743)."""
        staged = self.__move.staged
        return self.__move.destination_root if staged is None or staged.root is None else staged.root

    def staging_folder(self) -> Path:
        """That root's folder.

        :returns: the folder.
        :raises JobFailed: the root is not mapped here.
        """
        root = self.folder_of(self.staging_root)
        if root is None:
            raise JobFailed(DESTINATION_UNMAPPED_REASON)
        return root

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
        return self.folder_of(self.__move.source_root)

    def temporary(self) -> Path | None:
        """The temporary folder the copy is staged in (#735), its root's; ``None`` when that root is unmapped. Reads no
        file."""
        root_id = self.staging_root
        root = self.folder_of(root_id)
        if root_id is None or root is None:
            return None
        name = self.__names.get(root_id) or self.__host.temporary_folder(root_id)
        return root / (name or DEFAULT_TEMPORARY_FOLDER_NAMING.default())

    def follow_root_file(self) -> Path | None:
        """Where the ``.rehuroot`` naming the temporary folder is (#739): as the open catalog says now, else where it
        last was, which the move keeps. The destination root's is followed too when the copy is staged in
        another (#743).

        :returns: the file; ``None`` when it was never known.
        """
        move = self.__move
        found = None if move.destination_root is None else self.__host.root_file(move.destination_root)
        move.root_file = found or move.root_file
        staged = move.staged
        if staged is None or staged.root is None:
            return move.root_file
        file = self.__host.root_file(staged.root) or staged.root_file
        if file != staged.root_file:
            move.staged = replace(staged, root_file=file)
        return file

    def settle_name(self, presence: Callable[[Path], Presence] | None = None) -> None:
        """Read the temporary folder's name from the root's file, writing the default into one that names none, before
        anything is staged under it (#739, :func:`~rehuco_core.settled_temporary_folder`). Nothing to do for a move
        staging nothing, nor for a root whose file is not known.

        :param presence: how a path is asked whether it is there, for a run, which waits while an end of the move does
            not answer; ``None`` for a copy just queued, which is refused there and then.
        :raises JobWaiting: an end of the move does not answer.
        :raises JobFailed: the file could not be read, or written; nothing is staged under a name no other machine can
            learn. The move keeps its reservation, and a retry asks again.
        """
        root_id, file = self.staging_root, self.follow_root_file()
        if self.__move.staged is None or root_id is None or file is None:
            return
        try:
            settled = settled_temporary_folder(file, root_id)
        except (OSError, ValueError, RehurootChangedError) as error:
            if presence is not None and isinstance(error, OSError):
                self.ends(presence).wait(error=error)
            raise JobFailed(f"Its root's file does not say where to stage the copy. {error}") from error
        self.__names[root_id] = settled.name
        if settled.written is not None:
            self.__host.root_file_written(settled.written)

    def name_refused(self) -> str | None:
        """Settle the temporary folder's name (:meth:`settle_name`) for a copy just queued, which cannot fail yet.

        :returns: ``None`` once settled, else why it could not be.
        """
        try:
            self.settle_name()
        except JobFailed as error:
            return str(error)
        return None

    def learn_name(self) -> bool:
        """Read the temporary folder's name, writing nothing: for a copy about to be taken back, or a split that must
        pass the folder over.

        :returns: whether the name is known: ``False`` when the root's file could not be read, and never was.
        """
        root_id, file = self.staging_root, self.follow_root_file()
        if root_id is None or file is None:
            return True
        try:
            self.__names[root_id] = stored_temporary_folder(file, root_id).temporary_folder
        except (OSError, ValueError) as error:
            # a folder holding a copy is never renamed, so the name last read still finds it
            LOG.warning("%s: its root's file could not be read: %s", self.__move.label, error)
            return self.__names.get(root_id) is not None
        return True

    def passed_over(self, presence: Callable[[Path], Presence]) -> str:
        """The name of the temporary folder, for a split that must not move it.

        :param presence: how a path is asked whether it is there.
        :returns: the name.
        :raises JobWaiting: the root's file could not be read because the destination does not answer.
        :raises JobFailed: the root's file could not be read, and never was, so a split could take the folder for a
            record's -- the open catalog's name for it, or the default, may be one another machine gave up; or the root
            is not mapped here.
        """
        if not self.learn_name():
            self.ends(presence).wait(DESTINATION_SIDE)
            raise JobFailed("Its root's file could not be read, so the folder it landed in was not split.")
        return self.temporary_folder().name

    def make_staged(self, source: dict[str, Any], presence: Callable[[Path], Presence]) -> None:
        """Make the staged folder, the name read again under the rename barrier's hold, which an edit of the name waits
        for (:func:`~rehuco_core.rename_temporary_folder`): the folder is never made under a name just given up.

        :param source: the source end as the state writes it down.
        :param presence: how a path is asked whether it is there.
        :raises JobWaiting: an end of the move does not answer.
        :raises JobFailed: the name could not be read or written, or the root is not mapped here.
        :raises StagedFolderError: the folder is not this move's.
        :raises OSError: it could not be made.
        """
        staged = self.__move.staged
        if staged is None:
            return  # a copy saved before #737 goes straight to its place
        with self.__coordinator.holding():
            self.settle_name(presence)
            staged.make(self.temporary_folder(), self.holder(source))

    def taken(self, path: Path, presence: Callable[[Path], Presence]) -> bool | None:
        """Whether the move's pending step was taken, read off the disk (#736).

        :param path: where the saved move says the record is.
        :param presence: how a path is asked whether it is there.
        :returns: whether it was; ``None`` when the disk cannot say.
        """
        move, root = self.__move, self.root()
        if move.pending is None:
            return False
        destination = None if root is None else root.joinpath(*move.into.parts)
        if move.pending.step is not MoveStep.PROMOTE:
            return PendingStep.taken(path, destination, move.new_name, presence)
        staged = self.staged_folder()
        if staged is None or destination is None:
            return None
        stem = "" if move.staged is None else move.staged.stem
        state = promote_state(path, staged, PendingStep.landing(path, destination, move.new_name), presence, stem)
        return None if state is None else state in (PromoteState.PROMOTED, PromoteState.HALF_SET)

    def landing(self) -> Path | None:
        """Where the record's own entry goes, as the move last read it: a folder record's folder, or the name a file
        record's files take; ``None`` when the destination root is unmapped. Reads no file."""
        root = self.root()
        return None if root is None else root.joinpath(*self.__move.into.parts, self.__move.new_name)

    def still_owed(self) -> tuple[LeftBehind, ...]:
        """The places the move no longer goes to and has not given back (#743), as its row says them."""
        left: list[LeftBehind] = []
        for owed in self.__move.owed:
            root, place = self.folder_of(owed.root), PurePosixPath(owed.into, owed.name)
            path = str(place) if root is None else str(root.joinpath(*place.parts))
            left.append(LeftBehind(path, "reserved for this move, and could not be given back"))
        return tuple(left)

    def temporary_folder(self) -> Path:
        """The temporary folder the copy is staged in (:meth:`temporary`).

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
