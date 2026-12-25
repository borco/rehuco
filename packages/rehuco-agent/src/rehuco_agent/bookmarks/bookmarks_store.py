"""The open catalog's bookmarks and the file they are kept in ([[plugins#bookmarks]],
[[appendices.settings-pages#bookmarks-file]], #780)."""

import logging
from collections.abc import Callable, Mapping, Sequence
from enum import Enum, auto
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


class FileState(Enum):
    """What the open catalog's bookmarks file is to this build: only one it reads whole is ever written."""

    WRITABLE = auto()
    """This build's, or not there yet: it is read and written."""

    NEWER = auto()
    """A newer build's, shown as far as this one can read it, and never written."""

    UNREADABLE = auto()
    """There, and not read: damaged, locked, of a version this build does not know, or a newer build's in a shape it
    cannot read. Never written."""


READ_ONLY_REASONS: Final = {
    FileState.NEWER: "The bookmarks were saved by a newer version of rehuco, which this one never writes over.",
    FileState.UNREADABLE: "The bookmarks file cannot be read, so it is left as it is.",
}
"""Why a file is not written, by what it is."""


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


def read_bookmarks(path: Path) -> tuple[dict[str, Any] | None, bool]:
    """Read a file of bookmarks. A newer build's file is answered as it is, whatever it holds (:func:`is_newer`).

    **No file is ever set aside as** ``.bak``: one that is there and was not read is said to be, and is left out of
    :data:`~rehuco_agent.settings.state_file.UNREAD`, since what cannot be read is not written over.

    :param path: the file.
    :returns: its values, ``None`` when there is none that can be read, and whether a file is there that was not read.
    """
    state_file.UNREAD.discard(path)
    values = state_file.read_state_file(path, BOOKMARKS_VERSION, allow_newer=True)
    unreadable = path in state_file.UNREAD
    state_file.UNREAD.discard(path)
    if values is not None and not is_newer(values) and not isinstance(values.get("items"), list):
        LOG.warning("The file %s holds no bookmarks.", path)
        return None, True
    return values, unreadable


def is_newer(values: dict[str, Any]) -> bool:
    """Whether a newer build wrote a file, which this one must never write over.

    :param values: what :func:`read_bookmarks` answered.
    :returns: whether its version is a later one.
    """
    return values["version"] > BOOKMARKS_VERSION


def copy_bookmarks(source: UUID, target: UUID) -> None:
    """Give a copied catalog its original's bookmarks, in its own default file, as it is given the original's browsers
    (#730). The two are apart from then on. A newer build's file is copied as it is, never respelled as this one's.

    :param source: the original's id.
    :param target: the copy's new id.
    """
    values, _unreadable = read_bookmarks(bookmarks_path(source, shared_root_catalog_settings()))
    if values is None:
        return
    kept = values if is_newer(values) else BookmarksTree.from_values(values).to_values()
    state_file.write_state_file(default_bookmarks_path(target), values["version"], kept)


