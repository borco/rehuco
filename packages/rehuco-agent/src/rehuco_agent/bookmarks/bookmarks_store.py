"""The open catalog's bookmarks and the file they are kept in ([[plugins#bookmarks]],
[[appendices.settings-pages#bookmarks-file]], #780)."""

import logging
from collections.abc import Callable, Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any, Final
from uuid import UUID, uuid4

from PySide6.QtCore import QObject, Signal
from rehuco_core import RehucoFile

from ..settings import state_file
from ..settings.catalog_state_store import CATALOG_STATE_FOLDER
from ..settings.persistent_settings import config_folder
from ..settings.root_catalog_settings import RootCatalogSettings, shared_root_catalog_settings
from .bookmarks_tree import APPEND, TOP_LEVEL, Bookmark, BookmarksTree, Folder, Item, ItemRef, Separator, TreeChange

LOG: Final = logging.getLogger(__name__)

BOOKMARKS_VERSION: Final = 1
"""Schema version of the file."""

NO_CATALOG_PROBLEM: Final = "No catalog is open."


def default_bookmarks_path(rehuco_id: UUID) -> Path:
    """Where a catalog's bookmarks are unless its **Bookmarks file** says otherwise: beside its state file.

    :param rehuco_id: the catalog's id.
    :returns: the file's path, whether or not it exists.
    """
    return config_folder() / CATALOG_STATE_FOLDER / f"{rehuco_id}.bookmarks.json"


def bookmarks_path(rehuco_id: UUID, settings: RootCatalogSettings) -> Path:
    """Where a catalog's bookmarks are on this machine.

    :param rehuco_id: the catalog's id.
    :param settings: what holds its **Bookmarks file**.
    :returns: the file's path, whether or not it exists.
    """
    chosen = settings.bookmarks_file(rehuco_id)
    return Path(chosen) if chosen else default_bookmarks_path(rehuco_id)


def read_bookmarks(path: Path) -> dict[str, Any] | None:
    """Read a file of bookmarks. One that is there and cannot be read is remembered in
    :data:`~rehuco_agent.settings.state_file.UNREAD`, so the next write to it keeps it as ``.bak``; a read that works
    forgets that an earlier one did not.

    :param path: the file.
    :returns: its values, or ``None`` when there is none that can be read.
    """
    state_file.UNREAD.discard(path)
    values = state_file.read_state_file(path, BOOKMARKS_VERSION)
    if values is not None and not isinstance(values.get("items"), list):
        LOG.warning("The file %s holds no bookmarks; it is ignored.", path)
        state_file.UNREAD.add(path)
        return None
    return values


def copy_bookmarks(source: UUID, target: UUID) -> None:
    """Give a copied catalog its original's bookmarks, in its own default file, as it is given the original's browsers
    (#730). The two are apart from then on.

    :param source: the original's id.
    :param target: the copy's new id.
    """
    values = read_bookmarks(bookmarks_path(source, shared_root_catalog_settings()))
    if values is not None:
        tree = BookmarksTree.from_values(values)
        state_file.write_state_file(default_bookmarks_path(target), BOOKMARKS_VERSION, tree.to_values())


