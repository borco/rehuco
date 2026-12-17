"""Tests for a move another place was chosen over that could not go without a trace (#743): its row stays, saying what
it left, and cannot be run again.

The fixtures and helpers of :mod:`test_record_moves_replace` and its siblings are imported by name.
"""

import threading
from pathlib import Path, PurePosixPath
from unittest.mock import Mock
from uuid import UUID

from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.documents.pending_move import (
    PendingMove,
    already_going,
    button_move,
    drop,
    finish_replaced,
    moves_of,
    replaced,
    settle_replaced,
)
from rehuco_agent.documents.record_moves import RecordMoves
from rehuco_agent.tasks.job_verbs import JobVerbs
from rehuco_core import (
    DEFAULT_TASK_JOB_REGISTRY,
    RECORD_MOVE_KIND,
    JobControl,
    JobState,
    JobStatus,
    MoveMode,
    MovePhase,
    MoveRecordJob,
    TaskQueue,
)

from rehuco_agent_tests.documents.test_record_moves_replace import (  # noqa: F401  # pylint: disable=unused-import
    ARCHIVE_ID,
    WAIT,
    fixture_model,
    fixture_queue,
    fixture_record,
    fixture_roots,
    held,
    move_to,
    moves_in,
    to,
)


def row_of(queue: TaskQueue, job: MoveRecordJob) -> JobStatus:
    """The row a move has.

    :param queue: the queue.
    :param job: the move.
    :returns: its status.
    """
    return next(status for status in queue.jobs() if queue.job(status.serial) is job)


def replaced_leaving(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path]
) -> tuple[RecordMoves, MoveRecordJob, MoveRecordJob]:
    """A move replaced while someone's file is in the folder it reserved, the chain held by the caller.

    :param qtbot: pytest-qt fixture.
    :param model: the record's document.
    :param queue: the queue.
    :param roots: the roots' folders.
    :returns: the record's moves, the one replaced and the new one.
    """
    moves = RecordMoves(model, queue)
    move_to(qtbot, moves, to(roots, "Jane/Foo"))
    (old,) = moves_in(queue)
    (roots[ARCHIVE_ID] / "Jane" / "Foo" / "theirs.txt").write_text("x")
    move_to(qtbot, moves, to(roots, "Smith/Foo"))
    qtbot.waitUntil(lambda: row_of(queue, old).summary is not None, timeout=WAIT)
    new = next(job for job in moves_in(queue) if job is not old)
    return moves, old, new


def test_a_replaced_move_that_left_something_keeps_its_row(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path]
) -> None:
    """Its row stays, canceled, naming the folder left, with Clear and no Retry; the record's move is the new one.

    **Test steps:**

    * with the chain held, choose a place, put a file in the folder reserved there, and choose another place
    * check the old row is canceled, not clean, names the folder and offers Clear alone, the file still there
    * retry it all the same, and check nothing came of it
    * check the path row shows the new move, and that the old one is not replaced once more
    * let the chain go, and check the record landed at the second place, the button standing for no move
    """
    with held(queue):
        moves, old, new = replaced_leaving(qtbot, model, queue, roots)

        row = row_of(queue, old)
        left = roots[ARCHIVE_ID] / "Jane" / "Foo"
        assert (row.state, row.clean, row.retryable) == (JobState.CANCELED, False, False)
        assert row.summary == f"left behind: {left} (holds theirs.txt, which this move did not put there)"
        assert (left / "theirs.txt").is_file() and not (left / ".rehumove").exists()
        verbs = JobVerbs.over([row])
        assert (verbs.retry, verbs.clear) == (False, True)
        queue.retry(row.serial)
        assert row_of(queue, old).state is JobState.CANCELED

        qtbot.waitUntil(lambda: moves.pending is not None and moves.pending.job is new, timeout=WAIT)
        assert [move.job for move in replaced(moves_of(queue, model.path))] == [new]

    qtbot.waitUntil(lambda: new.phase is MovePhase.DONE, timeout=WAIT)
    assert new.into == PurePosixPath("Smith")
    model.path = new.source
    assert button_move(moves_of(queue, model.path)) is None


def test_a_replaced_move_comes_back_from_a_restart_as_it_was(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path]
) -> None:
    """After a restart the row still says what was left, and still cannot be run again.

    **Test steps:**

    * replace a move that leaves something, write the queue down, and restore it into another
    * check the restored row is canceled, names the folder, and is not retryable
    """
    with held(queue):
        _, old, _ = replaced_leaving(qtbot, model, queue, roots)
        summary, items = row_of(queue, old).summary, queue.serialize()

        other = TaskQueue()
        try:
            other.pause()
            other.restore(items, DEFAULT_TASK_JOB_REGISTRY)
            (row,) = [row for row in other.jobs() if row.state is JobState.CANCELED]
            assert (row.summary, row.clean, row.retryable) == (summary, False, False)
        finally:
            other.shutdown()


