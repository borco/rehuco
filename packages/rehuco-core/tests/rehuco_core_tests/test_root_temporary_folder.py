"""Tests for a root's temporary folder named in its ``.rehuroot`` and renamed with it (#739): the name written once and
never over another, two machines writing at once, and a rename that changes the folder and the file together or neither.

Real files in ``tmp_path``, as in :mod:`test_rehuroot_file`: the lock, the compare-and-swap and the rename are real.
"""

from collections.abc import Callable
from pathlib import Path
from threading import Event
from typing import Any, Final
from uuid import UUID, uuid4

from pytest import fixture, mark, param, raises
from pytest_mock import MockerFixture
from rehuco_core import (
    DEFAULT_TEMPORARY_FOLDER,
    DEFAULT_TEMPORARY_FOLDER_NAMING,
    RehurootChangedError,
    RehurootFile,
    RenameCoordinator,
    TemporaryFolderInUseError,
    TemporaryFolderState,
    rename_temporary_folder,
    settled_temporary_folder,
    stored_temporary_folder,
    temporary_folder_state,
)
from rehuco_core.root_temporary_folder import SETTLE_ATTEMPTS

from rehuco_core_tests.concurrency import BRIEF, SETTLE, running
from rehuco_core_tests.test_rehuroot_file import ROOT_ID, TUTORIALS, read_json, write_json

KEY: Final = "temporary_folder"
ROOT: Final = UUID(ROOT_ID)
NEW: Final = "__STAGING"


@fixture(name="root_file")
def fixture_root_file(tmp_path: Path) -> Path:
    """A ``.rehuroot`` naming no temporary folder.

    :param tmp_path: pytest's folder.
    :returns: the file.
    """
    return write_json(tmp_path / "tutorials.rehuroot", TUTORIALS)


@fixture(name="root")
def fixture_root(tmp_path: Path) -> Path:
    """The root's folder, holding nothing.

    :param tmp_path: pytest's folder.
    :returns: the folder.
    """
    folder = tmp_path / "Tutorials"
    folder.mkdir()
    return folder


def written_meanwhile(mocker: MockerFixture, write: Callable[[int], None]) -> list[int]:
    """Have another machine write the file just before each save of it here, outside the lock this one takes.

    :param mocker: pytest-mock fixture.
    :param write: writes the file, given which save this is, from 1.
    :returns: one entry per save tried.
    """
    tries: list[int] = []
    save = RehurootFile.save

    def saving(file: RehurootFile) -> None:
        """Let the other machine write, then save."""
        tries.append(len(tries) + 1)
        write(tries[-1])
        save(file)

    mocker.patch.object(RehurootFile, "save", autospec=True, side_effect=saving)
    return tries


def void(_: object) -> None:
    """Drop what a writer answers, for a callback that answers nothing."""


# region the name written once


def test_a_root_naming_no_folder_is_given_the_default_once(root_file: Path) -> None:
    """The first copy writes the default into the file, everything else in it kept; the next finds it there.

    **Test steps:**

    * settle the name of a root whose file names none, twice
    * verify the first wrote the default and handed the file over, the rest of it as it was, and the second wrote
      nothing
    """
    first = settled_temporary_folder(root_file, ROOT)
    text = root_file.read_text(encoding="utf-8")
    second = settled_temporary_folder(root_file, ROOT)

    assert first.name == second.name == DEFAULT_TEMPORARY_FOLDER
    assert first.written is not None and not first.written.dirty
    assert second.written is None
    assert read_json(root_file) == TUTORIALS | {KEY: DEFAULT_TEMPORARY_FOLDER}
    assert root_file.read_text(encoding="utf-8") == text


def test_the_default_written_is_the_one_the_app_lends(root_file: Path) -> None:
    """The name chosen in Settings is what a root naming none is given.

    **Test steps:**

    * lend another default, and settle the name
    * verify the file names it
    """
    DEFAULT_TEMPORARY_FOLDER_NAMING.install(lambda: NEW)
    try:
        assert settled_temporary_folder(root_file, ROOT).name == NEW
    finally:
        DEFAULT_TEMPORARY_FOLDER_NAMING.install(None)

    assert read_json(root_file)[KEY] == NEW


def test_a_name_already_there_is_never_written_over(root_file: Path, mocker: MockerFixture) -> None:
    """A root naming its folder keeps the name, whatever the default is here.

    **Test steps:**

    * settle the name of a root whose file names another folder
    * verify that name is answered and nothing was saved
    """
    write_json(root_file, TUTORIALS | {KEY: NEW})
    save = mocker.patch.object(RehurootFile, "save", autospec=True)

    assert settled_temporary_folder(root_file, ROOT).name == NEW
    save.assert_not_called()


