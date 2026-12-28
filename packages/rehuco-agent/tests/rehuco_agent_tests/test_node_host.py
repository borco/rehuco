"""Tests for NodeHost: the node as a child process, started late and stopped fast (#506)."""

import sys
from pathlib import Path

from PySide6.QtCore import QProcess
from pytest import CaptureFixture, LogCaptureFixture, fixture
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent import node_host
from rehuco_agent.node_host import NodeHost, NodeState, node_command
from rehuco_agent.own_program import own_program
from rehuco_agent.settings.node_settings import NodeSettings
from rehuco_agent.settings.persistent_settings import folders
from rehuco_node.local_node import (
    HEARTBEAT_FILE_NAME,
    ListenedAddress,
    NodeHeartbeat,
    WebState,
    node_folder,
    now_iso,
)

# captured at import, before the autouse conftest fixture replaces it on the class for every test
REAL_START_LATER = NodeHost.start_later

WAITS_FOR_STDIN = [sys.executable, "-c", "import sys; sys.stdin.read()"]
"""A child that lives until its stdin is closed, as the node does."""

EXITS_WITH_3 = [sys.executable, "-c", "raise SystemExit(3)"]
NO_SUCH_PROGRAM = ["rehuco-no-such-program-for-the-tests"]


@fixture
def settings() -> NodeSettings:
    """Node settings with the node on."""
    return NodeSettings()


def wait_for(qtbot: QtBot, host: NodeHost, state: NodeState) -> None:
    """Block until the host reports ``state``.

    :param qtbot: the bot.
    :param host: the host to watch.
    :param state: the state to wait for.
    """
    if host.state != state:
        qtbot.waitUntil(lambda: host.state == state, timeout=15000)


def replace_heartbeat(folder: Path, heartbeat: NodeHeartbeat) -> None:
    """Replace the heartbeat file, as the node does: on Linux a folder's watcher hears nothing of a file rewritten in
    place.

    :param folder: the node's folder.
    :param heartbeat: what to write.
    """
    written = folder / f"{HEARTBEAT_FILE_NAME}.new"
    written.write_text(heartbeat.to_json(), encoding="utf-8")
    written.replace(folder / HEARTBEAT_FILE_NAME)


def test_node_command_runs_the_launched_executable_with_node(mocker: MockerFixture) -> None:
    """Launched as an executable, the node is that executable with ``--node``; a settings dir is passed on.

    **Test steps:**

    * make ``argv[0]`` an exe and the settings dir a folder
    * verify the command
    """
    mocker.patch.object(sys, "argv", ["C:\\apps\\Rehuco.exe"])
    mocker.patch.object(node_host, "settings_dir", return_value=Path("C:/state"))

    assert node_command() == [
        str(Path("C:\\apps\\Rehuco.exe").resolve()),
        "--node",
        "--settings-dir",
        str(Path("C:/state")),
    ]


def test_node_command_goes_through_the_interpreter_for_python_m(mocker: MockerFixture) -> None:
    """Launched as ``python -m rehuco_agent`` (``argv[0]`` a ``.py`` file), the node is ``python -m rehuco_agent
    --node``, with no settings dir when none is set.

    **Test steps:**

    * make ``argv[0]`` a ``__main__.py`` path and the settings dir ``None``
    * verify the command
    """
    mocker.patch.object(sys, "argv", ["C:\\src\\rehuco_agent\\__main__.py"])
    mocker.patch.object(node_host, "settings_dir", return_value=None)

    assert node_command() == [sys.executable, "-m", "rehuco_agent", "--node"]


def test_initial_state_follows_the_setting(settings: NodeSettings) -> None:
    """A host over an enabled setting starts stopped; over a disabled one, disabled.

    **Test steps:**

    * build a host with the node on and one with it off
    * verify the states and that neither reports a pid
    """
    on = NodeHost(settings, WAITS_FOR_STDIN)
    settings_off = NodeSettings()
    settings_off.enabled = False
    off = NodeHost(settings_off, WAITS_FOR_STDIN)

    assert on.state == NodeState.STOPPED
    assert off.state == NodeState.DISABLED
    assert on.pid == 0


