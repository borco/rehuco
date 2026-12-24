"""Tests for the Bookmarks dock's search line, and the flat list that takes the folder's place while it holds text
(#786)."""

from typing import Any

from PySide6.QtCore import QModelIndex, QPoint, Qt
from PySide6.QtWidgets import QLineEdit, QMenu, QStackedWidget, QTreeView
from pytest import mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.bookmarks import bookmark_commands
from rehuco_agent.bookmarks.bookmarks_tree import ItemKind, ItemRef
from rehuco_agent.bookmarks.bookmarks_tree_model import FIRST_RECORD_COLUMN
from rehuco_agent.rehuco.catalog_table_model import CatalogColumn
from rehuco_agent.rehuco.search_line import GRAMMAR_HELP, PROBLEMS_ACTION_NAME
from rehuco_core import RehucoFile

from .dock_parts import WAIT_MS, DockParts, fixture_parts  # noqa: F401  # pylint: disable=unused-import
from .fake_catalog import catalog_row
from .trees import outline

ALL_ROWS = ["Anatomy", None, "C", "D"]
"""What the top level shows."""


def search_edit(parts: DockParts) -> QLineEdit:
    """The dock's search line.

    :param parts: the dock.
    :returns: the line.
    """
    return parts.part(QLineEdit, "search_edit")


def matches_view(parts: DockParts) -> QTreeView:
    """The list of what a search found.

    :param parts: the dock.
    :returns: the view.
    """
    return parts.part(QTreeView, "matches_view")


def search(qtbot: QtBot, parts: DockParts, text: str) -> None:
    """Type a search in place of the one there, and press Enter.

    :param qtbot: pytest-qt fixture.
    :param parts: the dock.
    :param text: the text.
    """
    edit = search_edit(parts)
    edit.selectAll()
    qtbot.keyClick(edit, Qt.Key.Key_Delete)
    qtbot.keyClicks(edit, text)
    qtbot.keyClick(edit, Qt.Key.Key_Return)


def found(parts: DockParts) -> list[str] | None:
    """What the search found, by name.

    :param parts: the dock.
    :returns: the names, or ``None`` while the folder is shown instead.
    """
    view = matches_view(parts)
    if parts.part(QStackedWidget, "list_stack").currentWidget() is not view:
        return None
    model = view.model()
    return [model.index(row, 0).data() for row in range(model.rowCount())]


def is_marked(parts: DockParts) -> bool:
    """Whether the line shows its problem marker.

    :param parts: the dock.
    :returns: whether it does.
    """
    [marker] = [action for action in search_edit(parts).actions() if action.objectName() == PROBLEMS_ACTION_NAME]
    return marker.isVisible()


# region what is found


def test_a_search_lists_the_bookmarks_of_every_folder_flat(qtbot: QtBot, parts: DockParts) -> None:
    """**Test steps:**

    * type a word every held record's title has, and verify all are listed in the tree's order once it settles, their
      folders not among them
    * empty the line, and verify the folder is shown again
    """
    qtbot.keyClicks(search_edit(parts), "title")
    assert found(parts) is None
    qtbot.waitUntil(lambda: found(parts) == ["A", "B", "C"], timeout=WAIT_MS)

    search(qtbot, parts, "")
    assert found(parts) is None and parts.names == ALL_ROWS


def test_a_bookmark_not_in_the_catalog_is_found_by_its_name_and_its_path(qtbot: QtBot, parts: DockParts) -> None:
    """**Test steps:**

    * rename the bookmark whose record the catalog does not hold
    * verify it is found by its name and by its path, and drawn as not held
    """
    parts.store.rename(ItemRef(ItemKind.BOOKMARK, "d"), "Lost one")

    for text in ("lost", "in:path d/info"):
        search(qtbot, parts, text)
        assert found(parts) == ["Lost one"]

    index = matches_view(parts).model().index(0, 0)
    assert index.data(Qt.ItemDataRole.ForegroundRole) is not None


@mark.parametrize("text", ["bookmark:yes", "bookmark:YES"])
def test_the_implied_token_typed_out_changes_nothing(qtbot: QtBot, parts: DockParts, text: str) -> None:
    """**Test steps:**

    * type the token alone, and beside a word
    * verify every bookmark is listed, then those the word finds, with no problem marked
    """
    search(qtbot, parts, text)
    assert found(parts) == ["A", "B", "C", "D"]
    search(qtbot, parts, f"title {text}")
    assert found(parts) == ["A", "B", "C"]
    assert not is_marked(parts)