class BookmarksStore(QObject):
    """The open catalog's bookmarks tree, kept in the catalog's own file.

    **Every change is read, applied and written at once**: the file is read again first, since another machine may
    share it, the change is made on a copy of what it holds and written, and only then on :attr:`tree`. So a change
    that cannot be written is not made, and what is shown is what is on disk. An item is named by an
    :class:`~.bookmarks_tree.ItemRef`, which finds it again in the tree just read.

    With no catalog open the tree is empty and every change is refused.

    :param settings: where each catalog's **Bookmarks file** is chosen; the store moves to another file as it changes.
    :param parent: optional Qt parent.
    """

    changed = Signal()
    """Emitted once after each change to what the tree holds, whoever made it: another catalog, another file, a read
    that found it changed, or one of the changes here."""

    catalog_changed = Signal()
    """Emitted when a catalog was opened or closed, after its tree was read."""

    tree_resetting = Signal()
    """Emitted before :attr:`tree` is replaced by another."""

    tree_reset = Signal()
    """Emitted once it was."""

    step_starting = Signal(object)
    """Emitted with each :class:`~.bookmarks_tree.TreeChange` about to be made to :attr:`tree`."""

    step_done = Signal(object)
    """Emitted with each :class:`~.bookmarks_tree.TreeChange` made."""

    def __init__(self, settings: RootCatalogSettings, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.__settings: Final = settings
        self.__catalog_id: UUID | None = None
        self.__path: Path | None = None
        self.__tree = BookmarksTree(self)
        settings.bookmarks_files_changed.connect(self.__on_bookmarks_files_changed)

    # region The catalog and its file

    @property
    def catalog_id(self) -> UUID | None:
        """The open catalog's id; ``None`` with none open."""
        return self.__catalog_id

    @property
    def tree(self) -> BookmarksTree:
        """The tree, to be read only: a change made on it directly reaches no file."""
        return self.__tree

    def open_catalog(self, file: RehucoFile) -> None:
        """Show a catalog's bookmarks.

        :param file: the catalog just opened.
        """
        self.__catalog_id = file.rehuco_id
        self.__switch(bookmarks_path(file.rehuco_id, self.__settings))
        self.catalog_changed.emit()

    def close_catalog(self) -> None:
        """Show no bookmarks: the catalog was let go."""
        self.__catalog_id = None
        self.__switch(None)
        self.catalog_changed.emit()

    def reload(self) -> None:
        """Read the file again. One that cannot be read now, or whose folder is not there -- a share that is off --
        leaves the tree as it was last read."""
        path = self.__path
        if path is None:
            return
        values = read_bookmarks(path)
        if values is None and (path in state_file.UNREAD or not path.parent.is_dir()):
            return
        self.__show(BookmarksTree.from_values(values or {}, self))

    def __on_bookmarks_files_changed(self, _files: object) -> None:
        """Move to the file the open catalog's setting names now."""
        if self.__catalog_id is None:
            return
        path = bookmarks_path(self.__catalog_id, self.__settings)
        if path != self.__path:
            self.__switch(path)

    def __switch(self, path: Path | None) -> None:
        """Show what another file holds, nothing when it cannot be read.

        :param path: the file; ``None`` for none.
        """
        self.__path = path
        values = read_bookmarks(path) if path is not None else None
        self.__show(BookmarksTree.from_values(values or {}, self))

    def __show(self, tree: BookmarksTree) -> None:
        """Replace the tree, unless it holds what is shown already.

        :param tree: the tree just read.
        """
        if tree.to_values()["items"] == self.__tree.to_values()["items"]:
            self.__tree.last_folder = tree.last_folder
            return
        self.tree_resetting.emit()
        self.__tree = tree
        self.tree_reset.emit()
        self.changed.emit()

    def change_starting(self, change: TreeChange) -> None:
        """Pass on that a step is about to be made to the tree.

        :param change: the step.
        """
        self.step_starting.emit(change)

    def change_done(self, change: TreeChange) -> None:
        """Pass on that a step was made to the tree.

        :param change: the step.
        """
        self.step_done.emit(change)

    # endregion

    # region Reading

    def find(self, uid: str) -> Bookmark | None:
        """The bookmark of a record.

        :param uid: the record's id.
        :returns: it, or ``None``.
        """
        return self.__tree.find(uid)

    def folders(self) -> tuple[tuple[str, tuple[str, ...]], ...]:
        """Every folder below the top level, in the tree's order.

        :returns: each one's id, and the names from the top level down to it.
        """
        return self.__tree.folders()

    def uids(self) -> frozenset[str]:
        """The records bookmarked.

        :returns: their ids.
        """
        return self.__tree.uids()

    # endregion

    # region Changing

    def add(self, uid: str, name: str, path: Path) -> bool:
        """Bookmark a record, at the end of the last used folder.

        :param uid: the record's id.
        :param name: what the bookmark reads.
        :param path: the record's file.
        :returns: whether it was added; not when the record is in the tree already or has no id, as a legacy ``.tc``
            has none.
        """

        def edit(tree: BookmarksTree) -> bool:
            if not uid or tree.find(uid) is not None:
                return False
            tree.insert(Bookmark(uid=uid, name=name, path=path.as_posix()), tree.folder(tree.last_folder) or tree.root)
            return True

        return self.__change(edit)

    def create_folder(self, name: str, parent_id: str = TOP_LEVEL, row: int = APPEND) -> str | None:
        """Make a folder, which becomes the last used one.

        :param name: what it reads.
        :param parent_id: the folder it goes in.
        :param row: the row it takes there; the end by default.
        :returns: its id; ``None`` when it was not made.
        """
        folder_id = str(uuid4())

        def edit(tree: BookmarksTree) -> bool:
            if not self.__insert(tree, Folder(folder_id=folder_id, name=name), parent_id, row):
                return False
            tree.last_folder = folder_id
            return True

        return folder_id if self.__change(edit) else None

    def add_separator(self, parent_id: str = TOP_LEVEL, row: int = APPEND) -> bool:
        """Put a separator in a folder.

        :param parent_id: the folder.
        :param row: the row it takes there; the end by default.
        :returns: whether it was put there.
        """
        return self.__change(lambda tree: self.__insert(tree, Separator(), parent_id, row))

    def rename(self, ref: ItemRef, name: str) -> bool:
        """Give a folder or a bookmark another name.

        :param ref: the item.
        :param name: the name.
        :returns: whether it changed.
        """

        def edit(tree: BookmarksTree) -> bool:
            item = tree.item(ref)
            return item is not None and tree.rename(item, name)

        return self.__change(edit)

    def set_path(self, uid: str, path: Path) -> bool:
        """Say where a bookmarked record is now.

        :param uid: the record's id.
        :param path: its file.
        :returns: whether that changed its bookmark.
        """

        def edit(tree: BookmarksTree) -> bool:
            bookmark = tree.find(uid)
            return bookmark is not None and tree.set_path(bookmark, path.as_posix())

        return self.__change(edit)

    def move(self, refs: Sequence[ItemRef], parent_id: str, row: int = APPEND) -> bool:
        """Move items to a place in a folder, keeping their order.

        :param refs: the items.
        :param parent_id: the folder they go to.
        :param row: the row they go before, counted before any of them leaves its own; the end by default.
        :returns: whether anything moved; never into one of the items or a folder beneath one.
        """

        def edit(tree: BookmarksTree) -> bool:
            folder = tree.folder(parent_id)
            return folder is not None and tree.move(self.__items(tree, refs), folder, row)

        return self.__change(edit)

    def delete(self, refs: Sequence[ItemRef]) -> bool:
        """Take items out, a folder with everything in it.

        :param refs: the items.
        :returns: whether anything went.
        """
        return self.__change(lambda tree: tree.remove(self.__items(tree, refs)))

    @staticmethod
    def __items(tree: BookmarksTree, refs: Sequence[ItemRef]) -> list[Item]:
        """The items a tree still has of those named.

        :param tree: the tree.
        :param refs: the names.
        :returns: the items.
        """
        return [item for ref in refs if (item := tree.item(ref)) is not None]

    @staticmethod
    def __insert(tree: BookmarksTree, item: Item, parent_id: str, row: int) -> bool:
        """Put a new item in a folder, if a tree still has it.

        :param tree: the tree.
        :param item: the item.
        :param parent_id: the folder.
        :param row: the row it takes.
        :returns: whether it was put there.
        """
        folder = tree.folder(parent_id)
        if folder is None:
            return False
        tree.insert(item, folder, row)
        return True

    def __change(self, edit: Callable[[BookmarksTree], bool]) -> bool:
        """Read the file again, make a change on a copy, write it, and make it on the tree shown.

        :param edit: makes the change on the tree it is given, the same on two that hold the same, and says whether it
            changed anything.
        :returns: whether the change was made and written.
        """
        if self.__path is None:
            return False
        self.reload()
        written = BookmarksTree.from_values(self.__tree.to_values())
        if not edit(written):
            return False
        if not state_file.write_state_file(self.__path, BOOKMARKS_VERSION, written.to_values()):
            return False
        edit(self.__tree)
        self.changed.emit()
        return True

    # endregion

    # region Export and import

    def export_to(self, path: Path) -> str:
        """Write the tree to a file :meth:`import_from` reads.

        :param path: the file.
        :returns: why it could not be written; empty when it was.
        """
        if self.__path is None:
            return NO_CATALOG_PROBLEM
        self.reload()
        if not state_file.write_state_file(path, BOOKMARKS_VERSION, self.__tree.to_values()):
            return f"The bookmarks could not be written to {path}."
        return ""

    def import_from(self, path: Path) -> str:
        """Append a file's top level to the tree's end, without the records the tree holds already. A folder whose id
        the tree has is given another.

        :param path: the file.
        :returns: why nothing could be imported; empty when it was, even if the file added nothing.
        """
        if self.__path is None:
            return NO_CATALOG_PROBLEM
        values = read_bookmarks(path)
        if values is None:
            return f"{path} could not be read as bookmarks."
        self.reload()
        source = BookmarksTree.from_values(values)
        taken = {folder_id for folder_id, _names in self.__tree.folders()}
        held = self.__tree.uids()
        for item in list(source.walk(source.root)):
            if isinstance(item, Bookmark) and item.uid in held:
                source.remove([item])
            elif isinstance(item, Folder) and item.folder_id in taken:
                item.folder_id = str(uuid4())
        if not source.root.children:
            return ""

        def edit(tree: BookmarksTree) -> bool:
            # items of its own for each tree the change is made on
            for item in list(BookmarksTree.from_values(source.to_values()).root.children):
                tree.insert(item, tree.root)
            return True

        return "" if self.__change(edit) else "The bookmarks imported could not be saved."

    # endregion


@lru_cache(maxsize=1)
def shared_bookmarks_store() -> BookmarksStore:
    """The single, process-wide `BookmarksStore`, which every surface reads and changes.

    :returns: the shared instance.
    """
    return BookmarksStore(shared_root_catalog_settings())
