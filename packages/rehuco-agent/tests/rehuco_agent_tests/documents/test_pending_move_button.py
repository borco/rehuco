"""Tests for the move the path row's task button stands for (#741): which one it is, and when it is announced."""

from dataclasses import replace
from pathlib import Path
from typing import Final, cast
from unittest.mock import Mock

from pytest import mark, param
from pytestqt.qtbot import QtBot
from rehuco_agent.documents.pending_move import PendingMove, button_move
from rehuco_agent.documents.record_moves import RecordMoves
from rehuco_agent.documents.rehu_document_model import RehuDocumentModel
from rehuco_core import (
    RECORD_MOVE_KIND,
    JobState,
    JobStatus,
    MoveMode,
    MovePhase,
    MoveRecordJob,
    MoveReservation,
    TaskQueue,
)

RECORD: Final = Path("tutorials") / "Foo" / "info.rehu"


def move(serial: int, state: JobState) -> PendingMove:
    """A move that has not touched its original.

    :param serial: its serial.
    :param state: its row's state.
    :returns: it.
    """
    job = Mock(spec=MoveRecordJob)
    job.source, job.phase, job.mode, job.pending = RECORD, MovePhase.SOURCE, MoveMode.COPY, None
    job.reservation, job.replaced = None, False
    return PendingMove(JobStatus(serial, "Move", state, kind=RECORD_MOVE_KIND), job)


@mark.parametrize(
    ("states", "expected"),
    [
        param([], None, id="none"),
        param([JobState.QUEUED], 0, id="one queued"),
        param([JobState.CANCELED, JobState.CANCELED], 1, id="the last canceled"),
        param([JobState.RUNNING, JobState.CANCELED], 0, id="a live one before a canceled one"),
        param([JobState.CANCELED, JobState.FAILED], 1, id="a failed one before a canceled one"),
    ],
)
def test_the_button_stands_for_the_pending_move_else_the_last_canceled(
    states: list[JobState], expected: int | None
) -> None:
    """A canceled row can still be retried or cleared, so the button shows it when nothing else is pending.

    **Test steps:**

    * give the record moves in each state
    * check which one the button stands for
    """
    moves = [move(serial, state) for serial, state in enumerate(states)]

    found = button_move(moves)

    assert (None if found is None else found.status.serial) == expected


def test_a_canceled_move_is_announced_and_is_not_the_pending_one(qtbot: QtBot) -> None:
    """Canceling leaves the button and takes the pending move; clearing the row takes the button too.

    **Test steps:**

    * hear a record's queued move canceled, and check the change is announced, pending gone, the button's there
    * hear its row removed, and check that is announced, the button's gone
    """
    queue, model = Mock(spec=TaskQueue), Mock(spec=RehuDocumentModel)
    model.path, model.loading = RECORD, False
    queued, canceled = move(7, JobState.QUEUED), move(7, JobState.CANCELED)
    queue.job.return_value = queued.job
    queue.jobs.return_value = (queued.status,)
    moves = RecordMoves(model, queue)
    assert moves.pending is not None
    assert moves.button == moves.pending

    queue.jobs.return_value = (canceled.status,)
    with qtbot.waitSignal(moves.pending_changed):
        moves.job_updated(canceled.status)
    assert moves.pending is None
    assert moves.button is not None
    assert moves.button.canceled

    queue.jobs.return_value = ()
    with qtbot.waitSignal(moves.pending_changed):
        moves.jobs_removed((7,))
    assert moves.button is None


def test_the_buttons_row_is_read_as_it_is_now() -> None:
    """A move's progress is not announced, and is there for whoever asks (#742).

    **Test steps:**

    * have a record's move go on without a word, and check its row is read off the queue, the button's as it was
    * have the row go from the queue, and check there is none
    * check there is none for a record with no move
    """
    queue, model = Mock(spec=TaskQueue), Mock(spec=RehuDocumentModel)
    model.path, model.loading = RECORD, False
    running = move(7, JobState.RUNNING)
    queue.job.return_value = running.job
    queue.jobs.return_value = (running.status,)
    moves = RecordMoves(model, queue)

    further = replace(running.status, done=5)
    queue.jobs.return_value = (move(6, JobState.QUEUED).status, further)
    assert moves.button_status() == further
    assert moves.button == running

    queue.jobs.return_value = ()
    assert moves.button_status() is None
    assert RecordMoves(model, queue).button_status() is None


def test_a_new_message_is_announced(qtbot: QtBot) -> None:
    """A move that tried again and waits for something else is in the state it was, and its button must not go on
    giving the old reason.

    **Test steps:**

    * have a move wait for one reason, run, and wait for another before the window looked
    * check the change is announced, with the new message
    """
    queue, model = Mock(spec=TaskQueue), Mock(spec=RehuDocumentModel)
    model.path, model.loading = RECORD, False
    waiting = move(7, JobState.WAITING)
    queue.job.return_value = waiting.job
    queue.jobs.return_value = (replace(waiting.status, message="share away"),)
    moves = RecordMoves(model, queue)
    again = replace(waiting.status, message="lock held")
    queue.jobs.return_value = (again,)

    with qtbot.waitSignal(moves.pending_changed):
        moves.job_updated(replace(waiting.status, state=JobState.RUNNING))
        moves.job_updated(again)

    assert moves.button is not None
    assert moves.button.status.message == "lock held"


@mark.parametrize(
    ("partial", "takes_back", "own"),
    [
        param(None, False, True, id="it copied nothing"),
        param(Path("copy"), True, True, id="its copy is being removed"),
        param(Path("copy"), False, False, id="its copy was kept"),
    ],
)
def test_a_records_reservations_are_known_as_its_own(
    qtbot: QtBot, partial: Path | None, takes_back: bool, own: bool
) -> None:
    """Those of moves gone from the queue too, since they are given back a little later, but not one whose copy was
    kept; and none once another record is shown.

    **Test steps:**

    * have a record's move with a copy hold a place, and check the reservation is the record's, and another is not
    * have it go from the queue, and check its reservation is the record's only when it is being given back
    * load another record, and check it is not
    """
    queue, model = Mock(spec=TaskQueue), Mock(spec=RehuDocumentModel)
    model.path, model.loading = RECORD, False
    queued = move(7, JobState.QUEUED)
    job = cast(Mock, queued.job)
    job.reservation, job.partial, job.takes_back = MoveReservation("mine", True), Path("copy"), False
    queue.job.return_value = job
    queue.jobs.return_value = (queued.status,)
    moves = RecordMoves(model, queue)
    assert moves.reserved("mine")
    assert not moves.reserved("other")

    job.partial, job.takes_back = partial, takes_back
    queue.jobs.return_value, queue.job.return_value = (), None
    with qtbot.waitSignal(moves.pending_changed):
        moves.jobs_removed((7,))
    assert moves.reserved("mine") is own

    (on_path_changed,) = model.path_changed.connect.call_args.args
    model.loading = True
    on_path_changed(RECORD)
    assert not moves.reserved("mine")
