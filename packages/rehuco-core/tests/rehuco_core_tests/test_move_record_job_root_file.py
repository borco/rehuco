"""Tests for a copying move naming its root's temporary folder in the ``.rehuroot`` (#739): written as it is queued,
failed at once when it cannot be, and read from that file again by each run, so a move resumed with its catalog closed
still finds its copy.

The fixtures and helpers of :mod:`test_move_record_job` and its siblings are imported by name.
"""

from pathlib import Path, PurePosixPath
from queue import Queue
from threading import Thread
from time import sleep
from typing import Final
from unittest.mock import MagicMock
from uuid import UUID

from pytest import LogCaptureFixture, fixture, mark, param, raises
from pytest_mock import MockerFixture
from rehuco_core import (
    DEFAULT_TEMPORARY_FOLDER,
    BucketChain,
    JobFailed,
    JobWaiting,
    MovePhase,
    RehumoveHolder,
    RehurootChangedError,
    RehurootFile,
    RenameCoordinator,
    StagedCopy,
    TemporaryFolderInUseError,
    rename_temporary_folder,
)
from rehuco_core.move_record_state import STATE_ROOT_FILE_KEY
from rehuco_core.record_move_host import DESTINATION_UNMAPPED_REASON

from rehuco_core_tests.concurrency import BRIEF, SETTLE
from rehuco_core_tests.test_move_record_job import (  # noqa: F401  # pylint: disable=unused-import
    CONTENT,
    DESTINATION_ROOT,
    SOURCE_ROOT,
    fixture_control,
    fixture_host,
    fixture_roots,
    holds_nothing,
    make_record,
    mover,
    synchronous_threads,
    target_of,
)
from rehuco_core_tests.test_move_record_job_crash import crashing_run, restored_from
from rehuco_core_tests.test_move_record_job_offline import GONE_AWAY, failing_after, going_away
from rehuco_core_tests.test_move_record_job_reserve import queued
from rehuco_core_tests.test_rehuroot_file import TUTORIALS, read_json, write_json

KEY: Final = "temporary_folder"
CUSTOM: Final = "__STAGING"
NAMELESS: Final = TUTORIALS | {"id": str(DESTINATION_ROOT)}
NAMED: Final = NAMELESS | {KEY: CUSTOM}


@fixture(name="root_file")
def fixture_root_file(tmp_path: Path, host: MagicMock) -> Path:
    """The destination root's ``.rehuroot``, naming no temporary folder, known to the host.

    :param tmp_path: pytest's folder.
    :param host: the host.
    :returns: the file.
    """
    path = write_json(tmp_path / "library.rehuroot", NAMELESS)
    host.root_file.side_effect = {DESTINATION_ROOT: path}.get
    return path


# region named as it is queued


def test_a_copy_queued_into_a_root_naming_no_folder_names_it(
    roots: dict[UUID, Path], host: MagicMock, root_file: Path
) -> None:
    """The name is in the root's file before anything is staged, and whoever holds the file open is told.

    **Test steps:**

    * reserve a copy's place and name its root's folder, as the agent does when it queues it
    * check the file names the default, the host was handed the file written, and nothing was staged yet
    """
    job = mover(make_record(roots[SOURCE_ROOT]), host)
    queued(job)

    assert job.name_queued() is None

    assert read_json(root_file) == NAMELESS | {KEY: DEFAULT_TEMPORARY_FOLDER}
    written = host.root_file_written.call_args.args[0]
    assert (written.path, written.temporary_folder) == (root_file, DEFAULT_TEMPORARY_FOLDER)
    assert not (roots[DESTINATION_ROOT] / DEFAULT_TEMPORARY_FOLDER).exists()


def test_a_rename_names_nothing(roots: dict[UUID, Path], host: MagicMock, root_file: Path) -> None:
    """A move that only renames stages nothing, so its root's file is not written for it.

    **Test steps:**

    * name the folder for a move holding no staged copy
    * check the file is as it was and the host was told nothing
    """
    assert mover(make_record(roots[SOURCE_ROOT]), host).name_queued() is None

    assert read_json(root_file) == NAMELESS
    host.root_file_written.assert_not_called()


