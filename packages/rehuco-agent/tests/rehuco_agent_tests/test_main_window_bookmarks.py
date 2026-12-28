"""Tests for the main window giving the bookmarks the catalog that is open (#780), and their dock a place (#781)."""

import json
from pathlib import Path
from typing import Any

import PySide6QtAds as QtAds
from borco_pyside.widgets import MessageBanner, MessageBannerSeverity
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLineEdit
from pytest import fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.bookmarks.bookmark_opener import BookmarkOpener
from rehuco_agent.bookmarks.bookmarks_dock import BookmarksDock
from rehuco_agent.bookmarks.bookmarks_menu import BookmarksMenu
from rehuco_agent.bookmarks.bookmarks_store import shared_bookmarks_store
from rehuco_agent.bookmarks.bookmarks_toolbar import BookmarksToolBar
from rehuco_agent.main_window import BOOKMARKS_DOCK_OBJECT_NAME, MainWindow
from rehuco_agent.rehuco import RootCatalog
from rehuco_agent.rehuco.browsers_dock import BrowsersDock
from rehuco_agent.settings.main_window_settings import MainWindowSettings
from rehuco_agent.settings.ui.identity_page import IdentityPage
from rehuco_core import RehucoFile, Relocation
from rehuco_core.bookmarks import ItemKind, ItemRef

from rehuco_agent_tests.bookmarks_isolation import user_bookmarks_path

from .conftest import MemoryCatalogStateStore, MemoryStateFiles
from .test_main_window import mock_persistent_settings  # noqa: F401  # pylint: disable=unused-import
from .test_main_window_root_overlaps import banner_rows

pytestmark = mark.usefixtures("stub_settings_pages", "stub_sub_docks")
"""Every window here is built over stub settings pages, and every document it opens over stub sub-docks (#545)."""


@fixture(name="window")
def fixture_window(qtbot: QtBot) -> MainWindow:
    """A window with no catalog open.

    :param qtbot: pytest-qt fixture.
    :returns: the window.
    """
    window = MainWindow()
    qtbot.addWidget(window)
    return window


def test_the_bookmarks_follow_the_open_catalog(window: MainWindow) -> None:
    """**Test steps:**

    * have the window's catalog say a file was opened, and then that it is let go
    * verify the shared bookmarks are that catalog's, and then no one's
    """
    catalog = window.findChild(RootCatalog)
    assert catalog is not None
    file = RehucoFile.new()

    catalog.opened.emit(file)
    assert shared_bookmarks_store().catalog_id == file.rehuco_id

    catalog.closing.emit(file)
    assert shared_bookmarks_store().catalog_id is None


def test_the_browsers_mark_what_the_open_catalogs_bookmarks_hold(window: MainWindow, mocker: MockerFixture) -> None:
    """**Test steps:**

    * open a catalog, bookmark a record, take the bookmark away, bookmark it again and let the catalog go
    * verify the browsers were told what is bookmarked after each change, and nothing once the catalog is gone
    """
    catalog = window.findChild(RootCatalog)
    assert catalog is not None
    marked = mocker.patch.object(BrowsersDock, "set_bookmarked")
    store, file = shared_bookmarks_store(), RehucoFile.new()
    catalog.opened.emit(file)

    assert store.add("a", "A", Path("a/info.rehu"))
    marked.assert_called_with(frozenset({"a"}))

    assert store.delete([ItemRef(ItemKind.BOOKMARK, "a")])
    marked.assert_called_with(frozenset())

    assert store.add("a", "A", Path("a/info.rehu"))
    marked.assert_called_with(frozenset({"a"}))

    catalog.closing.emit(file)
    marked.assert_called_with(frozenset())


def test_the_browsers_are_saved_before_the_bookmarks_are_let_go(
    window: MainWindow, mocker: MockerFixture, catalog_store: MemoryCatalogStateStore
) -> None:
    """A browser filtered by ``bookmark:yes`` would lose its rows, and the selection saved with it, if the bookmarks
    went first (#786).

    **Test steps:**

    * open a catalog and bookmark a record, then have the catalog let go
    * verify the browsers were told that nothing is bookmarked only once their layout was saved
    """
    catalog = window.findChild(RootCatalog)
    assert catalog is not None
    file = RehucoFile.new()
    catalog.opened.emit(file)
    assert shared_bookmarks_store().add("a", "A", Path("a/info.rehu"))
    saved: list[bool] = []
    mocker.patch.object(
        BrowsersDock,
        "set_bookmarked",
        side_effect=lambda _uids: saved.append(catalog_store.load(file.rehuco_id).layout is not None),
    )

    catalog.closing.emit(file)

    assert saved and all(saved)


