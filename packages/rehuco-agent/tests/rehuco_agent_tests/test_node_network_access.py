"""Tests for NodeNetworkAccess: the node is let onto the network only once the firewall rule is there (#515)."""

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QAbstractButton, QWidget
from pytest import fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent import node_network_access
from rehuco_agent.node_firewall_windows import RuleState
from rehuco_agent.node_network_access import NodeNetworkAccess
from rehuco_agent.settings.node_settings import NodeSettings


class FakeHost(QObject):
    """Records what the node was allowed."""

    def __init__(self) -> None:
        super().__init__()
        self.allowed: list[int | None] = []
        self.awaited = 0

    def allow_network(self, port: int | None) -> None:
        """Note the port."""
        self.allowed.append(port)

    def await_network(self) -> None:
        """Note that an answer was announced."""
        self.awaited += 1


@fixture
def settings() -> NodeSettings:
    """Node settings asking for every address."""
    node_settings = NodeSettings()
    node_settings.listen_on = "all"
    return node_settings


@fixture
def host() -> FakeHost:
    """A host that records."""
    return FakeHost()


@fixture
def access(qtbot: QtBot, settings: NodeSettings, host: FakeHost, mocker: MockerFixture) -> NodeNetworkAccess:
    """The access over them, on Windows."""
    mocker.patch(f"{node_network_access.__name__}.sys.platform", "win32")
    mocker.patch.object(node_network_access, "node_program", return_value="C:/Rehuco.exe")
    parent = QWidget()
    qtbot.addWidget(parent)
    network_access = NodeNetworkAccess(settings, host, parent)  # type: ignore[arg-type]
    network_access.setParent(parent)
    return network_access


def found(mocker: MockerFixture, *states: RuleState) -> None:
    """Make the firewall answer ``states``, one per question, for the port asked about and the node's alike."""
    mocker.patch.object(node_network_access, "rule_states", side_effect=[(state, state) for state in states])


def settle(qtbot: QtBot, access: NodeNetworkAccess) -> None:
    """Wait until the firewall has answered."""
    qtbot.waitUntil(lambda: not access.busy and access.state is not None)


def button(access: NodeNetworkAccess, text: str) -> QAbstractButton:
    """The prompt's button labeled ``text``."""
    assert access.prompt is not None
    return next(entry for entry in access.prompt.buttons() if entry.text() == text)


def test_with_the_rule_there_the_network_is_allowed_without_a_word(
    qtbot: QtBot, access: NodeNetworkAccess, host: FakeHost, mocker: MockerFixture
) -> None:
    """A matching rule lets the node out at the port, with no prompt.

    **Test steps:**

    * let the firewall answer that the rule matches; check
    * verify the port allowed, no prompt and no refusal
    """
    found(mocker, RuleState.MATCHES)

    access.check_later()
    settle(qtbot, access)

    assert host.allowed == [8348]
    assert access.prompt is None
    assert access.refusal is None


@mark.parametrize("state", [RuleState.MISSING, RuleState.BLOCKED, RuleState.DIFFERENT])
def test_without_the_rule_the_node_stays_local_and_the_question_is_asked(
    qtbot: QtBot, access: NodeNetworkAccess, host: FakeHost, mocker: MockerFixture, state: RuleState
) -> None:
    """With no matching rule nothing is allowed, and a prompt asks to add it, saying when a block goes too.

    **Test steps:**

    * let the firewall answer; check
    * verify nothing allowed, the refusal and the prompt's text
    """
    found(mocker, state)

    access.check_later()
    settle(qtbot, access)

    assert host.allowed == [None]
    assert access.refusal == state
    assert access.prompt is not None
    assert "8348" in access.prompt.informativeText()
    assert ("removes that block" in access.prompt.informativeText()) == (state == RuleState.BLOCKED)


