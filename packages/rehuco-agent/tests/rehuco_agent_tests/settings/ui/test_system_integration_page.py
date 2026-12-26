"""Tests for SystemIntegrationPage: the page of the platform's own frames (#508)."""

from PySide6.QtWidgets import QFrame
from pytestqt.qtbot import QtBot
from rehuco_agent.settings.ui.settings_frame_filter import SettingsFrameFilter
from rehuco_agent.settings.ui.system_integration_page import SystemIntegrationPage


def test_the_platform_frames_are_the_blocks_in_the_order_given(qtbot: QtBot) -> None:
    """The frames are the page's blocks, in the layout and in the filter's order.

    **Test steps:**

    * build the page around two plain frames
    * verify the layout's and the frame filter's order
    """
    first, second = QFrame(), QFrame()
    page = SystemIntegrationPage([first, second])
    qtbot.addWidget(page)
    layout = page.layout()
    assert layout is not None

    items = [layout.itemAt(index) for index in range(2)]

    assert [item.widget() for item in items if item is not None] == [first, second]
    assert SettingsFrameFilter(page, "System Integration").blocks() == [first, second]


def test_nothing_on_the_page_is_ever_staged(qtbot: QtBot) -> None:
    """The frames act at once, so the page is never dirty.

    **Test steps:**

    * seed, save and drop
    """
    page = SystemIntegrationPage([QFrame()])
    qtbot.addWidget(page)

    page.seed_defaults()
    page.save_changes()
    page.drop_changes()

    assert page.is_dirty() is False
