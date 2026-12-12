"""Tests for a copying move's reservation of its place (#744): made only where nothing is, written down before it is
made, and given back by its token -- everything in a place proven the move's, nothing in one that is not.

The disk is :class:`FakeDisk`, declared folder by folder, so a test says what a place holds rather than arranging for
one to hold it. One test alone uses a real one: that a Windows junction is removed and never walked into is a promise
about what the operating system answers, which a fake would only repeat.
"""

import logging
import os
import re
import sys
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, Final

from pytest import LogCaptureFixture, fixture, mark, param, raises
from pytest_mock import MockerFixture
from rehuco_core import GivenBack, MoveReservation, PlaceTakenError, RehumoveHolder, rehumove_path

MODULE: Final = "rehuco_core.move_reservation"
LABEL: Final = "Move - Intro"
INTO: Final = PurePosixPath("Smith/2024")
NAME: Final = "Intro [2024]"
QUEUED: Final = datetime(2026, 12, 12, 10, 41, tzinfo=UTC)
ROOT: Final = Path("/fake/b")
"""The destination root's folder."""


def holder(token: str = "ours") -> RehumoveHolder:
    """Who holds a place, by ``token``.

    :param token: the job's token.
    :returns: the holder.
    """
    return RehumoveHolder(token, "id", None, "/a/Old/Intro/info.rehu", "ryzen", "borco", QUEUED, f"{NAME}_{token}")


# region Sample classes


class FakeEntry:
    """What :func:`os.scandir` lists, answered from :class:`FakeDisk`: a folder, a file, or a junction to a folder.

    :param path: the entry.
    :param kind: ``"folder"``, ``"file"`` or ``"junction"``.
    """

    def __init__(self, path: Path, kind: str) -> None:
        self.name: Final = path.name
        self.path: Final = str(path)
        self.__kind: Final = kind

    def is_dir(self, *, follow_symlinks: bool = True) -> bool:
        """Whether it is a folder; a junction is one even unfollowed, as Windows answers.

        :param follow_symlinks: whether a link is followed.
        :returns: the answer.
        """
        del follow_symlinks
        return self.__kind in ("folder", "junction")

    def is_symlink(self) -> bool:
        """A junction is no symbolic link, as Windows answers: the trap a walk falls in.

        :returns: ``False``.
        """
        return False

    def is_junction(self) -> bool:
        """Whether it is a junction.

        :returns: the answer.
        """
        return self.__kind == "junction"


class FakeListing:
    """What :func:`os.scandir` returns: the entries, as a context manager.

    :param entries: the entries.
    """

    def __init__(self, entries: list[FakeEntry]) -> None:
        self.__entries: Final = entries

    def __enter__(self) -> list[FakeEntry]:
        return self.__entries

    def __exit__(self, *_exception: object) -> None:
        return None


