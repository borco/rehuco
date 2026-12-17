"""Tests for a move coming back after a crash inside the step that promotes its staged copy and detaches the original
(#737): before the reservation was cleared, after it, after the rename, partway through a file record's set -- each
read off the disk, and finished from there.

Split from :mod:`test_move_record_job_crash`, whose helpers are imported by name.
"""

import shutil
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock
from uuid import UUID

from freezegun.api import FrozenDateTimeFactory
from pytest import mark, raises
from pytest_mock import MockerFixture
from rehuco_core import (
    DEFAULT_TEMPORARY_FOLDER,
    REHUMOVE_SUFFIX,
    JobFailed,
    JobWaiting,
    LockHolder,
    MovePhase,
    MoveRecordJob,
    MoveReservation,
    MoveStep,
    PartialRenameError,
    RehuRenamer,
    RenameCoordinator,
    RenameYieldTimeout,
    VerifiedCopy,
    lock_path_for,
    read_rehumove,
)

from rehuco_core_tests.test_move_record_job import (  # noqa: F401  # pylint: disable=unused-import
    CONTENT,
    DESTINATION_ROOT,
    LOCKED_AT,
    NEW_NAME,
    SOURCE_ROOT,
    fixture_control,
    fixture_host,
    fixture_roots,
    make_record,
    mover,
    synchronous_threads,
    target_of,
)
from rehuco_core_tests.test_move_record_job_crash import Crash, crashing_run, make_file_record, restored_from
from rehuco_core_tests.test_move_record_job_staged import rehumoves


def crashed_promote(job: MoveRecordJob, control: MagicMock) -> dict[str, Any]:
    """Run ``job`` until a hook inside its promote crashes it, and give back the last state it handed over.

    :param job: the move, a hook set to crash it.
    :param control: the engine's face to it.
    :returns: the last state, the promote pending in it.
    """
    states = crashing_run(job, control, after=lambda: False)
    assert states[-1]["pending"]["step"] == MoveStep.PROMOTE.value
    return states[-1]


def crash_mid_set(mocker: MockerFixture, temporary: Path) -> None:
    """Crash a file record's promote at its second rename out of the temporary folder: its ``.rehu`` is renamed in
    first, the rest of its set still staged.

    :param mocker: pytest-mock fixture.
    :param temporary: the destination root's temporary folder.
    """
    rename = Path.rename
    renamed: list[Path] = []

    def crashing(path: Path, target: Any) -> Path:
        """Rename, crashing at the second rename out of the temporary folder."""
        if path.is_relative_to(temporary):
            if renamed:
                raise Crash
            renamed.append(path)
        return rename(path, target)

    mocker.patch.object(Path, "rename", autospec=True, side_effect=crashing)


def finished(roots: dict[UUID, Path], record: Path, job: MoveRecordJob) -> None:
    """Check a move finished: the record at its place, the original gone, nothing staged or reserved left.

    :param roots: the roots' folders.
    :param record: the original's ``.rehu``.
    :param job: the move.
    """
    assert (job.phase, job.pending) == (MovePhase.DONE, None)
    assert job.source is not None and job.source.is_file()
    assert job.origin == record
    assert not record.exists()
    assert rehumoves(roots[DESTINATION_ROOT]) == []
    assert not any((roots[DESTINATION_ROOT] / DEFAULT_TEMPORARY_FOLDER).iterdir())


@mark.parametrize("vacated", [False, True], ids=["before the vacate", "after the vacate"])
def test_a_crash_before_the_rename_promotes_the_copy_again(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture, vacated: bool
) -> None:
    """A crash before the copy was renamed in leaves it staged, its ``.rehumove`` taken already: it is written back,
    the place reserved again when it was cleared, and the promote taken again.

    **Test steps:**

    * move a folder record, crashing as its reservation is about to be cleared for the promote -- or right after
    * check the copy is still staged and the original whole
    * restore a job from the last state and run it
    * check it finished, nothing staged or reserved left
    """
    record = make_record(roots[SOURCE_ROOT])
    vacate = MoveReservation.vacate

    def crashing(reservation: MoveReservation, destination: Path, name: str) -> bool:
        """Crash as the reservation is cleared, or right after."""
        if vacated:
            vacate(reservation, destination, name)
        raise Crash

    mocker.patch.object(MoveReservation, "vacate", autospec=True, side_effect=crashing)
    state = crashed_promote(mover(record, host), control)
    mocker.stopall()

    (staged,) = (roots[DESTINATION_ROOT] / DEFAULT_TEMPORARY_FOLDER).iterdir()
    assert (staged / "content.zip").read_bytes() == CONTENT
    assert not (staged / REHUMOVE_SUFFIX).exists()
    assert record.is_file()
    restored = restored_from(state, host)
    assert restored.validate() is None
    restored.run(control)

    finished(roots, record, restored)
    assert (target_of(roots) / "content.zip").read_bytes() == CONTENT


