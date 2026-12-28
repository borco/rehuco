"""Tests for NodeToggle: the main toolbar's local node and web server toggles (#795)."""

from dataclasses import dataclass

from PySide6.QtCore import QObject
from PySide6.QtGui import QAction
from pytest import fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.node_toggle import NodeToggle
from rehuco_agent.settings.node_settings import NodeSettings, shared_node_settings
from rehuco_agent.settings.ui.local_node_page import LocalNodePage


@dataclass
class Actions:
    """The two checkable actions ``main_window.ui`` declares."""

    node: QAction
    web: QAction


@fixture
def actions(qtbot: QtBot) -> Actions:  # pylint: disable=unused-argument  # qtbot brings the application
    """A pair of checkable actions."""
    made = Actions(QAction(), QAction())
    made.node.setCheckable(True)
    made.web.setCheckable(True)
    return made


def test_the_actions_start_as_the_settings_are(actions: Actions) -> None:
    """Each action is checked for a setting that is on, and carries an icon.

    **Test steps:**

    * build the toggles over settings with the node and the web on
    * verify both actions are checked, enabled and have an icon
    """
    owner = QObject()
    NodeToggle(actions.node, actions.web, NodeSettings(), owner)

    for action in (actions.node, actions.web):
        assert action.isChecked()
        assert action.isEnabled()
        assert not action.icon().isNull()


@mark.parametrize(("name", "setting"), [("node", "enabled"), ("web", "serve_web")])
def test_triggering_an_action_sets_and_saves_its_setting(
    actions: Actions, mocker: MockerFixture, name: str, setting: str
) -> None:
    """Each press flips the setting and persists it.

    **Test steps:**

    * build the toggles over the shared settings
    * trigger the action twice, verifying the setting and that it was saved with that value each time
    """
    owner = QObject()
    settings = shared_node_settings()
    saved: list[bool] = []
    mocker.patch.object(
        NodeSettings, "save", autospec=True, side_effect=lambda me, _store: saved.append(getattr(me, setting))
    )
    NodeToggle(actions.node, actions.web, settings, owner)

    for expected in (False, True):
        getattr(actions, name).trigger()

        assert getattr(settings, setting) is expected
        assert saved[-1] is expected


def test_the_actions_follow_the_settings(actions: Actions) -> None:
    """A change made elsewhere moves its action.

    **Test steps:**

    * build the toggles; turn each setting off and on
    * verify its action each time
    """
    owner = QObject()
    settings = NodeSettings()
    NodeToggle(actions.node, actions.web, settings, owner)

    settings.enabled = False
    assert not actions.node.isChecked()
    settings.enabled = True
    assert actions.node.isChecked()
    settings.serve_web = False
    assert not actions.web.isChecked()
    settings.serve_web = True
    assert actions.web.isChecked()


def test_the_web_action_is_disabled_while_the_node_is_off(actions: Actions) -> None:
    """A node that is off serves nothing: the web server's action cannot be used, and keeps its setting.

    **Test steps:**

    * build the toggles over settings with the node off; verify the web action disabled and checked
    * turn the node on and off again, verifying the web action follows
    """
    owner = QObject()
    settings = NodeSettings()
    settings.enabled = False
    NodeToggle(actions.node, actions.web, settings, owner)
    assert not actions.web.isEnabled()
    assert actions.web.isChecked()

    settings.enabled = True
    assert actions.web.isEnabled()
    settings.enabled = False
    assert not actions.web.isEnabled()
    assert settings.serve_web


def test_the_actions_and_the_checkboxes_move_each_other(actions: Actions, qtbot: QtBot) -> None:
    """The Local Node page's two boxes and the toolbar's two toggles are the same settings.

    **Test steps:**

    * build the toggles and the page over the shared settings, rebasing the page as the dialog does
    * trigger each action; verify its box is off and the page clean
    * check the boxes and apply; verify the actions are checked
    """
    owner = QObject()
    NodeToggle(actions.node, actions.web, shared_node_settings(), owner)
    page = LocalNodePage()
    qtbot.addWidget(page)
    page.saved_changed.connect(page.drop_changes)
    ui = page._LocalNodePage__ui  # type: ignore[attr-defined]  # pylint: disable=protected-access

    actions.web.trigger()
    assert not ui.serve_web_check_box.isChecked()
    assert not page.is_dirty()
    actions.node.trigger()
    assert not ui.node_enabled_check_box.isChecked()
    assert not page.is_dirty()

    ui.node_enabled_check_box.setChecked(True)
    ui.serve_web_check_box.setChecked(True)
    page.save_changes()
    assert actions.node.isChecked()
    assert actions.web.isChecked()
