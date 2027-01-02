"""The Content Images dock's model: the entries, their dimensions on demand, and the image source the
lightbox and the thumbnail loader decode through, over archive members and loose images alike (#221, #392).

Dimensions are held in memory, keyed by the tier-0 key ([[reference-images#image-identity]]): the ones stored
([[reference-images#scan-sidecar]], #323) as the images are listed, the others off each member's header the first time
a row needs them.

**A record that may be written is read through the one extractor** ([[reference-images#extraction]], #804): each
listing has a :class:`~.pack_extraction.PackExtraction`, which fills the sidecar with what is looked at and then with
the rest. Any other is read here, beside the extractor, and keeps nothing.
"""

import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Final, cast, override

from PySide6.QtCore import (
    QAbstractListModel,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QRunnable,
    QSize,
    Qt,
    QThreadPool,
    Signal,
    SignalInstance,
    Slot,
)
from PySide6.QtGui import QImage
from rehuco_core import (
    DEFAULT_IMAGE_ANALYZER,
    DEFAULT_IMAGE_EXTRACTOR,
    DEFAULT_RENAME_COORDINATOR,
    EXCLUDED_FILE_PATTERNS,
    AnalysisWish,
    ArchiveCache,
    ContentImageEntry,
    ImageAnalyzer,
    ImageExtractor,
    ImageMarks,
    PreviewStore,
    RenameCoordinator,
    ScanKey,
    enumerate_content_images,
    scan_key,
)

from ...fields.widgets.detection_markers import DetectionMarker, detection_markers
from ...fields.widgets.image_source import ImageDescription, decode_image, image_size
from ...fields.widgets.redaction_effect import Redaction
from ...settings.redaction_rules import RedactionRules
from .banners import archive_relative_path
from .jpeg_header import jpeg_header_is_cut
from .pack_extraction import PackExtraction, screen_rank
from .scan_reader import ScanReader
from .screen_analysis import ScreenAnalysis
from .screen_images import ScreenImages

type ModelIndex = QModelIndex | QPersistentModelIndex
type TierZeroKey = tuple[str, str, int, int]


@dataclass(slots=True)
class Redacting:
    """What a model's images are redacted by, shared with every source it has handed out, so a viewer already open
    follows a change. Not the model itself, which a source on a pool thread must not keep.

    :param rules: which parts and how; ``None`` while redaction is off.
    :param markers: whether thumbnails carry markers for what was found (#813).
    :param marks: what was made by hand for each of the record's images that has any (#814).
    """

    rules: RedactionRules | None = None
    markers: bool = False
    marks: Mapping[ScanKey, ImageMarks] = field(default_factory=dict)

    def marks_of(self, entry: ContentImageEntry) -> ImageMarks:
        """One image's marks.

        :param entry: the image.
        :returns: them; those of an untouched image when it has none.
        """
        return self.marks.get(scan_key(entry)) or ImageMarks()

    def redaction_of(self, scan: ScanReader, entry: ContentImageEntry) -> Redaction | None:
        """What is to be drawn over an image now (#325).

        :param scan: what is stored of it.
        :param entry: the image.
        :returns: it, or ``None`` for nothing.
        """
        if self.rules is None:
            return None
        return self.rules.redaction_of(scan.blur_boxes(entry), self.marks_of(entry))

    def is_unredacted(self, scan: ScanReader, entry: ContentImageEntry) -> bool:
        """Whether an image is to be redacted and nobody has looked for what in it (#817).

        :param scan: what is stored of it.
        :param entry: the image.
        :returns: whether that is so.
        """
        return self.rules is not None and self.rules.lacks_a_look(scan.blur_boxes(entry), self.marks_of(entry))

    def markers_of(self, scan: ScanReader, entry: ContentImageEntry) -> tuple[DetectionMarker, ...]:
        """The markers on an image's thumbnail (#813).

        :param scan: what is stored of it.
        :param entry: the image.
        :returns: them; none while they are not shown.
        """
        return detection_markers(scan.blur_boxes(entry), self.marks_of(entry)) if self.markers else ()


