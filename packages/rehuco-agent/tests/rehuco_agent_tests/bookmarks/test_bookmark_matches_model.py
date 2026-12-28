"""Tests for BookmarkMatchesModel: what a search found, as one flat list over the bookmarks' own model (#786).

Every model here is watched by a ``QAbstractItemModelTester``, as ``test_bookmarks_tree_model``'s are."""

import json
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

from PySide6.QtCore import QItemSelectionModel, QModelIndex, Qt
from PySide6.QtTest import QAbstractItemModelTester
from pytest import fixture, mark
from pytestqt.qtbot import QtBot
from rehuco_agent.bookmarks.bookmark_matches_model import BookmarkMatchesModel
from rehuco_agent.bookmarks.bookmarks_store import BookmarksStore
from rehuco_agent.bookmarks.bookmarks_tree_model import BookmarksTreeModel
from rehuco_agent.settings.identity_settings import shared_identity_settings
from rehuco_agent.settings.root_catalog_settings import RootCatalogSettings
from rehuco_core import RehucoFile
from rehuco_core.bookmarks import ItemKind, ItemRef

from rehuco_agent_tests.bookmarks_isolation import user_bookmarks_path
from rehuco_agent_tests.conftest import MemoryStateFiles
from rehuco_agent_tests.delete_at_teardown import DeleteAtTeardown

from .test_bookmarks_tree_model import TESTER_FINDING
from .trees import SEPARATOR, bookmark, folder, values


@fixture(name="store")
def fixture_store(delete_at_teardown: DeleteAtTeardown, state_files: MemoryStateFiles) -> BookmarksStore:
    """A store over two bookmarks in folders and three at the top level.

    :param delete_at_teardown: deletes it.
    :param state_files: where its file is.
    :returns: the store.
    """
    catalog = RehucoFile.new()
    inner = folder("anatomy", bookmark("a"), folder("heads", bookmark("b")))
    items = values(inner, SEPARATOR, *(bookmark(uid) for uid in "cde"))
    state_files.files[user_bookmarks_path(catalog.rehuco_id)] = json.dumps(items)  # pylint: disable=unsupported-assignment-operation
    store = delete_at_teardown(BookmarksStore(delete_at_teardown(RootCatalogSettings()), shared_identity_settings()))
    store.open_catalog(catalog)
    return store


@fixture(name="tree_model")
def fixture_tree_model(store: BookmarksStore) -> BookmarksTreeModel:
    """The bookmarks' own model, every record held.

    :param store: the store.
    :returns: the model.
    """
    return BookmarksTreeModel(store, lambda _uid: True, store)


@fixture(name="model")
def fixture_model(qtlog: Any, tree_model: BookmarksTreeModel) -> Iterator[BookmarkMatchesModel]:
    """The list, watched for announcements that do not match its rows.

    :param qtlog: pytest-qt's log.
    :param tree_model: the model it is over.
    :yields: the model, empty.
    """
    model = BookmarkMatchesModel(tree_model, tree_model)
    tester = QAbstractItemModelTester(model, QAbstractItemModelTester.FailureReportingMode.Warning, model)
    yield model
    assert tester.model() is model
    assert [record.message for record in qtlog.records if record.message.startswith(TESTER_FINDING)] == []


def show(model: BookmarkMatchesModel, store: BookmarksStore, uids: Sequence[str]) -> None:
    """List bookmarks.

    :param model: the list.
    :param store: where they are.
    :param uids: which, in order.
    """
    found = [store.find(uid) for uid in uids]
    model.show_matches([each for each in found if each is not None])


def names(model: BookmarkMatchesModel) -> list[str]:
    """What the list shows, by name.

    :param model: the list.
    :returns: the names.
    """
    return [model.index(row, 0).data() for row in range(model.rowCount())]


