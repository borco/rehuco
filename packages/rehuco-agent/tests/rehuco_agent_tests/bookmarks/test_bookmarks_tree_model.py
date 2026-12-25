"""Tests for BookmarksTreeModel: the open catalog's bookmarks as a Qt tree (#780, #781).

Every model here is watched by a ``QAbstractItemModelTester``, which checks each announcement against the rows; what it
finds is a warning, read back from pytest-qt's log as the test ends.
"""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Final

from PySide6.QtCore import QMimeData, QModelIndex, QPersistentModelIndex, Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QAbstractItemModelTester
from PySide6.QtWidgets import QAbstractItemView, QTreeView
from pytest import fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.bookmarks.bookmarks_store import BookmarksStore
from rehuco_agent.bookmarks.bookmarks_tree_model import (
    BOOKMARKS_MIME_TYPE,
    COLUMN_COUNT,
    FIRST_RECORD_COLUMN,
    KIND_ROLE,
    TOP_ROW_NAME,
    BookmarksTreeModel,
)
from rehuco_agent.fields.colors import ERROR_COLOR
from rehuco_agent.rehuco.catalog_table_model import COLUMNS, CatalogColumn
from rehuco_agent.settings import state_file
from rehuco_agent.settings.identity_settings import shared_identity_settings
from rehuco_agent.settings.root_catalog_settings import RootCatalogSettings
from rehuco_core import RehucoFile
from rehuco_core.bookmarks import ItemKind, ItemRef

from rehuco_agent_tests.bookmarks_isolation import user_bookmarks_path
from rehuco_agent_tests.conftest import MemoryStateFiles
from rehuco_agent_tests.delete_at_teardown import DeleteAtTeardown

from .trees import SEPARATOR, bookmark, folder, values

MOVE: Final = Qt.DropAction.MoveAction
TESTER_FINDING: Final = "FAIL!"
"""What each warning of the tester starts with."""


@fixture(name="store")
def store_fixture(delete_at_teardown: DeleteAtTeardown, state_files: MemoryStateFiles) -> BookmarksStore:
    """A store over a folder in a folder, a separator and bookmarks.

    :param delete_at_teardown: deletes it.
    :param state_files: where its file is.
    :returns: the store.
    """
    catalog = RehucoFile.new()
    state_files.files[user_bookmarks_path(catalog.rehuco_id)] = json.dumps(  # pylint: disable=unsupported-assignment-operation
        values(
            folder("anatomy", bookmark("a"), folder("heads", bookmark("b"))), SEPARATOR, bookmark("c"), bookmark("d")
        )
    )
    store = delete_at_teardown(BookmarksStore(delete_at_teardown(RootCatalogSettings()), shared_identity_settings()))
    store.open_catalog(catalog)
    return store


@fixture(name="missing")
def missing_fixture() -> set[str]:
    """The records the open catalog does not hold, for a test to change.

    :returns: their ids.
    """
    return set()


@fixture(name="asked")
def asked_fixture() -> list[str]:
    """The records the resolver was asked about, in order.

    :returns: their ids.
    """
    return []


@fixture(name="model")
def model_fixture(
    qtlog: Any, store: BookmarksStore, missing: set[str], asked: list[str]
) -> Iterator[BookmarksTreeModel]:
    """The model, watched for announcements that do not match its rows.

    :param qtlog: pytest-qt's log.
    :param store: the store it shows.
    :param missing: the records its resolver says are not held.
    :param asked: what its resolver was asked.
    :returns: the model.
    """

    def holds(uid: str) -> bool:
        """Note the question, and answer it.

        :param uid: the record asked about.
        :returns: whether it is not one of ``missing``.
        """
        asked.append(uid)
        return uid not in missing

    model = BookmarksTreeModel(store, holds, store)
    tester = QAbstractItemModelTester(model, QAbstractItemModelTester.FailureReportingMode.Warning, model)
    asked.clear()
    yield model
    assert tester.model() is model
    assert [record.message for record in qtlog.records if record.message.startswith(TESTER_FINDING)] == []