def test_start_runs_the_node_and_stop_ends_it(qtbot: QtBot, settings: NodeSettings) -> None:
    """``start`` goes through starting to running with a pid; ``stop`` closes the child's stdin and the child
    leaves on its own, ending stopped.

    **Test steps:**

    * start, wait for running, record the pid
    * stop, verify stopped with no pid, and that the process is gone
    """
    host = NodeHost(settings, WAITS_FOR_STDIN)
    states: list[NodeState] = []
    host.state_changed.connect(states.append)

    host.start()
    wait_for(qtbot, host, NodeState.RUNNING)
    assert host.pid > 0
    host.stop()

    assert host.state == NodeState.STOPPED
    assert host.pid == 0
    assert states[:2] == [NodeState.STARTING, NodeState.RUNNING]
    assert states[-1] == NodeState.STOPPED


def test_a_second_start_while_running_is_ignored(qtbot: QtBot, settings: NodeSettings) -> None:
    """Starting a running node starts nothing: the pid stays the same.

    **Test steps:**

    * start and wait for running; start again
    * verify the pid is unchanged, then stop
    """
    host = NodeHost(settings, WAITS_FOR_STDIN)
    host.start()
    wait_for(qtbot, host, NodeState.RUNNING)
    pid = host.pid

    host.start()

    assert host.pid == pid
    host.stop()


def test_stop_kills_a_node_that_is_still_starting(qtbot: QtBot, settings: NodeSettings, mocker: MockerFixture) -> None:
    """A stop that arrives while the process still reports *starting* kills it outright, with no grace and no
    attempt to close its stdin.

    **Test steps:**

    * start and wait for the process to be up, then make it report ``Starting`` to the host
    * stop; verify ``kill`` ran and ``closeWriteChannel`` did not, and that the process is gone
    """
    host = NodeHost(settings, WAITS_FOR_STDIN)
    host.start()
    wait_for(qtbot, host, NodeState.RUNNING)
    process = host.findChild(QProcess)
    assert process is not None
    mocker.patch.object(process, "state", return_value=QProcess.ProcessState.Starting)
    kill = mocker.spy(process, "kill")
    close_stdin = mocker.spy(process, "closeWriteChannel")

    host.stop()

    kill.assert_called_once()
    close_stdin.assert_not_called()
    qtbot.waitUntil(lambda: host.state != NodeState.RUNNING, timeout=15000)


def test_stop_kills_a_node_that_ignores_its_stdin(qtbot: QtBot, settings: NodeSettings, mocker: MockerFixture) -> None:
    """A child that does not leave within the grace is killed, and the kill is waited on.

    **Test steps:**

    * start a child that never reads stdin, wait for running
    * make the grace zero and stop
    * verify ``kill`` ran and the process is gone
    """
    mocker.patch.object(node_host, "STOP_GRACE_MS", 1)
    host = NodeHost(settings, [sys.executable, "-c", "import time; time.sleep(60)"])
    host.start()
    wait_for(qtbot, host, NodeState.RUNNING)
    process = host.findChild(QProcess)
    assert process is not None
    kill = mocker.spy(process, "kill")

    host.stop()

    kill.assert_called_once()
    assert process.state() == QProcess.ProcessState.NotRunning


def test_stop_with_nothing_running_does_nothing(settings: NodeSettings) -> None:
    """``stop`` on a host that never started is a no-op.

    **Test steps:**

    * stop a fresh host
    * verify the state is unchanged
    """
    host = NodeHost(settings, WAITS_FOR_STDIN)

    host.stop()

    assert host.state == NodeState.STOPPED


def test_a_child_that_exits_with_an_error_reads_as_failed(qtbot: QtBot, settings: NodeSettings) -> None:
    """A node process ending with a non-zero code is a failure, logged, not a stop.

    **Test steps:**

    * start a child that exits with 3
    * verify the host ends failed
    """
    host = NodeHost(settings, EXITS_WITH_3)

    host.start()
    wait_for(qtbot, host, NodeState.FAILED)

    assert host.state == NodeState.FAILED


def test_a_program_that_cannot_start_reads_as_failed(qtbot: QtBot, settings: NodeSettings) -> None:
    """A command that does not exist fails to start, and the host says so.

    **Test steps:**

    * start a host over a program name nothing resolves
    * verify the host ends failed
    """
    host = NodeHost(settings, NO_SUCH_PROGRAM)

    host.start()
    wait_for(qtbot, host, NodeState.FAILED)

    assert host.state == NodeState.FAILED


