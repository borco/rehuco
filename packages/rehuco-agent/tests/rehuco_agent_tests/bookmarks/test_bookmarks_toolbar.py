"""Tests for BookmarksToolBar: the top level as buttons, a folder's menu, the context menu and the red entries
(#783)."""

import gc
import json
from typing import Any, cast
from unittest.mock import Mock

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QContextMenuEvent, QPalette
from PySide6.QtWidgets import QApplication, QInputDialog, QMenu, QToolButton
from pytest import fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.bookmarks.bookmark_entries import BookmarkEntriesMenu
from rehuco_agent.bookmarks.bookmark_opener import BookmarkOpener
from rehuco_agent.bookmarks.bookmark_records import BookmarkRecords
from rehuco_agent.bookmarks.bookmarks_store import BookmarksStore
from rehuco_agent.bookmarks.bookmarks_toolbar import BookmarksToolBar
from rehuco_agent.fields.colors import ERROR_COLOR
from rehuco_agent.settings.identity_settings import shared_identity_settings
from rehuco_agent.settings.root_catalog_settings import RootCatalogSettings
from rehuco_core import RehucoFile

from rehuco_agent_tests.bookmarks_isolation import user_bookmarks_path
from rehuco_agent_tests.conftest import MemoryStateFiles
from rehuco_agent_tests.delete_at_teardown import DeleteAtTeardown

from .fake_catalog import FakeCatalog, catalog_row
from .trees import SEPARATOR, bookmark, folder, outline, values

WAIT_MS = 2000


class Parts:
    """A toolbar over a catalog's bookmarks, with what it works on."""

    def __init__(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        toolbar: BookmarksToolBar,
        store: BookmarksStore,
        open_bookmark: Mock,
        catalog: FakeCatalog,
        records: BookmarkRecords,
        file: RehucoFile,
    ) -> None:
        self.toolbar = toolbar
        self.store = store
        self.open_bookmark = open_bookmark
        self.catalog = catalog
        self.records = records
        self.file = file

    def texts(self) -> list[str]:
        """What the toolbar shows, a separator as ``-``.

        :returns: the buttons' texts.
        """
        return ["-" if action.isSeparator() else action.iconText() for action in self.toolbar.actions()]

    def action(self, text: str) -> QAction:
        """A button's action.

        :param text: what the button reads; ``-`` for the first separator.
        :returns: it.
        """
        return self.toolbar.actions()[self.texts().index(text)]

    def button(self, text: str) -> QToolButton:
        """A button.

        :param text: what it reads.
        :returns: it.
        """
        return cast(QToolButton, self.toolbar.widgetForAction(self.action(text)))

    def menu(self, text: str) -> BookmarkEntriesMenu:
        """A folder's menu, found among the toolbar's children: asking its action for it would own and destroy it.

        :param text: the folder's name.
        :returns: it, the newest of that name.
        """
        return [menu for menu in self.toolbar.findChildren(BookmarkEntriesMenu) if menu.title() == text][-1]

    def is_red(self, text: str) -> bool:
        """Whether a button writes its text in the error color.

        :param text: what it reads.
        :returns: whether it does.
        """
        return self.button(text).palette().color(QPalette.ColorRole.ButtonText) == QColor(ERROR_COLOR)


@fixture(name="parts")
def fixture_parts(
    qtbot: QtBot, mocker: MockerFixture, delete_at_teardown: DeleteAtTeardown, state_files: MemoryStateFiles
) -> Parts:
    """A shown toolbar over a folder, a separator, a bookmark the catalog holds and one it does not.

    :param qtbot: pytest-qt fixture.
    :param mocker: pytest-mock fixture.
    :param delete_at_teardown: deletes what no widget owns.
    :param state_files: where the bookmarks file is.
    :returns: the toolbar and its parts, its records read.
    """
    file = RehucoFile.new()
    items = values(folder("anatomy", bookmark("a"), folder("heads")), SEPARATOR, bookmark("c"), bookmark("d"))
    state_files.files[user_bookmarks_path(file.rehuco_id)] = json.dumps(items)  # pylint: disable=unsupported-assignment-operation
    store = delete_at_teardown(BookmarksStore(delete_at_teardown(RootCatalogSettings()), shared_identity_settings()))
    catalog = delete_at_teardown(FakeCatalog())
    catalog.rows = {uid: [catalog_row(uid)] for uid in "ac"}
    store.open_catalog(file)
    records = BookmarkRecords(store, cast(Any, catalog), store)
    open_bookmark = mocker.patch.object(BookmarkOpener, "open")
    opener = BookmarkOpener(store, cast(Any, catalog), mocker.Mock(), store)
    toolbar = BookmarksToolBar(store, records, opener)
    qtbot.addWidget(toolbar)
    toolbar.resize(600, toolbar.sizeHint().height())
    toolbar.show()
    qtbot.waitUntil(lambda: not records.holds("d"), timeout=WAIT_MS)
    return Parts(toolbar, store, open_bookmark, catalog, records, file)


