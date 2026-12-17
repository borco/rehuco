"""Tests for the folder a copying move stages its copy in (#737): named after the record and the move's token, made
only where nothing is -- or adopted when it holds that token, or holds nothing -- and taken back whole by its token.

The disk is the :class:`~rehuco_core_tests.test_move_reservation.FakeDisk` the reservation's tests use, its writes
answered for this module too: taking a staged copy back is a reservation's give-back, aimed at the temporary folder.
"""

import logging
from dataclasses import replace
from typing import Any, Final
from uuid import UUID

from pytest import LogCaptureFixture, fixture, mark, param, raises
from pytest_mock import MockerFixture
from rehuco_core import (
    DEFAULT_TEMPORARY_FOLDER,
    NO_TRASH,
    REHUMOVE_SUFFIX,
    GivenBack,
    LeftBehind,
    RehumoveHolder,
    StagedCopy,
    StagedFolderError,
    read_rehumove,
)

from rehuco_core_tests.test_move_reservation import LABEL, ROOT, FakeDisk, holder

MODULE: Final = "rehuco_core.staged_copy"
TOKEN: Final = "ours"
TEMPORARY: Final = ROOT / DEFAULT_TEMPORARY_FOLDER
"""The destination root's temporary folder."""
STAGED: Final = StagedCopy(f"Intro [2024]_{TOKEN}", TOKEN)
FOLDER: Final = TEMPORARY / STAGED.name
"""The staged folder."""


@fixture(name="disk")
def fixture_disk(mocker: MockerFixture) -> FakeDisk:
    """The disk, holding the destination root alone, its writes answered for this module too.

    :param mocker: pytest-mock fixture.
    :returns: it.
    """
    disk = FakeDisk(mocker)
    disk.mkdir(ROOT, parents=True)
    mocker.patch(f"{MODULE}.create_rehumove", side_effect=disk.create.side_effect)
    mocker.patch(f"{MODULE}.remove_file", side_effect=disk.unlink)
    return disk


def ours() -> RehumoveHolder:
    """What the staged folder's ``.rehumove`` says.

    :returns: the holder.
    """
    return STAGED.holder(record_id="id", source_root=None, source="/a/Old/Intro/info.rehu")


# region named and written down


def test_a_staged_folder_is_named_after_the_record_and_the_token() -> None:
    """The folder's name is the record's name at its place, then the token.

    **Test steps:**

    * name a staged copy
    * check its name and token, and that its holder says both
    """
    staged = StagedCopy.named("Intro [2024]", TOKEN)

    assert staged == STAGED
    assert (ours().token, ours().staged) == (TOKEN, STAGED.name)


def test_a_long_name_is_cut_to_fit_one_folder_name() -> None:
    """A name too long for one folder name is cut to fit beside the token, and loses what Windows drops from a name's
    end -- spaces and dots -- so the folder is made under the name written down.

    **Test steps:**

    * name a staged copy whose cut falls right after a dot and a space
    * check the name is 255 characters at most, the seed cut and its end trimmed, then the token
    """
    token = "t" * 32
    seed = "a" * 220 + ". " + "b" * 50

    staged = StagedCopy.named(seed, token)

    assert len(staged.name) <= 255
    assert staged.name == "a" * 220 + "_" + token


def test_a_staged_copy_comes_back_as_it_was_written() -> None:
    """A staged copy written down comes back the same; one never staged comes back as none.

    **Test steps:**

    * write a staged copy down and read it back, one sent to another root under another name too (#743); read back
      nothing
    * check the same copy came back, and none for nothing
    """
    assert StagedCopy.from_state(STAGED.to_state()) == STAGED
    sent = replace(STAGED, stem="Intro", root=UUID(int=1), root_file=ROOT / ".rehuroot")
    assert StagedCopy.from_state(sent.to_state()) == sent
    assert StagedCopy.from_state(None) is None


def test_a_long_name_is_cut_to_fit_in_bytes_never_inside_a_character() -> None:
    """The cap is a file system's, in UTF-8 bytes: a name of characters two bytes long is cut to fit by its bytes, and
    never through a character.

    **Test steps:**

    * name a staged copy from a seed of 200 two-byte characters
    * check the name fits in 255 bytes, keeps only whole characters, then the token
    """
    token = "t" * 32

    staged = StagedCopy.named("é" * 200, token)

    assert len(staged.name.encode()) <= 255
    assert staged.name == "é" * 111 + "_" + token


@mark.parametrize(
    "state",
    [
        param("Intro_ours", id="not an object"),
        param({"name": "Intro_ours"}, id="no token"),
        param({"name": "", "token": TOKEN}, id="no name"),
        param({"name": "Smith/Intro_ours", "token": TOKEN}, id="a path"),
        param({"name": "..", "token": TOKEN}, id="the parent"),
        param({"name": "Intro_ours", "token": TOKEN, "stem": 1}, id="a stem that is no name"),
        param({"name": "Intro_ours", "token": TOKEN, "root": "no-id"}, id="a root that is no id"),
    ],
)
def test_a_saved_staged_copy_that_is_not_one_is_refused(state: Any) -> None:
    """A saved staged copy that names no single folder, or no token, is refused: nothing outside the temporary folder
    may ever be taken for it.

    **Test steps:**

    * read back each shape that is not a staged copy
    * check it is refused
    """
    with raises(ValueError):
        StagedCopy.from_state(state)


