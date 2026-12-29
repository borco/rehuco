"""The image scan, as a task-queue job: fill a record's scan sidecar ([[reference-images#scan-sidecar]], #323).

One job per record, over every content image it has, inside its archives and loose. First the sizes, off the images'
headers, so a grid can be laid out early; then each image is read once, hashed, decoded and made its working image.

**The job reads no image itself** (#802): it asks the :class:`~rehuco_core.ImageExtractor` for a few at a time, and
counts, reports and writes what comes back on its own thread. A viewer's images on the same server or disk go before
its own, so it steps aside for them, waiting on an event that an answer, a pause, a cancel or a request to give way
sets. However a run ends, what it still had waiting is withdrawn and what is being read waited for, so nothing of it
reads or writes once it is over.

**The sidecar is the cursor.** Results are written in small batches, each one transaction, and an image finished by an
earlier run, or by a viewer meanwhile, is passed over, so a run that was paused, canceled or cut off by a crash goes on
where the last batch ended.

**A row goes only when its image is known to be gone**: when every archive and folder of the resource could be read and
none holds it, not even one this machine's settings leave out. An archive that could not be opened keeps what is known
of its images. The sidecar goes through the record's :class:`~rehuco_core.PreviewStore`, shared with whoever else has
the record's images (#801).

**A broken image is a result**, kept with its reason and not tried again until the file changes. The run goes on, and
its outcome counts them.

Every read and write is made inside :meth:`~rehuco_core.RenameCoordinator.holding`, and the images are listed again when
the record moved meanwhile, so a rename mid-scan costs a listing.
"""

import logging
import sqlite3
import time
from collections import deque
from collections.abc import Callable, Collection
from pathlib import Path
from threading import Event
from typing import Any, Final

from borco_core import Presence, device_of, presence_of

from .archive_cache import ContentUnreadableError
from .constants import CONTENT_IMAGE_EXTENSIONS, EXCLUDED_FILE_PATTERNS, REHU_SUFFIX
from .image_extractor import DEFAULT_IMAGE_EXTRACTOR, Extraction, ImageAsker, ImageExtractor
from .image_scanning import DEFAULT_WORKING_IMAGE_SIZE
from .preview_store import PreviewStore, RecordMovingError
from .record_file_lock import RecordLockedError
from .rehu_content_images import ContentImageEntry, ContentImageListing, ContentImageScanner
from .rename_coordination import DEFAULT_RENAME_COORDINATOR, RenameCoordinator
from .resource_scoping import resource_name
from .save_record_job import LOCKED_RETRY_SECONDS, OFFLINE_RETRY_SECONDS
from .scan_sidecar import ImageScan, ScanKey, ScanSidecarError, scan_key
from .server_gate import ReadRank
from .tasks import (
    DEFAULT_TASK_JOB_REGISTRY,
    PRIORITY_LOW,
    PROGRESS_UNIT_IMAGES,
    JobCanceled,
    JobControl,
    JobFailed,
    JobOutcome,
    JobPaused,
    JobWaiting,
    TaskJobBase,
)

LOG: Final = logging.getLogger(__name__)

SCAN_IMAGES_KIND: Final = "scan-images"
"""What a saved queue spells this job as ([[appendices.task-queue#lifetime]]) -- a promise once written into a user's
queue file, never casually renamed."""

BATCH_IMAGES: Final = 64
"""How many scanned images are written at once: about 2 MB of working images."""

BATCH_SIZES: Final = 1024
"""How many sizes read off headers are written at once, a row of them being a few dozen bytes."""

BATCH_SECONDS: Final = 5.0
"""How long results are gathered before they are written, however few they are: what a crash can cost."""

STATE_PATH_KEY: Final = "path"
STATE_RESOURCE_ID_KEY: Final = "resource_id"
STATE_EXTENSIONS_KEY: Final = "extensions"
STATE_EXCLUDED_PATTERNS_KEY: Final = "excluded_patterns"
STATE_WORKING_SIZE_KEY: Final = "working_size"
"""The keys this job writes itself down under, read back by this class and nothing else."""

UNKNOWN: Final = ImageScan()
"""An image nothing is known of."""

ASKED_PER_WORKER: Final = 2
"""How many images are asked for at once for each of the extractor's workers: one in work, and the next one waiting."""


class RecordMovedError(Exception):
    """The record is not where its images were listed any more; they are listed again."""


