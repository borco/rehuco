"""Tests for a new destination on the volume a move's copy is on (#743): the move keeps its copy, its row and its turn,
and is called after the new place.

The fixtures and helpers of :mod:`test_record_moves_replace` and its sibling are imported by name; every place here is
under one temporary folder, so on one volume, and what makes each a copy is the fixture's word that the original is not.
"""

import threading
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Any
from unittest.mock import Mock
from uuid import UUID

from pytest import mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.documents.record_moves import RecordMoves
from rehuco_core import (
    REHUMOVE_SUFFIX,
    JobState,
    MoveMode,
    MovePhase,
    MoveRecordJob,
    NewPlace,
    Redirected,
    RedirectRequest,
    TaskQueue,
)

from rehuco_agent_tests.documents.test_record_moves_replace import (  # noqa: F401  # pylint: disable=unused-import
    ARCHIVE_ID,
    MODULE,
    WAIT,
    fixture_model,
    fixture_queue,
    fixture_record,
    fixture_roots,
    held,
    held_checking,
    move_of,
    move_to,
    moves_in,
    to,
)
from rehuco_agent_tests.documents.test_record_moves_replace_started import serial_of, staged


def state_of(queue: TaskQueue, serial: int) -> JobState:
    """The state a row shows.

    :param queue: the queue.
    :param serial: the row.
    :returns: its state.
    """
    return next(status.state for status in queue.jobs() if status.serial == serial)


def copied(
    qtbot: QtBot,
    moves: RecordMoves,
    queue: TaskQueue,
    roots: dict[UUID, Path],
    mocker: MockerFixture,
) -> tuple[MoveRecordJob, int, threading.Event]:
    """Have the record moved to ``Jane/Foo``, and hold that move as it is about to check its copy.

    :param qtbot: pytest-qt fixture.
    :param moves: the record's moves.
    :param queue: the queue.
    :param roots: the roots' folders.
    :param mocker: pytest-mock fixture.
    :returns: the move, its row, and what lets it go on.
    """
    checking, go_on = held_checking(mocker, copied=True)
    move_to(qtbot, moves, to(roots, "Jane/Foo"))
    qtbot.waitUntil(checking.is_set, timeout=WAIT)
    (job,) = moves_in(queue)
    return job, serial_of(queue, job), go_on


def asked(job: MoveRecordJob) -> bool:
    """Whether the move holds a request to go elsewhere, which its run takes up at its next checkpoint.

    :param job: the move.
    :returns: the answer.
    """
    redirects = job._MoveRecordJob__redirects  # type: ignore[attr-defined]  # pylint: disable=protected-access
    return redirects._MoveRedirects__request is not None  # pylint: disable=protected-access


def landed_at(roots: dict[UUID, Path], where: str) -> None:
    """Check the record is at one place of the archive alone, its content whole, and nothing staged.

    :param roots: the roots' folders.
    :param where: the place.
    """
    assert (roots[ARCHIVE_ID] / where / "content.zip").read_bytes() == b"content"
    assert [path.parent for path in roots[ARCHIVE_ID].rglob("info.rehu")] == [roots[ARCHIVE_ID] / where]
    assert not staged(roots) and not list(roots[ARCHIVE_ID].rglob(f"*{REHUMOVE_SUFFIX}"))


def test_a_running_move_keeps_its_row_and_goes_to_the_new_place(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path], mocker: MockerFixture
) -> None:
    """The same move, in the same row, goes to the new place and is called after it, the change heard by the record's
    documents; the old place goes.

    **Test steps:**

    * hold a move as it checks its copy, and choose another place
    * let it go, and check the row is the same one, named after the new place, and the change was heard while it was
      pending
    * check the record is at the new place alone
    """
    moves = RecordMoves(model, queue)
    heard: list[str] = []
    moves.pending_changed.connect(lambda: moves.pending and heard.append(moves.pending.status.label))
    job, serial, go_on = copied(qtbot, moves, queue, roots, mocker)

    moves.move(to(roots, "Smith/Foo"))
    # let it go only once it was asked: else it may land first, and a slow runner's new place is a second move's
    qtbot.waitUntil(lambda: asked(job), timeout=WAIT)
    go_on.set()

    qtbot.waitUntil(lambda: job.phase is MovePhase.DONE, timeout=WAIT)
    qtbot.waitUntil(lambda: str(Path("Smith", "Foo")) in queue.jobs()[0].label, timeout=WAIT)
    assert moves_in(queue) == [job] and serial_of(queue, job) == serial
    landed_at(roots, "Smith/Foo")
    assert not (roots[ARCHIVE_ID] / "Jane").exists()
    model.move_failed.assert_not_called()


