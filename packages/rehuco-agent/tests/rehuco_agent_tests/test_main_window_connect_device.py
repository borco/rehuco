"""Tests for the main window's Connect a Device (#796): the action on its toolbar, the button on the Local Node page
and a failure on its banner.

What the action does is ``test_connect_device``'s subject. The settings pages are the real ones, since the page's
button is one of the things checked.
"""

from borco_pyside.widgets import MessageBanner, MessageBannerSeverity
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QPushButton, QToolBar
from pytest import mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.main_window import MainWindow
from rehuco_agent.node_host import NodeHost, NodeState
from rehuco_agent.node_login_links import LoginLinkError, NodeLoginLinks
from rehuco_agent.settings.ui.local_node_page import LocalNodePage
from rehuco_node.local_node import ListenedAddress, WebState

from .test_main_window import mock_persistent_settings, registered_pages  # noqa: F401  # pylint: disable=unused-import
from .test_main_window_root_overlaps import banner_rows

pytestmark = mark.usefixtures("stub_sub_docks")


def test_the_toolbar_and_the_page_share_the_action_and_a_failure_is_on_the_banner(
    mocker: MockerFixture, qtbot: QtBot
) -> None:
    """The action sits after the web server's toggle; the page's button follows it and triggers it, and a node that
    does not answer is an error on the window's banner.

    **Test steps:**

    * build a window; verify the action's place and icon, and that it and the page's button are off
    * have the node reached from the network; verify both are on
    * make the request fail, click the page's button, and verify the banner
    """
    window = MainWindow()
    qtbot.addWidget(window)
    banner = window.findChild(MessageBanner, "banner")
    action_bar = window.findChild(QToolBar, "action_bar")
    action = window.findChild(QAction, "connect_device_action")
    web = window.findChild(QAction, "web_toggle_action")
    host = window.findChild(NodeHost)
    assert banner is not None and action_bar is not None and action is not None and web is not None
    assert host is not None
    actions = action_bar.actions()
    assert actions.index(action) == actions.index(web) + 1
    assert not action.icon().isNull()
    (page,) = registered_pages(window, LocalNodePage)
    button = page.findChild(QPushButton, "connect_device_button")
    assert button is not None and not button.isHidden()
    assert not action.isEnabled() and not button.isEnabled()

    state = WebState(8348, (ListenedAddress("Ethernet", "192.168.1.103"),))
    mocker.patch.object(NodeHost, "state", NodeState.RUNNING)
    mocker.patch.object(NodeHost, "web_state", state)
    host.status_changed.emit(state)
    assert action.isEnabled() and button.isEnabled()

    mocker.patch.object(NodeLoginLinks, "issue", side_effect=LoginLinkError("the local node did not answer"))
    button.click()
    qtbot.waitUntil(lambda: not banner.isHidden())

    assert banner_rows(banner) == [
        (MessageBannerSeverity.ERROR.value, "Connect a Device: the local node did not answer")
    ]
