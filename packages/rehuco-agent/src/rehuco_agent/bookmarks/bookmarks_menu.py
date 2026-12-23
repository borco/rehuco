"""The **Bookmarks** menu: its commands, then the open catalog's tree ([[plugins#bookmarks]], #782)."""

from functools import partial
from pathlib import Path
from typing import Final, cast, override

import PySide6QtAds as QtAds
from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QAction, QColor, QContextMenuEvent, QMouseEvent, QPainter, QPaintEvent, QPalette
from PySide6.QtWidgets import QFileDialog, QMenu, QStyle, QStyleOptionMenuItem, QWidget

from ..fields.colors import ERROR_COLOR
from ..svg_icon_cache import SvgIconCache
from .bookmark_name_delegate import GLYPHS
from .bookmark_opener import BookmarkOpener
from .bookmark_operations import BookmarkOperations
from .bookmark_records import BookmarkRecords
from .bookmarks_store import BookmarksStore
from .bookmarks_tree import Bookmark, Folder, ItemKind, ItemRef, Separator

FILE_FILTER: Final = "Bookmarks (*.json);;All files (*)"

PAINTED_ROLES: Final = (
    QPalette.ColorRole.Text,
    QPalette.ColorRole.WindowText,
    QPalette.ColorRole.ButtonText,
    QPalette.ColorRole.HighlightedText,
)
"""The roles a style may draw a menu entry's text in."""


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

    def forget_missing(self) -> None:
        """Draw every entry as the style does."""
        self.__missing.clear()

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802  (Qt API name)
        # a right press on the menu is the context menu's; one outside it closes the menu, as any press does
        if event.button() != Qt.MouseButton.RightButton or not self.rect().contains(event.position().toPoint()):
            super().mousePressEvent(event)

    @override
    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802  (Qt API name)
        # a menu would trigger the entry on a right button's release too
        if event.button() != Qt.MouseButton.RightButton:
            super().mouseReleaseEvent(event)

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


