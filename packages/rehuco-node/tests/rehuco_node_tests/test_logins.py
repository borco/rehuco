"""Tests for the one-time passwords and device sessions (#422). The store is a real SQLite file in ``tmp_path``: what is
tested is what SQLite does with it."""

import re
import sqlite3
import threading
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

from pytest import fixture, mark, raises
from pytest_mock import MockerFixture
from rehuco_core import AppFolders
from rehuco_core.agent_settings_file import AGENT_SETTINGS_FILE_NAME, AgentSettingsFile
from rehuco_node.logins import (
    DAY_SECONDS,
    DEFAULT_REAUTHENTICATE_DAYS,
    TYPED_ALPHABET,
    LoginStore,
    LoginStoreError,
    PasswordState,
    login_username,
    reauthenticate_days,
)

START = 1_800_000_000.0


class Clock:  # pylint: disable=too-few-public-methods
    """A clock the test moves."""

    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> float:
        """The time."""
        return self.now


@fixture
def clock() -> Clock:
    """The store's clock."""
    return Clock()


@fixture
def store(tmp_path: Path, clock: Clock) -> LoginStore:
    """A store in an empty folder."""
    return LoginStore(AppFolders.single(tmp_path), clock)


def set_days(folder: Path, days: str) -> None:
    """Write the agent's settings file with a session length.

    :param folder: the app folder.
    :param days: the value.
    """
    (folder / AGENT_SETTINGS_FILE_NAME).write_text(f"[node]\nreauthenticate_days={days}\n", encoding="utf-8")


def logged_in(store: LoginStore, username: str = "ioan", *, admin: bool = False) -> str:
    """Log a device in.

    :param store: the store.
    :param username: the user.
    :param admin: whether as an admin.
    :returns: its token.
    """
    redeemed = store.redeem(store.issue_typed(username, 1, admin=admin))
    assert redeemed is not None
    return redeemed[1]


# region passwords


def test_a_links_password_logs_in_once_as_a_plain_user(store: LoginStore) -> None:
    """The first exchange gives a session for the user the password was issued for; the second gives nothing.

    **Test steps:**

    * issue a link's password for a name with loose white space, and redeem it twice
    * verify the session, its token, and the password's state before and after
    """
    password_id, code = store.issue_link("  Ioan  Călin ", 60)
    assert store.password_state(password_id) == PasswordState.PENDING

    redeemed = store.redeem(code)

    assert redeemed is not None
    session, token = redeemed
    assert (session.username, session.admin, session.created) == ("Ioan Călin", False, START)
    assert store.session(token) == session
    assert store.password_state(password_id) == PasswordState.USED
    assert store.redeem(code) is None


@mark.parametrize("respell", [str, str.lower, lambda code: code.replace("-", "")])
def test_a_links_password_can_be_typed_too(store: LoginStore, respell: Callable[[str], str]) -> None:
    """What the link carries is short enough to read off the popup and type, and is spent either way.

    **Test steps:**

    * issue a link's password, and verify its shape
    * redeem it respelled, then as the link has it
    """
    code = store.issue_link("ioan", 600)[1]
    assert re.fullmatch(rf"[{TYPED_ALPHABET}]{{4}}-[{TYPED_ALPHABET}]{{4}}", code)

    assert store.redeem(respell(code)) is not None
    assert store.redeem(code) is None


def test_only_one_of_many_devices_gets_the_session(tmp_path: Path) -> None:
    """Devices opening one link at the same moment, through stores of their own, get one session between them.

    **Test steps:**

    * redeem one password from eight threads released together
    * verify exactly one session was given and kept
    """
    folders = AppFolders.single(tmp_path)
    code = LoginStore(folders).issue_link("ioan", 0)[1]
    barrier = threading.Barrier(8)
    results: list[object] = []

    def redeem() -> None:
        """Redeem once every thread is ready."""
        barrier.wait(10)
        results.append(LoginStore(folders).redeem(code))

    threads = [threading.Thread(target=redeem) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)

    assert len(results) == 8
    assert len([result for result in results if result is not None]) == 1
    assert len(LoginStore(folders).sessions()) == 1


def test_a_password_ends_with_its_time(store: LoginStore, clock: Clock) -> None:
    """A password is good until its time and not at it; one with no time stays good.

    **Test steps:**

    * issue one for 60 s and one with no end, and move the clock 60 s, then a year
    """
    short_id, short = store.issue_link("ioan", 60)
    endless_id, endless = store.issue_link("ioan", 0)

    clock.now += 59
    assert store.password_state(short_id) == PasswordState.PENDING
    clock.now += 1
    assert store.password_state(short_id) == PasswordState.EXPIRED
    assert store.withdraw(short_id) == PasswordState.EXPIRED
    assert store.redeem(short) is None

    clock.now += 365 * DAY_SECONDS
    assert store.password_state(endless_id) == PasswordState.PENDING
    assert store.redeem(endless) is not None


