"""The bookmarks tree as the entries of a menu or a toolbar ([[plugins#bookmarks]], #782, #783, #784)."""

from collections.abc import Callable
from functools import partial
from typing import Final, cast, override

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QContextMenuEvent,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QHideEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPalette,
    QShowEvent,
)
from PySide6.QtWidgets import QMenu, QStyle, QStyleOptionMenuItem, QWidget
from rehuco_core.bookmarks import Bookmark, ChangeKind, Folder, ItemKind, ItemRef, Separator, TreeChange

from ..fields.colors import ERROR_COLOR
from ..svg_icon_cache import SvgIconCache
from .bookmark_drag import BookmarkDrag
from .bookmark_name_delegate import GLYPHS
from .bookmark_opener import BookmarkOpener
from .bookmark_records import BookmarkRecords
from .bookmarks_store import BookmarksStore

PAINTED_ROLES: Final = (
    QPalette.ColorRole.Text,
    QPalette.ColorRole.WindowText,
    QPalette.ColorRole.ButtonText,
    QPalette.ColorRole.HighlightedText,
)
"""The roles a style may draw an entry's text in."""


class BookmarkEntriesMenu(QMenu):
    """A menu of bookmarks, which draws the entries of records the catalog does not hold in red: a ``QAction`` has no
    color of its own.

    A right-click asks for the context menu of the entry under it (:attr:`context_requested`), and triggers nothing.

    :param title: what it reads.
    :param parent: optional Qt parent.
    """

    context_requested = Signal(object, QPoint)
    """Emitted with the :class:`~PySide6.QtGui.QAction` right-clicked and the global position."""

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(title, parent)
        self.__missing: Final[list[QAction]] = []
        self.__drag: BookmarkDrag | None = None
        self.__opener: QWidget | None = None
        # a missing bookmark's path is its tooltip, as in the dock
        self.setToolTipsVisible(True)

    @property
    def missing(self) -> tuple[QAction, ...]:
        """The entries drawn in red."""
        return tuple(self.__missing)

    def add_missing(self, action: QAction) -> None:
        """Draw an entry of this menu in red.

        :param action: the entry.
        """
        self.__missing.append(action)

    def forget_missing(self, action: QAction) -> None:
        """Draw an entry as the style does.

        :param action: the entry.
        """
        if action in self.__missing:
            self.__missing.remove(action)

    def take_drags(self, drag: BookmarkDrag) -> None:
        """Have the entries dragged, and take what is dropped on them.

        :param drag: does both.
        """
        self.__drag = drag
        self.setAcceptDrops(True)

    @property
    def opener(self) -> QWidget | None:
        """The button the menu was opened under; ``None`` for one opened any other way."""
        return self.__opener

    def popup_from(self, opener: QWidget, position: QPoint) -> None:
        """Open the menu under a button. A press on the button closes it, and does not open it again.

        :param opener: the button.
        :param position: where, in global coordinates.
        """
        self.__opener = opener
        self.popup(position)

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802  (Qt API name)
        position = event.position().toPoint()
        if not self.rect().contains(position):
            self.__keep_from_opener(event.globalPosition().toPoint())
        elif event.button() == Qt.MouseButton.RightButton:
            # the context menu's; one outside the menu closes it, as any press does
            return
        elif event.button() == Qt.MouseButton.LeftButton and self.__drag is not None:
            self.__drag.press(self, self.actionAt(position), event.globalPosition().toPoint())
        super().mousePressEvent(event)

    def __keep_from_opener(self, position: QPoint) -> None:
        """Keep the press that closes the menus from the button they were opened from, which would open them again.

        :param position: where the press is, in global coordinates.
        """
        menu = self
        while isinstance(parent := menu.parentWidget(), BookmarkEntriesMenu):
            menu = parent
        opener = menu.opener
        if opener is not None and opener.rect().contains(opener.mapFromGlobal(position)):
            menu.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay)

    @override
    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802  (Qt API name)
        if self.__drag is None or not self.__drag.travel(event):
            super().mouseMoveEvent(event)

    @override
    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802  (Qt API name)
        # a menu would trigger the entry on a right button's release too, and on the one that ends a drag
        if event.button() == Qt.MouseButton.RightButton:
            return
        if event.button() == Qt.MouseButton.LeftButton and self.__drag is not None and self.__drag.released():
            return
        super().mouseReleaseEvent(event)

    @override
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802  (Qt API name)
        BookmarkDrag.enter(event)

    @override
    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # noqa: N802  (Qt API name)
        if self.__drag is not None:
            self.__drag.over(self, event)

    @override
    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:  # noqa: N802  (Qt API name)
        if self.__drag is not None:
            self.__drag.left(self)
        event.accept()

    @override
    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802  (Qt API name)
        if self.__drag is not None:
            self.__drag.drop(self, event)

    @override
    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802  (Qt API name)
        if self.__drag is not None:
            self.__drag.menu_shown()
        super().showEvent(event)

    @override
    def hideEvent(self, event: QHideEvent) -> None:  # noqa: N802  (Qt API name)
        super().hideEvent(event)
        if self.__drag is not None:
            self.__drag.menu_hidden()

    @override
    def contextMenuEvent(self, event: QContextMenuEvent) -> None:  # noqa: N802  (Qt API name)
        action = self.actionAt(event.pos())
        if action is not None:
            self.context_requested.emit(action, event.globalPos())
        event.accept()

    @override
    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802  (Qt API name)
        super().paintEvent(event)
        if not self.__missing:
            return
        painter = QPainter(self)
        try:
            for action in self.__missing:
                option = QStyleOptionMenuItem()
                self.initStyleOption(option, action)
                option.rect = self.actionGeometry(action)
                palette = QPalette(option.palette)
                for role in PAINTED_ROLES:
                    palette.setColor(role, QColor(ERROR_COLOR))
                option.palette = palette
                # over an entry already drawn: its background is cleared, so no edge of the first drawing shows
                painter.fillRect(option.rect, self.palette().color(QPalette.ColorRole.Window))
                self.style().drawControl(QStyle.ControlElement.CE_MenuItem, option, painter, self)
        finally:
            painter.end()


