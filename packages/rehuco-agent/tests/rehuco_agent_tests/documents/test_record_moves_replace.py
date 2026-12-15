"""Tests for one move per record (#740): what a new destination does to the move a record has pending, and how that
move is read and announced.

The queue is a real :class:`~rehuco_core.TaskQueue` over real records under two temporary roots, since what is tested is
the reservations and rows left behind. **A gate job holds the chain**, so a move stays queued until the test lets go.
"""

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Any, Final
from unittest.mock import Mock
from uuid import UUID

from pytest import fixture, mark, param
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.documents.name_suggestion_model import RootDestination
from rehuco_agent.documents.pending_move import MoveStanding, PendingMove, pending_moves
from rehuco_agent.documents.record_moves import RecordMoves
from rehuco_agent.documents.rehu_document_model import RehuDocumentModel
from rehuco_core import (
    BUCKETS_GUARD,
    DEFAULT_RECORD_MOVE_HOST,
    DEFAULT_TEMPORARY_FOLDER,
    RECORD_MOVE_KIND,
    BucketChain,
    JobControl,
    JobState,
    MoveMode,
    MovePhase,
    MoveRecordJob,
    MoveStep,
    PendingStep,
    RecordMoveHost,
    TaskJobBase,
    TaskQueue,
    generate_checksums,
)

MODULE: Final = "rehuco_agent.documents.record_moves"
ROOT_ID: Final = UUID("00000000-0000-0000-0000-000000000001")
ARCHIVE_ID: Final = UUID("00000000-0000-0000-0000-000000000002")
WAIT: Final = 10_000
"""How long an effect is waited for, in milliseconds: a guard against a hang."""


class GateJob(TaskJobBase):
    """Holds the chain until :attr:`gate` is set."""

    label = "Gate"

    def __init__(self) -> None:
        super().__init__()
        self.gate: Final = threading.Event()

    def run(self, control: JobControl) -> None:
        """Wait for the gate.

        :param control: unused.
        """
        del control
        self.gate.wait(WAIT / 1000)


@fixture(name="roots")
def fixture_roots(tmp_path: Path, real_path_stat: None) -> dict[UUID, Path]:
    """The record's root and another, each there.

    :param tmp_path: pytest's folder.
    :param real_path_stat: the real ``Path.stat``, for the real files under them.
    :returns: their folders, by id.
    """
    del real_path_stat
    roots = {ROOT_ID: tmp_path / "tutorials", ARCHIVE_ID: tmp_path / "archive"}
    for folder in roots.values():
        folder.mkdir()
    return roots


@fixture(name="record")
def fixture_record(roots: dict[UUID, Path]) -> Path:
    """A folder record with its checksums.

    :param roots: the roots' folders.
    :returns: its ``.rehu`` file.
    """
    folder = roots[ROOT_ID] / "Old" / "Foo"
    folder.mkdir(parents=True)
    (folder / "content.zip").write_bytes(b"content")
    record = folder / "info.rehu"
    record.write_text("{}")
    generate_checksums(record)
    return record


@fixture(name="model")
def fixture_model(record: Path, roots: dict[UUID, Path], mocker: MockerFixture) -> Iterator[Mock]:
    """The record's document, with every place on another volume and the app's host mapping the roots.

    :param record: the record.
    :param roots: the roots' folders.
    :param mocker: pytest-mock fixture.
    :returns: it.
    """
    host = Mock(spec=RecordMoveHost)
    host.root_folder.side_effect = roots.get
    host.temporary_folder.return_value = DEFAULT_TEMPORARY_FOLDER
    host.root_file.return_value = None
    host.save_pending.return_value = False
    DEFAULT_RECORD_MOVE_HOST.install(host)
    mocker.patch(f"{MODULE}.same_volume", return_value=False)
    model = Mock(spec=RehuDocumentModel)
    model.path, model.label, model.loading = record, "Foo", False
    model.document.id = "an-id"
    model.prepare_move.return_value = True
    yield model
    DEFAULT_RECORD_MOVE_HOST.install(None)


@fixture(name="queue")
def fixture_queue() -> Iterator[TaskQueue]:
    """A running queue, shut down after the test.

    :returns: it.
    """
    queue = TaskQueue()
    yield queue
    queue.shutdown()