def test_a_withdrawn_password_is_refused(store: LoginStore) -> None:
    """Withdrawing ends a pending password, leaves a used one used, and knows an unknown one.

    **Test steps:**

    * withdraw a pending password and redeem it
    * withdraw a used one, and one that never was
    """
    password_id, code = store.issue_link("ioan", 0)
    assert store.withdraw(password_id) == PasswordState.WITHDRAWN
    assert store.redeem(code) is None

    used_id, used = store.issue_link("ioan", 0)
    store.redeem(used)
    assert store.withdraw(used_id) == PasswordState.USED
    assert store.withdraw(999) is None
    assert store.password_state(999) is None


def test_withdrawing_the_links_leaves_the_typed_passwords(store: LoginStore) -> None:
    """The node's end takes the links nobody used, not a used one's state or a typed password.

    **Test steps:**

    * issue a used link, a pending one and a typed password; withdraw the links
    """
    used_id, used = store.issue_link("ioan", 0)
    store.redeem(used)
    pending_id, pending = store.issue_link("ioan", 0)
    typed = store.issue_typed("ioan", 5)

    store.withdraw_links()

    assert store.password_state(used_id) == PasswordState.USED
    assert store.password_state(pending_id) == PasswordState.WITHDRAWN
    assert store.redeem(pending) is None
    assert store.redeem(typed) is not None


@mark.parametrize("typed", ["01AB-CD23", "01abcd23", " oiAB cd23 ", "OLAB-CD23"])
def test_a_typed_password_forgives_how_it_is_typed(store: LoginStore, mocker: MockerFixture, typed: str) -> None:
    """Case, separators and look-alike characters do not matter.

    **Test steps:**

    * issue a known password, redeem it as spelled in the parameter
    """
    mocker.patch("rehuco_node.logins.secrets.choice", side_effect="01ABCD23")

    assert store.issue_typed("ioan", 1) == "01AB-CD23"
    assert store.redeem(typed) is not None


def test_what_long_ended_is_forgotten(store: LoginStore, clock: Clock) -> None:
    """Issuing drops passwords a day past use or time and sessions no setting would allow; an endless one stays.

    **Test steps:**

    * issue a used, an expired and an endless password; move 31 days; issue another
    """
    used_id, used = store.issue_link("ioan", 60)
    store.redeem(used)
    expired_id, _ = store.issue_link("ioan", 60)
    endless_id, _ = store.issue_link("ioan", 0)
    clock.now += 31 * DAY_SECONDS

    store.issue_link("ioan", 60)

    assert store.password_state(used_id) is None
    assert store.password_state(expired_id) is None
    assert store.password_state(endless_id) == PasswordState.PENDING
    with closing(sqlite3.connect(store.path)) as connection:
        assert connection.execute("SELECT count(*) FROM sessions").fetchone() == (0,)


@mark.parametrize("seconds", [-1, 601])
def test_a_link_lasting_too_long_is_refused(store: LoginStore, seconds: int) -> None:
    """A link lasts 0 to 600 seconds, and a typed password at least a minute.

    **Test steps:**

    * issue with the parameter's lifetime, and a typed password with none
    """
    with raises(ValueError):
        store.issue_link("ioan", seconds)
    with raises(ValueError):
        store.issue_typed("ioan", 0)


@mark.parametrize("name", ["", "  ", "???", "public", " Public "])
def test_a_name_that_can_be_no_user_is_refused(store: LoginStore, name: str) -> None:
    """No password is issued for a name that files nowhere, or as the scope shared by everyone.

    **Test steps:**

    * issue for the name
    """
    with raises(ValueError):
        store.issue_link(name, 60)
    with raises(ValueError):
        login_username(name)


def test_nothing_on_disk_logs_in(store: LoginStore) -> None:
    """The file holds neither a password nor a session's token.

    **Test steps:**

    * issue both kinds, log a device in, and look for each secret in the file's bytes
    """
    link = store.issue_link("ioan", 0)[1]
    typed = store.issue_typed("ioan", 1)
    token = logged_in(store)

    data = store.path.read_bytes()

    for secret in (link, link.replace("-", ""), typed, typed.replace("-", ""), token):
        assert secret.encode() not in data


# endregion

# region sessions


