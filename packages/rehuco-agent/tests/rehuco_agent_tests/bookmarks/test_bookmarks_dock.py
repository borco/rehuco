"""Tests for BookmarksDock: the folders, what one holds, and the details of what is selected (#781)."""

import json
from pathlib import Path
from uuid import UUID

from PySide6.QtCore import QModelIndex, Qt
from PySide6.QtWidgets import QLineEdit
from pytest import mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.bookmarks import bookmarks_dock
from rehuco_agent.bookmarks.bookmarks_dock import COLUMNS_STATE_KEY
from rehuco_agent.bookmarks.bookmarks_store import default_bookmarks_path
from rehuco_agent.bookmarks.bookmarks_tree_model import COLUMN_COUNT, FIRST_RECORD_COLUMN, RECORD_COLUMNS
from rehuco_agent.fields.path_field import REVEAL_HINT
from rehuco_agent.fields.widgets import LocationLine
from rehuco_agent.rehuco.catalog_table_model import DEFAULT_HIDDEN, CatalogColumn
from rehuco_agent.settings.catalog_state_store import CatalogState
from rehuco_agent.settings.identity_settings import shared_identity_settings
from rehuco_core import RehucoFile, user_slug
from rehuco_core.bookmarks import ItemKind, ItemRef

from rehuco_agent_tests.bookmarks_isolation import user_bookmarks_path
from rehuco_agent_tests.conftest import MemoryCatalogStateStore, MemoryStateFiles

from .dock_parts import WAIT_MS, DockParts, fixture_parts  # noqa: F401  # pylint: disable=unused-import
from .trees import bookmark, folder, values

ANATOMY = ItemRef(ItemKind.FOLDER, "anatomy")

HIDDEN_AT_FIRST = DEFAULT_HIDDEN - {CatalogColumn.BOOKMARK}
"""The columns the list starts with hidden: a browser's, but the Bookmark, which it does not have."""


def hidden_columns(parts: DockParts) -> set[CatalogColumn]:
    """Which of the browser's columns the list hides, by the header's own menu.

    :param parts: the dock.
    :returns: the columns.
    """
    actions = parts.sections_menu.build_menu().actions()[FIRST_RECORD_COLUMN:]
    return {column for column, action in zip(RECORD_COLUMNS, actions, strict=True) if not action.isChecked()}


# region the two views


def test_the_dock_shows_the_folders_and_what_the_top_level_holds(parts: DockParts) -> None:
    """**Test steps:**

    * read the folder tree, open one level, and the list
    * verify the tree holds folders alone under the top row, and the list every kind in the tree's order
    * verify the columns start as a browser's do, with Type the last one shown, and none is the Bookmark
    """
    tree = parts.folders_view.model()
    assert tree.columnCount() == 1
    assert (tree.rowCount(), parts.folder().data(), tree.rowCount(parts.folder())) == (1, "Bookmarks", 1)
    assert (parts.folder(0).data(), parts.folder(0, 0).data()) == ("Anatomy", "Heads")
    assert parts.folders_view.isExpanded(parts.folder()) and not parts.folders_view.isExpanded(parts.folder(0))
    assert parts.names == ["Anatomy", None, "C", "D"]

    header = parts.items_view.header()
    assert hidden_columns(parts) == HIDDEN_AT_FIRST
    assert "Bookmark" not in [action.text() for action in parts.sections_menu.build_menu().actions()]
    assert header.logicalIndex(COLUMN_COUNT - 1) == FIRST_RECORD_COLUMN + CatalogColumn.TYPE
    assert parts.item(2).siblingAtColumn(FIRST_RECORD_COLUMN + CatalogColumn.TITLE).data() == "Title of c"


def test_a_double_click_enters_a_folder_or_opens_a_bookmark(
    parts: DockParts, catalog_store: MemoryCatalogStateStore
) -> None:
    """**Test steps:**

    * double-click a separator, a bookmark and a folder
    * verify the bookmark alone opened, the folder is shown and current on the left, and is remembered
    """
    parts.items_view.doubleClicked.emit(parts.item(1))
    parts.items_view.doubleClicked.emit(parts.item(2))
    parts.items_view.doubleClicked.emit(parts.item(0))

    parts.open_bookmark.assert_called_once_with("c")
    assert parts.names == ["A", "Heads"]
    assert parts.folders_view.currentIndex() == parts.folder(0)
    assert catalog_store.states[parts.file.rehuco_id].bookmarks_folder(parts.store.username) == "anatomy"


