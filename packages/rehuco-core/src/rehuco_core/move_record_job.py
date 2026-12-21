"""Moving a record to another place, as a task-queue job: a verified copy across volumes, a verified rename on one
([[mounts-and-storage#safe-move-rename]], #339).

**Which of the two is decided up front** by the caller (:func:`~rehuco_core.same_volume`): one local volume or one
share is a rename, anything else a copy. A rename the operating system refuses as crossing devices
(:func:`~rehuco_core.is_cross_device`) becomes the copy, so two roots on one share or one disk move at once and nothing
is lost by guessing wrong.

**A copy runs in five phases, each kept**, so a quit, a pause or a crash comes back to the phase it left: the job's
state is written down at every phase change, and before the copy makes its folders or a file record's files, so a move
resumed after a crash finds them in its journal and goes on (#736). The two steps that change the disk before the
queue can say so -- the promote that detaches the original, the rename -- are saved as pending first
(:mod:`~rehuco_core.move_pending`):

1. *source* -- the record must cover every content file (:func:`~rehuco_core.check_move_source`), and is verified when
   the settings ask for it or when it has entries to add;
2. *move* -- the files are copied into the copy's staged folder in the destination root's temporary folder
   (:class:`~rehuco_core.StagedCopy`, #737), resumable per file (:class:`~rehuco_core.VerifiedCopy`);
3. *target* -- the copy is checked against the record, always: the hard rule;
4. *finish* -- on the job's own thread, every file no checksum covers is compared with its copy and copied again where
   it changed; then, inside the rename barrier with its lock held, in one step (:mod:`~rehuco_core.move_promote`): the
   original is checked to be as it was compared -- one listing --, the reservation is cleared, the copy is renamed
   into its place, and the original stops being a record: its ``.rehu`` and ``.checksum`` go, a video playing from it
   lets go first, and everyone holding its paths follows it from where it was straight to where it is;
5. *cleanup* -- back on the job's thread, the rest of the original is removed.

A rename runs *source* (when its setting asks), the rename itself, then *target* (the same setting).

**A copy reserves its place when it is queued** ([[mounts-and-storage#staged-move]], #744), and finds it again as it
runs (:mod:`~rehuco_core.move_record_reservation`). Until the promote the place holds that reservation alone, so no
scan reads a half-made copy as a record; a move saved before #737, its copy made straight at its place, finishes there.

**A move to a bucketed place** ([[mounts-and-storage#buckets]], #680) reads its buckets off the disk as it first
enters *move*, and keeps them once it has files there, so a stopped copy goes on into the same folder; once there, a
*split* phase settles each level it went into (:mod:`~rehuco_core.move_record_buckets`).

**An end that goes away makes the move wait, not fail** (#634): whatever a phase fails with, both ends are asked
whether they answer (:mod:`~rehuco_core.move_ends`), and one that does not makes the move wait, its phase and copy kept.
With both answering, a refusal of the disk fails, a verdict refuses.

**Its destination can change while its copy is kept** (:meth:`MoveRecordJob.redirect`, #743), to another place on the
copy's volume, until the original stops being a record (:mod:`~rehuco_core.move_redirect`).

**A cancel takes the copy back** while the original is whole -- phases 2 to 4, and phase 1 of a retried move, which
starts over with its copy kept -- running or not: a paused job canceled or removed is told
(:meth:`MoveRecordJob.abandon`), and removes its copy from a thread of its own. Whoever cancels may ask for the copy to
be kept (:class:`~rehuco_core.tasks.PartialOutputJob`); one whose destination does not answer is left, said in the log.
**A move that is refused always takes it back**: a copy that did not match its record, an original that changed under
it, a link in the record, a checksum record this build cannot read (#719) -- nothing unverified is left at the
destination. A copy stopped by anything else is kept, to resume from.

**Once the original stopped being a record the cleanup always runs**: the copy verified, so a cancel can take nothing
back and is refused from that step on (#738) -- a job removed in its cleanup phase finishes removing the original. A
rename stays cancelable: a cancel after it skips the check there.

**Job state names each end by its root** -- the root's id and the path under it -- so a queued move survives a restart
and a remapped drive. A record under no root is named by its absolute path, since it has no root to be named by.

**The host** (:class:`~rehuco_core.record_move_host.RecordMoveHost`) is what the app lends a job: where this machine
finds a root, and whether a save of the record is still on its way. The app installs one at startup
(:data:`~rehuco_core.record_move_host.DEFAULT_RECORD_MOVE_HOST`).
"""

import logging
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Any, Final, cast
from uuid import UUID

from borco_core import Presence, presence_of

