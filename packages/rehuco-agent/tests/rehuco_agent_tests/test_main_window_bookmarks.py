"""Tests for the main window giving the bookmarks the catalog that is open (#780)."""

from pytest import fixture, mark
from pytestqt.qtbot import QtBot
from rehuco_agent.bookmarks.bookmarks_store import shared_bookmarks_store
from rehuco_agent.main_window import MainWindow
from rehuco_agent.rehuco import RootCatalog
from rehuco_core import RehucoFile

from .test_main_window import mock_persistent_settings  # noqa: F401  # pylint: disable=unused-import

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
