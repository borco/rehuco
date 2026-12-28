"""Keeps the bookmarks' paths where their records are ([[plugins#bookmarks]], #787)."""

from collections.abc import Mapping
from pathlib import Path
from typing import Final

from PySide6.QtCore import QObject
from rehuco_core.access import KeyRelocation
from rehuco_core.bookmarks import Bookmark, FileState

from ..rehuco.root_catalog import RootCatalog
from ..resource_events import ResourceEvents
from .bookmark_records import BookmarkRecords
from .bookmarks_store import BookmarksStore


class BookmarkPaths(QObject):
    """Rewrites the paths of the open catalog's bookmarks as their records move.

    **A move or a rename this machine ran** takes along every bookmark whose path is at or beneath what moved.

    **A scan's end** gives each bookmark the place the cache now holds its record at: that of the copy the bookmark
    would open, once the records were read again. A record the catalog does not hold, or whose every copy is under a
    root that cannot be reached, keeps its path.

    Either is one write of the file, and none when no path changes. A file this build does not write is passed over
    without a word: the window's banner says so already, and every scan would say it again.

    :param store: the bookmarks.
    :param records: what the open catalog holds of them.
    :param catalog: the open catalog.
    :param events: announces the moves.
    :param parent: optional Qt parent.
    """

    def __init__(
        self,
        store: BookmarksStore,
        records: BookmarkRecords,
        catalog: RootCatalog,
        events: ResourceEvents,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.__store: Final = store
        self.__records: Final = records
        self.__catalog: Final = catalog
        self.__is_scan_unread = False
        """Whether a scan ended and the records were not read since."""
        events.moved.connect(self.__on_moved)
        catalog.scanned.connect(self.__on_scanned)
        records.changed.connect(self.__on_records_read)
        store.catalog_changed.connect(self.__on_catalog_changed)

    def __on_moved(self, moved: KeyRelocation) -> None:
        """Take the bookmarks of what moved along.

        :param moved: the rename's executed plan.
        """
        relocation = moved.to_local()
        paths: dict[str, Path] = {}
        for bookmark in self.__bookmarks():
            path = Path(bookmark.path)
            new_path = relocation.relocate(path)
            # by their spelling: two paths that differ by case alone are equal on Windows
            if bookmark.path and str(new_path) != str(path):
                paths[bookmark.uid] = new_path
        self.__write(paths)

    def __on_scanned(self) -> None:
        """Have the records read, for what the scan found of them."""
        self.__is_scan_unread = True
        self.__records.refresh()

    def __on_records_read(self) -> None:
        """Give the bookmarks the places a scan that ended found their records at."""
        if not self.__is_scan_unread:
            return
        self.__is_scan_unread = False
        unreachable = self.__catalog.unreachable_roots()
        paths: dict[str, Path] = {}
        for bookmark in self.__bookmarks():
            row = self.__records.row(bookmark.uid)
            if row is None or row.root_id in unreachable:
                continue
            key = self.__catalog.resource_key(row.root_id, row.record.path)
            if key is not None and key.path.as_posix() != bookmark.path:
                paths[bookmark.uid] = key.path
        self.__write(paths)

    def __on_catalog_changed(self) -> None:
        """Forget a scan of the catalog let go."""
        self.__is_scan_unread = False

    def __bookmarks(self) -> list[Bookmark]:
        """The bookmarks shown.

        :returns: them, in the tree's order.
        """
        tree = self.__store.tree
        return [item for item in tree.walk(tree.root) if isinstance(item, Bookmark)]

    def __write(self, paths: Mapping[str, Path]) -> None:
        """Write the paths that changed, if any did and the file is one this build writes.

        :param paths: the records' files, by their ids.
        """
        if paths and self.__store.file_state is FileState.WRITABLE:
            self.__store.set_paths(paths)