from .checksum_algorithms import DEFAULT_CHECKSUM_ALGORITHM
from .checksum_record import ChecksumRecordError
from .checksum_reporting import checksum_report_is_clean, checksum_report_summary
from .checksum_trust import DEFAULT_CHECKSUM_TRUST, ChecksumTrust
from .constants import EXCLUDED_FILE_PATTERNS
from .move_cleanup import MoveCleanup
from .move_ends import DESTINATION_SIDE, SAVE_PENDING_RETRY, SOURCE_SIDE, UNSAVED_RETRY, MoveEnds
from .move_left_behind import LeftBehind, Trash, left_behind_text
from .move_owed import OwedPlace
from .move_pending import MoveStep, PendingStep
from .move_phases import COPYING_PHASES, DETACHED_PHASES, MoveMode, MovePhase, landed_phase
from .move_places import MovePlaces
from .move_progress import MoveProgress
from .move_promote import PromoteRefusedError, Promotion, lost_place
from .move_record_buckets import LOCK_HELD_RETRY, READERS_BUSY_RETRY, move_splitter, settle_chain
from .move_record_reservation import found_again, reclaim_place, release_landed, resolve_place
from .move_record_state import SavedMove, captured_move, restored_source, saved_source
from .move_redirect import MoveRedirects, NewPlace, RedirectRequest, checked_mark, give_back_owed
from .move_reservation import MoveReservation
from .move_roots import roots_of_move
from .move_settle import renamed_and_refused, step_taken
from .move_step_log import MoveStepLog, move_label, moved_outcome
from .move_take_back import fail_if_gone, refused_place, remove_left, settle_left, undo_copy
from .move_undo_aside import UndoAside
from .prefix_buckets import BucketChain
from .record_file_lock import RecordFileLock, RecordLockedError, held_for_removal
from .record_move_host import (
    BUCKETS_GUARD,
    DEFAULT_RECORD_MOVE_HOST,
    DESTINATION_UNMAPPED_REASON,
    REPLACED_REASON,
    SOURCE_UNMAPPED_REASON,
    RecordMoveHost,
)
from .rehu_checksums import ChecksumReport, verify_checksums
from .rehu_rename import RenameRefusedError, is_cross_device
from .rehu_screenshot_ordering import Deleter
from .relocation import Relocation
from .rename_coordination import (
    DEFAULT_RENAME_COORDINATOR,
    RenameCoordinator,
    RenameYieldTimeout,
    ResourceLocation,
)
from .resource_scoping import is_directory_scoped
from .staged_copy import StagedCopy
from .tasks import (
    DEFAULT_TASK_JOB_REGISTRY,
    PROGRESS_UNIT_BYTES,
    JobCanceled,
    JobControl,
    JobFailed,
    JobOutcome,
    JobRoot,
    JobWaiting,
    TaskJobBase,
)
from .tc_backups_jobs import DEFAULT_DELETER_PROVIDER
from .verified_copy import (
    CopyJournal,
    SourceChangedError,
    SourceListing,
    VerifiedCopy,
    VerifiedCopyError,
    check_move_source,
    remove_leftovers,
)

LOG: Final = logging.getLogger(__name__)

RECORD_MOVE_KIND: Final = "record-move"
"""What a saved queue spells this job as ([[appendices.task-queue#lifetime]]): a promise once written."""


