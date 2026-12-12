"""Moving a record to another place, as a task-queue job: a verified copy across volumes, a verified rename on one
([[mounts-and-storage#safe-move-rename]], #339).

**Which of the two is decided up front** by the caller (:func:`~rehuco_core.same_volume`): one local volume or one
share is a rename, anything else a copy. A rename the operating system refuses as crossing devices
(:func:`~rehuco_core.is_cross_device`) becomes the copy, so two roots on one share or one disk move at once and nothing
is lost by guessing wrong.

**A copy runs in five phases, each kept**, so a quit, a pause or a crash comes back to the phase it left: the job's
state is written down at every phase change, and before the copy makes its folders or a file record's files, so a move
resumed after a crash finds them in its journal and goes on (#736). The two steps that change the disk before the
queue can say so -- the original detached, the rename -- are saved as pending first (:mod:`~rehuco_core.move_pending`):

1. *source* -- the record must cover every content file (:func:`~rehuco_core.check_move_source`), and is verified when
   the settings ask for it or when it has entries to add;
2. *move* -- the files are copied, resumable per file (:class:`~rehuco_core.VerifiedCopy`);
3. *target* -- the copy is checked against the record, always: the hard rule;
4. *finish* -- on the job's own thread, every file no checksum covers is compared with its copy and copied again where
   it changed; then, inside the rename barrier with its lock held, the original is checked to be as it was compared
   -- one listing -- and stops being a record: its ``.rehu`` and ``.checksum`` go, a video playing from it
   lets go first, and everyone holding its paths follows it to the copy;
5. *cleanup* -- back on the job's thread, the rest of the original is removed.

A rename runs *source* (when its setting asks), the rename itself, then *target* (the same setting).

**A move to a bucketed place** ([[mounts-and-storage#buckets]], #680) reads its buckets off the disk as it first
enters *move*, and keeps them once it has files there, so a stopped copy goes on into the same folder. A place that
leads into a folder split where its layout has no buckets pauses the move until a balance joins it (#681). Once the
record is there, a *split* phase settles each bucketed level the place went into: a folder it crowded past the limit
splits (:class:`~rehuco_core.BucketSplitter`), every record and folder that moves going through the rename barrier.
The limit is the host's, asked then. A split stopped anywhere is finished by settling again, from the disk alone; a
cancel then takes nothing back, since every record is whole wherever it is.

**An end that goes away makes the move wait, not fail** (#634): whatever a phase fails with -- an I/O error, or a
check that could not read what it checked -- the source and the destination are asked whether they answer
(:func:`~borco_core.presence_of`, a 0.3 s connection attempt, never a ``stat`` that blocks 21 s), and one that does
not makes the move wait as a save does, its phase and copy kept, to go on from the first file not yet whole. A
failure with both ends answering is what it says: a refusal of the disk fails, a verdict refuses.

**A cancel takes the copy back** while the original is whole -- phases 2 to 4, and phase 1 of a retried move,
which starts over with its copy kept -- whether the job is running or not:
the queue never runs a paused job it cancels or removes, so it tells the job (:meth:`MoveRecordJob.abandon`), which
removes its copy from a thread of its own. Whoever cancels may ask for the copy to be kept instead
(:class:`~rehuco_core.tasks.PartialOutputJob`); and a copy whose destination does not answer is left, said in the
log, never removed through a dead share. **A move that is refused always takes it back**: a copy that did not match
its record, an original that changed under it, a link found in the record, a checksum record this build cannot read
(#719) -- nothing unverified is left at the destination. A copy stopped by anything else (an end gone, a pause, a
quit, a failure) is kept, to resume from.

**Once the original stopped being a record the cleanup always runs**: the copy verified, so a cancel no longer takes
anything back -- one given up on in its cleanup phase finishes removing the original instead.

**Job state names each end by its root** -- the root's id and the path under it -- so a queued move survives a restart
and a remapped drive. A record under no root is named by its absolute path, since it has no root to be named by.

**The host** (:class:`~rehuco_core.record_move_host.RecordMoveHost`) is what the app lends a job: where this machine
finds a root, whether a save of the record is still on its way, and the thread a rename runs on. The app installs one
at startup (:data:`~rehuco_core.record_move_host.DEFAULT_RECORD_MOVE_HOST`); without one a step runs where the job
does.
"""

