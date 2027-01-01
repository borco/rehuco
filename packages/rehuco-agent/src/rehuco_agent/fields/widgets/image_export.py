"""Taking an image out of the app -- a drag or Ctrl+C from the Content Images grid or a lightbox (#395).

With redacted exports on (#812), both are redacted: a new file under a marked name, and nothing at all for an image
still held back to be redacted. Otherwise:

Another app gets two things at once, and takes whichever it understands: the **file** -- a byte-identical copy staged
under a name that says where it came from (:mod:`rehuco_core.staged_images`), which Explorer, Finder, PureRef, GIMP,
Krita and Blender pick up by name -- and the decoded **pixels**, for a target that takes a bitmap only (a browser, a
chat app, Blender's image-editor paste). One :class:`ImageExporter` builds both for a drag and for the clipboard, so
the two can never hand over different things.

The bytes are read on the GUI thread when the drag starts or the copy is asked for: one image, read through the same
source the viewer decodes from -- an archive member through its `ArchiveCache`, whose handle discipline (#347) holds.

**Several images** (#817) go out as a list of files and no pixels, a clipboard having room for one picture. What goes
out is settled first, on the GUI thread (:meth:`ImageExporter.plan`), and staged next (:meth:`ImageExporter.stage`), on
any thread: a copy of a whole pack is not to hold the app up, while a drag needs its files at once.
"""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, override

from PySide6.QtCore import (
    QBuffer,
    QByteArray,
    QCoreApplication,
    QEvent,
    QIODevice,
    QMimeData,
    QObject,
    QPoint,
    QSize,
    Qt,
    QUrl,
    Signal,
)
from PySide6.QtGui import QDrag, QGuiApplication, QImage, QImageWriter, QMouseEvent, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QWidget
from rehuco_core import stage_image, staged_name

from .image_source import (
    ImageSource,
    PathImageSource,
    ScreenshotKey,
    decode_image,
    is_held,
    is_unredacted,
    redaction_of,
)
from .redaction_effect import Redaction, redacted

LOG: Final = logging.getLogger(__name__)

JPEG_SUFFIXES: Final = (".jpg", ".jpeg")

JPEG_QUALITY: Final = 95
"""What a redacted JPEG is written again at: high enough that writing it a second time does not show."""

FALLBACK_SUFFIX: Final = ".png"
"""What a redacted copy is written as when Qt cannot write the image's own format."""

DRAG_PIXMAP_SIZE: Final = 256
"""The most a dragged image's picture under the pointer measures either way, in pixels: big enough to recognize,
small enough to leave the drop target visible."""


ORIGINAL_FILE_MIME: Final = "application/x-rehuco-original-file"
"""Carried by what leaves the app when the image **is a file on disk** (#395): that file's own path, UTF-8. The staged
copy's URL says nothing of where the image came from, so a drop target in this app that must tell *its own screenshots*
from anything else -- the Images dock, which would otherwise acquire a screenshot as a duplicate of itself -- reads
this instead. Another app ignores it."""


@dataclass(frozen=True, slots=True)
class PlannedImage:
    """One image to take out, as it was settled on the GUI thread.

    :param index: its position in the source.
    :param path_text: its path as the source describes it.
    :param redaction: what is to be drawn over it; ``None`` for nothing.
    """

    index: int
    path_text: str
    redaction: Redaction | None


@dataclass(frozen=True, slots=True)
class ExportPlan:
    """What is to be taken out of a source.

    :param source: the images.
    :param origin: what their staged names say they came from.
    :param images: those that go out, in the order they were asked for.
    :param held: how many do not, still to be redacted.
    """

    source: ImageSource
    origin: str
    images: tuple[PlannedImage, ...]
    held: int


@dataclass(frozen=True, slots=True)
class ExportReport:
    """What became of the images asked for.

    :param handed_over: how many the other app gets.
    :param held: how many were left out, still to be redacted.
    :param failed: how many were left out because they could not be read, redacted or staged.
    """

    handed_over: int
    held: int
    failed: int

    @property
    def left_out(self) -> str:
        """What the user is told about the images left out; empty with none."""
        reasons = [
            (self.held, "still to be redacted"),
            (self.failed, "that could not be copied"),
        ]
        parts = [f"{count} {reason}" for count, reason in reasons if count]
        if not parts:
            return ""
        count, _, rest = parts[0].partition(" ")
        noun = "image" if count == "1" else "images"
        return " and ".join([f"Left out {count} {noun} {rest}", *parts[1:]])


