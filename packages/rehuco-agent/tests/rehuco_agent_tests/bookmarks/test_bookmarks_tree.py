"""Tests for BookmarksTree: a catalog's bookmarks as plain objects, and their file's shape (#780)."""

import logging
from typing import Any

from pytest import LogCaptureFixture, fixture, mark
from rehuco_agent.bookmarks.bookmarks_tree import Bookmark, BookmarksTree, Folder, Item, ItemKind, ItemRef, Separator

from .trees import SEPARATOR, bookmark, folder, outline, values


@fixture(name="tree")
def tree_fixture() -> BookmarksTree:
    """A tree with a folder in a folder, a separator, and bookmarks at each level.

    :returns: the tree.
    """
    return BookmarksTree.from_values(
        values(
            folder("anatomy", bookmark("a"), folder("heads", bookmark("b"))), SEPARATOR, bookmark("c"), bookmark("d")
        )
    )


def item(tree: BookmarksTree, key: str) -> Item:
    """An item of a tree by its folder id or uid.

    :param tree: the tree.
    :param key: the id.
    :returns: the item.
    """
    found = tree.find(key) or tree.folder(key)
    assert found is not None
    return found


def folder_of(tree: BookmarksTree, folder_id: str) -> Folder:
    """A folder of a tree.

    :param tree: the tree.
    :param folder_id: its id.
    :returns: the folder.
    """
    found = tree.folder(folder_id)
    assert found is not None
    return found


# region the file's shape


def test_a_tree_reads_and_writes_the_files_shape() -> None:
    """What is written is what was read, the version aside.

    **Test steps:**

    * read a tree of every kind of item with a recent folder
    * verify it writes the same values
    """
    held = values(folder("anatomy", bookmark("a"), SEPARATOR), bookmark("b"), recent=("anatomy", ""))

    assert {"version": 1, **BookmarksTree.from_values(held).to_values()} == held


@mark.parametrize(
    "broken",
    [
        "text",
        {"type": "unknown"},
        {"name": "no type"},
        {"type": "bookmark", "name": "no uid"},
        {"type": "bookmark", "uid": 3, "name": "a number"},
        {"type": "bookmark", "uid": "", "name": "an empty uid"},
        bookmark("a"),
    ],
    ids=["text", "unknown", "no-type", "no-uid", "number-uid", "empty-uid", "second-of-a-record"],
)
def test_a_malformed_item_costs_only_itself(caplog: LogCaptureFixture, broken: Any) -> None:
    """It is dropped and logged, its neighbors and the folder it is in stay.

    **Test steps:**

    * read a folder holding a bookmark, the broken item and another bookmark
    * verify the two bookmarks are there in order, and the log names the drop
    """
    with caplog.at_level(logging.WARNING):
        tree = BookmarksTree.from_values(values(folder("f", bookmark("a"), broken, bookmark("b"))))

    assert outline(tree) == [["f", "a", "b"]]
    assert "was dropped" in caplog.text


def test_items_that_are_no_list_read_as_none() -> None:
    """**Test steps:**

    * read values whose items, and a folder whose children, are not lists
    * verify the tree and the folder are empty
    """
    assert not outline(BookmarksTree.from_values({"items": "text"}))
    assert outline(BookmarksTree.from_values(values({**folder("f"), "children": 3}))) == [["f"]]


def test_a_bookmark_without_a_path_or_name_is_kept() -> None:
    """**Test steps:**

    * read a bookmark holding a uid alone
    * verify it is there with an empty name and path
    """
    found = BookmarksTree.from_values(values({"type": "bookmark", "uid": "a"})).find("a")

    assert found is not None
    assert (found.name, found.path) == ("", "")