def test_the_folder_chosen_on_the_left_is_shown(parts: DockParts) -> None:
    """**Test steps:**

    * select a row of the list, then choose a folder of the tree, then none
    * verify its items are shown, none selected, and no folder chosen changes nothing
    """
    parts.select(2)
    parts.folders_view.setCurrentIndex(parts.folder(0, 0))

    assert parts.names == ["B"]
    assert not parts.items_view.selectionModel().hasSelection()

    parts.folders_view.setCurrentIndex(QModelIndex())

    assert parts.names == ["B"]


def test_a_folder_that_goes_leaves_the_one_above_it_shown(
    parts: DockParts, catalog_store: MemoryCatalogStateStore
) -> None:
    """The view makes the removed row's neighbor current, which the reader did not choose.

    **Test steps:**

    * put a folder beside the one shown, then delete the one shown
    * verify the folder they were in is shown and current, and what is remembered is as it was
    """
    parts.store.create_folder("Hands", "anatomy")
    parts.folders_view.setCurrentIndex(parts.folder(0, 0))

    assert parts.store.delete([ItemRef(ItemKind.FOLDER, "heads")])

    assert parts.names == ["A", "Hands"]
    assert parts.folders_view.currentIndex() == parts.folder(0)
    assert catalog_store.states[parts.file.rehuco_id].bookmarks_folder(parts.store.username) == "heads"


def test_a_folder_that_moves_is_still_the_one_shown(parts: DockParts) -> None:
    """**Test steps:**

    * show a folder, move it to the top level, then delete the one it was in
    * verify it is shown all along
    """
    parts.folders_view.setCurrentIndex(parts.folder(0, 0))

    assert parts.store.move([ItemRef(ItemKind.FOLDER, "heads")], "")
    assert parts.names == ["B"]
    assert parts.store.delete([ANATOMY])

    assert parts.names == ["B"]
    assert parts.folders_view.currentIndex().data() == "Heads"


def test_a_change_by_another_machine_keeps_the_folder_and_what_is_open(
    qtbot: QtBot, parts: DockParts, state_files: MemoryStateFiles
) -> None:
    """The file is read again when the dock is shown, and the tree read is another one.

    **Test steps:**

    * open a folder on the left, close the top row and open it again, and show a folder
    * change the file, and show the dock
    * verify the change is there, the folder is still shown, and the tree is open where it was
    """
    parts.folders_view.expand(parts.folder(0))
    parts.folders_view.collapse(parts.folder())
    parts.folders_view.expand(parts.folder())
    parts.folders_view.setCurrentIndex(parts.folder(0))
    changed = values(bookmark("c"), folder("anatomy", bookmark("z"), folder("heads")))
    state_files.files[user_bookmarks_path(parts.file.rehuco_id)] = json.dumps(changed)  # pylint: disable=unsupported-assignment-operation

    parts.dock.show()
    qtbot.waitExposed(parts.dock)

    assert parts.names == ["Z", "Heads"]
    assert parts.folders_view.isExpanded(parts.folder(0))


def test_the_dock_is_drawn_with_its_separators_and_names(qtbot: QtBot, parts: DockParts) -> None:
    """**Test steps:**

    * draw the shown dock with nothing selected, then with the separator and a bookmark selected
    * verify the separator's row is a line, and filled once selected
    * edit a name in place, and verify the cell under the editor is left to it
    """
    parts.dock.show()
    qtbot.waitExposed(parts.dock)
    view = parts.items_view
    row = view.visualRect(parts.item(1))
    middle, above = row.center(), row.topLeft()

    plain = view.viewport().grab().toImage()
    assert plain.pixelColor(middle) != plain.pixelColor(above) == view.palette().base().color()

    parts.select(1, 2)
    selected = view.viewport().grab().toImage()
    assert selected.pixelColor(middle) != selected.pixelColor(above) == view.palette().highlight().color()

    view.edit(parts.item(2))
    editor = view.viewport().findChild(QLineEdit)
    assert editor is not None and editor.text() == "C"
    view.viewport().grab()
    editor.setText("Renamed")
    qtbot.keyClick(editor, Qt.Key.Key_Return)
    # the delegate commits once the key was handled
    qtbot.waitUntil(lambda: parts.names[2] == "Renamed", timeout=WAIT_MS)