def test_a_restart_finishes_what_a_quit_stopped(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path], mocker: MockerFixture
) -> None:
    """A quit while a replaced move was taken back leaves its place reserved; the next start gives it back, and its row
    goes.

    **Test steps:**

    * with the chain held, queue a move and replace it, its taking back stopped short, and write the queue down
    * restore that into another queue, and check the move takes the record nowhere
    * finish what was replaced, and check its row and its reservation are gone
    """
    moves, place = RecordMoves(model, queue), to(roots, "Jane/Foo")
    with held(queue):
        move_to(qtbot, moves, place)
        move = moves_of(queue, model.path)[0]
        settling = mocker.patch("rehuco_agent.documents.pending_move.settle_replaced")
        stopped = mocker.patch.object(MoveRecordJob, "abandon")
        drop(queue, [move])
        qtbot.waitUntil(lambda: settling.called, timeout=WAIT)
        items = queue.serialize()
        mocker.stop(settling)
        mocker.stop(stopped)

    other = TaskQueue()
    try:
        other.pause()
        other.restore(items, DEFAULT_TASK_JOB_REGISTRY)
        assert already_going(moves_of(other, model.path), place) is None
        assert (roots[ARCHIVE_ID] / "Jane" / "Foo" / ".rehumove").is_file()

        finish_replaced(other)

        qtbot.waitUntil(lambda: not other.jobs(), timeout=WAIT)
        assert not (roots[ARCHIVE_ID] / "Jane").exists()
    finally:
        other.shutdown()


def test_a_move_failing_as_it_is_replaced_is_still_taken_back(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path], mocker: MockerFixture
) -> None:
    """A cancel that comes as the run is already ending for another reason undoes nothing: the copy is still taken back
    before the row goes.

    **Test steps:**

    * have a move fail once its copy is made, held right after its run ended, and replace it
    * let it end, and check its row, its copy and its reservation are gone
    """
    run, ended, go_on = MoveRecordJob.run, threading.Event(), threading.Event()

    def ending(job: MoveRecordJob, control: JobControl) -> None:
        """Run it, then wait for the test."""
        try:
            run(job, control)
        finally:
            ended.set()
            go_on.wait(WAIT / 1000)

    mocker.patch.object(MoveRecordJob, "run", ending)
    mocker.patch("rehuco_core.verified_copy.VerifiedCopy.verify_target", side_effect=OSError(28, "No space left"))
    moves = RecordMoves(model, queue)
    move_to(qtbot, moves, to(roots, "Jane/Foo"))
    qtbot.waitUntil(ended.is_set, timeout=WAIT)
    move = moves_of(queue, model.path)[0]
    assert move.job.partial is not None

    drop(queue, [move])
    go_on.set()

    qtbot.waitUntil(lambda: not queue.jobs(), timeout=WAIT)
    assert move.job.partial is None
    assert not (roots[ARCHIVE_ID] / "Jane").exists()


def test_a_move_past_the_point_of_no_return_is_not_replaced() -> None:
    """A move whose record landed as it was about to be replaced stays as it was, to finish.

    **Test steps:**

    * drop a move that refuses the cancel, its record at its new place
    * check it is handed back as one that stayed, and is not marked replaced
    """
    queue, job = Mock(spec=TaskQueue), Mock(spec=MoveRecordJob)
    queue.cancel.return_value = False
    job.phase, job.mode, job.pending = MovePhase.CLEANUP, MoveMode.COPY, None
    move = PendingMove(JobStatus(7, "Move", JobState.RUNNING, kind=RECORD_MOVE_KIND), job)

    assert drop(queue, [move]) == (move,)

    assert job.replaced is False
    job.discard_partial.assert_not_called()


def test_a_replaced_row_cleared_meanwhile_is_let_go(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path], mocker: MockerFixture
) -> None:
    """A replaced move whose row was cleared by hand before it took its copy back is waited for no more.

    **Test steps:**

    * with the chain held, queue a move and drop it with settling left to the test
    * clear its row, then settle it, and check that returns with no row left
    """
    moves = RecordMoves(model, queue)
    with held(queue):
        move_to(qtbot, moves, to(roots, "Jane/Foo"))
        move = moves_of(queue, model.path)[0]
        settling = mocker.patch("rehuco_agent.documents.pending_move.settle_replaced")
        drop(queue, [move])
        qtbot.waitUntil(lambda: settling.called, timeout=WAIT)
        queue.remove(move.status.serial)

        settle_replaced(queue, move)

        assert not moves_in(queue)
