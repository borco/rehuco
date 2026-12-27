"""Tests for NodeBlock: the Local node block's wiring on the Local Node page (#506, #515)."""

import sys

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QAction, QPalette
from PySide6.QtWidgets import QWidget
from pytest import fixture
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.node_host import NodeHost, NodeState, certificate_path
from rehuco_agent.node_network_access import NodeNetworkAccess
from rehuco_agent.node_status_text import STATE_TEXTS
from rehuco_agent.settings.node_settings import NodeSettings, shared_node_settings
from rehuco_agent.settings.ui import node_block
from rehuco_agent.settings.ui.local_node_page_ui import Ui_LocalNodePage
from rehuco_agent.settings.ui.node_block import NO_HOST_STATUS, NodeBlock
from rehuco_node.certificate import CERTIFICATE_FILE_NAME
from rehuco_node.listening import NetworkAddress
from rehuco_node.local_node import ListenedAddress, WebState

WAITS_FOR_STDIN = [sys.executable, "-c", "import sys; sys.stdin.read()"]

LAN = NetworkAddress("Ethernet", "{A}", "192.168.1.103", "192.168.1.0/24")


@fixture
def ui(qtbot: QtBot) -> Ui_LocalNodePage:
    """The page's widgets, on a page of their own that the bot keeps alive."""
    page = QWidget()
    qtbot.addWidget(page)
    widgets = Ui_LocalNodePage()
    widgets.setupUi(page)
    widgets.page = page  # type: ignore[attr-defined]
    return widgets


def test_without_a_host_the_status_line_is_static(ui: Ui_LocalNodePage) -> None:
    """A block built with no host says so, and shows neither the firewall nor the certificate row.

    **Test steps:**

    * build the block with ``None`` for the host
    * verify the static text and the hidden rows
    """
    NodeBlock(ui, None)

    assert ui.node_status_label.text() == NO_HOST_STATUS
    assert ui.firewall_row.isHidden()
    assert ui.certificate_row.isHidden()


def test_the_status_line_follows_the_host(qtbot: QtBot, ui: Ui_LocalNodePage) -> None:
    """The line shows the host's state at construction and after every change, with the pid while running.

    **Test steps:**

    * build the block over a stopped host; verify the stopped text and the certificate row
    * start the host and wait for running; verify the running text carries the pid
    * stop and verify the stopped text again
    """
    host = NodeHost(NodeSettings(), WAITS_FOR_STDIN)
    # kept for the test's duration: the block is a plain object, and its slot goes with it when it is collected
    block = NodeBlock(ui, host)
    assert ui.node_status_label.text() == STATE_TEXTS[NodeState.STOPPED]
    assert not ui.certificate_row.isHidden()

    host.start()
    qtbot.waitUntil(lambda: host.state == NodeState.RUNNING, timeout=15000)
    assert str(host.pid) in ui.node_status_label.text()

    host.stop()
    assert ui.node_status_label.text() == STATE_TEXTS[NodeState.STOPPED]
    assert block.is_dirty() is False


class ServingHost(QObject):
    """A running host whose web state a test sets."""

    state_changed = Signal(object)
    status_changed = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.state = NodeState.RUNNING
        self.pid = 1
        self.web_state: WebState | None = None


def test_the_status_line_links_the_address_the_node_listens_on(ui: Ui_LocalNodePage) -> None:
    """The line carries a link only while the node listens, to the port it listens on, whatever is staged.

    **Test steps:**

    * build the block over a running node that has said nothing yet; verify no link
    * announce a web state and stage another port; verify the link, in the palette's color, and that the label opens it
    * stop the node and verify the link is gone
    """
    host = ServingHost()
    block = NodeBlock(ui, host)  # type: ignore[arg-type]
    assert "https://" not in ui.node_status_label.text()

    host.web_state = WebState(9000, (ListenedAddress("localhost", "127.0.0.1"),))
    host.status_changed.emit(host.web_state)
    ui.port_spin_box.setValue(9001)

    color = ui.node_status_label.palette().color(QPalette.ColorRole.Link).name()
    assert f'<a href="https://127.0.0.1:9000/status" style="color:{color};">' in ui.node_status_label.text()
    assert ui.node_status_label.openExternalLinks()
    assert block.is_dirty()

    host.state = NodeState.STOPPED
    host.state_changed.emit(host.state)
    assert "https://" not in ui.node_status_label.text()