def test_a_session_ends_by_the_setting_as_it_is_now(store: LoginStore, clock: Clock, tmp_path: Path) -> None:
    """A session's age is checked against the current setting, whatever it was at login.

    **Test steps:**

    * log in, move 10 days: good under the default 15
    * lower the setting to 9, then raise it to 11
    """
    token = logged_in(store)
    clock.now += 10 * DAY_SECONDS
    assert store.session(token) is not None

    set_days(tmp_path, "9")
    assert store.session(token) is None
    assert store.sessions() == ()

    set_days(tmp_path, "11")
    assert store.session(token) is not None


def test_the_setting_is_read_once_per_change_of_its_file(
    store: LoginStore, tmp_path: Path, mocker: MockerFixture
) -> None:
    """Checking sessions reads the agent's settings only when the file changed, and never stamps the logins' file; a
    read that failed is tried again.

    **Test steps:**

    * log in and check the session three times, counting the reads
    * change the file, with its first read failing, and check twice more
    """
    token = logged_in(store)
    set_days(tmp_path, "9")
    stamp = store.path.stat().st_mtime_ns
    read = mocker.spy(AgentSettingsFile, "read")

    for _ in range(3):
        assert store.session(token) is not None
    assert read.call_count == 1
    assert store.path.stat().st_mtime_ns == stamp

    set_days(tmp_path, "11")
    read.side_effect = [PermissionError("locked"), mocker.DEFAULT]
    store.session(token)
    store.session(token)
    store.session(token)
    assert read.call_count == 3


@mark.parametrize(
    ("value", "days"), [("1", 1), ("30", 30), ("0", 1), ("31", 30), ("x", 15), ("-3", 15), ("9" * 9, 15), ("", 15)]
)
def test_the_setting_is_held_to_its_limits(tmp_path: Path, value: str, days: int) -> None:
    """A value outside 1 to 30 is brought inside; one that is no number reads as the default.

    **Test steps:**

    * write the value and read the days
    """
    set_days(tmp_path, value)

    assert reauthenticate_days(AppFolders.single(tmp_path)) == days


def test_a_setting_that_cannot_be_read_is_the_default(tmp_path: Path, mocker: MockerFixture) -> None:
    """A settings file that will not open does not end the logins.

    **Test steps:**

    * make the read fail and ask for the days
    """
    mocker.patch.object(AgentSettingsFile, "read", side_effect=PermissionError("locked"))

    assert reauthenticate_days(AppFolders.single(tmp_path)) == DEFAULT_REAUTHENTICATE_DAYS


def test_sessions_are_listed_and_ended(store: LoginStore) -> None:
    """A session is ended by its id, by its user however spelled, or with all the others, and refused at once.

    **Test steps:**

    * log in four devices, one of them an admin's
    * end one by id, twice; one user's; then all
    """
    first = logged_in(store, "ioan")
    logged_in(store, "Ioan")
    logged_in(store, "Søren")
    logged_in(store, "ana", admin=True)
    listed = store.sessions()
    assert [(session.username, session.admin) for session in listed] == [
        ("ioan", False),
        ("Ioan", False),
        ("Søren", False),
        ("ana", True),
    ]

    assert store.revoke(listed[0].id)
    assert not store.revoke(listed[0].id)
    assert store.session(first) is None
    assert store.revoke_user("IOAN") == 1
    assert store.revoke_user("ioan") == 0
    with raises(ValueError):
        store.revoke_user("???")
    assert store.revoke_all() == 2
    assert store.sessions() == ()


# endregion

# region the file


def test_a_file_that_is_no_database_is_said(store: LoginStore) -> None:
    """A damaged file is one kind of error, whatever SQLite calls it.

    **Test steps:**

    * write garbage in its place and ask for the sessions
    """
    store.path.parent.mkdir()
    store.path.write_bytes(b"not a database, " * 100)

    with raises(LoginStoreError):
        store.sessions()


def test_a_newer_file_is_left_alone(store: LoginStore) -> None:
    """A file from a newer build is refused, not written over.

    **Test steps:**

    * raise the file's version and issue a password
    """
    store.sessions()
    with closing(sqlite3.connect(store.path)) as connection:
        connection.execute("PRAGMA user_version = 2")

    with raises(LoginStoreError, match="newer"):
        store.issue_link("ioan", 0)


def test_an_id_no_file_can_hold_is_said(store: LoginStore) -> None:
    """An id past SQLite's integers ends as the store's own error, and the write is undone.

    **Test steps:**

    * end a session by such an id, then use the store
    """
    with raises(LoginStoreError):
        store.revoke(2**70)

    assert store.sessions() == ()


# endregion