import logging
import threading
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
from .move_ends import DESTINATION_SIDE, SOURCE_SIDE, MoveEnds
from .move_pending import MoveStep, PendingStep
from .move_phases import COPYING_PHASES, MoveMode, MovePhase
from .move_record_state import (
    STATE_ALGORITHM_KEY,
    STATE_BUCKETED_KEY,
    STATE_CHAINS_KEY,
    STATE_CHECK_RENAMED_KEY,
    STATE_CHECK_SOURCE_KEY,
    STATE_CLEANUP_KEY,
    STATE_CREATE_IF_MISSING_KEY,
    STATE_DESTINATION_ROOT_KEY,
    STATE_EXCLUDED_PATTERNS_KEY,
    STATE_INTO_KEY,
    STATE_JOURNAL_KEY,
    STATE_LEFTOVER_KEY,
    STATE_MODE_KEY,
    STATE_NAME_KEY,
    STATE_ORIGIN_KEY,
    STATE_PENDING_KEY,
    STATE_PHASE_KEY,
    STATE_REMOVE_EMPTY_FOLDERS_KEY,
    STATE_SOURCE_KEY,
    STATE_SOURCE_ROOT_KEY,
    STATE_VERIFIED_KEY,
    SavedMove,
    saved_root_id,
    saved_source,
)
from .move_step_log import MoveStepLog, leftovers_text
from .prefix_buckets import (
    BucketChain,
    BucketSplitter,
    resolve_buckets,
    ungoverned_reason,
    unresolve_buckets,
)
from .record_bucket_mover import RecordBucketMover
from .record_file_lock import RecordFileLock, RecordLockedError, held_for_removal
from .record_move_host import (
    BUCKETS_GUARD,
    DEFAULT_RECORD_MOVE_HOST,
    DESTINATION_UNMAPPED_REASON,
    SOURCE_UNMAPPED_REASON,
    RecordMoveHost,
)
from .rehu_checksums import verify_checksums
from .rehu_rename import RenameRefusedError, is_cross_device, remove_empty_parents
from .rehu_screenshot_ordering import Deleter
from .relocation import Relocation
from .rename_coordination import (
    DEFAULT_RENAME_COORDINATOR,
    RenameCoordinator,
    RenameYieldTimeout,
    ResourceLocation,
)
from .resource_scoping import is_directory_scoped, resource_name
from .tasks import (
    DEFAULT_TASK_JOB_REGISTRY,
    PROGRESS_UNIT_BYTES,
    JobControl,
    JobFailed,
    JobOutcome,
    JobPaused,
    JobWaiting,
    TaskJobBase,
)
from .tc_backups_jobs import DEFAULT_DELETER_PROVIDER
from .temporary_folders import PassedOverFolders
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

SAVE_PENDING_RETRY: Final = 1.0
"""How long a move waits before looking again for a save of its record to land, in seconds."""

LOCK_HELD_RETRY: Final = 5.0
"""How long a move waits before looking again at a record another process holds the lock of, in seconds."""

UNSAVED_RETRY: Final = 5.0
"""How long a move waits before trying again to have the task queue written down, in seconds (#736)."""

READERS_BUSY_RETRY: Final = 2.0
"""How long a move waits before asking again the readers that did not let go of its record in time, in seconds."""


