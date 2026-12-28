"""A catalog's bookmarks as plain objects, and the file's shape they are read from and written to
([[plugins#bookmarks]], [[appendices.settings-pages#bookmarks-file]], #780)."""

import logging
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, ClassVar, Final, Protocol, cast
from uuid import UUID, uuid5

LOG: Final = logging.getLogger(__name__)

TOP_LEVEL: Final = ""
"""The id the top level answers to, as a parent and as a recent folder."""

APPEND: Final = -1
"""The row that means *after the last item*."""

RECENT_FOLDERS_LIMIT: Final = 10
"""How many folders are remembered as recent."""

FOLDER_IDS: Final = UUID("b6b8a6c5-3d0a-4c55-9d5f-6f1f6f1a7780")
"""The namespace of the ids given to folders whose own id cannot be used."""


class ItemKind(StrEnum):
    """What an item of the tree is; the value is its ``type`` in the file."""

    FOLDER = "folder"
    BOOKMARK = "bookmark"
    SEPARATOR = "separator"


@dataclass(eq=False)
class Item:
    """Anything the tree holds: a :class:`Folder`, a :class:`Bookmark` or a :class:`Separator`.

    :param parent: the folder it is in; ``None`` for the root, and for an item in no tree.
    """

    kind: ClassVar[ItemKind]
    """What it is."""

    parent: Folder | None = field(default=None, repr=False)

    @property
    def row(self) -> int:
        """Where the item stands in its folder."""
        return self.parent.children.index(self) if self.parent is not None else 0


@dataclass(eq=False)
class Separator(Item):
    """A line between items."""

    kind: ClassVar[ItemKind] = ItemKind.SEPARATOR


@dataclass(eq=False)
class Bookmark(Item):
    """A record: its uid, the name the user gave it, and where it was last known to be.

    :param uid: the record's id.
    :param name: what the bookmark reads.
    :param path: the record's file, POSIX-style; empty when none is known.
    """

    kind: ClassVar[ItemKind] = ItemKind.BOOKMARK

    uid: str = ""
    name: str = ""
    path: str = ""

    @property
    def native_path(self) -> str:
        """The path as the system writes it, which is how it is shown; empty when none is known."""
        return str(Path(self.path)) if self.path else ""


@dataclass(eq=False)
class Folder(Item):
    """A folder of items; the tree's own root is one, with :data:`TOP_LEVEL` for an id.

    :param folder_id: its id.
    :param name: what it reads.
    :param children: its items, in order.
    """

    kind: ClassVar[ItemKind] = ItemKind.FOLDER

    folder_id: str = TOP_LEVEL
    name: str = ""
    children: list[Item] = field(default_factory=list, repr=False)


@dataclass(frozen=True, slots=True)
class ItemRef:
    """An item named so that it can be found again in a tree read anew from the file.

    :param kind: what it is.
    :param key: a folder's id, a bookmark's uid, or the id of the folder a separator is in.
    :param row: a separator's row, which is all that tells it from another; ``0`` for the others.
    """

    kind: ItemKind
    key: str
    row: int = 0

    @classmethod
    def of(cls, item: Item) -> ItemRef:
        """Name an item.

        :param item: the item, in its tree.
        :returns: its name.
        """
        if isinstance(item, Folder):
            return cls(ItemKind.FOLDER, item.folder_id)
        if isinstance(item, Bookmark):
            return cls(ItemKind.BOOKMARK, item.uid)
        return cls(ItemKind.SEPARATOR, item.parent.folder_id if item.parent is not None else TOP_LEVEL, item.row)


class ChangeKind(StrEnum):
    """What one step of a change does to the tree."""

    INSERT = "insert"
    REMOVE = "remove"
    MOVE = "move"
    EDIT = "edit"


@dataclass(frozen=True, slots=True)
class TreeChange:
    """One step of a change, of one item, as a model announces it.

    :param kind: what it does.
    :param parent: the folder of the item.
    :param row: the item's row there: before a removal or a move, after an insertion.
    :param destination: the folder a move goes to.
    :param destination_row: the row it goes before there, counted before the item leaves its own.
    """

    kind: ChangeKind
    parent: Folder
    row: int
    destination: Folder | None = None
    destination_row: int = 0