class FakeDisk:
    """The folders and files a reservation is made and given back on, declared: every call that touches them is
    mocked to answer from here.

    :param mocker: pytest-mock fixture.
    """

    def __init__(self, mocker: MockerFixture) -> None:
        self.folders: Final[set[Path]] = set()
        self.files: Final[dict[Path, str]] = {}
        self.junctions: Final[set[Path]] = set()
        mocker.patch.object(Path, "exists", autospec=True, side_effect=self.exists)
        mocker.patch.object(Path, "is_dir", autospec=True, side_effect=lambda path: path in self.folders)
        mocker.patch.object(Path, "is_file", autospec=True, side_effect=lambda path: path in self.files)
        mocker.patch.object(Path, "iterdir", autospec=True, side_effect=self.__iterdir)
        mocker.patch.object(Path, "mkdir", autospec=True, side_effect=self.mkdir)
        mocker.patch.object(Path, "rmdir", autospec=True, side_effect=self.__rmdir)
        mocker.patch.object(Path, "stat", autospec=True, side_effect=self.__stat)
        mocker.patch.object(Path, "read_text", autospec=True, side_effect=self.__read)
        self.create = mocker.patch(f"{MODULE}.create_rehumove", side_effect=self.__create)
        self.remove_file = mocker.patch(f"{MODULE}.remove_file", side_effect=self.unlink)
        self.remove_folder = mocker.patch(f"{MODULE}.remove_folder", side_effect=self.rmdir)
        self.os = mocker.patch(f"{MODULE}.os")
        self.os.scandir.side_effect = lambda path: FakeListing(self.__entries(Path(path)))
        self.os.listdir.side_effect = lambda path: [entry.name for entry in self.__entries(Path(path))]

    def exists(self, path: Path) -> bool:
        """Whether anything is at a path.

        :param path: the path.
        :returns: the answer.
        """
        return path in self.folders or path in self.files or path in self.junctions

    def names(self, folder: Path) -> list[str]:
        """What a folder holds, by name, sorted.

        :param folder: the folder.
        :returns: the names.
        """
        return sorted(entry.name for entry in self.__entries(folder))

    def mkdir(self, path: Path, mode: int = 0o777, parents: bool = False, exist_ok: bool = False) -> None:
        """Make a folder, as :meth:`pathlib.Path.mkdir` does.

        :param path: the folder.
        :param mode: unused.
        :param parents: whether missing parents are made too.
        :param exist_ok: whether a folder already there is no failure.
        :raises FileExistsError: something is there.
        :raises FileNotFoundError: its parent is not, and is not to be made.
        """
        del mode
        if self.exists(path):
            if exist_ok and path in self.folders:
                return
            raise FileExistsError(path)
        if path.parent not in self.folders and path.parent != path:
            if not parents:
                raise FileNotFoundError(path.parent)
            self.mkdir(path.parent, parents=True, exist_ok=True)
        self.folders.add(path)

    def write(self, path: Path, text: str = "x") -> None:
        """Write a file, its folders made.

        :param path: the file.
        :param text: what it holds.
        """
        self.mkdir(path.parent, parents=True, exist_ok=True)
        self.files[path] = text

    def junction(self, path: Path) -> None:
        """Put a junction to a folder elsewhere at a path.

        :param path: where the junction is.
        """
        self.mkdir(path.parent, parents=True, exist_ok=True)
        self.junctions.add(path)

    def unlink(self, path: Path, *, missing_ok: bool = False, parent_is_ours: bool = False) -> None:
        """Remove a file, as :func:`borco_core.remove_file` does.

        :param path: the file.
        :param missing_ok: whether no file there is no failure.
        :param parent_is_ours: unused.
        :raises FileNotFoundError: no file there.
        """
        del parent_is_ours
        if self.files.pop(path, None) is None and not missing_ok:
            raise FileNotFoundError(path)

    def rmdir(self, path: Path, *, parent_is_ours: bool = False) -> None:
        """Remove an empty folder, or a junction as the link it is, as :func:`borco_core.remove_folder` does.

        :param path: the folder.
        :param parent_is_ours: unused.
        """
        del parent_is_ours
        self.__rmdir(path)

    def __rmdir(self, path: Path) -> None:
        """Remove an empty folder, or a junction.

        :param path: the folder.
        :raises FileNotFoundError: nothing is there.
        :raises OSError: the folder holds something.
        """
        if path in self.junctions:
            self.junctions.remove(path)
            return
        if path not in self.folders:
            raise FileNotFoundError(path)
        if self.__entries(path):
            raise OSError(39, "Directory not empty")
        self.folders.remove(path)

    def __entries(self, folder: Path) -> list[FakeEntry]:
        """What one folder holds.

        :param folder: the folder.
        :returns: its entries.
        :raises FileNotFoundError: it is not a folder here.
        """
        if folder not in self.folders:
            raise FileNotFoundError(folder)
        return [
            *(FakeEntry(path, "folder") for path in self.folders if path.parent == folder and path != folder),
            *(FakeEntry(path, "file") for path in self.files if path.parent == folder),
            *(FakeEntry(path, "junction") for path in self.junctions if path.parent == folder),
        ]

    def __iterdir(self, folder: Path) -> list[Path]:
        """What a folder holds, as paths.

        :param folder: the folder.
        :returns: the paths.
        """
        return [Path(entry.path) for entry in self.__entries(folder)]

    def __stat(self, path: Path) -> os.stat_result:
        """A file's size.

        :param path: the file.
        :returns: its stat.
        :raises FileNotFoundError: no file there.
        """
        if path not in self.files:
            raise FileNotFoundError(path)
        return os.stat_result((0, 0, 0, 0, 0, 0, len(self.files[path].encode("utf-8")), 0, 0, 0))

    def __read(self, path: Path, encoding: str = "utf-8") -> str:
        """A file's text.

        :param path: the file.
        :param encoding: unused.
        :returns: the text.
        :raises FileNotFoundError: no file there.
        """
        del encoding
        if path not in self.files:
            raise FileNotFoundError(path)
        return self.files[path]

    def __create(self, path: Path, written: RehumoveHolder) -> None:
        """Make a ``.rehumove`` only where nothing is, as :func:`~rehuco_core.rehumove_file.create_rehumove` does.

        :param path: where it goes.
        :param written: what it says.
        :raises FileExistsError: something is there.
        :raises FileNotFoundError: its folder is not.
        """
        if self.exists(path):
            raise FileExistsError(path)
        if path.parent not in self.folders:
            raise FileNotFoundError(path.parent)
        self.files[path] = written.to_text()


