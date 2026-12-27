"""What the web pages show one user of the open catalog: their bookmarks, the tutorials they viewed last, and a
tutorial by its address ([[nodes#web-pages]], #440).

Everything here blocks on the disk, and only reads.
"""

import logging
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Final
from uuid import UUID

from rehuco_core import (
    TUTORIAL_PLUGIN,
    CatalogCache,
    CatalogRow,
    RehuDocument,
    WatchedRow,
    read_progress,
    read_videos,
    watch_totals,
)
from rehuco_core.bookmarks import Bookmark, BookmarksFile, FileState, Folder, Item, ItemKind

from .served_catalog import CatalogFiles, CatalogState, ServedRoot
from .tutorial_page import TutorialPage, TutorialView, shown_title, tutorial_address

LOG: Final = logging.getLogger(__name__)

LAST_VIEWED_LIMIT: Final = 10
"""How many of the tutorials viewed last the home page lists."""

OFFLINE_NOTE: Final = "root offline"
NOT_TUTORIAL_NOTE: Final = "not a tutorial"


@dataclass(frozen=True, slots=True)
class BookmarkNode:
    """One item of the bookmarks tree, as the page shows it.

    :param kind: what it is.
    :param name: what it reads; empty for a separator.
    :param address: the page it opens; empty when it opens none.
    :param note: what is said beside it, such as why it does not open.
    :param children: a folder's items.
    """

    kind: ItemKind
    name: str = ""
    address: str = ""
    note: str = ""
    children: tuple[BookmarkNode, ...] = ()


@dataclass(frozen=True, slots=True)
class ViewedTutorial:
    """One row of the tutorials viewed last.

    :param title: its title.
    :param address: its page.
    :param when: when it was last watched, in this machine's time.
    :param percent: how much of its known length was watched; ``None`` when that cannot be told now.
    :param note: what is said beside it.
    """

    title: str
    address: str
    when: str
    percent: int | None
    note: str


@dataclass(frozen=True, slots=True)
class HomeView:
    """What the home page shows.

    :param viewed: the tutorials viewed last, the most recent first; ``None`` when the catalog cannot be read.
    :param bookmarks: the bookmarks; ``None`` when their file cannot be read.
    """

    viewed: tuple[ViewedTutorial, ...] | None
    bookmarks: tuple[BookmarkNode, ...] | None


def is_tutorial(row: CatalogRow) -> bool:
    """Whether a record has a tutorial's page.

    :param row: the record's row.
    """
    return row.record.type.casefold() in {key.casefold() for key in TUTORIAL_PLUGIN.keys}