@mark.parametrize("text", ["bookmark:no", "title bookmark:no"])
def test_asking_for_the_others_marks_the_line_and_lists_nothing(qtbot: QtBot, parts: DockParts, text: str) -> None:
    """**Test steps:**

    * type the other value, alone or beside a word that finds something
    * verify the line is marked with why, over an empty list
    * replace it with the word alone, and verify the mark is gone and what it finds is listed
    """
    search(qtbot, parts, text)
    assert found(parts) == []
    assert is_marked(parts)
    assert "every result is bookmark:yes" in search_edit(parts).toolTip()

    search(qtbot, parts, "title")
    assert found(parts) == ["A", "B", "C"]
    assert not is_marked(parts) and search_edit(parts).toolTip() == GRAMMAR_HELP


def test_a_value_the_token_cannot_have_is_marked_and_the_rest_applies(qtbot: QtBot, parts: DockParts) -> None:
    """**Test steps:**

    * type a word and the token with neither value
    * verify the line is marked, and what the word finds is listed
    """
    search(qtbot, parts, "title bookmark:maybe")

    assert is_marked(parts)
    assert found(parts) == ["A", "B", "C"]


def test_the_list_follows_the_bookmarks_and_the_catalog(qtbot: QtBot, parts: DockParts) -> None:
    """**Test steps:**

    * search by a word in titles, delete one bookmark, and verify it is gone from the list
    * have the catalog hold the record it did not, and verify its bookmark is listed
    """
    search(qtbot, parts, "title")
    assert parts.store.delete([ItemRef(ItemKind.BOOKMARK, "a")])
    assert found(parts) == ["B", "C"]

    parts.catalog.rows = {**parts.catalog.rows, "d": [catalog_row("d")]}
    parts.catalog.rows_changed.emit(None)
    qtbot.waitUntil(lambda: found(parts) == ["B", "C", "D"], timeout=WAIT_MS)


# endregion

# region what can be done with it


def select_match(parts: DockParts, *rows: int) -> None:
    """Select rows of what was found.

    :param parts: the dock.
    :param rows: which.
    """
    view = matches_view(parts)
    selection = view.selectionModel()
    selection.clear()
    for row in rows:
        flags = selection.SelectionFlag.Select | selection.SelectionFlag.Rows
        selection.setCurrentIndex(view.model().index(row, 0), flags)


def test_a_bookmark_found_is_opened_detailed_and_deleted_from_the_list(qtbot: QtBot, parts: DockParts) -> None:
    """**Test steps:**

    * search, and verify the details pane is empty with nothing selected
    * select a bookmark, and verify the pane shows it; select two, and verify it counts them
    * double-click one, and open another by its command, and verify both open
    * delete one by its command, and verify the tree has it no more
    """
    search(qtbot, parts, "title")
    view = matches_view(parts)
    assert parts.page == "empty_page"

    select_match(parts, 1)
    assert parts.page == "bookmark_page" and parts.name_edit.text() == "B"
    select_match(parts, 0, 1)
    assert parts.page == "count_page"

    view.doubleClicked.emit(view.model().index(1, 0))
    select_match(parts, 2)
    parts.action(view, "Open").trigger()
    assert [call.args for call in parts.open_bookmark.call_args_list] == [("b",), ("c",)]

    parts.action(view, "Delete").trigger()
    assert parts.store.find("c") is None and found(parts) == ["A", "B"]


def test_the_menu_offers_no_folder_and_no_separator(qtbot: QtBot, parts: DockParts, mocker: MockerFixture) -> None:
    """**Test steps:**

    * right-click the list of what was found
    * verify the menu holds Open, Rename and Delete alone
    """
    shown: list[list[str]] = []

    class RecordingMenu(QMenu):
        """Notes its entries instead of running a modal loop."""

        def exec(self, *_args: Any) -> None:  # type: ignore[override]
            """Note what would have been shown."""
            shown.append([action.text().replace("&", "") for action in self.actions()])

    mocker.patch.object(bookmark_commands, "QMenu", RecordingMenu)
    search(qtbot, parts, "title")

    matches_view(parts).customContextMenuRequested.emit(QPoint(5, 5))

    assert shown == [["Open", "Rename...", "Delete"]]


