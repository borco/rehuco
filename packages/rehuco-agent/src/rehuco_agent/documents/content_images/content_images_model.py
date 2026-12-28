"""The Content Images dock's model: the entries, their dimensions on demand, and the image source the
lightbox and the thumbnail loader decode through, over archive members and loose images alike (#221, #392).

Dimensions are held in memory, keyed by the tier-0 key ([[reference-images#image-identity]]): the ones a scan stored
([[reference-images#scan-sidecar]], #323) as the images are listed, the others off each member's header the first time
a row needs them. Nothing here writes the sidecar; only a scan does.
"""

import threading
from collections.abc import Mapping, Sequence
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
    Slot,
)
from PySide6.QtGui import QImage
from rehuco_core import (
    EXCLUDED_FILE_PATTERNS,
    ContentImageEntry,
    ImageScan,
    RenameCoordinator,
    ScanKey,
    enumerate_content_images,
)

from ...fields.widgets.image_source import ImageDescription, decode_image, image_size
from .archive_cache import ArchiveCache
from .banners import archive_relative_path
from .jpeg_header import jpeg_header_is_cut
from .scan_reader import ScanReader

type ModelIndex = QModelIndex | QPersistentModelIndex
type TierZeroKey = tuple[str, str, int, int]


class ArchiveImageSource:
    """An `ImageSource` over a pack's content images -- archive members and loose files (#392) -- read
    through an `ArchiveCache` (#221), or a thumbnail of one from its working image (#323).

    :param entries: the images, in browse order.
    :param cache: the open-handle cache to read them through.
    :param rehu_directory: the ``.rehu`` file's directory, which the description names archives
        relative to.
    :param scan: what a scan stored of them; ``None`` reads every image itself.
    """

    def __init__(
        self,
        entries: Sequence[ContentImageEntry],
        cache: ArchiveCache,
        rehu_directory: Path,
        scan: ScanReader | None = None,
    ) -> None:
        self.__entries: Final = list(entries)
        self.__cache: Final = cache
        self.__rehu_directory: Final = rehu_directory
        self.__scan: Final = scan if scan is not None else ScanReader()

    def __len__(self) -> int:
        return len(self.__entries)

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
        """Decode the image through the cache; null when it cannot be read.

        A thumbnail comes from the working image where that is sharp enough, and where the image itself cannot be read
        (#323). The full size always comes from the image itself.
        """
        entry = self.__entries[index]
        if max_height is not None and self.__scan.is_sharp_at(entry, max_height):
            image = self.__scan.working_image(entry, max_height)
            if not image.isNull():
                return image
        data = self.__cache.read(entry)
        image = decode_image(data, max_height) if data is not None else QImage()
        if image.isNull() and max_height is not None:
            return self.__scan.working_image(entry, max_height)
        return image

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
    """An `EnumerateJob`'s generation, entries and `ScanReader`."""

    scan_read = Signal(object, object)
    """A `ScanRowsJob`'s `ScanReader` and the rows read for it."""

    header_read = Signal(object, QSize)
    """A `HeaderJob`'s tier-0 key and pixel size (invalid when unreadable)."""

    def __init__(self, pool: QThreadPool) -> None:
        super().__init__(pool)