def at(model: BookmarksTreeModel, *rows: int) -> QModelIndex:
    """A row by its place under the top one.

    :param model: the model.
    :param rows: the row at each level down to it; none for the top row itself.
    :returns: its index.
    """
    index = model.index(0, 0)
    for row in rows:
        index = model.index(row, 0, index)
    return index


def shown(model: BookmarksTreeModel, parent: QModelIndex | None = None) -> list[Any]:
    """The names a view would show, as nested lists; ``None`` for a separator.

    :param model: the model.
    :param parent: the row to start from; the top row by default.
    :returns: the names.
    """
    above = parent or at(model)
    names: list[Any] = []
    for row in range(model.rowCount(above)):
        index = model.index(row, 0, above)
        is_folder = index.data(KIND_ROLE) == ItemKind.FOLDER
        names.append([index.data(), *shown(model, index)] if is_folder else index.data())
    return names


def test_the_rows_are_the_tree(model: BookmarksTreeModel) -> None:
    """**Test steps:**

    * read the names, the kinds, the header, the top row and a row's item back
    * verify them, that a row leads back to its item, and an index of nothing says nothing
    """
    assert shown(model) == [["Anatomy", "A", ["Heads", "B"]], None, "C", "D"]
    assert [at(model, row).data(KIND_ROLE) for row in range(3)] == [
        ItemKind.FOLDER,
        ItemKind.SEPARATOR,
        ItemKind.BOOKMARK,
    ]
    assert model.headerData(0, Qt.Orientation.Horizontal) == "Name"
    assert model.headerData(0, Qt.Orientation.Vertical) is None
    assert model.rowCount() == 1
    assert at(model).data() == TOP_ROW_NAME == at(model).data(Qt.ItemDataRole.EditRole)
    assert at(model).data(KIND_ROLE) == ItemKind.FOLDER
    assert not at(model).parent().isValid()
    inner = at(model, 0, 1, 0)
    item = model.item_at(inner)
    assert item is not None
    assert model.index_of(item) == inner
    assert inner.parent() == at(model, 0, 1)
    assert model.data(QModelIndex()) is None


def test_only_folders_take_a_drop_and_separators_have_no_name_to_edit(model: BookmarksTreeModel) -> None:
    """**Test steps:**

    * read the flags of a folder, a separator, a bookmark, another column, the top row and no row
    * verify each can be selected and dragged but the top row, which can be edited and dropped on, and only by name
    """
    every = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsDragEnabled
    editable, droppable = Qt.ItemFlag.ItemIsEditable, Qt.ItemFlag.ItemIsDropEnabled
    for index, can_edit, can_drop in (
        (at(model, 0), True, True),
        (at(model, 1), False, False),
        (at(model, 2), True, False),
    ):
        flags = model.flags(index)
        assert flags & every == every
        assert bool(flags & editable) is can_edit
        assert bool(flags & droppable) is can_drop
    assert not model.flags(at(model, 2).siblingAtColumn(1)) & editable
    assert model.flags(at(model)) == Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | droppable
    assert model.flags(QModelIndex()) == Qt.ItemFlag.NoItemFlags


def test_a_name_is_edited_through_the_store(model: BookmarksTreeModel, store: BookmarksStore) -> None:
    """**Test steps:**

    * edit a bookmark's name, then the same again, a blank one, another role, a separator, the top row and no row
    * verify the first alone is taken, and the store and the row have it
    """
    assert model.setData(at(model, 2), "Renamed")
    assert not model.setData(at(model, 2), "Renamed")
    assert not model.setData(at(model, 2), " ")
    assert not model.setData(at(model), "x")
    assert not model.setData(at(model, 2), "x", Qt.ItemDataRole.ToolTipRole)
    assert not model.setData(at(model, 1), "x")
    assert not model.setData(QModelIndex(), "x")

    found = store.find("c")
    assert found is not None and found.name == "Renamed" == at(model, 2).data()


