"""Tests for BookmarkDialog: the name and the folder of a bookmark, asked for (#782)."""

import json
from typing import cast

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractButton,
    QCheckBox,
    QComboBox,
    QLineEdit,
    QPushButton,
    QToolButton,
    QTreeView,
    QWidget,
)
from pytest import fixture, mark
from pytestqt.qtbot import QtBot
from rehuco_agent.bookmarks.bookmark_dialog import BookmarkDialog, BookmarkOutcome
from rehuco_agent.bookmarks.bookmarks_store import BookmarksStore
from rehuco_agent.settings.identity_settings import shared_identity_settings
from rehuco_agent.settings.root_catalog_settings import RootCatalogSettings
from rehuco_core import RehucoFile

from rehuco_agent_tests.bookmarks_isolation import user_bookmarks_path
from rehuco_agent_tests.conftest import MemoryStateFiles
from rehuco_agent_tests.delete_at_teardown import DeleteAtTeardown

from .trees import folder, outline, values

WAIT_MS = 2000


@fixture(name="store")
def fixture_store(delete_at_teardown: DeleteAtTeardown, state_files: MemoryStateFiles) -> BookmarksStore:
    """A store over two folders, one in the other, and a third; the third and the inner one recent.

    :param delete_at_teardown: deletes what no widget owns.
    :param state_files: where the bookmarks file is.
    :returns: the store.
    """
    file = RehucoFile.new()
    items = values(folder("anatomy", folder("heads")), folder("blender"), recent=("blender", "heads"))
    state_files.files[user_bookmarks_path(file.rehuco_id)] = json.dumps(items)  # pylint: disable=unsupported-assignment-operation
    store = delete_at_teardown(BookmarksStore(delete_at_teardown(RootCatalogSettings()), shared_identity_settings()))
    store.open_catalog(file)
    return store


def make(qtbot: QtBot, store: BookmarksStore, *, folder_id: str = "heads", is_edit: bool = False) -> BookmarkDialog:
    """A shown dialog.

    :param qtbot: pytest-qt fixture.
    :param store: the bookmarks.
    :param folder_id: the folder chosen.
    :param is_edit: whether it edits.
    :returns: the dialog.
    """
    dialog = BookmarkDialog(store, name="Study", folder_id=folder_id, is_edit=is_edit, show_editor=True)
    qtbot.addWidget(dialog)
    dialog.show()
    return dialog


def part[T: QWidget](dialog: BookmarkDialog, kind: type[T], name: str) -> T:
    """A widget of the dialog.

    :param dialog: the dialog.
    :param kind: its class.
    :param name: its object name.
    :returns: the widget.
    """
    found = dialog.findChild(kind, name)
    assert found is not None
    return cast(T, found)


def buttons(dialog: BookmarkDialog) -> dict[str, QAbstractButton]:
    """The dialog's push buttons, by what they read.

    :param dialog: the dialog.
    :returns: them.
    """
    return {button.text().replace("&", ""): button for button in dialog.findChildren(QPushButton)}


def locations(dialog: BookmarkDialog) -> list[str]:
    """What the drop-down lists, a separator as ``-``.

    :param dialog: the dialog.
    :returns: the entries.
    """
    combo = part(dialog, QComboBox, "location_combo")
    return [combo.itemText(row) or "-" for row in range(combo.count())]


def test_the_drop_down_lists_the_top_level_the_recent_folders_and_choose(qtbot: QtBot, store: BookmarksStore) -> None:
    """**Test steps:**

    * open the dialog on a recent folder, then on one that is not recent
    * verify the entries in Firefox's order, the chosen folder selected and listed either way, by its name alone,
      with the tree folded
    """
    dialog = make(qtbot, store)

    assert locations(dialog) == ["Bookmarks", "-", "Blender", "Heads", "-", "Choose…"]
    assert part(dialog, QComboBox, "location_combo").currentText() == "Heads"
    assert part(dialog, QTreeView, "folders_view").isHidden()
    assert locations(make(qtbot, store, folder_id="anatomy"))[4:] == ["Anatomy", "-", "Choose…"]


@mark.parametrize("is_edit, expected", [(False, {"Save", "Cancel"}), (True, {"Save", "Remove Bookmark"})])
def test_the_buttons_tell_adding_from_editing(
    qtbot: QtBot, store: BookmarksStore, is_edit: bool, expected: set[str]
) -> None:
    """**Test steps:**

    * open the dialog for each
    * verify its title and buttons
    """
    dialog = make(qtbot, store, is_edit=is_edit)

    assert set(buttons(dialog)) - {"New Folder"} == expected
    assert dialog.windowTitle() == ("Edit Bookmark" if is_edit else "Add Bookmark")


