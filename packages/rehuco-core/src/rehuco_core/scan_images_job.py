"""The image scan, as a task-queue job: fill a record's scan sidecar ([[reference-images#scan-sidecar]], #323).

One job per record, over every content image it has, inside its archives and loose. First the sizes, off the images'
headers, so a grid can be laid out early; then each image is read once, hashed, decoded and made its working image.

**The sidecar is the cursor.** Results are written in small batches, each one transaction, and an image already finished
is passed over, so a run that was paused, canceled or cut off by a crash goes on where the last batch ended.

**A row goes only when its image is known to be gone**: when every archive and folder of the resource could be read and
none holds it, not even one this machine's settings leave out. An archive that could not be opened keeps what is known
of its images. The sidecar goes through the record's :class:`~rehuco_core.PreviewStore`, shared with whoever else has
the record's images (#801).

**A broken image is a result**, kept with its reason and not tried again until the file changes. The run goes on, and
its outcome counts them.

Every read and write is made inside :meth:`~rehuco_core.RenameCoordinator.holding`, and the images are listed again when
the record moved meanwhile, so a rename mid-scan costs a listing.
"""

import io
import logging
import sqlite3
import time
from collections import deque
from collections.abc import Callable, Collection
from contextlib import closing
from pathlib import Path
from typing import Any, Final

from borco_core import Presence, device_of, presence_of

from .archive_cache import HEADER_BYTES, ArchiveCache, ContentUnreadableError
from .constants import CONTENT_IMAGE_EXTENSIONS, EXCLUDED_FILE_PATTERNS, REHU_SUFFIX
from .image_scanning import DEFAULT_WORKING_IMAGE_SIZE, decode_error_text, read_image_size, scan_image
from .preview_store import PreviewStore, RecordMovingError
from .record_file_lock import RecordLockedError
from .rehu_content_images import ContentImageEntry, ContentImageListing, ContentImageScanner
from .rename_coordination import DEFAULT_RENAME_COORDINATOR, RenameCoordinator
from .resource_scoping import resource_name
from .save_record_job import LOCKED_RETRY_SECONDS, OFFLINE_RETRY_SECONDS
from .scan_sidecar import ImageScan, ScanKey, ScannedImage, ScanSidecarError, scan_key
from .tasks import (
    DEFAULT_TASK_JOB_REGISTRY,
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

type ImageWork = Callable[[ArchiveCache, ContentImageEntry], ScannedImage | None]
"""What one pass does with one image: its result, or ``None`` for nothing to write."""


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
    """

    kind: str = SCAN_IMAGES_KIND
    """The stable saved name."""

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
    ) -> None:
        super().__init__()
        self.__coordinator: Final = coordinator if coordinator is not None else DEFAULT_RENAME_COORDINATOR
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
        self.__each(store, path, unmeasured, self.__measured, BATCH_SIZES)

        def scanned(cache: ArchiveCache, entry: ContentImageEntry) -> ScannedImage:
            result = self.__scanned(cache, entry)
            self.__done += 1
            control.report(self.__done, self.__total)
            return result

        self.__each(store, path, unfinished, scanned, BATCH_IMAGES)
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
        self, store: PreviewStore, path: Path, entries: Collection[ContentImageEntry], work: ImageWork, batch_size: int
    ) -> None:
        """Do ``work`` with each image, writing the results in batches.

        One archive is open at a time, and none across a batch's end. A stop is obeyed between two images, once what is
        finished is written.

        :param store: the record's store.
        :param path: the record, where the images were listed.
        :param entries: the images.
        :param work: what to do with one.
        :param batch_size: how many results are written at once.
        :raises RecordMovedError: the record moved; what was finished is written.
        """
        pending = deque(entries)
        results: list[ScannedImage] = []
        gathering_since = time.monotonic()
        with closing(ArchiveCache(self.__coordinator, limit=1)) as cache:
            while pending:
                try:
                    self.checkpoint()
                except JobPaused, JobCanceled:
                    self.__write(store, results, stopping=True)
                    raise
                if self.source != path:
                    self.__write(store, results)
                    raise RecordMovedError
                entry = pending[0]
                if (entry.archive or entry.file) not in self.__unreadable:
                    try:
                        result = work(cache, entry)
                    except ContentUnreadableError as error:
                        if self.source != path:
                            # the rename's doing: the record is listed again where it is now
                            continue
                        self.__require_share(path)
                        self.__unreadable.add(error.path)
                        LOG.warning("%s", error)
                    else:
                        if result is not None:
                            results.append(result)
                pending.popleft()
                if len(results) >= batch_size or time.monotonic() - gathering_since >= BATCH_SECONDS:
                    self.__write(store, results)
                    results = []
                    cache.close_idle_handles()
                    gathering_since = time.monotonic()
        self.__write(store, results)

    def __write(self, store: PreviewStore, results: list[ScannedImage], *, stopping: bool = False) -> None:
        """Write a batch, unless there is nothing in it.

        :param store: the record's store.
        :param results: the results.
        :param stopping: whether the run is being stopped, when a batch that cannot be written now is let go: its images
            are scanned again next time, and the stop is what was asked for.
        """
        if not results:
            return
        try:
            self.__on_sidecar(lambda: store.write(results))
        except (JobWaiting, JobFailed) as error:
            if not stopping:
                raise
            LOG.warning("The last %d scanned images were not written: %s", len(results), error)

    @staticmethod
    def __measured(cache: ArchiveCache, entry: ContentImageEntry) -> ScannedImage | None:
        """One image's size, off its header.

        :param cache: what to read it through.
        :param entry: the image.
        :returns: its size, or ``None`` when the header does not say, which the scan proper explains.
        :raises ContentUnreadableError: its archive or file could not be read.
        """
        try:
            head = cache.fetch(entry, HEADER_BYTES)
            size = read_image_size(io.BytesIO(head))
            if size is None and len(head) == HEADER_BYTES:
                # a header past a large EXIF preview, or a format that keeps its own at the end
                size = read_image_size(io.BytesIO(cache.fetch(entry)))
        except ContentUnreadableError:
            raise
        # a member that is encrypted, or packed in a way zipfile does not know
        except Exception:  # pylint: disable=broad-exception-caught
            size = None
        return None if size is None else ScannedImage(scan_key(entry), *size)

    def __scanned(self, cache: ArchiveCache, entry: ContentImageEntry) -> ScannedImage:
        """One image scanned: read once, hashed, decoded, its working image made.

        :param cache: what to read it through.
        :param entry: the image.
        :returns: the result, with the reason when the image is broken.
        :raises ContentUnreadableError: its archive or file could not be read.
        """
        key = scan_key(entry)
        try:
            data = cache.fetch(entry)
        except ContentUnreadableError:
            raise
        # a member whose bytes are damaged, encrypted, or packed in a way zipfile does not know
        except Exception as error:  # pylint: disable=broad-exception-caught
            result = ScannedImage(key, error=decode_error_text(error))
        else:
            result = scan_image(key, data, self.working_size)
        if result.error is not None:
            self.__broken += 1
            LOG.warning("%s could not be scanned: %s", entry.name, result.error)
        return result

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
