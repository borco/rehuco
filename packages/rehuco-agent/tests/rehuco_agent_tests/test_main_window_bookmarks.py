"""Tests for the main window giving the bookmarks the catalog that is open (#780)."""

import json

from borco_pyside.widgets import MessageBanner, MessageBannerSeverity
from pytest import fixture, mark
from pytestqt.qtbot import QtBot
from rehuco_agent.bookmarks.bookmarks_store import default_bookmarks_path, shared_bookmarks_store
from rehuco_agent.main_window import MainWindow
from rehuco_agent.rehuco import RootCatalog
from rehuco_core import RehucoFile

from .conftest import MemoryStateFiles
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
    state_files.files[default_bookmarks_path(file.rehuco_id)] = json.dumps({"version": 2, "items": []})

    catalog.opened.emit(file)
    [(severity, text)] = banner_rows(banner)
    assert severity == MessageBannerSeverity.WARNING.value
    assert "newer version" in text

    catalog.closing.emit(file)
    assert not banner_rows(banner)
