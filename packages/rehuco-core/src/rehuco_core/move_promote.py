"""A staged copy put in its place, in the one step that makes its original stop being a record
([[mounts-and-storage#staged-move]] step 5, #737), and that step read back off the disk after a crash.

**The step** (:class:`Promotion`) runs inside the rename barrier, the original's lock held, the buckets' guard taken
by the job before the barrier: the original is listed once and must be as it was reconciled; the staged copy's
``.rehumove`` goes; the reservation is cleared by its token (:meth:`~rehuco_core.MoveReservation.vacate`); the staged
copy is renamed into its place -- a folder record's folder at once, a file record's files as one plan with the file-set
rename's collision check and rollback -- and then the original's ``.rehu`` and ``.checksum`` go. That is the move's
point of no return. Everyone holding a path is told original to final place: the staged path is never announced.

**The rename never replaces what landed in the gap**: a place not this reservation's, or taken between the clearing
and the rename, makes the step fail with nothing at the place touched, the staged ``.rehumove`` written back and the
checked copy whole in the temporary folder, to be sent elsewhere (#743).

**After a crash** the step is pending (:class:`~rehuco_core.MoveStep`), and the disk says which side of it the crash
fell on (:func:`promote_state`): the staged folder still there is a step not taken; a file record's ``.rehu`` at the
place with the rest of its set still staged is a set half moved, finished here; the staged folder gone and the record
at its place is a promote made -- with the original's ``.rehu`` still there too, the detach is finished only when the
two ``.rehu`` files are the same bytes (the owner's rule, 2026-12-12), and as the promote would have: refused while
the original's lock is held, inside the rename barrier, everyone holding its paths told (:func:`detach_promoted`).

Split from :mod:`~rehuco_core.move_record_job`, whose module is at pylint's line cap.
"""

import filecmp
import logging
import os
from collections.abc import Callable
from enum import StrEnum
from pathlib import Path
from typing import Final, Protocol

from borco_core import Presence, remove_file, remove_folder

from .checksum_record import (
    CHECKSUM_FILES_KEY,
    CHECKSUM_NAME_KEY,
    checksum_record_path,
    load_checksum_record,
    rename_checksum_entries,
    update_checksum_record,
)
from .checksum_trust import ChecksumTrust
from .constants import REHU_SUFFIX
from .move_pending import PendingStep
from .move_record_buckets import LOCK_HELD_RETRY, READERS_BUSY_RETRY
from .move_reservation import MoveReservation
from .record_file_lock import RecordFileLock, RecordLockedError, held_for_removal
from .rehu_rename import PartialRenameError, RehuRenamer, RenameRefusedError, files_of_record
from .rehumove_file import REHUMOVE_SUFFIX, RehumoveHolder
from .relocation import Relocation
from .rename_coordination import RenameCoordinator, RenameYieldTimeout
from .resource_scoping import is_directory_scoped
from .staged_copy import StagedCopy
from .tasks import JobFailed, JobWaiting
from .verified_copy import SourceListing, VerifiedCopy, name_list

LOG: Final = logging.getLogger(__name__)


class PromoteRefusedError(OSError):
    """A staged copy could not be put in its place: the place is not the move's, or something landed there. Nothing at
    the place was touched, and the checked copy is whole in the temporary folder. Its message is the sentence a reader
    acts on."""


class PromoteState(StrEnum):
    """Which side of a promote a crash fell on, as the disk says."""

    NOT_TAKEN = "not taken"
    """The staged copy is still in the temporary folder."""

    HALF_SET = "half set"
    """A file record's ``.rehu`` is at its place, the rest of its set still staged."""

    PROMOTED = "promoted"
    """The staged folder is gone, and the record is at its place."""

    LOST = "lost"
    """Neither the staged folder nor the record at its place is there."""