class BookmarksMenu(BookmarkEntriesMenu):  # pylint: disable=too-many-instance-attributes
    """**Bookmark This Rehu**, **Toggle Bookmarks Dock**, **Import** and **Export**, then the tree, a folder as a
    submenu and a separator as a separator, built anew each time the menu opens. With no catalog open there are the
    commands alone, disabled.

    A click on a bookmark asks for its record in the preview. A right-click on an entry of the tree opens the dock's
    context menu on it, over the open menu; choosing a command closes the Bookmarks menu before it runs.

    :param store: the bookmarks.
    :param records: what the open catalog holds of them.
    :param opener: finds the file of a bookmark.
    :param bookmark_action: **Bookmark This Rehu**, enabled by its owner.
    :param dock: the Bookmarks dock.
    :param parent: optional Qt parent.
    """

    failed = Signal(str)
    """Emitted with why an import or an export did nothing."""

    def __init__(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        store: BookmarksStore,
        records: BookmarkRecords,
        opener: BookmarkOpener,
        bookmark_action: QAction,
        dock: QtAds.CDockWidget,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__("Book&marks", parent)
        self.__store: Final = store
        self.__records: Final = records
        self.__opener: Final = opener
        self.__dock: Final = dock
        self.__icons: Final = SvgIconCache()
        self.__operations: Final = BookmarkOperations(store, parent or self, lambda: store.tree.root, self)
        self.__operations.open_requested.connect(opener.open)
        self.context_requested.connect(self.__on_context_requested)
        self.__entries: Final[list[QAction | QMenu]] = []
        """What the last build added for the tree: actions of this menu, and the submenus."""

        self.__toggle_action: Final = QAction("&Toggle Bookmarks Dock", self)
        self.__toggle_action.setCheckable(True)
        self.__toggle_action.triggered.connect(self.__on_toggle)
        self.__import_action: Final = QAction("&Import Bookmarks...", self)
        self.__import_action.triggered.connect(lambda _checked=False: self.__import())
        self.__export_action: Final = QAction("&Export Bookmarks...", self)
        self.__export_action.triggered.connect(lambda _checked=False: self.__export())
        self.addActions([bookmark_action, self.__toggle_action, self.__import_action, self.__export_action])
        self.aboutToShow.connect(self.rebuild)
        records.changed.connect(self.__on_records_changed)
        self.rebuild()

    def __on_toggle(self, checked: bool) -> None:
        """Open or close the Bookmarks dock.

        :param checked: whether it is to be open.
        """
        self.__dock.toggleView(checked)

    def rebuild(self) -> None:
        """Show the commands as they stand and the tree as it is now. **Bookmark This Rehu** is enabled by its owner,
        which knows the focused document."""
        is_open = self.__store.catalog_id is not None
        for action in (self.__toggle_action, self.__import_action, self.__export_action):
            action.setEnabled(is_open)
        self.__toggle_action.setChecked(not self.__dock.isClosed())
        self.__clear_entries()
        if not is_open or not self.__store.tree.root.children:
            return
        self.__entries.append(self.addSeparator())
        self.__fill(self, self.__store.tree.root)

    def __clear_entries(self) -> None:
        """Take out what the last build added."""
        self.forget_missing()
        for entry in self.__entries:
            if isinstance(entry, QAction):
                self.removeAction(entry)
            else:
                self.removeAction(entry.menuAction())
            entry.deleteLater()
        self.__entries.clear()

    def __fill(self, menu: BookmarkEntriesMenu, folder: Folder) -> None:
        """Add a folder's items to a menu.

        :param menu: the menu.
        :param folder: the folder.
        """
        text_color = self.palette().color(QPalette.ColorRole.Text)
        for item in folder.children:
            if isinstance(item, Separator):
                separator = menu.addSeparator()
                separator.setData(ItemRef.of(item))
                if menu is self:
                    self.__entries.append(separator)
            elif isinstance(item, Folder):
                submenu = BookmarkEntriesMenu(self.__text(item.name), menu)
                submenu.setIcon(self.__icons.icon(GLYPHS[ItemKind.FOLDER], text_color))
                submenu.menuAction().setData(ItemRef.of(item))
                submenu.context_requested.connect(self.__on_context_requested)
                menu.addMenu(submenu)
                if menu is self:
                    self.__entries.append(submenu)
                self.__fill(submenu, item)
            else:
                # the third kind of item there is
                bookmark = cast(Bookmark, item)
                action = menu.addAction(self.__text(bookmark.name))
                action.setData(ItemRef.of(item))
                action.triggered.connect(partial(self.__preview, bookmark.uid))
                self.__show_held(menu, action, bookmark)
                if menu is self:
                    self.__entries.append(action)

    def __show_held(self, menu: BookmarkEntriesMenu, action: QAction, bookmark: Bookmark) -> None:
        """Draw a bookmark's entry as its record is held by the catalog or not: red, with its path as the tooltip,
        for one that is not.

        :param menu: the menu the entry is in.
        :param action: the entry.
        :param bookmark: the bookmark.
        """
        is_missing = not self.__records.holds(bookmark.uid)
        color = QColor(ERROR_COLOR) if is_missing else self.palette().color(QPalette.ColorRole.Text)
        action.setIcon(self.__icons.icon(GLYPHS[ItemKind.BOOKMARK], color))
        action.setToolTip(bookmark.native_path if is_missing else "")
        if is_missing:
            menu.add_missing(action)

    def __on_records_changed(self) -> None:
        """Draw the open menu's entries anew: what the catalog holds is read in the background, and may be known only
        after the menu opened. The entries stay as they are, under the pointer."""
        if not self.isVisible():
            return
        for menu in (self, *self.findChildren(BookmarkEntriesMenu)):
            menu.forget_missing()
            for action in menu.actions():
                ref = action.data()
                item = self.__store.tree.item(ref) if isinstance(ref, ItemRef) else None
                if isinstance(item, Bookmark):
                    self.__show_held(menu, action, item)
            menu.update()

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

    # region the context menu

    def __on_context_requested(self, action: QAction, position: QPoint) -> None:
        """Open the context menu on an entry of the tree, and run what is chosen.

        :param action: the entry right-clicked; a command of the menu gets none.
        :param position: where, in global coordinates.
        """
        ref = action.data()
        item = self.__store.tree.item(ref) if isinstance(ref, ItemRef) else None
        if item is None:
            return
        menu = QMenu(self)
        try:
            open_action = menu.addAction("&Open")
            open_action.setEnabled(bool(self.__operations.bookmarks_of([item])))
            rename_action = menu.addAction("&Rename...")
            rename_action.setEnabled(not isinstance(item, Separator))
            delete_action = menu.addAction("&Delete")
            menu.addSeparator()
            create_folder_action = menu.addAction("Create &Folder...")
            add_separator_action = menu.addAction("Add &Separator")
            runs = {
                open_action: partial(self.__operations.open_items, [item]),
                rename_action: partial(self.__operations.rename_item, item),
                delete_action: partial(self.__operations.delete_items, [item]),
                create_folder_action: partial(self.__operations.create_folder_by, item),
                add_separator_action: partial(self.__operations.add_separator_after, item),
            }
            chosen = self.exec_context_menu(menu, position)
            run = runs.get(chosen) if chosen is not None else None
        finally:
            menu.deleteLater()
        if run is not None:
            self.close()
            run()

    def exec_context_menu(self, menu: QMenu, position: QPoint) -> QAction | None:
        """Show the context menu and wait; the one place it blocks, so a test replaces it.

        :param menu: the menu.
        :param position: where, in global coordinates.
        :returns: the entry chosen, or ``None``.
        """
        return menu.exec(position)

    # endregion

    # region import and export

    def ask_import_path(self) -> str:
        """Ask for the file to import; the one modal behind *Import Bookmarks...*, so a test replaces it.

        :returns: its path; empty if the dialog was canceled.
        """
        path, _filter = QFileDialog.getOpenFileName(self.parentWidget(), "Import Bookmarks", "", FILE_FILTER)
        return path

    def ask_export_path(self) -> str:
        """Ask for the file to export to; the one modal behind *Export Bookmarks...*, so a test replaces it.

        :returns: its path; empty if the dialog was canceled.
        """
        path, _filter = QFileDialog.getSaveFileName(
            self.parentWidget(), "Export Bookmarks", "bookmarks.json", FILE_FILTER
        )
        return path

    def __import(self) -> None:
        """Append a chosen file's bookmarks to the tree."""
        path = self.ask_import_path()
        if path and (problem := self.__store.import_from(Path(path))):
            self.failed.emit(f"Failed to import the bookmarks. {problem}")

    def __export(self) -> None:
        """Write the tree to a chosen file."""
        path = self.ask_export_path()
        if path and (problem := self.__store.export_to(Path(path))):
            self.failed.emit(f"Failed to export the bookmarks. {problem}")

    # endregion