# a move's members are what it was asked and where it has got; grouping them would put a second shape between the
# enqueuer and the run
# pylint: disable-next=too-many-instance-attributes
class MoveRecordJob(TaskJobBase):
    """One record moved to a place under a root, queued rather than run inline (#339).

    Safely interruptible and resumable: until the *finish* phase's step inside the rename barrier the original is
    untouched, a stop keeps what was copied, and a cancel removes it again -- running or not.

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
    """

    kind = RECORD_MOVE_KIND
    progress_unit = PROGRESS_UNIT_BYTES
    resumes_where_it_stopped = True

    def __init__(  # pylint: disable=too-many-arguments,too-many-locals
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
    ) -> None:
        super().__init__()
        self.__deleter: Final = deleter
        self.__coordinator: Final = coordinator if coordinator is not None else DEFAULT_RENAME_COORDINATOR
        self.__trust: Final = trust if trust is not None else DEFAULT_CHECKSUM_TRUST
        self.__host: Final[RecordMoveHost] = host if host is not None else DEFAULT_RECORD_MOVE_HOST
        self.__location: ResourceLocation | None = None if rehu_path is None else self.__coordinator.track(rehu_path)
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
        self.__origin: Path | None = None
        """Where the record was, once it left there."""
        self.__outcome: JobOutcome | None = None
        self.__state_lock: Final = threading.Lock()
        self.__steps: Final = MoveStepLog(LOG, lambda: self.label)
        self.__cancel_asked = False
        self.__keep_partial = False
        self.__working: Final = threading.Lock()
        """Held by a run, and by an idle cancel's undo, so the two never work on the copy at once."""
        self.label = label if label is not None else self.__derived_label()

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
    def destination(self) -> Path | None:
        """The folder the record's own entry lands in, as this machine finds it; ``None`` when its root is
        unmapped."""
        if self.destination_root is None:
            return None
        root = self.__host.root_folder(self.destination_root)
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
        return self.phase in (MovePhase.CLEANUP, MovePhase.SPLIT, MovePhase.DONE) or (
            self.mode is MoveMode.RENAME and self.phase is MovePhase.TARGET
        )

    @property
    def partial(self) -> Path | None:
        """Where a copy's files are while the original is whole and the copy is not taken back (:attr:`landing`);
        ``None`` otherwise. Reads no file."""
        return self.landing if self.__holds_a_copy() else None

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
            self.__keep_partial = keep

    def discard_partial(self) -> None:
        """Take the copy back on a thread of its own: this job failed or was canceled with its copy kept, and its row
        is being cleared."""
        threading.Thread(target=self.__undo_copy, name="move-undo", daemon=True).start()

    def validate(self) -> str | None:
        """Say whether this move can still start: whether the record is there, and a look at the roots. A record whose
        share or drive does not answer may start, so its run can wait for it.

        :returns: ``None`` when it can, else why not.
        """
        path = self.source
        if path is None:
            if self.__unresolved is not None:
                return SOURCE_UNMAPPED_REASON
            return "This task has no record."
        if self.phase is not MovePhase.DONE and presence_of(path) is Presence.GONE and self.__taken(path) is False:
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
            self.__cancel_asked = False
            self.__keep_partial = False
        self.__outcome = None
        if self.leftover is not None:
            self.cleanup, self.leftover, self.phase = self.leftover, None, MovePhase.CLEANUP
        elif self.phase not in (MovePhase.CLEANUP, MovePhase.SPLIT, MovePhase.DONE):
            self.phase = MovePhase.SOURCE

    def cancel(self) -> None:
        """Record the cancel; the run it stops takes the copy back on its way out."""
        super().cancel()
        with self.__state_lock:
            self.__cancel_asked = True

    def abandon(self) -> None:
        """Take the copy back -- or, past that point, finish removing the original -- on a thread of its own: the
        queue canceled or removed this job while it was not running, and will never run it again
        (:class:`~rehuco_core.tasks.AbandonableTaskJob`)."""
        threading.Thread(target=self.__give_up, name="move-undo", daemon=True).start()

    def __give_up(self) -> None:
        """What a job given up on while idle still owes: its copy taken back while the original is whole, unless it
        was asked to be kept; the original's leftovers removed once it is not, as far as its share lets them. Which of
        the two a move restored after a crash owes is read off the disk first (#736)."""
        with self.__working:
            try:
                self.__settle()
            except (JobWaiting, JobFailed) as unsettled:
                LOG.warning("%s: given up on, and nothing of it was removed. %s", self.label, unsettled)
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
        """Drop the pending request, a cancel included.

        :returns: see :meth:`~rehuco_core.tasks.TaskJobBase.resume`.
        """
        with self.__state_lock:
            self.__cancel_asked = False
        return super().resume()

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
        refused = False
        self.__steps.resumed(self.phase, self.journal)
        try:
            with self.__working:
                self.__settle()
                while self.phase is not MovePhase.DONE:
                    try:
                        self.__run_phase(control)
                        # every phase that returns has moved on: a crash from here comes back to the next one (#736);
                        # the last is the engine's to write down, with the outcome a state does not carry
                        if self.phase is not MovePhase.DONE:
                            control.capture()
                    except (ChecksumRecordError, RenameRefusedError) as error:
                        # a checksum record this build cannot read, or a place inside the record itself: a refusal
                        # (#719), handled as a check's refusal is
                        refused = True
                        if self.__renamed_and_refused(error):
                            self.phase = MovePhase.DONE
                        raise JobFailed(str(error)) from error
                    except OSError as error:
                        # a check that could not read a dead share is no verdict: asked before it counts as one
                        self.__ends().wait(error=error)
                        if self.__renamed_and_refused(error):
                            # the record is at its new place whatever the check said: a retry never renames it again
                            self.phase = MovePhase.DONE
                        raise
        except VerifiedCopyError:
            # the copy was refused, or the record cannot be moved at all: nothing unverified stays at the destination
            refused = True
            raise
        finally:
            with self.__state_lock:
                canceled, keep = self.__cancel_asked, self.__keep_partial
            # however the run ended: a cancel that arrived while it was already unwinding for a pause is still a cancel
            self.__steps.canceled(canceled and self.phase is not MovePhase.DONE, self.partial if keep else None)
            if refused or (canceled and not keep):
                self.__undo_copy()

    def __run_phase(self, control: JobControl) -> None:
        """Run the phase this move is in, and step to the next.

        :param control: the engine's face to this job.
        """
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
                self.phase = self.__landed()
            case MovePhase.SPLIT:
                self.__split()
            case _:  # pragma: no cover  (run's loop never enters with DONE)
                pass

    def __check_source(self, control: JobControl) -> None:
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
        report = verify_checksums(
            path,
            coordinator=self.__coordinator,
            algorithm=self.algorithm,
            create_if_missing=self.create_if_missing,
            excluded_patterns=self.excluded_patterns,
            trust=self.__trust,
            progress=control.report,
            checkpoint=self.checkpoint,
        )
        self.__steps.verified(report, "before", self.mode)
        if not checksum_report_is_clean(report):
            raise VerifiedCopyError(
                f"The original did not verify ({checksum_report_summary(report)}), so it was not moved."
            )

    def __move(self, control: JobControl) -> None:
        """Copy the files, or rename the record; a rename refused as crossing devices turns into a copy, which starts
        from its own source check.

        :param control: the engine's face to this job.
        """
        self.__resolve_buckets()
        destination = self.__destination()
        if self.mode is MoveMode.COPY:
            copy = self.__copy(destination)
            keep = partial(self.__keep, control)
            tally = copy.copy(self.journal, progress=control.report, checkpoint=self.checkpoint, claim=keep)
            self.__steps.copied(tally, destination)
            self.phase = MovePhase.TARGET
            return
        path = self.__path()
        self.checkpoint()
        self.pending = PendingStep(MoveStep.RENAME)
        try:
            self.__keep(control)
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

    def __renamed(self, path: Path, destination: Path) -> None:
        """Go on from a rename that was made: by this run, or by one a crash ended before it could say so (#736).

        :param path: the record's ``.rehu`` where it was.
        :param destination: the folder it landed in.
        """
        self.__origin = path
        self.__steps.renamed(path, destination, self.new_name)
        self.__remove_left(MoveEnds.entry_folder(path), self.__source_root_folder())
        self.__outcome = JobOutcome(f"Moved to {destination}")
        self.phase = MovePhase.TARGET if self.check_renamed else self.__landed()

    def __keep(self, control: JobControl) -> None:
        """Have this move written down as it is, before it makes or removes what a crash must find named (#736).

        :param control: the engine's face to this job.
        :raises JobWaiting: the queue could not be written; nothing was made or removed.
        """
        if not control.capture():
            raise JobWaiting("The task queue could not be saved, so the move waits before it goes on.", UNSAVED_RETRY)

    def __taken(self, path: Path) -> bool | None:
        """Whether a pending step was taken, read off the disk from where the saved move says ``path`` is."""
        if self.pending is None:
            return False
        return PendingStep.taken(path, self.destination, self.new_name, presence_of)

    def __settle(self) -> None:
        """Go on from the side of a pending step a crash fell on (#736): the saved move reads as before it, and the
        disk says whether it was taken. A step not taken is simply taken again by its phase.

        :raises JobWaiting: an end does not answer, so the disk cannot say yet; the step stays pending.
        :raises JobFailed: a root is not mapped on this machine, or a file record's rename was left half made.
        """
        if self.pending is None:
            return
        path, destination = self.__path(), self.__destination()
        taken = self.__taken(path)
        if taken is None:
            self.__ends().wait()
            raise MoveEnds.waiting(DESTINATION_SIDE, destination, None)
        if taken and (split := self.pending.split(path)) is not None:
            raise JobFailed(split)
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
        self.__origin, self.cleanup, self.phase = path, pending.cleanup, MovePhase.CLEANUP
        self.__trust.forget(path)

    def __resolve_buckets(self) -> None:
        """Read a bucketed place's buckets off the disk: :attr:`into` holds them from then on, and the chains are kept
        for the split phase. **A move with nothing there yet reads them again**, since a rebalance may have joined the
        ones read before it failed (#681); a copy with files there goes on into the folder they are in.

        :raises JobPaused: the place leads into a folder split where its layout has no buckets.
        :raises JobFailed: the destination root is not mapped here.
        :raises OSError: a folder of the place could not be read.
        """
        if self.mode is MoveMode.COPY and (self.journal.written or self.journal.made):
            return
        if self.chains:
            place, bucketed = unresolve_buckets(self.into / self.new_name, self.chains)
            self.into, self.bucketed, self.chains = place.parent, bucketed, ()
        root = self.__root_folder()
        with BUCKETS_GUARD:
            resolved = resolve_buckets(root, self.into / self.new_name, self.bucketed)
            if resolved.ungoverned is not None:
                raise JobPaused(ungoverned_reason(resolved.ungoverned))
            self.into = resolved.relative.parent
            self.chains = resolved.chains
        if self.bucketed:
            LOG.info("%s: the buckets put it in %s.", self.label, root.joinpath(*self.into.parts))
        self.bucketed = ()

    def __landed(self) -> MovePhase:
        """The phase after the record is at its place: its buckets settled, when it went into any.

        :returns: :attr:`MovePhase.SPLIT` or :attr:`MovePhase.DONE`.
        """
        return MovePhase.SPLIT if self.chains else MovePhase.DONE

    def __split(self) -> None:
        """Settle each bucketed level the place went into, the innermost first, with the limit as it is now; a level
        settled is not settled again by a retry. A level whose layout folder is gone from a root that answers was moved
        by another move's split while this one waited: it is left to the next record that arrives there.

        :raises JobWaiting: a record to move is locked by a write elsewhere, or a reader did not let go in time.
        """
        root = self.__root_folder()
        mover = RecordBucketMover(self.__coordinator, self.checkpoint)
        temporary = None if self.destination_root is None else self.__host.temporary_folder(self.destination_root)
        passed_over = PassedOverFolders.at(root, temporary)  # a split never moves the temporary folder (#735)
        splitter = BucketSplitter(self.__host.split_limit(), mover, self.checkpoint, passed_over)
        while self.chains:
            chain = self.chains[0]
            folder = root.joinpath(*chain.folder.parts)
            try:
                if folder.is_dir() or self.__ends().offline(DESTINATION_SIDE) is not None:
                    splitter.settle(folder, chain.chain)
                else:
                    LOG.info("%s: %s is no longer there, so its buckets were not settled.", self.label, folder)
            except RecordLockedError as error:
                raise JobWaiting(str(error), LOCK_HELD_RETRY) from error
            except RenameYieldTimeout as error:
                raise JobWaiting(str(error), READERS_BUSY_RETRY) from error
            self.chains = self.chains[1:]
        self.phase = MovePhase.DONE

    def __check_target(self, control: JobControl) -> None:
        """Check the record where it now is: a copy always, a rename when its setting says.

        :param control: the engine's face to this job.
        :raises VerifiedCopyError: the copy did not match its record, or the renamed record did not verify.
        """
        if self.mode is MoveMode.COPY:
            report = self.__copy(self.__destination()).verify_target(
                trust=self.__trust, algorithm=self.algorithm, progress=control.report, checkpoint=self.checkpoint
            )
            self.verified = tuple(sorted(report.statuses))
            self.__steps.verified(report, "after", self.mode)
            self.phase = MovePhase.FINISH
            return
        report = verify_checksums(
            self.__path(),
            coordinator=self.__coordinator,
            algorithm=self.algorithm,
            excluded_patterns=self.excluded_patterns,
            trust=self.__trust,
            progress=control.report,
            checkpoint=self.checkpoint,
        )
        self.__steps.verified(report, "after", self.mode)
        if not checksum_report_is_clean(report):
            # the phase is left to the run: a check that could not read a dead share is waited for and made again
            raise VerifiedCopyError(
                f"The record was moved, but did not verify there ({checksum_report_summary(report)})."
            )
        self.phase = self.__landed()

    def __renamed_and_refused(self, error: Exception) -> bool:
        """Whether ``error`` is the check after a rename refusing the record, both ends answering: a verdict, or a
        checksum record this build cannot read (#719).

        :param error: what a phase failed with.
        :returns: whether the move is over, the record renamed.
        """
        refusal = isinstance(error, (VerifiedCopyError, ChecksumRecordError))
        return self.mode is MoveMode.RENAME and self.phase is MovePhase.TARGET and refusal

    def __finish(self, control: JobControl) -> None:
        """Bring the copy level with the original; then make the original stop being a record, here too (#635) --
        once no save of it is on its way, inside the rename barrier, its lock held across the step's listing and its
        removal. A save made meanwhile in this process waits at the barrier and writes where the record went; one from
        another machine waits on the lock.

        An original that changed between the two is brought level again, as often as it takes.

        :param control: the engine's face to this job; told before the copy makes anything new (#736).
        :raises JobWaiting: a save has not landed, another process holds the record's lock, or a reader did not let
            go in time.
        """
        copy = self.__copy(self.__destination())
        while self.phase is MovePhase.FINISH:
            compared: list[str] = []
            reconciled = copy.reconcile(self.journal, self.verified, compared, claim=partial(self.__keep, control))
            self.__steps.compared(compared)
            path = reconciled.record
            cleanup = MoveCleanup(
                tuple(reconciled.files),
                reconciled.folders,
                str(MoveEnds.entry_folder(path)),
                None if (root := self.__source_root_folder()) is None else str(root),
            )

            def detach(listing: SourceListing = reconciled, after: MoveCleanup = cleanup) -> Relocation:
                """Make the original stop being a record, its lock held throughout; from here on a cancel leaves the
                copy alone."""
                with held_for_removal(listing.record):
                    relocation = copy.detach_source(listing)
                self.__origin = listing.record
                self.cleanup = after
                self.phase = MovePhase.CLEANUP
                return relocation

            self.checkpoint()
            if self.__host.save_pending(path):
                raise JobWaiting("A save of this record has not landed yet.", SAVE_PENDING_RETRY)
            self.pending = PendingStep(MoveStep.DETACH, cleanup)
            try:
                # said and saved first: a crash from here on comes back knowing the original may be detached (#736)
                self.__keep(control)
                # asked first as well, ours included, so a lock makes the move wait without a video being paused for it
                RecordFileLock(path).refuse_if_held(ours_too=True)
                self.__coordinator.run(path, detach)
            except RecordLockedError as error:
                raise JobWaiting(str(error), LOCK_HELD_RETRY) from error
            except RenameYieldTimeout as error:
                raise JobWaiting(str(error), READERS_BUSY_RETRY) from error
            except SourceChangedError:
                LOG.info("%s: the original changed while being moved; comparing it again.", self.label)
                continue
            finally:
                self.pending = None
            self.__trust.forget(path)

    def __clean_up(self) -> None:
        """Remove what is left of the original, and the folders it left empty; say what would not go.

        The source is asked whether it answers before and after: a share that is off reads as *nothing there*
        (error 53 on Windows is a ``FileNotFoundError``), which the removal takes for *already gone*.

        :raises JobWaiting: the source does not answer; the cleanup is kept, to be run again.
        """
        cleanup = cast(MoveCleanup, self.cleanup)
        destination = self.__destination()
        self.__ends().wait(SOURCE_SIDE)
        removal = remove_leftovers(cleanup.files, cleanup.folders)
        self.__ends().wait(SOURCE_SIDE)
        self.__steps.removed(removal, cleanup.left)
        self.__remove_left(Path(cleanup.left), None if cleanup.root is None else Path(cleanup.root))
        self.cleanup, self.leftover = None, cleanup if removal.left else None
        if removal.left:
            self.__outcome = JobOutcome(
                f"Moved to {destination}; {leftovers_text(removal.left, cleanup.left)}", clean=False
            )
        else:
            self.__outcome = JobOutcome(f"Moved to {destination}")

    def __undo_copy(self) -> None:
        """Remove what a canceled or refused copy wrote, while the original is still whole; log what would not go.

        Runs at the end of a canceled or refused run, or on a thread of its own for a job given up on while idle.
        """
        with self.__working:
            if not self.__holds_a_copy():
                return
            if self.pending is not None:
                # the original may be detached already (#736): nothing is taken back until the disk has said
                LOG.warning("%s: a step a crash interrupted is unsettled, so its copy was left in place.", self.label)
                return
            path, destination = self.source, self.destination
            if path is None or destination is None:
                LOG.warning("%s: a root is not mapped here, so the canceled move's copy was left in place.", self.label)
                return
            if self.__ends().offline(DESTINATION_SIDE) is not None:
                # kept, so whoever clears the row later can still have it removed
                LOG.warning(
                    "%s: the destination does not answer, so the copy in %s was left in place.", self.label, destination
                )
                return
            if presence_of(path) is Presence.GONE:
                # only ever taken back beside a whole original: with that gone, the copy may be all there is (#736)
                LOG.warning("%s: the original is gone, so the copy in %s was left in place.", self.label, destination)
                return
            absent: list[str] = []
            stayed = self.__copy(destination).remove_copy(self.journal, absent)
            for line in stayed:
                LOG.warning("Could not remove %s from a canceled move's copy.", line)
            self.__steps.took_back(self.journal, destination, len(stayed), absent)
            self.journal = CopyJournal()

    def __ends(self) -> MoveEnds:
        """Each end of the move by the folder it is asked through: a root's folder, or for a record under no root the
        folder its own entry is in. Once the original stopped being a record its place is the cleanup's, since the
        record itself is followed to the copy.

        :returns: the ends this machine can name.
        """
        if self.cleanup is not None:
            source: Path | None = Path(self.cleanup.root if self.cleanup.root is not None else self.cleanup.left)
        elif (source := self.__source_root_folder()) is None and (path := self.source) is not None:
            source = MoveEnds.entry_folder(path)
        destination = None if self.destination_root is None else self.__host.root_folder(self.destination_root)
        return MoveEnds(source, destination, presence_of)

    def __remove_left(self, folder: Path, root: Path | None) -> None:
        """Remove the folders the record left while empty, up to its root, when that is asked for.

        :param folder: the folder the record's own entry was in.
        :param root: the source root's folder; ``None`` for a record under no root, which is left as it is.
        """
        if self.remove_empty_folders and root is not None:
            deleter = self.__deleter if self.__deleter is not None else DEFAULT_DELETER_PROVIDER.resolve()
            remove_empty_parents(folder, root, self.excluded_patterns, deleter)

    def __copy(self, destination: Path) -> VerifiedCopy:
        """The copy of this record into ``destination``.

        :param destination: the folder its own entry lands in.
        :returns: the copy, built afresh.
        """
        return VerifiedCopy(
            self.__path(),
            destination,
            self.new_name,
            coordinator=self.__coordinator,
            excluded_patterns=self.excluded_patterns,
        )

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

    def __destination(self) -> Path:
        """The folder the record lands in.

        :returns: the folder.
        :raises JobFailed: its root is not mapped here.
        """
        return self.__root_folder().joinpath(*self.into.parts)

    def __root_folder(self) -> Path:
        """The destination root's folder.

        :returns: the folder.
        :raises JobFailed: the root is not mapped here.
        """
        root = None if self.destination_root is None else self.__host.root_folder(self.destination_root)
        if root is None:
            raise JobFailed(DESTINATION_UNMAPPED_REASON)
        return root

    def __source_root_folder(self) -> Path | None:
        """The source root's folder, or ``None`` for a record under no root, or one this machine does not map."""
        return None if self.source_root is None else self.__host.root_folder(self.source_root)

    # endregion

    # region Being written down

    def capture_state(self) -> dict[str, Any]:
        """Hand over what this move needs to be itself again: each end by its root, the phase, what was copied.

        :returns: the state, JSON primitives only.
        """
        return {
            **saved_source(self.source, self.source_root, self.__source_root_folder(), self.__unresolved),
            STATE_DESTINATION_ROOT_KEY: None if self.destination_root is None else str(self.destination_root),
            STATE_INTO_KEY: self.into.as_posix(),
            STATE_NAME_KEY: self.new_name,
            STATE_MODE_KEY: self.mode.value,
            STATE_PHASE_KEY: self.phase.value,
            STATE_JOURNAL_KEY: self.journal.to_state(),
            STATE_VERIFIED_KEY: list(self.verified),
            STATE_CLEANUP_KEY: None if self.cleanup is None else self.cleanup.to_state(),
            STATE_LEFTOVER_KEY: None if self.leftover is None else self.leftover.to_state(),
            STATE_ORIGIN_KEY: None if self.__origin is None else str(self.__origin),
            STATE_PENDING_KEY: None if self.pending is None else self.pending.to_state(),
            STATE_CHECK_SOURCE_KEY: self.check_source,
            STATE_CHECK_RENAMED_KEY: self.check_renamed,
            STATE_CREATE_IF_MISSING_KEY: self.create_if_missing,
            STATE_REMOVE_EMPTY_FOLDERS_KEY: self.remove_empty_folders,
            STATE_ALGORITHM_KEY: self.algorithm,
            STATE_EXCLUDED_PATTERNS_KEY: list(self.excluded_patterns),
            STATE_BUCKETED_KEY: list(self.bucketed),
            STATE_CHAINS_KEY: [chain.to_state() for chain in self.chains],
        }

    def restore_state(self, state: dict[str, Any]) -> None:
        """Become the move that captured ``state``.

        A source under a root this machine does not map now stays unresolved, and :meth:`validate` says so, rather
        than the item being dropped: mapping the root and retrying brings it back.

        :param state: whatever :meth:`capture_state` wrote.
        :raises ValueError: the state does not describe a move.
        """
        saved = SavedMove.read(state)
        self.__restore_source(state)
        self.cleanup, self.pending, self.leftover = saved.cleanup, saved.pending, saved.leftover
        self.__origin = saved.origin
        self.destination_root, self.into, self.new_name = saved.destination_root, saved.into, saved.name
        self.mode, self.phase, self.journal, self.verified = saved.mode, saved.phase, saved.journal, saved.verified
        self.check_source, self.check_renamed = saved.check_source, saved.check_renamed
        self.create_if_missing, self.remove_empty_folders = saved.create_if_missing, saved.remove_empty_folders
        self.algorithm, self.bucketed, self.chains = saved.algorithm, saved.bucketed, saved.chains
        if saved.excluded_patterns is not None:
            self.excluded_patterns = saved.excluded_patterns
        self.label = self.__derived_label()

    def __restore_source(self, state: dict[str, Any]) -> None:
        """Track the source a state names, resolving its root through the host.

        :param state: the saved state.
        :raises ValueError: the state names no source.
        """
        source = state.get(STATE_SOURCE_KEY)
        if not isinstance(source, str) or not source:
            raise ValueError("A saved move names no record.")
        self.source_root = saved_root_id(state.get(STATE_SOURCE_ROOT_KEY), "source root")
        self.__unresolved = None
        if self.source_root is None:
            self.__location = self.__coordinator.track(Path(source))
            return
        root = self.__host.root_folder(self.source_root)
        if root is None:
            self.__location = None
            self.__unresolved = PurePosixPath(source)
            return
        self.__location = self.__coordinator.track(root.joinpath(*PurePosixPath(source).parts))

    # endregion

    def __derived_label(self) -> str:
        """This move's own name for itself, e.g. ``"Move - Sculpting Series"``."""
        path = self.source
        return "Move" if path is None else f"Move - {resource_name(path)}"


DEFAULT_TASK_JOB_REGISTRY.register(RECORD_MOVE_KIND, MoveRecordJob)