class ArchiveImageSource:  # pylint: disable=too-many-instance-attributes
    """An `ImageSource` over a pack's content images -- archive members and loose files (#392) -- read
    through the one extractor (#804) or an `ArchiveCache` (#221), or a thumbnail of one from its working image (#323).

    :param entries: the images, in browse order.
    :param cache: the open-handle cache to read them through.
    :param rehu_directory: the ``.rehu`` file's directory, which the description names archives
        relative to.
    :param scan: what is stored of them; ``None`` reads every image itself.
    :param images: what has them extracted as they are drawn; ``None`` reads them through ``cache``, and so does one
        closed since, for a viewer still open over a listing that was replaced.
    :param analysis: what holds images back for tagging and redaction (#805); ``None`` holds none.
    :param releases: what fires when that changes, or what is redacted does.
    :param redacting: what is redacted (#325); ``None`` redacts nothing.
    """

    def __init__(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        entries: Sequence[ContentImageEntry],
        cache: ArchiveCache,
        rehu_directory: Path,
        scan: ScanReader | None = None,
        images: ScreenImages | None = None,
        analysis: ScreenAnalysis | None = None,
        releases: SignalInstance | None = None,
        redacting: Redacting | None = None,
    ) -> None:
        self.__entries: Final = list(entries)
        self.__cache: Final = cache
        self.__rehu_directory: Final = rehu_directory
        self.__scan: Final = scan if scan is not None else ScanReader()
        self.__images: Final = images
        self.__analysis: Final = analysis
        self.__releases: Final = releases
        self.__redacting: Final = redacting if redacting is not None else Redacting()

    def __len__(self) -> int:
        return len(self.__entries)

    @property
    def releases(self) -> SignalInstance | None:
        """See `~rehuco_agent.fields.widgets.image_source.HeldImageSource`."""
        return self.__releases

    def is_held(self, index: int) -> bool:
        """Whether the image waits to be tagged and redacted (#805); a skipped one never does (#814)."""
        entry = self.__entries[index]
        if self.__analysis is None or self.__redacting.marks_of(entry).skip:
            return False
        return self.__analysis.holds(entry)

    def redaction(self, index: int) -> Redaction | None:
        """What is to be drawn over the image, by its mode and the settings as they are now (#325); nothing over an
        *Auto* one in which nobody has looked for anything yet."""
        return self.__redacting.redaction_of(self.__scan, self.__entries[index])

    def is_unredacted(self, index: int) -> bool:
        """Whether the image is to be redacted and nobody has looked for what in it (#817)."""
        return self.__redacting.is_unredacted(self.__scan, self.__entries[index])

    def markers(self, index: int) -> tuple[DetectionMarker, ...]:
        """The markers on the image's thumbnail (#813); none while they are not shown."""
        return self.__redacting.markers_of(self.__scan, self.__entries[index])

    def key(self, index: int) -> TierZeroKey:
        """The member's tier-0 key ([[reference-images#image-identity]])."""
        return self.__entries[index].key

    def name(self, index: int) -> str:
        """The member's file name, without its folder."""
        return PurePosixPath(self.__entries[index].name).name

    def describe(self, index: int) -> ImageDescription:
        """The image's path relative to the ``.rehu``, an archive counting as one more folder level --
        ``foo.zip/bar/a.jpg`` for a member, ``foo/a.jpg`` for a loose image -- the way the banners name
        its folder (#392); and the image's size."""
        entry = self.__entries[index]
        if entry.archive is None:
            return ImageDescription(entry.name, entry.size)
        archive = archive_relative_path(entry.archive, self.__rehu_directory)
        return ImageDescription(f"{archive}/{entry.name}", entry.size)

    def pixel_size(self, index: int) -> QSize:
        """The member's pixel size as a scan stored it, else off its header, through the cache (#321)."""
        entry = self.__entries[index]
        stored = self.__scan.size(entry)
        return stored if stored is not None else member_pixel_size(self.__cache, entry)

    def load(self, index: int, max_height: int | None) -> QImage:
        """Decode the image; null when it cannot be read.

        A thumbnail comes from the working image where that is sharp enough, and where the image itself cannot be read
        (#323). The full size always comes from the image itself, read before every thumbnail that waits (#804).
        """
        entry = self.__entries[index]
        if max_height is None:
            data = self.__original(entry)
            return decode_image(data, None) if data is not None else QImage()
        if self.__images is not None and (image := self.__images.thumbnail(entry, max_height)) is not None:
            return image
        if self.__scan.is_sharp_at(entry, max_height):
            image = self.__scan.working_image(entry, max_height)
            if not image.isNull():
                return image
        data = self.__cache.read(entry)
        image = decode_image(data, max_height) if data is not None else QImage()
        return self.__scan.working_image(entry, max_height) if image.isNull() else image

    def __original(self, entry: ContentImageEntry) -> bytes | None:
        """The bytes an image is shown at its full size from.

        :param entry: the image.
        :returns: them, or ``None`` when they cannot be read.
        """
        images = self.__images
        data = None if images is None else images.original(entry)
        if data is None and (images is None or images.closed):
            return self.__cache.read(entry)
        return data

    def read(self, index: int) -> bytes | None:
        """The image's bytes as the archive or the file holds them, through the cache; ``None`` when they cannot
        be read."""
        return self.__cache.read(self.__entries[index])