@dataclass(frozen=True, slots=True)
class StagedImages:
    """A plan's images as staged.

    :param plan: what was asked.
    :param files: the staged files, in the plan's order.
    :param lone: with exactly one file, which image it is and its bytes, whose pixels go along; else ``None``.
    """

    plan: ExportPlan
    files: tuple[Path, ...]
    lone: tuple[PlannedImage, bytes] | None

    @property
    def report(self) -> ExportReport:
        """What became of the images asked for."""
        return ExportReport(len(self.files), self.plan.held, len(self.plan.images) - len(self.files))

    def mime_data(self) -> QMimeData | None:
        """What a drop or a paste receives (GUI thread).

        :returns: one file with its pixels, or several files alone; ``None`` with none.
        """
        if self.lone is not None:
            image, data = self.lone
            return image_mime(self.files[0], data, source_file(self.plan.source, image.index))
        if not self.files:
            return None
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(file)) for file in self.files])
        return mime


class ClipboardTurn(QObject):
    """Says when something is copied, for a copy still being prepared to end (#817): there is one clipboard, and what
    was asked for later is not to be replaced, wherever in the app either was asked for. A child of the application; GUI
    thread only."""

    taken = Signal()
    """Fires as a copy is asked for, before anything is done for it."""

    @classmethod
    def instance(cls) -> ClipboardTurn:
        """The application's one, made on first use.

        :returns: it.
        :raises RuntimeError: if there is no application.
        """
        app = QCoreApplication.instance()
        if app is None:
            raise RuntimeError("A clipboard needs an application.")
        turn = app.findChild(ClipboardTurn, options=Qt.FindChildOption.FindDirectChildrenOnly)
        return turn if turn is not None else ClipboardTurn(app)


def image_mime(path: Path, data: bytes, original: Path | None = None) -> QMimeData:
    """What a drop or a paste receives: the staged file's URL, and the pixels when they decode.

    :param path: the staged file.
    :param data: its bytes, decoded here for the bitmap.
    :param original: the file the image really is, when it is one (:data:`ORIGINAL_FILE_MIME`).
    :returns: the mime data, the URL always set.
    """
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(path))])
    if original is not None:
        mime.setData(ORIGINAL_FILE_MIME, str(original).encode())
    image = QImage.fromData(data)
    if not image.isNull():
        mime.setImageData(image)
    return mime


def source_file(source: ImageSource, index: int) -> Path | None:
    """The file an image of a source really is, for a source whose images are files.

    :param source: the images.
    :param index: the one asked about.
    :returns: its path; ``None`` for an image with no file of its own (an archive member).
    """
    key = source.key(index)
    if isinstance(key, ScreenshotKey):
        return key.path
    return key if isinstance(key, Path) else None


def pixels_alone(image: QImage) -> QImage:
    """An image's pixels and color space in a new image, in a format `QPainter` draws on, and nothing else of it: the
    texts a file carries (its author, its comments) stay with a `QImage` through every copy, and are written again.

    :param image: the image.
    :returns: the new one.
    """
    formats = QImage.Format
    alpha = image.hasAlphaChannel()
    result = QImage(image.size(), formats.Format_ARGB32_Premultiplied if alpha else formats.Format_RGB32)
    result.setColorSpace(image.colorSpace())
    painter = QPainter(result)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
    painter.drawImage(result.rect(), image)
    painter.end()
    return result


def redacted_file(data: bytes, suffix: str, redaction: Redaction) -> tuple[bytes, str] | None:
    """An image with its regions drawn over, as the bytes of a new file (#812): in its own format where Qt can write
    it, else as PNG. Turned upright, as it is shown, and with none of the original's metadata. On any thread.

    :param data: the image's bytes.
    :param suffix: its extension, dot included.
    :param redaction: what to draw.
    :returns: the new bytes and their extension; ``None`` when the image does not decode or cannot be written.
    """
    image = decode_image(data, None)
    if image.isNull():
        return None
    picture = redacted(pixels_alone(image), redaction)
    name = suffix.lower().removeprefix(".")
    if suffix.lower() in JPEG_SUFFIXES:
        name = "jpeg"
    elif name.encode() not in [bytes(one.data()) for one in QImageWriter.supportedImageFormats()]:
        name, suffix = "png", FALLBACK_SUFFIX
    array = QByteArray()
    buffer = QBuffer(array)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    writer = QImageWriter(buffer, QByteArray(name.encode()))
    if name == "jpeg":
        writer.setQuality(JPEG_QUALITY)
    if not writer.write(picture):
        return None
    return bytes(array.data()), suffix


