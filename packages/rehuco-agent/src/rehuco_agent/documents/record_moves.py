"""One document's moves to a root's place (#339): a rename at once, or a verified move on the task queue.

**Which is decided up front** ([[mounts-and-storage#safe-move-rename]]). A place on the record's own volume -- the same
local disk, or the same share however it is reached -- is a rename; when the Files page asks for that rename to be
verified (*on a local disk*, *on a network share*), it is a task that verifies before and after, and otherwise it runs
at once, as #579's move in place does. A place on another volume is always a task: a copy, checked against the
record, the original removed only once the copy matched. So is a bucketed place (#680), even an unverified rename: its
buckets are read off the disk, and the folder it crowds split, on the task's thread.

A task's end is told on the document's banner: a failure, or a move that left part of the original behind, as the
rename failures are, and so is a copy whose place could not be reserved as it was queued (#744), which is then not
queued at all. **A copy whose root's file cannot be given the temporary folder's name** (#739) is queued and
failed there and then, its place kept, so a Retry goes on once the cause is fixed. A landing needs no document: the
record is read again where it now is by
:class:`~rehuco_agent.documents.move_landings.MoveLandings` (#633), and a failure is counted in the status bar
whether this document is open or not. Its progress is the Tasks dock's. **A move this document did not queue is told
the same way** -- one the queue restored after a restart, or queued from another view of the record: every unfinished
move of the record is taken up when the document opens, and one queued elsewhere since as it is queued.

**One move per record** (#740, :mod:`~rehuco_agent.documents.pending_move`). A new destination replaces every other move
of the record that has not yet touched the original, whatever it copied and whatever its row's state: the new one is
queued and its place reserved first, then the others go, so a place that cannot be reserved leaves them as they were.
The same destination again does nothing. A move whose record is at its new place already is left to remove the
original, and the new move starts from there. **A move that copied something keeps its copy, its row and its turn** when
the new place is on the copy's volume (#743): it is sent there instead, a failed one going on at once, a paused one
staying paused. A rename in place is no new destination and leaves the move alone.
"""

import logging
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Final

from borco_core.logging import LogScope
from PySide6.QtCore import QObject, Qt, Signal
from rehuco_core import (
    FINISHED_JOB_STATES,
    PRIORITY_URGENT,
    RECORD_MOVE_KIND,
    JobState,
    JobStatus,
    MoveMode,
    MoveRecordJob,
    NewPlace,
    Redirected,
    RootStorage,
    StopRequest,
    TaskQueue,
    inherit_made,
    is_directory_scoped,
    rehu_move_conflict,
    resolve_buckets,
    same_volume,
    storage_of,
)

from ..fields.widgets.place_marker import NO_MARKERS, PlaceMarker
from ..pool_relay import PoolRelay
from ..settings.checksum_settings import shared_checksum_settings
from ..settings.excluded_files_settings import shared_excluded_files_settings
from ..settings.move_settings import MoveSettings, shared_move_settings
from .name_suggestion_model import RootDestination
from .pending_move import (
    PendingMove,
    already_going,
    button_move,
    drop,
    move_of,
    moves_of,
    redirected,
    replaced,
    shown_move,
)
from .rehu_document_model import RehuDocumentModel

LOG: Final = logging.getLogger(__name__)

GIVE_BACK_TIMEOUT: Final = 5.0
"""How long the thread that replaced a move waits for it to give its place back, in seconds: one whose root does not
answer keeps it."""

GIVE_BACK_POLL: Final = 0.02
"""How often it looks, in seconds."""

STOPPING_TIMEOUT: Final = 1.0
"""How long that thread waits for the row of a move it sent elsewhere as its run ended to say how, in seconds."""


def verifies_rename(settings: MoveSettings, folder: Path) -> bool:
    """Whether a rename onto ``folder``'s volume verifies, by its storage: a share's box, or the local disk's.

    :param settings: the move settings.
    :param folder: where the record lands.
    :returns: the box that applies.
    """
    if storage_of(folder) is RootStorage.NETWORK:
        return settings.verify_renamed_network
    return settings.verify_renamed_local