def test_accepting_adds_the_rule_and_lets_the_network_in(
    qtbot: QtBot, access: NodeNetworkAccess, host: FakeHost, mocker: MockerFixture
) -> None:
    """*Add rule* adds it, reads it back and allows the port.

    **Test steps:**

    * answer missing, then matching; check and press Add rule
    * verify the rule added for the program and port, and the port allowed
    """
    found(mocker, RuleState.MISSING, RuleState.MATCHES)
    add = mocker.patch.object(node_network_access, "add_rule")
    access.check_later()
    settle(qtbot, access)

    button(access, "Add rule").click()
    settle(qtbot, access)

    add.assert_called_once_with("C:/Rehuco.exe", 8348)
    assert host.allowed == [None, 8348]
    assert access.refusal is None


def test_a_canceled_permission_leaves_the_node_local_and_asks_no_more(
    qtbot: QtBot, access: NodeNetworkAccess, host: FakeHost, mocker: MockerFixture
) -> None:
    """When the rule is still not there after *Add rule*, nothing is allowed and no second prompt shows.

    **Test steps:**

    * answer missing twice; check and press Add rule
    """
    found(mocker, RuleState.MISSING, RuleState.MISSING)
    access.check_later()
    settle(qtbot, access)

    button(access, "Add rule").click()
    settle(qtbot, access)

    assert host.allowed == [None, None]
    assert access.prompt is None
    assert access.refusal == RuleState.MISSING


def test_declining_adds_nothing(qtbot: QtBot, access: NodeNetworkAccess, host: FakeHost, mocker: MockerFixture) -> None:
    """*Not now* leaves the firewall alone.

    **Test steps:**

    * answer missing; check and press Not now
    """
    found(mocker, RuleState.MISSING)
    add = mocker.patch.object(node_network_access, "add_rule")
    access.check_later()
    settle(qtbot, access)

    button(access, "Not now").click()

    add.assert_not_called()
    assert access.prompt is None
    assert host.allowed == [None]


def test_a_firewall_that_cannot_be_asked_prompts_nothing(
    qtbot: QtBot, access: NodeNetworkAccess, host: FakeHost, mocker: MockerFixture
) -> None:
    """With no answer the node stays local and only the status says why.

    **Test steps:**

    * answer unknown; check
    """
    found(mocker, RuleState.UNKNOWN)

    access.check_later()
    settle(qtbot, access)

    assert host.allowed == [None]
    assert access.prompt is None
    assert access.refusal == RuleState.UNKNOWN


@mark.parametrize("change", [("serve_web", False), ("enabled", False), ("listen_on", "localhost")])
def test_nothing_is_checked_when_the_network_is_not_asked_for(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    qtbot: QtBot,
    access: NodeNetworkAccess,
    host: FakeHost,
    settings: NodeSettings,
    mocker: MockerFixture,
    change: tuple[str, object],
) -> None:
    """With no web pages, no node or localhost, the firewall is not asked, and a prompt on screen goes.

    **Test steps:**

    * get the prompt up, then change the setting
    * verify no further question and the prompt gone
    """
    read = mocker.patch.object(node_network_access, "rule_states", return_value=(RuleState.MISSING, RuleState.MISSING))
    access.check_later()
    settle(qtbot, access)

    setattr(settings, *change)
    qtbot.waitUntil(lambda: access.prompt is None)

    read.assert_called_once()
    assert host.allowed[-1] is None
    assert access.refusal is None


def test_a_new_port_is_checked_again(
    qtbot: QtBot, access: NodeNetworkAccess, host: FakeHost, settings: NodeSettings, mocker: MockerFixture
) -> None:
    """Changing the port asks about the new one.

    **Test steps:**

    * allow the first port, then change it
    * verify the new one is allowed once found
    """
    found(mocker, RuleState.MATCHES, RuleState.MATCHES)
    access.check_later()
    settle(qtbot, access)

    settings.port = 9000
    qtbot.waitUntil(lambda: host.allowed == [8348, 9000])


def test_off_windows_nothing_is_checked(
    qtbot: QtBot, access: NodeNetworkAccess, host: FakeHost, mocker: MockerFixture
) -> None:
    """Elsewhere there is no rule to add: the choice goes straight to the node.

    **Test steps:**

    * pretend to be on Linux; check
    """
    mocker.patch(f"{node_network_access.__name__}.sys.platform", "linux")
    read = mocker.patch.object(node_network_access, "rule_states")

    access.check_later()
    qtbot.waitUntil(lambda: host.allowed == [8348])

    read.assert_not_called()
    assert host.awaited == 0