@mark.parametrize(
    "before, after",
    [
        ("", "abc"),
        ("abc", ""),
        ("abc", "abc"),
        ("ac", "abcd"),
        ("bd", "abcde"),
        ("abcde", "bd"),
        ("abc", "cab"),
        ("abcd", "dbea"),
        ("ab", "cd"),
    ],
)
def test_the_list_goes_from_one_search_to_the_next_without_a_reset(
    qtbot: QtBot, model: BookmarkMatchesModel, store: BookmarksStore, before: str, after: str
) -> None:
    """**Test steps:**

    * show some bookmarks, select them all, and show others
    * verify the names, that nothing was reset, and that those in both are still selected
    """
    show(model, store, before)
    selection = QItemSelectionModel(model)
    for row in range(model.rowCount()):
        selection.select(model.index(row, 0), QItemSelectionModel.SelectionFlag.Select)

    with qtbot.assertNotEmitted(model.modelReset):
        show(model, store, after)

    assert names(model) == list(after.upper())
    kept = {index.data() for index in selection.selectedIndexes()}
    assert kept == set(before.upper()) & set(after.upper())


def test_a_row_is_the_trees_own(
    model: BookmarkMatchesModel, tree_model: BookmarksTreeModel, store: BookmarksStore
) -> None:
    """**Test steps:**

    * show a bookmark in a folder, and map it to the tree's row and back, in another column too
    * verify both, that a bookmark not shown, a folder and no row map to nothing, and that the header is the tree's
    * rename it through the list, and verify the store has the name
    """
    assert model.headerData(1, Qt.Orientation.Horizontal) == tree_model.headerData(1, Qt.Orientation.Horizontal)
    show(model, store, "b")
    index = model.index(0, 1)

    source = model.mapToSource(index)
    assert tree_model.item_at(source) is store.find("b") and source.column() == 1
    assert model.mapFromSource(source) == index
    for other in (store.find("c"), store.tree.folder("heads")):
        assert other is not None
        assert not model.mapFromSource(tree_model.index_of(other)).isValid()
    assert not model.mapToSource(QModelIndex()).isValid()
    assert model.columnCount() == tree_model.columnCount()

    assert model.setData(model.index(0, 0), "Renamed")
    renamed = store.find("b")
    assert renamed is not None and renamed.name == "Renamed" == model.index(0, 0).data()


def test_a_bookmark_leaves_the_list_with_the_tree(model: BookmarkMatchesModel, store: BookmarksStore) -> None:
    """**Test steps:**

    * show every bookmark, and delete one at the top level, the separator, and a folder holding two
    * verify what is left each time
    * move one into a folder made now, and verify it is still listed
    * open another catalog, and verify the list is empty
    """
    show(model, store, "abcde")

    store.delete([ItemRef(ItemKind.BOOKMARK, "d")])
    assert names(model) == ["A", "B", "C", "E"]
    store.delete([ItemRef(ItemKind.SEPARATOR, separator_key(store))])
    assert names(model) == ["A", "B", "C", "E"]
    store.delete([ItemRef(ItemKind.FOLDER, "anatomy")])
    assert names(model) == ["C", "E"]

    folder_id = store.create_folder("New")
    assert folder_id is not None and store.move([ItemRef(ItemKind.BOOKMARK, "c")], folder_id)
    assert names(model) == ["C", "E"]

    store.open_catalog(RehucoFile.new())
    assert not names(model)


def separator_key(store: BookmarksStore) -> str:
    """The key of the only separator.

    :param store: the bookmarks.
    :returns: the key.
    """
    refs = (ItemRef.of(item) for item in store.tree.root.children)
    return next(ref.key for ref in refs if ref.kind is ItemKind.SEPARATOR)


def test_a_change_of_the_trees_cells_redraws_the_rows_shown(
    qtbot: QtBot, model: BookmarkMatchesModel, tree_model: BookmarksTreeModel, store: BookmarksStore
) -> None:
    """**Test steps:**

    * have the tree's cells drawn anew with nothing listed, and verify nothing is said
    * list two bookmarks, set one's path, and verify every row listed is drawn anew
    """
    with qtbot.assertNotEmitted(model.dataChanged):
        tree_model.refresh_held()

    show(model, store, "ab")
    with qtbot.waitSignal(model.dataChanged) as changed:
        store.set_path("a", Path("T:/moved/info.rehu"))

    assert changed.args is not None
    top_left, bottom_right, _roles = changed.args
    assert (top_left.row(), top_left.column()) == (0, 0)
    assert (bottom_right.row(), bottom_right.column()) == (1, model.columnCount() - 1)
