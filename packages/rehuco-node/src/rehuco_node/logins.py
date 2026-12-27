"""Who may use the web pages: one-time passwords, and the device sessions they are exchanged for (#422,
[[discovery-trust-access#user-auth]]).

One SQLite file in the node's folder, shared by the running node and the ``rehuco-node`` commands, so a password the
command issues is good at once and a session it ends is refused at the device's next request. Passwords and session
tokens are kept as hashes only.
"""

import hashlib
import logging
import secrets
import sqlite3
import time
from collections.abc import Callable, Generator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

from rehuco_core import PUBLIC_USERNAME, AppFolders, usable_username, user_slug
from rehuco_core.agent_settings_file import AGENT_SETTINGS_FILE_NAME, AgentSettingsFile

from .local_node import node_folder

LOG: Final = logging.getLogger(__name__)

LOGINS_FILE_NAME: Final = "logins.db"
"""The passwords and sessions, in the node's folder."""

REAUTHENTICATE_DAYS_KEY: Final = "node/reauthenticate_days"
"""Where the agent's settings file says how many days a device's session lasts."""

DEFAULT_REAUTHENTICATE_DAYS: Final = 15
FIRST_REAUTHENTICATE_DAYS: Final = 1
LAST_REAUTHENTICATE_DAYS: Final = 30

LAST_LINK_SECONDS: Final = 600
"""The longest a login link's password lasts, other than for good."""

TYPED_ALPHABET: Final = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
"""What a typed password is made of: Crockford's base 32, with no I, L, O or U."""

TYPED_GROUP: Final = 4
"""A typed password is two groups of this many characters."""

TYPED_MISREADINGS: Final = str.maketrans({"O": "0", "I": "1", "L": "1", "-": None, " ": None})
"""What is typed for a character that only looks alike, and what only separates."""

DAY_SECONDS: Final = 86400
BUSY_SECONDS: Final = 5.0
"""How long another process's write is waited for."""

SCHEMA_VERSION: Final = 1

SCHEMA: Final = (
    """CREATE TABLE IF NOT EXISTS passwords (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        hash TEXT NOT NULL UNIQUE,
        username TEXT NOT NULL,
        admin INTEGER NOT NULL,
        link INTEGER NOT NULL,
        state TEXT NOT NULL,
        issued REAL NOT NULL,
        expires REAL
    )""",
    """CREATE TABLE IF NOT EXISTS sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        hash TEXT NOT NULL UNIQUE,
        username TEXT NOT NULL,
        admin INTEGER NOT NULL,
        created REAL NOT NULL
    )""",
    f"PRAGMA user_version = {SCHEMA_VERSION}",
)


class LoginStoreError(Exception):
    """The file of passwords and sessions could not be read or written."""


class PasswordState(StrEnum):
    """What became of a one-time password. A pending one past its time reads as expired; the file is not changed."""

    PENDING = "pending"
    USED = "used"
    EXPIRED = "expired"
    WITHDRAWN = "withdrawn"


@dataclass(frozen=True)
class DeviceSession:
    """One logged-in device.

    :param id: what a command names it by.
    :param username: the user its password was issued for.
    :param admin: whether that password gave the admin role.
    :param created: when it logged in, in seconds since the epoch.
    """

    id: int
    username: str
    admin: bool
    created: float


def hashed(secret: str) -> str:
    """What is kept of a password or a session token.

    :param secret: the password or token.
    """
    return hashlib.sha256(secret.encode("utf-8", errors="replace")).hexdigest()


def typed_form(code: str) -> str:
    """A typed password without what a person may write differently: case, separators, look-alike characters.

    :param code: what was typed.
    """
    return code.upper().translate(TYPED_MISREADINGS)


def new_code() -> str:
    """A new password, short enough to type, in its :func:`typed_form`."""
    return "".join(secrets.choice(TYPED_ALPHABET) for _ in range(2 * TYPED_GROUP))


def shown_code(code: str) -> str:
    """A password as a person reads it, ``K7QF-3M9T``.

    :param code: what :func:`new_code` made.
    """
    return f"{code[:TYPED_GROUP]}-{code[TYPED_GROUP:]}"