def test_a_file_that_cannot_be_written_refuses_the_copy_and_a_retry_goes_on(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, root_file: Path, mocker: MockerFixture
) -> None:
    """A name no other machine can learn is never staged under: the copy keeps its place, stages nothing, and goes on
    once the file can be written.

    **Test steps:**

    * reserve a copy's place, refuse the file's write, and name the folder; then run the copy
    * check both say why, the reservation is kept and nothing is staged
    * let the file be written, and run the copy again
    * check the record moved and the file names the folder
    """
    job = mover(make_record(roots[SOURCE_ROOT]), host)
    queued(job)
    save = mocker.patch.object(RehurootFile, "save", autospec=True, side_effect=PermissionError("access denied"))

    reason = job.name_queued()
    with raises(JobFailed, match="where to stage the copy.*access denied"):
        job.run(control)

    assert reason is not None and "access denied" in reason
    assert job.reservation is not None
    assert not (roots[DESTINATION_ROOT] / DEFAULT_TEMPORARY_FOLDER).exists()

    mocker.stop(save)
    job.reset()
    job.run(control)

    assert (target_of(roots) / "content.zip").read_bytes() == CONTENT
    assert read_json(root_file)[KEY] == DEFAULT_TEMPORARY_FOLDER


@mark.parametrize("broken", [param(True, id="unreadable"), param(False, id="readable")])
def test_clearing_a_copy_that_never_started_gives_its_place_back(
    roots: dict[UUID, Path], host: MagicMock, root_file: Path, mocker: MockerFixture, broken: bool
) -> None:
    """A copy refused because its root's file cannot be read staged nothing, so clearing it leaves no reservation
    behind for every machine to meet.

    **Test steps:**

    * reserve a copy's place, break the root's file or not, and name the folder
    * clear the move, and check its place is free
    """
    synchronous_threads(mocker)
    job = mover(make_record(roots[SOURCE_ROOT]), host)
    queued(job)
    if broken:
        root_file.write_text("{ broken", encoding="utf-8")
    assert (job.name_queued() is not None) is broken
    assert target_of(roots).exists()

    job.release()

    assert not target_of(roots).exists()


# endregion

# region its share going off


@mark.parametrize("queued_first", [param(True, id="running"), param(False, id="starting")])
def test_a_root_s_file_that_does_not_answer_with_its_share_is_waited_for(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    roots: dict[UUID, Path],
    host: MagicMock,
    control: MagicMock,
    root_file: Path,
    mocker: MockerFixture,
    queued_first: bool,
) -> None:
    """With the destination's share off, its root's file does not answer either: the copy waits for both, as it does
    for the share alone, rather than failing.

    **Test steps:**

    * start a copy, its root's file not answering from the moment it is asked, or as the staged folder is made
    * check it waits, its place kept
    * have the share answer again, the file still not, and check it fails
    """
    del root_file
    job = mover(make_record(roots[SOURCE_ROOT]), host, check_source=False)
    queued(job)
    assert job.name_queued() is None
    away = going_away(mocker)
    real = RehurootFile.load

    def goes_off() -> None:
        """Take the destination's share away."""
        away.append(roots[DESTINATION_ROOT])

    load = mocker.patch.object(
        RehurootFile, "load", side_effect=failing_after(real, 1 if queued_first else 0, GONE_AWAY, goes_off)
    )

    with raises(JobWaiting):
        job.run(control)
    assert job.reservation is not None

    away.clear()
    load.side_effect = GONE_AWAY
    with raises(JobFailed, match="where to stage the copy"):
        job.run(control)


def test_a_promote_left_unsettled_waits_for_its_root_s_file(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, root_file: Path, mocker: MockerFixture
) -> None:
    """A move restored with its promotion unsettled asks the root's file where the copy is, and waits with its share.

    **Test steps:**

    * crash a copy at its promotion and restore it
    * run it with the destination's share off, its root's file not answering, and check it waits
    """
    write_json(root_file, NAMED)
    job = mover(make_record(roots[SOURCE_ROOT]), host, check_source=False)
    state = crashing_run(job, control, after=lambda: job.pending is not None)[-1]
    restored = restored_from(state, host)
    going_away(mocker).append(roots[DESTINATION_ROOT])
    mocker.patch.object(RehurootFile, "load", side_effect=GONE_AWAY)

    with raises(JobWaiting):
        restored.run(control)


# endregion

# region found again by it