# endregion

# region made and adopted


def test_a_staged_folder_is_made_with_its_token_and_its_temporary_folder(disk: FakeDisk) -> None:
    """The temporary folder is made when it is not there, then the staged folder, holding a ``.rehumove`` that says
    whose it is.

    **Test steps:**

    * make the staged folder on a root with no temporary folder
    * check both folders are there, and the staged one holds the token alone
    """
    STAGED.make(TEMPORARY, ours())

    assert disk.names(TEMPORARY) == [STAGED.name]
    assert disk.names(FOLDER) == [REHUMOVE_SUFFIX]
    assert STAGED.held(TEMPORARY) is True


@mark.parametrize("token", [True, False], ids=["holding the token", "empty"])
def test_a_staged_folder_already_the_move_s_is_adopted(disk: FakeDisk, token: bool) -> None:
    """A folder holding the token is the move's, run again; an empty one is what a crash between the folder and its
    ``.rehumove`` leaves. Both are adopted, what the first holds left alone.

    **Test steps:**

    * make the staged folder, holding the token and a file -- or empty
    * make it again
    * check it holds the token, and the file is still there
    """
    if token:
        STAGED.make(TEMPORARY, ours())
        disk.write(FOLDER / "content.zip")
    else:
        disk.mkdir(FOLDER, parents=True)

    STAGED.make(TEMPORARY, ours())

    assert STAGED.held(TEMPORARY) is True
    assert disk.names(FOLDER) == ([REHUMOVE_SUFFIX, "content.zip"] if token else [REHUMOVE_SUFFIX])


@mark.parametrize("found", ["another's token", "files and no token"])
def test_a_staged_folder_that_is_not_the_move_s_is_refused(disk: FakeDisk, found: str) -> None:
    """A folder of the staged name holding another token, or files and no token, is not the move's: the copy is
    refused, and nothing is written in it.

    **Test steps:**

    * put a folder of the staged name holding another's ``.rehumove`` -- or a file alone
    * make the staged folder
    * check it was refused, and the folder holds what it did
    """
    if found == "another's token":
        disk.write(FOLDER / REHUMOVE_SUFFIX, holder("theirs").to_text())
    else:
        disk.write(FOLDER / "content.zip")
    before = disk.names(FOLDER)

    with raises(StagedFolderError):
        STAGED.make(TEMPORARY, ours())

    assert disk.names(FOLDER) == before


def test_a_staged_folder_whose_token_cannot_be_read_is_not_the_move_s(disk: FakeDisk) -> None:
    """A folder of the staged name whose ``.rehumove`` cannot be read as one holds no token of the move's: it is not
    adopted, and nothing is written in it.

    **Test steps:**

    * put a folder of the staged name holding a ``.rehumove`` that is not JSON
    * check it is not held, and making the staged folder is refused
    """
    disk.write(FOLDER / REHUMOVE_SUFFIX, "not json")

    assert STAGED.held(TEMPORARY) is False
    with raises(StagedFolderError):
        STAGED.make(TEMPORARY, ours())
    assert disk.names(FOLDER) == [REHUMOVE_SUFFIX]


# endregion

# region promoted and taken back


def test_a_token_is_removed_for_the_promote_only_when_it_is_the_move_s(disk: FakeDisk) -> None:
    """The promote removes the staged ``.rehumove`` only while it holds the token: a folder another holds is not the
    move's to promote.

    **Test steps:**

    * make the staged folder, and swap its ``.rehumove`` for another's; remove the token
    * check it was refused, and the other's still there
    * put the move's back, and remove the token
    * check it is gone
    """
    STAGED.make(TEMPORARY, ours())
    disk.unlink(FOLDER / REHUMOVE_SUFFIX)
    disk.write(FOLDER / REHUMOVE_SUFFIX, holder("theirs").to_text())

    with raises(StagedFolderError):
        STAGED.remove_token(TEMPORARY)
    assert STAGED.held(TEMPORARY) is False

    disk.unlink(FOLDER / REHUMOVE_SUFFIX)
    disk.write(FOLDER / REHUMOVE_SUFFIX, ours().to_text())
    STAGED.remove_token(TEMPORARY)

    assert disk.names(FOLDER) == []


def test_a_token_is_written_back_only_into_the_move_s_folder_that_lost_it(disk: FakeDisk) -> None:
    """A promote that failed, or that a crash stopped before its rename, writes the token back into the staged folder
    that lost it -- never over another's, and never into a folder that is gone.

    **Test steps:**

    * restore the token with no staged folder, and check nothing was made
    * make the staged folder, remove its token, restore it, and check it is back
    * swap it for another's, restore it, and check the other's is still there
    """
    STAGED.restore_token(TEMPORARY, ours())
    assert not disk.exists(FOLDER)

    STAGED.make(TEMPORARY, ours())
    disk.unlink(FOLDER / REHUMOVE_SUFFIX)
    STAGED.restore_token(TEMPORARY, ours())
    assert STAGED.held(TEMPORARY) is True

    disk.unlink(FOLDER / REHUMOVE_SUFFIX)
    disk.write(FOLDER / REHUMOVE_SUFFIX, holder("theirs").to_text())
    STAGED.restore_token(TEMPORARY, ours())
    written = read_rehumove(FOLDER / REHUMOVE_SUFFIX)
    assert written is not None and written.token == "theirs"


