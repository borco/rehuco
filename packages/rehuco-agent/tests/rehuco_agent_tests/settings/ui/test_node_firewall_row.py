"""Tests for NodeFirewallRow: the three firewall buttons and their result line (#515)."""

from PySide6.QtCore import QObject, Signal
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.node_firewall_windows import RuleState
from rehuco_agent.node_status_text import RULE_TEXTS
from rehuco_agent.settings.ui import node_firewall_row
from rehuco_agent.settings.ui.node_firewall_row import ASKING_TEXT, NodeFirewallRow


class FakeAccess(QObject):
    """Records what was asked, and reports what a test sets."""

    rule_state_changed = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.busy = False
        self.state: RuleState | None = None
        self.asked: list[tuple[str, int]] = []

    def add_rule(self, port: int) -> None:
        """Note it."""
        self.asked.append(("add", port))

    def remove_rule(self, port: int) -> None:
        """Note it."""
        self.asked.append(("remove", port))

    def verify_rule(self, port: int) -> None:
        """Note it."""
        self.asked.append(("verify", port))


def test_the_buttons_act_on_the_port_shown(qtbot: QtBot, mocker: MockerFixture) -> None:
    """Each button asks the access, with the port as it reads at the click.

    **Test steps:**

    * bind the row and click the three buttons
    """
    mocker.patch(f"{node_firewall_row.__name__}.sys.platform", "win32")
    access = FakeAccess()
    row = NodeFirewallRow()
    qtbot.addWidget(row)
    row.bind(access, lambda: 9000)  # type: ignore[arg-type]
    ui = row._NodeFirewallRow__ui  # type: ignore[attr-defined]  # pylint: disable=protected-access

    ui.add_button.click()
    ui.remove_button.click()
    ui.verify_button.click()

    assert access.asked == [("add", 9000), ("remove", 9000), ("verify", 9000)]
    assert not row.isHidden()


def test_the_result_line_follows_the_access(qtbot: QtBot, mocker: MockerFixture) -> None:
    """While Windows is asked the buttons are held; then the line says what was found.

    **Test steps:**

    * bind the row, report busy, then a state
    """
    mocker.patch(f"{node_firewall_row.__name__}.sys.platform", "win32")
    access = FakeAccess()
    row = NodeFirewallRow()
    qtbot.addWidget(row)
    row.bind(access, lambda: 8348)  # type: ignore[arg-type]
    ui = row._NodeFirewallRow__ui  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert ui.result_label.text() == ""

    access.busy = True
    access.rule_state_changed.emit(None)
    assert ui.result_label.text() == ASKING_TEXT
    assert not ui.add_button.isEnabled()

    access.busy, access.state = False, RuleState.MATCHES
    access.rule_state_changed.emit(access.state)

    assert ui.result_label.text() == RULE_TEXTS[RuleState.MATCHES]
    assert ui.add_button.isEnabled()


def test_off_windows_the_row_stays_hidden(qtbot: QtBot, mocker: MockerFixture) -> None:
    """There is no rule to manage elsewhere.

    **Test steps:**

    * pretend to be on Linux and bind
    """
    mocker.patch(f"{node_firewall_row.__name__}.sys.platform", "linux")
    row = NodeFirewallRow()
    qtbot.addWidget(row)

    row.bind(FakeAccess(), lambda: 8348)  # type: ignore[arg-type]

    assert row.isHidden()


def test_a_row_with_nothing_to_act_through_does_nothing(qtbot: QtBot) -> None:
    """Before it is bound the buttons ask nothing and the line stays empty.

    **Test steps:**

    * press the buttons of an unbound row and ask for its result
    """
    row = NodeFirewallRow()
    qtbot.addWidget(row)
    ui = row._NodeFirewallRow__ui  # type: ignore[attr-defined]  # pylint: disable=protected-access

    ui.add_button.click()
    ui.remove_button.click()
    ui.verify_button.click()
    row._NodeFirewallRow__show_result()  # type: ignore[attr-defined]  # pylint: disable=protected-access

    assert ui.result_label.text() == ""