# endregion


@fixture(name="disk")
def fixture_disk(mocker: MockerFixture) -> FakeDisk:
    """The disk, holding the destination root alone.

    :param mocker: pytest-mock fixture.
    :returns: it.
    """
    disk = FakeDisk(mocker)
    disk.mkdir(ROOT, parents=True)
    return disk


@fixture(name="record")
def fixture_record(disk: FakeDisk) -> Path:
    """A folder record with one content file.

    :param disk: the disk.
    :returns: its ``.rehu``.
    """
    folder = Path("/fake/a/Old/Intro")
    disk.write(folder / "content.zip")
    disk.write(folder / "info.rehu", "{}")
    return folder / "info.rehu"


@fixture(name="file_record")
def fixture_file_record(disk: FakeDisk) -> Path:
    """A file record with one file of its stem.

    :param disk: the disk.
    :returns: its ``.rehu``.
    """
    folder = Path("/fake/a/Old")
    disk.write(folder / "Intro.zip")
    disk.write(folder / "Intro.rehu", "{}")
    return folder / "Intro.rehu"


def reserve(
    record: Path, root: Path = ROOT, claimed: list[MoveReservation] | None = None, **options: Any
) -> MoveReservation:
    """Reserve ``record``'s place at :data:`INTO` / :data:`NAME`, keeping what the claim was told.

    :param record: the record.
    :param root: the destination root.
    :param claimed: where the claim keeps the reservation it was told.
    :param options: overrides of the place and the holder.
    :returns: the reservation made.
    """
    told = claimed if claimed is not None else []
    arguments: dict[str, Any] = {"into": INTO, "name": NAME, "holder": holder(), "claim": told.append}
    return MoveReservation.reserve(record, root, **(arguments | options))


def place(root: Path = ROOT) -> Path:
    """The folder the record's own entry lands in.

    :param root: the destination root.
    :returns: it.
    """
    return root.joinpath(*INTO.parts)


RESERVED: Final = place() / NAME
"""A folder record's reserved folder."""


def failing_for(
    real: Callable[..., None], path: Path, error: OSError, before: Callable[[], None] = lambda: None
) -> Callable[..., None]:
    """A removal that fails at one path, and does as ``real`` everywhere else.

    :param real: the fake removal.
    :param path: where it fails.
    :param error: what it raises there.
    :param before: done there first.
    :returns: the removal.
    """

    def removing(target: Path, **options: Any) -> None:
        if target == path:
            before()
            raise error
        real(target, **options)

    return removing


# region being written down


@mark.parametrize(
    "state, problem",
    [
        param([], "not an object", id="not an object"),
        param({"folder_record": True}, "names no token", id="no token"),
        param({"token": "t", "folder_record": "yes"}, "names no token", id="kind not a flag"),
        param({"token": "t", "folder_record": True, "made": [1]}, "not a path", id="a folder not a path"),
    ],
)
def test_a_saved_reservation_that_is_not_one_is_refused(state: Any, problem: str) -> None:
    """A saved move's reservation in another shape is refused, naming what is wrong.

    **Test steps:**

    * read each malformed reservation
    * check it raises, saying why
    """
    with raises(ValueError, match=problem):
        MoveReservation.from_state(state)


def test_a_reservation_comes_back_as_it_was_written() -> None:
    """A reservation read back from its own state is the same one; none saved -- a move from before #744 -- is none.

    **Test steps:**

    * write a reservation down, and read it back; read ``None``
    * check it comes back equal, and none for none
    """
    reservation = MoveReservation("t", True, ("Smith", "Smith/2024"))

    assert MoveReservation.from_state(reservation.to_state()) == reservation
    assert MoveReservation.from_state(None) is None


