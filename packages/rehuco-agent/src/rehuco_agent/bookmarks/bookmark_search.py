"""Finds bookmarks by the filter line's grammar ([[plugins#bookmarks]], #786)."""

from collections.abc import Callable
from dataclasses import replace
from typing import Final
from uuid import UUID

from rehuco_core import CatalogMatcher, CatalogQuery, CatalogRecord, CatalogRow, CatalogSearchKey, RecordKind
from rehuco_core.bookmarks import Bookmark, BookmarksTree

NO_ROOT: Final = UUID(int=0)
"""The root of a record the catalog does not hold."""


def searched_row(bookmark: Bookmark, row: CatalogRow | None) -> CatalogRow:
    """What a bookmark is searched as: its record's row, the bookmark's own name one more of its titles.

    :param bookmark: the bookmark.
    :param row: its record's row; ``None`` for a record the catalog does not hold, which is a name and a path alone.
    :returns: the row.
    """
    if row is None:
        record = CatalogRecord(bookmark.path, RecordKind.REHU, uuid=bookmark.uid, title=bookmark.name)
        return CatalogRow(0, NO_ROOT, "", record, 0.0)
    titles = (*row.record.alternate_titles, bookmark.name)
    return replace(row, record=replace(row.record, alternate_titles=titles))


def matching_bookmarks(
    tree: BookmarksTree, query: CatalogQuery, row_of: Callable[[str], CatalogRow | None]
) -> list[Bookmark]:
    """The bookmarks a query matches, whatever folder each is in.

    :param tree: the bookmarks.
    :param query: what to match.
    :param row_of: a record's row, by its uid.
    :returns: the bookmarks, in the tree's order.
    """
    bookmarks = {item.uid: item for item in tree.walk(tree.root) if isinstance(item, Bookmark)}
    keys = (CatalogSearchKey.of(searched_row(bookmark, row_of(uid))) for uid, bookmark in bookmarks.items())
    return [bookmarks[row.record.uuid] for row in CatalogMatcher(query).pick(keys)]