def test_a_name_another_machine_writes_first_is_taken(root_file: Path, mocker: MockerFixture) -> None:
    """Two machines queuing the first copy at once end with one name: the save refused reads again and takes the
    other's.

    **Test steps:**

    * settle the name while another machine writes its own just before this one's save
    * verify the other's name is answered, the file keeps it, and one save was tried
    """
    tries = written_meanwhile(mocker, lambda _: void(write_json(root_file, TUTORIALS | {KEY: NEW})))

    settled = settled_temporary_folder(root_file, ROOT)

    assert (settled.name, settled.written) == (NEW, None)
    assert read_json(root_file)[KEY] == NEW
    assert tries == [1]


def test_a_file_another_machine_edits_otherwise_is_read_again_and_named(root_file: Path, mocker: MockerFixture) -> None:
    """Another machine's edit of something else is kept, and the name is written over it.

    **Test steps:**

    * settle the name while another machine relabels the root before the first save
    * verify the file has both
    """

    def relabel(attempt: int) -> None:
        """Relabel the root before the first save alone."""
        if attempt == 1:
            write_json(root_file, TUTORIALS | {"label": "Courses"})

    written_meanwhile(mocker, relabel)

    assert settled_temporary_folder(root_file, ROOT).name == DEFAULT_TEMPORARY_FOLDER
    assert read_json(root_file) == TUTORIALS | {"label": "Courses", KEY: DEFAULT_TEMPORARY_FOLDER}


def test_a_file_that_keeps_changing_is_given_up_on(root_file: Path, mocker: MockerFixture) -> None:
    """The name is tried for a few times, then refused rather than tried for forever.

    **Test steps:**

    * settle the name while another machine relabels the root before every save
    * verify it raises after the attempts allowed, and the file names no folder
    """
    tries = written_meanwhile(mocker, lambda n: void(write_json(root_file, TUTORIALS | {"label": str(n)})))

    with raises(RehurootChangedError):
        settled_temporary_folder(root_file, ROOT)

    assert len(tries) == SETTLE_ATTEMPTS
    assert KEY not in read_json(root_file)


@mark.parametrize(
    ("data", "said"),
    [
        param(TUTORIALS | {"id": str(uuid4())}, "another root's", id="another-root"),
        param(TUTORIALS | {KEY: "a/b"}, "Fix it in the Roots view", id="a-name-that-cannot-be"),
        param(TUTORIALS | {"format_version": 99}, "read-only", id="a-newer-file"),
    ],
)
def test_a_file_the_name_cannot_be_settled_in_is_refused_and_kept(root_file: Path, data: Any, said: str) -> None:
    """Nothing is written into another root's file, one storing a name this build refuses, or one a newer build wrote.

    **Test steps:**

    * settle the name against such a file
    * verify it is refused with the reason, and the file is as it was
    """
    write_json(root_file, data)

    with raises(ValueError, match=said):
        settled_temporary_folder(root_file, ROOT)

    assert read_json(root_file) == data


def test_reading_the_name_writes_nothing(root_file: Path) -> None:
    """A file naming no folder is read as that, and left alone.

    **Test steps:**

    * read the name of a root whose file names none
    * verify none is answered and the file is as it was
    """
    assert stored_temporary_folder(root_file, ROOT).temporary_folder is None
    assert read_json(root_file) == TUTORIALS


# endregion

# region what the folder holds


def test_a_folder_is_absent_empty_or_in_use(root: Path) -> None:
    """The folder never made, the one emptied by its last copy, and the one holding something are told apart.

    **Test steps:**

    * look at the folder before it is made, once made, and with a folder in it
    * verify each answer
    """
    assert temporary_folder_state(root, NEW) is TemporaryFolderState.ABSENT
    (root / NEW).mkdir()
    assert temporary_folder_state(root, NEW) is TemporaryFolderState.EMPTY
    (root / NEW / "Intro").mkdir()
    assert temporary_folder_state(root, NEW) is TemporaryFolderState.IN_USE


def test_a_root_that_does_not_answer_is_never_read_as_an_absent_folder(root: Path) -> None:
    """A share that is off would answer for its temporary folder as for one never made.

    **Test steps:**

    * look at the folder of a root that is not there
    * verify it raises
    """
    with raises(OSError):
        temporary_folder_state(root / "gone", NEW)


# endregion

# region renaming it


