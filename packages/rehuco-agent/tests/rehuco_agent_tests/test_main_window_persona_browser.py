"""Tests for the main window's **Open Persona Browser** (#792): the button on its toolbar, and a failure on its banner.

What the button does with the persona is ``test_persona_browser_button``'s subject: here the persona is a stand-in,
and the window's own toolbar and banner are read.
"""

from unittest.mock import Mock

from borco_pyside.widgets import MessageBanner, MessageBannerSeverity
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QToolBar, QToolButton
from pytest import mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.main_window import MainWindow
from rehuco_agent.settings.scrapers_settings import shared_scrapers_settings
from rehuco_core.scraping.browser_fetcher import PersonaBrowser
from rehuco_core.scraping.protocols import FetchError

from .test_main_window import mock_persistent_settings  # noqa: F401  # pylint: disable=unused-import
from .test_main_window_root_overlaps import banner_rows

pytestmark = mark.usefixtures("stub_settings_pages", "stub_sub_docks")
"""Every window here is built over stub settings pages, and every document it opens over stub sub-docks (#545)."""


def test_the_toolbars_button_opens_the_persona_and_a_failure_is_an_error_on_the_banner(
    mocker: MockerFixture, qtbot: QtBot
) -> None:
    """The window's toolbar has the button; a click opens the saved browser's persona, and a browser that cannot be
    opened is an error on the window's banner, gone with the next try.

    **Test steps:**

    * build a window over a persona that cannot be opened
    * verify the action is on the action bar, with an icon and its name
    * click its button, and wait for the action to come back
    * verify the persona was asked for the saved browser, and the banner shows the reason as an error
    * let the persona open, click again, and wait for the action to come back
    * verify the banner is hidden
    """
    persona = Mock(spec=PersonaBrowser)
    persona.open_for_login.side_effect = FetchError("Could not open Firefox: not found")
    mocker.patch("rehuco_agent.scraping.persona_action.shared_persona_browser", return_value=persona)
    window = MainWindow()
    qtbot.addWidget(window)
    banner = window.findChild(MessageBanner, "banner")
    action_bar = window.findChild(QToolBar, "action_bar")
    action = window.findChild(QAction, "open_persona_browser_action")
    assert banner is not None and action_bar is not None and action is not None
    assert action in action_bar.actions()
    assert not action.icon().isNull()
    assert action.text() == "Open Persona Browser"
    button = action_bar.widgetForAction(action)
    assert isinstance(button, QToolButton)

    button.click()
    assert not action.isEnabled()
    qtbot.waitUntil(action.isEnabled)

    settings = shared_scrapers_settings()
    persona.open_for_login.assert_called_once_with(settings.browser, settings.persona_folder(settings.browser), None)
    assert banner_rows(banner) == [
        (MessageBannerSeverity.ERROR.value, "Open Persona Browser: Could not open Firefox: not found")
    ]
    assert not banner.isHidden()

    persona.open_for_login.side_effect = None
    button.click()
    qtbot.waitUntil(action.isEnabled)

    assert not banner_rows(banner)
    assert banner.isHidden()
