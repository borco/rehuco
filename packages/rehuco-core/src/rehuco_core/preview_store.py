"""What is known of a record's content images, shared by everything that reads or extracts them
([[reference-images#extraction]], #801).

One store per record: the scan sidecar's rows, and the results not written to it yet. Whoever looks an image up sees
both, so nothing is extracted twice, however many viewers and scans are at the same record.

**Results are written in batches**, each under the record's lock ([[sync#lock-file]]) and inside the rename barrier.
There are two ways to have it done:

- **quietly**, for a viewer, which has the originals to show whatever happens (:meth:`PreviewStore.put`,
  :meth:`PreviewStore.flush`). A lock held elsewhere, or a share that is away, keeps the batch for the next write. A
  file or a folder that may not be written stops the writing for as long as the store lives.
- **or an error**, for a scan, whose row says what went wrong (:meth:`PreviewStore.write`). While one is at the store
  (:meth:`PreviewStore.scanning`) the quiet writes go on, and give nothing up.

**Nothing is written while a move of the record is unfinished** (:meth:`PreviewStore.pause_writes`): a copying move
compares the original's files by size and date, and one that changed in the middle fails it
([[mounts-and-storage#staged-move]]). The store follows the record, so the batch is written where it ends up.

**The steps that ran on an image** (:mod:`~rehuco_core.analysis_steps`, #803), and what each found, are held and written
the same way, after the images. A step that failed is remembered here and not in the file, so nobody waits for it again
while the store lives, and a later one tries it again.

**No method here is called inside** :meth:`~rehuco_core.RenameCoordinator.holding`: each enters it itself, and entering
it twice would keep a rename waiting for the very reader that waits for it.
"""

import errno
import logging
import sqlite3
import threading
from collections.abc import Collection, Generator, Iterable, Mapping
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import ClassVar, Final, Self
from weakref import WeakSet

from .analysis_steps import REDACT_STEP, AnalysisStep, AnalysisWish, ModelIdentity, StepRecord
from .blur_regions import BlurBox
from .image_keys import ScanKey
from .record_file_lock import locked_record
from .rehu_content_images import ContentImageListing, ContentImageScanner
from .rename_coordination import DEFAULT_RENAME_COORDINATOR, RenameCoordinator
from .scan_sidecar import (
    ImageScan,
    ListedImage,
    ScannedImage,
    ScanSidecar,
    ScanSidecarError,
    listed_images,
    read_sidecar,
    scan_key,
)
from .scan_sidecar_names import scan_sidecar_path

LOG: Final = logging.getLogger(__name__)

STORE_BATCH_IMAGES: Final = 64
"""How many results put into a store make it write them, sizes alone not counted: about 2 MB of working images."""

STORE_BATCH_SECONDS: Final = 5.0
"""How long after the first unwritten result they are written, however few they are."""


class RecordMovingError(OSError):
    """A store was asked to write while a move of its record is unfinished.

    :param record: the ``.rehu``.
    """

    def __init__(self, record: Path) -> None:
        super().__init__(f"{record} is being moved")


