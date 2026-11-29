"""Tests for the main window's banner saying which roots of the open ``.rehuco`` overlap (#498), whichever docks are
showing.

What the overlaps say is ``test_root_overlaps``' subject: here what they say is patched, and the window's catalog
told it changed.
"""

from borco_pyside.logging import LogModel
from borco_pyside.widgets import MessageBanner, MessageBannerSeverity
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from pytest import mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.main_window import MainWindow
from rehuco_agent.rehuco.root_overlaps import RootOverlaps

from .test_main_window import mock_persistent_settings  # noqa: F401  # pylint: disable=unused-import
from .test_main_window_verify import catalog_of

pytestmark = mark.usefixtures("stub_settings_pages", "stub_sub_docks")
"""Every window here is built over stub settings pages, and every document it opens over stub sub-docks (#545)."""


def banner_rows(banner: MessageBanner) -> list[tuple[str, str]]:
    """What the banner shows: each row's severity and message.

    :param banner: the banner.
    :returns: ``(severity, text)`` per row, in order.
    """
    return [(row.severity.value, row.text) for row in banner.rows]


def test_the_banner_says_the_open_catalogs_overlaps_and_hides_once_clean(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Each line the catalog's overlaps say is a warning row on the window's banner; with nothing to say, the banner
    is gone.

    **Test steps:**

    * build a window; make the overlaps say two lines and say they changed
    * verify the banner shows both as warnings
    * make them say nothing and say they changed
    * verify the banner is hidden and holds no rows
    """
    window = MainWindow()
    qtbot.addWidget(window)
    banner = window.findChild(MessageBanner, "banner")
    assert banner is not None
    overlaps = catalog_of(window).overlaps
    messages = mocker.patch.object(RootOverlaps, "messages", new_callable=mocker.PropertyMock)

    messages.return_value = ["Roots overlap: one.", "Roots overlap: two."]
    overlaps.changed.emit()
    assert banner_rows(banner) == [
        (MessageBannerSeverity.WARNING.value, "Roots overlap: one."),
        (MessageBannerSeverity.WARNING.value, "Roots overlap: two."),
    ]
    assert not banner.isHidden()

    messages.return_value = []
    overlaps.changed.emit()
    assert not banner_rows(banner)
    assert banner.isHidden()


def test_a_double_click_on_the_windows_banner_opens_the_windows_log_at_its_record(
    mocker: MockerFixture, qtbot: QtBot
) -> None:
    """The window's banner keeps its records in the window's own Log dock, hidden until a double-click shows it with
    that banner's record selected (#709).

    **Test steps:**

    * build and show a window; make the overlaps say one line and say they changed
    * double-click the banner's text with the mouse
    * verify the Log dock is shown, and the overlap's record is the one selected
    """
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    banner = window.findChild(MessageBanner, "banner")
    assert banner is not None
    log_dock = window._MainWindow__log_dock  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert log_dock.isClosed()
    messages = mocker.patch.object(RootOverlaps, "messages", new_callable=mocker.PropertyMock)
    messages.return_value = ["Roots overlap: one."]
    catalog_of(window).overlaps.changed.emit()
    qtbot.wait(10)
    row = banner.findChildren(MessageBanner.RowWidget)[0]

    QTest.mouseDClick(row.text_label, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(4, 4))

    assert not log_dock.isClosed()
    view = window.log_widget._LogWidget__ui.log_view  # type: ignore[attr-defined]  # pylint: disable=protected-access
    selected = view.selectionModel().selectedRows()
    assert [index.data(LogModel.Roles.ENTRY).message for index in selected] == ["Roots overlap: one."]
