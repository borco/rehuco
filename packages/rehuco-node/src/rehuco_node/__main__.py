"""CLI entry point: ``rehuco-node [--version] [--settings-dir DIR] [--no-web] [--port N] [--listen CHOICE]`` runs
the local node until stopped (#506, #515).

The node serves HTTPS on localhost unless ``--listen`` names more, or ``--no-web`` turns the web server off. The token
that lets its host's requests in comes by the environment (:data:`TOKEN_VARIABLE`), never the command line, which other
processes can read.

``rehuco-node otp``, ``sessions`` and ``logout`` run no node: they issue a one-time password for the web pages, list the
devices logged in and end their sessions (:mod:`~rehuco_node.login_commands`, #422).

Stopped by SIGINT/SIGTERM, or by its stdin reaching EOF when a host that started it with a pipe goes away.
``rehuco-agent --node`` reaches this same :func:`main`, so a packaged agent needs no second executable to host
its node.
"""

import argparse
import logging
import os
import sys
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from rehuco_core import AppFolders, app_folders

from . import __version__
from .host_log import host_handler
from .local_node import LocalNode, WebPart, install_signal_handlers, node_folder, setup_logging, watch_stdin
from .login_commands import add_login_commands, run_login_command

TOKEN_VARIABLE: Final = "REHUCO_NODE_TOKEN"
"""The environment variable the host passes the node's token in."""


def folders_for(settings_dir: Path | None) -> AppFolders:
    """The folders this run uses: one folder when a settings dir is given, else the platform's.

    The same rule the agent applies to its ``--settings-dir`` (#494), so an agent and the node it starts with the
    same flag meet in the same folder.

    :param settings_dir: ``--settings-dir``, or ``None``.
    :returns: the folders.
    """
    return app_folders() if settings_dir is None else AppFolders.single(settings_dir.resolve())


def make_web(folders: AppFolders, port: int | None, listen: str, token: str | None) -> WebPart:
    """The node's web server, ready to be driven; nothing listens until it is.

    Imported here: it brings FastAPI, uvicorn and ``cryptography``, which only a node serving pages needs.

    :param folders: the app folders.
    :param port: ``--port``; the default when ``None``.
    :param listen: ``--listen``.
    :param token: the host's token, or ``None``.
    :returns: the web part.
    :raises ValueError: when ``listen`` is no choice.
    """
    # pylint: disable-next=import-outside-toplevel
    from .listening import DEFAULT_PORT, ListenChoice

    choice = ListenChoice.parse(listen)
    # pylint: disable-next=import-outside-toplevel
    from .node_web import NodeWeb

    return NodeWeb(folders, DEFAULT_PORT if port is None else port, choice, token)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the node until stopped, or the login command named.

    :param argv: the arguments after the program name; the process's own when ``None``.
    :returns: the exit code.
    """
    parser = argparse.ArgumentParser(prog="rehuco-node")
    parser.add_argument("-v", "--version", action="store_true", help="print the node version and exit")
    parser.add_argument(
        "--settings-dir",
        metavar="DIR",
        type=Path,
        help="keep this run's files in DIR, as the agent started with the same flag does",
    )
    parser.add_argument("--no-web", action="store_true", help="serve no web pages: open no port")
    parser.add_argument("--port", metavar="N", type=int, help="the port to serve HTTPS on")
    parser.add_argument(
        "--listen",
        metavar="CHOICE",
        default="localhost",
        help="localhost (the default), all, network:192.168.1.0/24, or typed:ADDRESS,SUBNET,...",
    )
    add_login_commands(parser)
    args = parser.parse_args(sys.argv[1:] if argv is None else list(argv))
    if args.version:
        print(f"version: {__version__}")
        return 0

    folders = folders_for(args.settings_dir)
    if args.command is not None:
        return run_login_command(args, folders)
    # taken out of the environment at once, so nothing this process starts inherits it
    token = os.environ.pop(TOKEN_VARIABLE, None)
    handler = setup_logging(node_folder(folders))
    # a token says an agent started this node and reads its stderr, so the records reach the agent's log too
    hosted = None if token is None or sys.stderr is None else host_handler(sys.stderr)
    if hosted is not None:
        logging.getLogger().addHandler(hosted)
    try:
        web = None if args.no_web else make_web(folders, args.port, args.listen, token)
    except ValueError as error:
        handler.close()
        parser.error(f"--listen: {error}")
    stop = threading.Event()
    install_signal_handlers(stop)
    if not sys.stdin.isatty():
        watch_stdin(stop)
    try:
        LocalNode(folders, web=web).run(stop)
    finally:
        if hosted is not None:
            logging.getLogger().removeHandler(hosted)
        handler.close()
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