# endregion

# region reserving


def test_a_folder_record_reserves_its_folder_naming_it_before_anything_is_made(disk: FakeDisk, record: Path) -> None:
    """A folder record's place is its folder, holding the token, and the folders on the way: each named, and the
    claim told, before any is made.

    **Test steps:**

    * reserve a folder record's place two folders below the root, checking the disk as the claim is told
    * check the claim saw nothing made, the reservation names both folders, and the folder holds the token alone
    """
    claimed: list[MoveReservation] = []

    def claim(planned: MoveReservation) -> None:
        assert not disk.exists(ROOT / "Smith")
        claimed.append(planned)

    reservation = reserve(record, claim=claim)

    assert claimed == [reservation]
    assert reservation.made == ("Smith", "Smith/2024")
    assert reservation.folder_record
    assert disk.names(RESERVED) == [".rehumove"]
    assert reservation.held_at(place(), NAME) is True


def test_a_file_record_reserves_its_stem(disk: FakeDisk, file_record: Path) -> None:
    """A file record's place is a ``<stem>.rehumove`` beside where its files go.

    **Test steps:**

    * make the place's folder, and reserve a file record's place in it
    * check only its ``<stem>.rehumove`` is there, and no folder was made
    """
    disk.mkdir(place(), parents=True)

    reservation = reserve(file_record)

    assert not reservation.folder_record
    assert not reservation.made
    assert disk.names(place()) == [f"{NAME}.rehumove"]


@mark.parametrize(
    "taken, reason",
    [
        param(NAME, f'"{NAME}" already exists in', id="its folder"),
        param(
            f"{NAME}/.rehumove",
            "is reserved by a move queued by borco on ryzen, since 2026-12-12 10:41 UTC",
            id="a move's",
        ),
    ],
)
def test_a_folder_record_s_taken_place_is_refused_and_nothing_made(
    disk: FakeDisk, record: Path, taken: str, reason: str
) -> None:
    """A place with something there -- the folder itself, another move's reservation -- is refused, naming who holds
    it when a move does, and the claim is never told.

    **Test steps:**

    * put the folder, or another move's reservation, at the place, and reserve it
    * check it raises, saying why, and the claim was told nothing
    """
    disk.mkdir(RESERVED, parents=True)
    if taken.endswith(".rehumove"):
        disk.write(place() / taken, holder("theirs").to_text())
    claimed: list[MoveReservation] = []

    with raises(PlaceTakenError, match=re.escape(reason)):
        reserve(record, claimed=claimed)

    assert not claimed


@mark.parametrize("taken", [f"{NAME}.zip", f"{NAME}.rehumove"], ids=["a file of the stem", "garbage reservation"])
def test_a_file_record_s_taken_stem_is_refused(disk: FakeDisk, file_record: Path, taken: str) -> None:
    """A file its copy would write, or a ``<stem>.rehumove`` that cannot be read, takes the stem.

    **Test steps:**

    * put the file there, and reserve the stem
    * check it raises naming the file, and nothing was added
    """
    disk.write(place() / taken)

    with raises(PlaceTakenError, match=re.escape(f'"{taken}" already exists')):
        reserve(file_record)

    assert disk.names(place()) == [taken]


def test_a_reservation_the_queue_could_not_save_makes_nothing(disk: FakeDisk, record: Path) -> None:
    """What the claim raises -- the queue not written -- leaves nothing made.

    **Test steps:**

    * make the claim raise, and reserve
    * check it raises, and the root holds nothing
    """

    def claim(_: MoveReservation) -> None:
        raise OSError("not saved")

    with raises(OSError, match="not saved"):
        reserve(record, claim=claim)

    assert not disk.names(ROOT)


def test_a_folder_made_meanwhile_by_someone_else_is_not_the_reservation_s(disk: FakeDisk, record: Path) -> None:
    """A folder on the way that someone else made between the claim and the making is used, and never named as made.

    **Test steps:**

    * make the first folder on the way as the claim is told, and reserve
    * check the reservation names only the folder it made
    """
    reservation = reserve(record, claim=lambda _: disk.mkdir(ROOT / "Smith"))

    assert reservation.made == ("Smith/2024",)


