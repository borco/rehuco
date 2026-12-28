"""Tests for BookmarksMenu: the commands, the tree, the context menu on an entry, Import and Export (#782)."""

import json
from pathlib import Path
from typing import Any, cast
from unittest.mock import Mock

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QAction, QContextMenuEvent, QFont
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMenu
from pytest import fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.bookmarks.bookmark_entries import BookmarkEntriesMenu
from rehuco_agent.bookmarks.bookmark_opener import BookmarkOpener
from rehuco_agent.bookmarks.bookmark_records import BookmarkRecords
from rehuco_agent.bookmarks.bookmarks_menu import BookmarksMenu
from rehuco_agent.bookmarks.bookmarks_store import BookmarksStore
from rehuco_agent.settings.identity_settings import shared_identity_settings
from rehuco_agent.settings.root_catalog_settings import RootCatalogSettings
from rehuco_core import RehucoFile

from rehuco_agent_tests.bookmarks_isolation import user_bookmarks_path
from rehuco_agent_tests.conftest import MemoryStateFiles
from rehuco_agent_tests.delete_at_teardown import DeleteAtTeardown

from .fake_catalog import FakeCatalog, catalog_row
from .trees import SEPARATOR, bookmark, folder, outline, values

WAIT_MS = 2000
OTHER = Path("T:/exported.json")
COMMANDS = ["Bookmark", "Toggle Bookmarks Dock", "Import Bookmarks...", "Export Bookmarks..."]


class Parts:
    """A menu over a catalog's bookmarks, with what it works on."""

    def __init__(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        menu: BookmarksMenu,
        store: BookmarksStore,
        dock: Mock,
        open_bookmark: Mock,
        catalog: FakeCatalog,
        records: BookmarkRecords,
    ) -> None:
        self.catalog = catalog
        self.records = records
        self.menu = menu
        self.store = store
        self.dock = dock
        self.open_bookmark = open_bookmark

    def texts(self, menu: QMenu | None = None) -> list[str]:
        """What a menu lists, a separator as ``-``.

        :param menu: the menu; the Bookmarks one by default.
        :returns: the entries.
        """
        return [
            "-" if action.isSeparator() else action.text().replace("&&", "%").replace("&", "").replace("%", "&")
            for action in (menu or self.menu).actions()
        ]

    def entry(self, text: str, menu: QMenu | None = None) -> QAction:
        """An entry of a menu.

        :param text: what it reads; ``-`` for the first separator.
        :param menu: the menu; the Bookmarks one by default.
        :returns: it.
        """
        return (menu or self.menu).actions()[self.texts(menu).index(text)]

    def submenu(self, text: str) -> BookmarkEntriesMenu:
        """A folder's menu.

        :param text: the folder's name.
        :returns: it.
        """
        return cast(BookmarkEntriesMenu, self.entry(text).menu())


@fixture(name="parts")
def fixture_parts(
    qtbot: QtBot, mocker: MockerFixture, delete_at_teardown: DeleteAtTeardown, state_files: MemoryStateFiles
) -> Parts:
    """A menu over a folder, a separator, a bookmark the catalog holds and one it does not.

    :param qtbot: pytest-qt fixture.
    :param mocker: pytest-mock fixture.
    :param delete_at_teardown: deletes what no widget owns.
    :param state_files: where the bookmarks file is.
    :returns: the menu and its parts, its records read.
    """
    file = RehucoFile.new()
    items = values(folder("anatomy", bookmark("a")), SEPARATOR, bookmark("c"), bookmark("d"))
    state_files.files[user_bookmarks_path(file.rehuco_id)] = json.dumps(items)  # pylint: disable=unsupported-assignment-operation
    store = delete_at_teardown(BookmarksStore(delete_at_teardown(RootCatalogSettings()), shared_identity_settings()))
    catalog = delete_at_teardown(FakeCatalog())
    catalog.rows = {uid: [catalog_row(uid)] for uid in "ac"}
    store.open_catalog(file)
    records = BookmarkRecords(store, cast(Any, catalog), store)
    open_bookmark = mocker.patch.object(BookmarkOpener, "open")
    opener = BookmarkOpener(store, cast(Any, catalog), mocker.Mock(), store)
    dock = mocker.Mock()
    dock.isClosed.return_value = True
    action = QAction("Bookmark", store)
    menu = BookmarksMenu(store, records, opener, action, dock)
    qtbot.addWidget(menu)
    qtbot.waitUntil(lambda: not records.holds("d"), timeout=WAIT_MS)
    menu.rebuild()
    return Parts(menu, store, dock, open_bookmark, catalog, records)


