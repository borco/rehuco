"""The Roots view's lightbox: a reference pack's images, or a folder's, shown without a document in the way (#456).

A document's own lightbox lives inside its Documents dock and reads what that document's Content Images or Files
sub-dock holds. Here there is no document: a double-click on a zip lists its images from the central directory, a
double-click on an image takes the images beside it, and the same :class:`~..fields.widgets.ImageLightbox` shows them.

An image copied or dragged out of it (#395) is named as one taken out of a document is: by the record that manages it
-- its id, else its location -- and its path relative to that record; an image no record manages, by its folder.

The images of a ``.rehu``'s content are held back and redacted as the document's are, by the same settings (#812,
:mod:`~.roots_redaction`). Any other image is shown as it is.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QWidget
from rehuco_core import (
    DEFAULT_IMAGE_ANALYZER,
    DEFAULT_IMAGE_EXTRACTOR,
    ArchiveCache,
    ContentImageEntry,
    ContentImageScanner,
    ImageAnalyzer,
    ImageExtractor,
    ImageMarks,
    PreviewStore,
    RehuDocument,
    RenameCoordinator,
    ScanKey,
    list_archive_images,
    read_image_marks,
)

from ..documents.content_images.content_images_model import ArchiveImageSource
from ..documents.content_images.scan_reader import ScanReader
from ..fields.widgets import (
    ImageExporter,
    ImageLightbox,
    ImageSource,
    OverlayMode,
    PathImageSource,
    ThumbnailLoader,
    viewer_mode_for,
)
from ..settings.excluded_files_settings import shared_excluded_files_settings
from ..settings.image_viewer_settings import shared_image_viewer_settings
from ..settings.persistent_settings import staging_folder
from ..settings.reference_images_settings import shared_reference_images_settings
from .roots_redaction import RecordImageSource, RootsRedaction

LOG: Final = logging.getLogger(__name__)

EMPTY_PACK_MESSAGE: Final = "{name} holds no images the lightbox can show."


@dataclass(frozen=True, slots=True)
class ImagesOwner:
    """Whose images the lightbox shows, as an image copied out of it is named (#395).

    :ivar origin: what the staged name says the images came from (:func:`rehuco_core.staging_origin`).
    :ivar folder: what an image's path is named relative to -- the record's folder, as in a document.
    :ivar record: the ``.rehu`` whose stored results redact the images (#812); ``None`` when no record manages them,
        or one that keeps none.
    """

    origin: str
    folder: Path
    record: Path | None = None

    @classmethod
    def folder_of(cls, file: Path) -> ImagesOwner:
        """The owner of a file no record manages: its folder, by name.

        :param file: the image or the archive.
        :returns: the owner.
        """
        return cls(file.parent.name, file.parent)


class ListingSignals(QObject):
    """The sender one listing job answers through, deleted on the GUI thread only -- the shape
    :class:`~rehuco_agent.documents.content_images.content_images_model.JobSignals` documents.

    :param pool: the pool the job runs on, which owns the sender.
    """

    listed = Signal(int, list, object, object)
    """``(generation, entries, store, marks)``: what was found, the record's `~rehuco_core.PreviewStore`, or ``None``
    with no record, and what the record says by hand of its images."""

    def __init__(self, pool: QThreadPool) -> None:
        super().__init__(pool)


@dataclass(frozen=True, slots=True)
class ListingRequest:
    """What one viewer was asked to open.

    :ivar mode: the surface it was asked for on, read from the keys at the activation.
    :ivar owner: whose images it shows.
    :ivar archive: the zip to list; ``None`` for loose files.
    :ivar images: the loose files, in the order to browse them.
    :ivar start: the loose file to open on.
    """

    mode: OverlayMode
    owner: ImagesOwner
    archive: Path | None = None
    images: tuple[Path, ...] = ()
    start: int = 0


class ListingJob(QRunnable):
    """Reads what a viewer needs before it opens, off the GUI thread, over a share being slow to: an archive's
    directory, which of some loose files are a record's content, what is stored of the record's images and what the
    record says of them.

    :param signals: the sender to answer through, already wired; released when the job is done.
    :param generation: which request this answers.
    :param request: what was asked for.
    :param extensions: the recognized image extensions.
    :param excluded_patterns: the junk globs the record's content leaves out.
    :param coordinator: the rename barrier the reads are held under.
    """

    def __init__(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        signals: ListingSignals,
        generation: int,
        request: ListingRequest,
        extensions: tuple[str, ...],
        excluded_patterns: tuple[str, ...],
        coordinator: RenameCoordinator,
    ) -> None:
        super().__init__()
        self.__signals: Final = signals
        self.__generation: Final = generation
        self.__request: Final = request
        self.__extensions: Final = extensions
        self.__excluded_patterns: Final = excluded_patterns
        self.__coordinator: Final = coordinator

    def run(self) -> None:
        try:
            entries: list[ContentImageEntry] = []
            store: PreviewStore | None = None
            marks: dict[ScanKey, ImageMarks] = {}
            try:
                entries = self.__entries()
                record = self.__request.owner.record
                if record is not None:
                    loading = PreviewStore.of(record, self.__coordinator)
                    loading.load()
                    store = loading
                    with self.__coordinator.holding():
                        marks = read_image_marks(RehuDocument.load(record))
            except Exception:  # pylint: disable=broad-exception-caught
                # the pool would swallow it and no answer would ever arrive: what was listed is shown as it is
                LOG.exception("Listing the images of %s failed", self.__request.archive or self.__request.owner.folder)
            self.__signals.listed.emit(self.__generation, entries, store, marks)
        finally:
            self.__signals.deleteLater()

    def __entries(self) -> list[ContentImageEntry]:
        """The archive's images, in pack order, or those of the loose files that are the record's content."""
        archive, record = self.__request.archive, self.__request.owner.record
        if archive is not None:
            return list_archive_images(archive, self.__extensions, self.__coordinator)
        if record is None:
            # not reached: loose files with no record are shown with nothing listed
            return []  # pragma: no cover
        scanner = ContentImageScanner(record, self.__extensions, self.__coordinator, self.__excluded_patterns)
        return scanner.loose_entries(self.__request.images)


class RootsLightbox(QObject):  # pylint: disable=too-many-instance-attributes
    """Opens the lightbox for the Roots view: over a zip's images, or over the images of a folder.

    **One viewer at a time**: opening another closes the previous one and lets go of its archive handles. An
    archive's open handles are the cache's, and the thumbnails are Qt's in-process pixmap cache, as in a document's
    lightbox, so everything goes with the viewer. What is written to disk is what redaction needs of a record (#812):
    the working image and the regions of each image shown, in the record's ``.rehuimg``.

    The surface it paints on follows the settings, and **Shift**, **Ctrl** and **Ctrl+Shift** held at the activation
    pick the dock, the app window or the whole screen
    (:func:`~rehuco_agent.fields.widgets.overlay_surface.viewer_mode_for`). Whether the thumbnail row is shown starts
    from the setting and is remembered here for the next viewer, not written back.

    :param host: the widget the viewer belongs to and covers -- the Roots panel.
    :param coordinator: what every archive read is held under, so it never blocks a rename.
    :param extractor: who makes the working images of those redacted.
    :param analyzer: who tags and redacts them.
    """

    nothing_to_show = Signal(str)
    """Emitted with a sentence when an archive holds no images, for the owner to say where the user will see it."""

    def __init__(
        self,
        host: QWidget,
        coordinator: RenameCoordinator,
        extractor: ImageExtractor = DEFAULT_IMAGE_EXTRACTOR,
        analyzer: ImageAnalyzer = DEFAULT_IMAGE_ANALYZER,
    ) -> None:
        super().__init__(host)
        self.__host: Final = host
        self.__coordinator: Final = coordinator
        self.__extractor: Final = extractor
        self.__analyzer: Final = analyzer
        self.__loader: Final = ThumbnailLoader(self)
        self.__generation = 0
        self.__viewer: ImageLightbox | None = None
        self.__strip_visible: bool | None = None
        self.__pending = ListingRequest(OverlayMode.DOCUMENT_OVERLAY, ImagesOwner("", Path()))
        """What the listing that is out was asked for."""

    @property
    def viewer(self) -> ImageLightbox | None:
        """The viewer on screen, or ``None`` while there is none."""
        return self.__viewer

    def open_archive(self, archive: Path, owner: ImagesOwner | None = None) -> None:
        """Show the images of a zip, in pack order, starting on the first.

        The listing is read on the pool; a request overtaken by a newer one is dropped when it lands.

        :param archive: the zip or cbz.
        :param owner: whose images they are; the zip's folder when ``None``.
        """
        self.__generation += 1
        # the keys are read now, at the activation: the listing lands later, when they are no longer held
        owner = owner if owner is not None else ImagesOwner.folder_of(archive)
        self.__list(ListingRequest(self.__mode(), owner, archive=archive))

    def open_images(self, images: Sequence[Path], start: int, owner: ImagesOwner | None = None) -> None:
        """Show loose image files, starting on one of them: at once for files no record manages, else once it is known
        which of them are its content.

        :param images: the files, in the order to browse them; never empty, as the one asked for is among them.
        :param start: the position to open on.
        :param owner: whose images they are; their folder when ``None``.
        """
        self.__generation += 1
        owner = owner if owner is not None else ImagesOwner.folder_of(images[0])
        if owner.record is None:
            self.__show(PathImageSource(images, owner.folder), start, None, None, self.__mode(), owner)
            return
        self.__list(ListingRequest(self.__mode(), owner, images=tuple(images), start=start))

    def __list(self, request: ListingRequest) -> None:
        """Read on the pool what a viewer needs before it opens.

        :param request: what was asked for.
        """
        self.__pending = request
        pool = QThreadPool.globalInstance()
        signals = ListingSignals(pool)
        signals.listed.connect(self.__on_listed)
        job = ListingJob(
            signals,
            self.__generation,
            request,
            shared_reference_images_settings().content_image_extensions,
            shared_excluded_files_settings().excluded_file_patterns,
            self.__coordinator,
        )
        job.setAutoDelete(True)
        pool.start(job)

    @Slot(int, list, object, object)
    def __on_listed(
        self,
        generation: int,
        entries: list[ContentImageEntry],
        store: PreviewStore | None,
        marks: dict[ScanKey, ImageMarks],
    ) -> None:
        """Open the viewer on a listing, unless a newer request has gone out since.

        :param generation: which request this answers.
        :param entries: the archive's images, or the loose files that are the record's content.
        :param store: what is stored of the record's images; ``None`` with no record.
        :param marks: what the record says by hand of its images.
        """
        if generation != self.__generation:
            return
        request = self.__pending
        owner = request.owner
        if request.archive is not None and not entries:
            self.nothing_to_show.emit(EMPTY_PACK_MESSAGE.format(name=request.archive.name))
            return
        redaction = None
        if store is not None:
            redaction = RootsRedaction(store, self.__coordinator, self.__extractor, self.__analyzer, marks, self)
        cache: ArchiveCache | None = None
        source: ImageSource
        if request.archive is not None:
            cache = ArchiveCache(self.__coordinator)
            source = (
                ArchiveImageSource(entries, cache, owner.folder)
                if redaction is None
                else ArchiveImageSource(
                    entries,
                    cache,
                    owner.folder,
                    ScanReader(store),
                    analysis=redaction.analysis,
                    releases=redaction.released,
                    redacting=redaction.redacting,
                )
            )
        elif redaction is None:
            source = PathImageSource(request.images, owner.folder)
        else:
            content = {entry.file: entry for entry in entries if entry.file is not None}
            source = RecordImageSource(request.images, owner.folder, content, redaction)
        self.__show(source, request.start, cache, redaction, request.mode, owner)

    @staticmethod
    def __mode() -> OverlayMode:
        """The surface the keys held right now ask for: **Shift** the Roots dock, **Ctrl** the app window,
        **Ctrl+Shift** the whole screen, none the setting -- as in a document.

        :returns: the surface.
        """
        return viewer_mode_for(QApplication.keyboardModifiers(), shared_image_viewer_settings().mode)

    def __show(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        source: ImageSource,
        index: int,
        cache: ArchiveCache | None,
        redaction: RootsRedaction | None,
        mode: OverlayMode,
        owner: ImagesOwner,
    ) -> None:
        """Build the viewer over a source, as the settings ask, replacing any open one.

        :param source: the images to navigate.
        :param index: where to start.
        :param cache: the archive handles the source reads through, closed with the viewer; ``None`` for files.
        :param redaction: what holds the source's images back and draws over them, closed with the viewer.
        :param mode: the surface to paint on, chosen when the viewer was asked for.
        :param owner: whose images they are, as one copied out is named.
        """
        self.__close_viewer()
        settings = shared_image_viewer_settings()
        strip_visible = settings.strip_visible if self.__strip_visible is None else self.__strip_visible
        viewer = ImageLightbox(
            source,
            index,
            mode,
            self.__host,
            loader=self.__loader,
            strip_visible=strip_visible,
            strip_height=settings.lightbox_image_height,
            info_visible=settings.lightbox_info_visible,
            backdrop=QColor(settings.lightbox_backdrop),
            double_click_closes=settings.lightbox_double_click_closes,
            exporter=ImageExporter(
                staging_folder(),
                lambda: owner.origin,
                redacts=lambda: shared_reference_images_settings().analysis.exports_redacted,
            ),
        )
        self.__viewer = viewer
        # the closure holds the cache itself: by the time `destroyed` fires the viewer's wrapper is gone, and the
        # next viewer must not close the handles of this one's successor
        viewer.destroyed.connect(lambda: self.__on_viewer_gone(viewer, cache, redaction))
        viewer.strip_visible_changed.connect(self.__remember_strip)
        viewer.reveal()

    def __remember_strip(self, visible: bool) -> None:
        """Remember whether the thumbnail row was shown, for the next viewer.

        :param visible: whether it is.
        """
        self.__strip_visible = visible

    def __on_viewer_gone(
        self, viewer: ImageLightbox, cache: ArchiveCache | None, redaction: RootsRedaction | None
    ) -> None:
        """Let go of what a viewer read through, once it is destroyed.

        :param viewer: the viewer that went.
        :param cache: its archive handles, if it had any.
        :param redaction: its redaction, if it had any.
        """
        if redaction is not None:
            redaction.close()
            redaction.deleteLater()
        if cache is not None:
            cache.close()
        if self.__viewer is viewer:
            self.__viewer = None

    def __close_viewer(self) -> None:
        """Close the viewer on screen, if any; it deletes itself and lets go of its handles."""
        viewer = self.__viewer
        self.__viewer = None
        if viewer is not None:
            viewer.close()