def test_a_copy_stages_under_the_name_its_root_s_file_has_now(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, root_file: Path
) -> None:
    """A folder renamed while the move waited is the one staged in, whatever the open catalog last read.

    **Test steps:**

    * queue a copy, rename the folder in the file, and crash the copy once it wrote its first bytes
    * check it is staged under the new name alone
    """
    job = mover(make_record(roots[SOURCE_ROOT]), host, check_source=False)
    queued(job)
    assert job.name_queued() is None
    write_json(root_file, NAMED)

    crashing_run(job, control)

    assert len(list((roots[DESTINATION_ROOT] / CUSTOM).iterdir())) == 1
    assert not (roots[DESTINATION_ROOT] / DEFAULT_TEMPORARY_FOLDER).exists()


def test_a_copy_restored_with_no_catalog_open_finds_what_it_staged(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, root_file: Path
) -> None:
    """The saved move says where its root's file is, so a restart before the catalog opens goes on with the copy under
    a name that is not the default.

    **Test steps:**

    * crash a copy staged under a custom name, and restore it with the host knowing neither the file nor the name
    * check the state holds the file's path and never the name
    * run it, and check the record moved, nothing staged was left, and no folder was made under the default's name
    """
    write_json(root_file, NAMED)
    states = crashing_run(mover(make_record(roots[SOURCE_ROOT]), host, check_source=False), control)
    host.root_file.side_effect = None
    host.temporary_folder.return_value = None

    assert states[-1][STATE_ROOT_FILE_KEY] == str(root_file)
    assert CUSTOM not in str(states[-1])
    restored_from(states[-1], host).run(control)

    assert (target_of(roots) / "content.zip").read_bytes() == CONTENT
    assert not any((roots[DESTINATION_ROOT] / CUSTOM).iterdir())
    assert not (roots[DESTINATION_ROOT] / DEFAULT_TEMPORARY_FOLDER).exists()


def test_a_canceled_copy_is_taken_back_from_where_its_root_s_file_says(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, root_file: Path, mocker: MockerFixture
) -> None:
    """Giving a restored copy up removes what it staged, under the name the file has.

    **Test steps:**

    * crash a copy staged under a custom name, restore it with no catalog open, and give it up while idle
    * check nothing is left staged, nor at its place
    """
    synchronous_threads(mocker)
    write_json(root_file, NAMED)
    states = crashing_run(mover(make_record(roots[SOURCE_ROOT]), host, check_source=False), control)
    host.root_file.side_effect = None
    host.temporary_folder.return_value = None

    restored_from(states[-1], host).abandon()

    assert not any((roots[DESTINATION_ROOT] / CUSTOM).iterdir())
    assert not target_of(roots).exists()


@mark.parametrize("copied", [param(True, id="copied"), param(False, id="hardly-started")])
def test_a_canceled_copy_whose_folder_cannot_be_known_is_left_where_it_is(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    roots: dict[UUID, Path],
    host: MagicMock,
    control: MagicMock,
    root_file: Path,
    mocker: MockerFixture,
    caplog: LogCaptureFixture,
    copied: bool,
) -> None:
    """With the root's file unreadable, a copy is never looked for, nor taken back, under a guessed name.

    **Test steps:**

    * crash a copy staged under a custom name, before its journal was kept or once it was all copied; restore it,
      remove the root's file, and give the copy up
    * check the staged copy is whole and the log says it was left, its place kept beside a copy known of
    * put the file back and give the copy up again, and check the one known of is gone
    """
    synchronous_threads(mocker)
    write_json(root_file, NAMED)
    job = mover(make_record(roots[SOURCE_ROOT]), host, check_source=False)
    queued(job)
    after = (lambda: job.phase is MovePhase.TARGET) if copied else None
    state = crashing_run(job, control, after=after)[-1]
    root_file.unlink()
    restored = restored_from(state, host)

    restored.abandon()

    assert len(list((roots[DESTINATION_ROOT] / CUSTOM).iterdir())) == 1
    assert "left in place" in caplog.text
    assert target_of(roots).exists() is copied

    write_json(root_file, NAMED)
    restored.abandon()

    assert not any((roots[DESTINATION_ROOT] / CUSTOM).iterdir())
    assert not target_of(roots).exists()


def test_a_promoted_copy_whose_root_is_no_longer_mapped_says_so(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, root_file: Path
) -> None:
    """With the destination's root unmapped the disk cannot say whether the promotion was made, so the missing original
    is not called gone: the mapping is what is missing.

    **Test steps:**

    * crash a copy at its promotion, restore it, remove the original and unmap the destination root
    * check why the move cannot start
    """
    write_json(root_file, NAMED)
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host, check_source=False)
    state = crashing_run(job, control, after=lambda: job.pending is not None)[-1]
    restored = restored_from(state, host)
    record.unlink()
    host.root_folder.side_effect = {SOURCE_ROOT: roots[SOURCE_ROOT]}.get

    assert restored.validate() == DESTINATION_UNMAPPED_REASON


