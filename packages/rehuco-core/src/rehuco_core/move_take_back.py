"""A canceled or refused copy taken back, while its original is whole, and its reservation given back (#744,
[[mounts-and-storage#safe-move-rename]]).

**Only what the copy put there goes** (#743): what its journal names, and what a crashed run wrote after its last save,
known by the names the record carries. Anything else in its folders is someone else's and stays, and the files an
operating system drops there keep no folder. A staged copy's folder is the move's by its token (#737); a copy made
straight at its place -- one saved before #737 -- goes only while its reservation still holds the token. **What stayed,
and why, is the move's to say on its row** (:attr:`TakenBackMove.left`). **Nothing is taken back** while a step a crash
interrupted is unsettled, through a destination that does not answer, or beside an original that is gone: the copy may
then be all there is.

Split from :mod:`~rehuco_core.move_record_job`, whose module is at pylint's line cap. It works on the move's own members
(:class:`TakenBackMove`), as the job has them.
"""

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final, Protocol, cast

from borco_core import Presence

from .move_ends import DESTINATION_SIDE
from .move_left_behind import LeftBehind, still_there
from .move_pending import PendingStep
from .move_phases import COPYING_PHASES, MoveMode, MovePhase
from .move_places import MovePlaces
from .move_record_reservation import found_again, reserve_place
from .move_redirect import RedirectedMove, give_back_owed
from .move_step_log import MoveStepLog
from .rehu_rename import remove_empty_parents
from .staged_copy import GivenBack, StagedCopy
from .tasks import JobFailed, JobPaused, JobWaiting
from .verified_copy import CopyJournal, VerifiedCopy

LOG: Final = logging.getLogger(__name__)


# the move's own members, one for one: a protocol so this module never imports the job it serves
class TakenBackMove(RedirectedMove, Protocol):
    """What of a move taking its copy back reads and follows, beside the members its places are known by."""

    mode: MoveMode
    phase: MovePhase
    remove_empty_folders: bool
    excluded_patterns: tuple[str, ...]
    restored: bool
    """Whether it came back from a saved state, and has not gone over its whole copy since: a crashed run may have
    written files its journal does not name."""
    pending: PendingStep | None
    left: tuple[LeftBehind, ...]
    """What it left behind wherever it was given back or taken back, for its row to say."""


def undo_copy(
    move: TakenBackMove, places: MovePlaces, steps: MoveStepLog, presence: Callable[[Path], Presence], copied: bool
) -> None:
    """Give back every place a move holds and take its copy back, while the original is whole. What stayed joins what
    the move left behind, in place of what an earlier try said and is gone since.

    :param move: the move, its run not working on the copy.
    :param places: where its ends are on this machine.
    :param steps: where what it did is said.
    :param presence: how a path is asked whether it is there.
    :param copied: whether its journal names anything it wrote or made.
    """
    if move.mode is not MoveMode.COPY or move.phase not in COPYING_PHASES:
        return
    earlier, move.left = move.left, ()
    if move.owed:
        if places.destination_answers(presence):
            give_back_owed(move, places)  # before its own, which takes over the folders on its way (#743)
        move.left = (*move.left, *places.still_owed())
    known = move.staged is None or places.learn_name()  # the folder it is looked for in (#739)
    staged = places.staged_folder() if known else None
    copied = copied or (staged is not None and staged.exists())
    if move.reservation is not None or copied:
        try:
            left = take_back(move, places, steps, known=known, copied=copied, presence=presence)
        except (JobFailed, OSError) as error:
            # its ``.rehumove`` could not be read, its folder is in use, or its root was unmapped: still held
            where = places.staged_folder() if move.staged is not None else places.landing()
            left = (LeftBehind.failed(where or Path(move.new_name), error),)
        for item in left:
            LOG.warning("%s: left %s.", move.label, item)
        move.left = (*move.left, *left)
    said = {item.path for item in move.left}
    move.left = (*(item for item in still_there(earlier) if item.path not in said), *move.left)


# the move, and what it reads its place and itself by
def refused_place(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    move: TakenBackMove,
    places: MovePlaces,
    record: Callable[[], Path],
    source: Callable[[], dict[str, Any]],
    claim: Callable[[], None],
    presence: Callable[[Path], Presence],
) -> str | None:
    """Reserve a copy's place as it is queued, with :data:`~rehuco_core.BUCKETS_GUARD` held by the caller
    (:func:`~rehuco_core.move_record_reservation.reserve_place`).

    :param move: the move.
    :param places: where its ends are on this machine.
    :param record: says the record's ``.rehu`` file.
    :param source: says the source end as the state writes it down.
    :param claim: has the move's state written down.
    :param presence: how a path is asked whether it is there.
    :returns: ``None`` once reserved, else why it could not be, with nothing made.
    """
    offline = places.ends(presence).offline(DESTINATION_SIDE)
    if offline is not None:
        return f"{offline[1]} does not answer."
    try:
        reserve_place(move, record(), places.root_folder(), source(), claim)
    except (JobWaiting, JobPaused, JobFailed, OSError, ValueError) as error:
        return str(error)
    return None


