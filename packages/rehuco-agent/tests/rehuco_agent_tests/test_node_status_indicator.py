"""Tests for NodeStatusIndicator: the status bar's word on the local node (#506)."""

from PySide6.QtCore import QObject, Signal
from pytestqt.qtbot import QtBot
from rehuco_agent.node_host import NodeState
from rehuco_agent.node_status_indicator import STOPPED_TEXT, NodeStatusIndicator
from rehuco_agent.node_status_text import RUNNING_TEXT
from rehuco_node.local_node import ListenedAddress, WebState


class FakeHost(QObject):
    """A host whose state and pid a test sets directly."""

    state_changed = Signal(object)
    status_changed = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.state = NodeState.STOPPED
        self.pid = 0
        self.web_state: WebState | None = None

    def become(self, state: NodeState, pid: int = 0) -> None:
        """Move to ``state`` with ``pid`` and announce it.

        :param state: the new state.
        :param pid: the pid to report.
        """
        self.state = state
        self.pid = pid
        self.state_changed.emit(state)


def test_starts_grayed_out_and_stopped(qtbot: QtBot) -> None:
    """Built over a stopped host, the label says Stopped and is disabled, so the palette grays it.

    **Test steps:**

    * build the indicator over a fake host that is stopped
    * verify the text, the enabled flag and the tooltip
    """
    host = FakeHost()
    indicator = NodeStatusIndicator(host)  # type: ignore[arg-type]
    qtbot.addWidget(indicator)

    assert indicator.text() == STOPPED_TEXT
    assert indicator.isEnabled() is False
    assert "not running" in indicator.toolTip()


def test_running_reads_running_with_the_pid_in_the_tooltip(qtbot: QtBot) -> None:
    """Once the host runs, the label says Running, is enabled, and the tooltip names the pid.

    **Test steps:**

    * move the fake host to running with a pid
    * verify the text, the enabled flag and the pid in the tooltip
    """
    host = FakeHost()
    indicator = NodeStatusIndicator(host)  # type: ignore[arg-type]
    qtbot.addWidget(indicator)

    host.become(NodeState.RUNNING, pid=777)

    assert indicator.text() == RUNNING_TEXT
    assert indicator.isEnabled() is True
    assert "777" in indicator.toolTip()


def test_every_other_state_reads_stopped_with_its_own_tooltip(qtbot: QtBot) -> None:
    """Disabled, starting and failed all show Stopped grayed out; only the tooltip tells them apart.

    **Test steps:**

    * move the fake host through disabled, starting and failed
    * verify the text and flag each time, and that the tooltips differ
    """
    host = FakeHost()
    indicator = NodeStatusIndicator(host)  # type: ignore[arg-type]
    qtbot.addWidget(indicator)
    tooltips: set[str] = set()

    for state in (NodeState.DISABLED, NodeState.STARTING, NodeState.FAILED):
        host.become(state)
        assert indicator.text() == STOPPED_TEXT
        assert indicator.isEnabled() is False
        tooltips.add(indicator.toolTip())

    assert len(tooltips) == 3


def test_the_clients_are_counted_only_while_running(qtbot: QtBot) -> None:
    """The label carries the count the node reports, and drops it with the node.

    **Test steps:**

    * run the fake host and announce one client, then two
    * stop it, leaving its web state behind, and verify no count
    """
    host = FakeHost()
    indicator = NodeStatusIndicator(host)  # type: ignore[arg-type]
    qtbot.addWidget(indicator)
    host.become(NodeState.RUNNING, pid=12)

    for clients, expected in ((1, "Local Node: Running, 1 web client"), (2, "Local Node: Running, 2 web clients")):
        host.web_state = WebState(8348, clients=clients)
        host.status_changed.emit(host.web_state)
        assert indicator.text() == expected

    host.become(NodeState.STOPPED)

    assert indicator.text() == STOPPED_TEXT


def test_the_tooltip_says_where_the_web_pages_are(qtbot: QtBot) -> None:
    """Once the node has said what it serves, the tooltip carries the address.

    **Test steps:**

    * build the indicator over a running fake host
    * give the host a web state and announce it
    * verify the address is in the tooltip
    """
    host = FakeHost()
    indicator = NodeStatusIndicator(host)  # type: ignore[arg-type]
    qtbot.addWidget(indicator)
    host.become(NodeState.RUNNING, pid=12)

    host.web_state = WebState(8348, (ListenedAddress("localhost", "127.0.0.1"),))
    host.status_changed.emit(host.web_state)

    assert "https://127.0.0.1:8348" in indicator.toolTip()