def login_username(name: str) -> str:
    """The username a password may be issued for.

    :param name: the name asked for.
    :returns: it, its white space cleaned.
    :raises ValueError: when it can name no file, or files as the reserved ``public`` scope.
    """
    username = usable_username(name)
    if not username:
        raise ValueError(f"{name!r} cannot be a username: it needs a letter or a digit")
    if user_slug(username) == PUBLIC_USERNAME:
        raise ValueError(f"{name!r} is reserved for what is shared with everyone")
    return username


def reauthenticate_days(folders: AppFolders) -> int:
    """How many days a device's session lasts, as the agent's settings say now.

    :param folders: the app folders the agent and the node share.
    :returns: the days, within the setting's limits; the default when it is not set or cannot be read.
    """
    return SessionLength(folders).days()


class SessionLength:  # pylint: disable=too-few-public-methods
    """How many days a device's session lasts, read again only when the agent's settings file changed: every request
    of a device asks.

    :param folders: the app folders the agent and the node share.
    """

    def __init__(self, folders: AppFolders) -> None:
        self.__path: Final = folders.settings / AGENT_SETTINGS_FILE_NAME
        # the file's stamp when it was read, and the days read; replaced whole, so any thread may read it
        self.__read: tuple[tuple[int, int] | None, int] | None = None

    def days(self) -> int:
        """The days, as the agent's settings say now.

        :returns: the days, within the setting's limits; the default when it is not set or cannot be read.
        """
        try:
            found = self.__path.stat()
            stamp = (found.st_mtime_ns, found.st_size)
        except OSError:
            stamp = None
        read = self.__read
        if read is not None and read[0] == stamp:
            return read[1]
        try:
            text = AgentSettingsFile.read(self.__path).string(REAUTHENTICATE_DAYS_KEY)
        except OSError:
            # not remembered: the next request reads again
            LOG.warning("could not read how long a session lasts", exc_info=True)
            return DEFAULT_REAUTHENTICATE_DAYS
        days = DEFAULT_REAUTHENTICATE_DAYS
        if text.isdecimal() and len(text) <= 4:
            days = min(max(int(text), FIRST_REAUTHENTICATE_DAYS), LAST_REAUTHENTICATE_DAYS)
        self.__read = (stamp, days)
        return days