def test_the_status_line_follows_the_firewalls_answer(ui: Ui_LocalNodePage) -> None:
    """A change in what the firewall holds is taken up by the line.

    **Test steps:**

    * build the block over a host and a network access
    * overwrite the line, then announce a rule state
    * verify the line is written again
    """
    host = NodeHost(NodeSettings(), WAITS_FOR_STDIN)
    access = NodeNetworkAccess(NodeSettings(), host, ui.page)  # type: ignore[attr-defined]
    block = NodeBlock(ui, host, access)
    ui.node_status_label.setText("")

    access.rule_state_changed.emit(None)

    assert ui.node_status_label.text() == STATE_TEXTS[NodeState.STOPPED]
    assert block.is_dirty() is False


def test_the_enabled_box_stages_saves_drops_and_seeds(ui: Ui_LocalNodePage) -> None:
    """The checkbox stages the shared setting: dirty when it differs, saved by ``save_changes``, reverted by
    ``drop_changes``, and ``seed_defaults`` stages the factory value (on).

    **Test steps:**

    * build the block (shared setting on by default); verify not dirty and checked
    * uncheck; verify dirty; save; verify the shared setting is off and the block clean
    * check again and drop; verify unchecked; seed defaults; verify checked and dirty
    """
    block = NodeBlock(ui, None)
    check_box = ui.node_enabled_check_box
    assert check_box.isChecked() is True
    assert block.is_dirty() is False

    check_box.setChecked(False)
    assert block.is_dirty() is True
    block.save_changes()
    assert shared_node_settings().enabled is False
    assert block.is_dirty() is False

    check_box.setChecked(True)
    block.drop_changes()
    assert check_box.isChecked() is False
    block.seed_defaults()
    assert check_box.isChecked() is True
    assert block.is_dirty() is True


def test_the_web_controls_stage_and_save(ui: Ui_LocalNodePage) -> None:
    """The web switch, the port and *Listen on* are staged and saved together.

    **Test steps:**

    * build the block; change each control in turn, verifying the block is dirty
    * save; verify the shared settings and a clean block
    """
    block = NodeBlock(ui, None)

    ui.port_spin_box.setValue(9000)
    assert block.is_dirty()
    ui.listen_on_editor.set_settings_value("all")
    ui.serve_web_check_box.setChecked(False)
    block.save_changes()

    settings = shared_node_settings()
    assert (settings.serve_web, settings.port, settings.listen_on) == (False, 9000, "all")
    assert not block.is_dirty()


def test_the_sliders_are_staged_and_say_their_values(ui: Ui_LocalNodePage) -> None:
    """Both sliders show the saved values in words, and are saved, dropped and reset with the rest.

    **Test steps:**

    * build the block; verify the ranges and the words
    * move each slider to its start; verify the words, dirty, and dropping it
    * move both, save, verify the settings; seed the defaults and verify them
    """
    block = NodeBlock(ui, None)
    expiration, days = ui.qr_expiration_slider, ui.reauthenticate_slider
    assert (expiration.minimum(), expiration.maximum(), days.minimum(), days.maximum()) == (0, 10, 1, 30)
    assert (ui.qr_expiration_value_label.text(), ui.reauthenticate_value_label.text()) == ("2 min", "15 days")

    for slider, label, words in (
        (expiration, ui.qr_expiration_value_label, "Never"),
        (days, ui.reauthenticate_value_label, "1 day"),
    ):
        slider.setValue(slider.minimum())
        assert label.text() == words
        assert block.is_dirty()
        block.drop_changes()
        assert not block.is_dirty()

    expiration.setValue(10)
    days.setValue(7)
    block.save_changes()
    settings = shared_node_settings()
    assert (settings.qr_expiration_minutes, settings.reauthenticate_days) == (10, 7)
    assert not block.is_dirty()

    block.seed_defaults()
    assert (expiration.value(), days.value()) == (2, 15)