def remove_left(move: TakenBackMove, folder: Path, root: Path | None) -> None:
    """Remove the folders the record left while empty, up to its root, when that is asked for.

    :param move: the move.
    :param folder: the folder the record's own entry was in.
    :param root: the source root's folder; ``None`` for a record under no root, which is left as it is.
    """
    if move.remove_empty_folders and root is not None:
        remove_empty_parents(folder, root, move.excluded_patterns, move.trash.deleter)


def settle_left(move: TakenBackMove, places: MovePlaces) -> None:
    """As the record lands, try once more to give back the places the move no longer went to, and keep of what it left
    behind only what is still there and is no part of the record's own place (#743).

    :param move: the move, its record at its new place.
    :param places: where its ends are on this machine.
    """
    if move.owed:
        give_back_owed(move, places)
    landed = move.source
    left = [item for item in still_there(move.left) if landed is None or not landed.is_relative_to(item.path)]
    move.left = (*left, *places.still_owed())


def why_left(
    move: TakenBackMove, places: MovePlaces, *, known: bool, copied: bool, presence: Callable[[Path], Presence]
) -> str | None:
    """Why a move's copy and its place must stay as they are.

    :param move: the move.
    :param places: where its ends are on this machine.
    :param known: whether the folder its copy is staged in could be named (#739).
    :param copied: whether its journal names anything it wrote or made.
    :param presence: how a path is asked whether it is there.
    :returns: the reason, as a row says it; ``None`` when they can be taken back.
    :raises OSError: its ``.rehumove`` could not be read.
    """
    path, root, landing = move.source, places.root(), places.landing()
    staged = places.staged_folder() if known else None
    if move.pending is not None:
        # the original may be detached already (#736): nothing is taken back until the disk has said
        return "a step a crash interrupted is unsettled, so the copy was left in place"
    if copied and not known:
        return "where the copy is staged could not be read, so it was left in place"
    if path is None or root is None or landing is None or (move.staged is not None and places.temporary() is None):
        return "a root is not mapped on this machine, so the copy was left in place"
    if places.ends(presence).offline(DESTINATION_SIDE) is not None:
        # kept, so whoever clears the row later can still have it removed
        return "the destination does not answer, so nothing there was removed"
    destination = landing.parent
    empty = move.reservation is not None and move.reservation.holds_only_itself(destination, move.new_name)
    if (copied or (staged is not None and staged.exists()) or not empty) and presence(path) is Presence.GONE:
        # only ever taken back beside a whole original: with that gone, the copy may be all there is (#736);
        # a reservation holding nothing but itself is given back all the same (#744)
        return "the original is gone, so the copy was left in place"
    return None


# the move, where it is, where it says so, and the answers its caller read first: grouping them would only move the list
def take_back(  # pylint: disable=too-many-arguments
    move: TakenBackMove,
    places: MovePlaces,
    steps: MoveStepLog,
    *,
    known: bool,
    copied: bool,
    presence: Callable[[Path], Presence],
) -> tuple[LeftBehind, ...]:
    """Take a copy back and give its reservation back, unless something says the copy must stay.

    :param move: the move, its run not working on the copy.
    :param places: where its ends are on this machine.
    :param steps: where what it did is said.
    :param known: whether the folder its copy is staged in could be named (#739).
    :param copied: whether its journal names anything it wrote or made.
    :param presence: how a path is asked whether it is there.
    :returns: what stayed, and why.
    :raises JobFailed: the destination root was unmapped meanwhile.
    :raises OSError: a ``.rehumove`` could not be read or removed, or the reserved folder, empty, would not go: the
        move still holds that place.
    """
    reason = why_left(move, places, known=known, copied=copied, presence=presence)
    if reason is not None:
        where = (places.staged_folder() if known else None) or places.landing() or move.new_name
        return (LeftBehind(str(where), reason),)
    path, root = cast(Path, move.source), places.root_folder()
    if move.reservation is not None and not still_reserved(move, root) and move.staged is None:
        return ()
    left: list[LeftBehind] = []
    if not known:
        # no copy is known of, so its place is given back (#739); the move keeps its staged folder's name, for a later
        # clear to look again
        LOG.warning("%s: where it stages could not be read, so anything staged was left in place.", move.label)
    elif move.staged is not None:
        left.extend(take_back_staged(move, move.staged, places, steps))
    else:
        left.extend(take_back_direct(move, path, places, steps))
    if move.reservation is not None:
        stayed = move.reservation.give_back(root, move.into, move.new_name, move.label, move.trash)
        move.reservation = None
        if stayed is not None and not any(Path(item.path).is_relative_to(stayed.path) for item in left):
            left.append(stayed)
    return tuple(left)