# the move's own members, one for one: a protocol so this module never imports the job it serves
# pylint: disable-next=too-few-public-methods
class PromotedMove(Protocol):
    """What of a move its promote reads and follows: its place's name, the reservation and the staged copy."""

    label: str
    new_name: str
    reservation: MoveReservation | None
    staged: StagedCopy | None


def staged_place(staged: StagedCopy, temporary: Path, record: Path, new_name: str) -> tuple[Path, str]:
    """Where a :class:`~rehuco_core.VerifiedCopy` writes a staged copy: a folder record's folder *is* the staged folder,
    a file record's files go *into* it under their new names.

    :param staged: the staged copy.
    :param temporary: the destination root's temporary folder.
    :param record: the record's ``.rehu``.
    :param new_name: the record's name at its place, unless its files were staged under another (#743).
    :returns: the folder the copy's own entry lands in, and its name there.
    """
    if is_directory_scoped(record):
        return temporary, staged.name
    return staged.folder(temporary), staged.stem or new_name


def lost_place(new_name: str, staged: Path | None) -> PromoteRefusedError:
    """The refusal of a promote whose reservation, looked for again, is gone or another's; nothing was touched.

    :param new_name: the record's name at its place.
    :param staged: the folder the checked copy stays in.
    :returns: the error to raise.
    """
    return PromoteRefusedError(
        f'The place reserved for "{new_name}" is not this move\'s any more. Its checked copy is kept in {staged}.'
    )


