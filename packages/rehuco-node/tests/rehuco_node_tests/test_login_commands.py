"""Tests for ``rehuco-node otp``, ``sessions`` and ``logout`` (#422)."""

import io
import re
import sys
from pathlib import Path

from pytest import CaptureFixture, MonkeyPatch, fixture, mark, raises
from pytest_mock import MockerFixture
from rehuco_core import AppFolders
from rehuco_node import __main__ as entry
from rehuco_node.logins import LoginStore


@fixture
def node(mocker: MockerFixture) -> object:
    """The node's class, faked, so a command that ran one would show."""
    return mocker.patch.object(entry, "LocalNode")


@fixture
def store(tmp_path: Path) -> LoginStore:
    """The logins the commands work on when given ``--settings-dir tmp_path``."""
    return LoginStore(AppFolders.single(tmp_path.resolve()))


def test_otp_prints_a_password_that_logs_in(
    tmp_path: Path, store: LoginStore, node, capsys: CaptureFixture[str]
) -> None:
    """The printed password gives a session for the user, an admin's only when asked; no node runs.

    **Test steps:**

    * run ``otp`` for a user, then for an admin, the settings folder on either side of the command
    * redeem what each printed
    """
    folder = ["--settings-dir", str(tmp_path)]

    assert entry.main([*folder, "otp", "--user", "Иван", "--minutes", "5"]) == 0
    plain = capsys.readouterr().out.strip()
    assert entry.main(["otp", *folder, "--user", "ana", "--admin", "--minutes", "5"]) == 0
    admin = capsys.readouterr().out.strip()

    assert re.fullmatch(r"[0-9A-Z]{4}-[0-9A-Z]{4}", plain)
    first, second = store.redeem(plain), store.redeem(admin)
    assert first is not None and second is not None
    assert (first[0].username, first[0].admin) == ("Иван", False)
    assert (second[0].username, second[0].admin) == ("ana", True)
    node.assert_not_called()


@mark.parametrize("minutes", ["0", "-1", "x", "1.5", "9" * 400])
def test_otp_needs_a_number_of_minutes(tmp_path: Path, minutes: str) -> None:
    """Anything but a whole number from 1 is a usage error.

    **Test steps:**

    * run ``otp`` with the parameter
    """
    with raises(SystemExit) as exit_info:
        entry.main(["--settings-dir", str(tmp_path), "otp", "--user", "ioan", "--minutes", minutes])

    assert exit_info.value.code == 2


def test_otp_says_why_a_name_is_refused(tmp_path: Path, capsys: CaptureFixture[str]) -> None:
    """A name that can be no user's fails with the reason.

    **Test steps:**

    * run ``otp`` for ``public``
    """
    assert entry.main(["--settings-dir", str(tmp_path), "otp", "--user", "public", "--minutes", "1"]) == 1

    assert "reserved" in capsys.readouterr().err


def test_sessions_and_logout(tmp_path: Path, store: LoginStore, capsys: CaptureFixture[str]) -> None:
    """The devices are listed by number, and ended by number, by user or all together.

    **Test steps:**

    * list with none logged in, then with three
    * end one by id, again, one user's, and all, twice
    """
    folder = ["--settings-dir", str(tmp_path)]
    assert entry.main([*folder, "sessions"]) == 0
    assert capsys.readouterr().out == "No device is logged in.\n"

    for name, admin in (("ioan", False), ("ana", True), ("maria", False)):
        store.redeem(store.issue_typed(name, 1, admin=admin))
    first = store.sessions()[0]
    assert entry.main([*folder, "sessions"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith(f"{first.id}  ioan, logged in 20")
    assert "ana (admin), logged in" in lines[1]

    assert entry.main([*folder, "logout", str(first.id)]) == 0
    assert entry.main([*folder, "logout", str(first.id)]) == 1
    assert entry.main([*folder, "logout", "--user", "Ana"]) == 0
    assert [session.username for session in store.sessions()] == ["maria"]
    assert entry.main([*folder, "logout", "--all"]) == 0
    assert entry.main([*folder, "logout", "--all"]) == 0
    assert store.sessions() == ()


def test_a_piped_list_holds_any_name(tmp_path: Path, store: LoginStore, monkeypatch: MonkeyPatch) -> None:
    """A name the code page of a Windows pipe lacks is written as UTF-8.

    **Test steps:**

    * log a device in as a Cyrillic name, and list to a cp1252 pipe
    """
    store.redeem(store.issue_typed("Иван", 1))
    piped = io.BytesIO()
    stream = io.TextIOWrapper(piped, encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", stream)
    monkeypatch.setattr(sys, "stderr", io.StringIO())

    assert entry.main(["--settings-dir", str(tmp_path), "sessions"]) == 0

    stream.flush()
    assert "Иван" in piped.getvalue().decode()


def test_logout_needs_to_know_whom(tmp_path: Path) -> None:
    """``logout`` alone ends nothing.

    **Test steps:**

    * run it with no argument
    """
    with raises(SystemExit) as exit_info:
        entry.main(["--settings-dir", str(tmp_path), "logout"])

    assert exit_info.value.code == 2


def test_logins_that_cannot_be_read_are_said(tmp_path: Path, store: LoginStore, capsys: CaptureFixture[str]) -> None:
    """A damaged file is a message and an exit code, not a traceback.

    **Test steps:**

    * write garbage over the file and list the sessions
    """
    store.path.parent.mkdir()
    store.path.write_bytes(b"not a database, " * 100)

    assert entry.main(["--settings-dir", str(tmp_path), "sessions"]) == 1

    assert "logins.db" in capsys.readouterr().err