def renamed(root_file: Path, root: Path, name: str = NEW, coordinator: RenameCoordinator | None = None) -> RehurootFile:
    """Rename the root's temporary folder from the default's name.

    :param root_file: the root's ``.rehuroot``.
    :param root: the root's folder.
    :param name: the new name.
    :param coordinator: the barrier; a fresh one when ``None``.
    :returns: the file as written.
    """
    return rename_temporary_folder(
        root_file, ROOT, root, DEFAULT_TEMPORARY_FOLDER, name, coordinator or RenameCoordinator()
    )


def test_an_absent_folder_is_renamed_in_the_file_alone(root_file: Path, root: Path) -> None:
    """With no folder made yet, the name is the file's, and none is made.

    **Test steps:**

    * rename the folder of a root that has none
    * verify the file names it, the file handed over is the one written, and the root holds nothing
    """
    written = renamed(root_file, root)

    assert written.temporary_folder == NEW and not written.dirty
    assert read_json(root_file) == TUTORIALS | {KEY: NEW}
    assert not any(root.iterdir())


def test_an_empty_folder_is_renamed_with_the_file(root_file: Path, root: Path) -> None:
    """The folder its copies left empty takes the new name too.

    **Test steps:**

    * make the folder, and rename it
    * verify the folder has the new name alone and the file names it
    """
    (root / DEFAULT_TEMPORARY_FOLDER).mkdir()

    renamed(root_file, root)

    assert [entry.name for entry in root.iterdir()] == [NEW]
    assert read_json(root_file)[KEY] == NEW


def test_a_change_of_case_alone_renames_the_folder(root_file: Path, root: Path) -> None:
    """Where case folds the new name finds the folder itself, which is no clash.

    **Test steps:**

    * make the folder, and rename it to its own name in lower case
    * verify the folder is spelled so and the file names it
    """
    (root / DEFAULT_TEMPORARY_FOLDER).mkdir()
    name = DEFAULT_TEMPORARY_FOLDER.lower()

    renamed(root_file, root, name)

    assert [entry.name for entry in root.iterdir()] == [name]
    assert read_json(root_file)[KEY] == name


def test_a_folder_holding_something_is_not_renamed(root_file: Path, root: Path) -> None:
    """A copy staged there is found by the folder's name.

    **Test steps:**

    * put a folder in the temporary folder, and rename that
    * verify it is refused, the folder and the file as they were
    """
    (root / DEFAULT_TEMPORARY_FOLDER / "Intro").mkdir(parents=True)

    with raises(TemporaryFolderInUseError, match="not empty"):
        renamed(root_file, root)

    assert (root / DEFAULT_TEMPORARY_FOLDER / "Intro").is_dir()
    assert read_json(root_file) == TUTORIALS


def test_a_copy_staged_while_the_folder_was_renamed_gets_its_name_back(
    root_file: Path, root: Path, mocker: MockerFixture
) -> None:
    """Another machine waits for no barrier here: the copy it staged between the look and the rename was carried along,
    and is looked for under the old name.

    **Test steps:**

    * make the folder, and have another machine stage a copy in it just before it is renamed
    * rename it, and verify it is refused, the copy under the old name and the file as it was
    """
    (root / DEFAULT_TEMPORARY_FOLDER).mkdir()
    real = Path.rename

    def staged_before(path: Path, target: Path) -> Path:
        """Stage the copy before the first rename alone."""
        if path.name == DEFAULT_TEMPORARY_FOLDER:
            (path / "Intro").mkdir()
        return real(path, target)

    mocker.patch.object(Path, "rename", autospec=True, side_effect=staged_before)

    with raises(TemporaryFolderInUseError, match="not empty"):
        renamed(root_file, root)

    assert [entry.name for entry in root.iterdir()] == [DEFAULT_TEMPORARY_FOLDER]
    assert (root / DEFAULT_TEMPORARY_FOLDER / "Intro").is_dir()
    assert read_json(root_file) == TUTORIALS


@mark.parametrize("made", [param(True, id="folder-there"), param(False, id="folder-absent")])
def test_a_name_something_else_has_is_refused(root_file: Path, root: Path, made: bool) -> None:
    """A folder of records is never taken for the temporary one, whether or not that was ever made.

    **Test steps:**

    * make a folder under the new name, and rename the temporary one to it
    * verify it is refused, both folders and the file as they were
    """
    if made:
        (root / DEFAULT_TEMPORARY_FOLDER).mkdir()
    (root / NEW).mkdir()

    with raises(FileExistsError, match="already exists"):
        renamed(root_file, root)

    assert (root / DEFAULT_TEMPORARY_FOLDER).is_dir() is made
    assert read_json(root_file) == TUTORIALS