# a job's members are its run's parameters, plus what the run found
class ScanImagesJob(TaskJobBase):  # pylint: disable=too-many-instance-attributes
    """Scan one record's content images into its sidecar.

    :param rehu_path: the resource's ``.rehu``, or ``None`` for a job about to be handed a saved state.
    :param resource_id: the record's UUID, kept with the job: what names the work apart from where the record is.
    :param extensions: the recognized image extensions, resolved by the caller.
    :param excluded_patterns: the filename globs the content walk leaves out, resolved by the caller.
    :param working_size: how long a working image's long edge may be, in pixels, resolved by the caller.
    :param coordinator: the rename barrier to work inside; the process-wide one unless a test says otherwise.
    :param extractor: who reads the images; the process-wide one unless a test says otherwise.
    """

    kind: str = SCAN_IMAGES_KIND
    """The stable saved name."""

    priority: int = PRIORITY_LOW
    """Long, and nobody waits for it: a viewer's images are extracted ahead of it whatever its number
    ([[appendices.task-queue#priority]])."""

    progress_unit = PROGRESS_UNIT_IMAGES
    """A run counts images finished, those of earlier runs among them."""

    resumes_where_it_stopped = True
    """What is finished is in the sidecar, so a run that stopped goes on from there."""

    def __init__(  # pylint: disable=too-many-arguments
        self,
        rehu_path: Path | None = None,
        *,
        resource_id: str = "",
        extensions: tuple[str, ...] = CONTENT_IMAGE_EXTENSIONS,
        excluded_patterns: tuple[str, ...] = EXCLUDED_FILE_PATTERNS,
        working_size: int = DEFAULT_WORKING_IMAGE_SIZE,
        coordinator: RenameCoordinator | None = None,
        extractor: ImageExtractor | None = None,
    ) -> None:
        super().__init__()
        self.__coordinator: Final = coordinator if coordinator is not None else DEFAULT_RENAME_COORDINATOR
        self.__extractor: Final = extractor if extractor is not None else DEFAULT_IMAGE_EXTRACTOR
        self.__wake: Final = Event()
        """Set by whatever the run may be waiting for."""
        self.__answers: Final[deque[Extraction]] = deque()
        """What the extractor's threads answered and the run has not looked at yet."""
        self.__location = self.__coordinator.track_announced(rehu_path) if rehu_path is not None else None
        self.resource_id = resource_id
        self.extensions = extensions
        self.excluded_patterns = excluded_patterns
        self.working_size = working_size
        self.label = self.__derived_label()
        self.__outcome: JobOutcome | None = None
        self.__done = 0
        self.__total = 0
        self.__broken = 0
        self.__unreadable: set[Path] = set()
        self.__asked = 0
        """How many images are asked for and not answered."""
        self.__gathered = 0
        """How many results came since the last write."""
        self.__gathering_since = 0.0

    # region What the queue reads

    @property
    def source(self) -> Path | None:  # pyright: ignore[reportIncompatibleVariableOverride]
        """This job's record, as it is now: a rename mid-run answers the new path."""
        return self.__location.path if self.__location is not None else None

    @property
    def outcome(self) -> JobOutcome | None:
        """What the last finished run found, as one line; not clean when an image or an archive could not be read.

        :returns: ``None`` before a run has finished.
        """
        return self.__outcome

    def validate(self) -> str | None:
        """Say whether this scan can start. Nothing is asked of the disk, whose share may be off for a while.

        :returns: ``None`` when it can, else what is wrong.
        """
        path = self.source
        if path is None:
            return "This task has no resource."
        if path.suffix.lower() != REHU_SUFFIX:
            return f"Only the images of a {REHU_SUFFIX} record can be scanned: {path}"
        return None

    def reset(self) -> None:
        """Drop the last run's outcome, so a retry reports its own; what it finished is in the sidecar."""
        super().reset()
        self.__outcome = None

    # endregion

    # region Being asked to stop, while the run may be waiting for an image

    def pause(self) -> None:
        """Record a pause request (:meth:`~rehuco_core.tasks.TaskJob.pause`), and wake the run to it."""
        super().pause()
        self.__wake.set()

    def cancel(self) -> bool:
        """Record a cancel request (:meth:`~rehuco_core.tasks.TaskJob.cancel`), and wake the run to it.

        :returns: whether it was taken.
        """
        taken = super().cancel()
        self.__wake.set()
        return taken

    def give_way(self) -> None:
        """Record a request to give way (:meth:`~rehuco_core.tasks.TaskJob.give_way`), and wake the run to it."""
        super().give_way()
        self.__wake.set()

    # endregion

    # region Running

    def run(self, control: JobControl) -> None:
        """Scan every image that is not finished, and drop what is known of images that are gone.

        :param control: the engine's face to this job.
        :raises JobWaiting: the record's share does not answer, or its lock is held elsewhere.
        :raises JobFailed: the record is gone, or its sidecar is not one this build may write, or cannot be written.
        """
        while True:
            try:
                self.__scan(self.__resource_path(), control)
            except RecordMovedError:
                continue
            break
        self.__outcome = JobOutcome(self.__summary(), not self.__broken and not self.__unreadable)
        LOG.info("%s: %s", self.label, self.__summary())

    def __scan(self, path: Path, control: JobControl) -> None:
        """One pass over the record's images, listed where it is now.

        :param path: the record.
        :param control: the engine's face to this job.
        :raises RecordMovedError: the record moved, so the listing names files that are not there any more.
        """
        self.__require_share(path)
        listing = self.__listed(path)
        if listing.unreadable:
            # a share that went away reads as unreadable too, and is no reason to say anything about the images
            self.__require_share(path)
        self.__unreadable = set(listing.unreadable)
        for unreadable in listing.unreadable:
            LOG.warning("%s could not be read, so its images were not scanned.", unreadable)

        wanted: dict[ScanKey, ContentImageEntry] = {}
        for entry in listing.entries:
            wanted.setdefault(scan_key(entry), entry)
        store = PreviewStore.of(path, self.__coordinator)
        with store.scanning():
            self.__on_sidecar(store.load_to_write)
            if gone := store.take_listing(listing, path):
                LOG.info("Dropping what was known of %d images that are gone.", gone)
            known = store.scans()

            unfinished = [
                entry for key, entry in wanted.items() if not known.get(key, UNKNOWN).is_finished(self.working_size)
            ]
            self.__total = len(wanted)
            self.__done = len(wanted) - len(unfinished)
            self.__broken = sum(known[key].error is not None for key in wanted.keys() & known.keys())
            control.report(self.__done, self.__total)
            # an image listed and never looked at has a row that says nothing
            unmeasured = [entry for key, entry in wanted.items() if known.get(key, UNKNOWN) == UNKNOWN]
            self.__each(store, path, unmeasured, None, control)
            self.__each(store, path, unfinished, self.working_size, control)
            # the listing, and the images that are gone, when no batch took them along
            self.__on_sidecar(store.write)

    def __listed(self, path: Path) -> ContentImageListing:
        """The record's images.

        :param path: the record.
        :returns: the images, and what could not be read.
        :raises RecordMovedError: the record moved while they were listed.
        :raises JobFailed: the record is not there.
        """
        # every extension known, whichever of them this machine's settings show: the sidecar is everyone's
        extensions = tuple(dict.fromkeys((*CONTENT_IMAGE_EXTENSIONS, *self.extensions)))
        listing = ContentImageScanner(path, extensions, self.__coordinator, self.excluded_patterns).listing()
        with self.__coordinator.holding():
            if self.source != path:
                raise RecordMovedError
            if not path.exists():
                self.__require_share(path)
                raise JobFailed(f"The resource no longer exists: {path}")
        return listing

    def __each(
        self,
        store: PreviewStore,
        path: Path,
        entries: Collection[ContentImageEntry],
        working_size: int | None,
        control: JobControl,
    ) -> None:
        """Have each image extracted, writing the results in batches.

        A stop is obeyed whether or not an image is in work: what waits is withdrawn, what is being read is finished,
        and what is finished is written.

        :param store: the record's store.
        :param path: the record, where the images were listed.
        :param entries: the images.
        :param working_size: the working image size, or ``None`` for the images' sizes alone.
        :param control: the engine's face to this job.
        :raises RecordMovedError: the record moved; what was finished is written.
        """
        self.__gathered = 0
        try:
            with self.__extractor.asker(store, self.__coordinator, ReadRank.JOB) as asker:
                try:
                    self.__ask_for_all(asker, path, deque(entries), working_size, control)
                finally:
                    self.__asked -= asker.withdraw()
                    while self.__asked:
                        self.__wake.clear()
                        if not self.__hear(None, control):
                            self.__wake.wait()
        except JobPaused, JobCanceled:
            self.__write(store, stopping=True)
            raise
        except RecordMovedError:
            self.__write(store)
            raise
        self.__write(store)

    def __ask_for_all(
        self,
        asker: ImageAsker,
        path: Path,
        waiting: deque[ContentImageEntry],
        working_size: int | None,
        control: JobControl,
    ) -> None:
        """Ask for each image, a few at a time, and take the answers.

        :param asker: whom to ask.
        :param path: the record, where the images were listed.
        :param waiting: the images, emptied.
        :param working_size: the working image size, or ``None`` for the images' sizes alone.
        :param control: the engine's face to this job.
        :raises RecordMovedError: the record moved.
        """
        batch_size = BATCH_SIZES if working_size is None else BATCH_IMAGES
        while waiting or self.__asked:
            # cleared before anything is looked at, so what comes after the look ends the wait
            self.__wake.clear()
            self.checkpoint()
            if self.source != path:
                raise RecordMovedError
            self.__ask_for_more(asker, waiting, working_size, control)
            heard = self.__hear(path, control)
            due = self.__gathering_since + BATCH_SECONDS - time.monotonic() if self.__gathered else None
            if self.__gathered >= batch_size or (due is not None and due <= 0):
                self.__write(asker.store)
                asker.close_idle_archives()
            elif self.__asked and not heard:
                self.__wake.wait(due)

    def __ask_for_more(
        self,
        asker: ImageAsker,
        waiting: deque[ContentImageEntry],
        working_size: int | None,
        control: JobControl,
    ) -> None:
        """Ask for images until enough are asked for, passing over those the store has by now.

        :param asker: whom to ask.
        :param waiting: the images not asked for yet.
        :param working_size: the working image size, or ``None`` for the images' sizes alone.
        :param control: the engine's face to this job.
        """
        while waiting and self.__asked < self.__extractor.workers * ASKED_PER_WORKER:
            entry = waiting.popleft()
            if (entry.archive or entry.file) in self.__unreadable:
                continue
            if asker.ask(entry, working_size, self.__on_answer):
                self.__asked += 1
            elif working_size is not None:
                # a viewer had it extracted since the run began
                known = asker.store.scan(scan_key(entry))
                self.__count(known is not None and known.error is not None, control)

    def __on_answer(self, extraction: Extraction) -> None:
        """Take an answer over to the run; called on a thread of the extractor.

        :param extraction: the answer.
        """
        self.__answers.append(extraction)
        self.__wake.set()

    def __hear(self, path: Path | None, control: JobControl) -> bool:
        """Look at every answer that has come.

        :param path: the record, where the images were listed; ``None`` for a run that is ending, which has nothing to
            say of an archive it could not read.
        :param control: the engine's face to this job.
        :returns: whether there was any.
        :raises RecordMovedError: an archive could not be read because the record moved.
        :raises JobWaiting: or because its share does not answer.
        """
        heard = False
        while self.__answers:
            heard = True
            extraction = self.__answers.popleft()
            self.__asked -= 1
            if extraction.unreadable is not None:
                if path is not None:
                    self.__pass_over(extraction.unreadable, path)
            elif (image := extraction.image) is not None:
                if not self.__gathered:
                    self.__gathering_since = time.monotonic()
                self.__gathered += 1
                if image.error is not None:
                    LOG.warning("%s could not be scanned: %s", extraction.entry.name, image.error)
                if not image.is_size_only:
                    self.__count(image.error is not None, control)
        return heard

    def __pass_over(self, error: ContentUnreadableError, path: Path) -> None:
        """Ask for no more images of an archive or a file that could not be read.

        :param error: what is wrong with it.
        :param path: the record, where the images were listed.
        :raises RecordMovedError: it is the rename's doing: the record is listed again where it is now.
        :raises JobWaiting: the record's share does not answer.
        """
        if self.source != path:
            raise RecordMovedError
        self.__require_share(path)
        if error.path not in self.__unreadable:
            self.__unreadable.add(error.path)
            LOG.warning("%s", error)

    def __count(self, broken: bool, control: JobControl) -> None:
        """Count an image as finished, and report it.

        :param broken: whether it could not be scanned.
        :param control: the engine's face to this job.
        """
        self.__done += 1
        self.__broken += broken
        control.report(self.__done, self.__total)

    def __write(self, store: PreviewStore, *, stopping: bool = False) -> None:
        """Have what was gathered written, unless that is nothing.

        :param store: the record's store, which has the results.
        :param stopping: whether the run is being stopped. Then a viewer's results are written though the scan has none
            of its own, their timer going with the scan (:meth:`~rehuco_core.PreviewStore.scanning`), and results that
            cannot be written now are let go: the stop is what was asked for.
        """
        gathered, self.__gathered = self.__gathered, 0
        if not gathered and not stopping:
            return
        try:
            self.__on_sidecar(store.write)
        except (JobWaiting, JobFailed) as error:
            if not stopping:
                raise
            LOG.warning("What was found last was not written: %s", error)

    def __on_sidecar(self, work: Callable[[], None]) -> None:
        """Have the store read or write the sidecar, a failure said as the queue takes it.

        :param work: what to have it do.
        :raises JobWaiting: the share does not answer, someone else holds the record's lock or the file, or a move of
            the record is unfinished.
        :raises JobFailed: the file is not one this build may write, or it could not be written.
        """
        try:
            work()
        except (RecordLockedError, RecordMovingError) as error:
            raise JobWaiting(str(error), LOCKED_RETRY_SECONDS) from error
        except ScanSidecarError as error:
            raise JobFailed(str(error)) from error
        except (OSError, sqlite3.Error) as error:
            self.__require_share(self.__resource_path())
            if getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_BUSY:
                raise JobWaiting("The scan file is being used by another program", LOCKED_RETRY_SECONDS) from error
            raise JobFailed(f"The scan could not be written: {error}") from error

    @staticmethod
    def __require_share(path: Path) -> None:
        """Wait for the record's share when it does not answer.

        :param path: the record.
        :raises JobWaiting: it does not.
        """
        if presence_of(path.parent) is Presence.OFFLINE:
            device = device_of(path)
            raise JobWaiting(f"Waiting for the share: {device.host or device.root}", OFFLINE_RETRY_SECONDS)

    def __resource_path(self) -> Path:
        """The record this scan works on, where it is now.

        :returns: the ``.rehu``.
        :raises ValueError: the job was built without a path and never given a state.
        """
        path = self.source
        if path is None:
            raise ValueError("An image scan has no resource to work on.")
        return path

    def __summary(self) -> str:
        """What the run found.

        :returns: one line: the images, then what could not be read, if anything.
        """
        parts = [f"Images scanned: {self.__done - self.__broken} of {self.__total}"]
        if self.__broken:
            parts.append(f"broken: {self.__broken}")
        if self.__unreadable:
            parts.append(f"archives or files that could not be read: {len(self.__unreadable)}")
        return ", ".join(parts)

    # endregion

    # region Being written down

    def capture_state(self) -> dict[str, Any]:
        """Hand over what this job needs to be itself again in a later run.

        :returns: the state, JSON primitives only.
        """
        path = self.source
        return {
            STATE_PATH_KEY: str(path) if path is not None else "",
            STATE_RESOURCE_ID_KEY: self.resource_id,
            STATE_EXTENSIONS_KEY: list(self.extensions),
            STATE_EXCLUDED_PATTERNS_KEY: list(self.excluded_patterns),
            STATE_WORKING_SIZE_KEY: self.working_size,
        }

    def restore_state(self, state: dict[str, Any]) -> None:
        """Become the job that captured ``state``.

        :param state: whatever this class's own :meth:`capture_state` wrote.
        :raises ValueError: the state does not describe a scan.
        """
        path = state.get(STATE_PATH_KEY)
        if not isinstance(path, str) or not path:
            raise ValueError("A saved image scan names no resource.")
        resource_id = state.get(STATE_RESOURCE_ID_KEY)
        extensions = state.get(STATE_EXTENSIONS_KEY)
        excluded = state.get(STATE_EXCLUDED_PATTERNS_KEY)
        for names in (extensions, excluded):
            if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
                raise ValueError("A saved image scan's extensions or exclusions are not lists of names.")
        working_size = state.get(STATE_WORKING_SIZE_KEY)
        if not isinstance(working_size, int) or working_size <= 0:
            raise ValueError(f"A saved image scan's working image size is not a size: {working_size!r}")
        self.__location = self.__coordinator.track(Path(path))
        self.resource_id = resource_id if isinstance(resource_id, str) else ""
        self.extensions = tuple(extensions or ())
        self.excluded_patterns = tuple(excluded or ())
        self.working_size = working_size
        self.label = self.__derived_label()

    # endregion

    def __derived_label(self) -> str:
        """This job's name, e.g. ``"Scan images - Hands Pack"``.

        :returns: the name, the resource's in it when there is one.
        """
        path = self.source
        return "Scan images" if path is None else f"Scan images - {resource_name(path)}"


# registered at import, by the module that owns the class ([[appendices.task-queue#lifetime]])
DEFAULT_TASK_JOB_REGISTRY.register(SCAN_IMAGES_KIND, ScanImagesJob)