class UserCatalog:
    """The open catalog as one user sees it.

    :param state: what there is to serve.
    :param files: where the catalog's files are on this machine.
    :param username: the user.
    """

    def __init__(self, state: CatalogState, files: CatalogFiles, username: str) -> None:
        self.__roots: Final[dict[UUID, ServedRoot]] = {root.root_id: root for root in state.roots}
        self.__files: Final = files
        self.__username: Final = username

    def home(self) -> HomeView:
        """Read what the home page shows."""
        file = BookmarksFile.read(self.__files.bookmarks_path(self.__username))
        items = file.tree().root.children
        watched: list[WatchedRow] | None
        try:
            with closing(CatalogCache.open_to_read(self.__files.cache_path)) as cache:
                watched = cache.last_watched(self.__username, LAST_VIEWED_LIMIT, self.__roots.keys())
                nodes = self.__nodes(items, cache)
        except sqlite3.Error as error:
            LOG.warning("could not read the catalog %s: %s", self.__files.cache_path, error)
            watched, nodes = None, self.__nodes(items, None)
        # the cache is closed by now: a share may hold the records' reads for long
        return HomeView(
            None if watched is None else tuple(self.__viewed(row) for row in watched),
            None if file.state is FileState.UNREADABLE else nodes,
        )

    def tutorial(self, root_id: UUID, relative: str, file: str = "") -> TutorialView | None:
        """Read what a tutorial's page shows.

        :param root_id: its root.
        :param relative: its record's path under the root.
        :param file: the content key of the file it shows; empty for the tutorial's details.
        :returns: it; ``None`` when the open catalog holds no such tutorial.
        :raises sqlite3.Error: when the catalog cannot be read.
        :raises NoSuchFileError: when the tutorial's page shows no such file.
        """
        found = self.tutorial_at(root_id, relative)
        if found is None:
            return None
        # the cache is closed by now: a share may hold the page's reads for long
        return TutorialPage(*found, self.__username).view(file)

    def tutorial_at(self, root_id: UUID, relative: str) -> tuple[CatalogRow, ServedRoot] | None:
        """Find a tutorial by its address.

        :param root_id: its root.
        :param relative: its record's path under the root.
        :returns: its row and its root; ``None`` when the open catalog holds no such tutorial.
        :raises sqlite3.Error: when the catalog cannot be read.
        """
        root = self.__roots.get(root_id)
        if root is None:
            return None
        with closing(CatalogCache.open_to_read(self.__files.cache_path)) as cache:
            row = cache.row_at(root_id, relative)
        return (row, root) if row is not None and is_tutorial(row) else None

    def __nodes(self, items: Sequence[Item], cache: CatalogCache | None) -> tuple[BookmarkNode, ...]:
        """Items of the tree as they are shown; a bookmark whose record the catalog no longer holds is left out.

        :param items: a folder's items.
        :param cache: the open cache; ``None`` when it cannot be read, so that no bookmark opens and none is left out.
        """
        nodes: list[BookmarkNode] = []
        for item in items:
            if isinstance(item, Folder):
                nodes.append(BookmarkNode(item.kind, item.name, children=self.__nodes(item.children, cache)))
            elif isinstance(item, Bookmark):
                node = BookmarkNode(item.kind, item.name)
                if cache is None:
                    nodes.append(node)
                elif (row := self.__bookmarked(item, cache)) is not None:
                    nodes.append(self.__opening(node, row))
            else:
                nodes.append(BookmarkNode(item.kind))
        return tuple(nodes)

    def __bookmarked(self, bookmark: Bookmark, cache: CatalogCache) -> CatalogRow | None:
        """The record a bookmark opens; of several copies, the first on a root that answers, as in the agent.

        :param bookmark: the bookmark.
        :param cache: the open cache.
        :returns: its row, or ``None`` when no root of the catalog holds it.
        """
        rows = [row for row in cache.find_by_uuid(bookmark.uid) if row.root_id in self.__roots]
        return next((row for row in rows if self.__roots[row.root_id].reachable), rows[0] if rows else None)

    def __opening(self, node: BookmarkNode, row: CatalogRow) -> BookmarkNode:
        """A bookmark with the page it opens, or why it opens none.

        :param node: the bookmark.
        :param row: its record's row.
        """
        if not is_tutorial(row):
            return replace(node, note=NOT_TUTORIAL_NOTE)
        return replace(node, address=tutorial_address(row), note=self.__note(row))

    def __note(self, row: CatalogRow) -> str:
        """What is said beside a tutorial.

        :param row: its row.
        """
        return "" if self.__roots[row.root_id].reachable else OFFLINE_NOTE

    def __viewed(self, watched: WatchedRow) -> ViewedTutorial:
        """A tutorial viewed last, as the table shows it.

        :param watched: its row, and when.
        """
        row = watched.row
        when = datetime.fromisoformat(watched.last_watched).astimezone().strftime("%Y-%m-%d %H:%M")
        return ViewedTutorial(shown_title(row), tutorial_address(row), when, self.__percent(row), self.__note(row))

    def __percent(self, row: CatalogRow) -> int | None:
        """How much of a tutorial's known length the user watched, read from its record and their sidecar.

        :param row: its row.
        :returns: the percentage; ``None`` when its root is offline, it cannot be read, or no length is known.
        """
        root = self.__roots[row.root_id]
        if not root.reachable:
            # said at once: a share that is off holds a read for many seconds
            return None
        try:
            document = RehuDocument.load(root.path / row.record.path, username=self.__username)
        except (OSError, ValueError) as error:
            LOG.warning("could not read how much of %s was watched: %s", row.record.path, error)
            return None
        videos = read_videos(document)
        totals = watch_totals(videos, videos, read_progress(document, self.__username))[""]
        return min(100, int(100 * totals.watched / totals.length)) if totals.length > 0 else None