def test_a_bookmark_renamed_in_the_list_leaves_it_when_it_matches_no_more(qtbot: QtBot, parts: DockParts) -> None:
    """**Test steps:**

    * rename a bookmark, search by the name, and press F2 on it
    * type another name and press Enter, and verify the bookmark has it and the list is empty
    """
    parts.store.rename(ItemRef(ItemKind.BOOKMARK, "d"), "Lost")
    parts.dock.show()
    parts.dock.activateWindow()
    search(qtbot, parts, "lost")
    view = matches_view(parts)
    view.setFocus()
    qtbot.waitUntil(view.hasFocus, timeout=WAIT_MS)
    select_match(parts, 0)

    qtbot.keyClick(view, Qt.Key.Key_F2)
    editor = view.viewport().findChild(QLineEdit)
    assert editor is not None
    editor.setText("Kept")
    qtbot.keyClick(editor, Qt.Key.Key_Return)

    qtbot.waitUntil(lambda: found(parts) == [], timeout=WAIT_MS)
    renamed = parts.store.find("d")
    assert renamed is not None and renamed.name == "Kept"


def test_a_row_found_is_dragged_into_a_folder_and_the_list_takes_no_drop(qtbot: QtBot, parts: DockParts) -> None:
    """**Test steps:**

    * search, and take what a drag of a found row carries
    * drop it on a folder of the left view, and verify the bookmark is in that folder and still listed
    * verify the list is a source of drags alone, with no place that takes one
    """
    search(qtbot, parts, "title")
    view = matches_view(parts)
    model = view.model()

    carried = model.mimeData([model.index(2, 0)])
    folders = parts.folders_view.model()
    assert folders.dropMimeData(carried, Qt.DropAction.MoveAction, -1, -1, parts.folder(0, 0))

    assert outline(parts.store.tree) == [["anatomy", "a", ["heads", "b", "c"]], "-", "d"]
    assert found(parts) == ["A", "B", "C"]
    assert view.dragDropMode() == QTreeView.DragDropMode.DragOnly and view.dragEnabled()
    assert not model.flags(QModelIndex()) & Qt.ItemFlag.ItemIsDropEnabled


# endregion

# region how it ends


@mark.parametrize("rows, names", [((), ALL_ROWS), ((0,), ["A", "Heads"])], ids=["the one shown", "another"])
def test_a_click_on_a_folder_ends_the_search_and_shows_it(
    qtbot: QtBot, parts: DockParts, rows: tuple[int, ...], names: list[Any]
) -> None:
    """**Test steps:**

    * search, and click a folder on the left: the one the list showed before, or another
    * verify the line is empty and the folder is shown
    """
    parts.dock.show()
    search(qtbot, parts, "title")

    view = parts.folders_view
    center = view.visualRect(parts.folder(*rows)).center()
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=center)

    assert search_edit(parts).text() == ""
    assert found(parts) is None and parts.names == names


def test_another_catalog_ends_the_search_and_a_text_not_applied_yet(qtbot: QtBot, parts: DockParts) -> None:
    """**Test steps:**

    * search, open another catalog, and verify the line is empty and its folder is shown
    * type without pressing Enter, let the catalog go, and verify the line is empty
    """
    search(qtbot, parts, "title")
    parts.store.open_catalog(RehucoFile.new())
    assert search_edit(parts).text() == "" and found(parts) is None

    qtbot.keyClicks(search_edit(parts), "title")
    parts.store.close_catalog()
    assert search_edit(parts).text() == "" and found(parts) is None


# endregion

# region the columns


def test_the_two_lists_have_the_same_columns(qtbot: QtBot, parts: DockParts) -> None:
    """**Test steps:**

    * widen the names and hide the path in the folder's list, and search
    * verify the list of what was found has both
    * show the path there and save the layout, and end the search
    * verify the folder's list shows it, and a layout saved while searching puts back what was seen
    """
    path = FIRST_RECORD_COLUMN + CatalogColumn.PATH
    header, found_header = parts.items_view.header(), matches_view(parts).header()
    header.resizeSection(0, 333)
    header.setSectionHidden(path, True)

    search(qtbot, parts, "title")
    assert found_header.sectionSize(0) == 333 and found_header.isSectionHidden(path)

    found_header.setSectionHidden(path, False)
    state = parts.dock.save_state()
    found_header.setSectionHidden(path, True)
    parts.dock.restore_state(state)
    assert not found_header.isSectionHidden(path)

    search(qtbot, parts, "")
    assert header.sectionSize(0) == 333 and not header.isSectionHidden(path)


# endregion