def test_a_token_that_cannot_be_written_back_is_said(
    disk: FakeDisk, mocker: MockerFixture, caplog: LogCaptureFixture
) -> None:
    """A token that cannot be written back is said in the log, and the promote's failure stays the one reported.

    **Test steps:**

    * make the staged folder, remove its token, and make the write fail
    * restore the token
    * check nothing was raised, the folder holds no token, and the log names it
    """
    STAGED.make(TEMPORARY, ours())
    disk.unlink(FOLDER / REHUMOVE_SUFFIX)
    mocker.patch(f"{MODULE}.create_rehumove", side_effect=PermissionError(13, "Access is denied"))

    with caplog.at_level(logging.WARNING):
        STAGED.restore_token(TEMPORARY, ours())

    assert STAGED.held(TEMPORARY) is None
    assert "Could not write" in caplog.text


@mark.parametrize("strange", [False, True], ids=["all the copy's", "holding a stranger"])
def test_a_staged_folder_goes_once_the_copy_s_files_did(disk: FakeDisk, strange: bool) -> None:
    """Once what the copy put there is gone the ``.rehumove`` goes, and the folder with it unless someone else put
    something in it: that stays, and is said. The temporary folder is the root's, and stays.

    **Test steps:**

    * make the staged folder, and write a file in it, with or without another the copy did not write
    * clear it, removing the copy's file
    * check it was given back, the folder gone -- or left, named, with the other file alone
    """
    STAGED.make(TEMPORARY, ours())
    disk.write(FOLDER / "content.zip")
    if strange:
        disk.write(FOLDER / "notes.txt")

    def take() -> list[LeftBehind]:
        """Remove what the copy wrote."""
        disk.unlink(FOLDER / "content.zip")
        return []

    given, left = STAGED.clear(TEMPORARY, LABEL, take, NO_TRASH)

    assert given is GivenBack.GIVEN
    assert [item.path for item in left] == ([str(FOLDER)] if strange else [])
    assert disk.names(TEMPORARY) == ([STAGED.name] if strange else [])
    assert not strange or disk.names(FOLDER) == ["notes.txt"]


def test_a_staged_folder_whose_files_will_not_go_keeps_its_token(disk: FakeDisk) -> None:
    """A file of the copy that would not go leaves the ``.rehumove`` too: it says whose the folder is.

    **Test steps:**

    * make the staged folder with a file in it, and clear it with that file refused
    * check it stayed, the file is named, and the folder still holds the token
    """
    STAGED.make(TEMPORARY, ours())
    disk.write(FOLDER / "content.zip")
    refused = LeftBehind(str(FOLDER / "content.zip"), "in use")

    assert STAGED.clear(TEMPORARY, LABEL, lambda: [refused], NO_TRASH) == (GivenBack.STAYED, (refused,))

    assert STAGED.held(TEMPORARY) is True


@mark.usefixtures("disk")
def test_a_staged_folder_in_use_is_said(mocker: MockerFixture) -> None:
    """The staged folder, empty, that will not go is said with why.

    **Test steps:**

    * make the staged folder, and clear it with removing the folder refused
    * check it was given back, and the folder is named with the reason
    """
    STAGED.make(TEMPORARY, ours())
    mocker.patch("rehuco_core.move_left_behind.remove_folder", side_effect=PermissionError(13, "in use"))

    given, left = STAGED.clear(TEMPORARY, LABEL, lambda: [], NO_TRASH)

    assert (given, [str(item) for item in left]) == (GivenBack.GIVEN, [f"{FOLDER} (in use)"])


def test_a_staged_folder_another_holds_is_never_taken_back(disk: FakeDisk) -> None:
    """A folder of the staged name holding another token is left exactly as found.

    **Test steps:**

    * make the staged folder with a file in it, and swap its ``.rehumove`` for another's
    * clear it
    * check it was not the move's, and everything in it stays
    """
    STAGED.make(TEMPORARY, ours())
    disk.write(FOLDER / "content.zip")
    disk.unlink(FOLDER / REHUMOVE_SUFFIX)
    disk.write(FOLDER / REHUMOVE_SUFFIX, holder("theirs").to_text())

    def take() -> list[LeftBehind]:
        """Never asked."""
        raise AssertionError("nothing there is the move's to remove")

    given, left = STAGED.clear(TEMPORARY, LABEL, take, NO_TRASH)

    assert given is GivenBack.NOT_OURS
    assert [item.path for item in left] == [str(FOLDER)]

    assert disk.names(FOLDER) == [REHUMOVE_SUFFIX, "content.zip"]


# endregion