def test_the_commands_come_first_and_then_the_tree(parts: Parts) -> None:
    """**Test steps:**

    * open the menu twice over a tree
    * verify the commands, the tree once, a folder as a submenu, and the missing bookmark in red, its path as its
      tooltip
    """
    parts.menu.rebuild()

    assert parts.texts() == [*COMMANDS, "-", "Anatomy", "-", "C", "D"]
    assert parts.texts(parts.submenu("Anatomy")) == ["A"]
    assert [action.text() for action in parts.menu.missing] == ["D"]
    found = parts.store.find("d")
    assert found is not None and found.path and parts.entry("D").toolTip() == str(Path(found.path))
    assert parts.menu.toolTipsVisible() and parts.submenu("Anatomy").toolTipsVisible()
    assert not parts.submenu("Anatomy").missing


def test_an_open_menu_follows_what_is_learned_of_the_records(qtbot: QtBot, parts: Parts) -> None:
    """The records are read in the background, and the menu may open before a read lands.

    **Test steps:**

    * open the menu, then have the catalog lose one record and gain the other, in the menu and in a submenu
    * verify the entries are the same ones, the red ones and their tooltips following
    * close the menu, change the catalog again, and verify nothing is drawn anew until it opens
    """
    catalog, records = parts.catalog, parts.records
    parts.menu.popup(QPoint(0, 0))
    entries = parts.menu.actions()
    catalog.rows = {uid: [catalog_row(uid)] for uid in "cd"}

    catalog.rows_changed.emit(None)
    qtbot.waitUntil(lambda: records.holds("d") and not records.holds("a"), timeout=WAIT_MS)

    assert parts.menu.actions() == entries
    assert not parts.menu.missing and parts.entry("D").toolTip() == "D"
    inner = parts.submenu("Anatomy")
    assert [(action.text(), action.toolTip() != "A") for action in inner.missing] == [("A", True)]

    parts.menu.close()
    catalog.rows = {}
    catalog.rows_changed.emit(None)
    qtbot.waitUntil(lambda: not records.holds("d"), timeout=WAIT_MS)
    assert not parts.menu.missing


def test_with_no_catalog_there_are_the_commands_alone_disabled(parts: Parts) -> None:
    """**Test steps:**

    * close the catalog and open the menu
    * verify only the commands are there, those of the menu disabled
    """
    parts.store.close_catalog()

    parts.menu.rebuild()

    assert parts.texts() == COMMANDS
    assert not any(parts.entry(text).isEnabled() for text in COMMANDS[1:])


@mark.parametrize("closed", [True, False])
def test_toggle_is_in_step_with_the_dock(parts: Parts, closed: bool) -> None:
    """**Test steps:**

    * open the menu with the dock closed or open, and choose the entry
    * verify it was checked as the dock is open, and the dock was told the other
    """
    parts.dock.isClosed.return_value = closed
    parts.menu.rebuild()
    entry = parts.entry("Toggle Bookmarks Dock")
    assert entry.isChecked() != closed

    entry.trigger()

    parts.dock.toggleView.assert_called_once_with(closed)


def test_a_click_asks_for_the_preview(parts: Parts) -> None:
    """**Test steps:**

    * trigger a bookmark in the menu and one in a submenu
    * verify each asked for its record in the preview
    """
    parts.entry("C").trigger()
    parts.entry("A", parts.submenu("Anatomy")).trigger()

    assert [(call.args, call.kwargs) for call in parts.open_bookmark.call_args_list] == [
        (("c",), {"preview": True}),
        (("a",), {"preview": True}),
    ]


def test_a_right_click_asks_for_the_context_menu_and_triggers_nothing(qtbot: QtBot, parts: Parts) -> None:
    """**Test steps:**

    * right-click a bookmark of the open menu, and send its context menu event, then one below the entries
    * verify only the entry was asked about, and nothing was opened or closed
    """
    parts.menu.popup(QPoint(0, 0))
    asked: list[object] = []
    parts.menu.context_requested.disconnect()
    parts.menu.context_requested.connect(lambda action, _position: asked.append(action))
    at = parts.menu.actionGeometry(parts.entry("C")).center()

    qtbot.mouseClick(parts.menu, Qt.MouseButton.RightButton, pos=at)
    for where in (at, QPoint(at.x(), 5000)):
        QApplication.sendEvent(
            parts.menu, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, where, parts.menu.mapToGlobal(where))
        )

    assert asked == [parts.entry("C")]
    assert parts.menu.isVisible()
    parts.open_bookmark.assert_not_called()
    qtbot.mouseClick(parts.menu, Qt.MouseButton.LeftButton, pos=at)
    parts.open_bookmark.assert_called_once_with("c", preview=True)


