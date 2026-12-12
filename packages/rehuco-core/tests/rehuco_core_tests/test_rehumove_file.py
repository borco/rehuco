"""Tests for the ``.rehumove`` file (#744): its names, its text, and who reads as holding a place."""

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from pytest import fixture, mark, param, raises
from pytest_mock import MockerFixture
from rehuco_core import REHUMOVE_SUFFIX, RehumoveFileError, RehumoveHolder, is_rehumove_name, read_rehumove
from rehuco_core.rehumove_file import CREATE_FLAGS, create_rehumove, rehumove_owner, rehumove_path

MODULE: Final = "rehuco_core.rehumove_file"

PATH: Final = Path("/fake/b/Smith/Intro") / REHUMOVE_SUFFIX
"""Where the ``.rehumove`` under test sits."""

DESCRIPTOR: Final = 7
"""What the mocked ``os.open`` hands back."""

HOLDER: Final = RehumoveHolder(
    "abc123",
    "record-id",
    "00000000-0000-0000-0000-000000000001",
    "Old/Intro/info.rehu",
    "ryzen",
    "borco",
    datetime(2026, 12, 12, 10, 41, 7, 250000, tzinfo=UTC),
    "Intro_abc123",
)
"""Who holds a place: a move of a record under a root."""


def holder_data(**changes: Any) -> str:
    """A ``.rehumove``'s text as :data:`HOLDER` writes it, some fields changed.

    :param changes: the fields to replace, by key; ``None`` removes one.
    :returns: the text.
    """
    data = json.loads(HOLDER.to_text())
    for key, value in changes.items():
        if value is None:
            data.pop(key)
        else:
            data[key] = value
    return json.dumps(data)


class FakeDisk:  # pylint: disable=too-many-instance-attributes,too-few-public-methods  # one mock per call
    """The calls a ``.rehumove`` is made and read through, mocked: what is written is kept as bytes, and what is read
    is served from :attr:`text`.

    :param mocker: pytest-mock fixture.
    """

    def __init__(self, mocker: MockerFixture) -> None:
        self.written = bytearray()
        self.text: str | None = None
        """What the file holds when read; ``None`` for no file."""
        self.open = mocker.patch(f"{MODULE}.os.open", return_value=DESCRIPTOR)
        self.write = mocker.patch(f"{MODULE}.os.write", side_effect=self.__write)
        self.fsync = mocker.patch(f"{MODULE}.os.fsync")
        self.close = mocker.patch(f"{MODULE}.os.close")
        self.unlink = mocker.patch.object(Path, "unlink", autospec=True)
        mocker.patch.object(Path, "stat", autospec=True, side_effect=self.__stat)
        self.read = mocker.patch.object(Path, "read_text", autospec=True, side_effect=self.__read)

    def __write(self, descriptor: int, data: bytes) -> int:
        """Keep what is written.

        :param descriptor: the descriptor written to.
        :param data: the bytes.
        :returns: how many were written.
        """
        assert descriptor == DESCRIPTOR
        self.written += data
        return len(data)

    def __stat(self, path: Path) -> os.stat_result:
        """The file's size, or no file.

        :param path: the file.
        :returns: its stat.
        :raises FileNotFoundError: there is no file.
        """
        if self.text is None:
            raise FileNotFoundError(path)
        return os.stat_result((0, 0, 0, 0, 0, 0, len(self.text.encode("utf-8")), 0, 0, 0))

    def __read(self, path: Path, encoding: str) -> str:
        """The file's text, or no file.

        :param path: the file.
        :param encoding: the encoding asked for.
        :returns: the text.
        :raises FileNotFoundError: there is no file.
        """
        assert encoding == "utf-8-sig"
        if self.text is None:
            raise FileNotFoundError(path)
        return self.text


@fixture(name="disk")
def fixture_disk(mocker: MockerFixture) -> FakeDisk:
    """The disk a ``.rehumove`` is made and read on, mocked.

    :param mocker: pytest-mock fixture.
    :returns: it.
    """
    return FakeDisk(mocker)