@contextmanager
def held(queue: TaskQueue) -> Iterator[None]:
    """Keep every move queued while inside.

    :param queue: the queue.
    :returns: the hold.
    """
    gate = GateJob()
    queue.enqueue(gate)
    try:
        yield
    finally:
        gate.gate.set()


def to(roots: dict[UUID, Path], relative: str, root_id: UUID = ARCHIVE_ID) -> RootDestination:
    """A place the path row offers.

    :param roots: the roots' folders.
    :param relative: the place under its root.
    :param root_id: the root.
    :returns: the place.
    """
    return RootDestination("Root", PurePosixPath(relative), roots[root_id], root_id, False, roots[ROOT_ID], ROOT_ID)


def moves_in(queue: TaskQueue) -> list[MoveRecordJob]:
    """The moves the queue holds, in its order.

    :param queue: the queue.
    :returns: the jobs.
    """
    jobs = (queue.job(status.serial) for status in queue.jobs())
    return [job for job in jobs if isinstance(job, MoveRecordJob)]


def settled(moves: RecordMoves) -> Callable[[], bool]:
    """Whether the last move asked for is queued, or refused.

    :param moves: the moves.
    :returns: the question, for ``waitUntil``.
    """
    queueing = moves._RecordMoves__queueing  # type: ignore[attr-defined]  # pylint: disable=protected-access
    return lambda: queueing is None or not queueing.thread.is_alive()


def move_to(qtbot: QtBot, moves: RecordMoves, place: RootDestination) -> None:
    """Choose a place and wait for what it queues.

    :param qtbot: pytest-qt fixture.
    :param moves: the moves.
    :param place: the place.
    """
    moves.move(place)
    qtbot.waitUntil(settled(moves), timeout=WAIT)


# region a new destination
def test_a_new_destination_replaces_a_queued_move(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path]
) -> None:
    """The second place chosen is the one the record goes to, and the first leaves nothing: no row, no reservation.

    **Test steps:**

    * with the chain held, choose a place, check it is reserved, then choose another
    * check one move is queued, to the second, the first's folders gone and nothing said on the banner
    * let the chain go, and check the record landed at the second place only
    """
    moves = RecordMoves(model, queue)
    with held(queue):
        move_to(qtbot, moves, to(roots, "Jane/Foo"))
        assert (roots[ARCHIVE_ID] / "Jane" / "Foo" / ".rehumove").is_file()

        move_to(qtbot, moves, to(roots, "Smith/Foo"))

        (job,) = moves_in(queue)
        assert job.into == PurePosixPath("Smith")
        qtbot.waitUntil(lambda: not (roots[ARCHIVE_ID] / "Jane").exists(), timeout=WAIT)
        model.move_failed.assert_not_called()

    landed = roots[ARCHIVE_ID] / "Smith" / "Foo"
    qtbot.waitUntil(lambda: job.phase is MovePhase.DONE, timeout=WAIT)
    assert sorted(path.name for path in landed.iterdir()) == ["content.zip", "info.checksum", "info.rehu"]
    assert not model.path.exists()


def test_a_move_still_checking_the_original_is_replaced(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path], mocker: MockerFixture
) -> None:
    """A running move that has copied nothing yet is canceled, and the new one runs after it.

    **Test steps:**

    * hold the first move inside the check of the original, and choose another place
    * let the check go, and check the record landed at the second place and the first holds nothing
    """
    checking, go_on = threading.Event(), threading.Event()
    verify = MoveRecordJob._MoveRecordJob__verify  # type: ignore[attr-defined]  # pylint: disable=protected-access

    def slow(job: MoveRecordJob, *args: Any, **kwargs: Any) -> object:
        """Verify once the test says so."""
        checking.set()
        go_on.wait(WAIT / 1000)
        return verify(job, *args, **kwargs)

    mocker.patch.object(MoveRecordJob, "_MoveRecordJob__verify", slow)
    moves = RecordMoves(model, queue)
    move_to(qtbot, moves, to(roots, "Jane/Foo"))
    qtbot.waitUntil(checking.is_set, timeout=WAIT)

    moves.move(to(roots, "Smith/Foo"))
    qtbot.waitUntil(lambda: [job.into for job in moves_in(queue)] == [PurePosixPath("Smith")], timeout=WAIT)
    (job,) = moves_in(queue)
    go_on.set()

    qtbot.waitUntil(lambda: job.phase is MovePhase.DONE, timeout=WAIT)
    assert (roots[ARCHIVE_ID] / "Smith" / "Foo" / "info.rehu").is_file()
    assert not (roots[ARCHIVE_ID] / "Jane").exists()