# endregion

# region the details pane


def test_the_details_follow_the_selection(parts: DockParts) -> None:
    """**Test steps:**

    * select a bookmark the catalog holds, one it does not, a folder, a separator, two rows and none
    * verify each shows its own page and values, and nothing selected shows those of the folder shown
    """
    parts.select(2)
    assert parts.page == "bookmark_page"
    assert (parts.name_edit.text(), parts.label("title_value")) == ("C", "Title of c")
    assert parts.label("rehu_id_value") == "c"

    parts.select(3)
    assert (parts.name_edit.text(), parts.label("title_value")) == ("D", "")

    parts.select(0)
    assert (parts.page, parts.folder_name_edit.text()) == ("folder_page", "Anatomy")

    parts.select(1)
    assert parts.page == "empty_page"

    parts.select(0, 1, 2)
    assert (parts.page, parts.label("count_label")) == ("count_page", "3 items selected")

    parts.select()
    assert parts.page == "empty_page"
    parts.folders_view.setCurrentIndex(parts.folder(0))
    assert (parts.page, parts.folder_name_edit.text()) == ("folder_page", "Anatomy")


def test_the_path_is_a_link_that_reveals_the_file(parts: DockParts, mocker: MockerFixture) -> None:
    """**Test steps:**

    * select a bookmark, and verify its path is a link, in the system's separators, whatever the file holds
    * click it, and verify its file is revealed
    * select one with no path, and verify there is no link, and a click reveals nothing
    """
    reveal = mocker.patch("rehuco_agent.rehuco.file_reveals.reveal_in_file_browser")
    line = parts.part(LocationLine, "path_value")
    line.resize(2000, line.height())

    parts.select(2)
    assert f">{Path('T:/c/info.rehu')}</a>" in line.text()
    assert line.toolTip() == REVEAL_HINT and line.copy_path_action.isEnabled()
    line.linkActivated.emit("#open")
    reveal.assert_called_once_with(Path("T:/c/info.rehu"))

    reveal.reset_mock()
    found = parts.store.find("c")
    assert found is not None
    found.path = ""
    parts.select(3)
    parts.select(2)
    assert not line.text()
    line.linkActivated.emit("#open")
    reveal.assert_not_called()


def test_a_name_typed_in_the_details_is_the_items(qtbot: QtBot, parts: DockParts) -> None:
    """**Test steps:**

    * type a bookmark's name and press Enter, then a folder's
    * verify both rows read so
    * press Enter on a name left as it is, and on a blank one, and verify nothing changed and the name is back
    """
    parts.select(2)
    parts.name_edit.clear()
    qtbot.keyClicks(parts.name_edit, "Typed")
    qtbot.keyClick(parts.name_edit, Qt.Key.Key_Return)
    parts.select(0)
    parts.folder_name_edit.clear()
    qtbot.keyClicks(parts.folder_name_edit, "Body")
    qtbot.keyClick(parts.folder_name_edit, Qt.Key.Key_Return)
    assert parts.names == ["Body", None, "Typed", "D"]

    qtbot.keyClick(parts.folder_name_edit, Qt.Key.Key_Return)
    parts.folder_name_edit.selectAll()
    qtbot.keyClick(parts.folder_name_edit, Qt.Key.Key_Space)
    qtbot.keyClick(parts.folder_name_edit, Qt.Key.Key_Return)

    assert parts.names == ["Body", None, "Typed", "D"]
    assert parts.folder_name_edit.text() == "Body"