def test_the_rows_follow_every_change_of_the_store(model: BookmarksTreeModel, store: BookmarksStore) -> None:
    """The tester checks each announcement, and a row a view holds stays on its item.

    **Test steps:**

    * hold a row, then add, make a folder, move across folders, and delete through the store
    * redraw over an empty folder, and ask for rows that are not there
    * verify the rows after them, and that the row held is still its bookmark's
    * open another catalog, and verify the rows are gone
    """
    held = QPersistentModelIndex(at(model, 0, 1, 0))

    store.add("e", "E", user_bookmarks_path(RehucoFile.new().rehuco_id))
    store.create_folder("New", "heads", 0)
    assert model.dropMimeData(model.mimeData([at(model, 2), at(model, 0, 0)]), MOVE, 0, 0, at(model, 0, 0)) is False
    assert model.dropMimeData(model.mimeData([at(model, 2), at(model, 0, 0)]), MOVE, 1, 0, at(model, 0, 1))

    assert shown(model) == [["Anatomy", ["Heads", ["New"], "A", "C", "B"]], None, "D", "E"]
    assert held.data() == "B"
    assert store.delete([ItemRef(ItemKind.BOOKMARK, "e")])
    assert shown(model) == [["Anatomy", ["Heads", ["New"], "A", "C", "B"]], None, "D"]
    model.refresh_held()  # an empty folder has no row to redraw
    assert not model.index(9, 0, at(model)).isValid()
    assert not model.index(0, 0, at(model, 1)).isValid()
    store.open_catalog(RehucoFile.new())
    assert not shown(model)


# region drag and drop


@mark.parametrize(
    "dragged, parent, row, expected",
    [
        ([(3,)], (), 0, ["D", ["Anatomy", "A", ["Heads", "B"]], None, "C"]),
        ([(0,)], (), 4, [None, "C", "D", ["Anatomy", "A", ["Heads", "B"]]]),
        ([(1,)], (0, 1), -1, [["Anatomy", "A", ["Heads", "B", None]], "C", "D"]),
        ([(0, 1, 0)], (), -1, [["Anatomy", "A", ["Heads"]], None, "C", "D", "B"]),
        ([(2,), (3,)], (0,), 1, [["Anatomy", "A", "C", "D", ["Heads", "B"]], None]),
    ],
    ids=["up", "folder-to-end", "separator-onto-folder", "out-to-the-top", "two-into-a-folder"],
)
def test_a_drop_moves_the_rows(
    model: BookmarksTreeModel,
    dragged: list[tuple[int, ...]],
    parent: tuple[int, ...],
    row: int,
    expected: list[Any],
) -> None:
    """Between rows, or onto a folder, which puts them at its end.

    **Test steps:**

    * drop dragged rows at a place
    * verify it was allowed and taken, and the rows after it
    """
    data = model.mimeData([at(model, *place) for place in dragged])

    assert data.formats() == [BOOKMARKS_MIME_TYPE] == model.mimeTypes()
    assert model.canDropMimeData(data, MOVE, row, 0, at(model, *parent))
    assert model.dropMimeData(data, MOVE, row, 0, at(model, *parent))

    assert shown(model) == expected


def test_nothing_is_dropped_beside_the_top_row(model: BookmarksTreeModel) -> None:
    """**Test steps:**

    * drop a bookmark above the top row
    * verify it is refused
    """
    data = model.mimeData([at(model, 2)])

    assert not model.canDropMimeData(data, MOVE, 0, 0, QModelIndex())
    assert not model.dropMimeData(data, MOVE, 0, 0, QModelIndex())