def entries(menu: BookmarksMenu) -> list[str]:
    """What the menu lists as it opens, which is when it is made anew.

    :param menu: the menu.
    :returns: its entries' texts.
    """
    menu.aboutToShow.emit()
    return [action.text() for action in menu.actions()]


def test_another_current_user_changes_the_menu_and_the_browsers_marks(
    window: MainWindow, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """**Test steps:**

    * open a catalog and bookmark a record, then apply another name on the Identity page
    * verify the menu lost the bookmark and the browsers were told that nothing is bookmarked
    * apply the first name again, and verify both have it back
    """
    catalog = window.findChild(RootCatalog)
    menu = window.findChild(BookmarksMenu)
    assert catalog is not None and menu is not None
    catalog.opened.emit(RehucoFile.new())
    assert shared_bookmarks_store().add("a", "Sculpting", Path("a/info.rehu"))
    marked = mocker.patch.object(BrowsersDock, "set_bookmarked")
    page = IdentityPage()
    qtbot.addWidget(page)
    edit = page.findChild(QLineEdit, "current_username_edit")
    assert edit is not None
    first = edit.text()
    assert "Sculpting" in entries(menu)

    edit.setText("someone else")
    page.save_changes()
    marked.assert_called_with(frozenset())
    assert "Sculpting" not in entries(menu)

    edit.setText(first)
    page.save_changes()
    marked.assert_called_with(frozenset({"a"}))
    assert "Sculpting" in entries(menu)


def test_a_rename_reaches_the_bookmarks_file(window: MainWindow, state_files: MemoryStateFiles) -> None:
    """**Test steps:**

    * open a catalog and bookmark a record, then have the window's rename barrier run a rename of its folder
    * verify the file holds the new path
    """
    catalog = window.findChild(RootCatalog)
    assert catalog is not None
    file = RehucoFile.new()
    catalog.opened.emit(file)
    source, destination = Path.cwd() / "old name", Path.cwd() / "new name"
    assert shared_bookmarks_store().add("a", "A", source / "info.rehu")
    coordinator = window._MainWindow__rename_coordinator  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    coordinator.run(source / "info.rehu", lambda: Relocation(((source, destination),)))

    [item] = json.loads(state_files.files[user_bookmarks_path(file.rehuco_id)])["items"]
    assert item["path"] == (destination / "info.rehu").as_posix()


def test_the_banner_says_that_a_newer_version_saved_the_bookmarks(
    window: MainWindow, state_files: MemoryStateFiles
) -> None:
    """**Test steps:**

    * have the window's catalog say a file was opened whose bookmarks a later version saved
    * verify the window's banner warns of it, and is empty once the catalog is let go
    """
    catalog = window.findChild(RootCatalog)
    assert catalog is not None
    banner = window.findChild(MessageBanner, "banner")
    assert banner is not None
    file = RehucoFile.new()
    state_files.files[user_bookmarks_path(file.rehuco_id)] = json.dumps({"version": 2, "items": []})  # pylint: disable=unsupported-assignment-operation

    catalog.opened.emit(file)
    [(severity, text)] = banner_rows(banner)
    assert severity == MessageBannerSeverity.WARNING.value
    assert "newer version" in text

    catalog.closing.emit(file)
    assert not banner_rows(banner)


def bookmarks_dock(window: MainWindow) -> Any:
    """The window's Bookmarks dock.

    :param window: the window.
    :returns: the QtAds dock.
    """
    manager = window.findChild(QtAds.CDockManager)
    assert manager is not None
    dock = manager.findDockWidget(BOOKMARKS_DOCK_OBJECT_NAME)
    assert dock is not None
    return dock


def test_the_dock_is_closed_until_its_toggle_opens_it(window: MainWindow) -> None:
    """**Test steps:**

    * verify a first window's Bookmarks dock is closed, and the menu's entry unchecked and with an icon
    * trigger the entry, and verify the dock is open
    """
    dock = bookmarks_dock(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert dock.isClosed()
    assert not ui.bookmarks_action.isChecked() and not ui.bookmarks_action.icon().isNull()
    assert dock.toggleViewAction() in ui.action_bar.actions()

    ui.bookmarks_action.trigger()

    assert not dock.isClosed()


def test_a_bookmark_opens_by_the_ordinary_route_or_says_why_not(window: MainWindow, mocker: MockerFixture) -> None:
    """**Test steps:**

    * have the window's opener ask for a file, and verify the window opens it
    * have it refuse, and verify the status bar says so
    """
    opener = window.findChild(BookmarkOpener)
    assert opener is not None
    open_file = mocker.patch.object(MainWindow, "open_file")
    path = Path.cwd() / "record" / "info.rehu"

    opener.open_requested.emit(path)
    open_file.assert_called_once_with(path)

    opener.refused.emit("Failed to open the bookmark A.")
    assert window.statusBar().currentMessage() == "Failed to open the bookmark A."


def test_the_docks_layout_is_kept_with_the_windows(window: MainWindow, mocker: MockerFixture) -> None:
    """**Test steps:**

    * have the dock say its state is a certain one, and save the window's layout
    * restore that layout, and verify the dock is handed the same state
    """
    dock = bookmarks_dock(window)
    mocker.patch.object(BookmarksDock, "save_state", return_value=b"a state")
    restore = mocker.patch.object(BookmarksDock, "restore_state")

    state = window._MainWindow__outer_dock_state(dock)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    window._MainWindow__restore_outer_dock_state(dock, state)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    restore.assert_called_once_with(b"a state")


def test_the_menu_is_between_browsers_and_view(window: MainWindow) -> None:
    """**Test steps:**

    * read the menu bar
    * verify Bookmarks stands between Browsers and View
    """
    titles = [action.text().replace("&", "") for action in window.menuBar().actions()]

    at = titles.index("Bookmarks")
    assert titles[at - 1 : at + 2] == ["Browsers", "Bookmarks", "View"]


def test_the_toolbar_is_shown_or_hidden_from_view_and_restored(mocker: MockerFixture, qtbot: QtBot) -> None:
    """**Test steps:**

    * verify a first window has the Bookmarks toolbar along the top, movable, not hidden, its toggle in ``View``
    * hide it from ``View``, move it to the bottom, and save the window
    * verify a second window given that state restores both
    """
    first = MainWindow()
    qtbot.addWidget(first)
    toolbar = first.findChild(BookmarksToolBar)
    assert toolbar is not None
    toggle = toolbar.toggleViewAction()
    ui = first._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert toggle in ui.view_menu.actions()
    assert first.toolBarArea(toolbar) == Qt.ToolBarArea.TopToolBarArea
    assert toolbar.isMovable() and not toolbar.isHidden()

    # an unshown window's toggle reads unchecked, which a shown one's does not
    toggle.setChecked(True)
    toggle.trigger()
    first.addToolBar(Qt.ToolBarArea.BottomToolBarArea, toolbar)
    first._MainWindow__save_window_state()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    saved = first._MainWindow__window_settings.toolbars_state  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    def fake_load(self: MainWindowSettings, path: object = None) -> None:
        del path
        self.toolbars_state = saved

    mocker.patch.object(MainWindowSettings, "load", fake_load)
    second = MainWindow()
    qtbot.addWidget(second)

    restored = second.findChild(BookmarksToolBar)
    assert restored is not None
    assert second.toolBarArea(restored) == Qt.ToolBarArea.BottomToolBarArea
    assert restored.isHidden()


def test_a_preview_asked_for_and_a_failed_import_reach_the_window(qtbot: QtBot, mocker: MockerFixture) -> None:
    """**Test steps:**

    * have the window's opener ask for a preview, and the menu say an import failed
    * verify the file is shown in the preview, and the banner says so
    """
    preview = mocker.patch.object(MainWindow, "show_in_preview")
    window = MainWindow()
    qtbot.addWidget(window)
    opener = window.findChild(BookmarkOpener)
    menu = window.findChild(BookmarksMenu)
    banner = window.findChild(MessageBanner, "banner")
    assert opener is not None and menu is not None and banner is not None
    path = Path.cwd() / "record" / "info.rehu"

    opener.preview_requested.emit(path)
    menu.failed.emit("Failed to import the bookmarks.")

    preview.assert_called_once_with(path)
    assert banner_rows(banner) == [(MessageBannerSeverity.ERROR.value, "Failed to import the bookmarks.")]


def test_the_menus_toggle_opens_and_closes_the_dock(window: MainWindow) -> None:
    """**Test steps:**

    * trigger the menu's toggle twice, enabled as with a catalog open
    * verify the dock opened, and then closed
    """
    menu = window.findChild(BookmarksMenu)
    assert menu is not None
    toggle = next(action for action in menu.actions() if "Toggle" in action.text())
    toggle.setEnabled(True)
    dock = bookmarks_dock(window)

    toggle.trigger()
    assert not dock.isClosed()

    toggle.trigger()
    assert dock.isClosed()
