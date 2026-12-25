"""Dragging the entries of the Bookmarks menu and toolbar ([[plugins#bookmarks]], #784)."""

import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final, cast, override

from PySide6.QtCore import QObject, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import (
    QAction,
    QColor,
    QDrag,
    QDragEnterEvent,
    QDragMoveEvent,
    QDropEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPalette,
    QPixmap,
)
from PySide6.QtWidgets import QApplication, QMenu, QToolBar, QWidget
from rehuco_core.bookmarks import APPEND, Folder, Item, ItemRef
from shiboken6 import isValid

from .bookmarks_drop_view import BAND_ALPHA, LINE_WIDTH, DropPlace
from .bookmarks_store import BookmarksStore
from .bookmarks_tree_model import BOOKMARKS_MIME_TYPE, BookmarksTreeModel

type EntriesHost = QMenu | QToolBar
"""What shows entries, each an action whose data is the :class:`~rehuco_core.bookmarks.ItemRef` of its item."""

HOLD_MS: Final = 500
"""How long a drag rests on an entry before a folder's menu opens."""


class DropMark(QWidget):
    """Where a drop would go, drawn over the entries of a menu or a toolbar: a line, or a band over a folder's entry.
    A widget of its own, since the buttons of a toolbar cover what the toolbar paints.

    :param host: the menu or toolbar.
    """

    def __init__(self, host: EntriesHost) -> None:
        super().__init__(host)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.__is_band = False
        self.hide()

    def show_at(self, place: QRect, is_band: bool) -> None:
        """Draw the mark.

        :param place: where, in the host's coordinates.
        :param is_band: whether it lets the entry under it through.
        """
        self.__is_band = is_band
        self.setGeometry(place)
        self.show()
        self.raise_()
        self.update()

    @override
    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802  (Qt API name)
        del event
        color = QColor(self.palette().color(QPalette.ColorRole.Highlight))
        if self.__is_band:
            color.setAlpha(BAND_ALPHA)
        painter = QPainter(self)
        try:
            painter.fillRect(self.rect(), color)
        finally:
            painter.end()


@dataclass(frozen=True, slots=True)
class DropTarget:
    """Where a drop would go.

    :param folder: the folder that takes it.
    :param row: the row it goes before there.
    :param place: where that is by the entry it is over.
    :param action: that entry; ``None`` over an empty toolbar.
    """

    folder: Folder
    row: int
    place: DropPlace
    action: QAction | None


@dataclass(frozen=True, slots=True)
class Pressed:
    """The entry the left button went down on.

    :param ref: its item.
    :param position: where, in global coordinates.
    :param picture: the entry as it was drawn, which the pointer carries.
    """

    ref: ItemRef
    position: QPoint
    picture: QPixmap


