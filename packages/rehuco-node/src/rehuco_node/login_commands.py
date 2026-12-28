"""The ``rehuco-node`` commands about logins: ``otp`` issues a one-time password, ``sessions`` lists the devices logged
in, ``logout`` ends their sessions (#422, [[discovery-trust-access#user-auth]]).

They work on the node's file of logins, whether the node runs or not, and need nothing of the web server.
"""

import argparse
import io
import sys
from datetime import datetime
from pathlib import Path
from typing import Final

from rehuco_core import AppFolders

from .logins import LoginStore, LoginStoreError

OTP_COMMAND: Final = "otp"
SESSIONS_COMMAND: Final = "sessions"
LOGOUT_COMMAND: Final = "logout"

MINUTES_DIGITS: Final = 9
"""The most digits ``--minutes`` is read from: more than anyone needs, and always a time SQLite can hold."""


def minutes(text: str) -> int:
    """``--minutes`` as a number.

    :param text: the argument.
    :returns: the minutes, at least 1.
    :raises argparse.ArgumentTypeError: when it is no such number.
    """
    if not text.isdecimal() or len(text) > MINUTES_DIGITS or int(text) < 1:
        raise argparse.ArgumentTypeError(f"{text!r} is not a whole number of minutes, 1 or more")
    return int(text)


def add_login_commands(parser: argparse.ArgumentParser) -> None:
    """Add the commands to the node's parser; with none given, ``args.command`` is ``None``.

    :param parser: the parser.
    """
    common = argparse.ArgumentParser(add_help=False)
    # suppressed: an absent flag here must not undo the one given before the command
    common.add_argument(
        "--settings-dir", metavar="DIR", type=Path, default=argparse.SUPPRESS, help="the node's files are in DIR"
    )
    commands = parser.add_subparsers(dest="command", metavar="COMMAND")

    otp = commands.add_parser(OTP_COMMAND, parents=[common], help="print a one-time password for the login page")
    otp.add_argument("--user", metavar="NAME", required=True, help="the user it logs in")
    otp.add_argument("--admin", action="store_true", help="give the device the admin role")
    otp.add_argument("--minutes", metavar="N", type=minutes, required=True, help="how long it is good for")

    commands.add_parser(SESSIONS_COMMAND, parents=[common], help="list the devices logged in")

    logout = commands.add_parser(LOGOUT_COMMAND, parents=[common], help="end devices' sessions")
    which = logout.add_mutually_exclusive_group(required=True)
    which.add_argument("id", metavar="ID", type=int, nargs="?", help="one session, as 'sessions' numbers it")
    which.add_argument("--user", metavar="NAME", help="every session of a user")
    which.add_argument("--all", action="store_true", help="every session")


def print_sessions(store: LoginStore) -> None:
    """Print the devices logged in, one per line.

    :param store: the logins.
    """
    sessions = store.sessions()
    if not sessions:
        print("No device is logged in.")
    for session in sessions:
        since = datetime.fromtimestamp(session.created).strftime("%Y-%m-%d %H:%M")
        print(f"{session.id}  {session.username}{' (admin)' if session.admin else ''}, logged in {since}")


def end_sessions(store: LoginStore, args: argparse.Namespace) -> int:
    """End the sessions the arguments name.

    :param store: the logins.
    :param args: the parsed arguments.
    :returns: how many there were.
    :raises ValueError: when the username can name no user.
    """
    if args.all:
        return store.revoke_all()
    if args.user is not None:
        return store.revoke_user(args.user)
    return int(store.revoke(args.id))


def run_login_command(args: argparse.Namespace, folders: AppFolders) -> int:
    """Run the command the arguments name.

    :param args: the parsed arguments, ``args.command`` one of this module's.
    :param folders: the app folders.
    :returns: the exit code: 1 when the command could not do what it was asked.
    """
    for stream in (sys.stdout, sys.stderr):
        # a piped stream on Windows is the ANSI code page's, which refuses many usernames
        if isinstance(stream, io.TextIOWrapper) and not stream.isatty():
            stream.reconfigure(encoding="utf-8")
    store = LoginStore(folders)
    try:
        if args.command == OTP_COMMAND:
            print(store.issue_typed(args.user, args.minutes, admin=args.admin))
        elif args.command == SESSIONS_COMMAND:
            print_sessions(store)
        else:
            ended = end_sessions(store, args)
            print(f"Sessions ended: {ended}")
            return 0 if ended or args.all else 1
    except (ValueError, LoginStoreError) as error:
        print(f"rehuco-node: {error}", file=sys.stderr)
        return 1
    return 0
