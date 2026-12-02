"""Tests for the main window's side of the catalog caches (#731): ``Tools`` > ``Manage Caches...`` and the button of
Roots > Catalog Caches open the manager, a removal has the page read again, and the open catalog is told to both.

What the page and the dialog show is their own tests' subject: here they are stand-ins.
"""

from unittest.mock import PropertyMock
from uuid import uuid4

from pytest import fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.main_window import MainWindow
from rehuco_agent.rehuco import RootCatalog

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


def test_the_tools_action_opens_the_manager_and_deletes_it_after(window: MainWindow, mocker: MockerFixture) -> None:
    """The manager is built for each opening and deleted after it, so a closed one is not left listening, and what
    it removes has the page read the caches again.

    **Test steps:**

    * replace the dialog class, and trigger ``manage_caches_action``
    * verify the dialog was built over the window's question about the open catalog, its removals are connected to the
      page's refresh, it was shown modally, and it was then deleted
    """
    dialog = mocker.MagicMock()
    built = mocker.patch("rehuco_agent.main_window.CatalogCachesDialog", return_value=dialog)

    window._MainWindow__ui.manage_caches_action.trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    built.assert_called_once_with(
        window._MainWindow__open_catalog_id,  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
        parent=window,
    )
    dialog.caches_removed.connect.assert_called_once_with(
        window._MainWindow__catalog_caches_page.refresh  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    )
    dialog.exec.assert_called_once()
    dialog.deleteLater.assert_called_once()


def test_the_pages_button_opens_the_same_manager(window: MainWindow, mocker: MockerFixture) -> None:
    """**Test steps:**

    * replace the dialog class, and emit the page's ``manage_requested``
    * verify the dialog was built and shown
    """
    dialog = mocker.MagicMock()
    built = mocker.patch("rehuco_agent.main_window.CatalogCachesDialog", return_value=dialog)

    window._MainWindow__catalog_caches_page.manage_requested.emit()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    built.assert_called_once()
    dialog.exec.assert_called_once()


def test_the_open_catalogs_id_is_the_open_files_and_none_without_one(window: MainWindow, mocker: MockerFixture) -> None:
    """**Test steps:**

    * ask the window for the open catalog's id with no catalog open
    * open one, as the root catalog answers it, and ask again
    * verify the first is ``None`` and the second the file's id
    """
    ask = window._MainWindow__open_catalog_id  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    file = mocker.Mock(rehuco_id=uuid4())

    assert ask() is None

    mocker.patch.object(RootCatalog, "file", new_callable=PropertyMock, return_value=file)
    assert ask() == file.rehuco_id


def test_a_change_of_the_open_catalog_is_told_to_the_page(window: MainWindow, mocker: MockerFixture) -> None:
    """**Test steps:**

    * spy on the page's ``on_catalog_changed``
    * have the root catalog announce its path changed, as an open and a close do
    * verify the page was told each time
    """
    page = window._MainWindow__catalog_caches_page  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    told = mocker.patch.object(page, "on_catalog_changed")
    catalog = window._MainWindow__root_catalog  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    catalog.rehuco_path_changed.emit(None)
    catalog.rehuco_path_changed.emit(mocker.Mock())

    assert told.call_count == 2