class EnumerateJob(QRunnable):
    """Enumerates a resource's content images off the GUI thread -- it opens every archive -- and reads what a scan
    stored of them (#323), so the grid has their sizes as it is first laid out.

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
            rows = ScanReader.read_rows(self.__path, self.__coordinator)
            scan = ScanReader(self.__path, rows, self.__coordinator)
            self.__signals.enumerated.emit(self.__generation, entries, scan)
        finally:
            self.__signals.deleteLater()


class ScanRowsJob(QRunnable):
    """Reads again what a scan stored, for a listing already shown, off the GUI thread (#323).

    :param signals: the sender to report through, already wired; released when the job is done.
    :param scan: the listing's reader, which the rows are for.
    :param record: the ``.rehu``.
    :param coordinator: the rename barrier to read inside, or ``None`` for the process-wide one.
    """

    def __init__(
        self, signals: JobSignals, scan: ScanReader, record: Path, coordinator: RenameCoordinator | None
    ) -> None:
        super().__init__()
        self.__signals: Final = signals
        self.__scan: Final = scan
        self.__record: Final = record
        self.__coordinator: Final = coordinator

    def run(self) -> None:
        try:
            self.__signals.scan_read.emit(self.__scan, ScanReader.read_rows(self.__record, self.__coordinator))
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


class ContentImagesModel(QAbstractListModel):  # pylint: disable=too-many-instance-attributes
    """The content images of one resource, with each one's pixel size as a scan stored it (#323), or read on demand
    (#221).

    :param coordinator: the rename barrier every archive read takes part in (#347) -- the document's
        own, so browsing never blocks renaming it -- or ``None`` for none.
    :param parent: optional Qt parent.
    """

    enumerated = Signal(int, list, object)
    """Where an `EnumerateJob`'s generation, entries and `ScanReader` land on the GUI thread, relayed from
    `JobSignals`. Internal."""

    scan_read = Signal(object, object)
    """Where a `ScanRowsJob`'s `ScanReader` and its rows land on the GUI thread, relayed from `JobSignals`. Internal."""

    header_read = Signal(object, QSize)
    """Where a member's tier-0 key and pixel size (invalid when unreadable) land on the GUI thread,
    relayed from `JobSignals`. Internal."""

    dimensions_changed = Signal()
    """Fires after a header read or a scan's rows land, so a view can re-pack -- coalesced by the view, not here."""

    def __init__(self, coordinator: RenameCoordinator | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.__coordinator: Final = coordinator
        self.__cache: Final = ArchiveCache(coordinator)
        self.__entries: list[ContentImageEntry] = []
        self.__scan = ScanReader()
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
        self.scan_read.connect(self.__on_scan_read)
        self.header_read.connect(self.__on_header_read)

    @property
    def archive_cache(self) -> ArchiveCache:
        """The cache every read of this resource's content images goes through -- an archive's kept-open
        handle, or a loose file opened for the one read."""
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
        return ArchiveImageSource(self.__entries, self.__cache, self.__rehu_directory or Path(), self.__scan)

    def refresh(
        self,
        path: Path | None,
        extensions: tuple[str, ...],
        excluded_patterns: tuple[str, ...] = EXCLUDED_FILE_PATTERNS,
    ) -> None:
        """Re-enumerate ``path``'s content images on the pool, replacing the entries when it lands.

        :param path: the ``.rehu`` file, or ``None`` for a document with no local path -- empties the
            model.
        :param extensions: the recognized image extensions.
        :param excluded_patterns: the junk globs the content walk leaves out (#226), the user's -- the
            same set the checksums are handed, so the grid never shows an image they skip.
        """
        self.__generation += 1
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
        """Read again what a scan stored of the images listed, on the pool: a scan of this resource has just stopped
        (#323). The listing stays as it is, so nothing scrolls and nothing is deselected."""
        record = self.__scan.record
        if record is None:
            return
        pool = self.__pool()
        job = ScanRowsJob(self.__job_signals(pool), self.__scan, record, self.__coordinator)
        job.setAutoDelete(True)
        pool.start(job)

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

    def set_entries(
        self, entries: Sequence[ContentImageEntry], rehu_directory: Path | None, scan: ScanReader | None = None
    ) -> None:
        """Replace the entries wholesale.

        :param entries: the content images, in browse order.
        :param rehu_directory: the ``.rehu`` file's directory.
        :param scan: what a scan stored of them, or ``None`` for nothing.
        """
        self.beginResetModel()
        self.__entries = list(entries)
        self.__rehu_directory = rehu_directory
        self.__scan = scan if scan is not None else ScanReader()
        self.__take_stored_sizes()
        self.endResetModel()

    def __take_stored_sizes(self) -> bool:
        """Hold the sizes a scan stored of the images listed, so no header is read for them.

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
        pool = self.__pool()
        jobs: list[HeaderJob] = []
        with self.__lock:
            for index in indices:
                entry = self.__entries[index]
                if entry.key in self.__dimensions or entry.key in self.__pending:
                    continue
                self.__pending.add(entry.key)
                jobs.append(HeaderJob(self.__job_signals(pool), self.__cache, self.__stopped, entry))
        for job in jobs:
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
        signals.scan_read.connect(self.scan_read)
        return signals

    @Slot(int, list, object)
    def __on_enumerated(self, generation: int, entries: list, scan: object) -> None:
        """Adopt an enumeration's result, unless a newer request has since gone out.

        :param generation: which request this answers.
        :param entries: the entries found.
        :param scan: the `ScanReader` over what a scan stored of them.
        """
        if generation != self.__generation:
            return
        self.set_entries(entries, self.__rehu_directory, cast(ScanReader, scan))

    @Slot(object, object)
    def __on_scan_read(self, scan: object, rows: object) -> None:
        """Take the rows a scan has written since the images were listed.

        :param scan: the `ScanReader` they were read for; one of a listing since replaced is dropped.
        :param rows: the rows.
        """
        if scan is not self.__scan:
            return
        self.__scan.adopt(cast(Mapping[ScanKey, ImageScan], rows))
        if self.__take_stored_sizes():
            self.dimensions_changed.emit()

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