class BookmarkDrag(QObject):  # pylint: disable=too-many-instance-attributes
    """Drags the entries of one surface, the Bookmarks menu or toolbar with every folder's menu under it, and takes
    what is dropped on them, from the other surfaces too.

    **A drop goes before or after the entry it is over**, by the half it is on; over a folder's entry its middle half
    puts it into the folder, at the end. An entry that names no item, such as a command, takes nothing. A drag resting
    on a folder's entry opens its menu.

    **What a drag carries, what is refused and the move itself are the tree model's**
    (:class:`~.bookmarks_tree_model.BookmarksTreeModel`), as in the dock.

    The menus stay open under a drag, and get the release that ends it once it is over, which would trigger the entry
    under the pointer: :meth:`released` tells it apart.

    :param store: the bookmarks.
    :param root: the surface.
    :param open_folder: shows a toolbar's folder menu, by its button's action, and closes the others; a menu needs none.
    """

    def __init__(
        self, store: BookmarksStore, root: EntriesHost, open_folder: Callable[[QAction], object] | None = None
    ) -> None:
        super().__init__(root)
        self.__store: Final = store
        self.__root: Final = root
        self.__open_folder: Final = open_folder
        self.__model: Final = BookmarksTreeModel(store, parent=self)
        self.__pressed: Pressed | None = None
        self.__ends_in_release = False
        """Whether the next release is the one that ended a drag."""
        self.__is_dragging = False
        self.__held: tuple[EntriesHost, QAction] | None = None
        """The entry the drag rests on."""
        self.__hold_timer: Final = QTimer(self)
        self.__hold_timer.setSingleShot(True)
        self.__hold_timer.setInterval(HOLD_MS)
        self.__hold_timer.timeout.connect(self.__on_held)

    # region The mouse

    def press(self, host: EntriesHost, action: QAction | None, position: QPoint) -> None:
        """The left button went down.

        :param host: the menu or toolbar it did on.
        :param action: the entry; ``None`` for none.
        :param position: where, in global coordinates.
        """
        self.__ends_in_release = False
        ref = action.data() if action is not None else None
        self.__pressed = (
            Pressed(ref, position, host.grab(host.actionGeometry(action)))
            if action is not None and isinstance(ref, ItemRef)
            else None
        )

    def travel(self, event: QMouseEvent) -> bool:
        """The pointer moved: start the drag once it is far enough from the press.

        :param event: the move.
        :returns: whether it started one.
        """
        if not event.buttons() & Qt.MouseButton.LeftButton:
            # nothing is said of a drag that ended: Qt sends such a move ahead of its release
            self.__pressed = None
            return False
        pressed = self.__pressed
        if (
            pressed is None
            or (event.globalPosition().toPoint() - pressed.position).manhattanLength()
            < QApplication.startDragDistance()
        ):
            return False
        self.__pressed = None
        # from the event loop: the drop may replace a menu, which must not be deleted while it is handling this move
        QTimer.singleShot(0, self, lambda: self.__drag(pressed))
        return True

    def released(self) -> bool:
        """The left button went up.

        :returns: whether that only ended a drag, so it is no click.
        """
        self.__pressed = None
        ended, self.__ends_in_release = self.__ends_in_release, False
        return ended

    def __drag(self, pressed: Pressed) -> None:
        """Drag an entry until it is dropped or let go.

        :param pressed: the entry.
        """
        item = self.__store.tree.item(pressed.ref)
        if item is None or not QApplication.mouseButtons() & Qt.MouseButton.LeftButton:
            return
        # the surface is the source, and not the menu of a folder, which the drop may replace
        drag = QDrag(self.__root)
        drag.setMimeData(self.__model.mimeData([self.__model.index_of(item)]))
        drag.setPixmap(pressed.picture)
        self.__ends_in_release = True
        self.__is_dragging = True
        if sys.platform == "win32":
            # pylint: disable-next=import-outside-toplevel
            from .drag_start_windows import NativeDragStart

            # or Qt never starts one from a menu inside a menu
            NativeDragStart.wake()
        drag.exec(Qt.DropAction.MoveAction)
        self.__is_dragging = False
        self.__rest_on(None)
        for mark in self.__root.findChildren(DropMark):
            mark.hide()

    def menu_shown(self) -> None:
        """A menu of the surface opens: unless a drag is under way, no release of one is to come."""
        self.__ends_in_release = self.__is_dragging

    def menu_hidden(self) -> None:
        """A menu of the surface is about to lose its window, closed under a drag by this or by Qt."""
        if self.__is_dragging:
            # once it has
            QTimer.singleShot(0, self, self.__keep_windows)

    def __keep_windows(self) -> None:
        """Give each closed menu of the surface its native window back, still hidden. On Windows, Qt (6.11) ends a drag
        by a release sent to the window it started from, whose native one it uses without asking whether there is one:
        closing that menu under the drag would crash the application at the drop."""
        for host in (self.__root, *self.__root.findChildren(QMenu)):
            window = host.windowHandle()
            if window is not None:
                # does nothing for one that has it
                window.create()

    # endregion

    # region The drop

    @staticmethod
    def enter(event: QDragEnterEvent) -> None:
        """A drag came over a menu or a toolbar: take it if it carries bookmarks, wherever it then goes.

        :param event: the event.
        """
        if event.mimeData().hasFormat(BOOKMARKS_MIME_TYPE):
            event.acceptProposedAction()
        else:
            event.ignore()

    def over(self, host: EntriesHost, event: QDragMoveEvent) -> None:
        """A drag moves over a menu or a toolbar: draw where it would go.

        :param host: the menu or toolbar.
        :param event: the event.
        """
        # wherever the drag started, and whether or not it is taken here
        self.__ends_in_release = True
        target = self.__taken_at(host, event)
        if target is None:
            self.left(host)
            event.ignore()
            return
        event.setDropAction(Qt.DropAction.MoveAction)
        event.accept()
        self.__mark_of(host).show_at(self.__marked(host, target), target.place is DropPlace.INSIDE)
        self.__rest_on((host, target.action) if target.action is not None else None)

    def left(self, host: EntriesHost) -> None:
        """A drag left a menu or a toolbar, or is where it takes none.

        :param host: the menu or toolbar.
        """
        self.__mark_of(host).hide()
        self.__rest_on(None)

    def drop(self, host: EntriesHost, event: QDropEvent) -> None:
        """Move what was dropped on a menu or a toolbar.

        :param host: the menu or toolbar.
        :param event: the event.
        """
        target = self.__taken_at(host, event)
        self.left(host)
        if target is None:
            event.ignore()
            return
        event.setDropAction(Qt.DropAction.MoveAction)
        event.accept()
        self.__model.dropMimeData(
            event.mimeData(), Qt.DropAction.MoveAction, target.row, 0, self.__model.index_of(target.folder)
        )

    def __taken_at(self, host: EntriesHost, event: QDropEvent) -> DropTarget | None:
        """Where a drag would go, if it is taken there.

        :param host: the menu or toolbar it is over.
        :param event: the drag's move or drop.
        :returns: the place; ``None`` where it is refused.
        """
        target = self.__target_at(host, event.position().toPoint())
        if target is None or not self.__model.canDropMimeData(
            event.mimeData(), Qt.DropAction.MoveAction, target.row, 0, self.__model.index_of(target.folder)
        ):
            return None
        return target

    def __target_at(self, host: EntriesHost, position: QPoint) -> DropTarget | None:
        """Where a point of a menu or a toolbar puts a drop.

        :param host: the menu or toolbar.
        :param position: the point.
        :returns: the place; ``None`` over what names no item.
        """
        if isinstance(host, QMenu):
            action = host.actionAt(position)
        else:
            entries = [entry for entry in host.actions() if not host.widgetForAction(entry).isHidden()]
            if not entries:
                return DropTarget(self.__store.tree.root, APPEND, DropPlace.END, None)
            # the space between two buttons is the next one's, and that past the last the last one's
            action = next((entry for entry in entries if self.__share(host, entry, position) < 1), entries[-1])
        item = self.__item_of(action)
        if action is None or item is None or item.parent is None:
            return None
        share = self.__share(host, action, position)
        if isinstance(item, Folder) and 0.25 <= share < 0.75:
            return DropTarget(item, APPEND, DropPlace.INSIDE, action)
        if share < 0.5:
            return DropTarget(item.parent, item.row, DropPlace.ABOVE, action)
        return DropTarget(item.parent, item.row + 1, DropPlace.BELOW, action)

    def __item_of(self, action: QAction | None) -> Item | None:
        """The item an entry names.

        :param action: the entry.
        :returns: the item; ``None`` for an entry of none.
        """
        ref = action.data() if action is not None else None
        return self.__store.tree.item(ref) if isinstance(ref, ItemRef) else None

    @staticmethod
    def __runs_across(host: EntriesHost) -> bool:
        """Whether the entries stand side by side, and not under one another.

        :param host: the menu or toolbar.
        :returns: whether they do.
        """
        return isinstance(host, QToolBar) and host.orientation() == Qt.Orientation.Horizontal

    @staticmethod
    def __share(host: EntriesHost, action: QAction, position: QPoint) -> float:
        """How far along an entry a point is.

        :param host: the menu or toolbar.
        :param action: the entry.
        :param position: the point.
        :returns: from 0 at the entry's start to 1 past its end; less or more for a point outside it.
        """
        entry = host.actionGeometry(action)
        if BookmarkDrag.__runs_across(host):
            return (position.x() - entry.left()) / max(entry.width(), 1)
        return (position.y() - entry.top()) / max(entry.height(), 1)

    @staticmethod
    def __marked(host: EntriesHost, target: DropTarget) -> QRect:
        """Where the mark of a drop is drawn.

        :param host: the menu or toolbar.
        :param target: where the drop goes.
        :returns: the folder's entry, or the line beside the entry.
        """
        across = BookmarkDrag.__runs_across(host)
        if target.action is None:
            entry = host.rect()
        else:
            entry = host.actionGeometry(target.action)
        if target.place is DropPlace.INSIDE:
            return entry
        start, end = (entry.left(), entry.right() + 1) if across else (entry.top(), entry.bottom() + 1)
        at = (end if target.place is DropPlace.BELOW else start) - LINE_WIDTH // 2
        # whole at the very edges too
        at = max(0, min(at, (host.width() if across else host.height()) - LINE_WIDTH))
        if across:
            return QRect(at, entry.top(), LINE_WIDTH, entry.height())
        return QRect(entry.left(), at, entry.width(), LINE_WIDTH)

    @staticmethod
    def __mark_of(host: EntriesHost) -> DropMark:
        """The mark of a menu or a toolbar, made the first time.

        :param host: the menu or toolbar.
        :returns: the mark.
        """
        return host.findChild(DropMark, options=Qt.FindChildOption.FindDirectChildrenOnly) or DropMark(host)

    # endregion

    # region Resting on an entry

    def __rest_on(self, entry: tuple[EntriesHost, QAction] | None) -> None:
        """Note the entry a drag is over, and wait for it to rest there.

        :param entry: the entry and what it is in; ``None`` for none.
        """
        if entry == self.__held:
            return
        self.__held = entry
        self.__hold_timer.stop()
        if entry is not None:
            self.__hold_timer.start()

    def __on_held(self) -> None:
        """Open the menu of the folder the drag rests on, and close the one opened beside it."""
        # the timer runs only while there is one
        host, action = cast(tuple[EntriesHost, QAction], self.__held)
        # the tree may have changed under the drag, and the entry gone
        if not isValid(host) or not isValid(action):
            return
        if self.__open_folder is not None and host is self.__root:
            self.__open_folder(action)
        else:
            cast(QMenu, host).setActiveAction(action)
        # at once, as the drop may come next, whose release the menu just opened would take for a click
        self.__keep_windows()
        self.__ends_in_release = True

    # endregion