# region names


@mark.parametrize(
    "name, owner",
    [
        param(".rehumove", "", id="a folder record's"),
        param("Intro.rehumove", "Intro", id="a file record's"),
        param("Intro.REHUMOVE", "Intro", id="any case"),
        param("Intro.rehu", None, id="a record"),
        param("rehumove.txt", None, id="a file named like it"),
    ],
)
def test_a_reservation_is_known_by_its_name_alone(name: str, owner: str | None) -> None:
    """A bare ``.rehumove`` is a folder record's reservation, a ``<stem>.rehumove`` a file record's, in any case.

    **Test steps:**

    * ask whose reservation each name is, and whether it is one
    * check the stem it reserves, or none
    """
    assert rehumove_owner(name) == owner
    assert is_rehumove_name(name) is (owner is not None)


def test_a_reservation_sits_in_the_folder_or_beside_the_files() -> None:
    """A folder record's ``.rehumove`` is inside its folder; a file record's beside the files of its stem.

    **Test steps:**

    * ask where each kind's file goes
    * check the paths
    """
    into = Path("b") / "Smith"

    assert rehumove_path(into, "Intro", folder_record=True) == into / "Intro" / REHUMOVE_SUFFIX
    assert rehumove_path(into, "Intro", folder_record=False) == into / "Intro.rehumove"


# endregion

# region the file


def test_a_holder_written_reads_back_the_same(disk: FakeDisk) -> None:
    """A ``.rehumove`` is made only where nothing is, its bytes on the disk before it is closed, and is read back as
    the holder that made it, naming them in a sentence.

    **Test steps:**

    * make a ``.rehumove``, then read back what was written
    * check it was made exclusively and synced, the holder is the same, and the sentence names login, machine and time
    """
    create_rehumove(PATH, HOLDER)
    disk.text = disk.written.decode("utf-8")

    disk.open.assert_called_once_with(PATH, CREATE_FLAGS)
    disk.fsync.assert_called_once_with(DESCRIPTOR)
    disk.close.assert_called_once_with(DESCRIPTOR)
    assert read_rehumove(PATH) == HOLDER
    assert json.loads(disk.text)["token"] == "abc123"
    assert HOLDER.describe() == "borco on ryzen, since 2026-12-12 10:41 UTC"


def test_a_reservation_is_created_exclusively_and_as_bytes() -> None:
    """The file is made only where nothing is, and in binary mode: Windows would otherwise write each newline as two
    bytes.

    **Test steps:**

    * check the create flags
    """
    assert CREATE_FLAGS & os.O_CREAT and CREATE_FLAGS & os.O_EXCL and CREATE_FLAGS & os.O_WRONLY
    assert CREATE_FLAGS & getattr(os, "O_BINARY", 0) == getattr(os, "O_BINARY", 0)


def test_a_holder_queued_here_names_this_machine_and_login(mocker: MockerFixture) -> None:
    """A move queued now is held by this machine's name and the login, and stages its copy under its token.

    **Test steps:**

    * name the machine and the login, and make the holder of a move queued now
    * check its fields
    """
    mocker.patch(f"{MODULE}.machine_name", return_value="ryzen")
    mocker.patch(f"{MODULE}.getpass.getuser", return_value="borco")

    holder = RehumoveHolder.current("t0k", "Intro", record_id="id", source_root=None, source="/a/Intro/info.rehu")

    assert (holder.machine, holder.user, holder.staged) == ("ryzen", "borco", "Intro_t0k")
    assert (holder.record_id, holder.source_root, holder.source) == ("id", None, "/a/Intro/info.rehu")
    assert holder.queued.tzinfo is UTC


