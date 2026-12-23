"""What the context menu and the keys of the Bookmarks dock do ([[plugins#bookmarks]], #781)."""

from collections.abc import Callable, Sequence
from typing import Final

from PySide6.QtCore import QModelIndex, QObject, QPersistentModelIndex, QPoint, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QAbstractItemView, QInputDialog, QMenu, QMessageBox

from ..commands import (
    BOOKMARKS_ADD_SEPARATOR,
    BOOKMARKS_CREATE_FOLDER,
    BOOKMARKS_DELETE,
    BOOKMARKS_OPEN,
    BOOKMARKS_RENAME,
    shared_command_registry,
)
from .bookmarks_store import BookmarksStore
from .bookmarks_tree import APPEND, Bookmark, Folder, Item, ItemRef, Separator
from .bookmarks_tree_model import NAME_COLUMN


class BookmarkCommands(QObject):  # pylint: disable=too-many-instance-attributes
    """The commands of one of the dock's views, on its selection: each view has actions of its own, since a key is
    armed by the focus of the one widget its action is on.

    A command on the last selected item goes by the view's current one. With nothing selected, a folder or a separator
    is made at the end of the folder shown.

    :param view: the view, which the actions are added to and the menu opens over.
    :param store: the bookmarks.
    :param item_at: the item a row of the view shows.
    :param shown_folder: the folder whose items the dock shows.
    """

    open_requested = Signal(str)
    """Emitted with the uid of each bookmark to open."""

    def __init__(
        self,
        view: QAbstractItemView,
        store: BookmarksStore,
        item_at: Callable[[QModelIndex | QPersistentModelIndex], Item | None],
        shown_folder: Callable[[], Folder],
    ) -> None:
        super().__init__(view)
        self.__view: Final = view
        self.__store: Final = store
        self.__item_at: Final = item_at
        self.__shown_folder: Final = shown_folder
        self.__open_action: Final = self.__add_action("&Open", BOOKMARKS_OPEN.id, self.__open)
        self.__rename_action: Final = self.__add_action("&Rename...", BOOKMARKS_RENAME.id, self.__rename)
        self.__delete_action: Final = self.__add_action("&Delete", BOOKMARKS_DELETE.id, self.__delete)
        self.__create_folder_action: Final = self.__add_action(
            "Create &Folder...", BOOKMARKS_CREATE_FOLDER.id, self.__create_folder
        )
        self.__add_separator_action: Final = self.__add_action(
            "Add &Separator", BOOKMARKS_ADD_SEPARATOR.id, self.__add_separator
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
        self.__open_action.setEnabled(bool(self.__bookmarks_of(items)))
        self.__rename_action.setEnabled(len(movable) == 1 and not isinstance(movable[0], Separator))
        self.__delete_action.setEnabled(bool(movable))

    # region dialogs

    def ask_folder_name(self) -> str | None:
        """Ask for a new folder's name; the one modal behind *Create Folder...*, so a test replaces it.

        :returns: the typed name, or ``None`` if the box was canceled.
        """
        name, accepted = QInputDialog.getText(self.__view, "Create Folder", "Name:")
        return name if accepted else None

    def confirm_delete(self, folders: Sequence[str]) -> bool:
        """Ask whether to delete folders with everything in them; the one modal behind *Delete*, so a test replaces it.

        :param folders: the names of those that are not empty.
        :returns: whether to go ahead.
        """
        question = (
            f'Delete the folder "{folders[0]}" and everything in it?'
            if len(folders) == 1
            else f"Delete {len(folders)} folders and everything in them?"
        )
        answer = QMessageBox.question(
            self.__view,
            "Delete Bookmarks",
            question,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    # endregion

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
            menu.addSeparator()
            menu.addActions([self.__create_folder_action, self.__add_separator_action])
            menu.exec(self.__view.viewport().mapToGlobal(position))
        finally:
            menu.deleteLater()

    @staticmethod
    def __bookmarks_of(items: Sequence[Item]) -> list[str]:
        """The bookmarks a selection opens: those in it, and those directly in its folders.

        :param items: the selection.
        :returns: their uids, each once.
        """
        candidates = [child for item in items for child in (item.children if isinstance(item, Folder) else [item])]
        return list(dict.fromkeys(item.uid for item in candidates if isinstance(item, Bookmark)))

    def __open(self) -> None:
        """Open what the selection holds."""
        for uid in self.__bookmarks_of(self.selected_items()):
            self.open_requested.emit(uid)

    def __rename(self) -> None:
        """Edit the selected item's name in place."""
        self.__view.edit(self.__view.selectionModel().selectedRows(NAME_COLUMN)[0])

    def __delete(self) -> None:
        """Delete the selection, after a question when that takes a folder with something in it."""
        items = [item for item in self.selected_items() if item.parent is not None]
        # named before the question, during which another change may be read
        refs = [ItemRef.of(item) for item in items]
        full = [item.name for item in items if isinstance(item, Folder) and item.children]
        if not full or self.confirm_delete(full):
            self.__store.delete(refs)

    def __create_folder(self) -> None:
        """Ask for a name and create a folder: in the selected folder, or after the selected bookmark or separator."""
        item = self.__target()
        folder, row = (item, APPEND) if isinstance(item, Folder) else self.__after(item)
        folder_id = folder.folder_id
        name = self.ask_folder_name()
        if name is not None and (name := name.strip()):
            self.__store.create_folder(name, folder_id, row)

    def __add_separator(self) -> None:
        """Add a separator after the selected item."""
        folder, row = self.__after(self.__target())
        self.__store.add_separator(folder.folder_id, row)

    def __target(self) -> Item | None:
        """The item a new one is made by.

        :returns: the view's current item if it is selected; ``None`` for none.
        """
        current = self.__view.currentIndex()
        return self.__item_at(current) if self.__view.selectionModel().isSelected(current) else None

    def __after(self, item: Item | None) -> tuple[Folder, int]:
        """The place after an item.

        :param item: the item; ``None`` for the end of the folder shown.
        :returns: the folder, and the row in it.
        """
        if item is None:
            return self.__shown_folder(), APPEND
        # the tree's own root is after nothing: its end is the nearest there is
        return (item.parent, item.row + 1) if item.parent is not None else (self.__shown_folder(), APPEND)

    # endregion
