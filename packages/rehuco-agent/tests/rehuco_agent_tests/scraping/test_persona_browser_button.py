"""Tests for the main toolbar's **Open Persona Browser** (#792)."""

import threading

from borco_pyside.widgets import MessageBannerSeverity
from PySide6.QtGui import QAction
from pytest import fixture
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.scraping.persona_browser_button import PersonaBrowserButton
from rehuco_agent.settings.scrapers_settings import shared_scrapers_settings
from rehuco_core.scraping.browser_fetcher import PersonaBrowser
from rehuco_core.scraping.protocols import FetchError
from rehuco_core.scraping.scrapers_settings import Browser


@fixture(name="persona")
def fixture_persona(mocker: MockerFixture) -> PersonaBrowser:
    """A stand-in for the shared persona browser.

    :param mocker: pytest-mock fixture.
    :returns: the stand-in.
    """
    persona = mocker.Mock(spec=PersonaBrowser)
    mocker.patch("rehuco_agent.scraping.persona_action.shared_persona_browser", return_value=persona)
    return persona


def test_the_action_opens_the_saved_browser_once_and_is_disabled_until_it_answers(
    qtbot: QtBot, mocker: MockerFixture, persona: PersonaBrowser
) -> None:
    """One trigger makes one call, on the saved browser and its profile folder, and the action waits for it.

    **Test steps:**

    * save Chrome as the browser and make ``open_for_login`` block until released
    * trigger the action, then trigger it again while the call is blocked
    * verify the action is disabled
    * release the call, and wait for the action to come back
    * verify one call, for Chrome's profile, and no notice
    """
    mocker.patch.object(shared_scrapers_settings(), "browser", Browser.CHROME)
    release = threading.Event()
    persona.open_for_login.side_effect = lambda *_: release.wait(timeout=5)  # type: ignore[attr-defined]
    action = QAction()
    button = PersonaBrowserButton(action)

    action.trigger()
    action.trigger()

    assert not action.isEnabled()
    release.set()
    qtbot.waitUntil(action.isEnabled)

    persona.open_for_login.assert_called_once_with(  # type: ignore[attr-defined]
        Browser.CHROME, shared_scrapers_settings().persona_folder(Browser.CHROME), None
    )
    assert not button.notices


def test_a_failure_is_an_error_notice_until_dismissed_or_tried_again(qtbot: QtBot, persona: PersonaBrowser) -> None:
    """A browser that cannot be opened is said as an error, which its dismiss or the next try takes back.

    **Test steps:**

    * make ``open_for_login`` fail, trigger the action and wait for it to come back
    * verify one error notice with the reason
    * dismiss it, and verify no notice and that the change was told
    * fail once more, then let the next try work
    * verify the notice is gone
    """
    persona.open_for_login.side_effect = FetchError("Could not open Firefox: not found")  # type: ignore[attr-defined]
    action = QAction()
    button = PersonaBrowserButton(action)

    action.trigger()
    qtbot.waitUntil(action.isEnabled)

    [notice] = button.notices
    assert notice.severity is MessageBannerSeverity.ERROR
    assert notice.text == "Open Persona Browser: Could not open Firefox: not found"
    assert notice.dismiss is not None
    with qtbot.waitSignal(button.changed):
        notice.dismiss()
    assert not button.notices

    action.trigger()
    qtbot.waitUntil(action.isEnabled)
    assert button.notices
    persona.open_for_login.side_effect = None  # type: ignore[attr-defined]
    action.trigger()
    assert not button.notices
    qtbot.waitUntil(action.isEnabled)
    assert not button.notices