def test_a_place_taken_meanwhile_is_refused_and_what_was_made_for_it_removed(disk: FakeDisk, record: Path) -> None:
    """A record landing at the place between the claim and the making is refused, and left alone.

    **Test steps:**

    * make the place's folder as the claim is told, and reserve
    * check it raises, and the folder made meanwhile is still there, holding no reservation
    """
    with raises(PlaceTakenError, match="already exists"):
        reserve(record, claim=lambda _: disk.mkdir(RESERVED, parents=True))

    assert RESERVED in disk.folders
    assert not disk.names(RESERVED)


@mark.parametrize("folder_record", [True, False], ids=["folder record", "file record"])
def test_a_reservation_that_could_not_be_written_leaves_nothing_it_made(
    disk: FakeDisk, record: Path, file_record: Path, caplog: LogCaptureFixture, folder_record: bool
) -> None:
    """A ``.rehumove`` that could not be written takes back the folders made for it; one that holds something by then
    stays, and is said.

    **Test steps:**

    * make writing the ``.rehumove`` fail -- for a file record, with a stray file landing in the folder it made
    * check it raises, the folders made are gone or said to stay, and no reservation is there
    """

    def failing(path: Path, _: RehumoveHolder) -> None:
        if not folder_record:
            disk.write(path.parent / "stray.txt")
        raise OSError("disk full")

    disk.create.side_effect = failing

    with caplog.at_level(logging.WARNING), raises(OSError, match="disk full"):
        reserve(record if folder_record else file_record)

    if folder_record:
        assert not disk.names(ROOT)
    else:
        assert disk.names(place()) == ["stray.txt"]
        assert "made for a reservation that failed" in caplog.text


# endregion

# region holding and giving back


def test_whose_a_place_is_reads_off_its_token(disk: FakeDisk, record: Path) -> None:
    """A place holds a reservation only by its token: another's reads as not this one, an unreadable one too, and none
    as none.

    **Test steps:**

    * reserve a place, then ask with another token; spoil its file and ask; remove it and ask
    * check the answers
    """
    reservation = reserve(record)
    path = rehumove_path(place(), NAME, folder_record=True)

    assert replace(reservation, token="theirs").held_at(place(), NAME) is False
    disk.write(path, "{")
    assert reservation.held_at(place(), NAME) is False
    disk.unlink(path)
    assert reservation.held_at(place(), NAME) is None


def test_a_landed_record_s_reservation_is_released_alone(
    disk: FakeDisk, record: Path, caplog: LogCaptureFixture
) -> None:
    """Once the record is at its place only the ``.rehumove`` goes, and only one holding the token.

    **Test steps:**

    * reserve a place and put a file in it; release with another token, then with its own
    * check the other left it, and its own removed the ``.rehumove`` alone
    """
    reservation = reserve(record)
    disk.write(RESERVED / "info.rehu", "{}")

    replace(reservation, token="theirs").release_file(place(), NAME, LABEL)
    assert disk.names(RESERVED) == [".rehumove", "info.rehu"]

    with caplog.at_level(logging.WARNING):
        reservation.release_file(place(), NAME, LABEL)

    assert disk.names(RESERVED) == ["info.rehu"]
    assert not caplog.records


def test_a_release_that_cannot_remove_the_file_says_so(disk: FakeDisk, record: Path, caplog: LogCaptureFixture) -> None:
    """A ``.rehumove`` that will not go is said, never raised: the record landed whatever it says.

    **Test steps:**

    * reserve a place, make removing a file fail, and release it
    * check the log names the file
    """
    reservation = reserve(record)
    disk.remove_file.side_effect = PermissionError("in use")

    with caplog.at_level(logging.WARNING):
        reservation.release_file(place(), NAME, LABEL)

    assert f"{LABEL}: could not remove its reservation" in caplog.text


def test_giving_back_takes_everything_in_a_place_proven_the_move_s(disk: FakeDisk, record: Path) -> None:
    """A folder holding the token is the move's: what a crashed run wrote there goes, deepest first, the ``.rehumove``
    last, then the folders the reservation made, while empty -- one already gone passed over, one holding something
    else stopping the rest.

    **Test steps:**

    * reserve a place, write files and folders in it, and put a file beside the topmost folder made
    * give it back, naming a made folder that is gone too
    * check it was given, the ``.rehumove`` went after everything else, the place and the folder below the stray file
      are gone, and that folder stays
    """
    reservation = reserve(record)
    disk.write(RESERVED / "sub" / "deeper" / "a.bin")
    disk.write(RESERVED / "content.zip")
    disk.write(ROOT / "Smith" / "other.txt")
    reservation = replace(reservation, made=(*reservation.made, "Smith/2024/gone"))

    assert reservation.give_back(ROOT, INTO, NAME, LABEL) is GivenBack.GIVEN

    removed = [call.args[0].name for call in disk.remove_file.call_args_list]
    assert removed[-1] == ".rehumove"
    assert sorted(removed[:-1]) == ["a.bin", "content.zip"]
    assert not disk.exists(place())
    assert disk.names(ROOT / "Smith") == ["other.txt"]