class PressTracker:
    """Remembers where a left press landed on something draggable, and says when the pointer has moved far enough
    from it to start dragging (#395) -- the platform's drag distance, the way every list does.

    One of these per widget that drags: the widget feeds it the press, the moves and the release, and starts the drag
    itself when :meth:`moved` answers.
    """

    def __init__(self) -> None:
        self.__pressed: tuple[QPoint, object] | None = None
        self.__dragged = False

    @property
    def dragged(self) -> bool:
        """Whether the press since the last one has turned into a drag -- so the release that follows is not a click."""
        return self.__dragged

    def press(self, event: QMouseEvent, token: object | None) -> None:
        """Remember a left press on ``token``, or forget any when it is on nothing draggable.

        :param event: the press.
        :param token: what is under it; ``None`` for nothing draggable.
        """
        self.__dragged = False
        left = event.button() == Qt.MouseButton.LeftButton
        self.__pressed = (event.position().toPoint(), token) if left and token is not None else None

    def moved(self, event: QMouseEvent) -> object | None:
        """What the pointer has been dragged away from, once it has gone far enough with the left button held.

        :param event: the move.
        :returns: the pressed token, once, after which the press is forgotten; ``None`` until then.
        """
        pressed = self.__pressed
        if pressed is None or not event.buttons() & Qt.MouseButton.LeftButton:
            return None
        start, token = pressed
        if (event.position().toPoint() - start).manhattanLength() < QApplication.startDragDistance():
            return None
        self.__pressed = None
        self.__dragged = True
        return token

    def release(self) -> None:
        """Forget the press."""
        self.__pressed = None


class PressDragFilter(QObject):
    """Starts a drag from a widget that is not ours to subclass, by watching its mouse events (#395).

    It only observes -- every event goes on to the widget unchanged, so its selection, clicks and double-clicks
    behave as they always did -- and tells its owner when a press on a draggable thing has moved far enough.

    :param widget: the widget to watch; a view's *viewport*, for a view.
    :param token_at: what is draggable at a point of the widget, or ``None``; asked at the press.
    :param started: told the token once the pointer has moved the drag distance from the press.
    """

    def __init__(
        self, widget: QWidget, token_at: Callable[[QPoint], object | None], started: Callable[[object], None]
    ) -> None:
        super().__init__(widget)
        self.__token_at: Final = token_at
        self.__started: Final = started
        self.__press: Final = PressTracker()
        widget.installEventFilter(self)

    @override
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802 (Qt override)
        """See :meth:`QObject.eventFilter`; never consumes an event.

        :param watched: the widget.
        :param event: the event.
        :returns: ``False`` always.
        """
        del watched
        if isinstance(event, QMouseEvent):
            match event.type():
                case QEvent.Type.MouseButtonPress:
                    self.__press.press(event, self.__token_at(event.position().toPoint()))
                case QEvent.Type.MouseMove:
                    token = self.__press.moved(event)
                    if token is not None:
                        self.__started(token)
                case QEvent.Type.MouseButtonRelease:
                    self.__press.release()
                case _:
                    pass
        return False


