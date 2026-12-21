"""A staged copy sent to another place ([[mounts-and-storage#staged-move]], #743): its move's destination changed while
the copy is kept, in any state before the original stops being a record.

**Only the place changes**: the staged folder stays where it is (:class:`~rehuco_core.StagedCopy`), so whatever the move
is doing with it goes on, and the promote renames it into the new place, in the same root or in another on its volume.
The new place is reserved first, the state naming it and the place still owed saved before it is made; then the old
reservation is given back by its token, whatever someone else put there left, and the state saved again. A new place
that cannot be reserved changes nothing.

**What is owed survives a crash** (:class:`~rehuco_core.move_owed.OwedPlace`): a move coming back still owing a place
gives it back as it runs, or as its copy is taken back. **A new place inside the folder the old one reserved** keeps
that folder: only the old ``.rehumove`` goes, and the folder becomes one the new reservation made on the way, given back
with it while empty.

**Who does it** (:class:`MoveRedirects`): the thread that asks, while the move is not running; else the move's own
thread, between two checkpoints. A checkpoint between two chunks is inside the rename barrier's hold, and a split takes
:data:`~rehuco_core.BUCKETS_GUARD` before the barrier, so the guard is only tried there, and again at the next.

**A copy checked already is not checked again** for having waited in a failed move, unless it or the original's content
changed since (:func:`checked_mark`).
"""

import hashlib
import json
import logging
import os
import threading
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import Any, Final, Protocol
from uuid import UUID

from borco_core import Presence, presence_of

from .checksum_record import checksum_record_path
from .move_left_behind import LeftBehind
from .move_owed import OwedPlace
from .move_phases import MovePhase
from .move_places import MovePlaces
from .move_record_buckets import resolved_place
from .move_record_reservation import ReservedMove, found_again, inherit_reserved, reserve_place
from .path_keys import path_key
from .prefix_buckets import unresolve_buckets
from .record_move_host import BUCKETS_GUARD
from .rehumove_file import REHUMOVE_SUFFIX
from .tasks import JobFailed, JobPaused, JobWaiting

LOG: Final = logging.getLogger(__name__)

IDLE_POLL: Final = 0.05
"""How long whoever asks waits for a running move before looking again whether it stopped, in seconds."""


@dataclass(frozen=True, slots=True)
class NewPlace:
    """Where a move is to go instead.

    :param root: the root.
    :param into: the folder the record's own entry lands in, under the root -- without its buckets, for a bucketed
        place.
    :param name: its name there.
    :param bucketed: the indices of the levels of ``into / name`` put in prefix buckets.
    :param label: what the move is called from then on.
    """

    root: UUID
    into: PurePosixPath
    name: str
    bucketed: tuple[int, ...]
    label: str


class Redirected(StrEnum):
    """What became of asking a move to go elsewhere."""

    CHANGED = "changed"
    """It goes to the new place, its copy kept."""

    REFUSED = "refused"
    """The new place could not be reserved: the move goes where it went."""

    TOO_LATE = "too late"
    """It has no copy to send elsewhere any more: its record landed, or it was given up on. Nothing was changed."""


@dataclass(slots=True)
class RedirectRequest:
    """A new place asked for, and what became of it.

    :param place: the place.
    :param keep: has the queue written down with the move as it is now; ``False`` when it could not be.
    """

    place: NewPlace
    keep: Callable[[], bool]
    answered: threading.Event = field(default_factory=threading.Event)
    answer: Redirected = Redirected.TOO_LATE
    reason: str = ""
    """Why it was refused, as a sentence; empty otherwise."""

    idle: bool = False
    """Whether the move was not running as it was done, so a failed one is to be retried."""


# the move's own members, one for one: a protocol so this module never imports the job it serves
class RedirectedMove(ReservedMove, Protocol):
    """What of a move changing its place reads and follows, beside its reservation's members."""

    destination_root: UUID | None
    root_file: Path | None
    phase: MovePhase
    owed: tuple[OwedPlace, ...]
    left: tuple[LeftBehind, ...]
    checked: str
    goes_on: bool

    @property
    def source(self) -> Path | None:
        """The record, as it is now."""

    @property
    def redirectable(self) -> bool:  # pyright: ignore[reportReturnType]
        """Whether it has a staged copy that can still be sent elsewhere."""


CHANGED_MEMBERS: Final = (
    "destination_root",
    "into",
    "new_name",
    "bucketed",
    "chains",
    "reservation",
    "staged",
    "root_file",
    "owed",
    "label",
)
"""The members a new place changes, put back as they were when it cannot be reserved."""


