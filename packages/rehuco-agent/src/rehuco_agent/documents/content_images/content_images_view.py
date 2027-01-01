"""The Content Images dock's surface: paints the packed rows from the layout table (#221).

A `QAbstractScrollArea` rather than a `QListView` in icon mode: the list view's native flow leaves the
right edge ragged and calls ``sizeHint()`` per item across the Python/C++ boundary, while the whole
point here is geometry computed once, in one pass (`pack_rows`), and painted from a table. The view
paints only the rows in the viewport, asks the `ThumbnailLoader` for exactly those thumbnails, and asks
the model for the headers of the rows one screen ahead so the pack settles before they scroll in.

Read-only: nothing here changes the pack. A single click **selects** one image (and a click on the selected one
clears it); a double-click selects it and opens it maximized; a click on a banner collapses or expands the group under
it, and clears the selection. The path of the current image -- or, with none selected, of the hovered one -- is reported
through :attr:`ContentImagesView.status_changed` for the dock's status line.

**Several are selected** (#817) by Ctrl+click, which adds or takes out an image or a banner's whole group, by Shift with
a click or an arrow, which takes a range, and by Ctrl+A. A collapsed group is one item: a range that reaches it takes
all its images, and its banner has the ring.

An image **leaves the app** by a drag, or by **Copy** (``Ctrl+C``, the toolbar, the context menu) on the selected ones
(#395): another app receives a byte-identical copy staged under a name that says where it came from, and its pixels
(:class:`~rehuco_agent.fields.widgets.image_export.ImageExporter`); of several images, a file each.
"""

from collections.abc import Sequence
from typing import Final, override

from borco_pyside.theming import GlyphActionIconThemeHandler
from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QContextMenuEvent,
    QCursor,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPalette,
    QResizeEvent,
)
from PySide6.QtWidgets import QAbstractScrollArea, QApplication, QFrame, QMenu, QWidget

from ...commands import COPY_IMAGE, SELECT_ALL_IMAGES, shared_command_registry
from ...fields.widgets.analyzing_mark import paint_analyzing_mark
from ...fields.widgets.detection_markers import paint_detection_markers
from ...fields.widgets.image_export import ExportReport, ImageExporter
from ...fields.widgets.image_source import is_unredacted
from ...fields.widgets.image_strip import THUMBNAIL_BORDER
from ...fields.widgets.redaction_effect import redacted
from ...fields.widgets.thumbnail_loader import ThumbnailLoader, thumbnail_cache_key
from ...glyphs import COPY_ACTION_GLYPH
from .banners import ContentDisplayFlags, banner_label, banner_parts, banner_rows, group_of
from .content_images_model import ArchiveImageSource, ContentImagesModel
from .image_copies import ImageCopies
from .image_selection import ImageSelection, spanned
from .justified_layout import LayoutItem, PackedLayout, pack_rows

ITEM_SPACING: Final = 4
"""The gap between images in a row and between rows, in pixels."""

BANNER_HEIGHT: Final = 24
"""A banner row's height, in pixels -- one line of text with room around it."""

SELECTION_BORDER: Final = 6
"""The ring around a selected image: thick, to stand out among many pictures."""

BANNER_INSET: Final = 6
"""How far in from the left edge a banner's text starts, in pixels."""

BANNER_MARK_WIDTH: Final = 14
"""The column the mark is centered in, in pixels. Fixed, and wider than either glyph: ``-`` is narrower
than ``+``, and a label that started right after the mark would shift sideways on every toggle."""

PLACEHOLDER_ALPHA: Final = 28
BROKEN_ALPHA: Final = 70
"""How faint the placeholders are: a pending thumbnail is a hint of the text color, a member that
could not be decoded a stronger one, so a broken pack reads as broken rather than as still loading."""