def test_a_paused_move_stays_paused_and_the_record_s_other_rows_go(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path], mocker: MockerFixture, record: Path
) -> None:
    """A paused move goes to the new place and stays paused, in its turn; another row of the record is dropped.

    **Test steps:**

    * pause a move that copied, and have a canceled move of the same record after it
    * choose another place, and check the paused row alone is left, paused, called after the new place, which the
      record's document hears
    * resume it, and check the record landed there
    """
    moves = RecordMoves(model, queue)
    job, serial, go_on = copied(qtbot, moves, queue, roots, mocker)
    queue.pause_job(serial)
    go_on.set()
    qtbot.waitUntil(lambda: state_of(queue, serial) is JobState.PAUSED, timeout=WAIT)
    with held(queue):
        other = queue.enqueue(move_of(record, roots, into=PurePosixPath("Doe"), new_name="Foo"))
        queue.cancel(other)
        qtbot.waitUntil(lambda: state_of(queue, other) is JobState.CANCELED, timeout=WAIT)

        with qtbot.waitSignal(moves.pending_changed, timeout=WAIT):
            move_to(qtbot, moves, to(roots, "Smith/Foo"))

        assert moves_in(queue) == [job] and serial_of(queue, job) == serial
        assert state_of(queue, serial) is JobState.PAUSED
        qtbot.waitUntil(
            lambda: moves.pending is not None and str(Path("Smith", "Foo")) in moves.pending.status.label, timeout=WAIT
        )
        assert (roots[ARCHIVE_ID] / "Smith" / "Foo" / REHUMOVE_SUFFIX).is_file()
        assert not (roots[ARCHIVE_ID] / "Jane").exists()

    queue.resume_job(serial)
    qtbot.waitUntil(lambda: job.phase is MovePhase.DONE, timeout=WAIT)
    landed_at(roots, "Smith/Foo")
    model.move_failed.assert_not_called()


def test_a_failed_move_goes_on_at_once_at_the_new_place(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path], mocker: MockerFixture
) -> None:
    """A move whose place was taken as it was about to land is retried by choosing another, with its copy.

    **Test steps:**

    * have a file put in the place of a move that copied, and wait for it to fail
    * choose another place, and check the same row ran again and the record landed there
    """
    moves = RecordMoves(model, queue)
    job, serial, go_on = copied(qtbot, moves, queue, roots, mocker)
    place = roots[ARCHIVE_ID] / "Jane" / "Foo"
    (place / REHUMOVE_SUFFIX).unlink()
    (place / "theirs.txt").touch()
    go_on.set()
    qtbot.waitUntil(lambda: state_of(queue, serial) is JobState.FAILED, timeout=WAIT)
    assert staged(roots)

    move_to(qtbot, moves, to(roots, "Smith/Foo"))

    qtbot.waitUntil(lambda: state_of(queue, serial) is JobState.DONE, timeout=WAIT)
    assert moves_in(queue) == [job]
    landed_at(roots, "Smith/Foo")
    assert [path.name for path in place.iterdir()] == ["theirs.txt"]


def test_a_place_that_cannot_be_reserved_leaves_the_move_and_says_why(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path], mocker: MockerFixture
) -> None:
    """A taken place changes nothing about the move, and the banner names the move, the place and the reason.

    **Test steps:**

    * pause a move that copied, and choose a place something is in
    * check the banner, and that the row, its name and its place are as they were
    """
    moves = RecordMoves(model, queue)
    job, serial, go_on = copied(qtbot, moves, queue, roots, mocker)
    queue.pause_job(serial)
    go_on.set()
    qtbot.waitUntil(lambda: state_of(queue, serial) is JobState.PAUSED, timeout=WAIT)
    before = queue.jobs()
    (roots[ARCHIVE_ID] / "Smith" / "Foo").mkdir(parents=True)
    (roots[ARCHIVE_ID] / "Smith" / "Foo" / "theirs.txt").touch()

    move_to(qtbot, moves, to(roots, "Smith/Foo"))

    qtbot.waitUntil(lambda: model.move_failed.called, timeout=WAIT)
    (told,) = model.move_failed.call_args.args
    assert told.startswith(f"{before[0].label} keeps its destination; ") and "already" in told
    assert str(Path("Smith", "Foo")) in told
    assert queue.jobs() == before and moves_in(queue) == [job]
    assert job.into == PurePosixPath("Jane")
    assert (roots[ARCHIVE_ID] / "Jane" / "Foo" / REHUMOVE_SUFFIX).is_file()