def checked_mark(places: MovePlaces, record: Path) -> str:
    """What a copy just checked and its original's content look like: each file's name, size and date, as one digest. A
    copy whose mark is still the same need not be checked again (#743). **It is taken only as the copy is checked**, and
    says nothing of the files no checksum covers, such as a screenshot: the last step compares those, and only those.
    A file in the copy that the original has no counterpart of is in it, since the check refuses one; so is the
    original's own ``.checksum``, which the last step passes over.

    **An original whose content is not of its copy's size and date has no mark**: the check compares the copy with its
    record alone, so it says nothing of a file edited since it was copied, which keeps the date it had then.

    :param places: where the move's ends are on this machine.
    :param record: the record's ``.rehu``, as it is now.
    :returns: the mark; empty, which matches nothing, for a copy made at its place, an original edited since it was
        copied, or when either could not be listed.
    """
    staged = places.staged_folder()
    if staged is None:
        return ""
    try:
        copy = places.copy(record)
        listing = copy.listing()
        carried = copy.carried(listing).files
        seen: list[Any] = [listing.files.get(str(checksum_record_path(listing.record)))]
        for item in carried:
            if item.content is not None:
                stat = item.target.stat()
                if listing.files.get(str(item.source)) != (stat.st_size, stat.st_mtime_ns):
                    return ""
        compared = {item.target for item in carried if item.content is None}
        compared.discard(checksum_record_path(copy.target))
        for folder, folders, names in os.walk(staged):
            folders.sort()
            for name in sorted(names):
                path = Path(folder, name)
                if path not in compared and path != staged / REHUMOVE_SUFFIX:
                    stat = path.stat()
                    seen.append([path.relative_to(staged).as_posix(), stat.st_size, stat.st_mtime_ns])
    except OSError, ValueError:
        return ""
    return hashlib.sha256(json.dumps(seen).encode()).hexdigest()


def change_place(  # pylint: disable=too-many-locals
    move: RedirectedMove, place: NewPlace, places: MovePlaces, source: dict[str, Any], claim: Callable[[], None]
) -> None:
    """Send a staged copy to another place, **with** :data:`~rehuco_core.BUCKETS_GUARD` **held by the caller**: the new
    place reserved, then the old one given back. The place it already goes to, still held, is left as it is.

    :param move: the move, its original whole.
    :param place: where it is to go.
    :param places: where its ends are on this machine.
    :param source: the source end as the state writes it down.
    :param claim: has the move's state written down.
    :raises PlaceTakenError: something is at the new place; the move goes where it went, as for every other refusal.
    :raises JobPaused: the place leads into a folder split where its layout has no buckets.
    :raises JobWaiting: from ``claim``; nothing was made.
    :raises JobFailed: the new root is not mapped here.
    :raises OSError: the place could not be made.
    """
    record, staged, root = move.source, move.staged, places.folder_of(place.root)
    if record is None or staged is None or root is None:
        raise JobFailed("The root this record moves to is not mapped on this machine.")
    if move.reservation is not None and same_place(move, place) and found_again(move, places.root_folder()):
        move.label = place.label  # a move restored after a restart is named after its record alone
        return
    before = {name: getattr(move, name) for name in CHANGED_MEMBERS}
    staging = places.staging_root
    staging_file = move.root_file if staged.root is None else staged.root_file
    back = staging == place.root
    if move.reservation is not None and move.destination_root is not None:
        left = OwedPlace(move.destination_root, move.into, move.new_name, move.chains, move.reservation)
        move.owed = (*move.owed, left)
    move.staged = replace(
        staged,
        stem=staged.stem or move.new_name,
        root=None if back else staging,
        root_file=None if back else staging_file,
    )
    move.root_file = staging_file if back else places.file_of(place.root)
    move.destination_root, move.into, move.new_name = place.root, place.into, place.name
    move.bucketed, move.chains, move.reservation = place.bucketed, (), None
    move.label = place.label
    try:
        reserve_place(move, record, root, source, claim)
    except BaseException:
        for name, value in before.items():
            setattr(move, name, value)
        raise
    give_back_owed(move, places)
    try:
        claim()
    except JobWaiting as error:
        LOG.warning("%s: %s", move.label, error.reason)  # saved as still owing the place, which is found gone then


def same_place(move: RedirectedMove, place: NewPlace) -> bool:
    """Whether a move goes to ``place`` already, whatever buckets it read.

    :param move: the move.
    :param place: the place.
    :returns: whether it is the same one.
    """
    relative, _ = unresolve_buckets(move.into / move.new_name, move.chains)
    return move.destination_root == place.root and path_key(str(relative)) == path_key(str(place.into / place.name))


def give_back_owed(move: RedirectedMove, places: MovePlaces) -> None:
    """Give back each place a move no longer goes to, by its token, found again by its name. The folders it made that
    the move's own place is inside become the move's own reservation's. One that cannot be read now stays owed; a
    folder someone else put something in stays, and the move's row says so.

    :param move: the move, holding its new place.
    :param places: where its ends are on this machine.
    """
    kept: list[OwedPlace] = []
    with BUCKETS_GUARD:
        for owed in move.owed:
            root = places.folder_of(owed.root)
            try:
                if root is None:
                    raise FileNotFoundError("its root is not mapped on this machine")
                give_back_one(move, owed, root, places.root())
            except OSError as error:
                LOG.warning("%s: could not give back its place %s: %s", move.label, owed.into / owed.name, error)
                kept.append(owed)
        move.owed = tuple(kept)


