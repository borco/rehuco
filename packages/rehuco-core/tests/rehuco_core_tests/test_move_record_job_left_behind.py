"""Tests for what a move leaves behind (#743): a cancel or a change of destination removes only what the move put on the
disk, and whatever stays -- someone else's file, a folder in use, a copy whose share is away -- is said on its row.

The fixtures of :mod:`test_move_record_job` and its siblings are imported by name.
"""

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock
from uuid import UUID

from borco_core import Presence, remove_folder
from pytest import mark, raises
from pytest_mock import MockerFixture
from rehuco_core import (
    BUCKETS_MARKER,
    DEFAULT_TEMPORARY_FOLDER,
    REHUMOVE_SUFFIX,
    JobCanceled,
    JobFailed,
    MoveMode,
    MovePhase,
    MoveRecordJob,
    Redirected,
)
from rehuco_core.move_left_behind import LeftBehind
from rehuco_core.verified_copy import remove_leftovers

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
    staged_of,
    synchronous_threads,
    target_of,
)
from rehuco_core_tests.test_move_record_job_buckets import LAYOUT, bucketed_mover
from rehuco_core_tests.test_move_record_job_crash import crashing_run, make_file_record, restored_from
from rehuco_core_tests.test_move_record_job_redirect import paused_in, place, saved


def copied(roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture) -> MoveRecordJob:
    """A folder record's move paused with its copy made.

    :param roots: the roots' folders.
    :param host: what the app lends a move.
    :param control: the engine's face to it.
    :param mocker: pytest-mock fixture; threads of the move's own run where they are started.
    :returns: the move.
    """
    synchronous_threads(mocker)
    job = mover(make_record(roots[SOURCE_ROOT]), host)
    paused_in(job, control, MovePhase.TARGET)
    return job


# region canceled


@mark.parametrize("where", ["reserved", "staged", "in a folder of the copy"])
def test_a_cancel_leaves_what_someone_else_put_there_and_says_so(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture, where: str
) -> None:
    """A file the move did not write stays, with the folder holding it, and the row names that folder once; everything
    the move made is gone.

    **Test steps:**

    * pause a move with its copy made, and put a file, and a ``.DS_Store``, in the folder it reserved, the one its
      copy is in, or a folder of the copy
    * cancel it
    * check nothing else is left, no ``.rehumove`` either, the folder is named once, for the file alone, and the
      original is whole
    """
    synchronous_threads(mocker)
    record = make_record(roots[SOURCE_ROOT])
    (record.parent / "sub").mkdir()
    (record.parent / "sub" / "extra.zip").write_bytes(CONTENT)
    job = mover(record, host, check_source=False, create_if_missing=True)
    paused_in(job, control, MovePhase.TARGET)
    holder = {"reserved": target_of(roots), "staged": staged_of(roots)}.get(where, staged_of(roots) / "sub")
    for name in (".DS_Store", "theirs.txt"):
        (holder / name).write_text("x")

    job.abandon()

    left = {path for path in roots[DESTINATION_ROOT].rglob("*") if path.is_file()}
    assert left == {holder / ".DS_Store", holder / "theirs.txt"}
    assert [item.path for item in job.left] == [str(holder)]
    assert job.left_behind == f"left behind: {holder} (holds theirs.txt, which this move did not put there)"
    assert (record.parent / "content.zip").read_bytes() == CONTENT