@mark.parametrize("parent", [(0,), (0, 1), (2,)], ids=["itself", "beneath-itself", "a-bookmark"])
def test_a_drop_that_cannot_be_is_refused(model: BookmarksTreeModel, parent: tuple[int, ...]) -> None:
    """**Test steps:**

    * drop a folder onto itself, a folder beneath it, and a bookmark
    * verify each is refused before and at the drop, and the rows are as they were
    """
    before = shown(model)
    data = model.mimeData([at(model, 0)])

    assert not model.canDropMimeData(data, MOVE, -1, 0, at(model, *parent))
    assert not model.dropMimeData(data, MOVE, -1, 0, at(model, *parent))

    assert shown(model) == before


def test_only_the_models_own_rows_are_moved_and_never_copied(model: BookmarksTreeModel) -> None:
    """**Test steps:**

    * offer text, and the model's own rows as a copy
    * verify both are refused, and moving is the one action
    """
    text = QMimeData()
    text.setText("a.rehu")

    assert not model.canDropMimeData(text, MOVE, 0, 0, at(model))
    assert not model.canDropMimeData(model.mimeData([at(model, 2)]), Qt.DropAction.CopyAction, 0, 0, at(model))
    assert model.supportedDropActions() == MOVE


def test_a_drop_that_cannot_be_written_moves_nothing(mocker: MockerFixture, model: BookmarksTreeModel) -> None:
    """**Test steps:**

    * make the write fail and drop a row elsewhere
    * verify it was not taken and the rows are as they were
    """
    before = shown(model)
    mocker.patch.object(state_file, "write_state_file", return_value=False)

    assert not model.dropMimeData(model.mimeData([at(model, 3)]), MOVE, 0, 0, at(model))

    assert shown(model) == before


def test_a_drag_of_a_whole_row_carries_it_once(model: BookmarksTreeModel) -> None:
    """A view drags every cell of a row.

    **Test steps:**

    * make a drag of two cells of a bookmark and one of another
    * verify it carries the two bookmarks
    """
    row = at(model, 2)

    data = model.mimeData([row, row.siblingAtColumn(3), at(model, 3)])

    assert json.loads(bytes(data.data(BOOKMARKS_MIME_TYPE).data())) == [["bookmark", "c", 0], ["bookmark", "d", 0]]


def test_a_views_clean_up_after_a_drag_takes_nothing(qtbot: QtBot, model: BookmarksTreeModel) -> None:
    """A view removes the rows it dragged once they were dropped as a move; here the drop has moved them.

    **Test steps:**

    * select a row in a view that moves its own rows, drop it into a folder, and ask for the row's removal as the view
      does after its drag
    * verify the removal is refused and every row is there once
    """
    view = QTreeView()
    qtbot.addWidget(view)
    view.setModel(model)
    view.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
    view.setCurrentIndex(at(model, 3))
    assert model.dropMimeData(model.mimeData([at(model, 3)]), MOVE, -1, 0, at(model, 0, 1))

    current = view.currentIndex()
    assert not model.removeRows(current.row(), 1, current.parent())

    assert current.data() == "D"
    assert shown(model) == [["Anatomy", "A", ["Heads", "B", "D"]], None, "C"]


# endregion

# region the records the catalog does not hold


def test_a_record_not_held_is_red_with_its_path_and_a_row_like_any_other(
    model: BookmarksTreeModel, missing: set[str]
) -> None:
    """**Test steps:**

    * say one record is not held, and read its color, tooltip and flags beside a held one's and a folder's
    * verify only it is red and shows its path, and its flags are the held one's
    """
    missing.add("c")

    red = at(model, 2)
    assert red.data(Qt.ItemDataRole.ForegroundRole).color() == QColor(ERROR_COLOR)
    assert red.data(Qt.ItemDataRole.ToolTipRole) == str(Path("T:/c/info.rehu"))
    for index in (at(model, 0), at(model, 1), at(model, 3)):
        assert index.data(Qt.ItemDataRole.ForegroundRole) is None
        assert index.data(Qt.ItemDataRole.ToolTipRole) is None
    assert model.flags(red) == model.flags(at(model, 3))