def test_the_top_level_is_shown_as_buttons(parts: Parts) -> None:
    """**Test steps:**

    * read the toolbar over a tree
    * verify its top level, a folder as a button which opens a menu of its items, and the missing bookmark in red with
      its path as its tooltip
    """
    assert parts.texts() == ["Anatomy", "-", "C", "D"]
    assert parts.button("Anatomy").popupMode() == QToolButton.ToolButtonPopupMode.InstantPopup
    assert [action.iconText() for action in parts.menu("Anatomy").actions()] == ["A", "Heads"]
    assert [parts.is_red(text) for text in ("Anatomy", "C", "D")] == [False, False, True]
    found = parts.store.find("d")
    assert found is not None and parts.action("D").toolTip() == found.native_path


def test_a_name_is_written_as_it_is(parts: Parts) -> None:
    """**Test steps:**

    * rename a bookmark to a name with an ampersand and dots
    * verify the button reads it whole
    """
    parts.store.add("e", "Bones & Joints...", user_bookmarks_path(parts.file.rehuco_id))

    assert parts.button("Bones && Joints...").text() == "Bones && Joints..."


def test_it_follows_the_tree_and_the_catalog(parts: Parts) -> None:
    """**Test steps:**

    * add a folder and delete a bookmark, then close the catalog and open it again
    * verify the buttons after each
    """
    parts.store.create_folder("Blender")
    parts.store.delete([parts.action("C").data()])
    assert parts.texts() == ["Anatomy", "-", "D", "Blender"]

    parts.store.close_catalog()
    assert not parts.texts()

    parts.store.open_catalog(parts.file)
    assert parts.texts() == ["Anatomy", "-", "D", "Blender"]


def test_what_is_learned_of_the_records_recolors_the_same_buttons(qtbot: QtBot, parts: Parts) -> None:
    """**Test steps:**

    * have the catalog lose two records and gain another
    * verify the actions are the same ones, the buttons and the folder's entry following
    """
    actions = parts.toolbar.actions()
    parts.catalog.rows = {"d": [catalog_row("d")]}

    parts.catalog.rows_changed.emit(None)
    qtbot.waitUntil(lambda: parts.records.holds("d") and not parts.records.holds("a"), timeout=WAIT_MS)

    assert parts.toolbar.actions() == actions
    assert [parts.is_red(text) for text in ("C", "D")] == [True, False]
    assert [action.iconText() for action in parts.menu("Anatomy").missing] == ["A"]


def test_a_theme_change_draws_the_buttons_anew(parts: Parts) -> None:
    """**Test steps:**

    * give the toolbar another palette
    * verify the buttons are new ones, over the same entries
    """
    before = parts.toolbar.actions()
    palette = QPalette(parts.toolbar.palette())
    palette.setColor(QPalette.ColorRole.Text, QColor("green"))

    parts.toolbar.setPalette(palette)

    assert parts.texts() == ["Anatomy", "-", "C", "D"]
    assert parts.action("C") is not before[2]


def test_the_folders_stay_when_the_buttons_are_redrawn_and_recolored(parts: Parts) -> None:
    """A folder's menu must outlive every walk over the toolbar, collected garbage included.

    **Test steps:**

    * rebuild, recolor and collect the garbage, twice over
    * verify the folder's button and its menu are still there
    """
    for _ in range(2):
        parts.toolbar.rebuild()
        parts.records.changed.emit()
        gc.collect()

    assert parts.texts() == ["Anatomy", "-", "C", "D"]
    assert parts.menu("Anatomy").actions()[0].iconText() == "A"


def test_a_click_previews_a_bookmark(qtbot: QtBot, parts: Parts) -> None:
    """**Test steps:**

    * click a bookmark's button, and trigger one in a folder's menu
    * verify each record was asked for in the preview
    """
    qtbot.mouseClick(parts.button("C"), Qt.MouseButton.LeftButton)
    parts.menu("Anatomy").actions()[0].trigger()

    assert [(call.args, call.kwargs) for call in parts.open_bookmark.call_args_list] == [
        (("c",), {"preview": True}),
        (("a",), {"preview": True}),
    ]


def test_a_click_on_a_folder_opens_its_menu(qtbot: QtBot, parts: Parts) -> None:
    """**Test steps:**

    * click a folder's button, and close what opened
    * verify it was the folder's menu
    """
    menu = parts.menu("Anatomy")
    seen: list[bool] = []

    def look() -> None:
        seen.append(menu.isVisible())
        menu.close()

    QTimer.singleShot(50, menu, look)

    qtbot.mouseClick(parts.button("Anatomy"), Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: bool(seen), timeout=WAIT_MS)

    assert seen == [True]


def choose(mocker: MockerFixture, text: str | None) -> list[list[str]]:
    """Replace the wait on the context menu with a choice from it.

    :param mocker: pytest-mock fixture.
    :param text: how the chosen command starts; ``None`` for none.
    :returns: what each menu shown held, filled as they are shown.
    """
    shown: list[list[str]] = []

    def pick(menu: QMenu, _position: QPoint) -> QAction | None:
        entries = {action.text().replace("&", "").rstrip("."): action for action in menu.actions() if action.text()}
        shown.append(list(entries))
        return entries[text] if text is not None else None

    mocker.patch.object(BookmarksToolBar, "exec_context_menu", side_effect=pick)
    return shown