def asked_late(mocker: MockerFixture, first: Callable[[MoveRecordJob], None]) -> None:
    """Have something happen to a move right before it is asked to go elsewhere.

    :param mocker: pytest-mock fixture.
    :param first: what happens.
    """
    redirect = MoveRecordJob.redirect

    def late(job: MoveRecordJob, place: NewPlace, keep: Callable[[], bool]) -> RedirectRequest:
        """Ask once it happened."""
        first(job)
        return redirect(job, place, keep)

    mocker.patch.object(MoveRecordJob, "redirect", late)


@mark.parametrize("mode", [MoveMode.RENAME, MoveMode.COPY])
def test_a_move_that_landed_as_it_was_asked_is_moved_on_from_there(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path], mocker: MockerFixture, mode: MoveMode
) -> None:
    """A move past its last step as it is asked keeps its destination, and another starts from where it put the record:
    a rename when the new place is on that volume.

    **Test steps:**

    * have a move land right before it is asked to go elsewhere
    * check a second move was queued from the first one's root, a rename or a copy as that volume says
    * check the record ended at the last place alone
    """
    moves = RecordMoves(model, queue)
    first, _serial, go_on = copied(qtbot, moves, queue, roots, mocker)

    def landing(job: MoveRecordJob) -> None:
        """Let the move land."""
        go_on.set()
        until = threading.Event()
        while job.phase is not MovePhase.DONE:
            until.wait(0.01)
        mocker.patch(f"{MODULE}.same_volume", return_value=mode is MoveMode.RENAME)

    asked_late(mocker, landing)

    move_to(qtbot, moves, to(roots, "Smith/Foo"))

    job = moves_in(queue)[-1]
    assert job is not first
    assert (job.mode, job.source_root) == (mode, ARCHIVE_ID)
    qtbot.waitUntil(lambda: job.phase is MovePhase.DONE, timeout=WAIT)
    landed_at(roots, "Smith/Foo")


def test_a_move_canceled_as_it_was_asked_is_replaced(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path], mocker: MockerFixture
) -> None:
    """A move canceled from the Tasks list as another place is chosen takes its copy back, and a new one is queued.

    **Test steps:**

    * have a move canceled right before it is asked to go elsewhere
    * check a new move took the record there, with nothing left of the first
    """
    moves = RecordMoves(model, queue)
    first, serial, go_on = copied(qtbot, moves, queue, roots, mocker)

    def canceling(_job: MoveRecordJob) -> None:
        """Cancel it, and let it stop."""
        queue.cancel(serial)
        go_on.set()

    asked_late(mocker, canceling)

    move_to(qtbot, moves, to(roots, "Smith/Foo"))

    (job,) = moves_in(queue)
    assert job is not first
    qtbot.waitUntil(lambda: job.phase is MovePhase.DONE, timeout=WAIT)
    qtbot.waitUntil(lambda: not (roots[ARCHIVE_ID] / "Jane").exists() and not staged(roots), timeout=WAIT)
    landed_at(roots, "Smith/Foo")


def test_a_row_that_reads_as_running_still_is_waited_for_and_left(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path], mocker: MockerFixture
) -> None:
    """A move changed while it was not running may read as running, its row not settled yet or its next run begun: it is
    looked at again for a moment, and one that is running is not retried.

    **Test steps:**

    * have a running move answer that it was idle, and choose another place
    * check it was not retried, and still runs
    """
    mocker.patch(f"{MODULE}.STOPPING_TIMEOUT", 0.05)
    retry = mocker.spy(queue, "retry")
    moves = RecordMoves(model, queue)
    job, serial, go_on = copied(qtbot, moves, queue, roots, mocker)

    def idle(_job: MoveRecordJob, place: NewPlace, keep: Callable[[], bool]) -> Any:
        """Answer as a move not running does."""
        return RedirectRequest(place, keep, answer=Redirected.CHANGED, idle=True)

    mocker.patch.object(MoveRecordJob, "redirect", idle)

    move_to(qtbot, moves, to(roots, "Smith/Foo"))

    retry.assert_not_called()
    assert state_of(queue, serial) is JobState.RUNNING
    go_on.set()
    qtbot.waitUntil(lambda: job.phase is MovePhase.DONE, timeout=WAIT)