class PreviewStore:  # pylint: disable=too-many-instance-attributes
    """One record's scan rows and unwritten results. Built by :meth:`of`, so that every user of a record shares one.

    Safe to use from any thread. Two locks: one for what is held in memory, never kept across a file; one for writing,
    so two batches never meet in the file. That one is taken before the rename barrier is entered: whoever waits for
    a write to finish, which can take as long as a record's lock is waited for, holds up no rename meanwhile.

    :param record: the ``.rehu``; followed as it is renamed.
    :param coordinator: the rename barrier to work inside.
    """

    __stores: ClassVar[WeakSet[Self]] = WeakSet()
    __stores_lock: ClassVar[threading.Lock] = threading.Lock()

    def __init__(self, record: Path, coordinator: RenameCoordinator) -> None:
        self.__coordinator: Final = coordinator
        self.__location: Final = coordinator.track_announced(record)
        self.__writing: Final = threading.Lock()
        self.__lock: Final = threading.Lock()
        # all of it under the lock
        self.__scans: dict[ScanKey, ImageScan] = {}
        self.__unwritten: dict[ScanKey, ScannedImage] = {}
        self.__stamps: dict[ScanKey, dict[str, StepRecord]] = {}
        self.__unwritten_stamps: Final[dict[ScanKey, dict[str, StepRecord]]] = {}
        self.__failed: Final[dict[ScanKey, dict[str, tuple[int, ModelIdentity | None]]]] = {}
        """The version and the model of each step that failed on an image, by the step's name."""
        self.__gone: set[ScanKey] = set()
        self.__listing: tuple[ListedImage, ...] | None = None
        self.__gathered = 0
        """The results put since the last time they were to be written, whether or not they were; sizes alone aside."""
        self.__scanning = 0
        self.__timer: threading.Timer | None = None
        self.__paused = False
        self.__refused = False

    @classmethod
    def of(cls, record: Path, coordinator: RenameCoordinator | None = None) -> Self:
        """The store of a record: the one in use, or a new one.

        Held weakly here: a store goes with its last user, or with its last batch if that is still to be written.

        :param record: the ``.rehu``.
        :param coordinator: the rename barrier to work inside; the process-wide one when ``None``.
        :returns: the store, not loaded when it is new (:meth:`load`).
        """
        if coordinator is None:
            coordinator = DEFAULT_RENAME_COORDINATOR
        with cls.__stores_lock:
            created = cls(record, coordinator)
            for store in cls.__stores:
                if store.is_of(created.record, coordinator):
                    return store
            cls.__stores.add(created)
            return created

    @property
    def record(self) -> Path:
        """The ``.rehu``, where it is now."""
        return self.__location.path

    def is_of(self, record: Path, coordinator: RenameCoordinator) -> bool:
        """Whether this is the store of a record.

        :param record: the ``.rehu``, where it is now.
        :param coordinator: the rename barrier its user works inside.
        :returns: whether both are this store's.
        """
        return self.__coordinator is coordinator and self.record == record

    # region Looking up

    def scans(self) -> dict[ScanKey, ImageScan]:
        """What is known of every image, written or not.

        :returns: a copy, by the images' keys.
        """
        with self.__lock:
            return dict(self.__scans)

    def scan(self, key: ScanKey) -> ImageScan | None:
        """What is known of one image, written or not.

        :param key: the image.
        :returns: it, or ``None`` when nothing is.
        """
        with self.__lock:
            return self.__scans.get(key)

    def working_image(self, key: ScanKey) -> bytes | None:
        """One image's working image, from memory while it is unwritten, else from the sidecar.

        :param key: the image.
        :returns: the WebP bytes, or ``None`` when there is none, or it cannot be read.
        """
        with self.__lock:
            scan = self.__scans.get(key)
            unwritten = self.__unwritten.get(key)
        if scan is None or scan.made_for is None:
            return None
        if unwritten is not None:
            return unwritten.working.webp if unwritten.working is not None else None
        with self.__coordinator.holding():
            return read_sidecar(self.record, lambda sidecar: sidecar.working_image(key), None)

    def blur_boxes(self, key: ScanKey) -> tuple[BlurBox, ...] | None:
        """The regions of an image that can be blurred, written or not (#324).

        :param key: the image.
        :returns: them, whatever version or model found them; ``None`` when nobody has looked for any yet.
        """
        with self.__lock:
            record = self.__stamps.get(key, {}).get(REDACT_STEP)
        return None if record is None else record.findings.blur_boxes

    def missing_steps(self, key: ScanKey, wish: AnalysisWish) -> tuple[AnalysisStep, ...]:
        """Which of the steps someone wants an image still lacks, written or not: what is to run on it, and what a
        viewer that waits for the steps still waits for.

        A step at version 0 is never lacked. An image stamped by an older version, or with another model, lacks the step
        only for a wish that redoes the outdated; one stamped by a newer version never does, so two versions of the app
        never undo each other's work.

        :param key: the image.
        :param wish: what is wanted.
        :returns: the steps, in the wish's order; none for a broken image, which has nothing to look at.
        """
        with self.__lock:
            scan = self.__scans.get(key)
            if scan is not None and scan.error is not None:
                return ()
            stamps = self.__stamps.get(key, {})
            failed = {} if wish.retry_failed else self.__failed.get(key, {})
        missing: list[AnalysisStep] = []
        for step in wish.steps:
            stamped = stamps.get(step.name)
            lacks = step.version > 0 and (stamped is None or (wish.redo_outdated and step.outdates(stamped)))
            if lacks and failed.get(step.name) != (step.version, step.model):
                missing.append(step)
        return tuple(missing)

    # endregion

    # region Loading

    def load(self) -> None:
        """Read the sidecar's rows, one that cannot be read being as good as none; what is unwritten stays."""
        with self.__writing, self.__coordinator.holding():
            self.__adopt(*read_sidecar(self.record, lambda sidecar: (sidecar.scans(), sidecar.stamps()), ({}, {})))

    def load_to_write(self) -> None:
        """:meth:`load`, or an error: under the record's lock, a write that crashed being rolled back first.

        :raises RecordMovingError: a move of the record is unfinished.
        :raises OSError: the record's lock is held elsewhere, or the file could not be reached.
        :raises ScanSidecarError: the file is not a scan this build may write.
        :raises sqlite3.Error: it could not be read now.
        """
        with self.__writing, self.__coordinator.holding():
            if self.__writes_paused():
                raise RecordMovingError(self.record)
            path = scan_sidecar_path(self.record)
            if not path.exists():
                self.__adopt({}, {})
                return
            with locked_record(self.record, user=None), ScanSidecar.open_to_write(path) as sidecar:
                self.__adopt(sidecar.scans(), sidecar.stamps())

    def __adopt(self, scans: dict[ScanKey, ImageScan], stamps: dict[ScanKey, dict[str, StepRecord]]) -> None:
        """Take the file's rows and stamps, with what is not in it yet on top.

        :param scans: the rows.
        :param stamps: the stamps.
        """
        with self.__lock:
            for key in self.__gone:
                scans.pop(key, None)
                stamps.pop(key, None)
            for key, result in self.__unwritten.items():
                scans[key] = result.scan
            for key, records in self.__unwritten_stamps.items():
                stamps.setdefault(key, {}).update(records)
            self.__scans = scans
            self.__stamps = stamps

    # endregion

    # region Taking results

    def put(self, results: Iterable[ScannedImage]) -> None:
        """Take results, to be written with others: at once when :data:`STORE_BATCH_IMAGES` have gathered, on this
        thread, and otherwise :data:`STORE_BATCH_SECONDS` after the first of them.

        :param results: the results; each replaces whatever was known of its image.
        """
        with self.__lock:
            self.__take(results)
            due = self.__gathered >= STORE_BATCH_IMAGES
            if not due:
                self.__start_timer()
        if due:
            self.flush()

    def stamp(self, key: ScanKey, records: Mapping[str, StepRecord]) -> None:
        """Take word that steps ran on an image, and what they found; written by the timer, or with the next batch.

        :param key: the image.
        :param records: what is to be kept of each step, by its name.
        """
        with self.__lock:
            self.__stamps.setdefault(key, {}).update(records)
            failed = self.__failed.get(key, {})
            for name in records:
                failed.pop(name, None)
            # held though writing was refused, unlike a working image: a few bytes, which loading again must not lose
            self.__unwritten_stamps.setdefault(key, {}).update(records)
            self.__start_timer()

    def fail(self, key: ScanKey, steps: Iterable[AnalysisStep]) -> None:
        """Take word that steps failed on an image; held in memory only.

        :param key: the image.
        :param steps: the steps.
        """
        with self.__lock:
            self.__failed.setdefault(key, {}).update({step.name: (step.version, step.model) for step in steps})

    def take_listing(self, listing: ContentImageListing, record: Path) -> int:
        """Take a listing of the record's images, and forget the images that are gone; written with the next batch.

        One that is not complete, an archive or a folder of it unread, says nothing: the missing images may be there.
        Neither does one of a record that has moved since. An image that is only hidden, by the extensions or the
        exclusions the listing was made with, is not gone: those are this machine's settings, and the sidecar is
        everyone's. Reads the disk, so called off the GUI thread.

        :param listing: the listing.
        :param record: the ``.rehu`` it was made for, where it was then.
        :returns: how many images were forgotten.
        """
        if listing.unreadable:
            return 0
        listed = listed_images(listing.entries, record)
        gone = self.__gone_from(record, self.scans().keys() - {one.key for one in listed})
        with self.__coordinator.holding():
            if self.record != record or not record.exists():
                return 0
        with self.__lock:
            for key in gone:
                self.__scans.pop(key, None)
                self.__unwritten.pop(key, None)
                self.__stamps.pop(key, None)
                self.__unwritten_stamps.pop(key, None)
                self.__failed.pop(key, None)
            self.__gone |= gone
            self.__listing = listed
        return len(gone)

    def __gone_from(self, record: Path, missing: Collection[ScanKey]) -> set[ScanKey]:
        """Which images missing from a listing are nowhere in the record, whatever the settings hide.

        :param record: the ``.rehu``.
        :param missing: the images.
        :returns: those that are gone; none when something could not be read.
        """
        if not missing:
            return set()
        extensions = tuple({PurePosixPath(name).suffix.lower() for name, *_ in missing})
        everything = ContentImageScanner(record, extensions, self.__coordinator, ()).listing()
        if everything.unreadable:
            return set()
        return set(missing) - {scan_key(entry) for entry in everything.entries}

    def __take(self, results: Iterable[ScannedImage]) -> None:
        """Hold results until they are written; the lock is held.

        Once writing has stopped there is no file for a working image to go to, so only what was measured is held. A
        result that is a size only takes nothing away that a scan of the image found, here as in the file.

        :param results: the results.
        """
        for result in results:
            # sizes are a few dozen bytes each, and the timer writes them: not worth a write every so many
            self.__gathered += not result.is_size_only
            self.__gone.discard(result.key)
            known = self.__scans.get(result.key)
            held = self.__unwritten.get(result.key)
            keeps = result.is_size_only and known is not None and known.error is None
            if keeps and held is not None:
                result = replace(held, width=result.width, height=result.height)
            if self.__refused:
                result = replace(result, working=None)
            else:
                self.__unwritten[result.key] = result
            if keeps and known is not None and held is None:
                self.__scans[result.key] = replace(known, width=result.width, height=result.height)
            else:
                self.__scans[result.key] = result.scan

    # endregion

    # region Writing

    def flush(self) -> None:
        """Write what is unwritten now, saying nothing when that cannot be done; for a dock hidden or a document
        closed. Waits for a lock held elsewhere, so called off the GUI thread."""
        with self.__lock:
            if self.__refused or self.__paused:
                return
        try:
            self.write()
        except (ScanSidecarError, OSError, sqlite3.Error) as error:
            if self.__is_refusal(error) and self.__gives_up():
                LOG.info("The previews of %s are not kept: %s", self.record, error)
                self.__stop_writing()
            else:
                LOG.debug("The previews of %s were not written yet: %s", self.record, error)

    def write(self, results: Iterable[ScannedImage] = ()) -> None:
        """Write what is unwritten now, or raise; it stays unwritten then.

        A sidecar is created for results only, never for a listing alone.

        :param results: more results, written with the rest.
        :raises RecordMovingError: a move of the record is unfinished.
        :raises OSError: the record's lock is held elsewhere, the record is gone, or the file could not be written.
        :raises ScanSidecarError: the file is not a scan this build may write.
        :raises sqlite3.Error: it could not be written now.
        """
        with self.__lock:
            # whoever asks for an error is answered about the file as it is now
            self.__refused = False
            self.__take(results)
        with self.__writing, self.__coordinator.holding():
            with self.__lock:
                if self.__paused:
                    raise RecordMovingError(self.record)
                self.__stop_timer()
                self.__gathered = 0
                batch = list(self.__unwritten.values())
                stamps = {key: dict(records) for key, records in self.__unwritten_stamps.items()}
                gone = set(self.__gone)
                listing = self.__listing
            if not batch and not stamps and not gone and listing is None:
                return
            record = self.record
            if not record.exists():
                raise FileNotFoundError(f"the resource no longer exists: {record}")
            path = scan_sidecar_path(record)
            if not batch and not path.exists():
                return
            with locked_record(record, user=None), ScanSidecar.open_to_write(path) as sidecar:
                if gone:
                    sidecar.drop(gone)
                if batch:
                    sidecar.write(batch)
                if stamps:
                    # after the images, whose rows they go to; one whose image has none yet waits for it
                    for key in sidecar.stamp(stamps):
                        del stamps[key]
                if listing is not None and sidecar.listing() != listing:
                    sidecar.replace_listing(listing)
            self.__forget_written(batch, stamps, gone, listing)

    def __forget_written(
        self,
        batch: list[ScannedImage],
        stamps: dict[ScanKey, dict[str, StepRecord]],
        gone: set[ScanKey],
        listing: tuple[ListedImage, ...] | None,
    ) -> None:
        """Let go of what a write put in the file, and of nothing that came while it ran.

        :param batch: the results written.
        :param stamps: the stamps written.
        :param gone: the images dropped.
        :param listing: the listing written, if any.
        """
        with self.__lock:
            for result in batch:
                if self.__unwritten.get(result.key) is result:
                    del self.__unwritten[result.key]
            for key, records in stamps.items():
                # one image's stamps that changed meanwhile are written again, all of them
                if self.__unwritten_stamps.get(key) == records:
                    del self.__unwritten_stamps[key]
            self.__gone -= gone
            if self.__listing is listing:
                self.__listing = None

    @staticmethod
    def __is_refusal(error: Exception) -> bool:
        """Whether a write that failed would fail again: the file is not ours, or it may not be written.

        :param error: what the write raised.
        :returns: whether to stop writing.
        """
        if isinstance(error, sqlite3.OperationalError):
            # the low byte is the error, the rest its detail
            return getattr(error, "sqlite_errorcode", 0) & 0xFF == sqlite3.SQLITE_READONLY
        if isinstance(error, OSError):
            return isinstance(error, PermissionError) or error.errno == errno.EROFS
        # no scan of ours, or a damaged one
        return True

    @contextmanager
    def scanning(self) -> Generator[None]:
        """Have a scan at this store (#802): until it is over, a file that may not be written is the scan's to report,
        by its own :meth:`write`, and nothing meant for the file is let go of quietly before that.

        At the end the quiet write still to come is called off, and one that is running waited for: the next task may
        be a move, which refuses an original that changes while it is compared. What is unwritten goes with the next
        write.

        :yields: nothing; the block scans.
        """
        with self.__lock:
            self.__scanning += 1
            self.__refused = False
        try:
            yield
        finally:
            with self.__lock:
                self.__scanning -= 1
                self.__stop_timer()
            with self.__writing:
                pass

    def __gives_up(self) -> bool:
        """Whether a refused quiet write ends the writing: not while a scan is there to say so."""
        with self.__lock:
            return not self.__scanning

    def __stop_writing(self) -> None:
        """Give up on the file for as long as this store lives, letting go of the working images meant for it."""
        with self.__lock:
            self.__refused = True
            self.__stop_timer()
            unwritten, self.__unwritten = self.__unwritten, {}
            self.__gone.clear()
            self.__listing = None
            self.__take(unwritten.values())

    @property
    def writes_refused(self) -> bool:
        """Whether a quiet write found that the file may not be written, so what is extracted now is not kept."""
        with self.__lock:
            return self.__refused

    # endregion

    # region Pausing for a move

    def pause_writes(self, *, wait: bool = True) -> None:
        """Write nothing until :meth:`resume_writes`: a move of the record is unfinished.

        :param wait: return only once a write that is running has finished, so none is left for the move to meet; it
            can take as long as a record's lock is waited for, so the GUI thread passes ``False``.
        """
        with self.__lock:
            self.__paused = True
            self.__stop_timer()
        if wait:
            with self.__writing:
                pass

    def resume_writes(self) -> None:
        """The move is over, however it ended: what gathered meanwhile is written shortly, where the record is now."""
        with self.__lock:
            self.__paused = False
            if self.__unwritten or self.__unwritten_stamps:
                self.__start_timer()

    def __writes_paused(self) -> bool:
        """Whether a move of the record is unfinished."""
        with self.__lock:
            return self.__paused

    # endregion

    # region The timer

    def __start_timer(self) -> None:
        """Have the results written :data:`STORE_BATCH_SECONDS` from now, unless that is arranged already or nothing
        may be written; the lock is held.

        A daemon thread, so a batch still to be written never holds the process open.
        """
        if self.__timer is not None or self.__paused or self.__refused:
            return
        self.__timer = threading.Timer(STORE_BATCH_SECONDS, self.flush)
        self.__timer.daemon = True
        self.__timer.start()

    def __stop_timer(self) -> None:
        """Call off the write the timer would make, or forget the timer whose write this is; the lock is held."""
        if self.__timer is not None:
            self.__timer.cancel()
            self.__timer = None

    # endregion