def test_the_same_destination_again_does_nothing(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path]
) -> None:
    """The place the record is going to already changes nothing, saves nothing and says nothing, whatever the record is
    called by now.

    **Test steps:**

    * choose a place, then the same one with the document labeled otherwise
    * check the first move is the only one, the document prepared once, nothing on the banner
    """
    moves = RecordMoves(model, queue)
    with held(queue):
        move_to(qtbot, moves, to(roots, "Jane/Foo"))
        (job,) = moves_in(queue)
        model.label = "Foo, retitled"

        move_to(qtbot, moves, to(roots, "Jane/Foo"))

        assert moves_in(queue) == [job]
        model.prepare_move.assert_called_once()
        model.move_failed.assert_not_called()


def test_quick_clicks_leave_the_last_place(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path]
) -> None:
    """Places chosen before the first is even queued are taken in order, so the last one wins; a click on the one just
    chosen is not another.

    **Test steps:**

    * hold the first move as it is being queued, and choose a second place, twice, then the first, then the second
    * let go, and check one move is queued, to the second place, the document prepared once per place chosen
    """
    entered, go_on = threading.Event(), threading.Event()
    enqueue = queue.enqueue

    def slow(job: Any) -> int:
        """Enqueue once the test says so."""
        entered.set()
        go_on.wait(WAIT / 1000)
        return enqueue(job)

    moves = RecordMoves(model, queue)
    with held(queue):
        queue.enqueue = slow  # type: ignore[method-assign]
        moves.move(to(roots, "Jane/Foo"))
        qtbot.waitUntil(entered.is_set, timeout=WAIT)
        for place in ("Smith/Foo", "Smith/Foo", "Jane/Foo", "Smith/Foo"):
            moves.move(to(roots, place))
        go_on.set()
        qtbot.waitUntil(settled(moves), timeout=WAIT)

        (job,) = moves_in(queue)
        assert job.into == PurePosixPath("Smith")
        assert model.prepare_move.call_count == 4
        model.move_failed.assert_not_called()


@mark.parametrize(
    ("place", "told"),
    [param("Jane/Foo", False, id="the-same-place"), param("Jane/Foo/Bar", True, id="a-place-kept-out")],
)
def test_a_place_chosen_in_two_documents_at_once_is_judged_as_it_is_queued(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path], place: str, told: bool
) -> None:
    """The queue reads empty as the second document is asked; once its turn comes the first one's move is there.

    **Test steps:**

    * hold the first document's move as it is being queued, and choose a place in a second one of the same record
    * let go, and check the first move is the only one, the banner told only of a place that is kept out
    """
    entered, go_on = threading.Event(), threading.Event()
    enqueue = queue.enqueue

    def slow(job: Any) -> int:
        """Enqueue once the test says so."""
        entered.set()
        go_on.wait(WAIT / 1000)
        return enqueue(job)

    first, second = RecordMoves(model, queue), RecordMoves(model, queue)
    with held(queue):
        queue.enqueue = slow  # type: ignore[method-assign]
        first.move(to(roots, "Jane/Foo"))
        qtbot.waitUntil(entered.is_set, timeout=WAIT)
        second.move(to(roots, place))
        go_on.set()
        qtbot.waitUntil(settled(second), timeout=WAIT)
        qtbot.wait(20)  # a refusal would arrive on the relay

        (job,) = moves_in(queue)
        assert (job.into, job.new_name) == (PurePosixPath("Jane"), "Foo")
        assert model.move_failed.called is told


