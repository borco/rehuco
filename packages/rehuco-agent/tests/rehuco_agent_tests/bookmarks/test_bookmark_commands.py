"""Tests for BookmarkCommands: the context menu and the keys of the Bookmarks dock's two views (#781)."""

from typing import Any, override

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QInputDialog, QLineEdit, QMenu, QMessageBox
from pytest import mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.bookmarks import bookmark_commands, bookmarks_store
from rehuco_agent.bookmarks.bookmark_commands import BookmarkCommands

from .dock_parts import WAIT_MS, DockParts, fixture_parts  # noqa: F401  # pylint: disable=unused-import
from .trees import outline

NAMES = ("Open", "Rename", "Delete", "Create Folder", "Add Separator")


def enabled(parts: DockParts, view: Any) -> list[str]:
    """The commands a view allows now.

    :param parts: the dock.
    :param view: the view.
    :returns: their names.
    """
    return [name for name in NAMES if parts.action(view, name).isEnabled()]


@mark.parametrize(
    "rows, expected",
    [
        ((), ["Create Folder", "Add Separator"]),
        ((0,), list(NAMES)),
        ((1,), ["Delete", "Create Folder", "Add Separator"]),
        ((2,), list(NAMES)),
        ((1, 2), ["Open", "Delete", "Create Folder", "Add Separator"]),
    ],
    ids=["nothing", "folder", "separator", "bookmark", "two"],
)
def test_the_selection_decides_what_can_be_done(parts: DockParts, rows: tuple[int, ...], expected: list[str]) -> None:
    """**Test steps:**

    * select rows of the list
    * verify which commands are enabled
    """
    parts.select(*rows)

    assert enabled(parts, parts.items_view) == expected


def test_the_top_row_is_not_renamed_or_deleted(parts: DockParts) -> None:
    """**Test steps:**

    * read the left view's commands on the top row, on a folder, and on one that holds no bookmark
    * verify the top row can be neither renamed nor deleted, and a folder can
    """
    assert enabled(parts, parts.folders_view) == ["Open", "Create Folder", "Add Separator"]

    parts.folders_view.setCurrentIndex(parts.folder(0))
    assert enabled(parts, parts.folders_view) == list(NAMES)


def test_open_takes_the_bookmarks_and_those_directly_in_a_folder(parts: DockParts) -> None:
    """**Test steps:**

    * open a selection of a folder with another in it, a separator and a bookmark
    * verify the folder's own bookmark and the selected one open, and not the one deeper
    """
    parts.select(0, 1, 2)

    parts.action(parts.items_view, "Open").trigger()

    assert [call.args for call in parts.open_bookmark.call_args_list] == [("a",), ("c",)]


def test_the_keys_reach_the_view_they_are_pressed_in(qtbot: QtBot, parts: DockParts) -> None:
    """**Test steps:**

    * press F2 on a selected bookmark, type a name and accept it
    * press Delete, and verify the bookmark went with no question
    """
    parts.dock.show()
    parts.dock.activateWindow()
    parts.items_view.setFocus()
    qtbot.waitUntil(parts.items_view.hasFocus, timeout=WAIT_MS)
    parts.select(3)

    qtbot.keyClick(parts.items_view, Qt.Key.Key_F2)
    editor = parts.items_view.viewport().findChild(QLineEdit)
    assert editor is not None
    editor.setText("Typed")
    qtbot.keyClick(editor, Qt.Key.Key_Return)
    # the delegate commits once the key was handled
    qtbot.waitUntil(lambda: parts.names == ["Anatomy", None, "C", "Typed"], timeout=WAIT_MS)

    parts.items_view.setFocus()
    qtbot.keyClick(parts.items_view, Qt.Key.Key_Delete)
    assert parts.names == ["Anatomy", None, "C"]


@mark.parametrize("agreed", [True, False])
def test_only_a_folder_with_something_in_it_is_asked_about(
    parts: DockParts, mocker: MockerFixture, agreed: bool
) -> None:
    """**Test steps:**

    * delete an empty folder and a separator, and verify nothing was asked
    * delete a folder that holds something, and answer
    * verify the question names it, and it went only if agreed to
    """
    confirm = mocker.patch.object(BookmarkCommands, "confirm_delete", return_value=agreed)
    parts.store.create_folder("Empty", "", 0)
    parts.select(0, 2)
    parts.action(parts.items_view, "Delete").trigger()
    confirm.assert_not_called()
    assert parts.names == ["Anatomy", "C", "D"]

    parts.select(0, 1)
    parts.action(parts.items_view, "Delete").trigger()

    confirm.assert_called_once_with(["Anatomy"])
    assert parts.names == (["D"] if agreed else ["Anatomy", "C", "D"])


HELD: Any = ["anatomy", "a", ["heads", "b"]]
"""The first folder, as it starts."""


