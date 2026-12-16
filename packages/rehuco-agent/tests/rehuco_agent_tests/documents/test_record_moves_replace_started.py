"""Tests for a new destination chosen over a move that has started, stopped, or landed its record (#740): whatever it
copied goes with it until the original is touched, and from then on the new move starts where the record now is.

The fixtures and helpers of :mod:`test_record_moves_replace` are imported by name.
"""

import threading
from dataclasses import replace
from pathlib import Path, PurePosixPath
from unittest.mock import Mock
from uuid import UUID

from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.documents.record_moves import RecordMoves
from rehuco_core import DEFAULT_TEMPORARY_FOLDER, JobState, MoveMode, MovePhase, MoveRecordJob, TaskQueue

from rehuco_agent_tests.documents.test_record_moves_replace import (  # noqa: F401  # pylint: disable=unused-import
    ARCHIVE_ID,
    MODULE,
    ROOT_ID,
    WAIT,
    fixture_model,
    fixture_queue,
    fixture_record,
    fixture_roots,
    held,
    held_checking,
    move_to,
    moves_in,
    to,
)


def serial_of(queue: TaskQueue, job: MoveRecordJob) -> int:
    """The row a move has.

    :param queue: the queue.
    :param job: the move.
    :returns: its serial.
    """
    return next(status.serial for status in queue.jobs() if queue.job(status.serial) is job)


def test_a_folder_the_replaced_move_made_goes_with_the_new_one(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path]
) -> None:
    """The first move made the folder both places are in; the second found it there. Canceled, the second takes it
    along, where it would otherwise stay, empty, with both moves gone.

    **Test steps:**

    * choose a place in a new folder, then another in that folder, and cancel the move
    * check the folder is gone
    """
    moves = RecordMoves(model, queue)
    with held(queue):
        move_to(qtbot, moves, to(roots, "Jane/Foo"))
        move_to(qtbot, moves, to(roots, "Jane/Bar"))
        (job,) = moves_in(queue)
        qtbot.waitUntil(lambda: not (roots[ARCHIVE_ID] / "Jane" / "Foo").exists(), timeout=WAIT)
        assert (roots[ARCHIVE_ID] / "Jane").is_dir()

        queue.cancel(serial_of(queue, job))

        qtbot.waitUntil(lambda: not (roots[ARCHIVE_ID] / "Jane").exists(), timeout=WAIT)
        model.move_failed.assert_not_called()


def test_a_move_told_to_cancel_is_announced_before_it_stops(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path], mocker: MockerFixture
) -> None:
    """A cancel a running move has not obeyed yet changes no state, and is news all the same.

    **Test steps:**

    * hold a move inside the check of the original, and cancel it
    * check the change is announced with the move still pending, told to cancel; let it go, and check it is gone
    """
    checking, go_on = held_checking(mocker)
    moves = RecordMoves(model, queue)
    move_to(qtbot, moves, to(roots, "Jane/Foo"))
    qtbot.waitUntil(checking.is_set, timeout=WAIT)
    qtbot.waitUntil(lambda: moves.pending is not None and moves.pending.status.state is JobState.RUNNING, timeout=WAIT)
    (job,) = moves_in(queue)

    with qtbot.waitSignal(moves.pending_changed, timeout=WAIT):
        queue.cancel(serial_of(queue, job))

    assert moves.pending is not None and moves.pending.canceling
    go_on.set()
    qtbot.waitUntil(lambda: moves.pending is None, timeout=WAIT)
    assert job.phase is MovePhase.SOURCE


def staged(roots: dict[UUID, Path]) -> list[Path]:
    """The files a copy has in the other root's temporary folder.

    :param roots: the roots' folders.
    :returns: them.
    """
    return [path for path in (roots[ARCHIVE_ID] / DEFAULT_TEMPORARY_FOLDER).rglob("*") if path.is_file()]


def test_a_move_that_copied_is_replaced_and_its_copy_removed(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path], record: Path, mocker: MockerFixture
) -> None:
    """A move that copied every file and has not touched the original goes like any other when a rename cannot take its
    copy to the new place (#743): its copy with it.

    **Test steps:**

    * hold a move at the check of its copy, and choose a place on another volume
    * check the new move is the only one; let the check go, and check the record is at the new place alone, nothing
      staged left, and the old move's row gone
    """
    checking, go_on = held_checking(mocker, copied=True)
    moves = RecordMoves(model, queue)
    move_to(qtbot, moves, to(roots, "Jane/Foo"))
    qtbot.waitUntil(checking.is_set, timeout=WAIT)
    assert any(path.name == "content.zip" for path in staged(roots))
    mocker.patch("rehuco_agent.documents.pending_move.same_volume", return_value=False)

    move_to(qtbot, moves, to(roots, "Smith/Foo"))

    (job,) = moves_in(queue)
    assert job.into == PurePosixPath("Smith")
    go_on.set()
    qtbot.waitUntil(lambda: job.phase is MovePhase.DONE, timeout=WAIT)
    assert (roots[ARCHIVE_ID] / "Smith" / "Foo" / "content.zip").read_bytes() == b"content"
    qtbot.waitUntil(lambda: not (roots[ARCHIVE_ID] / "Jane").exists() and not staged(roots), timeout=WAIT)
    qtbot.waitUntil(lambda: len(queue.jobs()) == 1, timeout=WAIT)
    assert not record.parent.exists()
    model.move_failed.assert_not_called()