def test_a_place_that_cannot_be_reserved_leaves_the_old_move(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path]
) -> None:
    """A new place that is taken is refused with the reason, and the move the record had is as it was.

    **Test steps:**

    * choose a place, then one something is at
    * check the banner says so, and the first move and its reservation are still there
    """
    (roots[ARCHIVE_ID] / "Smith" / "Foo").mkdir(parents=True)
    moves = RecordMoves(model, queue)
    with held(queue):
        move_to(qtbot, moves, to(roots, "Jane/Foo"))
        (job,) = moves_in(queue)

        move_to(qtbot, moves, to(roots, "Smith/Foo"))

        qtbot.waitUntil(lambda: model.move_failed.called, timeout=WAIT)
        assert "was not queued" in model.move_failed.call_args.args[0]
        assert moves_in(queue) == [job]
        assert (roots[ARCHIVE_ID] / "Jane" / "Foo" / ".rehumove").is_file()


def test_a_place_inside_the_reserved_one_is_refused(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path]
) -> None:
    """A reserved folder goes whole when it is given back, so a new place inside it would go with it.

    **Test steps:**

    * choose a place, then one inside it
    * check the banner names the move in the way, which stays
    """
    moves = RecordMoves(model, queue)
    with held(queue):
        move_to(qtbot, moves, to(roots, "Jane/Foo"))
        (job,) = moves_in(queue)

        move_to(qtbot, moves, to(roots, "Jane/Foo/Bar"))

        assert "it is inside the place" in model.move_failed.call_args.args[0]
        assert moves_in(queue) == [job]


@mark.parametrize("landed", [True, False])
def test_a_rename_at_once_replaces_the_queued_move_once_it_landed(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path], mocker: MockerFixture, landed: bool
) -> None:
    """A place on the record's own volume is renamed to at once; the queued move goes only when that worked.

    **Test steps:**

    * queue a copy, then choose a place in the record's own root, the rename landing or not
    * check the copy left the queue only when it landed
    """
    moves = RecordMoves(model, queue)
    with held(queue):
        move_to(qtbot, moves, to(roots, "Jane/Foo"))
        mocker.patch(f"{MODULE}.same_volume", return_value=True)
        model.move_in_root.return_value = landed

        moves.move(to(roots, "New/Foo", ROOT_ID))

        model.move_in_root.assert_called_once_with(roots[ROOT_ID] / "New", "Foo", roots[ROOT_ID])
        assert len(moves_in(queue)) == (0 if landed else 1)


def test_a_failure_after_queuing_takes_back_the_new_move(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path], mocker: MockerFixture
) -> None:
    """A move that would be the record's second does not stay queued when reserving it went wrong unexpectedly.

    **Test steps:**

    * queue a move, make the next reservation raise, and choose another place
    * check the first is the only move, and the banner names the error
    """
    moves = RecordMoves(model, queue)
    with held(queue):
        move_to(qtbot, moves, to(roots, "Jane/Foo"))
        (job,) = moves_in(queue)
        mocker.patch.object(MoveRecordJob, "reserve_queued", side_effect=RuntimeError("boom"))

        move_to(qtbot, moves, to(roots, "Smith/Foo"))

        qtbot.waitUntil(lambda: model.move_failed.called, timeout=WAIT)
        assert model.move_failed.call_args.args[0].endswith("was not queued: boom")
        assert moves_in(queue) == [job]


def test_a_failure_once_the_old_move_went_keeps_the_new_one(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path], mocker: MockerFixture
) -> None:
    """Past the replacement the new move is the record's only one, so nothing that goes wrong then takes it away.

    **Test steps:**

    * queue a move, make naming the next one's temporary folder raise, and choose another place
    * check the second is the only move, and nothing was said
    """
    moves = RecordMoves(model, queue)
    with held(queue):
        move_to(qtbot, moves, to(roots, "Jane/Foo"))
        mocker.patch.object(MoveRecordJob, "name_queued", side_effect=RuntimeError("boom"))

        move_to(qtbot, moves, to(roots, "Smith/Foo"))

        (job,) = moves_in(queue)
        assert job.into == PurePosixPath("Smith")
        model.move_failed.assert_not_called()