def test_a_place_already_taken_is_not_written_over(disk: FakeDisk) -> None:
    """Making a ``.rehumove`` where something is refuses: the place is taken, and nothing is written or removed.

    **Test steps:**

    * make the exclusive create refuse, and make a ``.rehumove``
    * check it raises, and nothing was written or removed
    """
    disk.open.side_effect = FileExistsError(PATH)

    with raises(FileExistsError):
        create_rehumove(PATH, HOLDER)

    disk.write.assert_not_called()
    disk.unlink.assert_not_called()


def test_a_reservation_that_could_not_be_written_is_not_left(disk: FakeDisk) -> None:
    """A ``.rehumove`` made but not written is closed and removed again: an empty one would hold no token.

    **Test steps:**

    * make writing fail, and make a ``.rehumove``
    * check it raises, and the file was closed and removed
    """
    disk.write.side_effect = OSError("disk full")

    with raises(OSError, match="disk full"):
        create_rehumove(PATH, HOLDER)

    disk.close.assert_called_once_with(DESCRIPTOR)
    disk.unlink.assert_called_once_with(PATH, missing_ok=True)


def test_no_reservation_reads_as_none(disk: FakeDisk) -> None:
    """A place with no ``.rehumove`` -- or one removed while it was being read -- is held by nobody.

    **Test steps:**

    * read a ``.rehumove`` that is not there, then one that goes between its size and its text
    * check both read as nobody
    """
    assert read_rehumove(PATH) is None

    disk.text = HOLDER.to_text()
    disk.read.side_effect = FileNotFoundError(PATH)

    assert read_rehumove(PATH) is None


@mark.parametrize(
    "text, problem",
    [
        param("{", "not JSON", id="not JSON"),
        param("[]", "not a JSON object", id="not an object"),
        param(holder_data(token=""), "a field is missing or is not text", id="empty token"),
        param(holder_data(user=None), "a field is missing or is not text", id="no user"),
        param(holder_data(source_root=3), "a field is missing or is not text", id="root not text"),
        param(holder_data(queued=None), "a field is missing or is not text", id="no time"),
        param(holder_data(queued="yesterday"), "its time is not one", id="not a time"),
    ],
)
def test_a_malformed_reservation_is_refused(disk: FakeDisk, text: str, problem: str) -> None:
    """A ``.rehumove`` that is not one names what is wrong, and no holder.

    **Test steps:**

    * serve each malformed text, and read it
    * check it raises, naming the file and the problem
    """
    disk.text = text

    with raises(RehumoveFileError, match=f"^.rehumove: {problem}"):
        read_rehumove(PATH)


def test_a_reservation_that_is_not_text_or_too_large_is_refused(disk: FakeDisk, mocker: MockerFixture) -> None:
    """A ``.rehumove`` is held to a record's size cap, and to UTF-8.

    **Test steps:**

    * serve bytes that are not UTF-8, and read them; then trip the size cap
    * check each raises, saying why
    """
    disk.text = HOLDER.to_text()
    disk.read.side_effect = UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

    with raises(RehumoveFileError, match="not UTF-8"):
        read_rehumove(PATH)

    mocker.patch(f"{MODULE}.oversized_file_reason", return_value="it is too large")
    with raises(RehumoveFileError, match="refusing to parse -- it is too large"):
        read_rehumove(PATH)


def test_a_reservation_s_text_keeps_its_characters(disk: FakeDisk) -> None:
    """A login or a path in another script is written as it is, one newline a line, and read back the same.

    **Test steps:**

    * make a holder whose source is not ASCII, write it, and read it back
    * check the bytes hold the characters themselves and bare newlines, and read back equal
    """
    holder = RehumoveHolder(*(HOLDER.token, HOLDER.record_id, None, "Călin/Curs", "ryzen", "ioan"), HOLDER.queued, "x")

    create_rehumove(PATH, holder)
    disk.text = disk.written.decode("utf-8")

    assert "Călin" in disk.text
    assert b"\r\n" not in disk.written
    assert bytes(disk.written) == holder.to_text().encode("utf-8")
    assert read_rehumove(PATH) == holder


# endregion
