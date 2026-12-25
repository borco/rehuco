"""What can be done to the items of a bookmarks tree, wherever they are picked ([[plugins#bookmarks]], #781, #782)."""

from collections.abc import Callable, Sequence
from functools import partial
from typing import Final

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QInputDialog, QMenu, QMessageBox, QWidget
from rehuco_core.bookmarks import APPEND, Bookmark, Folder, Item, ItemRef, Separator

from .bookmarks_store import BookmarksStore


class BookmarkOperations(QObject):
    """The commands of the context menu on items already picked, and the questions they ask.

    :param store: the bookmarks.
    :param dialog_parent: what the questions open over.
    :param shown_folder: where a new item goes when none is picked.
    :param parent: optional Qt parent.
    """

    open_requested = Signal(str)
    """Emitted with the uid of each bookmark to open."""

    def __init__(
        self,
        store: BookmarksStore,
        dialog_parent: QWidget,
        shown_folder: Callable[[], Folder],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.__store: Final = store
        self.__dialog_parent: Final = dialog_parent
        self.__shown_folder: Final = shown_folder

    # region dialogs

    def ask_folder_name(self) -> str | None:
        """Ask for a new folder's name; the one modal behind *Create Folder...*, so a test replaces it.

        :returns: the typed name, or ``None`` if the box was canceled.
        """
        name, accepted = QInputDialog.getText(self.__dialog_parent, "Create Folder", "Name:")
        return name if accepted else None

    def ask_new_name(self, name: str) -> str | None:
        """Ask for an item's new name, where it cannot be edited in place; the one modal behind such a *Rename...*, so
        a test replaces it.

        :param name: its name now.
        :returns: the typed name, or ``None`` if the box was canceled.
        """
        typed, accepted = QInputDialog.getText(self.__dialog_parent, "Rename", "Name:", text=name)
        return typed if accepted else None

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
            self.__dialog_parent,
            "Delete Bookmarks",
            question,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    # endregion

    # region the context menu of one item

    def run_context_menu(
        self,
        item: Item | None,
        menu: QMenu,
        execute: Callable[[QMenu], QAction | None],
        before_run: Callable[[], object],
    ) -> None:
        """Fill the context menu of one item, or of the space beside the items, show it, and run what is chosen.

        :param item: the item right-clicked; ``None`` for none, which offers only what adds to the folder shown.
        :param menu: an empty menu, which is deleted here.
        :param execute: shows the menu and waits, answering the entry chosen or ``None``.
        :param before_run: closes the menus the item was picked from, before a chosen command runs.
        """
        try:
            runs: dict[QAction, Callable[[], None]] = {}
            if item is not None:
                open_action = menu.addAction("&Open")
                open_action.setEnabled(bool(self.bookmarks_of([item])))
                runs[open_action] = partial(self.open_items, [item])
                rename_action = menu.addAction("&Rename...")
                rename_action.setEnabled(not isinstance(item, Separator))
                runs[rename_action] = partial(self.rename_item, item)
                runs[menu.addAction("&Delete")] = partial(self.delete_items, [item])
                menu.addSeparator()
            runs[menu.addAction("Create &Folder...")] = partial(self.create_folder_by, item)
            runs[menu.addAction("Add &Separator")] = partial(self.add_separator_after, item)
            chosen = execute(menu)
            run = runs.get(chosen) if chosen is not None else None
        finally:
            menu.deleteLater()
        if run is not None:
            before_run()
            run()

    # endregion

    # region commands

    @staticmethod
    def bookmarks_of(items: Sequence[Item]) -> list[str]:
        """The bookmarks a selection opens: those in it, and those directly in its folders.

        :param items: the selection.
        :returns: their uids, each once.
        """
        candidates = [child for item in items for child in (item.children if isinstance(item, Folder) else [item])]
        return list(dict.fromkeys(item.uid for item in candidates if isinstance(item, Bookmark)))

    def open_items(self, items: Sequence[Item]) -> None:
        """Open what a selection holds.

        :param items: the selection.
        """
        for uid in self.bookmarks_of(items):
            self.open_requested.emit(uid)

    def rename_item(self, item: Item) -> None:
        """Ask for a folder's or a bookmark's name, and give it that.

        :param item: the item.
        """
        if not isinstance(item, Folder | Bookmark):
            return
        # named before the question, during which another change may be read
        ref = ItemRef.of(item)
        name = self.ask_new_name(item.name)
        if name is not None and name.strip():
            self.__store.rename(ref, name)

    def delete_items(self, items: Sequence[Item]) -> None:
        """Delete items, after a question when that takes a folder with something in it.

        :param items: the items; the tree's own root is left.
        """
        deleted = [item for item in items if item.parent is not None]
        # named before the question, during which another change may be read
        refs = [ItemRef.of(item) for item in deleted]
        full = [item.name for item in deleted if isinstance(item, Folder) and item.children]
        if not full or self.confirm_delete(full):
            self.__store.delete(refs)

    def create_folder_by(self, item: Item | None) -> None:
        """Ask for a name and create a folder: in a folder, or after a bookmark or separator.

        :param item: the item; ``None`` for the end of the folder shown.
        """
        folder, row = (item, APPEND) if isinstance(item, Folder) else self.__after(item)
        folder_id = folder.folder_id
        name = self.ask_folder_name()
        if name is not None and (name := name.strip()):
            self.__store.create_folder(name, folder_id, row)

    def add_separator_after(self, item: Item | None) -> None:
        """Add a separator after an item.

        :param item: the item; ``None`` for the end of the folder shown.
        """
        folder, row = self.__after(item)
        self.__store.add_separator(folder.folder_id, row)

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
