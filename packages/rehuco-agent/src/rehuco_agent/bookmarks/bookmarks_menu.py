"""The **Bookmarks** menu: its commands, then the open catalog's tree ([[plugins#bookmarks]], #782)."""

from pathlib import Path
from typing import Final

import PySide6QtAds as QtAds
from PySide6.QtCore import QPoint, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QFileDialog, QMenu, QWidget
from rehuco_core.bookmarks import ItemRef, TreeChange

from .bookmark_drag import BookmarkDrag
from .bookmark_entries import BookmarkEntries, BookmarkEntriesMenu
from .bookmark_opener import BookmarkOpener
from .bookmark_operations import BookmarkOperations
from .bookmark_records import BookmarkRecords
from .bookmarks_store import BookmarksStore

FILE_FILTER: Final = "Bookmarks (*.json);;All files (*)"


class BookmarksMenu(BookmarkEntriesMenu):  # pylint: disable=too-many-instance-attributes
    """**Bookmark This Rehu**, **Toggle Bookmarks Dock**, **Import** and **Export**, then the tree, a folder as a
    submenu and a separator as a separator, built anew each time the menu opens. With no catalog open there are the
    commands alone, disabled. An open menu follows the tree, and its entries are dragged to other places in it
    (:class:`~.bookmark_drag.BookmarkDrag`).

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
        self.__dock: Final = dock
        drag = BookmarkDrag(store, self)
        self.take_drags(drag)
        self.__entries: Final = BookmarkEntries(self, store, records, opener, drag)
        self.__operations: Final = BookmarkOperations(store, parent or self, lambda: store.tree.root, self)
        self.__operations.open_requested.connect(opener.open)
        self.context_requested.connect(self.__on_context_requested)

        self.__toggle_action: Final = QAction("&Toggle Bookmarks Dock", self)
        self.__toggle_action.setCheckable(True)
        self.__toggle_action.triggered.connect(self.__on_toggle)
        self.__import_action: Final = QAction("&Import Bookmarks...", self)
        self.__import_action.triggered.connect(lambda _checked=False: self.__import())
        self.__export_action: Final = QAction("&Export Bookmarks...", self)
        self.__export_action.triggered.connect(lambda _checked=False: self.__export())
        self.addActions([bookmark_action, self.__toggle_action, self.__import_action, self.__export_action])
        self.aboutToShow.connect(self.rebuild)
        # the commands above, the tree below
        self.__tree_separator: Final = QAction(self)
        self.__tree_separator.setSeparator(True)
        records.changed.connect(self.__on_records_changed)
        store.step_done.connect(self.__on_step_done)
        store.tree_reset.connect(self.__on_tree_reset)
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
        self.__entries.rebuild()
        self.__show_tree_separator()

    def __show_tree_separator(self) -> None:
        """Part the commands from the tree, if it holds anything."""
        top = self.__entries.top
        if top:
            self.insertAction(top[0], self.__tree_separator)
        else:
            self.removeAction(self.__tree_separator)

    def __on_step_done(self, change: TreeChange) -> None:
        """Follow a change of the tree while the menu is open; a closed one is built when it opens.

        :param change: the step made.
        """
        if self.isVisible():
            self.__entries.follow(change)
            self.__show_tree_separator()

    def __on_tree_reset(self) -> None:
        """Show another tree in the open menu."""
        if self.isVisible():
            self.rebuild()

    def __on_records_changed(self) -> None:
        """Draw the open menu's entries anew: what the catalog holds is read in the background, and may be known only
        after the menu opened."""
        if self.isVisible():
            self.__entries.refresh_held()

    # region the context menu

    def __on_context_requested(self, action: QAction, position: QPoint) -> None:
        """Open the context menu on an entry of the tree, and run what is chosen.

        :param action: the entry right-clicked; a command of the menu gets none.
        :param position: where, in global coordinates.
        """
        ref = action.data()
        item = self.__store.tree.item(ref) if isinstance(ref, ItemRef) else None
        if item is not None:
            self.__operations.run_context_menu(
                item, QMenu(self), lambda menu: self.exec_context_menu(menu, position), self.close
            )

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