class BookmarkEntries:  # pylint: disable=too-many-instance-attributes
    """The tree's items as the entries of a menu or a toolbar: a bookmark as an action which shows its record in the
    preview, a folder as an action with a :class:`BookmarkEntriesMenu` of its items, a separator as a separator. Each
    entry's data names its item (:class:`~rehuco_core.bookmarks.ItemRef`), which tells it from what else the host
    shows; the entries come last there.

    **A change of the tree replaces only the entries it is about** (:meth:`follow`), so a folder's menu that is open
    stays open while others change.

    :param host: the menu or toolbar.
    :param store: the bookmarks.
    :param records: what the open catalog holds of them.
    :param opener: finds the file of a bookmark.
    :param drag: drags the entries.
    :param added: told of each entry put in the host itself, not in a folder's menu.
    """

    def __init__(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        host: QWidget,
        store: BookmarksStore,
        records: BookmarkRecords,
        opener: BookmarkOpener,
        drag: BookmarkDrag,
        added: Callable[[QAction], object] | None = None,
    ) -> None:
        self.__host: Final = host
        self.__store: Final = store
        self.__records: Final = records
        self.__opener: Final = opener
        self.__drag: Final = drag
        self.__added: Final = added
        self.__icons: Final = SvgIconCache()
        self.__menus: Final[dict[str, BookmarkEntriesMenu]] = {}
        """Each folder's menu, by the folder's id. **Kept here, never asked of its action**: the wrapper
        ``QAction.menu()`` answers owns the menu (PySide 6.11), which is destroyed with it."""

    @property
    def top(self) -> tuple[QAction, ...]:
        """The entries of the top level, in the tree's order."""
        return tuple(self.__entries_of(self.__host))

    def menu_of(self, action: QAction) -> BookmarkEntriesMenu | None:
        """The menu of a folder's entry.

        :param action: the entry.
        :returns: its menu; ``None`` for an entry of anything else.
        """
        ref = action.data()
        return self.__menus.get(ref.key) if isinstance(ref, ItemRef) and ref.kind == ItemKind.FOLDER else None

    def rebuild(self) -> None:
        """Show the tree as it is now, every entry made anew."""
        self.clear()
        for row in range(len(self.__store.tree.root.children)):
            self.__put(self.__store.tree.root, row)

    def clear(self) -> None:
        """Take every entry out."""
        for action in self.__entries_of(self.__host):
            self.__take_out(self.__host, action)

    # region Following the tree

    def follow(self, change: TreeChange) -> None:
        """Show a step made to the tree, leaving every entry it is not about as it is.

        :param change: the step.
        """
        if change.kind == ChangeKind.EDIT:
            self.__rewrite(change)
            return
        if change.kind in (ChangeKind.REMOVE, ChangeKind.MOVE):
            host = self.__host_of(change.parent)
            self.__take_out(host, self.__entries_of(host)[change.row])
        if change.kind == ChangeKind.INSERT:
            self.__put(change.parent, change.row)
        elif change.kind == ChangeKind.MOVE and change.destination is not None:
            row = change.destination_row
            if change.destination is change.parent and row > change.row:
                # counted before the item left
                row -= 1
            self.__put(change.destination, row)
            self.__name_separators(change.destination)
        self.__name_separators(change.parent)

    def __host_of(self, folder: Folder) -> QWidget:
        """What shows a folder's items.

        :param folder: the folder.
        :returns: its menu, or the host for the top level.
        """
        return self.__host if folder.parent is None else self.__menus[folder.folder_id]

    @staticmethod
    def __entries_of(host: QWidget) -> list[QAction]:
        """The entries of a menu or a toolbar, in the tree's order.

        :param host: the menu or toolbar.
        :returns: them, without what else it shows.
        """
        return [action for action in host.actions() if isinstance(action.data(), ItemRef)]

    def __rewrite(self, change: TreeChange) -> None:
        """Write an item's name and path in its entry.

        :param change: the step that changed them.
        """
        # a separator has neither, and is never edited
        item = cast(Folder | Bookmark, change.parent.children[change.row])
        host = self.__host_of(change.parent)
        action = self.__entries_of(host)[change.row]
        # a folder's action takes its menu's title along
        action.setText(self.__text(item.name))
        action.setIconText(self.__text(item.name))
        if isinstance(item, Bookmark):
            self.__show_held(host, action, item)

    def __name_separators(self, folder: Folder) -> None:
        """Name a folder's separators again: each is known by its row, which a change beside it moves.

        :param folder: the folder.
        """
        for action, item in zip(self.__entries_of(self.__host_of(folder)), folder.children, strict=True):
            if isinstance(item, Separator):
                action.setData(ItemRef.of(item))

    def __take_out(self, host: QWidget, action: QAction) -> None:
        """Take an entry out, a folder's with its menu and those under it.

        :param host: the menu or toolbar it is in.
        :param action: the entry.
        """
        menu = self.menu_of(action)
        if isinstance(host, BookmarkEntriesMenu):
            host.forget_missing(action)
        host.removeAction(action)
        if menu is None:
            action.deleteLater()
            return
        menu.hide()
        self.__forget_menu(action)
        # a folder's action is its menu's own, and goes with it
        menu.deleteLater()

    def __forget_menu(self, action: QAction) -> None:
        """Forget the menu of a folder's entry and those under it. They are found by their entries and not among the
        menu's children, where one taken out a moment ago still is, its folder perhaps shown elsewhere by now.

        :param action: the entry; one of anything else has none.
        """
        menu = self.menu_of(action)
        if menu is not None:
            for entry in self.__entries_of(menu):
                self.__forget_menu(entry)
            del self.__menus[action.data().key]  # pylint: disable=unsupported-delete-operation

    def __put(self, folder: Folder, row: int) -> None:
        """Put an item's entry among those of its folder. A folder's menu passes what is right-clicked in it on to the
        menu it is in.

        :param folder: the item's folder.
        :param row: the item's row there.
        """
        host, item = self.__host_of(folder), folder.children[row]
        if isinstance(item, Folder):
            submenu = BookmarkEntriesMenu(self.__text(item.name), host)
            submenu.setIcon(self.__icons.icon(GLYPHS[ItemKind.FOLDER], host.palette().color(QPalette.ColorRole.Text)))
            submenu.take_drags(self.__drag)
            if isinstance(host, BookmarkEntriesMenu):
                submenu.context_requested.connect(host.context_requested)
            self.__menus[item.folder_id] = submenu  # pylint: disable=unsupported-assignment-operation
            action = submenu.menuAction()
        else:
            action = QAction(host)
            if isinstance(item, Bookmark):
                action.setText(self.__text(item.name))
                action.triggered.connect(partial(self.__preview, item.uid))
            else:
                action.setSeparator(True)
        # a toolbar's button reads this: made by Qt from the text it would lose any "..." in a name, and given here it
        # is not escaped by the button
        if isinstance(item, Folder | Bookmark):
            action.setIconText(self.__text(item.name))
        entries = self.__entries_of(host)
        action.setData(ItemRef.of(item))
        if row < len(entries):
            host.insertAction(entries[row], action)
        else:
            host.addAction(action)
        if isinstance(item, Bookmark):
            self.__show_held(host, action, item)
        if isinstance(item, Folder):
            for child_row in range(len(item.children)):
                self.__put(item, child_row)
        if host is self.__host and self.__added is not None:
            self.__added(action)

    # endregion

    def refresh_held(self) -> None:
        """Draw the entries as the records are held now. They stay as they are, under the pointer."""
        for shown in (self.__host, *self.__menus.values()):
            for action in self.__entries_of(shown):
                item = self.__store.tree.item(action.data())
                if isinstance(item, Bookmark):
                    self.__show_held(shown, action, item)
            shown.update()

    def is_missing(self, action: QAction) -> bool:
        """Whether an entry is a bookmark whose record the catalog does not hold.

        :param action: the entry.
        :returns: whether it is.
        """
        ref = action.data()
        return isinstance(ref, ItemRef) and ref.kind == ItemKind.BOOKMARK and not self.__records.holds(ref.key)

    def __show_held(self, host: QWidget, action: QAction, bookmark: Bookmark) -> None:
        """Draw a bookmark's entry as its record is held by the catalog or not: red, with its path as the tooltip,
        for one that is not.

        :param host: the menu or toolbar the entry is in.
        :param action: the entry.
        :param bookmark: the bookmark.
        """
        is_missing = self.is_missing(action)
        color = QColor(ERROR_COLOR) if is_missing else host.palette().color(QPalette.ColorRole.Text)
        action.setIcon(self.__icons.icon(GLYPHS[ItemKind.BOOKMARK], color))
        action.setToolTip(bookmark.native_path if is_missing else "")
        if isinstance(host, BookmarkEntriesMenu):
            host.forget_missing(action)
            if is_missing:
                host.add_missing(action)

    @staticmethod
    def __text(name: str) -> str:
        """A name as a menu entry, where ``&`` would mark a mnemonic.

        :param name: the name.
        :returns: the entry's text.
        """
        return name.replace("&", "&&")

    def __preview(self, uid: str, _checked: bool = False) -> None:
        """Show a bookmark's record in the preview.

        :param uid: the record's id.
        :param _checked: what the action's signal carries.
        """
        self.__opener.open(uid, preview=True)