@mark.parametrize(
    "button, expected", [("Save", BookmarkOutcome.SAVE), ("Cancel", None), ("Remove Bookmark", BookmarkOutcome.REMOVE)]
)
def test_the_way_it_is_left_is_told(
    qtbot: QtBot, store: BookmarksStore, button: str, expected: BookmarkOutcome | None
) -> None:
    """**Test steps:**

    * type a name, change the box and click a button
    * verify the outcome, the name, the folder and the box
    """
    dialog = make(qtbot, store, is_edit=button == "Remove Bookmark")
    part(dialog, QLineEdit, "name_edit").setText("Typed")
    part(dialog, QCheckBox, "show_editor_check").setChecked(False)

    buttons(dialog)[button].click()

    assert dialog.outcome == expected
    assert (dialog.name, dialog.folder_id, dialog.show_editor) == ("Typed", "heads", False)


def test_a_folder_is_picked_from_the_drop_down_or_from_the_tree(qtbot: QtBot, store: BookmarksStore) -> None:
    """**Test steps:**

    * pick a recent folder from the drop-down, then *Choose…*
    * verify the folder, and that the tree is unfolded with it current
    * click the top row, and verify the folder is the top level, and fold the tree again
    """
    dialog = make(qtbot, store)
    combo = part(dialog, QComboBox, "location_combo")
    view = part(dialog, QTreeView, "folders_view")

    combo.activated.emit(combo.findText("Blender"))
    assert dialog.folder_id == "blender"

    combo.activated.emit(combo.findText("Choose…"))
    assert view.isVisible()
    assert view.currentIndex().data() == "Blender"

    view.setCurrentIndex(view.model().index(0, 0))
    assert dialog.folder_id == ""
    assert combo.currentText() == "Bookmarks"

    part(dialog, QToolButton, "unfold_button").click()
    assert view.isHidden()


def test_new_folder_is_made_in_the_chosen_one_and_named_in_place(qtbot: QtBot, store: BookmarksStore) -> None:
    """Return in the name's editor closes the editor alone.

    **Test steps:**

    * unfold the tree, click *New Folder*, type a name and press Return
    * verify the folder is in the chosen one under that name, chosen, listed, and the dialog is still open
    * cancel, and verify the folder stays
    """
    dialog = make(qtbot, store)
    view = part(dialog, QTreeView, "folders_view")
    part(dialog, QToolButton, "unfold_button").click()

    buttons(dialog)["New Folder"].click()
    editor = view.viewport().findChild(QLineEdit)
    assert editor is not None
    editor.setText("Skulls")
    qtbot.keyClick(editor, Qt.Key.Key_Return)

    qtbot.waitUntil(lambda: combo_text(dialog) == "Skulls", timeout=WAIT_MS)
    assert dialog.isVisible()
    made = store.tree.folder(dialog.folder_id)
    assert made is not None and made.parent is store.tree.folder("heads")
    buttons(dialog)["Cancel"].click()
    assert store.recent_folders()[0] == made.folder_id


def combo_text(dialog: BookmarkDialog) -> str:
    """What the drop-down reads.

    :param dialog: the dialog.
    :returns: its text.
    """
    return part(dialog, QComboBox, "location_combo").currentText()


def test_a_folder_that_cannot_be_made_changes_nothing(qtbot: QtBot, store: BookmarksStore) -> None:
    """**Test steps:**

    * close the catalog, so nothing can be written, and click *New Folder*
    * verify the folder chosen is the top level, as the chosen one went with the catalog
    """
    dialog = make(qtbot, store)
    store.close_catalog()

    buttons(dialog)["New Folder"].click()

    assert dialog.folder_id == ""
    assert not outline(store.tree)


def test_the_chosen_folder_stays_chosen_when_the_tree_is_read_anew(
    qtbot: QtBot, store: BookmarksStore, state_files: MemoryStateFiles
) -> None:
    """**Test steps:**

    * have another machine add a folder to the file, and read it again
    * verify the folder chosen is still the one that was
    """
    dialog = make(qtbot, store)
    path = store.path
    assert path is not None
    state_files.files[path] = json.dumps(values(folder("new"), folder("anatomy", folder("heads"))))  # pylint: disable=unsupported-assignment-operation

    store.reload()

    assert dialog.folder_id == "heads"
    assert combo_text(dialog) == "Heads"
    assert outline(store.tree) == [["new"], ["anatomy", ["heads"]]]