def test_a_right_click_outside_closes_the_menu(qtbot: QtBot, parts: Parts) -> None:
    """**Test steps:**

    * open the menu and right-click outside it
    * verify it closed, as on any other press there
    """
    parts.menu.popup(QPoint(200, 200))
    assert parts.menu.isVisible()

    qtbot.mouseClick(parts.menu, Qt.MouseButton.RightButton, pos=QPoint(-60, -60))

    assert parts.menu.isHidden()


def choose(mocker: MockerFixture, text: str | None) -> list[list[tuple[str, bool]]]:
    """Replace the wait on the context menu with a choice from it.

    :param mocker: pytest-mock fixture.
    :param text: how the chosen command starts; ``None`` for none.
    :returns: what each menu shown held, filled as they are shown.
    """
    shown: list[list[tuple[str, bool]]] = []

    def pick(menu: QMenu, _position: QPoint) -> QAction | None:
        entries = {action.text().replace("&", "").rstrip("."): action for action in menu.actions() if action.text()}
        shown.append([(name, action.isEnabled()) for name, action in entries.items()])
        return entries[text] if text is not None else None

    mocker.patch.object(BookmarksMenu, "exec_context_menu", side_effect=pick)
    return shown


@mark.parametrize("entry, can_open, can_rename", [("Anatomy", True, True), ("C", True, True), ("-", False, False)])
def test_the_context_menu_allows_what_the_entry_does(
    parts: Parts, mocker: MockerFixture, entry: str, can_open: bool, can_rename: bool
) -> None:
    """**Test steps:**

    * ask for the menu on a folder, a bookmark and a separator, and choose nothing
    * verify the five commands and which are enabled
    """
    shown = choose(mocker, None)
    action = parts.menu.actions()[parts.texts().index("Anatomy") + 1] if entry == "-" else parts.entry(entry)

    parts.menu.context_requested.emit(action, QPoint())

    assert shown == [
        [
            ("Open", can_open),
            ("Rename", can_rename),
            ("Delete", True),
            ("Create Folder", True),
            ("Add Separator", True),
        ]
    ]


def test_a_command_of_the_menu_has_no_context_menu(parts: Parts, mocker: MockerFixture) -> None:
    """**Test steps:**

    * ask for the menu on one of the commands
    * verify none is shown
    """
    shown = choose(mocker, None)

    parts.menu.context_requested.emit(parts.entry("Import Bookmarks..."), QPoint())

    assert not shown


@mark.parametrize(
    "command, expected",
    [
        ("Delete", [["anatomy", "a"], "-", "d"]),
        ("Create Folder", [["anatomy", "a"], "-", "c", ["new"], "d"]),
        ("Add Separator", [["anatomy", "a"], "-", "c", "-", "d"]),
    ],
)
def test_a_chosen_command_closes_the_menu_and_acts_on_the_entry(
    parts: Parts, mocker: MockerFixture, command: str, expected: list[Any]
) -> None:
    """**Test steps:**

    * choose a command on a bookmark of the open menu
    * verify the menu closed and the tree
    """
    choose(mocker, command)
    mocker.patch.object(QInputDialog, "getText", return_value=("New", True))
    mocker.patch("rehuco_agent.bookmarks.bookmarks_store.uuid4", return_value="new")
    close = mocker.patch.object(BookmarksMenu, "close")

    parts.menu.context_requested.emit(parts.entry("C"), QPoint())

    close.assert_called_once()
    assert outline(parts.store.tree) == expected


def test_open_from_the_context_menu_opens_rather_than_previews(parts: Parts, mocker: MockerFixture) -> None:
    """**Test steps:**

    * choose *Open* on a folder
    * verify its bookmark was opened, not previewed
    """
    choose(mocker, "Open")

    parts.menu.context_requested.emit(parts.entry("Anatomy"), QPoint())

    parts.open_bookmark.assert_called_once_with("a")


@mark.parametrize("typed, expected", [(("Heads", True), "Heads"), (("Heads", False), "C"), (("  ", True), "C")])
def test_rename_asks_in_a_box(parts: Parts, mocker: MockerFixture, typed: tuple[str, bool], expected: str) -> None:
    """**Test steps:**

    * choose *Rename...* on a bookmark, and accept a name, cancel, or leave it blank
    * verify the box started on the name, and the bookmark's name
    """
    choose(mocker, "Rename")
    box = mocker.patch.object(QInputDialog, "getText", return_value=typed)

    parts.menu.context_requested.emit(parts.entry("C"), QPoint())

    assert box.call_args.kwargs["text"] == "C"
    found = parts.store.find("c")
    assert found is not None and found.name == expected