def test_the_setting_starts_and_stops_the_node_live(qtbot: QtBot, settings: NodeSettings) -> None:
    """Turning the setting off stops a running node and reads disabled; turning it on starts it again.

    **Test steps:**

    * start and wait for running; set ``enabled`` ``False``
    * verify disabled and the process gone; set ``enabled`` ``True``
    * verify running again, then stop
    """
    host = NodeHost(settings, WAITS_FOR_STDIN)
    host.start()
    wait_for(qtbot, host, NodeState.RUNNING)

    settings.enabled = False
    assert host.state == NodeState.DISABLED
    assert host.pid == 0

    settings.enabled = True
    wait_for(qtbot, host, NodeState.RUNNING)
    assert host.pid > 0
    host.stop()


def test_enabling_while_the_old_process_is_still_leaving_restarts_once_it_has_gone(
    qtbot: QtBot, settings: NodeSettings
) -> None:
    """An enable that lands while the previous process is still on its way out waits for its exit and starts
    then, rather than starting nothing or starting twice.

    **Test steps:**

    * start, wait for running; make the process report ``Running`` to the enable handler as if still leaving
    * set ``enabled`` ``True`` on an already-enabled host through the handler and let the real process finish
    * verify the node is running again afterward
    """
    host = NodeHost(settings, WAITS_FOR_STDIN)
    host.start()
    wait_for(qtbot, host, NodeState.RUNNING)
    process = host.findChild(QProcess)
    assert process is not None
    # the enable arrives while the process still runs: the host must defer the start to the exit
    host._NodeHost__on_enabled_changed(True)  # type: ignore[attr-defined]  # pylint: disable=protected-access
    first_pid = host.pid

    process.closeWriteChannel()
    qtbot.waitUntil(lambda: host.state == NodeState.RUNNING and host.pid != first_pid, timeout=15000)

    assert host.pid not in (0, first_pid)
    host.stop()


def test_start_later_starts_only_if_still_enabled(qtbot: QtBot, settings: NodeSettings) -> None:
    """The timer's start honors the setting at the time it fires: off means nothing starts.

    **Test steps:**

    * arm the real ``start_later`` with no delay on a host, then turn the setting off before it fires
    * verify nothing started; arm again with the setting on and verify it did
    """
    host = NodeHost(settings, WAITS_FOR_STDIN)
    REAL_START_LATER(host, 0)
    settings.enabled = False
    qtbot.wait(50)
    assert host.state == NodeState.DISABLED

    settings.enabled = True  # starts at once through the live handler; stop it to test the timer alone
    wait_for(qtbot, host, NodeState.RUNNING)
    host.stop()
    REAL_START_LATER(host, 0)
    wait_for(qtbot, host, NodeState.RUNNING)

    assert host.pid > 0
    host.stop()


def test_the_delayed_start_waits_for_the_network_answer(qtbot: QtBot, settings: NodeSettings) -> None:
    """A start by the timer is held while the firewall is asked, so the node starts once, with the answer.

    **Test steps:**

    * announce an answer, then arm the real ``start_later`` with no delay
    * verify nothing started; give the answer and verify the node starts for the network
    """
    settings.listen_on = "all"
    host = NodeHost(settings, WAITS_FOR_STDIN)
    host.await_network()
    REAL_START_LATER(host, 0)
    qtbot.wait(50)
    assert host.state == NodeState.STOPPED

    host.allow_network(settings.port)
    wait_for(qtbot, host, NodeState.RUNNING)

    assert host._NodeHost__served[-1] == "all"  # type: ignore[attr-defined]  # pylint: disable=protected-access
    host.stop()


def test_own_program_is_what_node_command_runs(mocker: MockerFixture) -> None:
    """The probe child and the node are run the same way as this agent was (#580).

    **Test steps:**

    * make ``argv[0]`` an exe and then a ``.py`` file
    * verify the program is the exe, then the interpreter running the module
    """
    mocker.patch.object(sys, "argv", ["C:\\apps\\Rehuco.exe"])
    assert own_program() == [str(Path("C:\\apps\\Rehuco.exe").resolve())]

    mocker.patch.object(sys, "argv", ["C:\\src\\rehuco_agent\\__main__.py"])
    assert own_program() == [sys.executable, "-m", "rehuco_agent"]