def test_a_name_being_typed_in_the_list_is_kept(qtbot: QtBot, parts: DockParts) -> None:
    """A move or a scan's end changes the bookmark, and the catalog's rows, while the reader types (#787).

    **Test steps:**

    * rename a bookmark in the list, typing half a name
    * have its path change, then the catalog be read again
    * verify what was typed is still there, and pressing Enter gives the bookmark that name
    """
    parts.dock.show()
    parts.select(2)
    parts.action(parts.items_view, "Rename").trigger()
    editor = parts.items_view.viewport().findChild(QLineEdit)
    assert editor is not None and editor.text() == "C"
    qtbot.keyClicks(editor, "Half")

    assert parts.store.set_path("c", Path("T:/moved/info.rehu"))
    assert editor.text() == "Half"

    with qtbot.waitSignal(parts.items_view.model().dataChanged, timeout=WAIT_MS):
        parts.catalog.rows_changed.emit({1})
    assert editor.text() == "Half"

    qtbot.keyClick(editor, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: parts.names[2] == "Half", timeout=WAIT_MS)


def test_a_name_being_typed_is_kept_for_its_own_item_alone(qtbot: QtBot, parts: DockParts) -> None:
    """**Test steps:**

    * type half a name, and have the catalog be read again
    * verify what was typed is still there, and the row is as it was
    * select another bookmark and press Enter
    * verify the field shows its name, and neither row was renamed
    """
    parts.select(2)
    qtbot.keyClicks(parts.name_edit, "x")

    model = parts.items_view.model()
    with qtbot.waitSignal(model.dataChanged, timeout=WAIT_MS):
        parts.catalog.rows_changed.emit({1})
    assert (parts.name_edit.text(), parts.names[2]) == ("Cx", "C")

    parts.select(3)
    qtbot.keyClick(parts.name_edit, Qt.Key.Key_Return)

    assert parts.name_edit.text() == "D"
    assert parts.names == ["Anatomy", None, "C", "D"]


# endregion

# region the catalog


def test_the_dock_is_empty_without_a_catalog(parts: DockParts, catalog_store: MemoryCatalogStateStore) -> None:
    """**Test steps:**

    * let the catalog go
    * verify nothing is shown, and going to the top level then remembers nothing
    """
    parts.store.close_catalog()

    assert parts.splitter.isHidden()
    parts.folders_view.setCurrentIndex(QModelIndex())
    parts.folders_view.setCurrentIndex(parts.folder())
    assert not catalog_store.states


def test_a_catalog_opens_at_the_folder_it_was_left_at(
    parts: DockParts, catalog_store: MemoryCatalogStateStore, state_files: MemoryStateFiles
) -> None:
    """**Test steps:**

    * close the catalog and open it again with a folder remembered
    * verify the folder is shown
    * open it with one remembered that is not there, and verify the top level is, with what is remembered as it was
    * put the folder in the file, and verify it is shown once the file is read
    """
    rehuco_id: UUID = parts.file.rehuco_id
    parts.store.close_catalog()
    catalog_store.save(rehuco_id, CatalogState(bookmarks_folders={user_slug(parts.store.username): "heads"}))
    parts.store.open_catalog(parts.file)
    assert not parts.splitter.isHidden()
    assert parts.names == ["B"]

    parts.store.close_catalog()
    catalog_store.save(rehuco_id, CatalogState(bookmarks_folders={user_slug(parts.store.username): "later"}))
    parts.store.open_catalog(parts.file)
    assert parts.names == ["Anatomy", None, "C", "D"]
    assert catalog_store.states[rehuco_id].bookmarks_folder(parts.store.username) == "later"

    changed = values(folder("later", bookmark("a")))
    state_files.files[user_bookmarks_path(rehuco_id)] = json.dumps(changed)  # pylint: disable=unsupported-assignment-operation
    parts.store.reload()
    assert parts.names == ["A"]


