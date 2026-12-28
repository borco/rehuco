"""The status bar's word on the local node: running, or not (#506)."""

from typing import Final

from PySide6.QtWidgets import QLabel, QWidget

from .node_host import NodeHost, NodeState
from .node_network_access import NodeNetworkAccess
from .node_status_text import running_text, status_text

STOPPED_TEXT: Final = "Local Node: Stopped"

DETAIL_TEXTS: Final = {
    NodeState.DISABLED: "The local node is turned off (Settings > Local Node).",
    NodeState.STOPPED: "The local node is not running.",
    NodeState.STARTING: "The local node is starting.",
    NodeState.RUNNING: "The local node is running (pid {pid}).",
    NodeState.FAILED: "The local node could not run; the Log has the reason.",
}
"""The tooltip, per `NodeState`."""


class NodeStatusIndicator(QLabel):
    """A permanent status bar label: *Local Node: Running, N web clients*, or *Local Node: Stopped* grayed out.

    A few words only, since the bar is read at a glance; the tooltip carries the state in full, the pid
    included, and once the node has said, where its web pages are or why they are not there. Grayed through
    ``setEnabled(False)``, so the palette's own disabled text color does it in both themes rather than a color of this
    widget's own.

    :param host: the node host whose state this follows.
    :param access: says what the firewall keeps from being reached; ``None`` when nothing asks it.
    :param parent: optional Qt parent.
    """

    def __init__(self, host: NodeHost, access: NodeNetworkAccess | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.__host: Final = host
        self.__access: Final = access
        host.state_changed.connect(self.__show_state)
        host.status_changed.connect(lambda: self.__show_state(host.state))
        if access is not None:
            access.rule_state_changed.connect(lambda: self.__show_state(host.state))
        self.__show_state(host.state)

    def __show_state(self, state: NodeState) -> None:
        """Re-word and re-tint for ``state``.

        :param state: the host's state.
        """
        running = state == NodeState.RUNNING
        web = self.__host.web_state
        self.setText(running_text(web) if running else STOPPED_TEXT)
        self.setEnabled(running)
        if running and web is not None:
            refusal = None if self.__access is None else self.__access.refusal
            self.setToolTip(status_text(state, self.__host.pid, web, refusal))
        else:
            self.setToolTip(DETAIL_TEXTS[state].format(pid=self.__host.pid))