@mark.parametrize("theirs", [True, False], ids=["another's", "gone"])
def test_a_place_not_holding_the_token_is_left_as_found(
    disk: FakeDisk, record: Path, caplog: LogCaptureFixture, theirs: bool
) -> None:
    """A place another move holds now, or one whose reservation is gone, is left exactly as found, and said.

    **Test steps:**

    * reserve a place, put a record in it, and replace its ``.rehumove`` with another's -- or remove it
    * give it back
    * check what it found, that everything there stays, and the log says so
    """
    reservation = reserve(record)
    path = rehumove_path(place(), NAME, folder_record=True)
    disk.write(RESERVED / "info.rehu", "{}")
    disk.unlink(path)
    if theirs:
        disk.write(path, holder("theirs").to_text())

    with caplog.at_level(logging.WARNING):
        given = reservation.give_back(ROOT, INTO, NAME, LABEL)

    assert given is (GivenBack.NOT_OURS if theirs else GivenBack.GONE)
    assert disk.names(RESERVED) == ([".rehumove", "info.rehu"] if theirs else ["info.rehu"])
    assert "so nothing there was removed" in caplog.text


def test_what_would_not_go_from_a_place_given_back_stays_and_is_said(
    disk: FakeDisk, record: Path, caplog: LogCaptureFixture
) -> None:
    """A file or a folder that would not go stays, each said, and so does every folder holding it -- and the
    ``.rehumove``, which still says whose the place is; a folder gone meanwhile is no failure.

    **Test steps:**

    * reserve a place holding a file that will not go, a folder that will not go, and one that goes meanwhile
    * give it back
    * check it stayed, each refusal is said, and the place still holds the token
    """
    reservation = reserve(record)
    for folder in ("stuck", "vanishing"):
        disk.mkdir(RESERVED / folder)
    disk.write(RESERVED / "locked.bin")
    disk.remove_file.side_effect = failing_for(disk.unlink, RESERVED / "locked.bin", PermissionError(13, "in use"))
    vanishing = failing_for(
        disk.rmdir,
        RESERVED / "vanishing",
        FileNotFoundError(RESERVED / "vanishing"),
        before=lambda: disk.rmdir(RESERVED / "vanishing"),
    )
    disk.remove_folder.side_effect = failing_for(vanishing, RESERVED / "stuck", OSError(39, "not empty"))

    with caplog.at_level(logging.WARNING):
        assert reservation.give_back(ROOT, INTO, NAME, LABEL) is GivenBack.STAYED

    assert caplog.text.count("from its reservation") == 2
    assert disk.names(RESERVED) == [".rehumove", "locked.bin", "stuck"]
    assert reservation.held_at(place(), NAME) is True


@mark.parametrize("vanished", [False, True], ids=["stays", "vanished"])
def test_a_reserved_folder_emptied_that_will_not_go_is_said(
    disk: FakeDisk, record: Path, caplog: LogCaptureFixture, vanished: bool
) -> None:
    """The reserved folder itself, emptied, that will not go is said and stays; one gone meanwhile is given.

    **Test steps:**

    * reserve a place, and make removing the reserved folder fail -- or find it gone
    * give it back
    * check what it found, and that the log names the folder only when it stayed
    """
    reservation = reserve(record)
    error = FileNotFoundError(RESERVED) if vanished else OSError(13, "in use")
    disk.remove_folder.side_effect = failing_for(disk.rmdir, RESERVED, error)

    with caplog.at_level(logging.WARNING):
        given = reservation.give_back(ROOT, INTO, NAME, LABEL)

    assert given is (GivenBack.GIVEN if vanished else GivenBack.STAYED)
    assert ("could not remove" in caplog.text) is not vanished