def test_settings_applied_together_are_checked_once(
    qtbot: QtBot, access: NodeNetworkAccess, host: FakeHost, settings: NodeSettings, mocker: MockerFixture
) -> None:
    """Several settings changed in one go read the firewall once, and the host is told an answer is coming.

    **Test steps:**

    * change the port and the web switch, off and on again, together
    * verify one read, for the new port, announced to the host
    """
    read = mocker.patch.object(node_network_access, "rule_states", return_value=(RuleState.MATCHES, RuleState.MATCHES))

    settings.port = 9000
    settings.serve_web = False
    settings.serve_web = True
    settle(qtbot, access)
    qtbot.wait(50)

    read.assert_called_once_with("C:/Rehuco.exe", (9000, 9000))
    assert host.awaited == 1
    assert host.allowed == [9000]


def test_the_buttons_act_and_report(
    qtbot: QtBot, access: NodeNetworkAccess, host: FakeHost, mocker: MockerFixture
) -> None:
    """*Verify* and *Remove* report what is there, and what the node may do follows without a prompt.

    **Test steps:**

    * verify with a matching rule, then remove it
    * check what was allowed and that nothing was asked
    """
    found(mocker, RuleState.MATCHES, RuleState.MISSING)
    remove = mocker.patch.object(node_network_access, "remove_rule")

    access.verify_rule(8348)
    settle(qtbot, access)
    access.remove_rule(8348)
    assert access.busy
    settle(qtbot, access)

    remove.assert_called_once_with("C:/Rehuco.exe")
    assert host.allowed == [8348, None]
    assert access.state == RuleState.MISSING
    assert access.prompt is None


def test_an_answer_to_an_earlier_question_is_dropped(access: NodeNetworkAccess, host: FakeHost) -> None:
    """A slow answer arriving after a later question says nothing.

    **Test steps:**

    * hand over an answer numbered as no question now asked
    """
    states = (RuleState.MATCHES, RuleState.MATCHES)
    access._NodeNetworkAccess__answered(-1, (8348, 8348), states, True)  # type: ignore[attr-defined]  # pylint: disable=protected-access

    assert access.state is None
    assert not host.allowed


def test_a_rule_added_for_a_staged_port_takes_the_network_from_the_port_in_use(
    qtbot: QtBot, access: NodeNetworkAccess, host: FakeHost, mocker: MockerFixture
) -> None:
    """Adding the rule for a port still only staged replaces the rule the node relied on, and the node follows at once.

    **Test steps:**

    * add the rule for a port other than the saved one; the firewall then matches it, not the saved one
    * verify the answer shown is the staged port's, and the node is kept to this machine with the reason
    """
    add = mocker.patch.object(node_network_access, "add_rule")
    read = mocker.patch.object(
        node_network_access, "rule_states", return_value=(RuleState.MATCHES, RuleState.DIFFERENT)
    )

    access.add_rule(9000)
    settle(qtbot, access)

    add.assert_called_once_with("C:/Rehuco.exe", 9000)
    read.assert_called_once_with("C:/Rehuco.exe", (9000, 8348))
    assert access.state == RuleState.MATCHES
    assert access.refusal == RuleState.DIFFERENT
    assert host.allowed == [None]
    assert access.prompt is None


def test_verifying_while_the_node_keeps_to_this_machine_only_reports(
    qtbot: QtBot, access: NodeNetworkAccess, host: FakeHost, settings: NodeSettings, mocker: MockerFixture
) -> None:
    """With localhost chosen, *Verify* says what the firewall holds and the node is told nothing.

    **Test steps:**

    * choose localhost and let that settle; verify the rule
    * check the state reported, no refusal, and nothing more allowed
    """
    settings.listen_on = "localhost"
    qtbot.waitUntil(lambda: host.allowed == [None])
    found(mocker, RuleState.MISSING)

    access.verify_rule(8348)
    settle(qtbot, access)

    assert access.state == RuleState.MISSING
    assert access.refusal is None
    assert host.allowed == [None]