def right_click(parts: Parts, at: QPoint) -> QContextMenuEvent:
    """Send the toolbar the context menu event of a right-click.

    :param parts: the toolbar.
    :param at: where on it.
    :returns: the event, accepted or not.
    """
    event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, at, parts.toolbar.mapToGlobal(at))
    QApplication.sendEvent(parts.toolbar, event)
    return event


@mark.parametrize("text", ["Anatomy", "-", "C"])
def test_a_right_click_on_a_button_opens_the_context_menu(parts: Parts, mocker: MockerFixture, text: str) -> None:
    """**Test steps:**

    * right-click a folder's button, a separator and a bookmark's, choosing nothing
    * verify the five commands each time, and nothing opened
    """
    shown = choose(mocker, None)

    event = right_click(parts, parts.toolbar.actionGeometry(parts.action(text)).center())

    assert event.isAccepted()
    assert shown == [["Open", "Rename", "Delete", "Create Folder", "Add Separator"]]
    parts.open_bookmark.assert_not_called()


@mark.parametrize("command, added", [("Create Folder", ["new"]), ("Add Separator", "-")])
def test_a_right_click_beside_the_buttons_adds_at_the_end(
    parts: Parts, mocker: MockerFixture, command: str, added: Any
) -> None:
    """**Test steps:**

    * right-click past the last button, and choose a command
    * verify only the two that add were offered, and what was added is last
    """
    shown = choose(mocker, command)
    mocker.patch.object(QInputDialog, "getText", return_value=("Blender", True))
    mocker.patch("rehuco_agent.bookmarks.bookmarks_store.uuid4", return_value="new")

    event = right_click(parts, QPoint(parts.toolbar.width() - 2, parts.toolbar.height() // 2))

    assert event.isAccepted()
    assert shown == [["Create Folder", "Add Separator"]]
    assert outline(parts.store.tree) == [["anatomy", "a", ["heads"]], "-", "c", "d", added]


def test_with_no_catalog_a_right_click_is_left_to_the_window(parts: Parts, mocker: MockerFixture) -> None:
    """**Test steps:**

    * close the catalog and right-click the empty toolbar
    * verify the event is not taken and no menu of bookmarks is shown
    """
    shown = choose(mocker, None)
    parts.store.close_catalog()

    event = right_click(parts, QPoint(parts.toolbar.width() - 2, parts.toolbar.height() // 2))

    assert not event.isAccepted()
    assert not shown


@mark.parametrize(
    "command, expected",
    [
        ("Delete", [["anatomy", "a", ["heads"]], "-", "d"]),
        ("Add Separator", [["anatomy", "a", ["heads"]], "-", "c", "-", "d"]),
    ],
)
def test_a_chosen_command_acts_on_the_button(
    parts: Parts, mocker: MockerFixture, command: str, expected: list[Any]
) -> None:
    """**Test steps:**

    * choose a command on a bookmark's button
    * verify the tree
    """
    choose(mocker, command)

    right_click(parts, parts.toolbar.actionGeometry(parts.action("C")).center())

    assert outline(parts.store.tree) == expected


def test_a_command_on_an_entry_of_a_folders_menu_closes_the_menu(parts: Parts, mocker: MockerFixture) -> None:
    """**Test steps:**

    * choose *Rename...* on a folder inside an open folder menu
    * verify the menu closed, and the new name
    """
    choose(mocker, "Rename")
    mocker.patch.object(QInputDialog, "getText", return_value=("Skulls", True))
    menu = parts.menu("Anatomy")
    menu.popup(QPoint(0, 0))
    heads = menu.actions()[1]
    submenu = parts.menu("Heads")
    close = mocker.patch.object(BookmarkEntriesMenu, "close")

    submenu.context_requested.emit(heads, QPoint())

    close.assert_called_once()
    assert parts.store.folders()[1][1] == ("Anatomy", "Skulls")


def test_an_entry_that_is_gone_has_no_context_menu(parts: Parts, mocker: MockerFixture) -> None:
    """**Test steps:**

    * keep a folder's menu, delete what it holds, and ask for the menu on the entry that was there
    * verify none is shown
    """
    shown = choose(mocker, None)
    menu = parts.menu("Anatomy")
    entry = menu.actions()[0]
    parts.store.delete([entry.data()])

    menu.context_requested.emit(entry, QPoint())

    assert not shown


def test_the_wait_on_the_context_menu_is_the_toolbars_own(parts: Parts, mocker: MockerFixture) -> None:
    """**Test steps:**

    * ask for the choice from a menu whose own wait is replaced
    * verify what it chose is handed on
    """
    context_menu = mocker.Mock()

    assert parts.toolbar.exec_context_menu(context_menu, QPoint()) is context_menu.exec.return_value