@mark.parametrize("error", [FileNotFoundError, PermissionError], ids=["gone", "unreadable"])
def test_a_folder_in_a_place_that_cannot_be_listed_stays_and_is_said(
    disk: FakeDisk, record: Path, caplog: LogCaptureFixture, error: type[OSError]
) -> None:
    """A folder inside the place that cannot be listed is said and stays; one gone meanwhile is no failure.

    **Test steps:**

    * reserve a place holding a folder, and make listing that folder fail
    * give it back
    * check the place was given when the folder was gone, and otherwise stayed, naming the folder
    """
    reservation = reserve(record)
    inner = RESERVED / "inner"
    disk.mkdir(inner)
    listing = disk.os.scandir.side_effect

    def failing(path: Any) -> Any:
        if Path(path) == inner:
            disk.rmdir(inner)
            raise error(2 if error is FileNotFoundError else 13, "no")
        return listing(path)

    disk.os.scandir.side_effect = failing

    with caplog.at_level(logging.WARNING):
        given = reservation.give_back(ROOT, INTO, NAME, LABEL)

    assert given is (GivenBack.GIVEN if error is FileNotFoundError else GivenBack.STAYED)
    assert (str(inner) in caplog.text) is (error is PermissionError)


def test_a_junction_in_a_place_given_back_is_removed_as_a_link(disk: FakeDisk, record: Path) -> None:
    """A junction inside the place -- a folder to Windows even unfollowed, and no symbolic link -- is removed as the
    link it is, and never walked into.

    **Test steps:**

    * reserve a place holding a junction, and give it back
    * check it was given, the junction removed as a folder, and nothing listed through it
    """
    reservation = reserve(record)
    disk.junction(RESERVED / "link")

    assert reservation.give_back(ROOT, INTO, NAME, LABEL) is GivenBack.GIVEN

    assert RESERVED / "link" in [call.args[0] for call in disk.remove_folder.call_args_list]
    assert str(RESERVED / "link") not in [str(call.args[0]) for call in disk.os.scandir.call_args_list]


def test_a_link_on_a_real_disk_is_never_followed(tmp_path: Path) -> None:
    """On a real disk, a link to a folder elsewhere -- a junction on Windows, a symbolic link elsewhere -- goes as the
    link it is: what it points at is not the move's, and stays whole. The one test here on a real disk, because what
    is promised is what the operating system answers about a junction.

    **Test steps:**

    * make a folder record and a destination root, reserve its place, and link a folder outside it holding a file
    * give it back
    * check it was given, and the folder outside and its file are still there
    """
    record = tmp_path / "a" / "Intro" / "info.rehu"
    record.parent.mkdir(parents=True)
    record.write_text("{}", encoding="utf-8")
    root = tmp_path / "b"
    root.mkdir()
    reservation = reserve(record, root)
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "keep.bin").write_bytes(b"k")
    link = place(root) / NAME / "link"
    if sys.platform == "win32":
        import _winapi  # pylint: disable=import-outside-toplevel  # Windows' own module, there alone

        _winapi.CreateJunction(str(outside), str(link))  # needs no privilege, unlike a symbolic link there
    else:
        link.symlink_to(outside, target_is_directory=True)

    assert reservation.give_back(root, INTO, NAME, LABEL) is GivenBack.GIVEN

    assert not place(root).exists()
    assert (outside / "keep.bin").read_bytes() == b"k"


def test_a_reservation_never_made_still_takes_back_the_folders_named_for_it(
    disk: FakeDisk, record: Path, caplog: LogCaptureFixture
) -> None:
    """A crash between saving the folders about to be made and making its ``.rehumove`` leaves them empty: giving back
    finds no reservation, and removes them, each only while empty.

    **Test steps:**

    * reserve a place, then take its ``.rehumove`` and folder away, as a crash before them would have left it
    * give it back
    * check it was found gone, and the folders made on the way are gone too
    """
    reservation = reserve(record)
    disk.unlink(RESERVED / ".rehumove")
    disk.rmdir(RESERVED)

    with caplog.at_level(logging.WARNING):
        assert reservation.give_back(ROOT, INTO, NAME, LABEL) is GivenBack.GONE

    assert reservation.made == ("Smith", "Smith/2024")
    assert not disk.exists(ROOT / "Smith")


