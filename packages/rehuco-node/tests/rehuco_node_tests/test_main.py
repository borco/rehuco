"""Tests for the node's CLI entry point (#506)."""

import logging
import os
import sys
from pathlib import Path

from pytest import CaptureFixture, mark, raises
from pytest_mock import MockerFixture
from rehuco_core import AppFolders, app_folders
from rehuco_node import __main__ as entry
from rehuco_node import __version__
from rehuco_node.listening import DEFAULT_PORT, ListenChoice
from rehuco_node.local_node import LocalNode


def test_version_prints_and_exits(capsys: CaptureFixture[str]) -> None:
    """``--version`` prints the version and returns 0 without running a node.

    **Test steps:**

    * call ``main`` with ``--version``
    * verify the exit code and the printed line
    """
    assert entry.main(["--version"]) == 0
    assert capsys.readouterr().out.strip() == f"version: {__version__}"


def test_folders_follow_the_settings_dir_rule(tmp_path: Path) -> None:
    """No settings dir means the platform's folders; one means that single folder, resolved.

    **Test steps:**

    * ask for the folders with and without a settings dir
    * verify the platform folders and the single folder
    """
    assert entry.folders_for(None) == app_folders()
    assert entry.folders_for(tmp_path) == AppFolders.single(tmp_path.resolve())


def test_main_runs_the_node_with_stdin_watched_when_piped(mocker: MockerFixture, tmp_path: Path) -> None:
    """With stdin not a terminal, main sets up logging, the signal handlers and the stdin watcher, runs the node
    in the settings dir, and closes the log handler after.

    **Test steps:**

    * patch the node loop, the logging setup, the handlers and the watcher; make stdin report not-a-tty
    * call ``main`` with ``--settings-dir``
    * verify every piece was called once and the node ran on the given folder
    """
    handler = mocker.Mock()
    setup = mocker.patch.object(entry, "setup_logging", return_value=handler)
    handlers = mocker.patch.object(entry, "install_signal_handlers")
    watcher = mocker.patch.object(entry, "watch_stdin")
    run = mocker.patch.object(LocalNode, "run")
    mocker.patch.object(sys.stdin, "isatty", return_value=False)

    assert entry.main(["--settings-dir", str(tmp_path)]) == 0

    setup.assert_called_once_with(tmp_path.resolve() / "node")
    handlers.assert_called_once()
    watcher.assert_called_once()
    run.assert_called_once()
    handler.close.assert_called_once()


def test_main_does_not_watch_a_terminal_stdin(mocker: MockerFixture, tmp_path: Path) -> None:
    """Run from a terminal, the node does not read stdin, or it would steal the shell's input.

    **Test steps:**

    * same patches, with stdin reporting a tty
    * verify the watcher was not started
    """
    mocker.patch.object(entry, "setup_logging", return_value=mocker.Mock())
    mocker.patch.object(entry, "install_signal_handlers")
    watcher = mocker.patch.object(entry, "watch_stdin")
    mocker.patch.object(LocalNode, "run")
    mocker.patch.object(sys.stdin, "isatty", return_value=True)

    assert entry.main(["--settings-dir", str(tmp_path)]) == 0

    watcher.assert_not_called()


def test_the_web_server_is_built_from_the_command_line(mocker: MockerFixture, tmp_path: Path) -> None:
    """``--port`` and ``--listen`` reach the web part, with the token taken out of the environment.

    **Test steps:**

    * set the token variable and run with a port and a choice
    * verify the web part's arguments, that the node got it, and that the variable is gone
    """
    mocker.patch.object(entry, "setup_logging", return_value=mocker.Mock())
    mocker.patch.object(entry, "install_signal_handlers")
    mocker.patch.object(entry, "watch_stdin")
    make = mocker.patch.object(entry, "make_web")
    node = mocker.patch.object(entry, "LocalNode")
    mocker.patch.dict(os.environ, {entry.TOKEN_VARIABLE: "secret"})

    assert entry.main(["--settings-dir", str(tmp_path), "--port", "9000", "--listen", "all"]) == 0

    make.assert_called_once_with(AppFolders.single(tmp_path.resolve()), 9000, "all", "secret")
    assert node.call_args.kwargs["web"] is make.return_value
    assert entry.TOKEN_VARIABLE not in os.environ


def test_no_web_builds_no_web_server(mocker: MockerFixture, tmp_path: Path) -> None:
    """``--no-web`` runs the node with no web part.

    **Test steps:**

    * run with ``--no-web``
    """
    mocker.patch.object(entry, "setup_logging", return_value=mocker.Mock())
    mocker.patch.object(entry, "install_signal_handlers")
    mocker.patch.object(entry, "watch_stdin")
    make = mocker.patch.object(entry, "make_web")
    node = mocker.patch.object(entry, "LocalNode")

    assert entry.main(["--settings-dir", str(tmp_path), "--no-web"]) == 0

    make.assert_not_called()
    assert node.call_args.kwargs["web"] is None


def test_a_listen_choice_that_is_none_is_a_usage_error(mocker: MockerFixture, tmp_path: Path) -> None:
    """A bad ``--listen`` exits with the parser's error, closing the log.

    **Test steps:**

    * run with a choice that names nothing
    """
    handler = mocker.Mock()
    mocker.patch.object(entry, "setup_logging", return_value=handler)

    with raises(SystemExit) as exit_info:
        entry.main(["--settings-dir", str(tmp_path), "--listen", "nowhere"])

    assert exit_info.value.code == 2
    handler.close.assert_called_once()


def test_make_web_takes_the_default_port(mocker: MockerFixture, tmp_path: Path) -> None:
    """With no ``--port`` the web part gets the default one.

    **Test steps:**

    * build a web part with no port, the class faked
    """
    web = mocker.patch("rehuco_node.node_web.NodeWeb")

    assert entry.make_web(AppFolders.single(tmp_path), None, "localhost", None) is web.return_value

    web.assert_called_once_with(AppFolders.single(tmp_path), DEFAULT_PORT, ListenChoice(), None)


@mark.parametrize("token", ["secret", None])
def test_only_a_hosted_node_writes_its_records_to_stderr(
    mocker: MockerFixture, tmp_path: Path, token: str | None
) -> None:
    """A node an agent started sends its records back to it; one run by hand does not.

    **Test steps:**

    * run the node with and without the agent's token
    * verify the handler was added only with it, and removed afterwards
    """
    environ = {} if token is None else {entry.TOKEN_VARIABLE: token}
    mocker.patch.dict(os.environ, environ)
    if token is None:
        os.environ.pop(entry.TOKEN_VARIABLE, None)
    mocker.patch.object(entry, "setup_logging", return_value=mocker.Mock())
    mocker.patch.object(entry, "watch_stdin")
    mocker.patch.object(entry, "install_signal_handlers")
    mocker.patch.object(entry, "LocalNode")
    hosted = mocker.patch.object(entry, "host_handler", return_value=logging.NullHandler())
    add = mocker.spy(logging.getLogger(), "addHandler")

    assert entry.main(["--settings-dir", str(tmp_path), "--no-web"]) == 0

    assert hosted.called == (token is not None)
    assert (hosted.return_value in [call.args[0] for call in add.call_args_list]) == (token is not None)
    assert hosted.return_value not in logging.getLogger().handlers