@mark.parametrize(
    "rows, expected",
    [
        ((), [HELD, "-", "c", "d", ["new"]]),
        ((0,), [["anatomy", "a", ["heads", "b"], ["new"]], "-", "c", "d"]),
        ((2,), [HELD, "-", "c", ["new"], "d"]),
    ],
    ids=["nothing", "folder", "bookmark"],
)
def test_a_folder_is_made_by_what_is_selected(
    parts: DockParts, mocker: MockerFixture, rows: tuple[int, ...], expected: list[Any]
) -> None:
    """**Test steps:**

    * with nothing, a folder or a bookmark selected, create a folder
    * verify it is at the end of the folder shown, inside the selected one, or after the bookmark, and is the most
      recent
    """
    mocker.patch.object(BookmarkCommands, "ask_folder_name", return_value=" New ")
    mocker.patch.object(bookmarks_store, "uuid4", return_value="new")
    parts.select(*rows)

    parts.action(parts.items_view, "Create Folder").trigger()

    assert outline(parts.store.tree) == expected
    made = parts.store.tree.folder("new")
    assert made is not None and made.name == "New"
    assert parts.store.tree.recent_folder == "new"


@mark.parametrize(
    "rows, expected",
    [((), [HELD, "-", "c", "d", "-"]), ((0,), [HELD, "-", "-", "c", "d"]), ((2,), [HELD, "-", "c", "-", "d"])],
    ids=["nothing", "folder", "bookmark"],
)
def test_a_separator_goes_after_what_is_selected(parts: DockParts, rows: tuple[int, ...], expected: list[Any]) -> None:
    """**Test steps:**

    * with nothing, a folder or a bookmark selected, add a separator
    * verify it is after what is selected, or at the end of the folder shown
    """
    parts.select(*rows)

    parts.action(parts.items_view, "Add Separator").trigger()

    assert outline(parts.store.tree) == expected


def test_on_the_top_row_a_separator_goes_to_its_end(parts: DockParts) -> None:
    """**Test steps:**

    * add a separator from the left view, on the top row
    * verify it is the last item of the top level
    """
    parts.action(parts.folders_view, "Add Separator").trigger()

    assert outline(parts.store.tree) == [HELD, "-", "c", "d", "-"]


@mark.parametrize("name", [None, "  "], ids=["canceled", "blank"])
def test_no_name_makes_no_folder(parts: DockParts, mocker: MockerFixture, name: str | None) -> None:
    """**Test steps:**

    * create a folder, and cancel the box or leave it blank
    * verify nothing was made
    """
    mocker.patch.object(BookmarkCommands, "ask_folder_name", return_value=name)

    parts.action(parts.items_view, "Create Folder").trigger()

    assert parts.names == ["Anatomy", None, "C", "D"]


def test_the_menu_opens_on_the_selection_or_on_nothing(parts: DockParts, mocker: MockerFixture) -> None:
    """**Test steps:**

    * ask for the menu on a selected row
    * verify it holds the five commands, and the selection is as it was
    * ask for it below the rows, and verify nothing is selected
    """
    shown: list[list[str]] = []

    class ListingMenu(QMenu):
        """A menu that notes what it holds in place of opening."""

        @override
        def exec(self, *_args: Any) -> None:  # type: ignore[override]
            """Note the menu's entries.

            :param _args: where it would open.
            """
            shown.append([action.text().replace("&", "").rstrip(".") for action in self.actions() if action.text()])

    mocker.patch.object(bookmark_commands, "QMenu", ListingMenu)
    parts.select(2)
    view = parts.items_view

    view.customContextMenuRequested.emit(view.visualRect(parts.item(2)).center())
    assert shown == [list(NAMES)]
    assert view.selectionModel().hasSelection()

    view.customContextMenuRequested.emit(QPoint(5, 5000))
    assert not view.selectionModel().hasSelection()


# region the dialogs


def test_the_name_box_answers_what_was_typed_or_nothing(parts: DockParts, mocker: MockerFixture) -> None:
    """**Test steps:**

    * accept the name box, then cancel it
    * verify the name, then none
    """
    box = mocker.patch.object(QInputDialog, "getText", return_value=("Hands", True))
    commands = parts.items_view.findChild(BookmarkCommands)
    assert commands is not None

    assert commands.ask_folder_name() == "Hands"
    box.return_value = ("Hands", False)
    assert commands.ask_folder_name() is None


def test_the_question_names_one_folder_or_counts_several(parts: DockParts, mocker: MockerFixture) -> None:
    """**Test steps:**

    * ask about one folder and agree, then about two and do not
    * verify each question and answer
    """
    buttons = QMessageBox.StandardButton
    box = mocker.patch.object(QMessageBox, "question", return_value=buttons.Yes)
    commands = parts.items_view.findChild(BookmarkCommands)
    assert commands is not None

    assert commands.confirm_delete(["Anatomy"])
    assert box.call_args.args[2] == 'Delete the folder "Anatomy" and everything in it?'
    box.return_value = buttons.No
    assert not commands.confirm_delete(["Anatomy", "Heads"])
    assert box.call_args.args[2] == "Delete 2 folders and everything in them?"


# endregion