class LoginStore:
    """The passwords issued and the devices logged in. Safe to call from any thread and from several processes.

    Every method that touches the file raises :class:`LoginStoreError` when it cannot.

    :param folders: the app folders the agent and the node share.
    :param clock: the current time, in seconds since the epoch.
    """

    def __init__(self, folders: AppFolders, clock: Callable[[], float] = time.time) -> None:
        self.__length: Final = SessionLength(folders)
        self.__path: Final = node_folder(folders) / LOGINS_FILE_NAME
        self.__clock: Final = clock

    @property
    def path(self) -> Path:
        """The file."""
        return self.__path

    def issue_link(self, username: str, lifetime_seconds: int) -> tuple[int, str]:
        """Issue the password of a login link, never an admin's; :meth:`withdraw_links` ends it with the node.

        It is as short as a typed one: the popup showing the link shows it too, for a device that opened the login page.

        :param username: the user.
        :param lifetime_seconds: how long it is good for, at most :data:`LAST_LINK_SECONDS`; 0 for until it is used or
            withdrawn.
        :returns: its id and the password.
        :raises ValueError: when the username or the lifetime is refused.
        """
        if not 0 <= lifetime_seconds <= LAST_LINK_SECONDS:
            raise ValueError(f"a login link lasts 0 to {LAST_LINK_SECONDS} seconds")
        code = new_code()
        password_id = self.__issue(code, username, admin=False, link=True, lifetime=lifetime_seconds or None)
        return password_id, shown_code(code)

    def issue_typed(self, username: str, minutes: int, *, admin: bool = False) -> str:
        """Issue a password short enough to type.

        :param username: the user.
        :param minutes: how long it is good for, at least 1.
        :param admin: whether the session it gives has the admin role.
        :returns: the password.
        :raises ValueError: when the username or the time is refused.
        """
        if minutes < 1:
            raise ValueError("a password lasts at least 1 minute")
        code = new_code()
        self.__issue(code, username, admin=admin, link=False, lifetime=minutes * 60)
        return shown_code(code)

    def password_state(self, password_id: int) -> PasswordState | None:
        """What became of a password.

        :param password_id: its id.
        :returns: the state; ``None`` when there is no such password.
        """
        with self.__open() as connection:
            return self.__state(connection, password_id)

    def withdraw(self, password_id: int) -> PasswordState | None:
        """Make a password good for nothing, unless it was already used or has expired.

        :param password_id: its id.
        :returns: its state now; ``None`` when there is no such password.
        """
        with self.__write() as connection:
            if self.__state(connection, password_id) == PasswordState.PENDING:
                connection.execute(
                    "UPDATE passwords SET state = ? WHERE id = ?", (PasswordState.WITHDRAWN, password_id)
                )
            return self.__state(connection, password_id)

    def withdraw_links(self) -> None:
        """Withdraw every login link's password not yet used: the popup showing it went with the node's run."""
        with self.__write() as connection:
            connection.execute(
                "UPDATE passwords SET state = ? WHERE link AND state = ?",
                (PasswordState.WITHDRAWN, PasswordState.PENDING),
            )

    def redeem(self, code: str) -> tuple[DeviceSession, str] | None:
        """Exchange a password, once, for a session.

        :param code: the password, as in the link or as typed.
        :returns: the session and its token, kept nowhere else; ``None`` when the password is not good.
        """
        now = self.__clock()
        with self.__write() as connection:
            row = connection.execute(
                "UPDATE passwords SET state = ? WHERE hash IN (?, ?) AND state = ? AND (expires IS NULL OR expires > ?)"
                " RETURNING username, admin",
                (PasswordState.USED, hashed(code), hashed(typed_form(code)), PasswordState.PENDING, now),
            ).fetchone()
            if row is None:
                return None
            username, admin = row
            token = secrets.token_urlsafe(32)
            session_id = connection.execute(
                "INSERT INTO sessions (hash, username, admin, created) VALUES (?, ?, ?, ?) RETURNING id",
                (hashed(token), username, admin, now),
            ).fetchone()[0]
        return DeviceSession(session_id, username, bool(admin), now), token

    def session(self, token: str) -> DeviceSession | None:
        """The session a device's token stands for.

        :param token: the token.
        :returns: the session; ``None`` when there is none, or it is older than the setting now allows.
        """
        with self.__open() as connection:
            row = connection.execute(
                "SELECT id, username, admin, created FROM sessions WHERE hash = ? AND created > ?",
                (hashed(token), self.__oldest()),
            ).fetchone()
        return None if row is None else self.__session(row)

    def sessions(self) -> tuple[DeviceSession, ...]:
        """The devices logged in now, the first to log in first."""
        with self.__open() as connection:
            rows = connection.execute(
                "SELECT id, username, admin, created FROM sessions WHERE created > ? ORDER BY id", (self.__oldest(),)
            ).fetchall()
        return tuple(self.__session(row) for row in rows)

    def revoke(self, session_id: int) -> bool:
        """End one session.

        :param session_id: its id.
        :returns: whether there was one.
        """
        with self.__write() as connection:
            return connection.execute("DELETE FROM sessions WHERE id = ?", (session_id,)).rowcount > 0

    def revoke_user(self, username: str) -> int:
        """End every session of a user, however the name is spelled: spellings that fold alike share their files.

        :param username: the user.
        :returns: how many there were.
        :raises ValueError: when the name can name no user.
        """
        slug = user_slug(username)
        with self.__write() as connection:
            rows = connection.execute("SELECT id, username FROM sessions").fetchall()
            ended = [(session_id,) for session_id, name in rows if user_slug(name) == slug]
            connection.executemany("DELETE FROM sessions WHERE id = ?", ended)
        return len(ended)

    def revoke_all(self) -> int:
        """End every session.

        :returns: how many there were.
        """
        with self.__write() as connection:
            return connection.execute("DELETE FROM sessions").rowcount

    def __oldest(self) -> float:
        """When the oldest session still good logged in; one from that very moment has ended."""
        return self.__clock() - self.__length.days() * DAY_SECONDS

    def __issue(self, code: str, username: str, *, admin: bool, link: bool, lifetime: int | None) -> int:
        """Keep a new password, and forget the ones long spent and the sessions no setting would allow.

        :param code: the password.
        :param username: the user.
        :param admin: whether it gives the admin role.
        :param link: whether it is a login link's.
        :param lifetime: how many seconds it is good for; ``None`` for no end.
        :returns: its id.
        :raises ValueError: when the username is refused.
        """
        username = login_username(username)
        now = self.__clock()
        with self.__write() as connection:
            connection.execute(
                "DELETE FROM passwords WHERE issued < ? AND (state != ? OR expires < ?)",
                (now - DAY_SECONDS, PasswordState.PENDING, now),
            )
            connection.execute(
                "DELETE FROM sessions WHERE created < ?", (now - LAST_REAUTHENTICATE_DAYS * DAY_SECONDS,)
            )
            return connection.execute(
                "INSERT INTO passwords (hash, username, admin, link, state, issued, expires)"
                " VALUES (?, ?, ?, ?, ?, ?, ?) RETURNING id",
                (
                    hashed(code),
                    username,
                    admin,
                    link,
                    PasswordState.PENDING,
                    now,
                    None if lifetime is None else now + lifetime,
                ),
            ).fetchone()[0]

    def __state(self, connection: sqlite3.Connection, password_id: int) -> PasswordState | None:
        """What became of a password, read on an open connection.

        :param connection: the connection.
        :param password_id: its id.
        """
        row = connection.execute("SELECT state, expires FROM passwords WHERE id = ?", (password_id,)).fetchone()
        if row is None:
            return None
        state, expires = PasswordState(row[0]), row[1]
        if state == PasswordState.PENDING and expires is not None and expires <= self.__clock():
            return PasswordState.EXPIRED
        return state

    @staticmethod
    def __session(row: tuple[int, str, int, float]) -> DeviceSession:
        """A session as read.

        :param row: its id, username, admin flag and login time.
        """
        return DeviceSession(row[0], row[1], bool(row[2]), row[3])

    @contextmanager
    def __open(self) -> Generator[sqlite3.Connection]:
        """A connection for one call, the file made when there is none.

        :raises LoginStoreError: when anything about the file fails, inside the block too.
        """
        try:
            if not self.__path.exists():
                self.__path.parent.mkdir(parents=True, exist_ok=True)
                # made owner-only before anything is in it; only when missing, or every read would stamp the file
                self.__path.touch(mode=0o600, exist_ok=True)
            with closing(sqlite3.connect(self.__path, autocommit=True, timeout=BUSY_SECONDS)) as connection:
                version = connection.execute("PRAGMA user_version").fetchone()[0]
                if version > SCHEMA_VERSION:
                    raise LoginStoreError(f"{self.__path} was written by a newer rehuco-node")
                if version < SCHEMA_VERSION:
                    with self.__transaction(connection):
                        for statement in SCHEMA:
                            connection.execute(statement)
                yield connection
        except (OSError, OverflowError, sqlite3.Error) as error:
            # OverflowError: an id past what SQLite holds
            raise LoginStoreError(f"{self.__path}: {error}") from error

    @contextmanager
    def __write(self) -> Generator[sqlite3.Connection]:
        """A connection inside one write transaction, which no other process's write can come between."""
        with self.__open() as connection, self.__transaction(connection):
            yield connection

    @staticmethod
    @contextmanager
    def __transaction(connection: sqlite3.Connection) -> Generator[None]:
        """Take the write lock up front; commit on a clean exit, roll back on any other.

        :param connection: the connection.
        """
        connection.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            connection.execute("ROLLBACK")
            raise
        connection.execute("COMMIT")