# region what the node serves

REPORTS_ITS_ARGUMENTS = [
    sys.executable,
    "-c",
    "import os, sys; print(sys.argv[1:], os.environ['REHUCO_NODE_TOKEN']); sys.stdin.read()",
]
"""A child that says what it was given, then waits as the node does."""


def arguments_of(host: NodeHost) -> list[str]:
    """What the host appended to the command for the node now running.

    :param host: the host.
    """
    return host._NodeHost__served  # type: ignore[attr-defined]  # pylint: disable=protected-access


def test_the_node_is_told_the_port_and_localhost(settings: NodeSettings) -> None:
    """A choice beyond localhost reaches the node only for the port the network was allowed at.

    **Test steps:**

    * set a network choice; start and read the arguments; verify localhost
    * allow the port; start again and verify the choice
    """
    settings.listen_on = "all"
    host = NodeHost(settings, WAITS_FOR_STDIN)
    host.start()
    assert arguments_of(host) == ["--port", "8348", "--listen", "localhost"]
    host.stop()

    host.allow_network(8348)
    host.start()

    assert arguments_of(host) == ["--port", "8348", "--listen", "all"]
    host.stop()


def test_a_network_allowed_for_another_port_is_not_used(settings: NodeSettings) -> None:
    """The rule lets in one port: after the port changes, the node is for this machine alone again.

    **Test steps:**

    * allow the old port, change the port, start
    * verify localhost
    """
    settings.listen_on = "all"
    host = NodeHost(settings, WAITS_FOR_STDIN)
    host.allow_network(8348)
    settings.port = 9000

    host.start()

    assert arguments_of(host) == ["--port", "9000", "--listen", "localhost"]
    host.stop()


def test_with_no_web_pages_the_node_is_told_so(settings: NodeSettings) -> None:
    """With the web switch off the node gets ``--no-web`` and no port.

    **Test steps:**

    * turn serving off and start
    * verify the arguments
    """
    settings.serve_web = False
    host = NodeHost(settings, WAITS_FOR_STDIN)

    host.start()

    assert arguments_of(host) == ["--no-web"]
    host.stop()


def test_the_token_reaches_the_node_by_its_environment_alone(
    qtbot: QtBot, settings: NodeSettings, caplog: LogCaptureFixture, capfd: CaptureFixture[str]
) -> None:
    """The node finds the token in its environment; it is on no command line and in no log.

    **Test steps:**

    * start a child that prints its arguments and the token
    * verify the printed token is the host's, and that the log and the arguments lack it
    """
    caplog.set_level("DEBUG")
    host = NodeHost(settings, REPORTS_ITS_ARGUMENTS)
    host.start()
    wait_for(qtbot, host, NodeState.RUNNING)
    host.stop()

    output = capfd.readouterr().out
    assert output.strip().endswith(host.token)
    assert output.count(host.token) == 1
    assert host.token not in caplog.text


def test_changing_what_it_serves_restarts_the_node(qtbot: QtBot, settings: NodeSettings) -> None:
    """Several settings changed together restart the node once, without anything waiting.

    **Test steps:**

    * start and wait for running
    * change the port and turn serving off
    * wait for a node with another pid, and verify what it was told
    """
    host = NodeHost(settings, WAITS_FOR_STDIN)
    states: list[NodeState] = []
    host.start()
    wait_for(qtbot, host, NodeState.RUNNING)
    first = host.pid
    host.state_changed.connect(states.append)

    settings.port = 9000
    settings.serve_web = False
    qtbot.waitUntil(lambda: host.state == NodeState.RUNNING and host.pid != first, timeout=15000)

    assert arguments_of(host) == ["--no-web"]
    assert states.count(NodeState.STARTING) == 1
    host.stop()


def test_a_change_that_changes_nothing_served_does_not_restart(qtbot: QtBot, settings: NodeSettings) -> None:
    """A network choice not yet allowed leaves the node as it is.

    **Test steps:**

    * start, then pick all without allowing the network
    * verify the same node runs
    """
    host = NodeHost(settings, WAITS_FOR_STDIN)
    host.start()
    wait_for(qtbot, host, NodeState.RUNNING)
    first = host.pid

    settings.listen_on = "all"
    qtbot.wait(100)

    assert host.pid == first
    host.stop()


