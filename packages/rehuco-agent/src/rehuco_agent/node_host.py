"""The agent's side of the local node: a child process started late and stopped fast (#506, [[nodes#two-roles]]).

The node runs as the agent's user, for as long as the agent runs -- in the tray included -- and is **never
allowed to slow the agent down**: it starts on a timer a few seconds after the window is up, so opening a file
pays nothing for it, and a quit that arrives while it is still starting kills it outright rather than waiting.
A running node is asked to stop by closing its stdin (the pipe the node watches, see ``rehuco_node``), with a
short grace before it is killed.

The node takes what it serves from its command line, so changing it restarts the node. What the node says back is
its heartbeat, read as the node's folder changes, and its log records, read
from its stderr (:mod:`rehuco_node.host_log`).
"""

import logging
import secrets
from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path
from typing import Final

from PySide6.QtCore import QFileSystemWatcher, QObject, QProcess, QProcessEnvironment, QTimer, Signal
from rehuco_node.__main__ import TOKEN_VARIABLE
from rehuco_node.host_log import relay
from rehuco_node.listening import ListenChoice
from rehuco_node.local_node import WebState, node_folder, now_iso, read_heartbeat

from .own_program import own_program
from .settings.node_settings import NodeSettings
from .settings.persistent_settings import folders, settings_dir

LOG: Final = logging.getLogger(__name__)

START_DELAY_MS: Final = 3000
"""How long after :meth:`NodeHost.start_later` the node is started: past the window's own first paint and the
first document's open."""

STOP_GRACE_MS: Final = 1500
"""How long a running node gets to leave on its own after its stdin is closed, before it is killed."""

KILL_WAIT_MS: Final = 500
"""How long a kill is waited on, so the process is gone before the agent exits."""

CERTIFICATE_NAME: Final = "certificate.pem"
"""The node's certificate in its folder, as :data:`rehuco_node.certificate.CERTIFICATE_FILE_NAME` has it: importing
that module loads ``cryptography``, which the agent's start is spared."""


class NodeState(StrEnum):
    """Where the hosted node is in its life, as the Local Node page shows it."""

    DISABLED = "disabled"
    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    FAILED = "failed"


def certificate_path() -> Path:
    """The node's certificate file."""
    return node_folder(folders()) / CERTIFICATE_NAME


def node_command() -> list[str]:
    """The command that runs the node the same way this agent was run.

    ``rehuco-agent --node`` reaches the node's ``main``, so the packaged exe, the dev launcher and the console
    script all host it as themselves; only ``python -m rehuco_agent`` (``argv[0]`` a ``.py`` file) has to go back
    through the interpreter. A settings dir is passed on, so the node writes where this agent reads
    ([[packaging-deployment#app-folders]]).

    :returns: the program and its arguments.
    """
    command = [*own_program(), "--node"]
    folder = settings_dir()
    if folder is not None:
        command += ["--settings-dir", str(folder)]
    return command