# one step's inputs, each read once inside the barrier: grouping them would only move the list
# pylint: disable-next=too-many-instance-attributes,too-few-public-methods
class Promotion:
    """The promote and detach of one staged copy, run once inside the rename barrier (:meth:`__call__`).

    :param copy: the copy, writing into the staged folder.
    :param listing: what the copy was reconciled against.
    :param staged: the staged copy.
    :param temporary: the destination root's temporary folder.
    :param destination: the folder the record's own entry lands in.
    :param move: the move, whose reservation is dropped once cleared.
    :param holder: what the staged ``.rehumove`` says, to write it back when the step fails.
    :param trust: where this machine has verified which record; the copy's trust follows it to its place.
    """

    def __init__(  # pylint: disable=too-many-arguments
        self,
        copy: VerifiedCopy,
        listing: SourceListing,
        staged: StagedCopy,
        temporary: Path,
        destination: Path,
        *,
        move: PromotedMove,
        holder: RehumoveHolder,
        trust: ChecksumTrust,
    ) -> None:
        self.__copy: Final = copy
        self.__listing: Final = listing
        self.__staged: Final = staged
        self.__temporary: Final = temporary
        self.__destination: Final = destination
        self.__move: Final = move
        self.__holder: Final = holder
        self.__trust: Final = trust
        self.__stem: Final = staged.stem or move.new_name  # what a file record's files are staged under (#743)
        self.unsettled = False
        """Whether the step failed leaving the disk part made -- a file set whose rollback failed, or a promoted copy
        that could not be taken back -- so the step stays pending, for a retry to read off the disk (#736)."""

    def __call__(self) -> Relocation:
        """Take the step.

        :returns: what moved, original to final place, for the barrier to tell everyone holding a path.
        :raises SourceChangedError: the original is not as it was reconciled; nothing was touched.
        :raises PromoteRefusedError: the place is not the move's, or something landed there; nothing there was touched.
        :raises OSError: the original could not be listed, or its ``.rehu`` not removed -- the copy is then taken back
            to the temporary folder, the original whole; or the step left the disk part made (:attr:`unsettled`).
        """
        record = self.__listing.record
        with held_for_removal(record):
            self.__copy.check_unchanged(self.__listing)
            self.__staged.remove_token(self.__temporary)
            try:
                self.__vacate()
                landed = self.__rename()
            except PartialRenameError:
                self.unsettled = True  # part of the set is at its place, part is staged: read off the disk on a retry
                raise
            except (OSError, RenameRefusedError) as error:
                self.__staged.restore_token(self.__temporary, self.__holder)
                raise PromoteRefusedError(
                    f'"{self.__move.new_name}" could not be put in {self.__destination}: {error}. Its checked copy is '
                    f"kept in {self.__staged.folder(self.__temporary)}."
                ) from error
            try:
                VerifiedCopy.remove_record(self.__listing)
            except OSError:
                self.__rename_back(landed)
                raise
        if is_directory_scoped(landed):
            self.__trust.moved(self.__copy.target, landed)  # a file set's rename carries it itself
        return Relocation(tuple((source, self.__final(target)) for source, target in self.__listing.pairs))

    def __vacate(self) -> None:
        """Clear the reservation, by its token; a move holding none finds its place free or fails at the rename.

        :raises PromoteRefusedError: the place is not this move's any more.
        """
        reservation = self.__move.reservation
        if reservation is None:  # pragma: no cover  (a staged move reserves its place before it copies, #744)
            return
        if not reservation.vacate(self.__destination, self.__move.new_name):
            raise PromoteRefusedError(f"the place is not this move's reservation any more ({reservation.token})")
        self.__move.reservation = None

    def __rename(self) -> Path:
        """Rename the staged copy into its place: a folder record's folder at once, a file record's files as one plan,
        then its emptied staged folder.

        :returns: the record's ``.rehu`` at its place.
        :raises OSError: the place is taken; nothing moved.
        :raises RenameRefusedError: the file set's plan was refused; nothing moved.
        """
        target = self.__copy.target
        if is_directory_scoped(target):
            place = self.__destination / self.__move.new_name
            os.rename(target.parent, place)
            return place / target.name
        landed = RehuRenamer(target, self.__move.new_name, self.__trust, into=self.__destination).rename()
        try:
            remove_folder(target.parent, parent_is_ours=True)
        except OSError as error:
            LOG.warning(
                "%s: could not remove its emptied staged folder %s: %s", self.__move.label, target.parent, error
            )
        return landed

    def __rename_back(self, landed: Path) -> None:
        """Take a promoted copy back to the temporary folder: the original's ``.rehu`` would not go, so the record must
        not be in two places. Its reservation is not made again; a retry reserves the place anew.

        :param landed: the record's ``.rehu`` at its place.
        """
        staged = self.__staged.folder(self.__temporary)
        try:
            if is_directory_scoped(landed):
                os.rename(landed.parent, staged)
            else:
                staged.mkdir(exist_ok=True)
                RehuRenamer(landed, self.__stem, self.__trust, into=staged).rename()
        except OSError, RenameRefusedError:
            LOG.error(
                "%s: the original's record could not be removed, and its copy could not be taken back from %s: the "
                "record is in both places now.",
                self.__move.label,
                landed.parent,
                exc_info=True,
            )
            self.unsettled = True
            return
        self.__staged.restore_token(self.__temporary, self.__holder)

    def __final(self, target: Path) -> Path:
        """Where a listed pair's staged target is once promoted.

        :param target: the pair's target, in the staged folder.
        :returns: the same entry at its place.
        """
        if is_directory_scoped(self.__listing.record):
            return self.__destination / self.__move.new_name
        return self.__destination / (self.__move.new_name + target.name[len(self.__stem) :])


def promote_state(
    record: Path, staged: Path, landed: Path, presence: Callable[[Path], Presence], stem: str = ""
) -> PromoteState | None:
    """Which side of a promote a crash fell on, read off the disk.

    :param record: the record's ``.rehu`` where it was.
    :param staged: the staged folder.
    :param landed: the record's ``.rehu`` at its place (:meth:`~rehuco_core.PendingStep.landing`).
    :param presence: how a path is asked whether it is there.
    :param stem: what a file record's files are staged under, when not the name at its place (#743).
    :returns: the state; ``None`` when an end does not answer, so nothing can be said yet.
    """
    there, here = presence(staged), presence(landed)
    if Presence.OFFLINE in (there, here):
        return None
    if there is Presence.PRESENT:
        held = staged / ((stem or landed.stem) + landed.suffix)
        if here is Presence.PRESENT and not is_directory_scoped(record) and not held.exists():
            return PromoteState.HALF_SET
        return PromoteState.NOT_TAKEN
    return PromoteState.PROMOTED if here is Presence.PRESENT else PromoteState.LOST