def plan_move(record: Path, into: Path, settings: MoveSettings | None) -> PlaceMarker:
    """What moving ``record`` into ``into`` involves (#649): the one answer a click acts on and the path row draws.

    :param record: the record's path.
    :param into: the folder the record's own entry would land in.
    :param settings: the move settings; ``None`` when there is no queue to move on, so the move is a rename at once,
        unverified.
    :returns: :attr:`PlaceMarker.NETWORK` when the record's folder or ``into`` is on a share, :attr:`PlaceMarker.COPY`
        when they are on different volumes, :attr:`PlaceMarker.VERIFIED` when the move verifies the checksums: a copy
        always, a rename by the box of the storage it lands on.
    """
    left = record.parent.parent if is_directory_scoped(record) else record.parent
    plan = NO_MARKERS
    if RootStorage.NETWORK in (storage_of(left), storage_of(into)):
        plan |= PlaceMarker.NETWORK
    if settings is None:
        return plan
    if not same_volume(left, into):
        return plan | PlaceMarker.COPY | PlaceMarker.VERIFIED
    if verifies_rename(settings, into):
        plan |= PlaceMarker.VERIFIED
    return plan


# the document, the queue, and what is remembered of the record's moves: each a fact of its own
class RecordMoves(QObject):  # pylint: disable=too-many-instance-attributes
    """Moves one document's record to the places the path row offers, and reports what became of each (#339).

    Attached to the queue as a :class:`~rehuco_core.TaskQueueListener`, marshaled onto the GUI thread as
    :class:`~rehuco_agent.documents.checksum_actions.ChecksumActions` is: the engine calls its listeners on whichever
    thread the change happened on.

    A rename is the same record, so its moves still report here; another record loaded in its place (a preview moving
    on) is not, so they stop reporting here and that record's own moves are taken up instead.

    :param model: the document whose record moves.
    :param queue: the app-wide queue a verified move runs on.
    :param parent: optional Qt parent.
    """

    pending_changed = Signal()
    """Fires when the move :attr:`pending` or :attr:`button` names is another, is in another state or says something
    else of it, was asked to stop, or is gone (#740, #741)."""

    class Marshaler(QObject):
        """Carries "a move was queued, changed state or went" across the thread boundary, and nothing else."""

        queue_changed = Signal()
        """Fires when the record's moves may no longer be what was last read."""

        going = Signal(int)
        """Fires with the serial of a move queued, or retried: told apart from its state, which may have failed again
        by the time the GUI thread reads it."""

    def __init__(self, model: RehuDocumentModel, queue: TaskQueue, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.__model: Final = model
        self.__queue: Final = queue
        self.__pending: Final[dict[int, MoveRecordJob]] = {}
        """The record's moves that have not been read back, by serial."""
        self.__read_back: Final[set[int]] = set()
        """The moves whose end was told, so one answered for late is not told twice; a retried one is taken up again."""
        self.__states: Final[dict[int, tuple[JobState, StopRequest | None, str]]] = {}
        """The state each move was last heard in, what it was asked and what it is called, after where it goes: read and
        written only as a listener, under the queue's lock."""
        self.__queueing: RecordMoves.Queueing | None = None
        """The last move handed to a thread of its own to be queued."""
        self.__generation = 0
        """Which record this is, counted up as another is loaded: an answer about the one before is not this one's."""
        self.__shown: PendingMove | None = None
        self.__button: PendingMove | None = None
        self.__reservations: Final[dict[str, tuple[int, MoveRecordJob]]] = {}
        """The record's moves heard of so far that held a place, those gone since among them, by what their reservation
        goes by."""
        self.__marshaler: Final = RecordMoves.Marshaler(self)
        self.__marshaler.going.connect(self.__on_going, Qt.ConnectionType.QueuedConnection)
        self.__marshaler.queue_changed.connect(self.__on_queue_changed, Qt.ConnectionType.QueuedConnection)
        model.path_changed.connect(self.__on_path_changed)  # type: ignore[attr-defined]
        queue.add_listener(self)
        self.__adopt()
        self.__read_moves()

    @property
    def pending(self) -> PendingMove | None:
        """The record's move, as last heard: waiting its turn, under way, or failed and not cleared (#740)."""
        return self.__shown

    @property
    def button(self) -> PendingMove | None:
        """The move the path row's task button stands for, as last heard: :attr:`pending`, else a canceled one whose
        row is not cleared (#741)."""
        return self.__button

    def button_status(self) -> JobStatus | None:
        """The row of :attr:`button` as the queue has it now, its progress too, which :attr:`pending_changed` never
        tells of (#742).

        :returns: it, or ``None`` when there is no such move or its row is gone.
        """
        if self.__button is None:
            return None
        serial = self.__button.status.serial
        return next((status for status in self.__queue.jobs() if status.serial == serial), None)

    def reserved(self, token: str) -> bool:
        """Whether a reservation is one of this record's own moves', and keeps nothing from the record (#741): choosing
        the place of a move in the queue replaces it, and one gone gives its place back on a thread of its own, a
        little after its row went. One cleared with its copy kept keeps the place.

        :param token: what the reservation goes by.
        :returns: whether the record can be sent there all the same.
        """
        if token not in self.__reservations:
            return False
        serial, job = self.__reservations[token]
        return self.__queue.job(serial) is job or job.takes_back or job.partial is None

    def leaving(self, place: RootDestination) -> bool:
        """Whether the pending move takes the record somewhere other than the folder ``place`` is in: a rename to
        ``place`` is then made where the record is, since it is no new destination and its bucket is about to be left.

        :param place: where a rename would put the record, in its new name's bucket.
        :returns: ``False`` with no move pending, or one that is itself such a rename, which a new name replaces;
            ``True`` for a record that has landed, whose move has only its original's remainder to see to.
        """
        queueing = self.__being_queued()
        if queueing is not None:
            return not queueing.beside(place)
        return self.__shown is not None and (self.__shown.landed or not self.__shown.goes_beside(place))

    def __being_queued(self) -> RecordMoves.Queueing | None:
        """The last move asked for, while its thread is still queuing it."""
        queueing = self.__queueing
        return queueing if queueing is not None and queueing.thread.is_alive() else None

    def detach(self) -> None:
        """Stop listening, for a document being closed; its moves go on, in the Tasks dock."""
        self.__queue.remove_listener(self)
        self.__pending.clear()

    def __adopt(self) -> None:
        """Take up every unfinished move of this record in the queue that is not yet."""
        for move in moves_of(self.__queue, self.__model.path):
            if not move.stopped and move.status.serial not in self.__pending:
                self.__pending[move.status.serial] = move.job  # pylint: disable=unsupported-assignment-operation
                self.__read_back.discard(move.status.serial)

    def __refresh(self) -> None:
        """Read the record's move again, and say so when it is another or in another state."""
        before = RecordMoves.__named(self.__shown), RecordMoves.__named(self.__button)
        self.__read_moves()
        if before != (RecordMoves.__named(self.__shown), RecordMoves.__named(self.__button)):
            self.pending_changed.emit()

    def __read_moves(self) -> None:
        """Read the record's move, and the one its button stands for, off the queue."""
        moves = moves_of(self.__queue, self.__model.path)
        self.__shown, self.__button = shown_move(moves), button_move(moves)
        for move in moves:
            if move.job.reservation is not None:
                # pylint: disable-next=unsupported-assignment-operation
                self.__reservations[move.job.reservation.token] = move.status.serial, move.job

    @staticmethod
    def __named(move: PendingMove | None) -> tuple[int, str, JobState, StopRequest | None, str | None] | None:
        """What of a move its change is told by.

        :param move: the move.
        :returns: its serial, its label, its state, what it was asked and its message, or ``None`` for none.
        """
        if move is None:
            return None
        status = move.status
        return status.serial, status.label, status.state, status.stop_requested, status.message

    def __on_path_changed(self, _path: Path | None) -> None:
        """Let go of the moves of a record another was loaded in place of, and take up the new record's.

        :param _path: the model's new path; unused.
        """
        if self.__model.loading:
            self.__pending.clear()
            self.__reservations.clear()
            self.__queueing = None
            self.__generation += 1
            self.__adopt()
        self.__refresh()

    def move(self, place: RootDestination) -> None:
        """Move the record to ``place``: a rename at once, or a move on the queue, in place of every other move of the
        record that has not yet touched the original (#740).

        :param place: the place, as the path row offered it.
        """
        path = self.__model.path
        if path is None or place.here:
            return
        target = f"{place.label}: {Path(place.shown)}"
        moves, queueing = moves_of(self.__queue, path), self.__being_queued()
        old = replaced(moves)
        # while one is being queued the last one asked for is the record's move, whatever the queue holds so far
        asked = already_going(moves, place) is not None if queueing is None else queueing.is_headed_to(place)
        if asked:
            LOG.info("%s is already moving to %s; nothing was queued.", self.__model.label, target)
            return
        settings = shared_move_settings()
        plan = plan_move(path, place.into, settings)
        # a bucketed place is always a task (#680): its buckets are read off the disk, and the folder it crowds split,
        # on the task's thread, never here; so is any place while a move is being queued, to come after it
        if PlaceMarker.VERIFIED not in plan and not place.bucketed and queueing is None:
            if self.__model.move_in_root(place.into, place.name, place.source_root):
                drop(self.__queue, old)
            return
        if not self.__model.prepare_move(target):
            return
        self.__enqueue(place, target, settings, MoveMode.COPY if PlaceMarker.COPY in plan else MoveMode.RENAME)

    def __enqueue(self, place: RootDestination, target: str, settings: MoveSettings, mode: MoveMode) -> None:
        """Queue the move on a thread of its own, in place of the record's other moves; a copy reserves its place as it
        is queued (#744).

        :param place: the place.
        :param target: how the place reads.
        :param settings: the move settings, captured into the job.
        :param mode: a rename or a copy.
        """
        path = self.__model.path
        checksums = shared_checksum_settings()
        job = MoveRecordJob(
            path,
            source_root=place.source_root_id,
            destination_root=place.root_id,
            into=place.relative.parent,
            new_name=place.name,
            bucketed=place.bucketed,
            mode=mode,
            check_source=settings.verify_original_before_copy,
            check_renamed=verifies_rename(settings, place.into),
            create_if_missing=checksums.create_missing_on_verify,
            remove_empty_folders=settings.remove_empty_folders,
            algorithm=checksums.algorithm,
            excluded_patterns=shared_excluded_files_settings().excluded_file_patterns,
            label=f"Move to {target} - {self.__model.label}",
            record_id=self.__model.document.id,
        )
        if mode is MoveMode.RENAME:
            job.priority = PRIORITY_URGENT  # within one volume, usually over at once (#766)
        # a copy reads a disk that may be a share that does not answer, and a rename must not overtake one being queued
        generation = self.__generation
        answer = RecordMoves.Answer(
            PoolRelay.instance(), self, partial(self.__queued, generation), partial(self.__told, generation)
        )
        before = None if self.__queueing is None else self.__queueing.thread
        arguments = (answer, self.__queue, job, path, place, before)
        thread = threading.Thread(target=RecordMoves.__reserve, args=arguments, name="move-reserve", daemon=True)
        self.__queueing = RecordMoves.Queueing(thread, place)
        thread.start()

    @dataclass(frozen=True, slots=True)
    class Queueing:
        """A move being queued on a thread of its own.

        :param thread: the thread.
        :param place: where the move goes.
        """

        thread: threading.Thread
        place: RootDestination

        def is_headed_to(self, place: RootDestination) -> bool:
            """Whether it goes to ``place``.

            :param place: the place asked for.
            :returns: whether it is the same one.
            """
            return (self.place.root_id, self.place.relative) == (place.root_id, place.relative)

        def beside(self, place: RootDestination) -> bool:
            """Whether it goes into the folder ``place`` is in.

            :param place: a place.
            :returns: whether the two differ by the name at most.
            """
            return (self.place.root_id, self.place.relative.parent) == (place.root_id, place.relative.parent)

    @dataclass(frozen=True, slots=True)
    class Answer:
        """Where a copy queued on a thread of its own answers: through the relay, on the GUI thread.

        :param relay: the application's relay.
        :param owner: the moves the answer is for.
        :param queued: takes up the move queued.
        :param told: tells the banner why it was not, or what it left.
        """

        relay: PoolRelay
        owner: QObject
        queued: Callable[[int, MoveRecordJob], None]
        told: Callable[[str], None]

        def tell(self, reason: str) -> None:
            """Say something on the banner, or in the log when the document is gone.

            :param reason: the sentence.
            """
            self.relay.post(self.owner, self.told, reason, orphaned=partial(LOG.warning, "%s", reason))

    # the thread's whole world: it must not reach for an owner that may be gone
    @staticmethod
    def __reserve(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        answer: RecordMoves.Answer,
        queue: TaskQueue,
        job: MoveRecordJob,
        path: Path,
        place: RootDestination,
        before: threading.Thread | None,
    ) -> None:
        """Queue a move and reserve a copy's place, on a thread of its own, inside the record's log scope: the job held
        still meanwhile (:meth:`~rehuco_core.MoveRecordJob.reserving`), so its run waits and no split moves a folder. A
        place that cannot be reserved leaves nothing queued, and the banner says why.

        **The record's other moves are dropped here** (#740): the ones holding the very place first, since it cannot
        be reserved until they gave it back; the rest once the new move holds its place, so a place that cannot be
        reserved leaves them as they were.

        :param answer: where to answer.
        :param queue: the queue.
        :param job: the move, built on the GUI thread.
        :param path: the record's ``.rehu`` file.
        :param place: where the move goes.
        :param before: the thread queuing the move asked for before this one, waited for so the last one asked for wins.
        """
        if before is not None:
            before.join()
        serial: int | None = None
        refused: str | None = None
        old: tuple[PendingMove, ...] = ()
        dropped = False
        try:
            with LogScope.open(path):
                # before the new move's hold: a running move may need the buckets' guard to come to where it can answer
                if RecordMoves.__redirect(answer, queue, job, place):
                    return
                RecordMoves.__clear(queue, job, place)
                with job.reserving():
                    moves = moves_of(queue, job.source)
                    if RecordMoves.__joined_move(queue, moves, place, job):
                        return
                    old = replaced(moves)
                    refused = RecordMoves.__taken(job, place) if old and job.mode is MoveMode.RENAME else None
                    if refused is None:
                        serial = queue.enqueue(job)
                        refused = job.reserve_queued(partial(queue.keep, serial))
                    if serial is not None and refused is not None:
                        # under the hold: its run, were it started, sees the cancel before anything
                        queue.remove(serial)
                        serial = None
                    elif serial is not None:
                        RecordMoves.__replace(queue, serial, job, old)
                        dropped = True
                        unnamed = job.name_queued() if job.mode is MoveMode.COPY else None
                        if unnamed is not None:
                            queue.fail(serial, unnamed)  # one already started asks again, and fails itself
        # a thread of its own: anything escaping would be printed and lost, and the banner never told; a job queued
        # before it stays queued, and reserves its place as it runs -- unless it would move the record a second time
        except Exception as error:  # pylint: disable=broad-exception-caught
            LOG.exception("%s could not reserve its place as it was queued.", job.label)
            refused = str(error)
            if serial is not None and old and not dropped:
                queue.remove(serial)
                serial = None
        if serial is not None:
            answer.relay.post(answer.owner, answer.queued, serial, job)
            # one that was running gives its place back when its run has unwound, however long its copy takes to go
            idle = tuple(move for move in old if move.status.state is not JobState.RUNNING)
            for move in RecordMoves.__await_given_back(idle):
                answer.tell(f"{move.status.label} was replaced, but its place stays reserved: {move.job.landing}")
            return
        answer.tell(f"{job.label} was not queued: {refused}")

    @staticmethod
    def __redirect(answer: RecordMoves.Answer, queue: TaskQueue, job: MoveRecordJob, place: RootDestination) -> bool:
        """Send the copy the record's move made to the place asked for, when a rename can take it there, rather than
        have ``job`` make another (#743): the row stays, the record's other moves go, and a failed one is retried. A
        place that cannot be reserved leaves that move as it was, and the banner says why.

        :param answer: where to answer.
        :param queue: the queue.
        :param job: the move that would be queued instead, planned again here when the record landed meanwhile.
        :param place: where it goes.
        :returns: whether the place asked for is dealt with; ``False`` leaves it to ``job``.
        """
        moves = moves_of(queue, job.source)
        kept = None if job.mode is not MoveMode.COPY or already_going(moves, place) else redirected(moves, place)
        if kept is None:
            return False
        serial = kept.status.serial
        RecordMoves.__clear(queue, job, place, kept)
        asked = kept.job.redirect(
            NewPlace(place.root_id, place.relative.parent, place.name, place.bucketed, job.label),
            partial(queue.keep, serial),
        )
        if asked.answer is Redirected.REFUSED:
            where = f"{place.label}: {Path(place.shown)}"
            answer.tell(f"{kept.status.label} keeps its destination; it cannot go to {where}. {asked.reason}")
            return True
        if asked.answer is Redirected.TOO_LATE:
            if kept.arrived and job.source is not None:
                # it landed while it was asked: the new move is planned from where the record is now
                job.source_root = kept.job.destination_root
                left = job.source.parent.parent if is_directory_scoped(job.source) else job.source.parent
                job.mode = MoveMode.RENAME if same_volume(left, place.into) else MoveMode.COPY
            return False
        queue.resync_label(serial)
        drop(queue, tuple(move for move in replaced(moves_of(queue, job.source)) if move.status.serial != serial))
        if asked.idle and RecordMoves.__stopped_state(queue, serial) is JobState.FAILED:
            queue.retry(serial)
        return True

    @staticmethod
    def __stopped_state(queue: TaskQueue, serial: int) -> JobState | None:
        """The state of a move that was not running as it was sent elsewhere: one whose run had just ended may read as
        running still, for an instant.

        :param queue: the queue.
        :param serial: its serial.
        :returns: the state; running for one that started since, and ``None`` for one whose row is gone.
        """
        until = time.monotonic() + STOPPING_TIMEOUT
        while True:
            state = next((status.state for status in queue.jobs() if status.serial == serial), None)
            if state is not JobState.RUNNING or time.monotonic() >= until:
                return state
            time.sleep(GIVE_BACK_POLL)

    @staticmethod
    def __joined_move(
        queue: TaskQueue, moves: tuple[PendingMove, ...], place: RootDestination, job: MoveRecordJob
    ) -> bool:
        """Lower the number of the move already taking the record to ``place``, which adds no row (#766).

        :returns: whether there was one.
        """
        going = already_going(moves, place)
        if going is None:
            return False
        queue.lower_priority(going.status.serial, job.priority)
        LOG.info("%s is already in the task queue; it was not queued again.", job.label)
        return True

    @staticmethod
    def __clear(queue: TaskQueue, job: MoveRecordJob, place: RootDestination, kept: PendingMove | None = None) -> None:
        """Drop the record's moves that hold the place a new one goes to, or a folder it is inside, and wait for each
        to give it back: called before the new move's hold, which their undoing needs.

        :param queue: the queue.
        :param job: the new move.
        :param place: where it goes.
        :param kept: the move sent there instead, which stays; ``None`` for none.
        """
        moves = [move for move in replaced(moves_of(queue, job.source)) if kept is None or move.job is not kept.job]
        stale = tuple(move for move in moves if move.in_the_way(place) and not (move.going and move.goes_to(place)))
        drop(queue, stale)
        RecordMoves.__await_given_back(stale)

    @staticmethod
    def __replace(queue: TaskQueue, serial: int, job: MoveRecordJob, old: Sequence[PendingMove]) -> None:
        """Drop the moves a new one, queued and holding its place, replaces; called under its hold. The folders each
        made on the way to its place, which the new one's is inside, become the new one's to give back
        (:func:`~rehuco_core.inherit_made`): left to the old move, they would stay, empty, were the new one canceled.

        :param queue: the queue.
        :param serial: the new move's serial.
        :param job: the new move.
        :param old: the record's other moves.
        """
        beside = [move.job for move in old if move.job.destination_root == job.destination_root]
        if any([inherit_made(job, other) for other in beside]):  # pylint: disable=use-a-generator  # each is asked
            queue.keep(serial)
        drop(queue, old)

    @staticmethod
    def __taken(job: MoveRecordJob, place: RootDestination) -> str | None:
        """Why a rename could not be made where it goes, asked before it replaces a move: it reserves nothing, so it
        would only find out as it runs, the old move gone. Called under the hold its buckets are read in.

        :param job: the rename.
        :param place: where it goes.
        :returns: the sentence, or ``None`` when nothing is in the way.
        :raises OSError: a folder of the place could not be read.
        """
        resolved = resolve_buckets(place.root, place.relative, place.bucketed)
        record, into = job.source, place.root.joinpath(*resolved.relative.parent.parts)
        if record is None or rehu_move_conflict(record, into, place.name) is None:
            return None
        return f'"{place.name}" already exists in {into}.'

    @staticmethod
    def __await_given_back(replaced: Sequence[PendingMove]) -> tuple[PendingMove, ...]:
        """Wait for the moves just replaced to give their places back, which each does on a thread of its own, so the
        first place chosen again at once -- its move queued after this thread -- is not found taken by its own old move.

        :param replaced: the moves dropped.
        :returns: those that still hold their place, their root not answering.
        """
        until = time.monotonic() + GIVE_BACK_TIMEOUT
        while holding := tuple(move for move in replaced if move.job.reservation is not None):
            if time.monotonic() >= until:
                break
            time.sleep(GIVE_BACK_POLL)
        return holding

    def __queued(self, generation: int, serial: int, job: MoveRecordJob) -> None:
        """Take up a move just queued (GUI thread), unless another record was loaded meanwhile.

        :param generation: the record it was queued for.
        :param serial: its serial.
        :param job: the move.
        """
        if generation == self.__generation and serial not in self.__read_back:
            self.__pending[serial] = job  # pylint: disable=unsupported-assignment-operation
        self.__on_queue_changed()  # it may have finished already, its news posted before it was ours

    def __told(self, generation: int, reason: str) -> None:
        """Say on the banner why a move was not queued, or what it left (GUI thread); in the log alone once another
        record was loaded.

        :param generation: the record it is about.
        :param reason: the sentence.
        """
        if generation == self.__generation:
            self.__model.move_failed(reason)
        else:
            LOG.warning("%s", reason)

    # region TaskQueueListener -- only a move queued, changing state or going is news here

    def job_enqueued(self, status: JobStatus, index: int) -> None:
        """See :class:`~rehuco_core.TaskQueueListener`."""
        del index
        self.__hear(status)

    def job_updated(self, status: JobStatus) -> None:
        """See :class:`~rehuco_core.TaskQueueListener`; called on the engine's thread, so it only wakes the GUI's."""
        self.__hear(status)

    def __hear(self, status: JobStatus) -> None:
        """Wake the GUI thread for a move in a state it was not last heard in, asked to stop since, or sent elsewhere
        (#743): its progress alone is no news.

        :param status: the row, as the engine reported it.
        """
        moves = status.kind == RECORD_MOVE_KIND or status.serial in self.__pending
        before, heard = self.__states.get(status.serial), (status.state, status.stop_requested, status.label)
        if moves and before != heard:
            self.__states[status.serial] = heard  # pylint: disable=unsupported-assignment-operation
            if status.state not in FINISHED_JOB_STATES and (before is None or before[0] in FINISHED_JOB_STATES):
                self.__marshaler.going.emit(status.serial)
            self.__marshaler.queue_changed.emit()

    def jobs_reordered(self, serials: Sequence[int]) -> None:
        """See :class:`~rehuco_core.TaskQueueListener`."""
        del serials

    def jobs_removed(self, serials: Sequence[int]) -> None:
        """See :class:`~rehuco_core.TaskQueueListener`."""
        for serial in serials:
            self.__states.pop(serial, None)
        self.__marshaler.queue_changed.emit()

    def queue_paused_changed(self, paused: bool) -> None:
        """See :class:`~rehuco_core.TaskQueueListener`."""
        del paused

    # endregion

    def __on_going(self, serial: int) -> None:
        """Take up a move queued elsewhere, or retried, when it is this record's (GUI thread), however it is by now.

        :param serial: its serial.
        """
        job = move_of(self.__queue, serial, self.__model.path)
        if job is not None:
            self.__pending[serial] = job  # pylint: disable=unsupported-assignment-operation
            self.__read_back.discard(serial)

    def __on_queue_changed(self) -> None:
        """Read the queue again, on the GUI thread: each move of ours that finished, a failure or one that left
        something behind going on the banner, then the record's move as it is now."""
        statuses = {status.serial: status for status in self.__queue.jobs()}
        for serial, job in list(self.__pending.items()):
            status = statuses.get(serial)
            if status is None or status.state not in FINISHED_JOB_STATES:
                continue
            del self.__pending[serial]  # pylint: disable=unsupported-delete-operation
            self.__read_back.add(serial)
            if status.state is JobState.FAILED:
                self.__model.move_failed(f"{status.label} failed: {self.__reason(status.message or '')}")
            elif status.state is JobState.DONE and job.outcome is not None and not job.outcome.clean:
                self.__model.move_failed(job.outcome.summary)
        self.__refresh()

    @staticmethod
    def __reason(message: str) -> str:
        """The sentence a failed move's row carries, without the type of the error a run raised; a move refused before
        it ran carries the sentence alone.

        :param message: the row's message.
        :returns: the sentence.
        """
        kind, _, sentence = message.partition(": ")
        return sentence if sentence and kind.isidentifier() else message