class NodeHost(QObject):  # pylint: disable=too-many-instance-attributes
    """Starts, watches and stops the local node process, following the `NodeSettings` live.

    A choice beyond localhost reaches the node only for the port :meth:`allow_network` was given; until then the node
    is started for this machine alone.

    :param settings: the shared node settings, followed as they change.
    :param command: the program and arguments that run the node; :func:`node_command` by default. What the node
        serves is appended to them.
    :param parent: optional Qt parent.
    """

    state_changed = Signal(object)
    """Emitted with the new :class:`NodeState` whenever it changes."""

    status_changed = Signal(object)
    """Emitted with :attr:`web_state` whenever it changes."""

    def __init__(
        self, settings: NodeSettings, command: Sequence[str] | None = None, parent: QObject | None = None
    ) -> None:
        super().__init__(parent)
        self.__settings: Final = settings
        self.__command: Final = list(node_command() if command is None else command)
        self.__process: Final = QProcess(self)
        self.__process.setProcessChannelMode(QProcess.ProcessChannelMode.ForwardedOutputChannel)
        self.__process.readyReadStandardError.connect(self.__read_log)
        self.__process.started.connect(self.__on_started)
        self.__process.finished.connect(self.__on_finished)
        self.__process.errorOccurred.connect(self.__on_error)
        self.__state: NodeState = NodeState.DISABLED if not settings.enabled else NodeState.STOPPED
        # a start requested while the node is already leaving (enabled toggled off and on quickly) waits for the exit
        self.__restart_pending = False
        self.__token: Final = secrets.token_urlsafe(32)
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert(TOKEN_VARIABLE, self.__token)
        self.__process.setProcessEnvironment(environment)
        self.__network_port: int | None = None
        # the delayed start waits for an answer about the network that is on its way
        self.__awaiting_network = False
        self.__start_held = False
        self.__served: list[str] = []
        self.__started_at = ""
        self.__web_state: WebState | None = None
        self.__folder: Final = node_folder(folders())
        self.__watcher: Final = QFileSystemWatcher(self)
        self.__watcher.directoryChanged.connect(self.__read_status)
        settings.enabled_changed.connect(self.__on_enabled_changed)  # type: ignore[attr-defined]
        settings.serve_web_changed.connect(self.__restart_soon)  # type: ignore[attr-defined]
        settings.port_changed.connect(self.__restart_soon)  # type: ignore[attr-defined]
        settings.listen_on_changed.connect(self.__restart_soon)  # type: ignore[attr-defined]

    @property
    def state(self) -> NodeState:
        """Where the node is in its life."""
        return self.__state

    @property
    def pid(self) -> int:
        """The node's process id while it runs, ``0`` otherwise."""
        return int(self.__process.processId()) if self.__state == NodeState.RUNNING else 0

    @property
    def token(self) -> str:
        """What the node asks of a request for anything but its status; one per session."""
        return self.__token

    @property
    def web_state(self) -> WebState | None:
        """What the running node says its web server does; ``None`` until it has said so."""
        return self.__web_state

    def allow_network(self, port: int | None) -> None:
        """Say which port the node may be reached at from the network, restarting it when that changes what it serves.

        :param port: the port the firewall lets in; ``None`` for this machine alone.
        """
        self.__network_port = port
        self.__awaiting_network = False
        if self.__start_held:
            self.__start_held = False
            self.__start_if_enabled()
        else:
            self.__restart_soon()

    def await_network(self) -> None:
        """Hold the delayed start until :meth:`allow_network` is called: the firewall is being asked, and a node
        started before its answer would be started for this machine alone, then restarted a moment later."""
        self.__awaiting_network = True

    def start_later(self, delay_ms: int = START_DELAY_MS) -> None:
        """Start the node after ``delay_ms``, if it is enabled then.

        :param delay_ms: the delay; :data:`START_DELAY_MS` by default.
        """
        QTimer.singleShot(delay_ms, self, self.__start_if_enabled)

    def start(self) -> None:
        """Start the node now, unless it already runs or is starting."""
        if self.__process.state() != QProcess.ProcessState.NotRunning:
            return
        self.__restart_pending = False
        self.__served = self.__web_arguments()
        self.__started_at = now_iso()
        command = [*self.__command, *self.__served]
        LOG.info("starting the local node: %s", " ".join(command))
        self.__set_state(NodeState.STARTING)
        self.__process.start(command[0], command[1:])

    def stop(self) -> None:
        """Stop the node, fast: a node still starting is killed at once, a running one gets :data:`STOP_GRACE_MS`
        after its stdin is closed, then is killed too. Returns with the process gone."""
        self.__restart_pending = False
        state = self.__process.state()
        if state == QProcess.ProcessState.NotRunning:
            return
        if state == QProcess.ProcessState.Starting:
            LOG.info("the local node was still starting; killing it")
            self.__process.kill()
            self.__process.waitForFinished(KILL_WAIT_MS)
            return
        LOG.info("asking the local node to stop")
        self.__process.closeWriteChannel()
        if not self.__process.waitForFinished(STOP_GRACE_MS):
            LOG.warning("the local node did not stop in %d ms; killing it", STOP_GRACE_MS)
            self.__process.kill()
            self.__process.waitForFinished(KILL_WAIT_MS)

    def __web_arguments(self) -> list[str]:
        """What the settings, and what the network was allowed, ask the node to serve."""
        if not self.__settings.serve_web:
            return ["--no-web"]
        choice = ListenChoice.parse(self.__settings.listen_on)
        if choice.network_access and self.__network_port != self.__settings.port:
            choice = ListenChoice()
        return ["--port", str(self.__settings.port), "--listen", choice.text]

    def __restart_soon(self) -> None:
        """Restart once control is back in the event loop, so several settings applied together restart once."""
        QTimer.singleShot(0, self, self.__restart_if_changed)

    def __restart_if_changed(self) -> None:
        """Ask a running node serving something else to leave; :meth:`__on_finished` starts the next one.

        Nothing waits here: the node is killed later if it has not left.
        """
        if (
            self.__state != NodeState.RUNNING
            or self.__restart_pending
            or not self.__settings.enabled
            or self.__web_arguments() == self.__served
        ):
            return
        LOG.info("restarting the local node: what it serves changed")
        self.__restart_pending = True
        leaving = self.__started_at
        self.__process.closeWriteChannel()
        QTimer.singleShot(STOP_GRACE_MS, self, lambda: self.__kill_if_still(leaving))

    def __kill_if_still(self, started_at: str) -> None:
        """Kill the node asked to leave for a restart, if it is still the one running.

        :param started_at: when that node was started.
        """
        if self.__restart_pending and self.__started_at == started_at:
            self.__process.kill()

    def __read_log(self) -> None:
        """Log each whole line the node has written to its stderr: its records (:mod:`rehuco_node.host_log`)."""
        self.__process.setReadChannel(QProcess.ProcessChannel.StandardError)
        while self.__process.canReadLine():
            relay(bytes(self.__process.readLine().data()).decode(errors="replace").rstrip())

    def __read_status(self) -> None:
        """Take the web state from the heartbeat of the node now running; an earlier node's is left alone."""
        heartbeat = read_heartbeat(self.__folder)
        if self.__state != NodeState.RUNNING or heartbeat is None or heartbeat.started < self.__started_at:
            return
        self.__set_web_state(heartbeat.web)

    def __set_web_state(self, web_state: WebState | None) -> None:
        """Record and announce what the web server does, once per change.

        :param web_state: the new one.
        """
        if web_state == self.__web_state:
            return
        self.__web_state = web_state
        self.status_changed.emit(web_state)

    def __watch(self) -> None:
        """Watch the node's folder, where its heartbeat is replaced, making the folder if the node has not yet."""
        try:
            self.__folder.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            LOG.warning("cannot watch the node's folder %s: %s", self.__folder, error)
            return
        if not self.__watcher.directories():
            self.__watcher.addPath(str(self.__folder))
        self.__read_status()

    def __start_if_enabled(self) -> None:
        """The timer's target: start only if the setting is still on by the time it fires, and once the network's
        answer is in."""
        if self.__awaiting_network:
            self.__start_held = True
        elif self.__settings.enabled:
            self.start()

    def __on_enabled_changed(self, enabled: bool) -> None:
        """Follow the setting live: start when turned on, stop when turned off.

        :param enabled: the new value.
        """
        if enabled:
            if self.__process.state() == QProcess.ProcessState.NotRunning:
                self.start()
            else:
                # the process is still on its way out from a stop; start again once it has gone
                self.__restart_pending = True
        else:
            self.stop()
            self.__set_state(NodeState.DISABLED)

    def __on_started(self) -> None:
        """The process is up."""
        LOG.info("the local node runs, pid %d", self.__process.processId())
        self.__set_state(NodeState.RUNNING)
        self.__watch()
        # what it serves may have changed while it was starting
        self.__restart_soon()

    def __on_finished(self, exit_code: int, exit_status: QProcess.ExitStatus) -> None:
        """The process is gone, however it went.

        :param exit_code: its exit code.
        :param exit_status: whether it exited or crashed.
        """
        self.__read_log()
        # a last line the node did not end, as when it was killed while writing
        last = bytes(self.__process.readAllStandardError().data()).decode(errors="replace").rstrip()
        if last:
            relay(last)
        crashed = exit_status == QProcess.ExitStatus.CrashExit
        if crashed or exit_code != 0:
            LOG.warning("the local node ended with code %d (%s)", exit_code, exit_status.name)
            self.__set_state(NodeState.FAILED)
        else:
            LOG.info("the local node stopped")
            self.__set_state(NodeState.DISABLED if not self.__settings.enabled else NodeState.STOPPED)
        if self.__restart_pending and self.__settings.enabled:
            self.start()

    def __on_error(self, error: QProcess.ProcessError) -> None:
        """The process could not be started or broke; a crash also reaches :meth:`__on_finished`.

        :param error: what went wrong.
        """
        if error == QProcess.ProcessError.FailedToStart:
            LOG.error("the local node could not be started: %s", self.__process.errorString())
            self.__set_state(NodeState.FAILED)

    def __set_state(self, state: NodeState) -> None:
        """Record and announce a state, once per change.

        :param state: the new state.
        """
        if state == self.__state:
            return
        self.__state = state
        if state != NodeState.RUNNING:
            self.__set_web_state(None)
        self.state_changed.emit(state)
