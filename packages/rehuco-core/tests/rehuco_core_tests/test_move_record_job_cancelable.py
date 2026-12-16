"""Tests for a move's steps as it runs, and for the point from which it refuses a cancel (#738): the step that promotes
its copy and makes the original stop being a record.

The fixtures and helpers of :mod:`test_move_record_job` and its siblings are imported by name.
"""

import logging
from collections.abc import Callable
from pathlib import Path
from threading import Event
from typing import Any
from unittest.mock import MagicMock
from uuid import UUID

from pytest import LogCaptureFixture, mark, param, raises
from pytest_mock import MockerFixture
from rehuco_core import (
    DEFAULT_TEMPORARY_FOLDER,
    JobCanceled,
    JobPaused,
    JobWaiting,
    MoveMode,
    MovePhase,
    MoveProgress,
    MoveProgressStep,
    MoveReservation,
    PromoteRefusedError,
    RenameCoordinator,
    RenameYieldTimeout,
    SourceChangedError,
    TaskQueue,
    VerifiedCopy,
    remove_leftovers,
    verify_checksums,
)
from rehuco_core.move_promote import detach_promoted

from rehuco_core_tests.tasks.test_task_queue import TIMEOUT
from rehuco_core_tests.test_move_record_job import (  # noqa: F401  # pylint: disable=unused-import
    CONTENT,
    DESTINATION_ROOT,
    MODULE,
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
from rehuco_core_tests.test_move_record_job_buckets import (  # noqa: F401  # pylint: disable=unused-import
    bucketed_mover,
    fixture_split_layout,
    fixture_splitter,
)
from rehuco_core_tests.test_move_record_job_crash import Crash, make_file_record, restored_from
from rehuco_core_tests.test_move_record_job_promote_crash import crashed_promote, finished


def steps_of(control: MagicMock) -> list[MoveProgressStep | None]:
    """The steps a run said it began, in order.

    :param control: the engine's face to the run.
    :returns: the steps.
    """
    return [begun.args[0] for begun in control.begin.call_args_list]


# region steps


def test_a_copy_names_each_of_its_steps(roots: dict[UUID, Path], host: MagicMock, control: MagicMock) -> None:
    """A copy checks the original, copies, checks the copy and removes the original, each said once as it begins.

    **Test steps:**

    * move a folder record as a copy
    * check the steps it began, in order
    """
    mover(make_record(roots[SOURCE_ROOT]), host).run(control)

    assert steps_of(control) == [
        MoveProgressStep.CHECKING_ORIGINAL,
        MoveProgressStep.COPYING,
        MoveProgressStep.CHECKING_COPY,
        MoveProgressStep.REMOVING_ORIGINAL,
    ]


def test_a_rename_checked_after_it_speaks_of_no_copy(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """A rename checked on both sides names its two checks, and nothing for the rename between them.

    **Test steps:**

    * rename a folder record, checking it before and after
    * check the steps it began, in order
    """
    mover(make_record(roots[SOURCE_ROOT]), host, mode=MoveMode.RENAME, check_renamed=True).run(control)

    assert steps_of(control) == [MoveProgressStep.CHECKING_ORIGINAL, None, MoveProgressStep.CHECKING_MOVED]


def test_a_resumed_copy_keeps_what_it_passed_over_out_of_the_speed(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """What an earlier run copied is told to the run's progress as passed over, so it is not taken for speed.

    **Test steps:**

    * stop a move once its files were copied, then run it again
    * check the second run passed over the content file, with its size
    """
    job = mover(make_record(roots[SOURCE_ROOT]), host)
    copy = VerifiedCopy.copy

    def stopping(*arguments: Any, **options: Any) -> Any:
        """Copy, then stop before the phase ends."""
        copy(*arguments, **options)
        raise JobPaused

    stopped = mocker.patch.object(VerifiedCopy, "copy", autospec=True, side_effect=stopping)
    with raises(JobPaused):
        job.run(control)
    mocker.stop(stopped)
    passed_over = mocker.spy(MoveProgress, "passed_over")

    job.run(control)

    assert len(CONTENT) in [told.args[1] for told in passed_over.call_args_list]


# endregion

# region the point of no return


@mark.parametrize("make", [param(make_record, id="folder record"), param(make_file_record, id="file record")])
def test_a_cancel_while_the_step_waits_for_readers_is_obeyed(
    roots: dict[UUID, Path],
    host: MagicMock,
    control: MagicMock,
    mocker: MockerFixture,
    make: Callable[[Path], Path],
) -> None:
    """A cancel after the last checkpoint, with the barrier about to run the step, stops it before anything changed:
    the copy and its reservation are taken back, and the state is saved again without the step.

    **Test steps:**

    * move a record, canceling as the rename barrier is entered for the last step
    * check the cancel was taken and came out, the destination holds nothing and the original is whole
    * check the last state handed over has no step pending
    """
    record = make(roots[SOURCE_ROOT])
    coordinator = RenameCoordinator()
    job = mover(record, host, coordinator=coordinator)
    states: list[dict[str, Any]] = []
    run = coordinator.run
    taken: list[bool] = []

    def capture() -> bool:
        """Keep the state as the queue would write it."""
        states.append(job.capture_state())
        return True

    def canceling(*arguments: Any) -> None:
        """Cancel as the step is about to run."""
        taken.append(job.cancel())
        run(*arguments)

    control.capture.side_effect = capture
    mocker.patch.object(coordinator, "run", side_effect=canceling)

    with raises(JobCanceled):
        job.run(control)

    assert taken == [True]
    assert holds_nothing(roots[DESTINATION_ROOT])
    assert record.is_file()
    assert (job.phase, states[-1]["pending"]) == (MovePhase.FINISH, None)


def test_a_cancel_inside_the_step_is_refused(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """Once the step began a cancel is refused, the copy already in its place and the original about to go.

    **Test steps:**

    * move a folder record, canceling as the original's record is about to be removed
    * check the cancel was refused and the move finished
    """
    job = mover(make_record(roots[SOURCE_ROOT]), host)
    remove = VerifiedCopy.remove_record
    taken: list[bool] = []

    def canceling(listing: Any) -> Any:
        """Cancel, then detach the original."""
        taken.append(job.cancel())
        return remove(listing)

    mocker.patch.object(VerifiedCopy, "remove_record", side_effect=canceling)

    job.run(control)

    assert taken == [False]
    assert job.phase is MovePhase.DONE
    assert (target_of(roots) / "content.zip").read_bytes() == CONTENT


def test_a_cancel_while_the_original_is_removed_is_refused(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """The cleanup always runs to its end.

    **Test steps:**

    * move a folder record, canceling as its leftovers are removed
    * check the cancel was refused and the original's folder is gone
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    taken: list[bool] = []

    def canceling(*arguments: Any) -> Any:
        """Cancel, then remove."""
        taken.append(job.cancel())
        return remove_leftovers(*arguments)

    mocker.patch(f"{MODULE}.remove_leftovers", side_effect=canceling)

    job.run(control)

    assert taken == [False]
    assert (job.phase, record.parent.exists()) == (MovePhase.DONE, False)


@mark.usefixtures("split_layout", "splitter")
def test_a_cancel_while_a_copy_s_buckets_are_settled_is_refused(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A copy's last phase goes on to its end too, past the checkpoints a split makes.

    **Test steps:**

    * copy a record into a bucketed place, canceling as its chain is settled, then making a split's checkpoint
    * check the cancel was refused and the move finished
    """
    job = bucketed_mover(make_record(roots[SOURCE_ROOT]), host, mode=MoveMode.COPY)
    taken: list[bool] = []

    def canceling(*_: Any) -> None:
        """Cancel, then divide as a split does."""
        taken.append(job.cancel())
        job.checkpoint()

    mocker.patch(f"{MODULE}.settle_chain", side_effect=canceling)

    job.run(control)

    assert (taken, job.phase) == ([False], MovePhase.DONE)


def test_a_rename_may_be_canceled_in_the_check_after_it(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A rename has no point of no return: a cancel after it skips the check there, the record at its new place.

    **Test steps:**

    * rename a folder record checked after it, canceling once its second check begins
    * check the cancel was taken and came out, and the record is at its new place
    """
    job = mover(make_record(roots[SOURCE_ROOT]), host, mode=MoveMode.RENAME, check_renamed=True)
    taken: list[bool] = []

    def canceling(*arguments: Any, **options: Any) -> Any:
        """Cancel as the moved record is checked."""
        if job.phase is MovePhase.TARGET:
            taken.append(job.cancel())
        return verify_checksums(*arguments, **options)

    mocker.patch(f"{MODULE}.verify_checksums", side_effect=canceling)

    with raises(JobCanceled):
        job.run(control)

    assert taken == [True]
    assert (target_of(roots) / "info.rehu").is_file()


def test_a_promote_that_was_refused_leaves_the_move_cancelable(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A step that failed with nothing changed is not past the point: the copy can still be taken back.

    **Test steps:**

    * move a folder record whose place is found not to be its own in the step
    * check it failed, and the move says it is cancelable
    """
    job = mover(make_record(roots[SOURCE_ROOT]), host)
    mocker.patch.object(MoveReservation, "vacate", return_value=False)

    with raises(PromoteRefusedError):
        job.run(control)

    assert job.cancelable


def test_a_place_lost_before_the_step_says_where_the_copy_is_and_leaves_the_move_cancelable(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A reservation not found again fails the move before its step, naming the checked copy it keeps.

    **Test steps:**

    * move a folder record whose reservation is not found again
    * check it failed naming the staged folder, which is there, and the move says it is cancelable
    """
    job = mover(make_record(roots[SOURCE_ROOT]), host)
    mocker.patch(f"{MODULE}.found_again", return_value=None)

    with raises(PromoteRefusedError, match="not this move's any more") as refused:
        job.run(control)

    (staged,) = (roots[DESTINATION_ROOT] / DEFAULT_TEMPORARY_FOLDER).glob("*/content.zip")
    assert str(staged.parent) in str(refused.value)
    assert job.cancelable


def test_a_move_removed_inside_a_step_that_fails_takes_its_copy_back(
    roots: dict[UUID, Path], host: MagicMock, mocker: MockerFixture
) -> None:
    """A row removed while the step refuses the cancel leaves no copy behind when the step then fails.

    **Test steps:**

    * queue a folder record's move, removing its row inside the step, which then fails
    * check the destination holds nothing and the original is whole
    """
    synchronous_threads(mocker)
    record = make_record(roots[SOURCE_ROOT])
    queue = TaskQueue()
    job = mover(record, host)
    ended = Event()
    give_up = job.abandon

    def removing(*_: Any) -> None:
        """Remove the row, then fail the step."""
        queue.remove(queue.jobs()[0].serial)
        raise PermissionError("in use")

    def abandoned() -> None:
        """Take the copy back, and let the test go on."""
        give_up()
        ended.set()

    mocker.patch.object(VerifiedCopy, "check_unchanged", side_effect=removing)
    mocker.patch.object(job, "abandon", side_effect=abandoned)

    queue.enqueue(job)

    assert ended.wait(TIMEOUT)
    assert holds_nothing(roots[DESTINATION_ROOT])
    assert record.is_file()


def test_an_original_changed_in_the_gap_sends_the_move_back_cancelable(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A step that found the original changed compares it again, and a cancel then is taken and obeyed.

    **Test steps:**

    * move a folder record whose original reads as changed in the step, canceling as it is compared again
    * check the cancel came out, the destination holds nothing and the original is whole
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    mocker.patch.object(VerifiedCopy, "check_unchanged", side_effect=SourceChangedError("changed"))
    reconcile = VerifiedCopy.reconcile
    taken: list[bool | None] = []

    def canceling(*arguments: Any, **options: Any) -> Any:
        """Cancel at the second comparison."""
        taken.append(job.cancel() if taken else None)
        return reconcile(*arguments, **options)

    mocker.patch.object(VerifiedCopy, "reconcile", autospec=True, side_effect=canceling)

    with raises(JobCanceled):
        job.run(control)

    assert taken == [None, True]
    assert holds_nothing(roots[DESTINATION_ROOT])
    assert record.is_file()


def test_a_step_whose_readers_did_not_let_go_leaves_the_waiting_move_cancelable(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A move waiting to try its step again can still be canceled.

    **Test steps:**

    * move a folder record whose readers do not let go in time
    * check it waits and says it is cancelable
    """
    coordinator = RenameCoordinator()
    job = mover(make_record(roots[SOURCE_ROOT]), host, coordinator=coordinator)
    mocker.patch.object(coordinator, "run", side_effect=RenameYieldTimeout("busy"))

    with raises(JobWaiting):
        job.run(control)

    assert job.cancelable


def test_a_cancel_taken_while_a_crashed_promote_is_settled_gives_way_to_the_cleanup(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture, caplog: LogCaptureFixture
) -> None:
    """Restored after a crash inside the step, a move does not know yet that it is past the point, so it takes a
    cancel; once the disk says it is, the cancel is passed over and the original is still removed.

    **Test steps:**

    * crash a folder record's move with its copy in place and its original still a record
    * restore it and run it, canceling as the original is detached, its cleanup stopping once
    * check the cancel had been taken, and the log does not call the stopped run canceled
    * run it again and check the move finished all the same
    """
    record = make_record(roots[SOURCE_ROOT])
    mocker.patch.object(VerifiedCopy, "remove_record", side_effect=Crash)
    state = crashed_promote(mover(record, host), control)
    mocker.stopall()
    job = restored_from(state, host)
    taken: list[bool] = []

    def canceling(*arguments: Any) -> None:
        """Cancel, then finish the detach."""
        taken.append(job.cancel())
        detach_promoted(*arguments)

    mocker.patch("rehuco_core.move_settle.detach_promoted", side_effect=canceling)
    removal = mocker.patch(f"{MODULE}.remove_leftovers", side_effect=JobPaused())

    with caplog.at_level(logging.INFO), raises(JobPaused):
        job.run(control)

    assert taken == [True]
    assert "going on from" in caplog.text
    assert "canceled" not in caplog.text

    mocker.stop(removal)
    job.run(control)
    finished(roots, record, job)
    assert not record.parent.exists()


def test_a_move_restored_past_the_point_is_not_cancelable_and_finishes_when_given_up_on(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A saved move knows from its phase that it is past the point; removed from the queue, it still removes the
    original.

    **Test steps:**

    * stop a move in its cleanup, and restore a job from its state
    * check it refuses a cancel before it ever ran
    * give it up, as the queue does with a row removed, and check the original is gone
    """
    record = make_record(roots[SOURCE_ROOT])
    stopped = mover(record, host)
    removal = mocker.patch(f"{MODULE}.remove_leftovers", side_effect=JobPaused())
    with raises(JobPaused):
        stopped.run(control)
    mocker.stop(removal)
    job = restored_from(stopped.capture_state(), host)

    assert (job.cancelable, job.cancel()) == (False, False)
    assert record.parent.exists()

    synchronous_threads(mocker)
    job.abandon()
    assert (job.phase, record.parent.exists()) == (MovePhase.DONE, False)


# endregion