def test_a_move_that_began_copying_meanwhile_is_not_replaced(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path], mocker: MockerFixture
) -> None:
    """The record's move is judged again once the new place is held: one that has begun to copy by then stays.

    **Test steps:**

    * queue a move, and have it note a first file while the next one reserves its place
    * check the first move stays, the new place is free again, and the banner says why
    """
    moves = RecordMoves(model, queue)
    with held(queue):
        move_to(qtbot, moves, to(roots, "Jane/Foo"))
        (job,) = moves_in(queue)
        reserve = MoveRecordJob.reserve_queued

        def meanwhile(new: MoveRecordJob, keep: Callable[[], bool]) -> str | None:
            """Reserve, the first move copying its first file beside it."""
            refused = reserve(new, keep)
            job.journal.wrote("content.zip")
            return refused

        mocker.patch.object(MoveRecordJob, "reserve_queued", meanwhile)
        move_to(qtbot, moves, to(roots, "Smith/Foo"))

        qtbot.waitUntil(lambda: model.move_failed.called, timeout=WAIT)
        assert "has started copying" in model.move_failed.call_args.args[0]
        assert moves_in(queue) == [job]
        qtbot.waitUntil(lambda: not (roots[ARCHIVE_ID] / "Smith").exists(), timeout=WAIT)


def test_a_replaced_move_whose_root_is_off_says_its_place_stays(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path], mocker: MockerFixture
) -> None:
    """A place whose share does not answer cannot be given back, and with the row gone only the banner says so.

    **Test steps:**

    * queue a move whose copy is never taken back, and replace it
    * check the new move is the only one, and the banner names the place left reserved
    """
    mocker.patch(f"{MODULE}.GIVE_BACK_TIMEOUT", 0.05)
    mocker.patch.object(MoveRecordJob, "abandon")
    moves = RecordMoves(model, queue)
    with held(queue):
        move_to(qtbot, moves, to(roots, "Jane/Foo"))
        move_to(qtbot, moves, to(roots, "Smith/Foo"))

        qtbot.waitUntil(lambda: model.move_failed.called, timeout=WAIT)
        assert str(roots[ARCHIVE_ID] / "Jane" / "Foo") in model.move_failed.call_args.args[0]
        assert [job.into for job in moves_in(queue)] == [PurePosixPath("Smith")]


@mark.parametrize("taken", [True, False])
def test_a_task_rename_replaces_a_copy_only_into_a_free_place(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path], mocker: MockerFixture, taken: bool
) -> None:
    """A rename reserves nothing, so whether its place is free is asked before the old move goes.

    **Test steps:**

    * queue a copy, then choose a bucketed place on the record's own volume, taken or not
    * check the copy stays when it is taken, the banner saying so, and the rename replaces it when not
    """
    if taken:
        (roots[ROOT_ID] / "New" / "Foo").mkdir(parents=True)
    moves = RecordMoves(model, queue)
    with held(queue):
        move_to(qtbot, moves, to(roots, "Jane/Foo"))
        mocker.patch(f"{MODULE}.same_volume", return_value=True)

        move_to(qtbot, moves, replace(to(roots, "New/Foo", ROOT_ID), bucketed=(1,)))
        qtbot.wait(20)

        (job,) = moves_in(queue)
        assert job.mode is (MoveMode.COPY if taken else MoveMode.RENAME)
        assert model.move_failed.called is taken
        assert not taken or "already exists" in model.move_failed.call_args.args[0]


def test_a_canceled_move_still_stopping_is_not_the_records_move(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path], mocker: MockerFixture
) -> None:
    """Asked for again while its cancel is being obeyed, a place is not *already going*: it is asked for anew.

    **Test steps:**

    * hold a move inside the check of the original, cancel it, and choose another place
    * check the new move is queued beside it; let the check go, and check the record landed at the new place
    """
    checking, go_on = threading.Event(), threading.Event()
    verify = MoveRecordJob._MoveRecordJob__verify  # type: ignore[attr-defined]  # pylint: disable=protected-access

    def slow(job: MoveRecordJob, *args: Any, **kwargs: Any) -> object:
        """Verify once the test says so."""
        checking.set()
        go_on.wait(WAIT / 1000)
        return verify(job, *args, **kwargs)

    mocker.patch.object(MoveRecordJob, "_MoveRecordJob__verify", slow)
    moves = RecordMoves(model, queue)
    move_to(qtbot, moves, to(roots, "Jane/Foo"))
    qtbot.waitUntil(checking.is_set, timeout=WAIT)
    queue.cancel(next(status.serial for status in queue.jobs()))

    move_to(qtbot, moves, to(roots, "Jane/Foo"))
    qtbot.waitUntil(lambda: model.move_failed.called, timeout=WAIT)
    assert "is reserved by a move" in model.move_failed.call_args.args[0]
    move_to(qtbot, moves, to(roots, "Smith/Foo"))
    (_canceled, job) = moves_in(queue)
    go_on.set()

    qtbot.waitUntil(lambda: job.phase is MovePhase.DONE, timeout=WAIT)
    assert (roots[ARCHIVE_ID] / "Smith" / "Foo" / "info.rehu").is_file()