def test_a_file_record_s_reservation_given_back_leaves_its_folder_s_other_files(
    disk: FakeDisk, file_record: Path
) -> None:
    """A file record's reservation is its ``<stem>.rehumove`` alone: giving it back removes that file and the folders
    made for it, and nothing else of the folder.

    **Test steps:**

    * reserve a file record's place, and put another record's file beside it
    * give it back
    * check it was given, the other file stays, and its ``.rehumove`` is gone
    """
    reservation = reserve(file_record)
    disk.write(place() / "Other.zip")

    assert reservation.give_back(ROOT, INTO, NAME, LABEL) is GivenBack.GIVEN

    assert disk.names(place()) == ["Other.zip"]


def test_whether_a_place_holds_a_copy_reads_its_folder(disk: FakeDisk, record: Path, file_record: Path) -> None:
    """A folder record's place holds no copy while it holds nothing but its ``.rehumove``, or is gone; one that cannot
    be read may hold one. A file record's never holds an unnamed one.

    **Test steps:**

    * reserve a folder record's place, and ask while empty, holding a file, gone, and unreadable
    * reserve a file record's place, and ask
    """
    reservation = reserve(record)
    assert reservation.holds_only_itself(place(), NAME) is True
    disk.write(RESERVED / "content.zip")
    assert reservation.holds_only_itself(place(), NAME) is False
    assert reservation.holds_only_itself(place(), "gone") is True
    disk.os.listdir.side_effect = PermissionError(13, "denied")
    assert reservation.holds_only_itself(place(), NAME) is False

    other = reserve(file_record, into=PurePosixPath("Elsewhere"), name="Intro")
    assert other.holds_only_itself(ROOT / "Elsewhere", "Intro") is True


# endregion


# region vacated for a promote


def test_a_folder_record_s_place_is_vacated_and_the_folders_made_for_it_stay(disk: FakeDisk, record: Path) -> None:
    """A staged copy's promote clears the place by its token (#737): the ``.rehumove`` and the reserved folder go, the
    folders made on the way stay, since the record lands in them.

    **Test steps:**

    * reserve a folder record's place under folders it makes
    * vacate it
    * check it said so, the reserved folder is gone, and the folder it lands in is still there
    """
    reservation = reserve(record)
    assert reservation.made

    assert reservation.vacate(place(), NAME) is True

    assert not disk.exists(RESERVED)
    assert disk.names(place()) == []


def test_a_file_record_s_place_is_vacated_by_its_stem_alone(disk: FakeDisk, file_record: Path) -> None:
    """A file record's place is its ``<stem>.rehumove``: vacating it removes that file, and nothing else of the folder.

    **Test steps:**

    * reserve a file record's place, and put another record's file beside it
    * vacate it
    * check it said so, and only the other file is left
    """
    disk.mkdir(place(), parents=True)
    reservation = reserve(file_record)
    disk.write(place() / "Other.zip")

    assert reservation.vacate(place(), NAME) is True

    assert disk.names(place()) == ["Other.zip"]


@mark.parametrize("found", ["another's", "gone", "holding a file"])
def test_a_place_that_is_not_only_the_reservation_is_not_vacated(disk: FakeDisk, record: Path, found: str) -> None:
    """A place holding another move's token, none, or anything beside its ``.rehumove`` is not the move's to clear:
    it is left as found, for the promote to refuse.

    **Test steps:**

    * reserve a folder record's place, then swap its ``.rehumove`` for another's, remove it, or put a file beside it
    * vacate it
    * check it said no, and the place holds what it did
    """
    reservation = reserve(record)
    path = rehumove_path(place(), NAME, folder_record=True)
    if found == "holding a file":
        disk.write(RESERVED / "info.rehu", "{}")
    else:
        disk.unlink(path)
        if found == "another's":
            disk.write(path, holder("theirs").to_text())
    before = disk.names(RESERVED)

    assert reservation.vacate(place(), NAME) is False

    assert disk.names(RESERVED) == before


def test_a_reserved_folder_that_will_not_go_is_not_vacated(disk: FakeDisk, record: Path) -> None:
    """A reserved folder that would not be removed once its ``.rehumove`` went leaves the place unclear: the promote
    then refuses, and writes nothing there.

    **Test steps:**

    * reserve a folder record's place, and make removing its folder fail
    * vacate it
    * check it said no
    """
    reservation = reserve(record)
    disk.remove_folder.side_effect = failing_for(disk.rmdir, RESERVED, PermissionError(13, "denied"))

    assert reservation.vacate(place(), NAME) is False


# endregion