def test_folders_and_separators_inside_a_folder_are_listed_and_rebuilt(
    parts: Parts, state_files: MemoryStateFiles
) -> None:
    """**Test steps:**

    * import a folder holding a folder and a separator, and open the menu twice
    * verify the submenu lists both, and the top level holds the folder once
    """
    state_files.files[OTHER] = json.dumps(values(folder("outer", folder("inner"), SEPARATOR)))  # pylint: disable=unsupported-assignment-operation
    assert not parts.store.import_from(OTHER)

    parts.menu.rebuild()
    parts.menu.rebuild()

    assert parts.texts().count("Outer") == 1
    assert parts.texts(parts.submenu("Outer")) == ["Inner", "-"]


def test_a_missing_bookmark_is_painted_over_in_red(parts: Parts) -> None:
    """**Test steps:**

    * grab the menu with a bookmark the catalog does not hold, and one holding none
    * verify red is painted in the first and not in the second
    """
    reds = []
    for menu in (parts.menu, parts.submenu("Anatomy")):
        menu.ensurePolished()
        # subpixel antialiasing, which some Linux machines use, edges plain text with reddish pixels
        font = menu.font()
        font.setStyleStrategy(QFont.StyleStrategy.NoSubpixelAntialias)
        menu.setFont(font)
        menu.resize(menu.sizeHint())
        image = menu.grab().toImage()
        entry = menu.actionGeometry(menu.actions()[-1])
        reds.append(
            any(
                (color := image.pixelColor(x, y)).red() > color.green() + 60 and color.red() > color.blue() + 60
                for x in range(entry.left(), entry.right())
                for y in range(entry.top(), entry.bottom())
            )
        )

    assert reds == [True, False]


def test_the_wait_on_the_context_menu_is_the_menus_own(parts: Parts, mocker: MockerFixture) -> None:
    """**Test steps:**

    * ask for the choice from a menu whose own wait is replaced
    * verify what it chose is handed on
    """
    context_menu = mocker.Mock()

    assert parts.menu.exec_context_menu(context_menu, QPoint()) is context_menu.exec.return_value


def test_a_separator_is_not_renamed(parts: Parts, mocker: MockerFixture) -> None:
    """**Test steps:**

    * have *Rename...*, disabled for a separator, run on one all the same
    * verify nothing is asked
    """
    choose(mocker, "Rename")
    box = mocker.patch.object(QInputDialog, "getText")
    separator = parts.menu.actions()[parts.texts().index("Anatomy") + 1]

    parts.menu.context_requested.emit(separator, QPoint())

    box.assert_not_called()


# region import and export


@mark.parametrize("command", ["Import Bookmarks...", "Export Bookmarks..."])
@mark.parametrize("path", ["", OTHER.as_posix()], ids=["canceled", "chosen"])
def test_import_and_export_work_on_the_chosen_file(
    parts: Parts, mocker: MockerFixture, state_files: MemoryStateFiles, command: str, path: str
) -> None:
    """**Test steps:**

    * choose a command, and cancel the file dialog or name a file
    * verify the file was read into the tree or written, only when named, and nothing failed
    """
    state_files.files[OTHER] = json.dumps(values(bookmark("z")))  # pylint: disable=unsupported-assignment-operation
    mocker.patch.object(QFileDialog, "getOpenFileName", return_value=(path, ""))
    mocker.patch.object(QFileDialog, "getSaveFileName", return_value=(path, ""))
    failed = mocker.Mock()
    parts.menu.failed.connect(failed)

    parts.entry(command).trigger()

    assert (parts.store.find("z") is not None) == (bool(path) and command.startswith("Import"))
    assert ('"anatomy"' in state_files.files[OTHER]) == (bool(path) and command.startswith("Export"))
    failed.assert_not_called()


@mark.parametrize("command, asked", [("Import", "getOpenFileName"), ("Export", "getSaveFileName")])
def test_what_fails_is_said(parts: Parts, mocker: MockerFixture, command: str, asked: str) -> None:
    """**Test steps:**

    * import a file that is not there, or export to one that cannot be written
    * verify the failure is said, and the tree is as it was
    """
    mocker.patch.object(QFileDialog, asked, return_value=(OTHER.as_posix(), ""))
    mocker.patch("rehuco_agent.settings.state_file.write_state_file", return_value=False)
    failed = mocker.Mock()
    parts.menu.failed.connect(failed)
    before = outline(parts.store.tree)

    parts.entry(f"{command} Bookmarks...").trigger()

    failed.assert_called_once()
    assert failed.call_args.args[0].startswith(f"Failed to {command.lower()} the bookmarks. ")  # pylint: disable=no-member  # a mock's
    assert outline(parts.store.tree) == before


# endregion