def finish_set(staged: Path, destination: Path, stem: str = "", new_name: str = "") -> None:
    """Move what a crash left of a file record's set from its staged folder to its place, then remove the folder: the
    folder is the move's by its name, and holds nothing else.

    :param staged: the staged folder.
    :param destination: the folder the record's files land in.
    :param stem: what the files are staged under, when the move was sent to another place since (#743); empty for files
        that keep their names.
    :param new_name: what takes the stem's place there.
    :raises JobFailed: a name the rest would take there is taken; nothing more was moved.
    :raises OSError: a file could not be moved.
    """
    entries = sorted(entry for entry in os.listdir(staged) if entry != REHUMOVE_SUFFIX)
    names = {entry: new_name + entry[len(stem) :] if stem else entry for entry in entries}
    taken = [name for name in names.values() if (destination / name).exists()]
    if taken:
        raise JobFailed(
            f"The record was being put in its place when the app stopped, and {name_list(taken)} of it "
            f"{'is' if len(taken) == 1 else 'are'} taken in {destination}: the rest is still in {staged}."
        )
    for entry, name in names.items():
        os.rename(staged / entry, destination / name)
    if stem and stem != new_name:
        finish_entries(destination, stem, new_name)
    remove_file(staged / REHUMOVE_SUFFIX, missing_ok=True, parent_is_ours=True)
    remove_folder(staged, parent_is_ours=True)


def finish_entries(destination: Path, stem: str, new_name: str) -> None:
    """Rename the checksum entries of a file record's set a crash left half moved, as its rename would have once every
    file was there (#743). **Only an entry naming no file there, whose new name does,** is renamed: the crash may have
    come after the entries were. A record that cannot be rewritten is logged, as a rename's is.

    :param destination: the folder the files are in, all of them.
    :param stem: what they were staged under.
    :param new_name: what they are named after now.
    """
    path = checksum_record_path(destination / f"{new_name}{REHU_SUFFIX}")
    try:
        found = [raw.get(CHECKSUM_NAME_KEY) for raw in load_checksum_record(path)[CHECKSUM_FILES_KEY]]
        names = {
            name: new_name + name[len(stem) :] for name in found if isinstance(name, str) and name[: len(stem)] == stem
        }
        old = {a: b for a, b in names.items() if not (destination / a).exists() and (destination / b).exists()}
        if old:
            update_checksum_record(path, lambda record: rename_checksum_entries(record, old))
    except OSError, ValueError:
        LOG.warning("The checksum record %s still names its files' old names.", path, exc_info=True)


def detach_promoted(coordinator: RenameCoordinator, record: Path, landed: Path) -> None:
    """Finish the detach of an original whose copy a crash left promoted, as the promote would have: the original's
    lock refused when anyone holds it, inside the rename barrier, its ``.rehu`` held for removal, everyone holding its
    paths told they are at the copy now (:func:`finish_detach`).

    :param coordinator: the rename barrier.
    :param record: the original's ``.rehu``, there.
    :param landed: the promoted copy's ``.rehu``.
    :raises JobWaiting: the original's lock is held, or a reader of it did not let go in time.
    :raises JobFailed: the two ``.rehu`` differ; nothing was removed.
    :raises OSError: the original could not be compared or removed.
    """

    def step() -> Relocation:
        """Compare, then detach."""
        with held_for_removal(record):
            return finish_detach(record, landed)

    try:
        RecordFileLock(record).refuse_if_held(ours_too=True)
        coordinator.run(record, step)
    except RecordLockedError as error:
        raise JobWaiting(str(error), LOCK_HELD_RETRY) from error
    except RenameYieldTimeout as error:
        raise JobWaiting(str(error), READERS_BUSY_RETRY) from error