def test_a_canceled_move_goes_with_the_copy_it_kept(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path], mocker: MockerFixture
) -> None:
    """A canceled row is no move any more, and a copy it was told to keep would stay for good once another place is
    chosen: the row and the copy both go.

    **Test steps:**

    * hold a move at the check of its copy, cancel it keeping the copy, and let it stop
    * choose another place, and check the canceled row is gone, and its copy and its place with it
    """
    checking, go_on = held_checking(mocker, copied=True)
    moves = RecordMoves(model, queue)
    move_to(qtbot, moves, to(roots, "Jane/Foo"))
    qtbot.waitUntil(checking.is_set, timeout=WAIT)
    (canceled,) = moves_in(queue)
    serial = serial_of(queue, canceled)
    canceled.keep_partial(True)
    queue.cancel(serial)
    go_on.set()
    qtbot.waitUntil(lambda: queue.jobs()[0].state is JobState.CANCELED, timeout=WAIT)
    assert any(path.name == "content.zip" for path in staged(roots))

    with held(queue):
        move_to(qtbot, moves, to(roots, "Smith/Foo"))

        (job,) = moves_in(queue)
        assert job is not canceled
        qtbot.waitUntil(lambda: not (roots[ARCHIVE_ID] / "Jane").exists() and not staged(roots), timeout=WAIT)
        model.move_failed.assert_not_called()


def held_cleaning(mocker: MockerFixture) -> tuple[threading.Event, threading.Event]:
    """Hold every move as it is about to remove its original, the record at its new place.

    :param mocker: pytest-mock fixture.
    :returns: what is set once a move is there, and what lets it go on.
    """
    cleaning, go_on = threading.Event(), threading.Event()
    clean_up = MoveRecordJob._MoveRecordJob__clean_up  # type: ignore[attr-defined]  # pylint: disable=protected-access

    def slow(job: MoveRecordJob) -> None:
        """Remove the original once the test says so."""
        cleaning.set()
        go_on.wait(WAIT / 1000)
        clean_up(job)

    mocker.patch.object(MoveRecordJob, "_MoveRecordJob__clean_up", slow)
    return cleaning, go_on


def test_a_place_chosen_while_the_original_is_removed_is_moved_to_from_the_new_place(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path], record: Path, mocker: MockerFixture
) -> None:
    """Once the original is being removed the record is at its new place: a place chosen then is a move from there,
    queued behind the one finishing, which is left alone.

    **Test steps:**

    * hold a move as it removes its original, the document at the record's new place, and choose another place
    * check a second move is queued from the new place, and the first was not told to stop
    * let it go, and check the record is at the last place alone
    """
    cleaning, go_on = held_cleaning(mocker)
    moves = RecordMoves(model, queue)
    move_to(qtbot, moves, to(roots, "Jane/Foo"))
    qtbot.waitUntil(cleaning.is_set, timeout=WAIT)
    (first,) = moves_in(queue)
    model.path = roots[ARCHIVE_ID] / "Jane" / "Foo" / "info.rehu"
    there = replace(to(roots, "Smith/Foo"), source_root=roots[ARCHIVE_ID], source_root_id=ARCHIVE_ID)

    move_to(qtbot, moves, there)

    (_first, job) = moves_in(queue)
    assert job.source == model.path and job.mode is MoveMode.COPY
    assert queue.jobs()[0].state is JobState.RUNNING and queue.jobs()[0].stop_requested is None
    go_on.set()
    qtbot.waitUntil(lambda: first.phase is MovePhase.DONE and job.phase is MovePhase.DONE, timeout=WAIT)
    assert (roots[ARCHIVE_ID] / "Smith" / "Foo" / "content.zip").read_bytes() == b"content"
    assert not record.parent.exists() and not (roots[ARCHIVE_ID] / "Jane" / "Foo").exists()
    model.move_failed.assert_not_called()


def test_a_rename_while_the_original_is_removed_is_made_at_once(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path], mocker: MockerFixture
) -> None:
    """A place a plain rename reaches from the record's new place is renamed to at once, with no task, the move
    finishing left alone.

    **Test steps:**

    * hold a move as it removes its original, the document at the record's new place
    * choose a place on the new place's volume, and check the rename was made and no task queued or stopped
    """
    cleaning, go_on = held_cleaning(mocker)
    moves = RecordMoves(model, queue)
    move_to(qtbot, moves, to(roots, "Jane/Foo"))
    qtbot.waitUntil(cleaning.is_set, timeout=WAIT)
    (first,) = moves_in(queue)
    model.path = roots[ARCHIVE_ID] / "Jane" / "Foo" / "info.rehu"
    mocker.patch(f"{MODULE}.same_volume", return_value=True)
    mocker.patch(f"{MODULE}.verifies_rename", return_value=False)
    model.move_in_root.return_value = True

    moves.move(replace(to(roots, "Smith/Foo"), source_root=roots[ARCHIVE_ID], source_root_id=ARCHIVE_ID))

    model.move_in_root.assert_called_once_with(roots[ARCHIVE_ID] / "Smith", "Foo", roots[ARCHIVE_ID])
    assert moves_in(queue) == [first]
    assert queue.jobs()[0].state is JobState.RUNNING and queue.jobs()[0].stop_requested is None
    go_on.set()
    qtbot.waitUntil(lambda: first.phase is MovePhase.DONE, timeout=WAIT)
