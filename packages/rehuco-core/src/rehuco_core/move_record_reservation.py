"""A move's place, and a copying move's reservation of it ([[mounts-and-storage#staged-move]], #744).

**A copy reserves its place when it is queued** (:class:`~rehuco_core.MoveReservation`): the enqueuer holds
:meth:`~rehuco_core.MoveRecordJob.reserving` and asks :meth:`~rehuco_core.MoveRecordJob.reserve_queued`; a rename that
falls back to a copy, and a retry of one that gave its place back, reserve as they go. Each run finds the reservation
again by its name and the folders there are, since a split may have carried it deeper while the job waited, and fails
without copying when it is gone or another's. The reservation also names the copy's staged folder
(:class:`~rehuco_core.StagedCopy`, #737), in the same claim. Taking the copy back gives the reservation back; the
promote clears it by its token just before the copy is renamed in. A copy made straight at its place, saved before
#737, keeps its folder once the original is detached, and only the ``.rehumove`` goes.

Split from :mod:`~rehuco_core.move_record_job`, whose module is at pylint's line cap. Each function works on the move's
own members (:class:`ReservedMove`), as the job has them.
"""

import logging
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Any, Final, Protocol, cast
from uuid import uuid4

from .move_left_behind import Trash
from .move_record_buckets import resolved_place
from .move_record_state import STATE_SOURCE_KEY, STATE_SOURCE_ROOT_KEY
from .move_reservation import MoveReservation
from .path_keys import path_key
from .prefix_buckets import BucketChain
from .record_move_host import BUCKETS_GUARD
from .rehumove_file import RehumoveHolder
from .resource_scoping import is_directory_scoped
from .staged_copy import StagedCopy
from .tasks import JobFailed
from .verified_copy import CopyJournal

LOG: Final = logging.getLogger(__name__)


# the move's own members, one for one: a protocol so this module never imports the job it serves
# pylint: disable-next=too-few-public-methods
class ReservedMove(Protocol):
    """What of a move its reservation reads and follows: the place, what was copied there, and the reservation."""

    label: str
    into: PurePosixPath
    new_name: str
    bucketed: tuple[int, ...]
    chains: tuple[BucketChain, ...]
    record_id: str
    journal: CopyJournal
    reservation: MoveReservation | None
    staged: StagedCopy | None

    @property
    def trash(self) -> Trash:  # pyright: ignore[reportReturnType]
        """The files that keep no folder it made."""


def resolve_place(move: ReservedMove, root: Path) -> None:
    """Read a bucketed place's buckets off the disk: the move's folder holds them from then on, and the chains are kept
    for its split phase. **A move with nothing there yet reads them again**, since a rebalance may have joined the ones
    read before it failed (#681); a copy with files there goes on into the folder they are in, and one holding a
    reservation where the reservation was found.

    :param move: the move.
    :param root: the destination root's folder.
    :raises JobPaused: the place leads into a folder split where its layout has no buckets.
    :raises OSError: a folder of the place could not be read.
    """
    if move.reservation is not None or move.journal.written or move.journal.made:
        return
    bucketed = bool(move.bucketed or move.chains)
    with BUCKETS_GUARD:
        move.into, move.chains = resolved_place(root, move.into, move.new_name, move.bucketed, move.chains)
    if bucketed:
        LOG.info("%s: the buckets put it in %s.", move.label, root.joinpath(*move.into.parts))
    move.bucketed = ()


def reclaim_place(
    move: ReservedMove, record: Path, root: Path, source: dict[str, Any], claim: Callable[[], None]
) -> None:
    """Find a copy's reservation again as a run starts, its destination answering. A copy holding none -- given back
    by a refusal or a cancel, cleared by a promote that failed, or saved before reservations -- reserves its place now
    (:func:`reserve_place`), unless it wrote there already, as a move queued before its copy was staged did: a staged
    copy's files are in the temporary folder, never at the place (#737).

    :param move: the move.
    :param record: the record's ``.rehu`` file.
    :param root: the destination root's folder.
    :param source: the source end as the state writes it down.
    :param claim: has the move's state written down, before anything is made.
    :raises JobFailed: the reservation is gone, or another's: nothing is copied, and nothing there is touched.
    :raises PlaceTakenError: the place a new reservation was asked for is taken.
    :raises OSError: the place could not be read or made.
    """
    if move.reservation is None:
        if move.staged is not None or not (move.journal.written or move.journal.made):
            with BUCKETS_GUARD:
                reserve_place(move, record, root, source, claim)
        return
    if not (held := found_again(move, root)):
        whose = "gone" if held is None else "held by another move now"
        where = root.joinpath(*move.into.parts)
        copied = "its copy is kept" if move.staged is not None and move.journal.written else "nothing was copied"
        raise JobFailed(f'The place it reserved for "{move.new_name}" in {where} is {whose}; {copied}.')