def test_a_file_unreadable_for_a_while_does_not_lose_the_name_read_before(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, root_file: Path, mocker: MockerFixture
) -> None:
    """A folder holding a copy is never renamed, so the name last read still finds it.

    **Test steps:**

    * crash a copy staged under a custom name, remove the root's file, and give the same copy up
    * check nothing is left staged
    """
    synchronous_threads(mocker)
    write_json(root_file, NAMED)
    job = mover(make_record(roots[SOURCE_ROOT]), host, check_source=False)
    crashing_run(job, control)
    root_file.unlink()

    job.abandon()

    assert not any((roots[DESTINATION_ROOT] / CUSTOM).iterdir())


# endregion

# region made under the barrier


def test_the_folder_is_not_renamed_while_a_copy_makes_its_staged_one(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, root_file: Path, mocker: MockerFixture
) -> None:
    """The copy reads the name and makes its staged folder under one hold of the rename barrier, so a rename asked
    between the two waits, then finds the folder in use; the copy finishes under the name it read.

    **Test steps:**

    * run a copy, and as it is about to make its staged folder ask for a rename on another thread
    * check the rename does not end while the folder is being made, and is refused once it was
    * check the record moved, and the folder and the file keep their name
    """
    root, coordinator = roots[DESTINATION_ROOT], RenameCoordinator()
    job = mover(make_record(roots[SOURCE_ROOT]), host, coordinator=coordinator)
    queued(job)
    assert job.name_queued() is None
    ended: Queue[Exception | None] = Queue()
    made: list[bool] = []
    real = StagedCopy.make

    def rename() -> None:
        """Rename the folder, keeping what came of it."""
        try:
            rename_temporary_folder(root_file, DESTINATION_ROOT, root, DEFAULT_TEMPORARY_FOLDER, CUSTOM, coordinator)
            ended.put(None)
        except (OSError, RehurootChangedError) as error:
            ended.put(error)

    def asked_meanwhile(staged: StagedCopy, temporary: Path, holder: RehumoveHolder) -> None:
        """Ask for the rename, give it time to go through if it could, and make the folder."""
        Thread(target=rename, daemon=True).start()
        sleep(BRIEF)
        made.append(ended.empty())
        real(staged, temporary, holder)

    mocker.patch.object(StagedCopy, "make", autospec=True, side_effect=asked_meanwhile)

    job.run(control)

    assert made == [True]
    assert isinstance(ended.get(timeout=SETTLE), TemporaryFolderInUseError)
    assert (target_of(roots) / "content.zip").read_bytes() == CONTENT
    assert [entry.name for entry in root.iterdir() if entry.name.startswith("__")] == [DEFAULT_TEMPORARY_FOLDER]
    assert read_json(root_file)[KEY] == DEFAULT_TEMPORARY_FOLDER


# endregion

# region passed over by a split


def test_a_split_is_not_made_while_the_folder_to_pass_over_is_unknown(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, root_file: Path, mocker: MockerFixture
) -> None:
    """A split of the root's top could take the temporary folder for a record's, so with the root's file unreadable it
    is refused, even when the open catalog names one: another machine may have renamed it since.

    **Test steps:**

    * run a move in its split phase with the root's file gone and the host naming the default
    * with the destination's share off too, check it waits instead
    * check it fails, nothing split; then put the file back, naming another folder, and run it again
    * check the splitter was handed that folder
    """
    splitter = mocker.patch("rehuco_core.move_record_job.move_splitter")
    mocker.patch("rehuco_core.move_record_job.settle_chain")
    root_file.unlink()
    host.temporary_folder.return_value = DEFAULT_TEMPORARY_FOLDER
    job = mover(make_record(roots[SOURCE_ROOT]), host, coordinator=RenameCoordinator())
    job.phase = MovePhase.SPLIT
    job.chains = (BucketChain(PurePosixPath("Smith"), ("i",)),)

    away = going_away(mocker)
    away.append(roots[DESTINATION_ROOT])
    with raises(JobWaiting):
        job.run(control)
    away.clear()

    with raises(JobFailed, match="was not split"):
        job.run(control)
    splitter.assert_not_called()

    write_json(root_file, NAMED)
    job.run(control)

    assert splitter.call_args.args[2] == CUSTOM


# endregion