def test_the_connect_button_is_the_action_in_another_place(qtbot: QtBot, ui: Ui_LocalNodePage) -> None:
    """*Connect a Device…* on the page follows the action and triggers it; with no action it is not there.

    **Test steps:**

    * build a block with no action, and verify the button hidden
    * build one with a disabled action; verify the button; enable the action and click the button
    """
    NodeBlock(ui, None)
    assert ui.connect_device_button.isHidden()

    action = QAction()
    action.setEnabled(False)
    block = NodeBlock(ui, None, connect_action=action)
    assert not ui.connect_device_button.isHidden()
    assert not ui.connect_device_button.isEnabled()

    action.setEnabled(True)
    with qtbot.waitSignal(action.triggered):
        ui.connect_device_button.click()
    assert not block.is_dirty()


def test_with_no_web_pages_their_controls_are_disabled(ui: Ui_LocalNodePage) -> None:
    """Turning *Serve web pages* off disables everything under it, and on enables it again.

    **Test steps:**

    * build the block; uncheck the switch; verify the controls disabled
    * check it; verify enabled
    """
    block = NodeBlock(ui, None)

    ui.serve_web_check_box.setChecked(False)
    assert not ui.web_widget.isEnabled()
    ui.serve_web_check_box.setChecked(True)

    assert ui.web_widget.isEnabled()
    assert not block.is_dirty()


def test_a_node_that_is_off_disables_the_web_controls_and_the_browser_button(ui: Ui_LocalNodePage) -> None:
    """*Serve web pages* and what is under it follow *Run the local node*; what is under it needs the web server too.

    **Test steps:**

    * build the block; verify everything enabled
    * uncheck the node; verify the web switch, its controls disabled, the switch still checked
    * check the node, uncheck the web switch; verify the controls disabled
    """
    block = NodeBlock(ui, None)
    widgets = (ui.serve_web_check_box, ui.web_widget)
    assert all(widget.isEnabled() for widget in widgets)

    ui.node_enabled_check_box.setChecked(False)
    assert not any(widget.isEnabled() for widget in widgets)
    assert ui.serve_web_check_box.isChecked()

    ui.node_enabled_check_box.setChecked(True)
    ui.serve_web_check_box.setChecked(False)
    assert ui.serve_web_check_box.isEnabled()
    assert not ui.web_widget.isEnabled()
    assert block.is_dirty()


def test_a_listen_on_choice_that_cannot_be_used_is_not_saved(ui: Ui_LocalNodePage) -> None:
    """With the typed entry picked and unreadable text in it, the block refuses the commit and keeps the saved choice.

    **Test steps:**

    * build the block and stage a typed choice that is no address
    * verify it cannot save; save anyway; verify the saved choice is unchanged
    """
    block = NodeBlock(ui, None)

    ui.listen_on_editor.set_settings_value("typed:nonsense")
    assert not block.can_save()
    block.save_changes()

    assert shared_node_settings().listen_on == "localhost"


def test_the_certificate_is_the_one_in_the_nodes_folder() -> None:
    """The block's certificate path names the file the node writes.

    **Test steps:**

    * compare the block's file name with the node's
    """
    assert certificate_path().name == CERTIFICATE_FILE_NAME


def test_a_new_certificate_names_the_addresses_of_the_saved_choice(mocker: MockerFixture) -> None:
    """``certificate_addresses`` gives what the saved *Listen on* stands for on this machine.

    **Test steps:**

    * save the all choice and give the machine one address
    * verify it is the one listed
    """
    mocker.patch.object(node_block, "machine_addresses", return_value=(LAN,))
    shared_node_settings().listen_on = "all"

    assert node_block.certificate_addresses() == ["192.168.1.103"]
