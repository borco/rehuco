"""Whether the node is let out onto the network: the agent checks Windows' firewall rule before it starts the node on
anything but localhost, and asks to add the rule when there is none (#515, [[discovery-trust-access#remote-admin]]).

The node is never started on a network address without the rule: Windows would ask on its own at the first listen, and
what it adds there is far wider than the rule added here. Off Windows nothing is checked.
"""

import logging
import sys
import threading
from collections.abc import Callable
from typing import Final

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QMessageBox, QWidget
from rehuco_node.listening import ListenChoice

from .node_firewall_windows import RuleState, add_rule, node_program, remove_rule, rule_states
from .node_host import NodeHost
from .pool_relay import PoolRelay
from .settings.node_settings import NodeSettings

LOG: Final = logging.getLogger(__name__)

PROMPT_TITLE: Final = "Let the Local Network In"


class NodeNetworkAccess(QObject):  # pylint: disable=too-many-instance-attributes
    """Decides which port the node may be reached at from the network, and acts on the firewall rule.

    It follows the settings: a choice beyond localhost is verified against the firewall, on a thread, before the host
    is told to use it.

    :param settings: the shared node settings.
    :param host: the node's host, told what it may serve.
    :param prompt_parent: the window the question is shown over.
    :param parent: optional Qt parent.
    """

    rule_state_changed = Signal(object)
    """Emitted with :attr:`state` whenever it changes."""

    def __init__(
        self, settings: NodeSettings, host: NodeHost, prompt_parent: QWidget, parent: QObject | None = None
    ) -> None:
        super().__init__(parent)
        self.__settings: Final = settings
        self.__host: Final = host
        self.__prompt_parent: Final = prompt_parent
        self.__state: RuleState | None = None
        self.__refusal: RuleState | None = None
        self.__busy = False
        self.__check_pending = False
        # an answer to an earlier question than the last one asked is dropped
        self.__asked = 0
        self.__prompt: QMessageBox | None = None
        settings.enabled_changed.connect(self.check_later)  # type: ignore[attr-defined]
        settings.serve_web_changed.connect(self.check_later)  # type: ignore[attr-defined]
        settings.port_changed.connect(self.check_later)  # type: ignore[attr-defined]
        settings.listen_on_changed.connect(self.check_later)  # type: ignore[attr-defined]

    @property
    def state(self) -> RuleState | None:
        """What the firewall was last found to hold; ``None`` when nothing was asked of it, or while it is asked."""
        return self.__state

    @property
    def refusal(self) -> RuleState | None:
        """What keeps the firewall from letting in the network the settings ask for; ``None`` when nothing does, or
        none is asked for."""
        return self.__refusal

    @property
    def busy(self) -> bool:
        """Whether the firewall is being asked or changed."""
        return self.__busy

    @property
    def prompt(self) -> QMessageBox | None:
        """The question now shown, or ``None``."""
        return self.__prompt

    def check_later(self) -> None:
        """Check what the settings ask for once control is back in the event loop, so several settings applied together
        are checked once."""
        if self.__check_pending:
            return
        self.__check_pending = True
        QTimer.singleShot(0, self, self.__check)

    def add_rule(self, port: int) -> None:
        """Add the rule for ``port``, asking UAC, whose prompt shows the commands, then read it back.

        :param port: the port.
        """
        self.__ask(port, lambda program: add_rule(program, port))

    def remove_rule(self, port: int) -> None:
        """Remove the rule, asking UAC, whose prompt shows the commands, then read it back.

        :param port: the port the answer is about.
        """
        self.__ask(port, remove_rule)

    def verify_rule(self, port: int) -> None:
        """Read the rule and say what is there, changing nothing.

        :param port: the port it is to let in.
        """
        self.__ask(port)

    def __wants_network(self) -> bool:
        """Whether the settings ask for the node to be reached from the network."""
        settings = self.__settings
        return settings.enabled and settings.serve_web and ListenChoice.parse(settings.listen_on).network_access

    def __check(self) -> None:
        """Bring what the node may serve in line with the settings, asking the firewall when they want the network."""
        self.__check_pending = False
        self.__close_prompt()
        self.__refusal = None
        port = self.__settings.port
        if self.__wants_network() and sys.platform == "win32":
            # a node not yet started waits for the answer, so it is not started for this machine alone and restarted
            self.__host.await_network()
            self.__ask(port, prompting=True)
            return
        # nothing to ask: an earlier question's answer no longer matters
        self.__asked += 1
        self.__busy = False
        self.__state = None
        self.__host.allow_network(port if self.__wants_network() else None)
        self.rule_state_changed.emit(None)

    def __ask(self, port: int, change: Callable[[str], None] | None = None, *, prompting: bool = False) -> None:
        """Read the rule on a thread of its own, after ``change``, and take the answer on this one.

        One reading answers for ``port`` and for the port the node uses, which differ while a port is only staged: a
        rule added for the one replaces the rule for the other.

        :param port: the port the answer is about.
        :param change: what to do to the firewall first, given the node's program; it waits on PowerShell and UAC.
        :param prompting: whether to ask to add the rule when it is not there.
        """
        self.__asked += 1
        asked = self.__asked
        self.__busy = True
        self.__state = None
        self.rule_state_changed.emit(None)
        relay = PoolRelay.instance()
        program = node_program()
        ports = (port, self.__settings.port)

        def run() -> None:
            if change is not None:
                change(program)
            relay.post(self, self.__answered, asked, ports, rule_states(program, ports), prompting)

        threading.Thread(target=run, name="node-firewall", daemon=True).start()

    def __answered(
        self, asked: int, ports: tuple[int, int], states: tuple[RuleState, RuleState], prompting: bool
    ) -> None:
        """Take what the firewall holds.

        :param asked: which question this answers.
        :param ports: the port asked about, then the port the node used when it was asked.
        :param states: what is there for each of them.
        :param prompting: whether to ask to add the rule when it is not there.
        """
        if asked != self.__asked:
            return
        port, used_port = ports
        state, used_state = states
        self.__busy = False
        self.__state = state
        LOG.info("the firewall rule for port %d: %s", port, state)
        if self.__wants_network() and used_port == self.__settings.port:
            self.__refusal = None if used_state == RuleState.MATCHES else used_state
            self.__host.allow_network(used_port if used_state == RuleState.MATCHES else None)
            if prompting and used_state not in (RuleState.MATCHES, RuleState.UNKNOWN):
                self.__show_prompt(used_port, used_state)
        self.rule_state_changed.emit(state)

    def __show_prompt(self, port: int, state: RuleState) -> None:
        """Ask whether to add the rule, without holding anything up.

        :param port: the port it would let in.
        :param state: what the firewall holds now.
        """
        explanation = (
            f"Adding the rule lets in TCP port {port}, on private networks only, from devices on your own subnet only. "
            "Windows then asks for permission.\n\n"
            "Without it the node serves this computer only."
        )
        if state == RuleState.BLOCKED:
            explanation += "\n\nA firewall rule blocks this program now. Adding the rule removes that block."
        prompt = QMessageBox(self.__prompt_parent)
        prompt.setIcon(QMessageBox.Icon.Question)
        prompt.setWindowTitle(PROMPT_TITLE)
        prompt.setText("The node is set to listen on your network, but Windows' firewall does not let it in.")
        prompt.setInformativeText(explanation)
        add_button = prompt.addButton("Add rule", QMessageBox.ButtonRole.AcceptRole)
        prompt.addButton("Not now", QMessageBox.ButtonRole.RejectRole)

        def finished() -> None:
            if self.__prompt is not prompt:
                return
            self.__prompt = None
            prompt.deleteLater()
            if prompt.clickedButton() is add_button:
                self.add_rule(port)

        prompt.finished.connect(finished)
        self.__prompt = prompt
        prompt.open()

    def __close_prompt(self) -> None:
        """Take a question the settings have moved past off the screen, unanswered."""
        prompt, self.__prompt = self.__prompt, None
        if prompt is not None:
            prompt.close()
            prompt.deleteLater()
