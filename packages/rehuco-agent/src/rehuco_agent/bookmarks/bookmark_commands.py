"""What the context menu and the keys of the Bookmarks dock do ([[plugins#bookmarks]], #781)."""

from collections.abc import Callable
from typing import Final

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, QPoint
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QAbstractItemView, QMenu
from rehuco_core.bookmarks import Folder, Item, Separator

from ..commands import (
    BOOKMARKS_ADD_SEPARATOR,
    BOOKMARKS_CREATE_FOLDER,
    BOOKMARKS_DELETE,
    BOOKMARKS_OPEN,
    BOOKMARKS_RENAME,
    shared_command_registry,
)
from .bookmark_operations import BookmarkOperations
from .bookmarks_store import BookmarksStore
from .bookmarks_tree_model import NAME_COLUMN


class BookmarkCommands(BookmarkOperations):
    """The commands of one of the dock's views, on its selection: each view has actions of its own, since a key is
    armed by the focus of the one widget its action is on.

    A command on the last selected item goes by the view's current one. With nothing selected, a folder or a separator
    is made at the end of the folder shown.

    :param view: the view, which the actions are added to and the menu opens over.
    :param store: the bookmarks.
    :param item_at: the item a row of the view shows.
    :param shown_folder: the folder whose items the dock shows.
    :param is_adding: whether the view offers to add a folder or a separator, which a list of what a search found has no
        place for.
    """

    def __init__(
        self,
        view: QAbstractItemView,
        store: BookmarksStore,
        item_at: Callable[[QModelIndex | QPersistentModelIndex], Item | None],
        shown_folder: Callable[[], Folder],
        *,
        is_adding: bool = True,
    ) -> None:
        super().__init__(store, view, shown_folder, view)
        self.__view: Final = view
        self.__item_at: Final = item_at
        self.__open_action: Final = self.__add_action("&Open", BOOKMARKS_OPEN.id, self.__open)
        self.__rename_action: Final = self.__add_action("&Rename...", BOOKMARKS_RENAME.id, self.__rename)
        self.__delete_action: Final = self.__add_action("&Delete", BOOKMARKS_DELETE.id, self.__delete)
        self.__adding_actions: Final = (
            [
                self.__add_action("Create &Folder...", BOOKMARKS_CREATE_FOLDER.id, self.__create_folder),
                self.__add_action("Add &Separator", BOOKMARKS_ADD_SEPARATOR.id, self.__add_separator),
            ]
            if is_adding
            else []
        )
        view.selectionModel().selectionChanged.connect(self.refresh)
        view.customContextMenuRequested.connect(self.__on_context_menu)
        self.refresh()

    def selected_items(self) -> list[Item]:
        """What is selected.

        :returns: the items, in the order they were selected.
        """
        rows = self.__view.selectionModel().selectedRows(NAME_COLUMN)
        return [item for index in rows if (item := self.__item_at(index)) is not None]

    def refresh(self, *_selection: object) -> None:
        """Enable what the selection allows.

        :param _selection: what the view's signal carried.
        """
        items = self.selected_items()
        movable = [item for item in items if item.parent is not None]
        self.__open_action.setEnabled(bool(self.bookmarks_of(items)))
        self.__rename_action.setEnabled(len(movable) == 1 and not isinstance(movable[0], Separator))
        self.__delete_action.setEnabled(bool(movable))

    # region commands

    def __add_action(self, text: str, command_id: str, run: Callable[[], None]) -> QAction:
        """Make a command's action and arm it on the view.

        :param text: what the menu reads.
        :param command_id: the command.
        :param run: what it does.
        :returns: the action.
        """
        action = QAction(text, self)
        shared_command_registry().bind(action, command_id)
        action.triggered.connect(lambda _checked=False: run())
        self.__view.addAction(action)
        return action

    def __on_context_menu(self, position: QPoint) -> None:
        """Open the menu on the row under the mouse, which the click selected, or on no row.

        :param position: where, in the view's coordinates.
        """
        if not self.__view.indexAt(position).isValid():
            self.__view.selectionModel().clearSelection()
        menu = QMenu(self.__view)
        try:
            menu.addActions([self.__open_action, self.__rename_action, self.__delete_action])
            if self.__adding_actions:
                menu.addSeparator()
                menu.addActions(self.__adding_actions)
            menu.exec(self.__view.viewport().mapToGlobal(position))
        finally:
            menu.deleteLater()

    def __open(self) -> None:
        """Open what the selection holds."""
        self.open_items(self.selected_items())

    def __rename(self) -> None:
        """Edit the selected item's name in place."""
        self.__view.edit(self.__view.selectionModel().selectedRows(NAME_COLUMN)[0])

    def __delete(self) -> None:
        """Delete the selection."""
        self.delete_items(self.selected_items())

    def __create_folder(self) -> None:
        """Create a folder by the selected item."""
        self.create_folder_by(self.__target())

    def __add_separator(self) -> None:
        """Add a separator after the selected item."""
        self.add_separator_after(self.__target())

    def __target(self) -> Item | None:
        """The item a new one is made by.

        :returns: the view's current item if it is selected; ``None`` for none.
        """
        current = self.__view.currentIndex()
        return self.__item_at(current) if self.__view.selectionModel().isSelected(current) else None

    # endregion
