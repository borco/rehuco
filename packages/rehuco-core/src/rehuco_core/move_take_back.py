"""A canceled or refused copy taken back, while its original is whole, and its reservation given back (#744,
[[mounts-and-storage#safe-move-rename]]).

**A staged copy goes whole, by its folder's token** (#737): everything in a folder holding the token is the copy's,
what a crashed run wrote after its last save included. **A copy made straight at its place** -- one saved before #737
-- goes as far as its journal names it (#736), and only while its reservation still holds the move's token. **Nothing
is taken back** while a step a crash interrupted is unsettled, through a destination that does not answer, or beside
an original that is gone: the copy may then be all there is.

Split from :mod:`~rehuco_core.move_record_job`, whose module is at pylint's line cap. It works on the move's own members
(:class:`TakenBackMove`), as the job has them.
"""

import logging
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final, Protocol

from borco_core import Presence

from .move_ends import DESTINATION_SIDE
from .move_pending import PendingStep
from .move_places import MovePlaces
from .move_record_reservation import ReservedMove, found_again
from .move_reservation import GivenBack
from .move_step_log import MoveStepLog
from .staged_copy import StagedCopy
from .tasks import JobFailed, JobPaused
from .verified_copy import CopyJournal

LOG: Final = logging.getLogger(__name__)


# the move's own members, one for one: a protocol so this module never imports the job it serves
# pylint: disable-next=too-few-public-methods
class TakenBackMove(ReservedMove, Protocol):
    """What of a move taking its copy back reads and follows, beside its reservation's members."""

    pending: PendingStep | None

    @property
    def source(self) -> Path | None:
        """The record, as it is now."""


# the move, where it is, where it says so, and the four answers its caller read first: grouping them would only move
# the list
def take_back(  # pylint: disable=too-many-arguments
    move: TakenBackMove,
    places: MovePlaces,
    steps: MoveStepLog,
    *,
    known: bool,
    reserved: bool,
    copied: bool,
    presence: Callable[[Path], Presence],
) -> None:
    """Take a copy back and give its reservation back, unless something says the copy must stay; say why it stays.

    :param move: the move, its run not working on the copy.
    :param places: where its ends are on this machine.
    :param steps: where what it did is said.
    :param known: whether the folder its copy is staged in could be named (#739).
    :param reserved: whether it holds a reservation it may give back.
    :param copied: whether its journal names anything it wrote or made.
    :param presence: how a path is asked whether it is there.
    """
    if move.pending is not None:
        # the original may be detached already (#736): nothing is taken back until the disk has said
        LOG.warning("%s: a step a crash interrupted is unsettled, so its copy was left in place.", move.label)
        return
    if copied and not known:
        LOG.warning("%s: where its copy is staged could not be read, so it was left in place.", move.label)
        return
    path, root = move.source, places.root()
    if path is None or root is None:
        LOG.warning("%s: a root is not mapped here, so the canceled move's copy was left in place.", move.label)
        return
    destination, staged = root.joinpath(*move.into.parts), places.staged_folder() if known else None
    where = destination if staged is None else staged
    if places.ends(presence).offline(DESTINATION_SIDE) is not None:
        # kept, so whoever clears the row later can still have it removed
        LOG.warning("%s: the destination does not answer, so the copy in %s was left in place.", move.label, where)
        return
    held = move.reservation
    empty = held is not None and held.holds_only_itself(destination, move.new_name)
    if (copied or (staged is not None and staged.exists()) or not empty) and presence(path) is Presence.GONE:
        # only ever taken back beside a whole original: with that gone, the copy may be all there is (#736);
        # a reservation holding nothing but itself is given back all the same (#744)
        LOG.warning("%s: the original is gone, so the copy in %s was left in place.", move.label, where)
        return
    if reserved and not still_reserved(move, root) and move.staged is None:
        return
    if not known:
        # no copy is known of, so its place is given back (#739); the move keeps its staged folder's name, for a later
        # clear to look again
        LOG.warning("%s: where it stages could not be read, so anything staged was left in place.", move.label)
    elif move.staged is not None:
        take_back_staged(move, move.staged, places, steps, places.copy(path).absent(move.journal))
    else:
        take_back_direct(move, path, places, steps)
    if move.reservation is not None:
        move.reservation.give_back(root, move.into, move.new_name, move.label)
        move.reservation = None


def take_back_direct(move: TakenBackMove, record: Path, places: MovePlaces, steps: MoveStepLog) -> None:
    """Take back a copy made straight at its place -- one saved before #737 -- as far as its journal names it (#736).

    :param move: the move.
    :param record: the record, as it is now.
    :param places: where its ends are on this machine.
    :param steps: where what it did is said.
    """
    destination = places.destination()  # where the reservation was found again
    absent: list[str] = []
    stayed = places.copy(record).remove_copy(move.journal, absent)
    for line in stayed:
        LOG.warning("Could not remove %s from a canceled move's copy.", line)
    if move.journal.written or move.journal.made:
        steps.took_back(move.journal, destination, len(stayed), absent)
    move.journal = CopyJournal()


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
    move: TakenBackMove, staged: StagedCopy, places: MovePlaces, steps: MoveStepLog, absent: Sequence[str] = ()
) -> None:
    """Take a staged copy back whole, by its folder's token (#737). A folder that is not provably the copy's is left as
    found, and the copy is forgotten; one that would not empty keeps it, for a later clear to try again.

    :param move: the move.
    :param staged: its staged copy.
    :param places: where its ends are on this machine.
    :param steps: where what it did is said.
    :param absent: what the journal names that was never there, and so is not counted as taken back (#736).
    :raises OSError: the staged ``.rehumove`` could not be read or removed; nothing else was removed.
    """
    temporary = places.temporary_folder()
    if not (move.journal.written or move.journal.made or staged.folder(temporary).exists()):
        move.staged = None  # named as the move was queued, and never made: there is nothing to say
        return
    given = staged.clear(places.root_folder(), temporary.name, move.label)
    if given is GivenBack.STAYED:
        return
    if given is GivenBack.GIVEN and (move.journal.written or move.journal.made):
        steps.took_back(move.journal, staged.folder(temporary), 0, absent)
    move.journal, move.staged = CopyJournal(), None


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