def test_a_crash_after_the_rename_finishes_the_detach_of_an_identical_original(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A crash between the copy renamed in and the original's ``.rehu`` removed leaves the record in two places: the
    original, the same bytes as the copy's, is detached, and the move goes on to its cleanup.

    **Test steps:**

    * move a folder record, crashing as the original's ``.rehu`` is about to be removed
    * check the record is at its place and still where it was
    * restore a job from the last state and run it
    * check it finished
    """
    record = make_record(roots[SOURCE_ROOT])
    mocker.patch.object(VerifiedCopy, "remove_record", side_effect=Crash)
    state = crashed_promote(mover(record, host), control)
    mocker.stopall()

    assert (target_of(roots) / "info.rehu").is_file()
    assert record.is_file()
    restored = restored_from(state, host)
    restored.run(control)

    finished(roots, record, restored)
    assert restored.source == target_of(roots) / "info.rehu"


def test_a_crash_after_the_rename_beside_an_original_that_differs_removes_nothing(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """The original changed since -- edited by hand while the app was down -- is not the copy: the move fails naming
    both places, and removes neither.

    **Test steps:**

    * move a folder record, crashing as the original's ``.rehu`` is about to be removed, and change the original
    * restore a job from the last state and run it
    * check it failed naming both, and both records are whole
    """
    record = make_record(roots[SOURCE_ROOT])
    mocker.patch.object(VerifiedCopy, "remove_record", side_effect=Crash)
    state = crashed_promote(mover(record, host), control)
    mocker.stopall()
    record.write_text('{"edited": true}')

    with raises(JobFailed, match="the two differ") as failed:
        restored_from(state, host).run(control)

    assert str(target_of(roots)) in str(failed.value) and str(record.parent) in str(failed.value)
    assert record.read_text() == '{"edited": true}'
    assert (target_of(roots) / "info.rehu").read_text() == "{}"


def test_a_crash_after_the_rename_with_the_copy_gone_too_says_it_is_lost(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """With neither the staged folder nor the record at its place there is no copy to go on from: the move fails
    saying so, and the original is left.

    **Test steps:**

    * move a folder record, crashing as the original's ``.rehu`` is about to be removed, then delete the copy by hand
    * restore a job from the last state and run it
    * check it failed saying where the copy is not, and the original is whole
    """
    record = make_record(roots[SOURCE_ROOT])
    mocker.patch.object(VerifiedCopy, "remove_record", side_effect=Crash)
    state = crashed_promote(mover(record, host), control)
    mocker.stopall()
    shutil.rmtree(target_of(roots))

    with raises(JobFailed, match="neither in"):
        restored_from(state, host).run(control)

    assert record.is_file()


def test_a_crash_partway_through_a_file_record_s_set_finishes_the_set(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A file record's set is renamed in its ``.rehu`` first: a crash after it leaves the rest staged, and the move
    renames the rest in, then detaches the original.

    **Test steps:**

    * move a file record, crashing at the second rename out of its staged folder
    * check its ``.rehu`` is at its place and its content file still staged
    * restore a job from the last state and run it
    * check it finished, the content file at its place under the new name
    """
    record = make_file_record(roots[SOURCE_ROOT])
    temporary = roots[DESTINATION_ROOT] / DEFAULT_TEMPORARY_FOLDER
    crash_mid_set(mocker, temporary)
    state = crashed_promote(mover(record, host), control)
    mocker.stopall()

    place = target_of(roots).parent
    (staged,) = temporary.iterdir()
    assert (place / f"{NEW_NAME}.rehu").is_file()
    assert (staged / f"{NEW_NAME}.zip").is_file()
    restored = restored_from(state, host)
    restored.run(control)

    finished(roots, record, restored)
    assert (place / f"{NEW_NAME}.zip").read_bytes() == CONTENT


def test_a_half_moved_set_whose_next_name_was_taken_meanwhile_moves_no_more(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A set half moved is finished only into names still free: one taken since the crash fails the move, naming it,
    and nothing more is moved -- the file there is left as found, the rest still staged.

    **Test steps:**

    * move a file record, crashing at the second rename out of its staged folder, then put a file by hand at the name
      its content file takes
    * restore a job from the last state and run it
    * check it failed naming the file, the file put there is as written, and the content file is still staged
    """
    record = make_file_record(roots[SOURCE_ROOT])
    temporary = roots[DESTINATION_ROOT] / DEFAULT_TEMPORARY_FOLDER
    crash_mid_set(mocker, temporary)
    state = crashed_promote(mover(record, host), control)
    mocker.stopall()
    theirs = target_of(roots).parent / f"{NEW_NAME}.zip"
    theirs.write_bytes(b"theirs")

    with raises(JobFailed, match="taken"):
        restored_from(state, host).run(control)

    (staged,) = temporary.iterdir()
    assert theirs.read_bytes() == b"theirs"
    assert (staged / f"{NEW_NAME}.zip").read_bytes() == CONTENT


# region what the promote leaves when it fails


def test_an_original_that_will_not_go_takes_the_promoted_copy_back(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """An original's ``.rehu`` that refuses to go after the copy was renamed in must not leave the record in two places:
    the copy goes back to its staged folder, its token written back, nothing pending, and a retry promotes it again.

    **Test steps:**

    * move a folder record, making the removal of the original's record refuse once
    * check the move failed, the original is whole, the place holds nothing, the copy is staged with its token, and
      no step is pending
    * retry it, and check it finished
    """
    record = make_record(roots[SOURCE_ROOT])
    mocker.patch.object(VerifiedCopy, "remove_record", side_effect=PermissionError(13, "Access is denied"))
    job = mover(record, host)

    with raises(PermissionError):
        job.run(control)
    mocker.stopall()

    (staged,) = (roots[DESTINATION_ROOT] / DEFAULT_TEMPORARY_FOLDER).iterdir()
    holder = read_rehumove(staged / REHUMOVE_SUFFIX)
    assert record.is_file()
    assert not target_of(roots).exists()
    assert (staged / "content.zip").read_bytes() == CONTENT
    assert holder is not None and holder.staged == staged.name
    assert job.pending is None
    job.reset()
    job.run(control)
    finished(roots, record, job)


def test_a_file_set_the_promote_left_split_keeps_its_step_pending(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A file set whose rename failed part-way and could not be rolled back is in two places: the promote stays
    pending, for the disk to be read before anything else is done, and the staged copy is left.

    **Test steps:**

    * move a file record, making its set's rename fail as split
    * check the move failed with the promote still pending, and the staged copy is still there
    """
    record = make_file_record(roots[SOURCE_ROOT])
    mocker.patch.object(RehuRenamer, "rename", autospec=True, side_effect=PartialRenameError("split"))
    job = mover(record, host)

    with raises(PartialRenameError):
        job.run(control)

    assert job.pending is not None and job.pending.step is MoveStep.PROMOTE
    (staged,) = (roots[DESTINATION_ROOT] / DEFAULT_TEMPORARY_FOLDER).iterdir()
    assert (staged / f"{NEW_NAME}.zip").read_bytes() == CONTENT


# endregion

# region the detach a crash left half made


def test_a_promote_left_made_by_a_crash_is_finished_when_the_move_is_given_up(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """Past the promote the copy is the record: a move given up on while idle reads the disk first, finishes the
    detach, and removes what is left of the original.

    **Test steps:**

    * move a folder record, crashing as the original's ``.rehu`` is about to be removed
    * restore a job from the last state and give it up while idle
    * check it finished
    """
    record = make_record(roots[SOURCE_ROOT])
    mocker.patch.object(VerifiedCopy, "remove_record", side_effect=Crash)
    state = crashed_promote(mover(record, host), control)
    mocker.stopall()
    synchronous_threads(mocker)
    restored = restored_from(state, host)

    restored.abandon()

    finished(roots, record, restored)


def test_everyone_holding_the_original_follows_a_detach_finished_after_a_crash(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """The detach a crash left to finish is a step of the rename barrier as the promote is: whoever holds the original's
    path -- a document opened again at start-up -- follows it to the copy.

    **Test steps:**

    * move a folder record, crashing as the original's ``.rehu`` is about to be removed
    * track the original's record through a coordinator, and restore a job from the last state with it
    * run it, and check the tracked path is the record at its place
    """
    record = make_record(roots[SOURCE_ROOT])
    mocker.patch.object(VerifiedCopy, "remove_record", side_effect=Crash)
    state = crashed_promote(mover(record, host), control)
    mocker.stopall()
    coordinator = RenameCoordinator()
    location = coordinator.track(record)
    restored = mover(None, host, coordinator=coordinator)
    restored.restore_state(state)

    restored.run(control)

    assert location.path == target_of(roots) / "info.rehu"


def test_a_detach_finished_after_a_crash_waits_for_the_original_s_lock(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture, freezer: FrozenDateTimeFactory
) -> None:
    """An original being written -- its lock held, here or on another machine -- is not detached under its writer: the
    move waits, the step still pending, the original whole.

    **Test steps:**

    * move a folder record, crashing as the original's ``.rehu`` is about to be removed
    * freeze the clock at the lock's time, and write a lock beside the original naming another machine
    * restore a job from the last state and run it
    * check it waits saying the record is locked, the original is whole, and the promote is still pending
    """
    record = make_record(roots[SOURCE_ROOT])
    mocker.patch.object(VerifiedCopy, "remove_record", side_effect=Crash)
    state = crashed_promote(mover(record, host), control)
    mocker.stopall()
    freezer.move_to(LOCKED_AT)
    lock_path_for(record).write_text(
        LockHolder("bob", "elsewhere", 4242, "rehuco-agent", LOCKED_AT).text(), encoding="utf-8"
    )
    restored = restored_from(state, host)

    with raises(JobWaiting, match="locked"):
        restored.run(control)

    assert record.is_file()
    assert restored.pending is not None and restored.pending.step is MoveStep.PROMOTE


def test_a_detach_finished_after_a_crash_waits_for_the_original_s_readers(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """An original whose readers do not let go in time is not detached under them: the move waits, the step still
    pending, the original whole.

    **Test steps:**

    * move a folder record, crashing as the original's ``.rehu`` is about to be removed
    * restore a job from the last state, and run it with the rename barrier giving up on the readers
    * check it waits, the original is whole, and the promote is still pending
    """
    record = make_record(roots[SOURCE_ROOT])
    mocker.patch.object(VerifiedCopy, "remove_record", side_effect=Crash)
    state = crashed_promote(mover(record, host), control)
    mocker.stopall()
    restored = restored_from(state, host)
    mocker.patch.object(RenameCoordinator, "run", autospec=True, side_effect=RenameYieldTimeout("readers busy"))

    with raises(JobWaiting, match="readers busy"):
        restored.run(control)

    assert record.is_file()
    assert restored.pending is not None and restored.pending.step is MoveStep.PROMOTE


def test_a_detach_after_a_crash_whose_original_will_not_go_keeps_the_promote_pending(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """An original that still refuses to go when the detach is finished after a crash fails the run with that
    refusal, the promote still pending for the next one to read off the disk.

    **Test steps:**

    * move a folder record, crashing as the original's ``.rehu`` is about to be removed
    * restore a job from the last state, and run it with removing the original refused
    * check it failed with that, the original and the promoted copy are whole, and the promote is still pending
    """
    record = make_record(roots[SOURCE_ROOT])
    mocker.patch.object(VerifiedCopy, "remove_record", side_effect=Crash)
    state = crashed_promote(mover(record, host), control)
    mocker.stopall()
    restored = restored_from(state, host)
    mocker.patch("rehuco_core.move_promote.remove_file", side_effect=PermissionError(13, "Access is denied"))

    with raises(PermissionError):
        restored.run(control)

    assert record.is_file()
    assert (target_of(roots) / "content.zip").read_bytes() == CONTENT
    assert restored.pending is not None and restored.pending.step is MoveStep.PROMOTE


# endregion