def member_pixel_size(cache: ArchiveCache, entry: ContentImageEntry) -> QSize:
    """One member's pixel size, off a partial inflate first and the whole member only when the header
    is not in that first slice -- what `HeaderJob` reads its own dimensions column with, and what
    `ArchiveImageSource.pixel_size` reads the hover overlay's line with. A JPEG whose slice ends before
    its frame header never reaches Qt cut off, which would log a warning per image (#490).

    :param cache: the open-handle cache to read the member through.
    :param entry: the member.
    :returns: the size, or an invalid one when the header cannot be read.
    """
    head = cache.read_head(entry)
    if head is None:
        return QSize()
    size = QSize() if jpeg_header_is_cut(head) else image_size(head)
    if not size.isValid():
        whole = cache.read(entry)
        size = image_size(whole) if whole is not None else QSize()
    return size


class JobSignals(QObject):
    """The sender one job emits through -- never the model itself (#221).

    A job never touches the model's ``QObject`` from the pool thread. Emitting on the model races its
    destruction: the document can close while a worker is inside ``emit``, and a stop flag checked a
    moment earlier guards nothing -- the worker crashes, or deadlocks against the GUI thread over the
    GIL and Qt's connection locks. And a job holding the model as its last reference would delete the
    ``QObject`` on the pool thread when the runnable is released, posted events and all.

    So each job gets a sender of its own, wired signal-to-signal into the model's landing signal on
    the GUI thread. When the model goes, Qt severs that connection under its own locks and a report
    emitted afterward reaches nobody. **The sender is deleted on the GUI thread only**: it is parented
    to the pool, whose destructor waits for its runnables, and the job ``deleteLater``-s it when done
    -- a ``QObject`` deleted on a pool thread would tear its connections down under the model's own
    destructor, with the same crashes. The same shape
    :func:`~rehuco_agent.fields.background_measurement.measure_in_background` documents.

    :param pool: the pool the job runs on, which owns the sender.
    """

    enumerated = Signal(int, list, object)
    """An `EnumerateJob`'s generation, entries and `~rehuco_core.PreviewStore`."""

    header_read = Signal(object, QSize)
    """A `HeaderJob`'s tier-0 key and pixel size (invalid when unreadable)."""

    def __init__(self, pool: QThreadPool) -> None:
        super().__init__(pool)


class EnumerateJob(QRunnable):
    """Enumerates a resource's content images off the GUI thread -- it opens every archive -- and reads what is stored
    of them (#323), so the grid has their sizes as it is first laid out.

    :param signals: the sender to report through, already wired; released when the job is done.
    :param generation: which request this answers; a stale answer is dropped.
    :param path: the ``.rehu`` file.
    :param extensions: the recognized image extensions.
    :param coordinator: the rename barrier each archive is read inside (#347), or ``None`` for none.
    :param excluded_patterns: the junk globs the content walk leaves out (#226).
    """

    def __init__(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        signals: JobSignals,
        generation: int,
        path: Path,
        extensions: tuple[str, ...],
        coordinator: RenameCoordinator | None,
        excluded_patterns: tuple[str, ...],
    ) -> None:
        super().__init__()
        self.__signals: Final = signals
        self.__generation: Final = generation
        self.__path: Final = path
        self.__extensions: Final = extensions
        self.__coordinator: Final = coordinator
        self.__excluded_patterns: Final = excluded_patterns

    def run(self) -> None:
        try:
            entries = enumerate_content_images(
                self.__path, self.__extensions, self.__coordinator, self.__excluded_patterns
            )
            store = PreviewStore.of(self.__path, self.__coordinator)
            store.load()
            self.__signals.enumerated.emit(self.__generation, entries, store)
        finally:
            self.__signals.deleteLater()