def test_a_case_only_name_found_where_the_folder_is_not_is_something_elses(
    root_file: Path, root: Path, mocker: MockerFixture
) -> None:
    """A name differing in case is the folder itself only when the disk says so: where case does not fold, it can be
    another folder.

    **Test steps:**

    * have the disk answer that the two names are two folders, and rename the folder to its name in lower case
    * verify it is refused; then the same with the folder itself gone meanwhile
    """
    (root / DEFAULT_TEMPORARY_FOLDER).mkdir()
    name = DEFAULT_TEMPORARY_FOLDER.lower()
    (root / name).mkdir(exist_ok=True)
    samefile = mocker.patch.object(Path, "samefile", autospec=True, return_value=False)

    with raises(FileExistsError):
        renamed(root_file, root, name)
    samefile.side_effect = FileNotFoundError
    with raises(FileExistsError):
        renamed(root_file, root, name)

    assert read_json(root_file) == TUTORIALS


def test_a_save_refused_has_the_folder_renamed_back(root_file: Path, root: Path, mocker: MockerFixture) -> None:
    """The folder and the file never disagree: a file changed meanwhile leaves both as they were.

    **Test steps:**

    * rename the folder while another machine relabels the root before the save
    * verify it is refused, the folder has its name back, and the file is the other machine's
    """
    (root / DEFAULT_TEMPORARY_FOLDER).mkdir()
    theirs = TUTORIALS | {"label": "Courses"}
    written_meanwhile(mocker, lambda _: void(write_json(root_file, theirs)))

    with raises(RehurootChangedError):
        renamed(root_file, root)

    assert [entry.name for entry in root.iterdir()] == [DEFAULT_TEMPORARY_FOLDER]
    assert read_json(root_file) == theirs


def test_a_folder_that_cannot_be_renamed_back_is_logged_and_the_refusal_heard(
    root_file: Path, root: Path, mocker: MockerFixture, caplog: Any
) -> None:
    """The refusal is what the caller is told; the folder left under the new name is in the log.

    **Test steps:**

    * refuse the save, and every rename but the first
    * verify the save's refusal is raised and the failed rename back is logged
    """
    (root / DEFAULT_TEMPORARY_FOLDER).mkdir()
    mocker.patch.object(RehurootFile, "save", autospec=True, side_effect=PermissionError("read-only"))
    mocker.patch.object(Path, "rename", autospec=True, side_effect=[None, OSError("in use")])

    with raises(PermissionError, match="read-only"):
        renamed(root_file, root)

    assert "in use" in caplog.text


def test_a_name_changed_elsewhere_since_it_was_shown_is_not_written_over(root_file: Path, root: Path) -> None:
    """An edit is made over the name shown; one another machine chose meanwhile is kept.

    **Test steps:**

    * name the folder otherwise in the file, then rename it from the default's name
    * verify it is refused and the file keeps its name
    """
    write_json(root_file, TUTORIALS | {KEY: "__THEIRS"})

    with raises(RehurootChangedError, match="renamed meanwhile"):
        renamed(root_file, root)

    assert read_json(root_file)[KEY] == "__THEIRS"


def test_a_name_that_cannot_be_one_is_refused_before_anything_is_read(root: Path) -> None:
    """The name is judged first.

    **Test steps:**

    * rename to a path, with no ``.rehuroot`` there
    * verify it is the name that is refused
    """
    with raises(ValueError):
        renamed(root / "gone.rehuroot", root, "a/b")


def test_a_rename_waits_for_whoever_is_making_a_staged_folder(root_file: Path, root: Path) -> None:
    """A move reads the name and makes its staged folder while holding the barrier, so the folder is never renamed
    between the two: the rename waits, then finds it in use.

    **Test steps:**

    * hold the barrier, and rename the folder on another thread
    * verify the file is not written while it is held; make a staged folder, and let go
    * verify the rename was refused and the staged folder is where it was made
    """
    coordinator = RenameCoordinator()
    held, answered = Event(), Event()
    raised: list[Exception] = []

    def rename() -> None:
        """Rename the folder once the barrier is held, keeping what it raises."""
        held.wait(SETTLE)
        try:
            renamed(root_file, root, coordinator=coordinator)
        except OSError as error:
            raised.append(error)
        answered.set()

    with running(rename):
        with coordinator.holding():
            held.set()
            assert not answered.wait(BRIEF)
            (root / DEFAULT_TEMPORARY_FOLDER / "Intro").mkdir(parents=True)
        assert answered.wait(SETTLE)

    assert [type(error) for error in raised] == [TemporaryFolderInUseError]
    assert (root / DEFAULT_TEMPORARY_FOLDER / "Intro").is_dir()
    assert read_json(root_file) == TUTORIALS


# endregion