def test_a_place_chosen_again_drops_the_records_other_move(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path]
) -> None:
    """A canceled move retried beside a newer one gives the record two; choosing either's place leaves that one.

    **Test steps:**

    * cancel a move, queue another, retry the first, then choose the first's place
    * check the first is the only one left going
    """
    moves = RecordMoves(model, queue)
    with held(queue):
        move_to(qtbot, moves, to(roots, "Jane/Foo"))
        (first,) = moves_in(queue)
        serial = next(status.serial for status in queue.jobs() if queue.job(status.serial) is first)
        queue.cancel(serial)
        move_to(qtbot, moves, to(roots, "Smith/Foo"))
        queue.retry(serial)

        move_to(qtbot, moves, to(roots, "Jane/Foo"))

        assert moves_in(queue) == [first]


@mark.parametrize("refused", [True, False])
def test_an_answer_about_a_record_no_longer_shown_is_not_told_on_the_next(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path], mocker: MockerFixture, refused: bool
) -> None:
    """A preview that moved on does not say another record's move on its banner, refused or failed later.

    **Test steps:**

    * choose a place, and load no record in its place before the answer is heard
    * check the banner hears neither the refusal nor the move's later failure
    """
    if refused:
        mocker.patch.object(MoveRecordJob, "reserve_queued", return_value="taken")
    moves = RecordMoves(model, queue)
    with held(queue):
        moves.move(to(roots, "Jane/Foo"))
        done = settled(moves)
        model.path, model.loading = None, True
        model.path_changed.connect.call_args.args[0](None)
        qtbot.waitUntil(done, timeout=WAIT)
        for job in queue.jobs():
            queue.fail(job.serial, "no")
        qtbot.wait(50)

        model.move_failed.assert_not_called()


# endregion


# region what is pending
def test_a_record_being_queued_for_elsewhere_or_landed_is_leaving(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path]
) -> None:
    """A rename is made in place from the click on a destination, before its move is in the queue, and once the record
    is at its new place.

    **Test steps:**

    * hold the buckets' guard so a chosen place is not queued yet, and ask about renames beside the record and there
    * let it queue, put the move in its cleanup, and ask about a rename at the new place
    """
    moves = RecordMoves(model, queue)
    with held(queue):
        with BUCKETS_GUARD:
            moves.move(to(roots, "Jane/Foo"))
            assert moves.leaving(to(roots, "Old/Bar", ROOT_ID))
            assert not moves.leaving(to(roots, "Jane/Bar"))
        qtbot.waitUntil(settled(moves), timeout=WAIT)
        qtbot.waitUntil(lambda: moves.pending is not None, timeout=WAIT)
        (job,) = moves_in(queue)
        assert not moves.leaving(to(roots, "Jane/Bar"))

        job.phase = MovePhase.CLEANUP

        assert moves.leaving(to(roots, "Jane/Bar"))
        job.phase = MovePhase.SOURCE


def test_a_move_that_failed_before_the_document_opened_is_pending_and_not_told(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path]
) -> None:
    """Its failure is old news at open, but a Retry would still take the record there.

    **Test steps:**

    * fail a queued move, then open the record's moves anew
    * check the failed move is pending, and the banner of the new opening heard nothing
    """
    earlier = RecordMoves(model, queue)
    with held(queue):
        move_to(qtbot, earlier, to(roots, "Jane/Foo"))
        queue.fail(next(status.serial for status in queue.jobs() if status.kind == RECORD_MOVE_KIND), "no")
        qtbot.waitUntil(lambda: model.move_failed.called, timeout=WAIT)
        earlier.detach()
        model.move_failed.reset_mock()

        moves = RecordMoves(model, queue)
        qtbot.wait(20)

        assert moves.pending is not None and moves.pending.failed
        model.move_failed.assert_not_called()


