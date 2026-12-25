"""Tests for finding bookmarks by the filter line's grammar (#786)."""

from typing import Final

from pytest import mark
from rehuco_agent.bookmarks.bookmark_search import matching_bookmarks
from rehuco_agent.bookmarks.bookmarks_tree import BookmarksTree
from rehuco_agent.rehuco.filter_line import parse_filter

from .fake_catalog import catalog_row
from .trees import SEPARATOR, bookmark, folder, values

ROWS: Final = {uid: catalog_row(uid) for uid in "abc"}
"""What the catalog holds: every record but ``d``, each titled ``Title of <uid>``."""


@mark.parametrize(
    "line, found",
    [
        ("title", ["b", "a", "c"]),
        ('"title of a"', ["a"]),
        ("mine", ["c", "d"]),
        ("mine in:title", ["c", "d"]),
        ("in:path d/info", ["d"]),
        ("in:path info.rehu", ["b", "a", "c", "d"]),
        ("title mine", ["c"]),
        ("type:tutorial", []),
        ("absent", []),
    ],
    ids=[
        "titles in the tree's order",
        "a phrase",
        "names",
        "a name is a title",
        "a path no row has",
        "paths",
        "a title and a name",
        "a field none has",
        "nothing",
    ],
)
def test_a_bookmark_is_found_by_its_record_and_by_its_own_name(line: str, found: list[str]) -> None:
    """**Test steps:**

    * search a tree of bookmarks in and out of folders, two of them renamed, one of these not in the catalog
    * verify which are found, in the tree's order, whatever folder each is in
    """
    renamed = [{**bookmark(uid), "name": f"Mine {uid}"} for uid in "cd"]
    tree = BookmarksTree.from_values(
        values(folder("anatomy", folder("heads", bookmark("b")), bookmark("a")), SEPARATOR, *renamed)
    )

    matches = matching_bookmarks(tree, parse_filter(line).query, ROWS.get)

    assert [match.uid for match in matches] == found
