"""Tests for the main window's local node toggle (#795): the button on its toolbar, and the Local Node page behind it.

What the toggle does with the setting is ``test_node_toggle``'s subject: here the window's own toolbar and settings
dialog are read. The settings pages are the real ones, since the page following the button is what is checked.
"""

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QCheckBox, QToolBar, QToolButton
from pytest import mark
from pytestqt.qtbot import QtBot
from rehuco_agent.main_window import MainWindow
from rehuco_agent.settings.node_settings import shared_node_settings
from rehuco_agent.settings.ui.local_node_page import LocalNodePage

from .test_main_window import mock_persistent_settings, registered_pages  # noqa: F401  # pylint: disable=unused-import

pytestmark = mark.usefixtures("stub_sub_docks")


def test_the_toolbars_button_turns_the_node_off_and_the_local_node_page_follows(qtbot: QtBot) -> None:
    """The window's toolbar has the node's and the web server's toggles before the persona browser; a click turns the
    node off, which disables the web server's, and the settings page shows it with nothing left to apply.

    **Test steps:**

    * build a window with the node on
    * verify both actions are on the action bar, checked, with icons, just before the persona browser's
    * click the node's button
    * verify the setting is off, the web action disabled, and the Local Node page's box unchecked and the page clean
    """
    window = MainWindow()
    qtbot.addWidget(window)
    action_bar = window.findChild(QToolBar, "action_bar")
    action = window.findChild(QAction, "node_toggle_action")
    persona = window.findChild(QAction, "open_persona_browser_action")
    assert action_bar is not None and action is not None and persona is not None
    (page,) = registered_pages(window, LocalNodePage)
    assert isinstance(page, LocalNodePage)
    actions = action_bar.actions()
    web = window.findChild(QAction, "web_toggle_action")
    assert web is not None
    assert actions.index(action) + 1 == actions.index(web) == actions.index(persona) - 1
    assert action.isChecked() and web.isChecked() and web.isEnabled()
    assert not action.icon().isNull() and not web.icon().isNull()
    button = action_bar.widgetForAction(action)
    assert isinstance(button, QToolButton)
    check_box = page.findChild(QCheckBox, "node_enabled_check_box")
    assert check_box is not None and check_box.isChecked()

    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)

    assert shared_node_settings().enabled is False
    assert not web.isEnabled()
    assert not check_box.isChecked()
    assert not page.is_dirty()