# a move's members are what it was asked and where it has got; grouping them would put a second shape between the
# enqueuer and the run
# pylint: disable-next=too-many-instance-attributes,too-many-public-methods
class MoveRecordJob(TaskJobBase):
    """One record moved to a place under a root, queued rather than run inline (#339).

    Safely interruptible and resumable: until the *finish* phase's step the original is untouched, a stop keeps what
    was copied, and a cancel removes it again -- running or not.

    :param rehu_path: the record's ``.rehu`` file, or ``None`` for a job about to be handed a saved state.
    :param source_root: the root the record is under, or ``None`` for a record under no root.
    :param destination_root: the root it moves to.
    :param into: the folder its own entry lands in, under the destination root -- without its buckets, for a bucketed
        place.
    :param new_name: its name there.
    :param bucketed: the indices of the levels of ``into / new_name`` put in prefix buckets
        (:attr:`~rehuco_core.Placement.bucketed`, #680); none for a place with no buckets.
    :param mode: a rename or a copy.
    :param check_source: whether a copy verifies the original first (the setting; a copy whose record lacks entries
        verifies it anyway).
    :param check_renamed: whether a rename verifies before and after.
    :param create_if_missing: whether a missing record or missing entries may be made by the source verify.
    :param remove_empty_folders: whether the folders the record left are removed while empty, up to its root.
    :param algorithm: what an entry the source verify adds is recorded under.
    :param excluded_patterns: the globs deciding which files are content.
    :param coordinator: the rename barrier.
    :param trust: where this machine has verified which record.
    :param host: what the app lends this move.
    :param deleter: how an excluded file left in a folder the record left is deleted (#714); the app's provider answers
        when ``None``, a move restored after a restart too.
    :param label: the row's name; derived from the record when ``None``.
    :param record_id: the record's id, which its reservation names (#744); empty when unknown.
    """

    kind = RECORD_MOVE_KIND
    progress_unit = PROGRESS_UNIT_BYTES
    resumes_where_it_stopped = True

    def __init__(  # pylint: disable=too-many-arguments,too-many-locals,too-many-statements
        self,
        rehu_path: Path | None = None,
        *,
        source_root: UUID | None = None,
        destination_root: UUID | None = None,
        into: PurePosixPath = PurePosixPath(),
        new_name: str = "",
        bucketed: tuple[int, ...] = (),
        mode: MoveMode = MoveMode.COPY,
        check_source: bool = True,
        check_renamed: bool = False,
        create_if_missing: bool = False,
        remove_empty_folders: bool = False,
        algorithm: str = DEFAULT_CHECKSUM_ALGORITHM,
        excluded_patterns: tuple[str, ...] = EXCLUDED_FILE_PATTERNS,
        coordinator: RenameCoordinator | None = None,
        trust: ChecksumTrust | None = None,
        host: RecordMoveHost | None = None,
        deleter: Deleter | None = None,
        label: str | None = None,
        record_id: str = "",
    ) -> None:
        super().__init__()
        self.__deleter: Final = deleter
        self.__coordinator: Final = coordinator if coordinator is not None else DEFAULT_RENAME_COORDINATOR
        self.__trust: Final = trust if trust is not None else DEFAULT_CHECKSUM_TRUST
        self.__host: Final[RecordMoveHost] = host if host is not None else DEFAULT_RECORD_MOVE_HOST
        self.__location: ResourceLocation | None = None if rehu_path is None else self.__coordinator.track(rehu_path)
        self.__places: Final = MovePlaces(self, self.__host, self.__coordinator)
        self.__unresolved: PurePosixPath | None = None
        self.source_root = source_root
        self.destination_root = destination_root
        self.into = into
        self.new_name = new_name
        self.bucketed = bucketed
        """The bucketed levels not yet read off the disk; none once :attr:`into` holds the buckets."""
        self.chains: tuple[BucketChain, ...] = ()
        """The buckets the place went into, the innermost first, for the split phase to settle."""
        self.mode = mode
        self.check_source = check_source
        self.check_renamed = check_renamed
        self.create_if_missing = create_if_missing
        self.remove_empty_folders = remove_empty_folders
        self.algorithm = algorithm
        self.excluded_patterns = excluded_patterns
        self.phase = MovePhase.SOURCE
        self.journal = CopyJournal()
        self.verified: tuple[str, ...] = ()
        self.cleanup: MoveCleanup | None = None
        self.leftover: MoveCleanup | None = None
        """The cleanup that could not remove everything, for a retry to run again (#712); ``None`` otherwise."""
        self.pending: PendingStep | None = None
        """The step this move said it was about to take, while a crash could still fall on either side of it (#736):
        set and saved before the step, dropped after it, so only a move restored after a crash comes back with one."""
        self.record_id = record_id
        self.reservation: MoveReservation | None = None
        """The place a copy holds (#744): named before it is made, dropped once given back or the record is there."""
        self.staged: StagedCopy | None = None
        """The folder a copy is staged in (#737), named with the reservation; ``None`` for a rename, and for a copy
        saved before #737, which copies straight to its place."""
        self.root_file: Path | None = None  # the destination's ``.rehuroot``, as last known (#739)
        self.owed: tuple[OwedPlace, ...] = ()  # the places it was sent away from, not given back yet (#743)
        self.checked = ""  # what its checked copy looked like (:func:`~rehuco_core.move_redirect.checked_mark`)
        self.left: tuple[LeftBehind, ...] = ()  # what it left where it was sent away from, or taken back from (#743)
        self.replaced = False  # whether another place was chosen over it: it is never run again (#743)
        self.restored = False  # whether it came back from a saved state and has not gone over its whole copy since
        self.goes_on = False  # whether a retry goes on from the last step, the copy found as it was checked (#743)
        self.__given_up = False
        self.__aside: Final = UndoAside()
        self.__origin: Path | None = None
        """Where the record was, once it left there."""
        self.__outcome: JobOutcome | None = None
        self.__state_lock: Final = threading.Lock()
        self.__steps: Final = MoveStepLog(LOG, lambda: self.label)
        self.__cancel_asked = self.__keep_partial = False
        self.takes_back = False  # whether it was told to remove what it copied, done or not yet (#741)
        self.__working: Final = threading.Lock()
        """Held by a run, and by an idle cancel's undo, so the two never work on the copy at once."""
        self.__redirects: Final = MoveRedirects(self, self.__places, self.__working, self.__saved_source)
        self.label = label or move_label(self.source)

    # region What the queue reads

    # a property over TaskJobBase's plain attribute, as ChecksumJob's is: re-read live, since a rename moves it
    @property
    def source(self) -> Path | None:  # pyright: ignore[reportIncompatibleVariableOverride]
        """The record, **as it is now** -- followed through any rename, and to its new place once moved."""
        return None if self.__location is None else self.__location.path

    @property
    def outcome(self) -> JobOutcome | None:
        """Where the record went, and what of the original could not be removed; ``None`` before a run finished."""
        return self.__outcome

    @property
    def roots(self) -> tuple[JobRoot, ...]:
        """The roots at its ends (:class:`~rehuco_core.tasks.RootedTaskJob`, #772)."""
        return roots_of_move(self)

    @property
    def destination(self) -> Path | None:
        """The folder the record's own entry lands in, as this machine finds it; ``None`` when its root is
        unmapped."""
        root = self.__places.root()
        return None if root is None else root.joinpath(*self.into.parts)

    @property
    def origin(self) -> Path | None:
        """Where the record was before this move (#712): followed while it is still there, fixed once it left; ``None``
        for a move that left and does not know from where, as one saved before this was written down. Reads no file."""
        if self.__origin is not None:
            return self.__origin
        return None if self.__moved() else self.source

    @property
    def landing(self) -> Path | None:
        """Where the record goes (#712): its folder for a folder record, the folder its files go in for a file record;
        ``None`` when the destination root is unmapped. **Once it moved, where the record is**: its folder, or a file
        record's ``.rehu`` -- followed, since a bucket split or a rename may have taken it on from the place the move
        named. Reads no file."""
        path, destination = self.source, self.destination
        if path is not None and self.__moved():
            return path.parent if is_directory_scoped(path) else path
        if path is None or destination is None:
            return None
        return destination / self.new_name if is_directory_scoped(path) else destination

    def __moved(self) -> bool:
        """Whether the record left its original place: a copy's original detached, or the rename done."""
        return self.phase in DETACHED_PHASES or (self.mode is MoveMode.RENAME and self.phase is MovePhase.TARGET)

    @property
    def partial(self) -> Path | None:
        """Where a copy's files are while the original is whole and the copy is not taken back: its staged folder
        (#737), or :attr:`landing` for a copy saved before; ``None`` otherwise. Reads no file."""
        if not self.__holds_a_copy():
            return None
        return self.landing if self.staged is None else self.__places.staged_folder()

    def __holds_a_copy(self) -> bool:
        """Whether a copy wrote or made anything it can still take back: the original is whole."""
        return (
            self.mode is MoveMode.COPY
            and self.phase in COPYING_PHASES
            and bool(self.journal.written or self.journal.made)
        )

    def keep_partial(self, keep: bool) -> None:
        """Say whether a cancel leaves the copy where it is rather than taking it back; a refusal takes it back
        regardless.

        :param keep: ``True`` to leave it.
        """
        with self.__state_lock:
            self.__keep_partial, self.takes_back = keep, not keep

    @property
    def trash(self) -> Trash:
        """The files that keep no folder this move made: what an operating system drops there, whatever else the
        user leaves out of a record's content."""
        deleter = self.__deleter if self.__deleter is not None else DEFAULT_DELETER_PROVIDER.resolve()
        return Trash(EXCLUDED_FILE_PATTERNS, deleter)

    @property
    def left_behind(self) -> str | None:
        """What it left behind, for its failed or canceled row (:class:`~rehuco_core.tasks.LeavingTaskJob`, #743)."""
        return left_behind_text(self.left) if self.left else None

    def watch_left(self, told: Callable[[], None]) -> None:
        """Hear whom to tell once a thread of its own has taken the copy back: ``told``, called there."""
        self.__aside.watch(told)

    @property
    def undoing(self) -> bool:
        """Whether a thread of its own is still taking its copy or its place back."""
        return self.__aside.running

    @property
    def retryable(self) -> bool:
        """Whether a retry does anything worth doing (#743): not once another place was chosen over this move, which
        would take the record there again, nor for one done with only something it left elsewhere to say."""
        return not self.replaced and not (self.phase is MovePhase.DONE and self.left and self.leftover is None)

    def discard_partial(self) -> None:
        """Take a kept copy back on a thread of its own: this job's failed or canceled row is being cleared."""
        self.takes_back = self.__given_up = True
        self.__aside.start(self.__undo_copy)

    def release(self) -> None:
        """Give the reservation back on a thread of its own: this job's finished row was cleared
        (:class:`~rehuco_core.tasks.ReleasableTaskJob`, #744). A copy kept at the place keeps it too."""
        self.__aside.start(self.__release)

    def __release(self) -> None:
        """Give back a reservation no copy is in; one holding a kept copy stays with it."""
        if not self.__holds_a_copy():
            self.__undo_copy()

    @contextmanager
    def reserving(self) -> Iterator[None]:
        """Hold this move still for its enqueuer (#744): its run waits, and no split moves a folder, while the place is
        read, the job queued and saved, and the place reserved (:meth:`reserve_queued`).

        :returns: the hold, released on leaving.
        """
        with self.__working, BUCKETS_GUARD:
            yield

    def reserve_queued(self, keep: Callable[[], bool]) -> str | None:
        """Reserve a copy's place for the queue that just took it, inside :meth:`reserving`: read its buckets, have
        ``keep`` save the state naming the reservation, then make it ([[mounts-and-storage#staged-move]] step 1).

        :param keep: has the queue written down with this job as it is now; ``False`` when it could not be.
        :returns: ``None`` once reserved, or for a rename, which reserves nothing; else why the place could not be --
            taken, its root not answering, the queue not saved -- with nothing made.
        """
        if self.mode is not MoveMode.COPY:
            return None
        claim = partial(self.__keep, keep)
        return refused_place(self, self.__places, self.__path, self.__saved_source, claim, presence_of)

    def name_queued(self) -> str | None:
        """Name the root's temporary folder in its file for a copy just queued and reserved, inside :meth:`reserving`
        (#739).

        :returns: ``None`` once named, else why the copy cannot go on; its reservation stays.
        """
        return self.__places.name_refused()

    def validate(self) -> str | None:
        """Say whether this move can still start: whether the record is there, and a look at the roots. A record whose
        share or drive does not answer may start, so its run can wait for it.

        :returns: ``None`` when it can, else why not.
        """
        if self.replaced:
            return REPLACED_REASON  # restored from a crash before its row went: it must not move the record (#743)
        path = self.source
        if path is None:
            if self.__unresolved is not None:
                return SOURCE_UNMAPPED_REASON
            return "This task has no record."
        gone = self.phase is not MovePhase.DONE and presence_of(path) is Presence.GONE
        if gone and self.__places.taken(path, presence_of) is False:
            return f"The record no longer exists: {path}"
        if self.destination is None:
            return DESTINATION_UNMAPPED_REASON
        return None

    def reset(self) -> None:
        """Start a retried move from its first phase, keeping what a copy wrote, which the copy itself re-checks; one
        whose original already stopped being a record goes on from there, and one done but for what its cleanup could
        not remove goes back to removing that, and only that (#712)."""
        super().reset()
        with self.__state_lock:
            self.__cancel_asked = self.__keep_partial = self.takes_back = self.__given_up = False
        self.__outcome = None
        goes_on, self.goes_on = self.goes_on, False
        if self.leftover is not None:
            self.cleanup, self.leftover, self.phase = self.leftover, None, MovePhase.CLEANUP
        elif self.phase not in DETACHED_PHASES and not goes_on:
            self.phase = MovePhase.SOURCE

    @property
    def cancelable(self) -> bool:
        """Whether a cancel can still take anything back: not once a copy's original stopped being a record (#738)."""
        return super().cancelable and not (self.mode is MoveMode.COPY and self.phase in DETACHED_PHASES)

    @property
    def can_give_way(self) -> bool:
        """Whether a job of priority 0 stops it now: only while a copy copies its files (#763,
        [[appendices.task-queue#priority]]); every other step runs to its end, since a check stopped starts over."""
        return self.mode is MoveMode.COPY and self.phase is MovePhase.MOVE

    def cancel(self) -> bool:
        """Record the cancel; the run it stops takes the copy back on its way out.

        :returns: ``False`` past the point of no return, nothing recorded.
        """
        with self.__state_lock:  # over both, so a run obeying the cancel at once finds it noted
            taken = super().cancel()
            self.__cancel_asked = self.__cancel_asked or taken
            return taken

    def abandon(self) -> None:
        """Take the copy back -- or, past that point, finish removing the original -- on a thread of its own: the
        queue canceled or removed this job while it was not running, and will never run it again
        (:class:`~rehuco_core.tasks.AbandonableTaskJob`)."""
        self.__given_up = True
        self.__aside.start(self.__give_up)

    def __give_up(self) -> None:
        """What a job given up on while idle still owes: its copy taken back while the original is whole, unless it
        was asked to be kept; the original's leftovers removed once it is not, as far as its share lets them. Which of
        the two a move restored after a crash owes is read off the disk first (#736)."""
        with self.__working:
            try:
                self.__settle()
            except (JobWaiting, JobFailed, OSError) as unsettled:
                LOG.warning("%s: given up on, and nothing of it was removed. %s", self.label, unsettled)
                self.left = (*self.left, LeftBehind(str(self.partial or self.landing or self.new_name), str(unsettled)))
                return
        if self.phase is not MovePhase.CLEANUP:
            with self.__state_lock:
                keep = self.__keep_partial
            if not keep:
                self.__undo_copy()
            return
        with self.__working:
            try:
                self.__clean_up()
            except JobWaiting as waiting:
                LOG.warning("%s: given up on; what is left of the original stays. %s", self.label, waiting.reason)
                return
            self.phase = MovePhase.DONE

    def resume(self) -> bool:
        """Drop the pending request, a cancel included; but not one another place was chosen over (#743), nor one
        already obeyed, whose run takes the copy back on its way out (#769).

        :returns: see :meth:`~rehuco_core.tasks.TaskJobBase.resume`.
        """
        if self.replaced:
            return False
        with self.__state_lock:
            self.__cancel_asked &= not (taken_back := super().resume())  # kept for a cancel too late to take back
            return taken_back

    @property
    def redirectable(self) -> bool:
        """Whether it has a staged copy that can still be sent elsewhere (#743): not once canceled or
        detached, nor with a crash's step unsettled. Reads no file."""
        with self.__state_lock:
            given_up = self.__given_up or self.__cancel_asked
        return not given_up and self.staged is not None and self.pending is None and self.__holds_a_copy()

    def redirect(self, place: NewPlace, keep: Callable[[], bool]) -> RedirectRequest:
        """Send this move's copy to another place on the copy's volume, and wait until that is done, or refused (#743):
        here while the move is not running, else by its run at its next checkpoint. Never called on the GUI thread, nor
        with :data:`~rehuco_core.BUCKETS_GUARD` held.

        :param place: the place.
        :param keep: has the queue written down with this job as it is now.
        :returns: what became of it.
        """
        return self.__redirects.redirect(place, keep)

    def checkpoint(self) -> None:
        """Yield, as :meth:`~rehuco_core.tasks.TaskJobBase.checkpoint` does; then go elsewhere, when asked to (#743)."""
        super().checkpoint()
        self.__redirects.serve_waiting()

    # endregion

    # region Running

    def run(self, control: JobControl) -> None:
        """Move the record, phase by phase, from the phase it was left in.

        :param control: the engine's face to this job.
        :raises JobPaused: asked to, or the place leads into a folder split where its layout has no buckets.
        :raises JobWaiting: an end of the move does not answer, a save of the record has not landed, another process
            holds its lock, or a reader did not let go of it in time.
        :raises VerifiedCopyError: with both ends answering, the record cannot be checked or holds a link, the original
            did not verify, or the copy did not; a copy's files are removed on the way out.
        :raises JobCanceled: canceled; a copy's files are removed on the way out, unless asked to be kept.
        :raises JobFailed: a root is not mapped on this machine, a checksum record this build cannot read, or a place
            inside the record's own folder.
        :raises OSError: with both ends answering, a file could not be read, written, renamed or removed.
        """
        refused, reclaimed, progress, self.goes_on = False, False, MoveProgress(control), False
        self.__steps.resumed(self.phase, self.journal)
        try:
            with self.__working:
                self.__settle()
                while self.phase is not MovePhase.DONE:
                    try:
                        if not reclaimed:
                            self.__reclaim(progress)
                            reclaimed = True
                        self.__run_phase(progress)
                        # every phase that returns has moved on: a crash from here comes back to the next one (#736);
                        # the last is the engine's to write down, with the outcome a state does not carry
                        if self.phase is not MovePhase.DONE:
                            control.capture()
                    except (ChecksumRecordError, RenameRefusedError) as error:
                        # a checksum record this build cannot read, or a place inside the record itself: a refusal
                        # (#719), handled as a check's refusal is
                        refused = True
                        if renamed_and_refused(self, error):
                            self.phase = MovePhase.DONE
                        raise JobFailed(str(error)) from error
                    except OSError as error:
                        # a check that could not read a dead share is no verdict: asked before it counts as one
                        self.__places.ends(presence_of).wait(error=error)
                        fail_if_gone(self, self.__places, self.__holds_a_copy(), presence_of, error)
                        if renamed_and_refused(self, error):
                            # the record is at its new place whatever the check said: a retry never renames it again
                            self.phase = MovePhase.DONE
                        raise
        except VerifiedCopyError:
            # the copy was refused, or the record cannot be moved at all: nothing unverified stays at the destination
            refused = True
            raise
        finally:
            with self.__state_lock:
                # one taken as a crash's step was settled, and found too late, is passed over (#738)
                canceled, keep = self.__cancel_asked and self.cancelable, self.__keep_partial
            # however the run ended: a cancel that arrived while it was already unwinding for a pause is still a cancel
            self.__steps.canceled(canceled and self.phase is not MovePhase.DONE, self.partial if keep else None)
            if self.replaced:
                control.capture()  # a crash while it is undone must not bring it back to move the record (#743)
            if refused or (canceled and not keep):
                self.__undo_copy()

    def __run_phase(self, control: MoveProgress) -> None:
        """Run the phase this move is in, and step to the next.

        :param control: the engine's face to this job, told the step first.
        """
        control.enter(self.phase, self.mode)
        match self.phase:
            case MovePhase.SOURCE:
                self.__check_source(control)
                self.phase = MovePhase.MOVE
            case MovePhase.MOVE:
                self.__move(control)
            case MovePhase.TARGET:
                self.__check_target(control)
            case MovePhase.FINISH:
                self.__finish(control)
            case MovePhase.CLEANUP:
                self.__clean_up()
                self.phase = landed_phase(self.chains)
            case MovePhase.SPLIT:
                self.__split()
            case _:  # pragma: no cover  (run's loop never enters with DONE)
                pass

    def __check_source(self, control: MoveProgress) -> None:
        """Make sure a check at the target will mean something, and verify the original when that is asked for.

        :param control: the engine's face to this job.
        :raises VerifiedCopyError: no record or missing entries, with creating them off; or the original did not verify.
        """
        verifies = self.check_source if self.mode is MoveMode.COPY else self.check_renamed
        if self.mode is MoveMode.RENAME and not verifies:
            return
        path = self.__path()
        incomplete = check_move_source(
            path, excluded_patterns=self.excluded_patterns, create_if_missing=self.create_if_missing
        )
        if not (verifies or incomplete):
            return
        report = self.__verify(path, control, create_if_missing=self.create_if_missing)
        self.__steps.verified(report, "before", self.mode)
        if not checksum_report_is_clean(report):
            raise VerifiedCopyError(
                f"The original did not verify ({checksum_report_summary(report)}), so it was not moved."
            )

    def __move(self, control: MoveProgress) -> None:
        """Copy the files, or rename the record; a rename refused as crossing devices turns into a copy, which starts
        from its own source check.

        :param control: the engine's face to this job.
        """
        resolve_place(self, self.__places.root_folder())
        destination = self.__places.destination()
        if self.mode is MoveMode.COPY:
            # named in the state with the reservation, so made with no claim of its own (#737)
            self.__places.make_staged(self.__saved_source(), presence_of)
            copy = self.__places.copy(self.__path())
            keep = partial(self.__keep, control.capture)
            tally = copy.copy(
                self.journal,
                progress=control.report,
                checkpoint=self.checkpoint,
                claim=keep,
                passed_over=control.passed_over,
            )
            self.__steps.copied(tally, self.__places.staged_folder() or destination)
            self.phase, self.restored = MovePhase.TARGET, False
            return
        path = self.__path()
        self.checkpoint()
        self.pending = PendingStep(MoveStep.RENAME)
        try:
            self.__keep(control.capture)
            self.__coordinator.rename(path, self.new_name, into=destination)
        except RenameYieldTimeout as error:
            raise JobWaiting(str(error), READERS_BUSY_RETRY) from error
        except OSError as error:
            if not is_cross_device(error):
                raise
            LOG.info("%s: %s is on another device; copying instead.", self.label, destination)
            self.mode = MoveMode.COPY
            self.phase = MovePhase.SOURCE
        else:
            self.__renamed(path, destination)
        finally:
            self.pending = None  # dropped only once the phase says what the step did
        if self.mode is MoveMode.COPY:
            self.__reclaim(control)  # a copy now: it reserves its place before it copies anything (#744)

    def __renamed(self, path: Path, destination: Path) -> None:
        """Go on from a rename that was made: by this run, or by one a crash ended before it could say so (#736).

        :param path: the record's ``.rehu`` where it was.
        :param destination: the folder it landed in.
        """
        self.__origin = path
        self.__steps.renamed(path, destination, self.new_name)
        remove_left(self, MoveEnds.entry_folder(path), self.__places.source_root_folder())
        self.__outcome = moved_outcome(destination)
        self.phase = MovePhase.TARGET if self.check_renamed else landed_phase(self.chains)

    def __keep(self, capture: Callable[[], bool]) -> None:
        """Have this move written down as it is, before it makes or removes what a crash must find named (#736).

        :param capture: writes the queue down; ``False`` when it could not.
        :raises JobWaiting: the queue could not be written; nothing was made or removed.
        """
        if not capture():
            raise JobWaiting("The task queue could not be saved, so the move waits before it goes on.", UNSAVED_RETRY)

    def __settle(self) -> None:
        """Go on from the side of a pending step a crash fell on (#736): the saved move reads as before it, and the
        disk says whether it was taken. A step not taken is simply taken again by its phase.

        :raises JobWaiting: an end does not answer, so the disk cannot say yet; the step stays pending.
        :raises JobFailed: a root is not mapped on this machine, or a file record's rename was left half made.
        """
        if self.pending is None:
            return
        path, destination = self.__path(), self.__places.destination()
        taken = step_taken(
            self,
            self.pending,
            path,
            places=self.__places,
            source=self.__saved_source(),
            coordinator=self.__coordinator,
            presence=presence_of,
        )
        pending, self.pending = self.pending, None
        if not taken:
            return
        LOG.info("%s: its %s was made before a crash; going on from there.", self.label, pending.step)
        self.__location = self.__coordinator.track(PendingStep.landing(path, destination, self.new_name))
        if pending.step is MoveStep.RENAME:
            self.__renamed(path, destination)
            if PendingStep.unchecked(self.__path()):
                self.phase = MovePhase.TARGET  # its entries may not be renamed yet: checked, whatever the setting
            return
        self.__origin, self.cleanup, self.phase, self.staged = path, pending.cleanup, MovePhase.CLEANUP, None
        self.__trust.forget(path)

    def __reclaim(self, control: MoveProgress) -> None:
        """Find a copy's reservation again as a run starts, or reserve its place
        (:func:`~rehuco_core.move_record_reservation.reclaim_place`, #744).

        :param control: the engine's face to this job; the state is saved before anything is made.
        :raises JobWaiting: the destination does not answer, or the queue could not be saved.
        """
        if self.mode is not MoveMode.COPY or self.phase not in COPYING_PHASES:
            return
        with self.__state_lock:
            canceled = self.__cancel_asked
        if canceled:
            self.checkpoint()  # a move refused as it was queued, and removed, makes nothing; a pause may wait a step
        self.__places.ends(presence_of).wait(DESTINATION_SIDE)
        claim = partial(self.__keep, control.capture)
        if self.owed:
            give_back_owed(self, self.__places)  # a crash, or a share gone, came before it was (#743)
        reclaim_place(self, self.__path(), self.__places.root_folder(), self.__saved_source(), claim)
        self.__places.settle_name(presence_of)

    def __split(self) -> None:
        """Settle each bucketed level the place went into, the innermost first, with the limit as it is now
        (:func:`~rehuco_core.move_record_buckets.settle_chain`); a level settled is not settled again by a retry.

        :raises JobWaiting: a record to move is locked by a write elsewhere, or a reader did not let go in time.
        """
        root = self.__places.root_folder()
        passed_over = self.__places.passed_over(presence_of)
        splitter = move_splitter(self.__host, root, passed_over, self.__coordinator, self.checkpoint)
        while self.chains:
            settle_chain(
                root, self.chains[0], splitter, partial(self.__places.destination_answers, presence_of), self.label
            )
            self.chains = self.chains[1:]
        if self.left and self.__outcome is None:  # a retry of the split alone, or one after a restart (#743)
            self.__outcome = moved_outcome(self.__places.destination(), behind=self.left)
        self.phase = MovePhase.DONE

    def __check_target(self, control: MoveProgress) -> None:
        """Check the record where it now is: a copy always, a rename when its setting says.

        :param control: the engine's face to this job.
        :raises VerifiedCopyError: the copy did not match its record, or the renamed record did not verify.
        """
        if self.mode is MoveMode.COPY:
            report = self.__places.copy(self.__path()).verify_target(
                trust=self.__trust, algorithm=self.algorithm, progress=control.report, checkpoint=self.checkpoint
            )
            self.verified = tuple(sorted(report.statuses))
            self.checked = checked_mark(self.__places, self.__path())
            self.__steps.verified(report, "after", self.mode)
            self.phase = MovePhase.FINISH
            return
        report = self.__verify(self.__path(), control, create_if_missing=False)
        self.__steps.verified(report, "after", self.mode)
        if not checksum_report_is_clean(report):
            # the phase is left to the run: a check that could not read a dead share is waited for and made again
            raise VerifiedCopyError(
                f"The record was moved, but did not verify there ({checksum_report_summary(report)})."
            )
        self.phase = landed_phase(self.chains)

    def __verify(self, path: Path, control: MoveProgress, *, create_if_missing: bool) -> ChecksumReport:
        """Verify the record at ``path`` with this move's settings.

        :param path: its ``.rehu`` file.
        :param control: the engine's face to this job.
        :param create_if_missing: whether a missing record or missing entries may be made.
        :returns: the report.
        """
        return verify_checksums(
            path,
            coordinator=self.__coordinator,
            algorithm=self.algorithm,
            create_if_missing=create_if_missing,
            excluded_patterns=self.excluded_patterns,
            trust=self.__trust,
            progress=control.report,
            checkpoint=self.checkpoint,
        )

    def __finish(self, control: MoveProgress) -> None:
        """Bring the copy level with the original; then make the original stop being a record, here too (#635) --
        once no save of it is on its way, inside the rename barrier, its lock held across the step's listing and its
        removal. A save made meanwhile in this process waits at the barrier and writes where the record went; one from
        another machine waits on the lock.

        A staged copy is put in its place in that same step (:class:`~rehuco_core.move_promote.Promotion`, #737), the
        buckets' guard taken before the barrier, as a split takes it, so the reservation found again stays where it was
        found. An original that changed between the two is brought level again, as often as it takes.

        :param control: the engine's face to this job; told before the copy makes anything new (#736).
        :raises JobWaiting: a save has not landed, another process holds the record's lock, or a reader did not let
            go in time.
        :raises PromoteRefusedError: the place is not the move's any more; the checked copy is kept, staged.
        :raises JobCanceled: canceled before the step began, while it waited for readers included (#738).
        """
        copy = self.__places.copy(self.__path())
        while self.phase is MovePhase.FINISH:
            compared: list[str] = []
            reconciled = copy.reconcile(
                self.journal, self.verified, compared, claim=partial(self.__keep, control.capture)
            )
            self.__steps.compared(compared)
            path = reconciled.record
            cleanup = MoveCleanup(
                tuple(reconciled.files),
                reconciled.folders,
                str(MoveEnds.entry_folder(path)),
                None if (root := self.__places.source_root_folder()) is None else str(root),
            )

            self.checkpoint()
            if self.__host.save_pending(path):
                raise JobWaiting("A save of this record has not landed yet.", SAVE_PENDING_RETRY)
            settled = True
            with BUCKETS_GUARD:
                step, promotion = self.__detach_step(copy, reconciled, cleanup, control.changed)
                self.pending = PendingStep(MoveStep.DETACH if self.staged is None else MoveStep.PROMOTE, cleanup)
                try:
                    # said and saved first: a crash from here on comes back knowing the original may be detached (#736)
                    self.__keep(control.capture)
                    # asked first as well, ours included, so a lock makes the move wait without a video being paused
                    RecordFileLock(path).refuse_if_held(ours_too=True)
                    self.__coordinator.run(path, step)
                except JobCanceled:
                    self.pending = None
                    control.capture()  # the step saved as pending was not taken, and the copy is about to go
                    raise
                except RecordLockedError as error:
                    raise JobWaiting(str(error), LOCK_HELD_RETRY) from error
                except RenameYieldTimeout as error:
                    raise JobWaiting(str(error), READERS_BUSY_RETRY) from error
                except SourceChangedError:
                    LOG.info("%s: the original changed while being moved; comparing it again.", self.label)
                    continue
                except PromoteRefusedError:
                    raise  # nothing at the place was touched, and the copy is back as it was: settled
                except OSError:
                    # a promote left part made -- a set rolled back only in part -- is read off the disk on a retry
                    settled = promotion is None or not promotion.unsettled
                    raise
                finally:
                    if settled:
                        self.pending = None
            self.__trust.forget(path)

    def __detach_step(
        self, copy: VerifiedCopy, listing: SourceListing, cleanup: MoveCleanup, changed: Callable[[], None]
    ) -> tuple[Callable[[], Relocation], Promotion | None]:
        """The step making the original stop being a record, run inside the rename barrier, its lock held: the staged
        copy promoted first, when there is one; from then on a cancel leaves the copy alone.

        :param copy: the copy.
        :param listing: what the copy was reconciled against.
        :param cleanup: what of the original is left to remove once it is detached.
        :param changed: tells the engine the move's say changed, as the step begins and ends (#769).
        :returns: the step, and the promote it takes, if any.
        :raises PromoteRefusedError: the reservation, found again, is not the move's any more; nothing was touched.
        """
        reserved = self.staged is not None and self.reservation is not None
        if reserved and not found_again(self, self.__places.root_folder()):
            raise lost_place(self.new_name, self.__places.staged_folder())
        promotion = self.__places.promotion(copy, listing, self.__saved_source(), self.__trust)

        def detach() -> Relocation:
            """Promote the staged copy, then detach the original; or, for a copy saved before #737, only detach it."""
            with self.point_of_no_return(changed):  # left past it only once the phase says so (#738)
                if promotion is None:
                    with held_for_removal(listing.record):
                        relocation = copy.detach_source(listing)
                else:
                    relocation = promotion()
                self.__origin, self.cleanup, self.phase, self.staged = listing.record, cleanup, MovePhase.CLEANUP, None
            return relocation

        return detach, promotion

    def __clean_up(self) -> None:
        """Remove what is left of the original, and the folders it left empty; say what would not go.

        The source is asked whether it answers before and after: a share that is off reads as *nothing there*
        (error 53 on Windows is a ``FileNotFoundError``), which the removal takes for *already gone*.

        :raises JobWaiting: the source does not answer; the cleanup is kept, to be run again.
        """
        cleanup = cast(MoveCleanup, self.cleanup)
        destination = self.__places.destination()
        if self.reservation is not None and (landed := self.source) is not None:
            release_landed(self, landed)
        self.__places.ends(presence_of).wait(SOURCE_SIDE)
        removal = remove_leftovers(cleanup.files, cleanup.folders)
        self.__places.ends(presence_of).wait(SOURCE_SIDE)
        self.__steps.removed(removal, cleanup.left)
        remove_left(self, Path(cleanup.left), None if cleanup.root is None else Path(cleanup.root))
        self.cleanup, self.leftover = None, cleanup if removal.left else None
        settle_left(self, self.__places)
        self.__outcome = moved_outcome(destination, removal.left, cleanup.left, self.left)

    def __undo_copy(self) -> None:
        """Take a canceled or refused copy back and give its reservation back, at the end of a run or on a thread of
        its own for a job given up on while idle (:func:`~rehuco_core.move_take_back.undo_copy`)."""
        with self.__working:
            undo_copy(self, self.__places, self.__steps, presence_of, self.__holds_a_copy())

    def __path(self) -> Path:
        """The record now.

        :returns: its ``.rehu`` file.
        :raises JobFailed: its root is not mapped on this machine.
        :raises ValueError: the job has none -- built bare and never restored.
        """
        path = self.source
        if path is None:
            if self.__unresolved is not None:
                raise JobFailed(SOURCE_UNMAPPED_REASON)
            raise ValueError("A move has no record to move.")
        return path

    def __saved_source(self) -> dict[str, Any]:
        """The source end as the state writes it down (:func:`~rehuco_core.move_record_state.saved_source`)."""
        return saved_source(self.source, self.source_root, self.__places.source_root_folder(), self.__unresolved)

    # endregion

    # region Being written down

    def capture_state(self) -> dict[str, Any]:
        """Hand over what this move needs to be itself again: each end by its root, the phase, what was copied.

        :returns: the state, JSON primitives only.
        """
        self.__places.follow_root_file()
        return {**self.__saved_source(), **captured_move(self, self.__origin)}

    def restore_state(self, state: dict[str, Any]) -> None:
        """Become the move that captured ``state``.

        A source under a root this machine does not map now stays unresolved, and :meth:`validate` says so, rather
        than the item being dropped: mapping the root and retrying brings it back.

        :param state: whatever :meth:`capture_state` wrote.
        :raises ValueError: the state does not describe a move.
        """
        saved = SavedMove.read(state)
        self.source_root, path, self.__unresolved = restored_source(state, self.__host.root_folder)
        self.__location = None if path is None else self.__coordinator.track(path)
        saved.restore(self)
        self.__origin = saved.origin
        self.label = move_label(self.source)

    # endregion


DEFAULT_TASK_JOB_REGISTRY.register(RECORD_MOVE_KIND, MoveRecordJob)