def test_a_retried_move_that_fails_again_at_once_is_told_again(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path]
) -> None:
    """Each failure is told, however fast the next one follows the Retry.

    **Test steps:**

    * fail a queued move and hear it; retry it and fail it again before the GUI thread looks
    * check the banner was told twice
    """
    moves = RecordMoves(model, queue)
    with held(queue):
        move_to(qtbot, moves, to(roots, "Jane/Foo"))
        qtbot.waitUntil(lambda: moves.pending is not None, timeout=WAIT)
        serial = moves.pending.status.serial if moves.pending is not None else 0
        queue.fail(serial, "first")
        qtbot.waitUntil(lambda: model.move_failed.call_count == 1, timeout=WAIT)

        queue.retry(serial)
        queue.fail(serial, "second")

        qtbot.waitUntil(lambda: model.move_failed.call_count == 2, timeout=WAIT)
        assert model.move_failed.call_args.args[0].endswith("second")


def move_of(record: Path, roots: dict[UUID, Path], **fields: Any) -> MoveRecordJob:
    """A move of the record into ``Jane/Foo`` of the other root, as far along as ``fields`` say.

    :param record: the record.
    :param roots: the roots' folders.
    :param fields: the job's own attributes to set.
    :returns: the job.
    """
    del roots
    job = MoveRecordJob(
        record, source_root=ROOT_ID, destination_root=ARCHIVE_ID, into=PurePosixPath("Jane"), new_name="Foo"
    )
    for name, value in fields.items():
        setattr(job, name, value)
    return job


@mark.parametrize(
    ("fields", "wrote", "expected"),
    [
        param({}, False, MoveStanding.COPIED_NOTHING, id="queued"),
        param({"phase": MovePhase.MOVE}, False, MoveStanding.COPIED_NOTHING, id="about-to-copy"),
        param({"phase": MovePhase.MOVE}, True, MoveStanding.COPIED, id="copying"),
        param({}, True, MoveStanding.COPIED, id="retried-with-its-copy"),
        param(
            {"phase": MovePhase.FINISH, "pending": PendingStep(MoveStep.PROMOTE)},
            True,
            MoveStanding.FINISHING,
            id="promoting",
        ),
        param({"phase": MovePhase.CLEANUP}, True, MoveStanding.FINISHING, id="removing-the-original"),
        param({"mode": MoveMode.RENAME}, False, MoveStanding.COPIED_NOTHING, id="a-rename-checking"),
        param(
            {"mode": MoveMode.RENAME, "phase": MovePhase.TARGET}, False, MoveStanding.FINISHING, id="a-rename-renamed"
        ),
    ],
)
@mark.parametrize("failed", [False, True], ids=["going", "failed"])
@mark.usefixtures("model")
def test_what_a_new_destination_would_undo(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    queue: TaskQueue,
    record: Path,
    roots: dict[UUID, Path],
    fields: dict[str, Any],
    wrote: bool,
    expected: MoveStanding,
    failed: bool,
) -> None:
    """A move can be replaced only while nothing was copied and its record has not left; a failed one that landed is
    not pending at all, only its original's remainder being left.

    **Test steps:**

    * queue a move as far along as given, failed or not
    * check its standing, and that a new place is kept out, with a reason of its own, but for one that copied nothing
    """
    with held(queue):
        job = move_of(record, roots, **fields)
        if wrote:
            job.journal.wrote("content.zip")
        serial = queue.enqueue(job)
        if failed:
            queue.fail(serial, "no")

        found = pending_moves(queue, record)

        landed = expected is MoveStanding.FINISHING and job.pending is None
        assert len(found) == (0 if failed and landed else 1)
        for move in found:
            assert move.standing is expected
            reason = move.keeps_out(to(roots, "Smith/Foo"))
            assert (reason is None) is (expected is MoveStanding.COPIED_NOTHING)
            assert reason is None or (" failed" in reason) is failed
        # only the gate runs: the move never gets its turn
        queue.remove(serial)