class TreeListener(Protocol):
    """What is told of each step of a change, before it is made and after."""

    def change_starting(self, change: TreeChange) -> None:
        """A step is about to be made.

        :param change: the step.
        """

    def change_done(self, change: TreeChange) -> None:
        """A step was made.

        :param change: the step.
        """


class BookmarksTree:
    """The bookmarks of one catalog: folders, bookmarks and separators in the user's order, each record in it once,
    and the recent folders, the first of which a bookmark goes to next.

    :param listener: told of each step of every change; ``None`` for a tree nothing shows.
    """

    def __init__(self, listener: TreeListener | None = None) -> None:
        self.root: Final = Folder()
        self.recent_folders: list[str] = []
        """The ids of the folders a bookmark was last saved into or that were last created, the most recent first;
        at most :data:`RECENT_FOLDERS_LIMIT`, the top level counting as one."""
        self.__listener: Final = listener

    # region The file's shape

    @classmethod
    def from_values(cls, values: dict[str, Any], listener: TreeListener | None = None) -> BookmarksTree:
        """Read a tree from what its file holds, leniently: a malformed item costs only itself, a folder's malformed
        child only that child, and a second bookmark of a record is dropped.

        :param values: the file's values.
        :param listener: what the tree tells of its changes from then on.
        :returns: the tree.
        """
        tree = cls(listener)
        tree.__read(values.get("items"), tree.root, "", set(), {TOP_LEVEL})
        recent = values.get("recent_folders")
        if not isinstance(recent, list):
            # a file written before the list held the one folder last used
            recent = [values.get("last_folder")]
        known = (entry for entry in recent if isinstance(entry, str) and tree.folder(entry) is not None)
        tree.recent_folders = list(dict.fromkeys(known))[:RECENT_FOLDERS_LIMIT]
        return tree

    # called on the new tree by `from_values`, which pylint does not see
    def __read(  # pylint: disable=unused-private-member
        self, entries: object, parent: Folder, place: str, uids: set[str], folder_ids: set[str]
    ) -> None:
        """Read a folder's items.

        :param entries: what the file holds for them.
        :param parent: the folder.
        :param place: where the folder stands, which an id is made from when it has none it can use.
        :param uids: the records read so far.
        :param folder_ids: the folder ids read so far.
        """
        for row, entry in enumerate(entries if isinstance(entries, list) else []):
            here = f"{place}/{row}"
            kind = entry.get("type") if isinstance(entry, dict) else None
            name = self.__text(entry, "name")
            if kind == ItemKind.FOLDER:
                folder_id = self.__free_id(self.__text(entry, "id"), here, folder_ids)
                folder_ids.add(folder_id)
                folder = Folder(parent, folder_id, name)
                parent.children.append(folder)
                self.__read(entry.get("children"), folder, here, uids, folder_ids)
            elif kind == ItemKind.SEPARATOR:
                parent.children.append(Separator(parent))
            elif kind == ItemKind.BOOKMARK and (uid := self.__text(entry, "uid")) and uid not in uids:
                uids.add(uid)
                parent.children.append(Bookmark(parent, uid, name, self.__text(entry, "path")))
            else:
                LOG.warning("An item of the bookmarks was dropped, malformed or a record already there: %r", entry)

    @staticmethod
    def __text(entry: object, key: str) -> str:
        """One text of an item.

        :param entry: the item as the file holds it.
        :param key: the text's key.
        :returns: it; empty when there is none.
        """
        value = entry.get(key) if isinstance(entry, dict) else None
        return value if isinstance(value, str) else ""

    @staticmethod
    def __free_id(folder_id: str, place: str, taken: set[str]) -> str:
        """An id for a folder read from a file: its own, or, when that is missing or another folder's, one made from
        where it stands, so that reading the same file again gives the same one.

        :param folder_id: its own.
        :param place: where it stands.
        :param taken: the ids of the folders read before it.
        :returns: the id.
        """
        while not folder_id or folder_id in taken:
            folder_id = str(uuid5(FOLDER_IDS, f"{place}:{folder_id}"))
        return folder_id

    def to_values(self) -> dict[str, Any]:
        """The tree as its file holds it, without the version.

        :returns: the values.
        """
        return {"recent_folders": list(self.recent_folders), "items": self.values_of(self.root)}

    @staticmethod
    def values_of(folder: Folder) -> list[dict[str, Any]]:
        """A folder's items as the file holds them.

        :param folder: the folder.
        :returns: the items.
        """
        values: list[dict[str, Any]] = []
        for item in folder.children:
            if isinstance(item, Folder):
                children = BookmarksTree.values_of(item)
                values.append(
                    {"type": ItemKind.FOLDER.value, "id": item.folder_id, "name": item.name, "children": children}
                )
            elif isinstance(item, Bookmark):
                values.append({"type": ItemKind.BOOKMARK.value, "uid": item.uid, "name": item.name, "path": item.path})
            else:
                values.append({"type": ItemKind.SEPARATOR.value})
        return values

    # endregion

    # region Reading

    @property
    def recent_folder(self) -> str:
        """The id of the most recent folder; the top level when there is none."""
        return self.recent_folders[0] if self.recent_folders else TOP_LEVEL

    @staticmethod
    def walk(folder: Folder) -> Iterator[Item]:
        """Every item under a folder, each folder before what it holds.

        :param folder: the folder.
        :returns: the items.
        """
        for item in folder.children:
            yield item
            if isinstance(item, Folder):
                yield from BookmarksTree.walk(item)

    def find(self, uid: str) -> Bookmark | None:
        """The bookmark of a record.

        :param uid: the record's id.
        :returns: it, or ``None``.
        """
        return next((item for item in self.walk(self.root) if isinstance(item, Bookmark) and item.uid == uid), None)

    def folder(self, folder_id: str) -> Folder | None:
        """A folder by its id.

        :param folder_id: its id; :data:`TOP_LEVEL` for the root.
        :returns: it, or ``None``.
        """
        if folder_id == TOP_LEVEL:
            return self.root
        return next(
            (item for item in self.walk(self.root) if isinstance(item, Folder) and item.folder_id == folder_id), None
        )

    def item(self, ref: ItemRef) -> Item | None:
        """The item a name stands for in this tree.

        :param ref: the name.
        :returns: the item, or ``None`` when the tree has no such one, or holds something else where a separator was.
        """
        if ref.kind == ItemKind.BOOKMARK:
            return self.find(ref.key)
        folder = self.folder(ref.key)
        if ref.kind == ItemKind.FOLDER or folder is None:
            return folder
        found = folder.children[ref.row] if 0 <= ref.row < len(folder.children) else None
        return found if isinstance(found, Separator) else None

    def uids(self) -> frozenset[str]:
        """The records the tree holds.

        :returns: their ids.
        """
        return frozenset(item.uid for item in self.walk(self.root) if isinstance(item, Bookmark))

    def folders(self) -> tuple[tuple[str, tuple[str, ...]], ...]:
        """Every folder below the top level, in the tree's order.

        :returns: each one's id, and the names from the top level down to it.
        """
        return tuple((item.folder_id, self.__names(item)) for item in self.walk(self.root) if isinstance(item, Folder))

    @staticmethod
    def __names(folder: Folder) -> tuple[str, ...]:
        """The names from the top level down to a folder.

        :param folder: the folder.
        :returns: the names, the folder's own last.
        """
        names: list[str] = []
        at: Folder | None = folder
        while at is not None and at.parent is not None:
            names.append(at.name)
            at = at.parent
        return tuple(reversed(names))

    @staticmethod
    def is_under(item: Item, folder: Folder) -> bool:
        """Whether an item is a folder, or anywhere beneath it.

        :param item: the item.
        :param folder: the folder.
        :returns: whether it is.
        """
        at: Item | None = item
        while at is not None:
            if at is folder:
                return True
            at = at.parent
        return False

    # endregion

    # region Changing

    def insert(self, item: Item, parent: Folder, row: int = APPEND) -> None:
        """Put an item in a folder.

        :param item: the item, in no tree yet.
        :param parent: the folder.
        :param row: the row it takes; :data:`APPEND` for the end.
        """
        at = row if 0 <= row <= len(parent.children) else len(parent.children)
        change = TreeChange(ChangeKind.INSERT, parent, at)
        self.__starting(change)
        item.parent = parent
        parent.children.insert(at, item)
        self.__done(change)

    def remove(self, items: Sequence[Item]) -> bool:
        """Take items out, a folder with everything in it. A folder that goes leaves the recent ones.

        :param items: the items.
        :returns: whether there was one to take.
        """
        tops = self.__tops(items)
        for item in tops:
            # what `__tops` answers is under the root
            parent = cast(Folder, item.parent)
            change = TreeChange(ChangeKind.REMOVE, parent, item.row)
            self.__starting(change)
            parent.children.remove(item)
            item.parent = None
            self.__done(change)
        self.recent_folders = [folder_id for folder_id in self.recent_folders if self.folder(folder_id) is not None]
        return bool(tops)

    def move(self, items: Sequence[Item], destination: Folder, row: int = APPEND) -> bool:
        """Move items to a place in a folder, keeping their order; an item under another moved one goes with it.

        :param items: the items.
        :param destination: the folder they go to.
        :param row: the row they go before, counted before any of them leaves its own; :data:`APPEND` for the end.
        :returns: whether anything moved; never when the folder is one of them or beneath one.
        """
        moved = self.__tops(items)
        if any(isinstance(item, Folder) and self.is_under(destination, item) for item in moved):
            return False
        at = row if 0 <= row <= len(destination.children) else len(destination.children)
        changed = False
        for item in moved:
            changed = self.__move_one(item, destination, at) or changed
            at = item.row + 1
        return changed

    def __move_one(self, item: Item, destination: Folder, row: int) -> bool:
        """Move one item.

        :param item: the item.
        :param destination: the folder it goes to.
        :param row: the row it goes before, counted before it leaves its own.
        :returns: whether that is another place than its own.
        """
        parent, source = item.parent, item.row
        if parent is None or (parent is destination and source <= row <= source + 1):
            return False
        change = TreeChange(ChangeKind.MOVE, parent, source, destination, row)
        self.__starting(change)
        del parent.children[source]
        destination.children.insert(row - 1 if parent is destination and row > source else row, item)
        item.parent = destination
        self.__done(change)
        return True

    def use_folder(self, folder_id: str) -> bool:
        """Make a folder the most recent one.

        :param folder_id: its id.
        :returns: whether that changed the recent folders.
        """
        recent = [folder_id, *(other for other in self.recent_folders if other != folder_id)][:RECENT_FOLDERS_LIMIT]
        if recent == self.recent_folders:
            return False
        self.recent_folders = recent
        return True

    def rename(self, item: Item, name: str) -> bool:
        """Give a folder or a bookmark another name.

        :param item: the item.
        :param name: the name.
        :returns: whether it changed; never for a separator, which has none, or the top level.
        """
        if not isinstance(item, Folder | Bookmark) or item.parent is None or item.name == name:
            return False
        change = TreeChange(ChangeKind.EDIT, item.parent, item.row)
        self.__starting(change)
        item.name = name
        self.__done(change)
        return True

    def set_path(self, bookmark: Bookmark, path: str) -> bool:
        """Say where a bookmark's record is now.

        :param bookmark: the bookmark.
        :param path: the record's file, POSIX-style.
        :returns: whether it changed.
        """
        if bookmark.parent is None or bookmark.path == path:
            return False
        change = TreeChange(ChangeKind.EDIT, bookmark.parent, bookmark.row)
        self.__starting(change)
        bookmark.path = path
        self.__done(change)
        return True

    def __tops(self, items: Sequence[Item]) -> list[Item]:
        """The items of a selection none of whose folders is in it too, in the tree's order.

        :param items: the selection.
        :returns: them.
        """
        chosen = {id(item) for item in items}
        tops: list[Item] = []
        for item in self.walk(self.root):
            above = item.parent
            while above is not None and id(above) not in chosen:
                above = above.parent
            if id(item) in chosen and above is None:
                tops.append(item)
        return tops

    def __starting(self, change: TreeChange) -> None:
        """Tell the listener a step is about to be made.

        :param change: the step.
        """
        if self.__listener is not None:
            self.__listener.change_starting(change)

    def __done(self, change: TreeChange) -> None:
        """Tell the listener a step was made.

        :param change: the step.
        """
        if self.__listener is not None:
            self.__listener.change_done(change)

    # endregion