def test_a_cancel_takes_the_files_an_operating_system_dropped(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A ``.DS_Store`` keeps no folder: it goes with the folder it was dropped in, and nothing is said.

    **Test steps:**

    * pause a move with its copy made, and put a ``.DS_Store`` in every folder it made
    * cancel it
    * check the destination root holds nothing, and the move left nothing to say
    """
    job = copied(roots, host, control, mocker)
    for folder in (staged_of(roots), target_of(roots), target_of(roots).parent):
        (folder / ".DS_Store").write_bytes(b"x")

    job.abandon()

    assert holds_nothing(roots[DESTINATION_ROOT])
    assert job.left_behind is None


def test_a_stranger_the_user_s_patterns_name_is_no_trash(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """What the user leaves out of a record's content is still someone's file in a folder the move made.

    **Test steps:**

    * pause a move whose settings leave out ``*.txt``, and put such a file in the folder it reserved
    * cancel it, and check the file is there and said
    """
    synchronous_threads(mocker)
    job = mover(make_record(roots[SOURCE_ROOT]), host, excluded_patterns=("*.txt",))
    paused_in(job, control, MovePhase.TARGET)
    (target_of(roots) / "notes.txt").write_text("x")

    job.abandon()

    assert (target_of(roots) / "notes.txt").is_file()
    assert [item.path for item in job.left] == [str(target_of(roots))]


def test_a_file_named_as_one_of_the_original_s_is_not_the_move_s(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """Only a crash leaves files the move wrote and did not note, so without one a name proves nothing.

    **Test steps:**

    * pause a move with its copy made, then add a file to the original and another of that name to the staged folder
    * cancel it, and check that other file alone is left there and said
    """
    job = copied(roots, host, control, mocker)
    assert job.source is not None
    (job.source.parent / "cover.jpg").write_text("ours")
    (staged_of(roots) / "cover.jpg").write_text("theirs")

    job.abandon()

    assert [path.read_text() for path in staged_of(roots).iterdir()] == ["theirs"]
    assert [item.path for item in job.left] == [str(staged_of(roots))]


def test_a_cancel_with_a_crash_s_step_unsettled_says_what_stays(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """While the disk cannot say whether the last step was taken, nothing is removed, and the row says so.

    **Test steps:**

    * crash a move as its last step is written down, and restore it with its destination not answering
    * cancel it, and check the copy is there and named as left
    """
    synchronous_threads(mocker)
    job = mover(make_record(roots[SOURCE_ROOT]), host)
    states = crashing_run(job, control, after=lambda: job.pending is not None)
    restored = restored_from(states[-1], host)
    mocker.patch("rehuco_core.move_record_job.presence_of", return_value=Presence.OFFLINE)

    restored.abandon()

    assert (staged_of(roots) / "content.zip").is_file()
    assert [item.path for item in restored.left] == [str(staged_of(roots))]


def test_a_root_unmapped_as_the_copy_is_taken_back_is_said(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A root unmapped between the look at it and the removal leaves the copy, and the row says so.

    **Test steps:**

    * pause a move with its copy made, and cancel it with its root unmapped as the copy is about to go
    * check the copy is there and named as left
    """
    job = copied(roots, host, control, mocker)
    mocker.patch("rehuco_core.move_take_back.take_back_staged", side_effect=JobFailed("not mapped"))

    job.abandon()

    assert (staged_of(roots) / "content.zip").is_file()
    assert job.left_behind == f"left behind: {staged_of(roots)} (not mapped)"


def test_a_retried_split_still_says_what_was_left(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A split that failed is all a retry runs, and the move still ends saying what it left behind.

    **Test steps:**

    * have a move with something left behind land in buckets, its split failing once
    * retry it, and check its outcome is not clean and says it
    """
    job = bucketed_mover(make_record(roots[SOURCE_ROOT]), host, mode=MoveMode.COPY)
    (roots[DESTINATION_ROOT].joinpath(*LAYOUT.parts) / "i").mkdir(parents=True)
    (roots[DESTINATION_ROOT].joinpath(*LAYOUT.parts) / BUCKETS_MARKER).touch()
    left = roots[DESTINATION_ROOT] / "elsewhere"
    left.mkdir()
    job.left = (LeftBehind(str(left), "in use"),)
    mocker.patch("rehuco_core.move_record_job.move_splitter")
    settling = mocker.patch("rehuco_core.move_record_job.settle_chain", side_effect=OSError("busy"))
    with raises(OSError):
        job.run(control)
    assert job.phase is MovePhase.SPLIT

    settling.side_effect = None
    job.reset()
    job.run(control)

    assert job.outcome is not None and not job.outcome.clean
    assert str(left) in job.outcome.summary


def test_a_file_record_s_cancel_leaves_a_stranger_in_its_staged_folder(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A file record's staged folder is told from what someone put in it the same way.

    **Test steps:**

    * pause a file record's move with its copy made, put a file in its staged folder, and cancel it
    * check that file alone is left, and its folder named
    """
    synchronous_threads(mocker)
    job = mover(make_file_record(roots[SOURCE_ROOT]), host)
    paused_in(job, control, MovePhase.TARGET)
    (staged_of(roots) / "theirs.txt").write_text("x")

    job.abandon()

    assert [path.name for path in roots[DESTINATION_ROOT].rglob("*") if path.is_file()] == ["theirs.txt"]
    assert [item.path for item in job.left] == [str(staged_of(roots))]


def test_what_is_not_the_record_s_stays_when_the_original_cannot_be_listed(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """With something beside a restored copy's files and an original that cannot be listed, nothing proves it
    the copy's.

    **Test steps:**

    * restore a move saved with its copy made, put a file in its staged folder, and make listing the original fail
    * cancel it, and check that file alone is left there and said
    """
    job = restored_from(copied(roots, host, control, mocker).capture_state(), host)
    (staged_of(roots) / "theirs.txt").write_text("x")
    mocker.patch("rehuco_core.verified_copy.VerifiedCopy.name_there", side_effect=OSError("unreadable"))

    job.abandon()

    assert [path.name for path in staged_of(roots).iterdir()] == ["theirs.txt"]
    assert [item.path for item in job.left] == [str(staged_of(roots))]


def test_a_cancel_that_could_not_reach_its_copy_says_so_until_it_is_gone(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A copy whose share does not answer is left and said; taken back later, nothing is said any more.

    **Test steps:**

    * pause a move with its copy made, and cancel it with the destination not answering
    * check the copy is there, and named with why
    * have the share answer, discard the copy, and check it is gone and nothing is said
    """
    job = copied(roots, host, control, mocker)
    away = mocker.patch("rehuco_core.move_record_job.presence_of", return_value=Presence.OFFLINE)

    job.abandon()

    assert (staged_of(roots) / "content.zip").is_file()
    assert job.left_behind is not None and "does not answer" in job.left_behind
    mocker.stop(away)
    job.discard_partial()
    assert holds_nothing(roots[DESTINATION_ROOT])
    assert job.left_behind is None


def test_a_reserved_folder_in_use_is_said_and_stays_the_move_s(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """The reserved folder, empty, held open by another program is said, and goes once the row is cleared.

    **Test steps:**

    * pause a move with its copy made, and cancel it with removing the reserved folder refused
    * check that empty folder is named with the reason
    * let it go, clear the row, and check nothing is left
    """
    job = copied(roots, host, control, mocker)
    remove = remove_folder

    def refusing(path: Path, **options: bool) -> None:
        """Refuse the reserved folder."""
        if path == target_of(roots):
            raise PermissionError(13, "in use")
        remove(path, **options)

    patched = mocker.patch("rehuco_core.move_left_behind.remove_folder", side_effect=refusing)

    job.abandon()

    assert not any(target_of(roots).iterdir())
    assert job.left_behind is not None and "(in use)" in job.left_behind
    mocker.stop(patched)
    job.release()
    assert holds_nothing(roots[DESTINATION_ROOT])


def test_a_canceled_run_says_what_it_left_before_it_ends(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """A running move takes its copy back on its way out, so its row can say what stayed as it turns canceled.

    **Test steps:**

    * cancel a move at its first progress, a file put in the folder it reserved
    * check the cancel came out, and the folder is named
    """
    job = mover(make_record(roots[SOURCE_ROOT]), host, check_source=False)

    def cancel(done: int, _total: int | None = None) -> None:
        """Put the file there and cancel, once the copy has written something."""
        if done:
            (target_of(roots) / "theirs.txt").write_text("x")
            job.cancel()

    control.report.side_effect = cancel

    with raises(JobCanceled):
        job.run(control)

    assert [item.path for item in job.left] == [str(target_of(roots))]


# endregion

# region sent elsewhere


def test_a_move_sent_elsewhere_lands_saying_what_stayed_at_its_old_place(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """The old place's folder, kept for someone else's file, is on the finished row, also after a restart between the
    two; run again there is nothing to do.

    **Test steps:**

    * pause a move with its copy made, put a file in the folder it reserved, and send it elsewhere
    * restore it from its state, and run it
    * check it landed, its outcome is not clean and names the old folder, and it is not to be retried
    """
    job = copied(roots, host, control, mocker)
    (target_of(roots) / "theirs.txt").write_text("x")
    assert job.redirect(place(), saved).answer is Redirected.CHANGED

    restored = restored_from(job.capture_state(), host)
    restored.run(control)

    assert restored.phase is MovePhase.DONE
    assert restored.outcome is not None and not restored.outcome.clean
    assert f"left behind: {target_of(roots)} (holds theirs.txt" in restored.outcome.summary
    assert (target_of(roots) / "theirs.txt").is_file()
    assert not restored.retryable


@mark.parametrize("goes", [True, False], ids=["let go meanwhile", "still in use"])
def test_an_old_folder_in_use_is_tried_again_as_the_record_lands(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture, goes: bool
) -> None:
    """A place still owed as the record lands is tried once more; one that will not go is on the row.

    **Test steps:**

    * pause a move with its copy made, and have it owe its old place
    * run it with giving back refused until it removes the original -- or to the end
    * check the old folder is gone and the outcome clean, or that it is named as reserved for this move
    """
    job = copied(roots, host, control, mocker)
    refused = mocker.patch("rehuco_core.move_redirect.give_back_one", side_effect=OSError("in use"))
    job.redirect(place(), saved)
    if goes:
        leftovers = remove_leftovers

        def then_let_go(*arguments: Any) -> object:
            """Remove the original, then let the old folder go."""
            mocker.stop(refused)
            return leftovers(*arguments)

        mocker.patch("rehuco_core.move_record_job.remove_leftovers", side_effect=then_let_go)

    job.run(control)

    assert job.outcome is not None and job.outcome.clean is goes
    assert target_of(roots).exists() is not goes
    assert goes or "could not be given back" in job.outcome.summary


def test_what_is_gone_by_the_time_the_record_lands_is_not_said(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """Something left behind and removed by hand since is no news.

    **Test steps:**

    * send a move elsewhere leaving a file at its old place, remove that folder by hand, and run the move
    * check its outcome is clean
    """
    job = copied(roots, host, control, mocker)
    (target_of(roots) / "theirs.txt").write_text("x")
    job.redirect(place(), saved)
    (target_of(roots) / "theirs.txt").unlink()
    target_of(roots).rmdir()

    job.run(control)

    assert job.outcome is not None and job.outcome.clean


# endregion

# region replaced


def test_a_replaced_move_never_runs_again(roots: dict[UUID, Path], host: MagicMock, control: MagicMock) -> None:
    """A move another place was chosen over does not start, is not retried and takes no resume, a restart included: it
    would take the record where nobody wants it.

    **Test steps:**

    * pause a move with its copy made, cancel it, mark it replaced, and restore it from its state
    * check both say they are not retryable, why they do not start, and that neither drops its stop
    """
    job = mover(make_record(roots[SOURCE_ROOT]), host)
    paused_in(job, control, MovePhase.TARGET)
    assert job.retryable and job.validate() is None
    job.replaced = True

    for move in (job, restored_from(job.capture_state(), host)):
        assert not move.retryable
        assert move.validate() == "Another place was chosen for this record."
        assert move.resume() is False


def test_a_replaced_move_is_written_down_before_its_copy_goes(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """A crash while a replaced move takes its copy back finds it saved as replaced.

    **Test steps:**

    * mark a move replaced and cancel it at its first progress, noting what is saved and whether its copy is there
    * check the last state saved says it was replaced, with its copy still there
    """
    job = mover(make_record(roots[SOURCE_ROOT]), host, check_source=False)
    seen: list[tuple[bool, bool]] = []
    temporary = roots[DESTINATION_ROOT] / DEFAULT_TEMPORARY_FOLDER

    def capture() -> bool:
        """Note what is saved, and whether the copy is there."""
        seen.append((job.capture_state()["replaced"], any(temporary.glob(f"*/{REHUMOVE_SUFFIX}"))))
        return True

    def replace(done: int, _total: int | None = None) -> None:
        """Choose another place over the move, once it has written something."""
        if done:
            job.replaced = True
            job.cancel()

    control.capture.side_effect = capture
    control.report.side_effect = replace

    with raises(JobCanceled):
        job.run(control)

    assert seen[-1] == (True, True)
    assert holds_nothing(roots[DESTINATION_ROOT])


# endregion