class ImageExporter:
    """Stages images of one resource -- or one Roots folder -- and hands them over by drag or clipboard (#395).

    :param folder: the staging folder.
    :param origin: what the staged names say the images came from (:func:`rehuco_core.staging_origin`); asked at
        every export, so a document saved for the first time since, or renamed, is named as it is now.
    :param base: the folder an image *file*'s name is taken relative to when it is exported by path
        (:meth:`drag_path`) -- the record's, as in a document; asked at every export; ``None``, the default, names a
        file by its own name.
    :param redacts: whether what is taken out is to be redacted (#812); asked at every export; ``None``, the
        default, never.
    """

    def __init__(
        self,
        folder: Path,
        origin: Callable[[], str],
        base: Callable[[], Path | None] | None = None,
        redacts: Callable[[], bool] | None = None,
    ) -> None:
        self.__folder: Final = folder
        self.__origin: Final = origin
        self.__base: Final = base
        self.__redacts: Final = redacts

    def mime_data(self, source: ImageSource, index: int) -> QMimeData | None:
        """Stage one image and describe it for a drop or a paste.

        The staged name carries the image's path as the source describes it -- relative to its record. A file the
        source names in full, being outside the record's folder, is named by its file name alone.

        With redaction of exports on, an image that is redacted goes out as a new file under a marked name, and one
        still held back to be redacted, or that nobody has looked at, does not go out at all, so an original never
        leaves by accident.

        :param source: the images.
        :param index: the one to stage.
        :returns: the mime data; ``None`` when the image is held back, or could not be read, redacted or staged, all
            of which is logged.
        """
        return self.stage(self.plan(source, [index])).mime_data()

    def is_withheld(self, source: ImageSource, index: int) -> bool:
        """Whether an image is not to go out for not being redacted yet (GUI thread): held back for it, or with nobody
        having looked for what is to be redacted in it (#817). One nobody has looked at is not asked to be held, which
        would have it analyzed: a copy of a whole pack is not to put it all before what is on screen.

        :param source: the images.
        :param index: the one asked about.
        :returns: whether that is so; never while exports are not redacted.
        """
        if self.__redacts is None or not self.__redacts():
            return False
        return is_unredacted(source, index) or is_held(source, index)

    def plan(self, source: ImageSource, indexes: Sequence[int]) -> ExportPlan:
        """Settle what of some images goes out, and how: what is asked of the source and the settings on the GUI thread
        alone, so that :meth:`stage` may run on another.

        :param source: the images.
        :param indexes: those asked for.
        :returns: the plan.
        """
        redacts = self.__redacts is not None and self.__redacts()
        images: list[PlannedImage] = []
        for index in indexes:
            path_text = source.describe(index).path_text
            if redacts and self.is_withheld(source, index):
                LOG.info("Not copying %s out before it is redacted", path_text)
                continue
            images.append(PlannedImage(index, path_text, redaction_of(source, index) if redacts else None))
        return ExportPlan(source, self.__origin(), tuple(images), len(indexes) - len(images))

    def is_current(self, plan: ExportPlan) -> bool:
        """Whether every image of a plan would still go out, and as it was planned: what is held or redacted may have
        changed while it was staged (GUI thread).

        :param plan: the plan.
        :returns: whether what was staged by it may be handed over.
        """
        return self.plan(plan.source, [image.index for image in plan.images]).images == plan.images

    def stage(self, plan: ExportPlan, goes_on: Callable[[int], bool] | None = None) -> StagedImages:
        """Read, redact and stage a plan's images, one after another; on any thread.

        Two images whose staged names are one -- told apart only by characters a name cannot hold, by case, or by an
        extension a redacted copy does not keep -- would be one file, so the second is left out.

        :param plan: what to stage.
        :param goes_on: told before each image how many are done, and answers whether to go on; ``None`` for always.
        :returns: what was staged, up to where it was stopped.
        """
        files: dict[str, Path] = {}
        lone: tuple[PlannedImage, bytes] | None = None
        for done, image in enumerate(plan.images):
            if goes_on is not None and not goes_on(done):
                break
            staged = self.__stage_one(plan, image, files)
            if staged is not None:
                file, data = staged
                files[file.name.casefold()] = file
                lone = (image, data) if len(files) == 1 else None
        return StagedImages(plan, tuple(files.values()), lone)

    def __stage_one(self, plan: ExportPlan, image: PlannedImage, staged: dict[str, Path]) -> tuple[Path, bytes] | None:
        """Read, redact and stage one image.

        :param plan: the plan it is of.
        :param image: the image.
        :param staged: the files staged before it, by their names in one case.
        :returns: the staged file and its bytes; ``None`` when there is none, which is logged.
        """
        data = plan.source.read(image.index)
        if data is None:
            LOG.warning("Could not read %s to copy it out", image.path_text)
            return None
        relative = Path(image.path_text).name if Path(image.path_text).is_absolute() else image.path_text
        redacted_suffix = None
        if image.redaction is not None:
            written = redacted_file(data, Path(relative).suffix, image.redaction)
            if written is None:
                LOG.warning("Could not redact %s to copy it out", image.path_text)
                return None
            data, redacted_suffix = written
        name = staged_name(plan.origin, relative, redacted_suffix)
        if name.casefold() in staged:
            LOG.warning("Could not copy %s out beside another image that is also named %s", image.path_text, name)
            return None
        file = stage_image(self.__folder, name, data)
        return (file, data) if file is not None else None

    def copy(self, source: ImageSource, index: int) -> bool:
        """Put one image on the clipboard, as a file and as pixels, ending a copy of several still being prepared.

        :param source: the images.
        :param index: the one to copy.
        :returns: whether it was copied.
        """
        ClipboardTurn.instance().taken.emit()
        mime = self.mime_data(source, index)
        if mime is None:
            return False
        QGuiApplication.clipboard().setMimeData(mime)
        return True

    def source_of(self, path: Path) -> ImageSource:
        """A one-image source over an image file, named as the record's own files are.

        :param path: the file.
        :returns: the source, with the one image at position ``0``.
        """
        return PathImageSource([path], self.__base() if self.__base is not None else None)

    def drag_path(self, widget: QWidget, path: Path, picture: QPixmap) -> bool:
        """Drag one image *file* out -- for a widget that holds paths rather than a source.

        :param widget: the widget the drag starts from.
        :param path: the file.
        :param picture: what to show under the pointer.
        :returns: whether a drag was started.
        """
        return self.drag(widget, self.source_of(path), 0, picture)

    def copy_path(self, path: Path) -> bool:
        """Put one image *file* on the clipboard.

        :param path: the file.
        :returns: whether it was copied.
        """
        return self.copy(self.source_of(path), 0)

    def drag(self, widget: QWidget, source: ImageSource, index: int, picture: QPixmap) -> bool:
        """Drag one image out, as a file and as pixels; returns once it is dropped or abandoned.

        A copy and nothing else: a file manager offered a move would take the staged file away from under a later
        paste.

        :param widget: the widget the drag starts from.
        :param source: the images.
        :param index: the one to drag.
        :param picture: what to show under the pointer, shrunk to :data:`DRAG_PIXMAP_SIZE`; none when null.
        :returns: whether a drag was started.
        """
        return self.drag_several(widget, source, [index], picture).handed_over > 0

    def drag_several(
        self, widget: QWidget, source: ImageSource, indexes: Sequence[int], picture: QPixmap
    ) -> ExportReport:
        """Drag images out together, as a list of files, or one as :meth:`drag` does; returns once they are dropped or
        abandoned. Every file is staged before the drag starts, behind the wait cursor.

        :param widget: the widget the drag starts from.
        :param source: the images.
        :param indexes: those to drag.
        :param picture: what to show under the pointer, as for :meth:`drag`.
        :returns: what became of them; with none handed over, no drag was started.
        """
        QGuiApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            staged = self.stage(self.plan(source, indexes))
            mime = staged.mime_data()
        finally:
            QGuiApplication.restoreOverrideCursor()
        if mime is not None:
            self.__run_drag(widget, mime, picture)
        return staged.report

    @staticmethod
    def __run_drag(widget: QWidget, mime: QMimeData, picture: QPixmap) -> None:
        """Drag what was staged; returns once it is dropped or abandoned.

        :param widget: the widget the drag starts from.
        :param mime: what is dragged.
        :param picture: what to show under the pointer.
        """
        drag = QDrag(widget)
        drag.setMimeData(mime)
        if not picture.isNull():
            # QDrag's picture and hot spot are in logical pixels; a pixmap's width() is in device pixels.
            ratio = picture.devicePixelRatio()
            logical = picture.deviceIndependentSize()
            if logical.width() > DRAG_PIXMAP_SIZE or logical.height() > DRAG_PIXMAP_SIZE:
                bound = QSize(DRAG_PIXMAP_SIZE, DRAG_PIXMAP_SIZE) * ratio
                picture = picture.scaled(
                    bound, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
                )
                picture.setDevicePixelRatio(ratio)
                logical = picture.deviceIndependentSize()
            drag.setPixmap(picture)
            drag.setHotSpot(QPoint(int(logical.width()) // 2, int(logical.height()) // 2))
        drag.exec(Qt.DropAction.CopyAction)