def test_a_folder_without_an_id_of_its_own_keeps_its_children_and_reads_alike_twice() -> None:
    """A missing id and one another folder has are replaced, by the same id at every read of the file, so an item named
    in one read is found in the next.

    **Test steps:**

    * read two folders of one id and one without, twice
    * verify the ids are three, none empty, the first the file's, the same both times, and the children are there
    """
    held = values(folder("f", bookmark("a")), folder("f", bookmark("b")), {**folder("", bookmark("c")), "id": None})

    first, second = BookmarksTree.from_values(held), BookmarksTree.from_values(held)

    ids = [folder_id for folder_id, _names in first.folders()]
    assert ids[0] == "f" and len(set(ids)) == 3 and all(ids)
    assert first.uids() == {"a", "b", "c"}
    assert first.to_values() == second.to_values()


@mark.parametrize("unknown", ["gone", 3, None])
def test_an_unknown_recent_folder_is_skipped(unknown: Any) -> None:
    """**Test steps:**

    * read a tree whose recent folders name one that is not there, among others and one twice
    * verify only its folders and the top level are kept, each once
    """
    held = {**values(folder("f")), "recent_folders": [unknown, "f", "", "f"]}

    tree = BookmarksTree.from_values(held)

    assert tree.recent_folders == ["f", ""]
    assert tree.recent_folder == "f"


@mark.parametrize("last_folder, recent", [("f", ["f"]), ("", [""]), ("gone", []), (3, [])])
def test_the_one_last_folder_of_an_earlier_file_reads_as_the_only_recent_one(
    last_folder: Any, recent: list[str]
) -> None:
    """**Test steps:**

    * read a file holding a last folder and no recent ones
    * verify the list is that one, or empty for a folder it does not have
    """
    held = {"version": 1, "last_folder": last_folder, "items": [folder("f")]}

    assert BookmarksTree.from_values(held).recent_folders == recent


def test_only_ten_folders_are_recent() -> None:
    """**Test steps:**

    * use eleven folders in turn, then the last one again
    * verify the ten latest are kept, most recent first, and using the most recent changes nothing
    """
    names = [f"f{number}" for number in range(11)]
    tree = BookmarksTree.from_values(values(*(folder(name) for name in names)))

    for name in names:
        assert tree.use_folder(name)

    assert tree.recent_folders == names[:0:-1]
    assert not tree.use_folder(names[-1])


# endregion

# region reading


def test_the_folders_come_with_the_names_down_to_them(tree: BookmarksTree) -> None:
    """**Test steps:**

    * ask a tree with a nested folder for its folders and records
    * verify each folder's names from the top, and every record
    """
    assert tree.folders() == (("anatomy", ("Anatomy",)), ("heads", ("Anatomy", "Heads")))
    assert tree.uids() == {"a", "b", "c", "d"}


def test_a_name_finds_its_item_and_nothing_else(tree: BookmarksTree) -> None:
    """**Test steps:**

    * name every item and find it again, the top level included
    * verify a gone folder, a gone record, a separator's row past the end or now another's, find nothing
    """
    for found in [tree.root, *tree.walk(tree.root)]:
        assert tree.item(ItemRef.of(found)) is found
    for ref in (
        ItemRef(ItemKind.FOLDER, "gone"),
        ItemRef(ItemKind.BOOKMARK, "gone"),
        ItemRef(ItemKind.SEPARATOR, "gone", 0),
        ItemRef(ItemKind.SEPARATOR, "", 9),
        ItemRef(ItemKind.SEPARATOR, "", 0),
    ):
        assert tree.item(ref) is None


# endregion

# region changing