def reserve_place(
    move: ReservedMove, record: Path, root: Path, source: dict[str, Any], claim: Callable[[], None]
) -> None:
    """Read the place's buckets, then reserve it, **with** :data:`~rehuco_core.BUCKETS_GUARD` **held by the caller**:
    the move names the place and the reservation, and ``claim`` has that written down, before anything is made.

    :param move: the move; holds the reservation once made, and none when it could not be.
    :param record: the record's ``.rehu`` file.
    :param root: the destination root's folder.
    :param source: the source end as the state writes it down, for the ``.rehumove`` to name.
    :param claim: has the move's state written down.
    :raises PlaceTakenError: something is there.
    :raises JobPaused: the place leads into a folder split where its layout has no buckets.
    :raises JobWaiting: from ``claim``; nothing was made.
    :raises OSError: it could not be made; nothing made stays.
    """
    into, chains = resolved_place(root, move.into, move.new_name, move.bucketed, move.chains)
    token, staged = uuid4().hex, move.staged
    holder = RehumoveHolder.current(
        token,
        move.new_name,
        record_id=move.record_id,
        source_root=source[STATE_SOURCE_ROOT_KEY],
        source=source[STATE_SOURCE_KEY],
    )
    # the folder the copy is staged in, a copy kept from a promote that failed among them (#737)
    holder = replace(holder, staged=(StagedCopy.named(move.new_name, token) if staged is None else staged).name)

    def claimed(planned: MoveReservation) -> None:
        """Name the place, the reservation and the folder the copy is staged in, then have them written down."""
        move.into, move.chains, move.bucketed, move.reservation = into, chains, (), planned
        if staged is None:
            move.staged = StagedCopy.named(move.new_name, planned.token)
        claim()

    try:
        move.reservation = MoveReservation.reserve(
            record, root, into=into, name=move.new_name, holder=holder, claim=claimed
        )
    except BaseException:
        move.reservation, move.staged = None, staged
        raise
    LOG.info("%s: reserved its place in %s.", move.label, root.joinpath(*into.parts))


def release_landed(move: ReservedMove, landed: Path) -> None:
    """Remove the ``.rehumove`` of a copy made straight at its place, saved before #737, the record there now; a promote
    has vacated a staged copy's already.

    :param move: the move, holding its reservation.
    :param landed: the record's ``.rehu`` at its place.
    """
    folder_record = is_directory_scoped(landed)
    name, folder = (landed.parent.name, landed.parent.parent) if folder_record else (landed.stem, landed.parent)
    cast(MoveReservation, move.reservation).release_file(folder, name, move.label)
    move.reservation = None


def inherit_made(move: ReservedMove, replaced: ReservedMove) -> bool:
    """Have a move that replaces another in its destination root give back the folders that one made on the way, where
    its own place is inside them (#740): found there already, they are not its own reservation's, and with the replaced
    move gone nothing would remove them, left empty, when this one is canceled. Each still goes only while empty.

    :param move: the new move, holding its reservation.
    :param replaced: the move it replaces, about to give its own back.
    :returns: whether the new move's reservation changed, and its state is to be saved.
    """
    return replaced.reservation is not None and inherit_reserved(move, replaced.reservation.made)


def inherit_reserved(move: ReservedMove, folders: tuple[str, ...]) -> bool:
    """Have a move give back those of ``folders`` its own place is inside (:func:`inherit_made`).

    :param move: the move, holding its reservation.
    :param folders: folders another reservation in its destination root made, relative to the root.
    :returns: whether the move's reservation changed.
    """
    mine = move.reservation
    if mine is None:
        return False
    above = {path_key(parent.as_posix()) for parent in (move.into / move.new_name).parents}
    known = {path_key(folder) for folder in mine.made}
    passed = [folder for folder in folders if path_key(folder) in above and path_key(folder) not in known]
    if not passed:
        return False
    made = sorted((*passed, *mine.made), key=lambda folder: len(PurePosixPath(folder).parts))
    move.reservation = replace(mine, made=tuple(made))
    return True


def found_again(move: ReservedMove, root: Path) -> bool | None:
    """Find the move's reservation again by its name and the folders there are now, the buckets read under
    :data:`~rehuco_core.BUCKETS_GUARD`; the move's place follows it. **One no longer holding its token drops the
    reservation and the journal**: nothing there is provably the copy's any more, so nothing is taken back. A staged
    copy keeps its journal: its files are in the temporary folder, the move's by their folder's token (#737).

    :param move: the move, holding a reservation.
    :param root: the destination root's folder.
    :returns: whether the reservation there holds the move's token: ``None`` when there is none, ``False`` when it is
        another's or unreadable.
    :raises JobPaused: the place leads into a folder split where its layout has no buckets.
    :raises OSError: a folder of the place could not be read.
    """
    reservation = cast(MoveReservation, move.reservation)
    with BUCKETS_GUARD:
        move.into, move.chains = resolved_place(root, move.into, move.new_name, (), move.chains)
    held = reservation.held_at(root.joinpath(*move.into.parts), move.new_name)
    if not held:
        # says whose it is, and removes nothing there: at most the empty folders this reservation made on the way
        reservation.give_back(root, move.into, move.new_name, move.label, move.trash)
        move.reservation = None
        if move.staged is None:
            move.journal = CopyJournal()
    return held