def test_the_catalog_is_asked_once_until_it_is_said_to_have_changed(
    model: BookmarksTreeModel, missing: set[str], asked: list[str]
) -> None:
    """A view asks at every paint, and each question reads the cache.

    **Test steps:**

    * read a nested row's color twice after its record stopped being held unannounced
    * refresh, and verify every row at each level was announced as redrawn and the row is red
    """
    model.refresh_held()
    nested = at(model, 0, 1, 0)
    asked.clear()
    assert nested.data(Qt.ItemDataRole.ForegroundRole) is None
    missing.add("b")
    assert nested.data(Qt.ItemDataRole.ForegroundRole) is None
    assert asked == ["b"]

    redrawn: list[tuple[Any, int, int, int]] = []
    model.dataChanged.connect(
        lambda top, bottom, _roles: redrawn.append((top.parent().data(), top.row(), bottom.row(), bottom.column()))
    )
    model.refresh_held()

    last = COLUMN_COUNT - 1
    assert redrawn == [(TOP_ROW_NAME, 0, 3, last), ("Anatomy", 0, 1, last), ("Heads", 0, 0, last)]
    assert nested.data(Qt.ItemDataRole.ForegroundRole) is not None


def test_with_no_resolver_no_row_is_red(store: BookmarksStore) -> None:
    """**Test steps:**

    * build a model with no resolver
    * verify a bookmark has no color
    """
    assert at(BookmarksTreeModel(store, parent=store), 2).data(Qt.ItemDataRole.ForegroundRole) is None


# endregion

# region the browsers' columns


def test_the_browsers_columns_are_filled_for_a_bookmark_alone(store: BookmarksStore) -> None:
    """**Test steps:**

    * build a model whose cells say their record and column, but none for the server
    * verify a bookmark's row is filled and aligned as the browsers' is, an empty value is none, and a folder's, a
      separator's and the top row's say nothing
    * verify every column is titled as the browsers' is, all of theirs but the Bookmark
    """

    def cell(uid: str, column: CatalogColumn) -> object:
        """Say what was asked.

        :param uid: the record.
        :param column: the column.
        :returns: the two; empty for the server.
        """
        return "" if column is CatalogColumn.SERVER else (uid, column)

    model = BookmarksTreeModel(store, parent=store, cell=cell)
    title, size, server = (
        FIRST_RECORD_COLUMN + column for column in (CatalogColumn.TITLE, CatalogColumn.SIZE, CatalogColumn.SERVER)
    )
    bookmarked = at(model, 2)

    assert bookmarked.siblingAtColumn(title).data() == ("c", CatalogColumn.TITLE)
    assert bookmarked.siblingAtColumn(title).data(Qt.ItemDataRole.TextAlignmentRole) is None
    assert Qt.AlignmentFlag.AlignRight in bookmarked.siblingAtColumn(size).data(Qt.ItemDataRole.TextAlignmentRole)
    assert bookmarked.siblingAtColumn(server).data() is None
    for index in (at(model), at(model, 0), at(model, 1)):
        assert index.siblingAtColumn(title).data() is None
    titles = [
        model.headerData(section, Qt.Orientation.Horizontal) for section in range(FIRST_RECORD_COLUMN, COLUMN_COUNT)
    ]
    assert titles == [spec.title for column, spec in COLUMNS.items() if column is not CatalogColumn.BOOKMARK]


def test_without_cells_the_browsers_columns_are_empty(store: BookmarksStore) -> None:
    """**Test steps:**

    * build a model with no cells
    * verify a bookmark's title column is empty
    """
    index = at(BookmarksTreeModel(store, parent=store), 2)

    assert index.siblingAtColumn(FIRST_RECORD_COLUMN + CatalogColumn.TITLE).data() is None


# endregion