class ContentImagesView(QAbstractScrollArea):  # pylint: disable=too-many-instance-attributes,too-many-public-methods
    """A justified-row grid over a `ContentImagesModel`, painted from a precomputed table (#221).

    :param model: the entries and their dimensions.
    :param loader: the shared thumbnail decode pool.
    :param parent: optional Qt parent.
    :param min_height: the shortest flush row.
    :param max_height: the tallest flush row.
    :param flags: which boundaries are bannered; the defaults (banners on, a top folder named like its zip
        hidden) when ``None``.
    :param exporter: what stages an image dragged or copied out (#395); with none, nothing leaves the grid.
    :param scan_action: the document's *Scan Images* (#323), offered with this grid's own actions; ``None`` offers none.
    """

    image_activated = Signal(int)
    """Fires with the position of the image the user double-clicked."""

    selection_changed = Signal(object)
    """Fires with the position of the current image, or ``None`` once the selection is cleared, as it or what is
    selected beside it changes."""

    status_changed = Signal(str)
    """Fires with what the dock's status line should say: the current image's path, else the
    hovered one's, else nothing; or what was left out of a copy."""

    def __init__(  # pylint: disable=too-many-arguments
        self,
        model: ContentImagesModel,
        loader: ThumbnailLoader,
        parent: QWidget | None = None,
        *,
        min_height: int = 140,
        max_height: int = 260,
        flags: ContentDisplayFlags | None = None,
        exporter: ImageExporter | None = None,
        scan_action: QAction | None = None,
    ) -> None:
        super().__init__(parent)
        self.__model: Final = model
        self.__loader: Final = loader
        self.__exporter: Final = exporter
        # the copy is the grid's, not the document's (#817): it ends when the pack is listed again, as when the dock is
        # shown again. Should that prove a problem, the document is where it belongs, beside its downloads
        self.__copies: Final = ImageCopies(exporter, self) if exporter is not None else None
        if self.__copies is not None:
            self.__copies.finished.connect(self.__report_left_out)
        self.__scan_action: Final = scan_action
        self.__min_height = min_height
        self.__max_height = max_height
        self.__flags = flags if flags is not None else ContentDisplayFlags()
        self.__layout: PackedLayout | None = None
        self.__source: ArchiveImageSource = model.source
        self.__groups: list[str | None] = []
        self.__members: dict[str, list[int]] = {}
        """The images of each group, in browse order."""
        self.__collapsed: set[str] = set()
        self.__reveal_banner: str | None = None
        self.__reveal_index: int | None = None
        self.__selection: Final = ImageSelection()
        self.__hovered: int | None = None
        self.__swallow_release = False
        self.__pressed: tuple[QPoint, int, ImageExporter] | None = None
        """Where a left press landed on an image, which, and what stages it -- what a move past the drag distance
        drags."""
        self.__dragged = False
        """Whether a drag started since the last press: the release that may follow is not a click."""
        self.__previews_visible = True
        self.__copy_action: Final = QAction("&Copy", self)
        GlyphActionIconThemeHandler(self.__copy_action, COPY_ACTION_GLYPH.codepoint, COPY_ACTION_GLYPH.family)
        # scoped to this grid's own subtree, so Ctrl+C reaches it only once an image was clicked here
        shared_command_registry().bind(
            self.__copy_action, COPY_IMAGE.id, tooltip="Copy the selected images, to paste them into another app."
        )
        self.addAction(self.__copy_action)
        self.__copy_action.setEnabled(False)
        self.__copy_action.triggered.connect(self.copy_selected)
        self.__select_all_action: Final = QAction("Select &All", self)
        shared_command_registry().bind(self.__select_all_action, SELECT_ALL_IMAGES.id)
        self.addAction(self.__select_all_action)
        self.__select_all_action.triggered.connect(self.select_all)
        self.__set_up_surface()
        # one pass per burst: a resize, a reset and a run of header reads each ask for a repack, and
        # a zero-delay single shot folds whatever arrives in one event-loop turn into one
        self.__repack_timer: Final = QTimer(self)
        self.__repack_timer.setSingleShot(True)
        self.__repack_timer.setInterval(0)
        self.__repack_timer.timeout.connect(self.__repack)
        model.modelReset.connect(self.__on_model_reset)
        model.dimensions_changed.connect(self.schedule_repack)
        model.released.connect(self.__on_released)
        loader.ready.connect(self.__on_thumbnail_ready)
        self.verticalScrollBar().valueChanged.connect(self.__on_scrolled)

    def __set_up_surface(self) -> None:
        """Set how the grid looks, scrolls and takes the focus and the pointer."""
        self.setFrameShape(QFrame.Shape.NoFrame)
        # focus on a click, for the keyboard navigation: the arrows move the selection, +/- fold the
        # current group, ESC clears the selection
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # the window's own background, not a text field's: this is a surface of images and labels,
        # and its status line below matches it
        self.viewport().setBackgroundRole(QPalette.ColorRole.Window)
        self.viewport().setAutoFillBackground(True)
        self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        self.viewport().setMouseTracking(True)

    @property
    def layout_table(self) -> PackedLayout | None:
        """The current packing, or ``None`` before the first pass."""
        return self.__layout

    @property
    def scan_action(self) -> QAction | None:
        """The document's *Scan Images*, if it was given one (#323)."""
        return self.__scan_action

    @property
    def source(self) -> ArchiveImageSource:
        """The image source over the current entries -- what a double-click opens the lightbox against."""
        return self.__source

    @property
    def flags(self) -> ContentDisplayFlags:
        """Which boundaries are bannered."""
        return self.__flags

    @property
    def clamp(self) -> tuple[int, int]:
        """The ``(min, max)`` flush row height."""
        return self.__min_height, self.__max_height

    @property
    def selected(self) -> int | None:
        """The current image's position -- the selected one's, when it is alone -- or ``None`` with none selected."""
        return self.__selection.current

    @property
    def selection(self) -> tuple[int, ...]:
        """The positions of every selected image, in browse order (#817)."""
        return self.__selection.indexes

    @property
    def copies(self) -> ImageCopies | None:
        """What copies several images at once, whose banner the document shows; ``None`` with no exporter."""
        return self.__copies

    @property
    def copy_action(self) -> QAction:
        """Copies the selected images out of the app (``Ctrl+C``, #395); enabled while there are any and there is
        an exporter to stage them."""
        return self.__copy_action

    def copy_selected(self) -> None:
        """Put the selected images on the clipboard: one at once, as a staged file and as pixels (#395); several once
        they are all staged, as files (#817).

        Says on the status line what could not be copied; does nothing with nothing selected.
        """
        index = self.__selection.current
        if index is None or self.__exporter is None or self.__copies is None:
            return
        if len(self.__selection) > 1:
            self.__copies.copy(self.__source, self.__selection.indexes)
        elif not self.__exporter.copy(self.__source, index):
            self.__report_not_copied(index)

    def select_all(self) -> None:
        """Select every image, those of collapsed groups included, where there are images to see (``Ctrl+A``, #817).
        With redaction on, those nobody has looked at yet are left out, and the status line says how many."""
        if self.__layout is None or not self.__previews_visible:
            return
        count = len(self.__source)
        indexes = [index for index in range(count) if not is_unredacted(self.__source, index)]
        self.__selected_anew(self.__selection.select_all(indexes))
        if len(indexes) < count:
            self.__report_left_out(ExportReport(0, count - len(indexes), 0))

    def __report_not_copied(self, index: int) -> None:
        """Say on the status line that the one image asked for is not handed over.

        :param index: the image.
        """
        withheld = self.__exporter is not None and self.__exporter.is_withheld(self.__source, index)
        reason = " before it is redacted" if withheld else ""
        self.status_changed.emit(f"Could not copy {self.__source.describe(index).path_text}{reason}")

    def __report_left_out(self, report: ExportReport) -> None:
        """Say on the status line how many of several images are not handed over, and why; the current image when all
        are, in place of what an earlier copy left out.

        :param report: what became of them.
        """
        self.status_changed.emit(report.left_out or self.status_text())

    @property
    def collapsed(self) -> frozenset[str]:
        """The groups currently collapsed, by banner key."""
        return frozenset(self.__collapsed)

    def set_clamp(self, min_height: int, max_height: int) -> None:
        """Re-pack under a new row-height clamp -- the settings page's Apply.

        :param min_height: the shortest flush row.
        :param max_height: the tallest flush row.
        """
        if (min_height, max_height) == (self.__min_height, self.__max_height):
            return
        self.__min_height, self.__max_height = min_height, max_height
        self.schedule_repack()

    def set_flags(self, flags: ContentDisplayFlags) -> None:
        """Re-pack under new banner choices -- the settings page's Apply.

        The groups change with the boxes, so what was collapsed under the old ones no longer names
        anything; every group opens.

        :param flags: which boundaries are bannered.
        """
        if flags == self.__flags:
            return
        self.__flags = flags
        self.__collapsed.clear()
        self.__reveal_banner = None
        self.__reveal_index = None
        self.schedule_repack()

    def set_collapsed(self, key: str, collapsed: bool) -> None:
        """Collapse or expand the group under banner ``key`` -- what a click on the banner does.

        Either clears the selection, as a click anywhere else starts it over (#817). A group collapsed from inside it
        (its banner pinned, its own row scrolled off) is scrolled back to its banner once re-packed: the rows that
        vanished were the ones on screen, and without that the viewport would land somewhere in the middle of the next
        group.

        :param key: the group's banner key.
        :param collapsed: whether to collapse it.
        """
        if collapsed == (key in self.__collapsed):
            return
        self.set_selected(None)
        if collapsed:
            self.__collapsed.add(key)
            self.__reveal_banner = key
        else:
            self.__collapsed.discard(key)
        self.schedule_repack()

    @property
    def previews_visible(self) -> bool:
        """Whether the images are shown at all -- the app-wide previews toggle's state (#71)."""
        return self.__previews_visible

    def set_previews_visible(self, visible: bool) -> None:
        """Show the images, or only the banners -- the app-wide previews toggle (``Ctrl+Shift+``,
        backtick, #71), which clears every image off screen and reaches this grid like every
        document's strip, whose thumbnails go the same way. The banners stay, so the resource's
        archives and folders are still legible; every image row is packed away as a collapsed
        group's are.

        :param visible: whether the images are shown.
        """
        if visible == self.__previews_visible:
            return
        self.__previews_visible = visible
        self.schedule_repack()

    def reveal(self, index: int) -> None:
        """Select the image at ``index`` and bring it into view, expanding its group if that is
        collapsed -- what the viewer's close does with the image it was on (#221).

        The scroll lands once the next pack has run, since an expansion moves every row below it; an
        index outside the source is ignored.

        :param index: the position to reveal.
        """
        if not 0 <= index < len(self.__source):
            return
        group = self.__groups[index] if index < len(self.__groups) else None
        if group is not None and group in self.__collapsed:
            self.__collapsed.discard(group)
        self.set_selected(index)
        self.__reveal_index = index
        self.schedule_repack()

    def set_selected(self, index: int | None) -> None:
        """Select the image at ``index`` and no other, or clear the selection with ``None``.

        :param index: the position, or ``None``.
        """
        self.__selected_anew(self.__selection.select_only(index))

    def __extend_to(self, targets: Sequence[int]) -> None:
        """Select the range from where the selection started to an image or a group, every collapsed group it reaches
        whole; with nothing selected, the target alone. The far end becomes current (#817).

        :param targets: the image, or the group's images in browse order.
        """
        anchor = self.__selection.anchor
        start = targets[0] if anchor is None else anchor
        folded = (self.__members[key] for key in self.__collapsed)
        current = targets[-1] if targets[-1] > start else targets[0]
        self.__selected_anew(self.__selection.select_range(spanned(start, targets, folded), start, current))

    def __selected_anew(self, changed: bool) -> None:
        """Tell of a selection just made.

        :param changed: whether it is another than before; otherwise there is nothing to tell.
        """
        if not changed:
            return
        index = self.__selection.current
        self.__copy_action.setEnabled(index is not None and self.__exporter is not None)
        self.selection_changed.emit(index)
        self.__report_status()
        self.viewport().update()

    def schedule_repack(self) -> None:
        """Run the packing pass on the next event-loop turn, once for however many asks arrive."""
        self.__repack_timer.start()

    def index_at(self, point: QPoint) -> int | None:
        """The image under ``point`` (viewport coordinates), if any.

        :param point: the viewport position.
        :returns: the position in the source, or ``None`` over a gap, a banner (the pinned one
            included: it covers whatever row scrolled under it) or nothing.
        """
        if self.__layout is None:
            return None
        if 0 <= point.y() < BANNER_HEIGHT and self.pinned_banner() is not None:
            return None
        y = point.y() + self.verticalScrollBar().value()
        for row in self.__layout.rows_between(y, y + 1):
            if row.banner is not None:
                continue
            for index in range(row.first, row.last + 1):
                if QRect(*self.__layout.rects[index]).contains(point.x(), y):
                    return index
        return None

    def banner_at(self, point: QPoint) -> str | None:
        """The banner under ``point`` (viewport coordinates), if any -- the pinned one first.

        :param point: the viewport position.
        :returns: the group's key, or ``None`` when the point is not on a banner row.
        """
        if self.__layout is None:
            return None
        pinned = self.pinned_banner()
        if pinned is not None and 0 <= point.y() < BANNER_HEIGHT:
            return pinned
        y = point.y() + self.verticalScrollBar().value()
        for row in self.__layout.rows_between(y, y + 1):
            if row.banner is not None and row.y <= y < row.y + row.height:
                return row.banner
        return None

    def pinned_banner(self) -> str | None:
        """The group whose banner is pinned to the top of the viewport: the group of the first image
        row on screen, once its own banner row has scrolled above the top.

        What lets a group be collapsed from anywhere inside it -- a folder of hundreds of images would
        otherwise need scrolling back to its banner.

        :returns: the group's key, or ``None`` while the top of the viewport shows a banner row of its
            own or nothing is scrolled off.
        """
        layout = self.__layout
        if layout is None:
            return None
        offset = self.verticalScrollBar().value()
        group: str | None = None
        for row in layout.rows_between(offset, offset + 1):
            if row.banner is not None:
                # the top of the viewport is a banner row itself: nothing to pin over it
                return None
            group = self.__groups[row.first]
        return group if group is not None and offset > 0 else None

    def banner_label(self, key: str) -> str:
        """What the banner of group ``key`` reads right now.

        :param key: the group's key.
        :returns: the label, mark and count included.
        """
        return banner_label(key, len(self.__members.get(key, ())), collapsed=key in self.__collapsed)

    def status_text(self) -> str:
        """What the dock's status line says: the current image's path, else the hovered one's, else
        nothing."""
        index = self.selected if self.selected is not None else self.__hovered
        if index is None or index >= len(self.__source):
            return ""
        return self.__source.describe(index).path_text

    @override
    def resizeEvent(self, event: QResizeEvent) -> None:
        """Re-pack to the new size -- keeping the current image on screen if it was, which the pack
        itself does, except that it must be judged against the viewport **as it was**: a dock made
        shorter has just pushed a cell at its old bottom edge out of the new viewport, and that cell
        is exactly the one to keep. A selection the user has scrolled away from stays away.

        :param event: the Qt resize event, forwarded to the base class.
        """
        super().resizeEvent(event)
        shrink = event.oldSize().height() - event.size().height() if event.oldSize().isValid() else 0
        # a selection is only ever made into the current table (a reset clears it as it drops the
        # table), so it always has a rect to judge
        if (
            self.selected is not None
            and self.__layout is not None
            and self.__is_in_view(self.__layout, self.selected, self.viewport().height() + shrink)
        ):
            self.__reveal_index = self.selected
        self.schedule_repack()

    def __is_in_view(self, layout: PackedLayout, index: int, viewport_height: int) -> bool:
        """Whether ``index``'s cell intersects a viewport ``viewport_height`` tall at the current
        scroll offset, under ``layout``.

        :param layout: the table to read the cell from.
        :param index: the position.
        :param viewport_height: the viewport's height to judge against.
        :returns: ``False`` for a hidden cell.
        """
        _, top, _, height = layout.rects[index]
        offset = self.verticalScrollBar().value()
        return height > 0 and top < offset + viewport_height and top + height > offset

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        """Paint the rows in the viewport from the table, requesting what they need.

        :param event: the Qt paint event; the whole viewport is painted either way.
        """
        del event
        layout = self.__layout
        if layout is None:
            return
        painter = QPainter(self.viewport())
        # a thumbnail is decoded for this screen's ratio and painted one device pixel per pixel; the
        # hint covers the rare cell it does not match exactly, so that resample is not nearest-neighbor
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        offset = self.verticalScrollBar().value()
        viewport_height = self.viewport().height()
        wanted: list[str] = []
        visible: list[int] = []
        for row in layout.rows_between(offset, offset + viewport_height):
            if row.banner is not None:
                self.__paint_banner(painter, row.y - offset, row.height, row.banner)
                continue
            for index in range(row.first, row.last + 1):
                x, y, w, h = layout.rects[index]
                self.__paint_image(painter, QRect(x, y - offset, w, h), index, row.height)
                wanted.append(thumbnail_cache_key(self.__source.key(index), row.height, self.devicePixelRatio()))
                visible.append(index)
        self.__paint_pinned_banner(painter)
        painter.end()
        self.__loader.retain(self, wanted)
        # headers for what is in view and one screen ahead, so the pack settles before it scrolls in
        ahead = [
            index
            for row in layout.rows_between(offset + viewport_height, offset + 2 * viewport_height)
            if row.banner is None
            for index in range(row.first, row.last + 1)
        ]
        self.__model.request_dimensions([*visible, *ahead])

    @override
    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Keyboard navigation (#221): LEFT/RIGHT select the previous/next image, UP/DOWN the nearest
        image in the row above/below, each taking a range with SHIFT (#817), ``+``/``-`` (keypad included)
        expand/collapse the current group -- the current image's, else the pinned one's, else the first on
        screen -- and ESC clears the selection. Anything else passes on.

        :param event: the Qt key event.
        """
        extend = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        layout, current = self.__layout, self.selected
        match event.key():
            case Qt.Key.Key_Escape:
                self.set_selected(None)
            case Qt.Key.Key_Left | Qt.Key.Key_Right if layout is not None:
                self.__step_to(layout.image_beside(current, event.key() == Qt.Key.Key_Right), extend)
            case Qt.Key.Key_Up | Qt.Key.Key_Down if layout is not None:
                self.__step_to(layout.image_in_next_row(current, event.key() == Qt.Key.Key_Down), extend)
            case Qt.Key.Key_Plus | Qt.Key.Key_Minus:
                group = self.current_group()
                if group is not None:
                    self.set_collapsed(group, event.key() == Qt.Key.Key_Minus)
            case _:
                super().keyPressEvent(event)
                return
        event.accept()

    def current_group(self) -> str | None:
        """The group the keyboard's ``+``/``-`` act on: the current image's, else the pinned banner's,
        else that of the first banner or image row on screen.

        :returns: the group's key, or ``None`` with no banners at all or nothing packed.
        """
        if self.selected is not None and self.selected < len(self.__groups):
            return self.__groups[self.selected]
        pinned = self.pinned_banner()
        if pinned is not None or self.__layout is None:
            return pinned
        offset = self.verticalScrollBar().value()
        on_screen = self.__layout.rows_between(offset, offset + self.viewport().height())
        first = next(iter(on_screen), None)
        if first is None:
            return None
        return first.banner if first.banner is not None else self.__groups[first.first]

    def __step_to(self, index: int | None, extend: bool) -> None:
        """Select an image an arrow moved to, alone or as the end of a range, and bring it into view.

        :param index: the image; ``None`` past the ends, where nothing changes.
        :param extend: whether the range from where the selection started is taken.
        """
        if index is None:
            return
        if not extend:
            self.reveal(index)
            return
        self.__extend_to([index])
        self.__reveal_index = index
        self.schedule_repack()

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:
        """Remember a left press on an image: a move past the drag distance from it drags that image out (#395).

        :param event: the Qt mouse event, forwarded to the base class.
        """
        super().mousePressEvent(event)
        self.__dragged = False
        self.__pressed = None
        exporter = self.__exporter
        if event.button() != Qt.MouseButton.LeftButton or exporter is None:
            return
        point = event.position().toPoint()
        index = self.index_at(point)
        if index is not None:
            self.__pressed = (point, index, exporter)

    @override
    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        """Track the hovered image for the status line, and drag a pressed image out once the pointer has moved far
        enough from the press (#395).

        :param event: the Qt mouse event, forwarded to the base class.
        """
        super().mouseMoveEvent(event)
        point = event.position().toPoint()
        self.__set_hovered(self.index_at(point))
        pressed = self.__pressed
        if pressed is None or not event.buttons() & Qt.MouseButton.LeftButton:
            return
        start, index, exporter = pressed
        if (point - start).manhattanLength() >= QApplication.startDragDistance():
            self.__drag(index, exporter)

    def __drag(self, index: int, exporter: ImageExporter) -> None:
        """Drag the selection out from one of its images, or an image that is not selected alone, selecting it: one as a
        staged file and as pixels, several as files (#817). Returns once it is dropped.

        :param index: the pressed image's position.
        :param exporter: what stages them.
        """
        self.__pressed = None
        self.__dragged = True
        if index not in self.__selection:
            self.set_selected(index)
        picture = self.viewport().grab(self.__cell_rect(index))
        if len(self.__selection) > 1:
            indexes = self.__selection.indexes
            self.__report_left_out(exporter.drag_several(self.viewport(), self.__source, indexes, picture))
        elif not exporter.drag(self.viewport(), self.__source, index, picture):
            self.__report_not_copied(index)

    def __cell_rect(self, index: int) -> QRect:
        """Where an image is drawn, in viewport coordinates.

        :param index: the image's position.
        :returns: its cell; an empty rect before the first pack.
        """
        layout = self.__layout
        x, y, w, h = layout.rects[index] if layout is not None else (0, 0, 0, 0)
        return QRect(x, y - self.verticalScrollBar().value(), w, h)

    @override
    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        """Offer **Copy** for the selection, which the image under the pointer becomes first unless it is part of it,
        and **Scan Images** for them all (#323); nothing over a gap or a banner.

        The Menu key sends a synthetic position that means nothing here, so it acts on the current selection.

        :param event: the Qt context-menu event, in viewport coordinates.
        """
        if event.reason() == QContextMenuEvent.Reason.Keyboard:
            if self.selected is None:
                return
        else:
            index = self.index_at(event.pos())
            if index is None:
                return
            if index not in self.__selection:
                self.set_selected(index)
        menu = QMenu(self)
        try:
            menu.addAction(self.__copy_action)
            if self.__scan_action is not None:
                menu.addSeparator()
                menu.addAction(self.__scan_action)
            menu.exec(event.globalPos())
        finally:
            menu.deleteLater()

    @override
    def leaveEvent(self, event: QEvent) -> None:
        """Nothing is hovered once the pointer leaves.

        :param event: the Qt leave event, forwarded to the base class.
        """
        super().leaveEvent(event)
        self.__set_hovered(None)

    @override
    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        """A left click selects the image under it alone (or deselects it when it is the only one), or
        collapses/expands the group under a banner. With Ctrl it adds the image, or the banner's group, to the
        selection or takes it out; with Shift it takes the range to it (#817). Neither does anything while the
        previews are hidden, when what is selected could not be seen.

        Release, not press, and only when the release lands where the press did -- the standard "this
        was a click, not a drag away" test. The release that ends a double-click is swallowed, or the
        open would be followed by a stray toggle of the selection; so is one that ends a drag out.

        :param event: the Qt mouse event, forwarded to the base class.
        """
        super().mouseReleaseEvent(event)
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self.__pressed = None
        if self.__dragged:
            # cleared by the next press too: a platform whose drag swallows the release never sends this one
            self.__dragged = False
            return
        if self.__swallow_release:
            self.__swallow_release = False
            return
        point = event.position().toPoint()
        banner = self.banner_at(point)
        index = self.index_at(point)
        if banner is not None:
            targets = self.__members[banner]
        elif index is not None:
            targets = [index]
        else:
            return
        if event.modifiers() & (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.ControlModifier):
            if not self.__previews_visible:
                return
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                self.__extend_to(targets)
            else:
                self.__selected_anew(self.__selection.toggle(targets))
        elif banner is not None:
            self.set_collapsed(banner, banner not in self.__collapsed)
        else:
            self.set_selected(None if self.__selection.indexes == (index,) else index)

    @override
    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        """Open the image under a left double-click, selected -- whatever the selection was before,
        and whether or not the click that started the double-click toggled it off.

        :param event: the Qt mouse event, forwarded to the base class.
        """
        super().mouseDoubleClickEvent(event)
        if event.button() != Qt.MouseButton.LeftButton:
            return
        point = event.position().toPoint()
        if self.banner_at(point) is not None:
            # the first click already toggled the group; the release that ends this double-click
            # must not toggle it back
            self.__swallow_release = True
            return
        index = self.index_at(point)
        if index is not None:
            self.__swallow_release = True
            self.set_selected(index)
            self.image_activated.emit(index)

    def __set_hovered(self, index: int | None) -> None:
        """Remember the hovered image and re-report the status line if that changes what it says.

        :param index: the hovered position, or ``None``.
        """
        if index == self.__hovered:
            return
        self.__hovered = index
        if self.selected is None:
            self.__report_status()

    def __report_status(self) -> None:
        """Announce what the status line should say now."""
        self.status_changed.emit(self.status_text())

    def __paint_banner(self, painter: QPainter, y: int, height: int, key: str) -> None:
        """Paint one banner row: its mark centered in a fixed column, then its label, elided to what
        is left of the width -- in the palette's placeholder color, bold. Two columns, so the label
        stands still when the mark changes width on a toggle. A collapsed group with anything selected has the ring,
        thin enough to leave its label clear.

        :param painter: the painter.
        :param y: the row's top in viewport coordinates.
        :param height: the row's height.
        :param key: the group's key.
        """
        members = self.__members[key]
        mark, text = banner_parts(key, len(members), collapsed=key in self.__collapsed)
        font = painter.font()
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(self.palette().color(QPalette.ColorRole.PlaceholderText))
        mark_rect = QRect(BANNER_INSET, y, BANNER_MARK_WIDTH, height)
        painter.drawText(mark_rect, Qt.AlignmentFlag.AlignCenter, mark)
        left = BANNER_INSET + BANNER_MARK_WIDTH
        rect = QRect(left, y, self.viewport().width() - left - BANNER_INSET, height)
        # elided in the middle: the path's start and the count at its end are the parts that tell
        # one group from the next, and the folder names between are what a narrow dock can spare
        elided = painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideMiddle, rect.width())
        painter.drawText(rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided)
        font.setBold(False)
        painter.setFont(font)
        if key in self.__collapsed and any(index in self.__selection for index in members):
            self.__paint_ring(painter, QRect(0, y, self.viewport().width(), height), THUMBNAIL_BORDER)

    def __paint_ring(self, painter: QPainter, rect: QRect, border: int) -> None:
        """Mark what is selected: an odd-even-filled ring, as the thumbnail row marks its current item with.

        :param painter: the painter.
        :param rect: the image's cell, or the collapsed group's banner.
        :param border: how thick it is.
        """
        ring = QPainterPath()
        ring.addRect(QRectF(rect))
        ring.addRect(QRectF(rect.adjusted(border, border, -border, -border)))
        painter.fillPath(ring, self.palette().color(QPalette.ColorRole.Highlight))

    def __paint_pinned_banner(self, painter: QPainter) -> None:
        """Paint the current group's banner pinned over the top of the viewport, if one is
        (:meth:`pinned_banner`), on the widget's own background so the rows scroll under it.

        :param painter: the painter.
        """
        pinned = self.pinned_banner()
        if pinned is None:
            return
        painter.fillRect(0, 0, self.viewport().width(), BANNER_HEIGHT, self.palette().color(QPalette.ColorRole.Window))
        self.__paint_banner(painter, 0, BANNER_HEIGHT, pinned)

    def __paint_image(self, painter: QPainter, rect: QRect, index: int, height: int) -> None:
        """Paint one image cell: its thumbnail, redacted (#325), or a placeholder while it decodes or once it failed, or
        with the mark while it is held back to be tagged and redacted (#805), and the selection ring when it is
        selected.

        :param painter: the painter.
        :param rect: the cell in viewport coordinates.
        :param index: the image's position.
        :param height: the row height the thumbnail is decoded at.
        """
        ratio = self.devicePixelRatio()
        held = self.__source.is_held(index)
        pixmap = None if held else self.__loader.request(self, self.__source, index, height, ratio)
        if pixmap is not None:
            # fitted and centered, never stretched: the cell was packed from the header's aspect, and
            # a thumbnail that disagrees with it (a header still unread, or a format whose stored size
            # differs from its shown one) must show its own proportions inside the cell. Sized in
            # logical pixels, which is what the pixmap's own ratio makes its device pixels into
            fitted = pixmap.deviceIndependentSize().toSize().scaled(rect.size(), Qt.AspectRatioMode.KeepAspectRatio)
            target = QRect(QPoint(0, 0), fitted)
            target.moveCenter(rect.center())
            painter.drawPixmap(target, redacted(pixmap, self.__source.redaction(index)))
            paint_detection_markers(painter, target, self.__source.markers(index))
        else:
            color = self.palette().color(QPalette.ColorRole.Text)
            failed = not held and self.__loader.failed(self.__source.key(index), height, ratio)
            color.setAlpha(BROKEN_ALPHA if failed else PLACEHOLDER_ALPHA)
            painter.fillRect(rect, color)
            if held:
                paint_analyzing_mark(painter, rect, QPalette.ColorRole.PlaceholderText)
        if index in self.__selection:
            self.__paint_ring(painter, rect, SELECTION_BORDER)

    def __repack(self) -> None:
        """The packing pass: banners and groups from the flags, aspects from the model, geometry from
        `pack_rows` -- with a collapsed group's images left out.

        A current image on screen under the outgoing table is kept on screen under the new one:
        every pass can move it (a header landing changes a row's height, a width changes every row),
        and the scroll offset alone would land on other images."""
        if (
            self.__reveal_index is None
            and self.selected is not None
            and self.__layout is not None
            and self.__is_in_view(self.__layout, self.selected, self.viewport().height())
        ):
            self.__reveal_index = self.selected
        entries = self.__model.entries
        rehu_directory = self.__model.rehu_directory
        if rehu_directory is not None:
            banners = dict(banner_rows(entries, rehu_directory, self.__flags))
            self.__groups = group_of(entries, rehu_directory, self.__flags)
        else:
            banners = {}
            self.__groups = [None] * len(entries)
        self.__members = {}
        for index, group in enumerate(self.__groups):
            if group is not None:
                self.__members.setdefault(group, []).append(index)
        hide_all = not self.__previews_visible
        items = [
            LayoutItem(
                self.__model.aspect(index),
                banners.get(index),
                hidden=hide_all or self.__groups[index] in self.__collapsed,
            )
            for index in range(len(entries))
        ]
        width = max(1, self.viewport().width())
        self.__layout = pack_rows(items, width, self.__min_height, self.__max_height, ITEM_SPACING, BANNER_HEIGHT)
        scrollbar = self.verticalScrollBar()
        scrollbar.setRange(0, max(0, self.__layout.height - self.viewport().height()))
        scrollbar.setPageStep(self.viewport().height())
        scrollbar.setSingleStep(max(1, self.__min_height // 2))
        if self.__reveal_banner is not None:
            # the collapsed banner's row lands at the top of the viewport; a banner already on screen
            # (its row below the scroll offset) stays where it is, so a click there shifts nothing.
            # The banner is always in this table: the key came off the previous one, and the two
            # things that change the set of banners (a reset, new flags) drop the ask
            banner_tops = {row.banner: row.y for row in self.__layout.rows if row.banner is not None}
            scrollbar.setValue(min(scrollbar.value(), banner_tops[self.__reveal_banner]))
            self.__reveal_banner = None
        if self.__reveal_index is not None:
            # the least scroll that brings the whole cell into the viewport -- nothing when it is
            # already there, so a viewer closed on the image it opened from leaves the grid still
            _, top, _, height = self.__layout.rects[self.__reveal_index]
            bottom = top + height
            viewport_height = self.viewport().height()
            # a cell packed away (previews hidden app-wide) has no place to scroll to
            if height <= 0:
                pass
            elif top < scrollbar.value():
                scrollbar.setValue(top - ITEM_SPACING)
            elif bottom > scrollbar.value() + viewport_height:
                scrollbar.setValue(bottom + ITEM_SPACING - viewport_height)
            self.__reveal_index = None
        self.viewport().update()

    def __on_model_reset(self) -> None:
        """Adopt the new entries' source and re-pack from the top, with nothing selected or collapsed.

        The old table is dropped **now**, not when the pack runs: its rects index the old sequence, and
        a paint or a click arriving before the next event-loop turn would read them against a source
        that may be shorter.
        """
        self.__layout = None
        self.__source = self.__model.source
        # a press on the old sequence names an image the new one may not hold
        self.__pressed = None
        self.__collapsed.clear()
        self.__reveal_banner = None
        self.__reveal_index = None
        self.__hovered = None
        self.set_selected(None)
        if self.__copies is not None:
            self.__copies.cancel()
        self.verticalScrollBar().setValue(0)
        self.schedule_repack()

    def __on_thumbnail_ready(self, cache_key: str) -> None:
        """Repaint as a thumbnail lands -- coarse, like the row's: the loader announces every decode.

        :param cache_key: the thumbnail's cache key; unused.
        """
        del cache_key
        self.viewport().update()

    def __on_released(self) -> None:
        """Repaint as images are released, or are to be asked about anew (#805), or are redacted or marked otherwise
        (#325, #813)."""
        self.viewport().update()

    def __on_scrolled(self, value: int) -> None:
        """Repaint on scroll; the whole viewport, since every row moved -- and re-read what is under
        the pointer, which a scroll changes without the pointer moving.

        :param value: the new scroll position; unused.
        """
        del value
        self.viewport().update()
        if self.viewport().underMouse():
            self.__set_hovered(self.index_at(self.viewport().mapFromGlobal(QCursor.pos())))