@mark.usefixtures("model")
def test_a_bucketed_place_is_the_same_once_its_buckets_are_read(roots: dict[UUID, Path], record: Path) -> None:
    """The place the path row offers has no buckets, and the move's has once reserved: they are one place.

    **Test steps:**

    * take a move whose buckets put it in ``Jane/f``
    * check it goes to ``Jane/Foo``, in any case, and beside ``Jane/Bar``, but not to another root or folder
    """
    job = move_of(record, roots, into=PurePosixPath("Jane/f"), chains=(BucketChain(PurePosixPath("Jane"), ("f",)),))
    move = PendingMove(Mock(), job)
    place = replace(to(roots, "Jane/Foo"), bucketed=(1,))

    assert move.goes_to(place) and move.goes_to(replace(place, relative=PurePosixPath("jane/foo")))
    assert not move.goes_to(replace(place, root_id=ROOT_ID))
    assert move.goes_beside(replace(place, relative=PurePosixPath("Jane/Bar")))
    assert not move.goes_beside(replace(place, relative=PurePosixPath("Smith/Foo")))


def test_a_failed_move_holding_its_place_is_retried_not_asked_again(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path], mocker: MockerFixture
) -> None:
    """A move failed as it was queued still holds its place: the same place again says to retry it, and another
    replaces it.

    **Test steps:**

    * have a move fail for its root's file, and check it is the record's pending move and told once
    * choose the same place: the banner says it is still held
    * choose another: the failed row goes, its place with it
    """
    moves = RecordMoves(model, queue)
    with held(queue):
        mocker.patch.object(MoveRecordJob, "name_queued", side_effect=["read-only", None])
        move_to(qtbot, moves, to(roots, "Jane/Foo"))
        qtbot.waitUntil(lambda: model.move_failed.called, timeout=WAIT)
        qtbot.wait(20)  # a second telling would arrive with the thread's own answer
        model.move_failed.assert_called_once()
        assert moves.pending is not None and moves.pending.failed

        move_to(qtbot, moves, to(roots, "Jane/Foo"))
        assert "still holds that place" in model.move_failed.call_args.args[0]

        move_to(qtbot, moves, to(roots, "Smith/Foo"))
        (job,) = moves_in(queue)
        assert job.into == PurePosixPath("Smith")
        qtbot.waitUntil(lambda: not (roots[ARCHIVE_ID] / "Jane").exists(), timeout=WAIT)


def test_the_pending_move_is_announced_as_it_changes(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path]
) -> None:
    """The record's move is there from the moment it is queued, whichever document queued it, with each state it is
    in, and gone with its row; a rename beside its own place is not leaving, one elsewhere is.

    **Test steps:**

    * queue a move through one document, and hear it in another of the same record
    * pause it, then cancel it, checking each is heard
    """
    moves, other = RecordMoves(model, queue), RecordMoves(model, queue)
    assert other.pending is None and not other.leaving(to(roots, "Old/Bar", ROOT_ID))
    with held(queue):
        with qtbot.waitSignal(other.pending_changed, timeout=WAIT):
            moves.move(to(roots, "Jane/Foo"))
        qtbot.waitUntil(settled(moves), timeout=WAIT)
        assert other.pending is not None and other.pending.status.state is JobState.QUEUED
        assert other.leaving(to(roots, "Old/Bar", ROOT_ID)) and not other.leaving(to(roots, "Jane/Bar"))

        with qtbot.waitSignal(other.pending_changed, timeout=WAIT):
            queue.pause_job(other.pending.status.serial)
        assert other.pending.status.state is JobState.PAUSED

        with qtbot.waitSignal(other.pending_changed, timeout=WAIT):
            queue.cancel(other.pending.status.serial)
        assert other.pending is None


def test_a_document_opened_on_a_queued_move_has_it(
    qtbot: QtBot, model: Mock, queue: TaskQueue, roots: dict[UUID, Path]
) -> None:
    """A move already in the queue is the record's from the start, and goes when another record is loaded.

    **Test steps:**

    * queue a move, then open another document of the record
    * check it has the move; load no record in its place, and check it has none
    """
    with held(queue):
        move_to(qtbot, RecordMoves(model, queue), to(roots, "Jane/Foo"))
        model.path_changed.connect.reset_mock()
        moves = RecordMoves(model, queue)
        assert moves.pending is not None

        on_path_changed = model.path_changed.connect.call_args.args[0]
        model.path, model.loading = None, True
        with qtbot.waitSignal(moves.pending_changed, timeout=WAIT):
            on_path_changed(None)

        assert moves.pending is None


# endregion