def give_back_one(move: RedirectedMove, owed: OwedPlace, root: Path, destination: Path | None) -> None:
    """Give one owed place back (:func:`give_back_owed`).

    :param move: the move.
    :param owed: the place.
    :param root: its root's folder.
    :param destination: the folder of the root the move goes to now; ``None`` when not mapped here.
    :raises OSError: the place could not be read, or its ``.rehumove`` not removed.
    """
    into, reservation = owed.into, owed.reservation
    # a folder split meanwhile where its layout has no buckets: it is looked for where it was
    with suppress(JobPaused):
        into, _ = resolved_place(root, owed.into, owed.name, (), owed.chains)
    landing = root.joinpath(*into.parts, owed.name)
    own = None if destination is None else destination.joinpath(*move.into.parts, move.new_name)
    inside = own is not None and path_key(str(landing)) in {path_key(str(parent)) for parent in own.parents}
    passed = reservation.made
    held = reservation.held_at(landing.parent, owed.name)
    if inside and held and reservation.folder_record:
        # the folder it reserved is on the way to the new place: one the new reservation made, as far as anyone knows
        passed = (*passed, (into / owed.name).as_posix())
    if move.destination_root == owed.root:
        inherit_reserved(move, passed)
    left = reservation.give_back(root, into, owed.name, move.label, move.trash)
    if left is not None and not inside:  # what a folder on the way to the new place holds is nothing left behind
        LOG.warning("%s: left %s.", move.label, left)
        move.left = (*move.left, left)


class MoveRedirects:
    """What asks a move to go elsewhere, and does it on whichever thread may (#743).

    :param move: the move.
    :param places: where its ends are on this machine.
    :param working: held by the move's run, and by whatever works on an idle one's copy.
    :param source: says the source end as the state writes it down.
    """

    def __init__(
        self,
        move: RedirectedMove,
        places: MovePlaces,
        working: threading.Lock,
        source: Callable[[], dict[str, Any]],
    ) -> None:
        self.__move: Final = move
        self.__places: Final = places
        self.__working: Final = working
        self.__source: Final = source
        self.__redirecting: Final = threading.Lock()
        self.__request: RedirectRequest | None = None

    def redirect(self, place: NewPlace, keep: Callable[[], bool]) -> RedirectRequest:
        """Have the move go to ``place``, and wait until it does, or will not. Never called with
        :data:`~rehuco_core.BUCKETS_GUARD` held: the move's run may need it to come to its next checkpoint.

        :param place: the place.
        :param keep: has the queue written down with the move as it is now.
        :returns: the request, answered.
        """
        with self.__redirecting:
            request = self.__request = RedirectRequest(place, keep)
            while not request.answered.is_set():
                if not self.__working.acquire(timeout=IDLE_POLL):
                    continue
                try:
                    if not request.answered.is_set():  # pragma: no branch  (the run answered right before it ended)
                        request.idle = True
                        with BUCKETS_GUARD:
                            self.__serve(request)
                finally:
                    self.__working.release()
            self.__request = None
            return request

    def serve_waiting(self) -> None:
        """Do what was asked, if anything was, from the move's own run at a checkpoint; left for the next one while a
        split holds the buckets' guard."""
        request = self.__request
        if request is None or request.answered.is_set():
            return
        if not BUCKETS_GUARD.acquire(blocking=False):  # pylint: disable=consider-using-with  # `with` would wait
            return
        try:
            self.__serve(request)
        finally:
            BUCKETS_GUARD.release()

    def __serve(self, request: RedirectRequest) -> None:
        """Change the move's place, and answer; nothing it fails with reaches the move's run.

        :param request: what was asked.
        """
        move = self.__move

        def claim() -> None:
            """Have the move written down as it is."""
            if not request.keep():
                raise JobWaiting("The task queue could not be saved.", 0)

        try:
            if not move.redirectable:
                return
            root = self.__places.folder_of(request.place.root)
            if root is not None and presence_of(root) is Presence.OFFLINE:
                request.answer, request.reason = Redirected.REFUSED, f"{root} does not answer."
                return
            change_place(move, request.place, self.__places, self.__source(), claim)
            request.answer = Redirected.CHANGED
            LOG.info(
                "%s: its destination was changed; its copy in %s is kept.", move.label, self.__places.staged_folder()
            )
            move.goes_on = request.idle and self.__still_checked()
        except Exception as error:  # pylint: disable=broad-exception-caught
            if not isinstance(error, (JobWaiting, JobPaused, JobFailed, OSError, ValueError)):
                LOG.exception("%s: its destination could not be changed.", move.label)
            request.answer, request.reason = Redirected.REFUSED, str(error)
            request.keep()  # the state may have been saved naming the place refused
        finally:
            request.answered.set()

    def __still_checked(self) -> bool:
        """Whether the copy was checked, and neither it nor the original's content changed since."""
        move = self.__move
        if move.phase is not MovePhase.FINISH or not move.checked or move.source is None:
            return False
        return checked_mark(self.__places, move.source) == move.checked