class HeaderJob(QRunnable):
    """Reads one member's pixel size off its header, off the GUI thread.

    A partial inflate first; the whole member only when the header is not in the first slice.

    :param signals: the sender to report through, already wired; released when the job is done.
    :param cache: the open-handle cache to read through.
    :param stopped: set once the model is being destroyed, so a job that has not read yet reads nothing.
    :param entry: the member.
    """

    def __init__(
        self, signals: JobSignals, cache: ArchiveCache, stopped: threading.Event, entry: ContentImageEntry
    ) -> None:
        super().__init__()
        self.__signals: Final = signals
        self.__cache: Final = cache
        self.__stopped: Final = stopped
        self.__entry: Final = entry

    def run(self) -> None:
        try:
            if self.__stopped.is_set():
                return
            size = member_pixel_size(self.__cache, self.__entry)
            self.__signals.header_read.emit(self.__entry.key, size)
        finally:
            self.__signals.deleteLater()


class ContentImagesModel(QAbstractListModel):  # pylint: disable=too-many-instance-attributes,too-many-public-methods
    """The content images of one resource, with each one's pixel size as it is stored (#323), or read on demand (#221),
    and their extraction while they are listed (#804).

    :param coordinator: the rename barrier every archive read takes part in (#347) -- the document's
        own, so browsing never blocks renaming it -- or ``None`` for none.
    :param parent: optional Qt parent.
    :param extractor: who reads the images of a record that may be written.
    :param analyzer: who tags and redacts them as they are shown (#805); the process-wide one when ``None``.
    """

    released = Signal()
    """Fires when which images are held back for tagging and redaction may have changed (#805), or what is drawn over
    them (#325)."""

    enumerated = Signal(int, list, object)
    """Where an `EnumerateJob`'s generation, entries and `~rehuco_core.PreviewStore` land on the GUI thread, relayed
    from `JobSignals`. Internal."""

    header_read = Signal(object, QSize)
    """Where a member's tier-0 key and pixel size (invalid when unreadable) land on the GUI thread,
    relayed from `JobSignals`. Internal."""

    dimensions_changed = Signal()
    """Fires after a header read or a scan's sizes land, so a view can re-pack -- coalesced by the view, not here."""

    def __init__(
        self,
        coordinator: RenameCoordinator | None = None,
        parent: QObject | None = None,
        extractor: ImageExtractor = DEFAULT_IMAGE_EXTRACTOR,
        analyzer: ImageAnalyzer | None = None,
    ) -> None:
        super().__init__(parent)
        self.__coordinator: Final = coordinator
        self.__extractor: Final = extractor
        self.__analyzer: Final = analyzer if analyzer is not None else DEFAULT_IMAGE_ANALYZER
        self.__on_read: tuple[bool, bool, bool] = (False, False, False)
        """Whether images are analyzed as they are shown, redaction is on, and outdated results are made again."""
        self.__analysis: ScreenAnalysis | None = None
        self.__redacting: Final = Redacting()
        self.__cache: Final = ArchiveCache(coordinator)
        self.__entries: list[ContentImageEntry] = []
        self.__scan = ScanReader()
        self.__store: PreviewStore | None = None
        self.__extraction: PackExtraction | None = None
        """What has the images listed extracted; ``None`` when nothing may be kept of them."""
        self.__working_size: int | None = None
        self.__active = False
        self.__moving = False
        self.__rehu_directory: Path | None = None
        self.__dimensions: Final[dict[TierZeroKey, QSize]] = {}
        self.__pending: Final[set[TierZeroKey]] = set()
        self.__generation = 0
        self.__lock: Final = threading.Lock()
        self.__stopped: Final = threading.Event()
        stopped = self.__stopped
        cache = self.__cache

        def on_destroyed() -> None:
            stopped.set()
            cache.close()

        # a job that outlives this object's C++ side (the document closed mid-read) must read nothing
        # further, and the archives it held open must close. A closure, not a bound method: Qt drops
        # a connection whose receiver is the object being destroyed, and PySide holds a bound method's
        # receiver weakly, so on a plain `del` that receiver is torn down before -- or while -- the slot
        # runs. The connection holds a closure strongly, so this runs with intact state on every path
        self.destroyed.connect(on_destroyed)
        self.enumerated.connect(self.__on_enumerated)
        self.header_read.connect(self.__on_header_read)

    @property
    def archive_cache(self) -> ArchiveCache:
        """The cache this resource's content images are read through where the extractor does not read them -- an
        archive's kept-open handle, or a loose file opened for the one read."""
        return self.__cache

    @property
    def stopped(self) -> bool:
        """Whether this model is being destroyed, so a job on the pool should do nothing further."""
        return self.__stopped.is_set()

    @property
    def entries(self) -> list[ContentImageEntry]:
        """The content images, in browse order."""
        return list(self.__entries)

    @property
    def rehu_directory(self) -> Path | None:
        """The ``.rehu`` file's directory, or ``None`` while no resource is loaded."""
        return self.__rehu_directory

    @property
    def source(self) -> ArchiveImageSource:
        """The `ImageSource` over the current entries."""
        images = None if self.__extraction is None else self.__extraction.images
        return ArchiveImageSource(
            self.__entries,
            self.__cache,
            self.__rehu_directory or Path(),
            self.__scan,
            images,
            self.__analysis,
            self.released,
            self.__redacting,
        )

    @property
    def record_left_over(self) -> Path | None:
        """The record listed, where it is now, if leaving it would leave images to extract that a scan could keep:
        ``None`` for a pack that is finished, one nothing is kept of or may not be written, and one being moved."""
        extraction = self.__extraction
        if extraction is None or self.__moving or not extraction.images_left:
            return None
        return extraction.record

    def refresh(
        self,
        path: Path | None,
        extensions: tuple[str, ...],
        excluded_patterns: tuple[str, ...] = EXCLUDED_FILE_PATTERNS,
        working_size: int | None = None,
    ) -> None:
        """Re-enumerate ``path``'s content images on the pool, replacing the entries when it lands.

        :param path: the ``.rehu`` file, or ``None`` for a document with no local path -- empties the
            model.
        :param extensions: the recognized image extensions.
        :param excluded_patterns: the junk globs the content walk leaves out (#226), the user's -- the
            same set the checksums are handed, so the grid never shows an image they skip.
        :param working_size: how long the working images it leaves beside the record may be; ``None`` for a record
            that may not be written, of which nothing is kept.
        """
        self.__generation += 1
        self.__working_size = working_size
        if path is None:
            self.set_entries([], None)
            return
        self.__rehu_directory = path.parent
        pool = self.__pool()
        job = EnumerateJob(
            self.__job_signals(pool), self.__generation, path, extensions, self.__coordinator, excluded_patterns
        )
        job.setAutoDelete(True)
        pool.start(job)

    def refresh_scan(self) -> None:
        """Take the sizes a scan of this resource has found, as it has just stopped (#323): it shares the record's
        store. The listing stays as it is, so nothing scrolls and nothing is deselected."""
        if self.__take_stored_sizes():
            self.dimensions_changed.emit()
        # the scan's steps count too: what it analyzed is held no more
        self.released.emit()

    def set_analysis(self, *, enabled: bool, redaction: bool, redo_outdated: bool) -> None:
        """Say what is to be done to an image before it is shown (#805).

        :param enabled: whether images are tagged and redacted as they are viewed.
        :param redaction: whether redaction is on.
        :param redo_outdated: whether outdated results are made again as they are viewed.
        """
        self.__on_read = (enabled, redaction, redo_outdated)
        if self.__analysis is not None:
            self.__analysis.set_wish(self.__wish())

    def set_redaction(self, rules: RedactionRules | None, markers: bool = False) -> None:
        """Say what is drawn over the images (#325).

        :param rules: which parts and how, or ``None`` while redaction is off.
        :param markers: whether thumbnails carry markers for what was found (#813).
        """
        if (rules, markers) != (self.__redacting.rules, self.__redacting.markers):
            self.__redacting.rules = rules
            self.__redacting.markers = markers
            self.released.emit()

    def set_marks(self, marks: Mapping[ScanKey, ImageMarks]) -> None:
        """Say what was made by hand for the record's images (#814): an image's mode, its skip flag and its layers.

        :param marks: the marks by image, of those that have any.
        """
        if marks != self.__redacting.marks:
            self.__redacting.marks = dict(marks)
            self.released.emit()

    def __wish(self) -> AnalysisWish:
        """The steps a viewer waits for."""
        enabled, redaction, redo_outdated = self.__on_read
        return self.__analyzer.steps.on_read(enabled=enabled, redaction=redaction, redo_outdated=redo_outdated)

    def set_active(self, active: bool) -> None:
        """Say whether this is the active document's pack, whose images are read before every other viewer's (#804).

        :param active: whether it is.
        """
        self.__active = active
        if self.__extraction is not None:
            self.__extraction.set_active(active)
        if self.__analysis is not None:
            self.__analysis.set_rank(screen_rank(active))

    def set_moving(self, moving: bool) -> None:
        """Say whether a move of the record is unfinished: nothing is written then, and the rest of the pack waits
        (#804).

        :param moving: whether one is.
        """
        self.__moving = moving
        if self.__store is None or self.__extraction is None:
            return
        if moving:
            # not waited for: a write under way can wait for the record's lock, and the job waits for it itself
            self.__store.pause_writes(wait=False)
        else:
            self.__store.resume_writes()
        self.__extraction.hold_rest(moving)

    def withdraw_screen(self) -> None:
        """Take back what was asked for to be shown and still waits: the dock is hidden, or its document is not the
        active one any more, or has become it. Whatever is still shown is to be asked for again.

        The loader's requests are withdrawn first, so that none of those released here is taken for a broken image.
        """
        if self.__analysis is not None:
            self.__analysis.withdraw()
        if self.__extraction is None:
            return
        self.__extraction.withdraw_screen()
        with self.__lock:
            # never answered now; one being read is, and asking for it twice costs nothing
            self.__pending.clear()

    def flush(self) -> None:
        """Have what was extracted and not written yet written now, on a thread of its own: it can wait for the
        record's lock."""
        if self.__store is not None:
            threading.Thread(target=self.__store.flush, name="previews-flush", daemon=True).start()

    def close(self) -> None:
        """Let go of the record listed, which is being closed or left for another: its extraction ends, what that found
        is written, and a listing under way is dropped. The images stay listed until the next one."""
        self.__generation += 1
        if self.__extraction is None:
            return
        self.flush()
        self.__drop_extraction()
        self.__store = None

    def __drop_extraction(self) -> None:
        """End the listing's extraction, if it has one."""
        extraction, self.__extraction = self.__extraction, None
        analysis, self.__analysis = self.__analysis, None
        if analysis is not None:
            analysis.close()
            analysis.deleteLater()
        if extraction is not None:
            extraction.close()
            extraction.deleteLater()
            with self.__lock:
                self.__pending.clear()

    def release_archives(self) -> None:
        """Close every archive handle held open, for a resource whose path just changed (#347).

        The next read reopens where the archive is now; see
        :meth:`ArchiveCache.release_handles`.
        """
        self.__cache.release_handles()

    def close_idle_archives(self) -> None:
        """Close every archive handle nobody is reading, for a dock that is no longer shown (#355).

        Never waits on a read in flight -- see :meth:`ArchiveCache.close_idle_handles`, whose idle check
        closes that one once its read is done.
        """
        self.__cache.close_idle_handles()
        if self.__extraction is not None:
            self.__extraction.close_idle_archives()

    def set_entries(
        self,
        entries: Sequence[ContentImageEntry],
        rehu_directory: Path | None,
        store: PreviewStore | None = None,
        working_size: int | None = None,
    ) -> None:
        """Replace the entries wholesale, and have them extracted if they are to be.

        :param entries: the content images, in browse order.
        :param rehu_directory: the ``.rehu`` file's directory.
        :param store: what is stored of them, or ``None`` for nothing.
        :param working_size: see :meth:`refresh`.
        """
        # the old one first: what it had asked for is not on screen any more
        self.__drop_extraction()
        self.beginResetModel()
        self.__entries = list(entries)
        self.__rehu_directory = rehu_directory
        self.__store = store
        self.__scan = ScanReader(store)
        self.__take_stored_sizes()
        if store is not None and working_size is not None:
            coordinator = self.__coordinator if self.__coordinator is not None else DEFAULT_RENAME_COORDINATOR
            self.__extraction = PackExtraction(
                store, self.__entries, working_size, coordinator, self.__extractor, self.__active, self
            )
            self.__extraction.measured.connect(self.__on_header_read)
            rank = screen_rank(self.__active)
            self.__analysis = ScreenAnalysis(
                store,
                self.__extractor.asker(store, coordinator, rank, keeps_other_sizes=True),
                self.__analyzer.asker(store, rank),
                working_size,
                self.__wish(),
                self,
            )
            self.__analysis.released.connect(self.released)
        self.endResetModel()
        # after the reset, so what the views ask for as they take the new listing comes before the rest
        if self.__extraction is not None:
            self.set_moving(self.__moving)

    def __take_stored_sizes(self) -> bool:
        """Hold the sizes stored of the images listed, so no header is read for them.

        :returns: whether any was not held already.
        """
        stored = {entry.key: size for entry in self.__entries if (size := self.__scan.size(entry)) is not None}
        with self.__lock:
            new = any(self.__dimensions.get(key) != size for key, size in stored.items())
            self.__dimensions.update(stored)
        return new

    def aspect(self, index: int) -> float | None:
        """The width/height of the image at ``index``, or ``None`` while its header is unread or
        proved unreadable.

        :param index: the position.
        :returns: the aspect, or ``None``.
        """
        size = self.__dimensions.get(self.__entries[index].key)
        if size is None or not size.isValid() or size.height() <= 0:
            return None
        return size.width() / size.height()

    def dimensions(self, index: int) -> QSize | None:
        """The pixel size of the image at ``index``, or ``None`` while unread; invalid once it proved
        unreadable.

        :param index: the position.
        :returns: the size, or ``None``.
        """
        return self.__dimensions.get(self.__entries[index].key)

    def request_dimensions(self, indices: Sequence[int]) -> None:
        """Read the headers of ``indices`` that have none yet, off the GUI thread.

        :param indices: the positions a view is about to lay out.
        """
        wanted: list[ContentImageEntry] = []
        with self.__lock:
            for index in indices:
                entry = self.__entries[index]
                if entry.key in self.__dimensions or entry.key in self.__pending:
                    continue
                self.__pending.add(entry.key)
                wanted.append(entry)
        pool = self.__pool()
        for entry in wanted:
            if self.__extraction is not None and self.__extraction.measure(entry):
                continue
            stored = self.__scan.size(entry)
            if stored is not None:
                # found since the images were listed, by a scan or another view of this record
                self.__on_header_read(entry.key, stored)
                continue
            # nothing to extract it into, or known to be broken: Qt may still show some of it
            job = HeaderJob(self.__job_signals(pool), self.__cache, self.__stopped, entry)
            job.setAutoDelete(True)
            pool.start(job)

    @override
    def rowCount(self, parent: ModelIndex = QModelIndex()) -> int:
        """See ``QAbstractListModel``: a flat list has rows only at the root."""
        return 0 if parent.isValid() else len(self.__entries)

    @override
    def data(self, index: ModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        """The member's file name as display text, its full member path as tooltip."""
        if not index.isValid():
            return None
        entry = self.__entries[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return PurePosixPath(entry.name).name
        if role == Qt.ItemDataRole.ToolTipRole:
            return entry.name
        return None

    @staticmethod
    def __pool() -> QThreadPool:
        """The pool every read runs on -- the global one, shared with the thumbnail loader."""
        return QThreadPool.globalInstance()

    def __job_signals(self, pool: QThreadPool) -> JobSignals:
        """A job's sender, wired into this model's landing signals (GUI thread).

        The pool-thread emits arrive queued; these connections are what the model's destruction
        severs, so a late report reaches nobody.

        :param pool: the pool the job runs on.
        :returns: the sender.
        """
        signals = JobSignals(pool)
        signals.enumerated.connect(self.enumerated)
        signals.header_read.connect(self.header_read)
        return signals

    @Slot(int, list, object)
    def __on_enumerated(self, generation: int, entries: list, store: object) -> None:
        """Adopt an enumeration's result, unless a newer request has since gone out.

        :param generation: which request this answers.
        :param entries: the entries found.
        :param store: the `~rehuco_core.PreviewStore` with what is stored of them.
        """
        if generation != self.__generation:
            return
        self.set_entries(entries, self.__rehu_directory, cast(PreviewStore, store), self.__working_size)

    @Slot(object, QSize)
    def __on_header_read(self, key: object, size: QSize) -> None:
        """Record a header read and tell the rows it may have moved.

        :param key: the member's tier-0 key.
        :param size: its pixel size, invalid when the member could not be read.
        """
        # ``object`` on the signal (a tuple would not marshal across the thread hop as its own type);
        # what arrives is the tuple the job put in
        tier_zero = cast(TierZeroKey, key)
        with self.__lock:
            self.__pending.discard(tier_zero)
            self.__dimensions[tier_zero] = size  # pylint: disable=unsupported-assignment-operation
        self.dimensions_changed.emit()