class BookmarksStore(QObject):  # pylint: disable=too-many-public-methods
    """The open catalog's bookmarks tree, kept in the catalog's own file.

    **Every change is read, applied and written at once**: the file is read again first, since another machine may
    share it, the change is made on a copy of what it holds and written, and only then on :attr:`tree`. So a change
    that cannot be written is not made, and what is shown is what is on disk. An item is named by an
    :class:`~.bookmarks_tree.ItemRef`, which finds it again in the tree just read.

    **Only a file this build reads whole is written** (:attr:`file_state`): a newer build's is shown as far as this
    one can read it, one that cannot be read shows nothing, and every change to either is refused, with the reason
    said (:attr:`change_refused`). So is a change that could not be written.

    With no catalog open the tree is empty and every change is refused.

    :param settings: where each catalog's **Bookmarks file** is chosen; the store moves to another file as it changes.
    :param parent: optional Qt parent.
    """

    changed = Signal()
    """Emitted once after each change to what the tree holds, whoever made it: another catalog, another file, a read
    that found it changed, or one of the changes here."""

    catalog_changed = Signal()
    """Emitted when a catalog was opened or closed, after its tree was read."""

    file_state_changed = Signal()
    """Emitted when :attr:`file_state` changed, and whenever another file is shown."""

    change_refused = Signal(str)
    """Emitted with what could not be done and why, when a change was refused or could not be written."""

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
        self.__file_state = FileState.WRITABLE
        settings.bookmarks_files_changed.connect(self.__on_bookmarks_files_changed)

    # region The catalog and its file

    @property
    def catalog_id(self) -> UUID | None:
        """The open catalog's id; ``None`` with none open."""
        return self.__catalog_id

    @property
    def path(self) -> Path | None:
        """The open catalog's file; ``None`` with none open."""
        return self.__path

    @property
    def file_state(self) -> FileState:
        """What the file is to this build, as last read; only a writable one takes a change."""
        return self.__file_state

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
        values, unreadable = read_bookmarks(path)
        before = self.__file_state
        if unreadable:
            self.__file_state = FileState.UNREADABLE
        elif values is None and not path.parent.is_dir():
            return
        else:
            self.__take(values)
        if self.__file_state is not before:
            self.file_state_changed.emit()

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
        values, unreadable = read_bookmarks(path) if path is not None else (None, False)
        if unreadable:
            self.__file_state = FileState.UNREADABLE
        else:
            self.__take(values)
        if self.__file_state is FileState.UNREADABLE:
            self.__show(BookmarksTree(self))
        self.file_state_changed.emit()

    def __take(self, values: dict[str, Any] | None) -> None:
        """Show what was read, unless it is a newer build's that this one cannot read, and note which it is. Such a
        file holds no list of items, or items of which none could be read.

        :param values: what the file holds; ``None`` for nothing.
        """
        tree = BookmarksTree.from_values(values or {}, self)
        if values is None or not is_newer(values):
            self.__file_state = FileState.WRITABLE
        elif tree.root.children or values.get("items") == []:
            self.__file_state = FileState.NEWER
        else:
            self.__file_state = FileState.UNREADABLE
            return
        self.__show(tree)

    def __show(self, tree: BookmarksTree) -> None:
        """Replace the tree, unless it holds what is shown already.

        :param tree: the tree just read.
        """
        if tree.to_values()["items"] == self.__tree.to_values()["items"]:
            self.__tree.recent_folders = tree.recent_folders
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

    def recent_folders(self) -> tuple[str, ...]:
        """The recent folders.

        :returns: their ids, the most recent first, the top level as ``""``.
        """
        return tuple(self.__tree.recent_folders)

    def uids(self) -> frozenset[str]:
        """The records bookmarked.

        :returns: their ids.
        """
        return self.__tree.uids()

    # endregion

    # region Changing

    def add(self, uid: str, name: str, path: Path, folder_id: str | None = None) -> bool:
        """Bookmark a record, at the end of a folder, which becomes the most recent.

        :param uid: the record's id.
        :param name: what the bookmark reads.
        :param path: the record's file.
        :param folder_id: the folder; ``None`` for the most recent one. The top level stands for one that is gone.
        :returns: whether it was added; not when the record is in the tree already or has no id, as a legacy ``.tc``
            has none.
        """

        def edit(tree: BookmarksTree) -> bool:
            """Put the bookmark in its folder, as the most recent one.

            :param tree: the tree to change.
            :returns: whether it was added.
            """
            if not uid or tree.find(uid) is not None:
                return False
            folder = tree.folder(tree.recent_folder if folder_id is None else folder_id) or tree.root
            tree.insert(Bookmark(uid=uid, name=name, path=path.as_posix()), folder)
            tree.use_folder(folder.folder_id)
            return True

        return self.__change(edit, f"add the bookmark {name}")

    def file_bookmark(self, uid: str, name: str, folder_id: str) -> bool:
        """Give a record's bookmark a name and a folder in one change; the folder becomes the most recent.

        :param uid: the record's id.
        :param name: what the bookmark reads; a blank one leaves it.
        :param folder_id: the folder. The bookmark goes to its end, and stays where it is when that is its folder.
        :returns: whether anything changed.
        """

        def edit(tree: BookmarksTree) -> bool:
            """Name and place the bookmark.

            :param tree: the tree to change.
            :returns: whether anything changed.
            """
            bookmark, folder = tree.find(uid), tree.folder(folder_id)
            if bookmark is None or folder is None:
                return False
            renamed = bool(name.strip()) and tree.rename(bookmark, name)
            moved = bookmark.parent is not folder and tree.move([bookmark], folder)
            used = tree.use_folder(folder_id)
            return renamed or moved or used

        return self.__change(edit, f"save the bookmark {name}")

    def create_folder(self, name: str, parent_id: str = TOP_LEVEL, row: int = APPEND) -> str | None:
        """Make a folder, which becomes the most recent one.

        :param name: what it reads.
        :param parent_id: the folder it goes in.
        :param row: the row it takes there; the end by default.
        :returns: its id; ``None`` when it was not made.
        """
        folder_id = str(uuid4())

        def edit(tree: BookmarksTree) -> bool:
            """Put the folder in its place, as the most recent one.

            :param tree: the tree to change.
            :returns: whether it was added.
            """
            if not self.__insert(tree, Folder(folder_id=folder_id, name=name), parent_id, row):
                return False
            tree.use_folder(folder_id)
            return True

        return folder_id if self.__change(edit, f"create the folder {name}") else None

    def add_separator(self, parent_id: str = TOP_LEVEL, row: int = APPEND) -> bool:
        """Put a separator in a folder.

        :param parent_id: the folder.
        :param row: the row it takes there; the end by default.
        :returns: whether it was put there.
        """
        return self.__change(lambda tree: self.__insert(tree, Separator(), parent_id, row), "add a separator")

    def rename(self, ref: ItemRef, name: str) -> bool:
        """Give a folder or a bookmark another name.

        :param ref: the item.
        :param name: the name.
        :returns: whether it changed.
        """

        def edit(tree: BookmarksTree) -> bool:
            """Give the item its new name.

            :param tree: the tree to change.
            :returns: whether it changed.
            """
            item = tree.item(ref)
            return item is not None and tree.rename(item, name)

        return self.__change(edit, f"rename to {name}")

    def set_path(self, uid: str, path: Path) -> bool:
        """Say where a bookmarked record is now.

        :param uid: the record's id.
        :param path: its file.
        :returns: whether that changed its bookmark.
        """
        return self.set_paths({uid: path})

    def set_paths(self, paths: Mapping[str, Path]) -> bool:
        """Say where bookmarked records are now, in one change however many they are (#787).

        :param paths: their files, by the records' ids; one that is not bookmarked is passed over.
        :returns: whether that changed any bookmark.
        """

        def edit(tree: BookmarksTree) -> bool:
            """Give the records' bookmarks their new paths.

            :param tree: the tree to change.
            :returns: whether any changed.
            """
            changed = False
            for item in tree.walk(tree.root):
                if isinstance(item, Bookmark) and item.uid in paths:
                    changed = tree.set_path(item, paths[item.uid].as_posix()) or changed
            return changed

        return self.__change(edit, "update the bookmarks' paths")

    def move(self, refs: Sequence[ItemRef], parent_id: str, row: int = APPEND) -> bool:
        """Move items to a place in a folder, keeping their order.

        :param refs: the items.
        :param parent_id: the folder they go to.
        :param row: the row they go before, counted before any of them leaves its own; the end by default.
        :returns: whether anything moved; never into one of the items or a folder beneath one.
        """

        def edit(tree: BookmarksTree) -> bool:
            """Move the items into the folder.

            :param tree: the tree to change.
            :returns: whether anything moved.
            """
            folder = tree.folder(parent_id)
            return folder is not None and tree.move(self.__items(tree, refs), folder, row)

        return self.__change(edit, "move the bookmarks")

    def delete(self, refs: Sequence[ItemRef]) -> bool:
        """Take items out, a folder with everything in it.

        :param refs: the items.
        :returns: whether anything went.
        """
        return self.__change(lambda tree: tree.remove(self.__items(tree, refs)), "remove the bookmarks")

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

    def __change(self, edit: Callable[[BookmarksTree], bool], what: str) -> bool:
        """Read the file again, make a change on a copy, write it, and make it on the tree shown.

        :param edit: makes the change on the tree it is given, the same on two that hold the same, and says whether it
            changed anything.
        :param what: the change, as *Failed to ...* says it; empty for a caller that says a failure itself.
        :returns: whether the change was made and written.
        """
        if self.__path is None:
            return False
        self.reload()
        if self.__file_state is not FileState.WRITABLE:
            return self.__refuse(what, READ_ONLY_REASONS[self.__file_state])
        written = BookmarksTree.from_values(self.__tree.to_values())
        if not edit(written):
            return False
        if not state_file.write_state_file(self.__path, BOOKMARKS_VERSION, written.to_values()):
            return self.__refuse(what, f"The file {self.__path} could not be written.")
        edit(self.__tree)
        self.changed.emit()
        return True

    def __refuse(self, what: str, why: str) -> bool:
        """Log a change that was not made, and say it.

        :param what: the change; empty to say nothing.
        :param why: the reason, a sentence.
        :returns: ``False``.
        """
        LOG.warning("Nothing was changed in the bookmarks file %s. %s", self.__path, why)
        if what:
            self.change_refused.emit(f"Failed to {what}. {why}")
        return False

    # endregion

    # region Export and import

    def export_to(self, path: Path) -> str:
        """Write the tree to a file :meth:`import_from` reads, over whatever is there: the caller asked whether to.
        A tree that may be shown in part, a newer build's or one not read, is not written.

        :param path: the file.
        :returns: why it could not be written; empty when it was.
        """
        if self.__path is None:
            return NO_CATALOG_PROBLEM
        self.reload()
        if self.__file_state is not FileState.WRITABLE:
            return READ_ONLY_REASONS[self.__file_state]
        state_file.UNREAD.discard(path)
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
        values, _unreadable = read_bookmarks(path)
        if values is None:
            return f"{path} could not be read as bookmarks."
        if is_newer(values):
            return f"{path} was saved by a newer version of rehuco, and cannot be imported by this one."
        self.reload()
        if self.__file_state is not FileState.WRITABLE:
            return READ_ONLY_REASONS[self.__file_state]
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
            """Append the file's items to the top level.

            :param tree: the tree to change.
            :returns: ``True``: there is always one to append.
            """
            # items of its own for each tree the change is made on
            for item in list(BookmarksTree.from_values(source.to_values()).root.children):
                tree.insert(item, tree.root)
            return True

        return "" if self.__change(edit, "") else "The bookmarks imported could not be saved."

    # endregion


@lru_cache(maxsize=1)
def shared_bookmarks_store() -> BookmarksStore:
    """The single, process-wide `BookmarksStore`, which every surface reads and changes.

    :returns: the shared instance.
    """
    return BookmarksStore(shared_root_catalog_settings())