def finish_detach(record: Path, landed: Path) -> Relocation:
    """Detach an original beside its promoted copy: its ``.rehu`` and ``.checksum`` go, only when the ``.rehu`` is the
    same bytes as the promoted one's (the owner's rule, 2026-12-12).

    :param record: the original's ``.rehu``, there.
    :param landed: the promoted copy's ``.rehu``.
    :returns: what moved, original to copy, for everyone holding a path.
    :raises JobFailed: the two differ; nothing was removed.
    :raises OSError: the original could not be compared or removed.
    """
    if not filecmp.cmp(record, landed, shallow=False):
        raise JobFailed(
            f"The record was being put in its place when the app stopped: it is now in {landed.parent} and still in "
            f"{record.parent}, and the two differ. Keep the one wanted and remove the other, then clear this task."
        )
    if is_directory_scoped(record):
        pairs: tuple[tuple[Path, Path], ...] = ((record.parent, landed.parent),)
    else:
        names = files_of_record(os.listdir(record.parent), record.name)
        tail = len(record.stem)
        pairs = tuple((record.with_name(name), landed.with_name(landed.stem + name[tail:])) for name in sorted(names))
    ours = is_directory_scoped(record)
    remove_file(record, parent_is_ours=ours)
    remove_file(checksum_record_path(record), missing_ok=True, parent_is_ours=ours)
    return Relocation(pairs)


def settle_promote(  # pylint: disable=too-many-arguments
    move: PromotedMove,
    record: Path,
    destination: Path,
    temporary: Path,
    holder: RehumoveHolder,
    *,
    presence: Callable[[Path], Presence],
    detach: Callable[[Path], None],
) -> bool | None:
    """Go on from a promote a crash left pending: say whether it was taken, finishing what it left half made. A
    promote not taken keeps its reservation as saved, for the job to find again by name.

    :param move: the move, holding its staged copy.
    :param record: the record's ``.rehu`` where it was.
    :param destination: the folder its own entry lands in.
    :param temporary: the destination root's temporary folder.
    :param holder: what the staged ``.rehumove`` says, to write it back into a folder a crash left without one.
    :param presence: how a path is asked whether it is there.
    :param detach: finishes the detach of an original still there, given the promoted copy's ``.rehu``
        (:func:`detach_promoted`).
    :returns: whether the promote was taken; ``None`` when an end does not answer.
    :raises JobFailed: the copy is lost, a half-moved set cannot be finished, or the original differs from the copy.
    :raises JobWaiting: the original's lock is held, or a reader of it did not let go in time.
    :raises OSError: a file could not be moved or removed.
    """
    staged = move.staged
    if staged is None:  # pragma: no cover  (a pending promote is saved only by a staged move)
        raise JobFailed("A promote was pending with no staged copy.")
    landed = PendingStep.landing(record, destination, move.new_name)
    state = promote_state(record, staged.folder(temporary), landed, presence, staged.stem)
    if state is None:
        return None
    if state is PromoteState.NOT_TAKEN:
        staged.restore_token(temporary, holder)
        return False
    if state is PromoteState.LOST:
        raise JobFailed(
            f"The record was being put in its place when the app stopped, and its copy is neither in "
            f"{staged.folder(temporary)} nor in {destination}."
        )
    here = presence(record)
    if here is Presence.OFFLINE:
        return None
    if state is PromoteState.HALF_SET:
        finish_set(staged.folder(temporary), destination, staged.stem, move.new_name)
    if here is Presence.PRESENT:
        detach(landed)
    move.reservation = None
    return True