def test_a_node_that_will_not_leave_for_a_restart_is_killed(
    qtbot: QtBot, settings: NodeSettings, mocker: MockerFixture
) -> None:
    """A node ignoring its closed stdin is killed after the grace, and the next one starts.

    **Test steps:**

    * start a child that never reads stdin; make the grace tiny
    * change the port and wait for another node
    """
    mocker.patch.object(node_host, "STOP_GRACE_MS", 50)
    host = NodeHost(settings, [sys.executable, "-c", "import time; time.sleep(60)"])
    host.start()
    wait_for(qtbot, host, NodeState.RUNNING)
    first = host.pid

    settings.port = 9000
    qtbot.waitUntil(lambda: host.state == NodeState.RUNNING and host.pid != first, timeout=15000)

    assert arguments_of(host) == ["--port", "9000", "--listen", "localhost"]
    host.stop()


def test_a_node_already_gone_is_not_killed_for_a_restart(settings: NodeSettings, mocker: MockerFixture) -> None:
    """The grace running out after the old node left does nothing to the new one.

    **Test steps:**

    * run the grace's end with no restart pending
    """
    host = NodeHost(settings, WAITS_FOR_STDIN)
    kill = mocker.spy(host._NodeHost__process, "kill")  # type: ignore[attr-defined]  # pylint: disable=protected-access

    host._NodeHost__kill_if_still("")  # type: ignore[attr-defined]  # pylint: disable=protected-access

    kill.assert_not_called()


def test_the_heartbeat_says_what_the_node_serves(qtbot: QtBot, settings: NodeSettings) -> None:
    """A heartbeat written while the node runs is taken up as the folder changes; an older node's is not.

    **Test steps:**

    * start and wait for running
    * write a heartbeat from before this node, then one from now
    * verify only the second is taken, and that it is forgotten once the node stops
    """
    host = NodeHost(settings, WAITS_FOR_STDIN)
    host.start()
    wait_for(qtbot, host, NodeState.RUNNING)
    folder = node_folder(folders())
    web = WebState(8348, (ListenedAddress("localhost", "127.0.0.1"),))
    old = NodeHeartbeat(1, "0", "2000-01-01T00:00:00+00:00", now_iso(), web)
    replace_heartbeat(folder, old)
    qtbot.wait(100)
    assert host.web_state is None

    new = NodeHeartbeat(1, "0", now_iso(), now_iso(), web)
    replace_heartbeat(folder, new)
    qtbot.waitUntil(lambda: host.web_state == web, timeout=15000)
    host.stop()

    assert host.web_state is None
    (folder / HEARTBEAT_FILE_NAME).unlink()


def test_a_node_folder_that_cannot_be_made_is_logged(
    qtbot: QtBot, settings: NodeSettings, mocker: MockerFixture, caplog: LogCaptureFixture
) -> None:
    """With no folder to watch the node still runs, and the log says why nothing is heard from it.

    **Test steps:**

    * make creating folders fail, then start
    * verify the warning
    """
    host = NodeHost(settings, WAITS_FOR_STDIN)
    mocker.patch.object(Path, "mkdir", side_effect=OSError("denied"))

    host.start()
    wait_for(qtbot, host, NodeState.RUNNING)

    assert "cannot watch the node's folder" in caplog.text
    host.stop()


# endregion


def test_what_the_node_writes_to_stderr_reaches_the_agents_log(
    qtbot: QtBot, settings: NodeSettings, mocker: MockerFixture
) -> None:
    """Each line is logged as it comes, and a last one with no end when the node is gone.

    **Test steps:**

    * start a child that writes a line and part of another to stderr, then exits
    * verify both were relayed, in order
    """
    relayed = mocker.patch.object(node_host, "relay")
    host = NodeHost(settings, [sys.executable, "-c", "import sys; sys.stderr.write('one\\ntwo')"])

    host.start()

    qtbot.waitUntil(lambda: relayed.call_count == 2, timeout=15000)
    assert [args.args[0] for args in relayed.call_args_list] == ["one", "two"]
