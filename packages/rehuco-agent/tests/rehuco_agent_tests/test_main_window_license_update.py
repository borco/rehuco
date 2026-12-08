"""Tests for the main window's part in the License Update (#724, [[assets#licenses]]): the banner a *Refresh License*
that found changed texts leaves beside the roots' overlaps, its *Update…* button, and a License dock's [Update], each
opening the License Update.

What the refresh's notice says is ``test_license_refresh``'s subject, and the dialog ``test_license_update``'s: here the
refresh is made to have found changed records, and the License Update's opening is patched.
"""

from pathlib import Path
from unittest.mock import Mock

from borco_pyside.widgets import MessageBanner, MessageBannerSeverity
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QToolButton
from pytest import mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.main_window import MainWindow
from rehuco_agent.rehuco.license_refresh import UPDATE_ACTION_TEXT, LicenseRefresh
from rehuco_agent.rehuco.license_update import LicenseUpdate
from rehuco_agent.rehuco.license_update_relay import LicenseUpdateRequest, shared_license_update_relay
from rehuco_agent.rehuco.root_overlaps import RootOverlaps

from .test_main_window import mock_persistent_settings  # noqa: F401  # pylint: disable=unused-import
from .test_main_window_root_overlaps import banner_rows

pytestmark = mark.usefixtures("stub_settings_pages", "stub_sub_docks")
"""Every window here is built over stub settings pages, and every document it opens over stub sub-docks (#545)."""


def window_with_open_patched(qtbot: QtBot, mocker: MockerFixture) -> tuple[MainWindow, Mock]:
    """A shown window whose License Update's opening is a stand-in.

    :param qtbot: pytest-qt fixture.
    :param mocker: pytest-mock fixture.
    :returns: the window, and the stand-in for :meth:`~rehuco_agent.rehuco.license_update.LicenseUpdate.open`.
    """
    opened = mocker.patch.object(LicenseUpdate, "open")
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    return window, opened


def found_changed(window: MainWindow, *records: Path) -> LicenseRefresh:
    """Make the window's refresh have ended with records holding a changed text, and say so.

    :param window: the window.
    :param records: the records.
    :returns: the refresh.
    """
    refresh = window._MainWindow__license_refresh  # type: ignore[attr-defined]  # pylint: disable=protected-access
    refresh._LicenseRefresh__changed = records  # pylint: disable=protected-access
    refresh.notices_changed.emit()
    return refresh


def test_the_banner_says_what_a_refresh_found_after_the_overlaps_and_update_opens_the_license_update(
    qtbot: QtBot, mocker: MockerFixture, tmp_path: Path
) -> None:
    """**Test steps:**

    * build a window whose catalog's overlaps say a line, and make a refresh have found two records changed
    * verify the banner shows the overlap, then the refresh's warning
    * click the warning's *Update…* button
    * verify the License Update was opened for every changed license
    """
    window, opened = window_with_open_patched(qtbot, mocker)
    mocker.patch.object(RootOverlaps, "messages", new_callable=mocker.PropertyMock, return_value=["Roots overlap."])
    banner = window.findChild(MessageBanner, "banner")
    assert banner is not None

    found_changed(window, tmp_path / "a.rehu", tmp_path / "b.rehu")

    warning = MessageBannerSeverity.WARNING.value
    assert banner_rows(banner) == [
        (warning, "Roots overlap."),
        (warning, "Refresh License: 2 records hold licenses whose text differs from the store's."),
    ]
    qtbot.wait(10)
    [update] = [
        button
        for button in banner.findChildren(QToolButton)
        if button.defaultAction() is not None and button.defaultAction().text() == UPDATE_ACTION_TEXT
    ]
    QTest.mouseClick(update, Qt.MouseButton.LeftButton)

    opened.assert_called_once_with()


def test_dismissing_the_refresh_s_warning_keeps_the_overlaps(
    qtbot: QtBot, mocker: MockerFixture, tmp_path: Path
) -> None:
    """**Test steps:**

    * make a refresh have found a record changed, beside an overlap
    * click the warning's dismiss button
    * verify the banner holds the overlap alone
    """
    window, _ = window_with_open_patched(qtbot, mocker)
    mocker.patch.object(RootOverlaps, "messages", new_callable=mocker.PropertyMock, return_value=["Roots overlap."])
    banner = window.findChild(MessageBanner, "banner")
    assert banner is not None
    found_changed(window, tmp_path / "a.rehu")
    qtbot.wait(10)
    row = next(row for row in banner.findChildren(MessageBanner.RowWidget) if row.row.text.startswith("Refresh"))
    assert row.dismiss_button is not None

    QTest.mouseClick(row.dismiss_button, Qt.MouseButton.LeftButton)

    assert banner_rows(banner) == [(MessageBannerSeverity.WARNING.value, "Roots overlap.")]


def test_the_rows_a_license_job_wrote_are_read_again_by_the_browsers(qtbot: QtBot, mocker: MockerFixture) -> None:
    """**Test steps:**

    * build a window, and have its refresh say the rows a license job wrote
    * verify the Root Catalog said them as rows changed, which the browsers read again
    """
    window, _ = window_with_open_patched(qtbot, mocker)
    refresh = window._MainWindow__license_refresh  # type: ignore[attr-defined]  # pylint: disable=protected-access
    root_catalog = window._MainWindow__root_catalog  # type: ignore[attr-defined]  # pylint: disable=protected-access

    with qtbot.waitSignal(root_catalog.rows_changed, timeout=1000) as said:
        refresh.rows_touched.emit({4, 5})

    assert said.args == [{4, 5}]


def test_a_license_dock_s_update_opens_the_license_update_for_its_license(
    qtbot: QtBot, mocker: MockerFixture, tmp_path: Path
) -> None:
    """**Test steps:**

    * build a window, and send the request a License dock's [Update] sends
    * verify the License Update was opened with it
    """
    _, opened = window_with_open_patched(qtbot, mocker)
    asked = LicenseUpdateRequest("fab-standard", "https://www.fab.com/eula", "old-hash", tmp_path / "info.rehu")

    shared_license_update_relay().requested.emit(asked)

    opened.assert_called_once_with(asked)