@mark.parametrize(
    "keys, destination, row, expected",
    [
        (["c"], "anatomy", 0, [["anatomy", "c", "a", ["heads", "b"]], "-", "d"]),
        (["c"], "heads", -1, [["anatomy", "a", ["heads", "b", "c"]], "-", "d"]),
        (["b"], "", 0, ["b", ["anatomy", "a", ["heads"]], "-", "c", "d"]),
        (["d"], "", 0, ["d", ["anatomy", "a", ["heads", "b"]], "-", "c"]),
        (["anatomy"], "", 3, ["-", "c", ["anatomy", "a", ["heads", "b"]], "d"]),
        (["d", "a", "c"], "heads", 0, [["anatomy", ["heads", "a", "c", "d", "b"]], "-"]),
        (["anatomy", "b"], "", -1, ["-", "c", "d", ["anatomy", "a", ["heads", "b"]]]),
        (["c", "d"], "", 1, [["anatomy", "a", ["heads", "b"]], "c", "d", "-"]),
        (["c", "anatomy"], "", 2, ["-", ["anatomy", "a", ["heads", "b"]], "c", "d"]),
    ],
)
def test_a_move_puts_the_items_where_asked_in_their_order(
    tree: BookmarksTree, keys: list[str], destination: str, row: int, expected: list[Any]
) -> None:
    """Within a folder and across folders, one item or several; one beneath another moved one goes with it.

    **Test steps:**

    * move the items to a row of a folder, counted before any leaves
    * verify it says something moved, and the whole tree
    """
    assert tree.move([item(tree, key) for key in keys], folder_of(tree, destination), row)

    assert outline(tree) == expected


@mark.parametrize("row", [2, 3])
def test_a_move_to_its_own_place_changes_nothing(tree: BookmarksTree, row: int) -> None:
    """**Test steps:**

    * move a bookmark before itself and before the item after it
    * verify it says nothing moved and the tree is as it was
    """
    before = outline(tree)

    assert not tree.move([item(tree, "c")], tree.root, row)

    assert outline(tree) == before


@mark.parametrize("destination", ["anatomy", "heads"])
def test_a_folder_never_goes_into_itself_or_beneath(tree: BookmarksTree, destination: str) -> None:
    """The move is refused whole: a bookmark moved with the folder stays too.

    **Test steps:**

    * move a folder and a bookmark into the folder or one beneath it
    * verify nothing moved
    """
    before = outline(tree)

    assert not tree.move([item(tree, "anatomy"), item(tree, "d")], folder_of(tree, destination))

    assert outline(tree) == before


def test_a_removed_folder_takes_what_it_holds_and_the_recent_folder(tree: BookmarksTree) -> None:
    """**Test steps:**

    * make the inner folder the recent one, and remove the outer folder and a bookmark in it
    * verify both are gone, the recent folder is the top level, and removing nothing says so
    """
    tree.use_folder("heads")

    assert tree.remove([item(tree, "anatomy"), item(tree, "a")])

    assert outline(tree) == ["-", "c", "d"]
    assert not tree.recent_folders
    assert not tree.remove([])
    assert not tree.remove([tree.root])


def test_a_removal_elsewhere_keeps_the_recent_folder(tree: BookmarksTree) -> None:
    """**Test steps:**

    * make the inner folder the recent one and remove a bookmark
    * verify it still is
    """
    tree.use_folder("heads")

    tree.remove([item(tree, "c")])

    assert tree.recent_folder == "heads"


def test_a_rename_and_a_path_change_only_what_differs(tree: BookmarksTree) -> None:
    """**Test steps:**

    * rename a folder and set a bookmark's path, each twice
    * verify the first of each changed it and the second did not
    * verify a separator, the top level and a bookmark in no tree are refused
    """
    found = tree.find("a")
    assert found is not None
    assert tree.rename(item(tree, "heads"), "Skulls")
    assert not tree.rename(item(tree, "heads"), "Skulls")
    assert tree.set_path(found, "D:/a.rehu")
    assert not tree.set_path(found, "D:/a.rehu")
    assert found.path == "D:/a.rehu"

    separator = tree.root.children[1]
    assert isinstance(separator, Separator)
    assert not tree.rename(separator, "text")
    assert not tree.rename(tree.root, "text")
    assert not tree.set_path(Bookmark(uid="z"), "D:/z.rehu")


# endregion