def take_files_back(move: TakenBackMove, copy: VerifiedCopy, absent: list[str]) -> list[LeftBehind]:
    """Remove what the copy put where it was made: what the journal names, then, for a move restored and not
    run again, what a crashed run wrote after the journal was last saved, known by the names the record carries.

    :param move: the move.
    :param copy: its copy.
    :param absent: told what the journal names that was never there.
    :returns: what stayed.
    """
    left = copy.remove_copy(move.journal, absent, move.trash)
    if not move.restored or not copy.holds_strangers(move.trash):
        return left
    named = CopyJournal(list(move.journal.written), list(move.journal.made))
    try:
        copy.name_there(named)
    except (OSError, ValueError) as error:
        LOG.warning("%s: the original could not be listed to know its copy's files by: %s", move.label, error)
        return left
    return copy.remove_copy(named, None, move.trash)


def take_back_direct(
    move: TakenBackMove, record: Path, places: MovePlaces, steps: MoveStepLog
) -> tuple[LeftBehind, ...]:
    """Take back a copy made straight at its place -- one saved before #737.

    :param move: the move.
    :param record: the record, as it is now.
    :param places: where its ends are on this machine.
    :param steps: where what it did is said.
    :returns: what stayed.
    """
    destination = places.destination()  # where the reservation was found again
    absent: list[str] = []
    left = take_files_back(move, places.copy(record), absent)
    if move.journal.written or move.journal.made:
        steps.took_back(move.journal, destination, len(left), absent)
    move.journal = CopyJournal()
    return tuple(left)


def fail_if_gone(
    move: TakenBackMove, places: MovePlaces, copied: bool, presence: Callable[[Path], Presence], error: OSError
) -> None:
    """Fail a staged copy whose original is gone -- deleted, not offline -- keeping the copy, which may be the only one
    left (#737): a refusal it would otherwise be read as would take it back.

    :param move: the move, its run stopped by ``error``.
    :param places: where its ends are on this machine.
    :param copied: whether its journal names anything it wrote or made.
    :param presence: how a path is asked whether it is there.
    :param error: what the phase failed with, both ends answering.
    :raises JobFailed: the original is gone, and the copy holds files.
    """
    path, staged = move.source, places.staged_folder()
    if staged is None or not copied or path is None or presence(path) is not Presence.GONE:
        return
    raise JobFailed(
        f"The original is gone ({path}), so its copy was kept in {staged}: it may be the only one left."
    ) from error


def take_back_staged(
    move: TakenBackMove, staged: StagedCopy, places: MovePlaces, steps: MoveStepLog
) -> tuple[LeftBehind, ...]:
    """Take a staged copy back, by its folder's token (#737). A folder that is not provably the copy's is left as
    found, and the copy is forgotten; one whose files would not go keeps it, for a later clear to try again.

    :param move: the move, its record's path known.
    :param staged: its staged copy.
    :param places: where its ends are on this machine.
    :param steps: where what it did is said.
    :returns: what stayed.
    :raises OSError: the staged ``.rehumove`` could not be read or removed.
    """
    temporary = places.temporary_folder()
    if not (move.journal.written or move.journal.made or staged.folder(temporary).exists()):
        move.staged = None  # named as the move was queued, and never made: there is nothing to say
        return ()
    copy, absent = places.copy(cast(Path, move.source)), list[str]()
    given, left = staged.clear(temporary, move.label, lambda: take_files_back(move, copy, absent), move.trash)
    if given is GivenBack.STAYED:
        return left
    if given is GivenBack.GIVEN and (move.journal.written or move.journal.made):
        steps.took_back(move.journal, staged.folder(temporary), 0, absent)
    move.journal, move.staged = CopyJournal(), None
    return left


def still_reserved(move: TakenBackMove, root: Path) -> bool:
    """Whether the reservation, found again (:func:`~rehuco_core.move_record_reservation.found_again`), still holds the
    move's token; one that does not, or could not be read, is dropped with the journal of a copy made at the place -- a
    staged copy's is the staged folder's.

    :param move: the move, holding a reservation.
    :param root: the destination root's folder.
    :returns: whether the place is still the move's.
    """
    try:
        return bool(found_again(move, root))
    except (JobPaused, JobFailed, OSError) as error:
        LOG.warning("%s: its reservation could not be read, so nothing there was removed: %s", move.label, error)
        move.reservation = None
        if move.staged is None:
            move.journal = CopyJournal()
        return False