def test_each_user_is_shown_the_folder_they_left_their_own_bookmarks_at(
    parts: DockParts, catalog_store: MemoryCatalogStateStore, state_files: MemoryStateFiles
) -> None:
    """The folder shown is remembered for each user, so no user moves where another's dock opens (#793).

    **Test steps:**

    * enter a folder, then change the current user, who has a folder of their own
    * verify their top level is shown, and enter their folder
    * change back, and verify the first user's folder is shown, with each user's remembered
    * change again, and verify the other user's folder is shown
    """
    identity = shared_identity_settings()
    first, rehuco_id = identity.current_username, parts.file.rehuco_id
    theirs = default_bookmarks_path(rehuco_id, "someone else")
    state_files.files[theirs] = json.dumps(values(folder("mine", bookmark("b"))))  # pylint: disable=unsupported-assignment-operation
    parts.items_view.doubleClicked.emit(parts.item(0))
    assert parts.names == ["A", "Heads"]

    identity.current_username = "someone else"

    assert parts.names == ["Mine"]
    parts.items_view.doubleClicked.emit(parts.item(0))
    assert parts.names == ["B"]

    identity.current_username = first

    assert parts.names == ["A", "Heads"]
    assert catalog_store.states[rehuco_id].bookmarks_folders == {user_slug(first): "anatomy", "someone_else": "mine"}

    identity.current_username = "someone else"

    assert parts.names == ["B"]


def test_another_catalog_opens_at_its_own_place(parts: DockParts) -> None:
    """**Test steps:**

    * show a folder, then open another catalog and add a bookmark to it
    * verify its top level is shown
    """
    parts.folders_view.setCurrentIndex(parts.folder(0))

    parts.store.open_catalog(RehucoFile.new())
    parts.store.add("e", "E", Path("T:/e/info.rehu"))

    assert parts.names == ["E"]


# endregion

# region the layout


def test_the_split_and_the_columns_survive_a_restart(qtbot: QtBot, parts: DockParts) -> None:
    """**Test steps:**

    * drag the split, hide a column and widen another, and save
    * put them otherwise, and restore
    * verify they are as saved
    """
    parts.dock.show()
    qtbot.waitExposed(parts.dock)
    header = parts.items_view.header()
    path = FIRST_RECORD_COLUMN + CatalogColumn.PATH
    parts.splitter.setSizes([400, 400])
    header.setSectionHidden(path, True)
    header.resizeSection(0, 123)
    sizes = parts.splitter.sizes()
    state = parts.dock.save_state()

    parts.splitter.setSizes([100, 700])
    header.setSectionHidden(path, False)
    header.resizeSection(0, 200)
    parts.dock.restore_state(state)

    assert parts.splitter.sizes() == sizes
    assert header.isSectionHidden(path) and header.sectionSize(0) == 123


@mark.parametrize("state", [b"\xff", b"[]", b"{}"], ids=["no-text", "no-object", "empty"])
def test_a_layout_that_cannot_be_read_changes_nothing(parts: DockParts, state: bytes) -> None:
    """**Test steps:**

    * restore a state that is none
    * verify the columns are as they were
    """
    before = parts.sections_menu.save_state()

    parts.dock.restore_state(state)

    assert parts.sections_menu.save_state() == before


def test_a_refused_header_starts_with_the_columns_a_browser_does(parts: DockParts) -> None:
    """**Test steps:**

    * restore a layout whose columns the header refuses
    * verify the columns hidden are those that start so
    """
    parts.dock.restore_state(json.dumps({COLUMNS_STATE_KEY: "bm90IGEgaGVhZGVy"}).encode())

    assert hidden_columns(parts) == HIDDEN_AT_FIRST


def test_a_column_newer_than_the_layout_starts_as_it_would(parts: DockParts, mocker: MockerFixture) -> None:
    """A header shows what a saved state does not name.

    **Test steps:**

    * restore a layout said to be from before the last columns, whose own columns were all shown
    * verify a column it knew stays shown, and a later one that starts hidden is hidden
    """
    columns = parts.items_view.header()
    for section in range(columns.count()):
        columns.setSectionHidden(section, False)
    state = parts.dock.save_state()
    mocker.patch.object(bookmarks_dock, "saved_column_count", return_value=FIRST_RECORD_COLUMN + CatalogColumn.LICENSES)

    parts.dock.restore_state(state)

    hidden = hidden_columns(parts)
    assert hidden == {column for column in HIDDEN_AT_FIRST if column >= CatalogColumn.LICENSES}


# endregion
