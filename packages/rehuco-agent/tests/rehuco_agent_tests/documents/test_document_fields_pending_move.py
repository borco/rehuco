"""Tests for the record's move on the path row as the document form wires it (#741): which row is its, what that row and
its button show, and who a reserved place is said to be held by."""

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Final, cast
from unittest.mock import Mock

from PySide6.QtCore import QPoint
from pytest import fixture, mark, param
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.documents.document_fields import (
    EDITOR_MAIN_TAB,
    build_document_form,
    held_reason,
    root_place_callbacks,
    task_badge,
)
from rehuco_agent.documents.name_suggestion_model import NameSuggestionModel, RootDestination
from rehuco_agent.documents.pending_move import PendingMove
from rehuco_agent.documents.record_moves import RecordMoves
from rehuco_agent.documents.rehu_document_image_organizer import RehuDocumentImageOrganizer
from rehuco_agent.documents.rehu_document_model import RehuDocumentModel
from rehuco_agent.fields.colors import ERROR_COLOR
from rehuco_agent.fields.widgets import DestinationRow, PathMiscColumn, PlaceMarker
from rehuco_core import (
    PROGRESS_UNIT_BYTES,
    JobState,
    JobStatus,
    MoveMode,
    MovePhase,
    MoveRecordJob,
    RehuDocument,
    RehumoveHolder,
    StopRequest,
)

from rehuco_agent_tests.documents.test_document_fields_root_place import (
    ARCHIVE,
    ARCHIVE_ID,
    ELSEWHERE,
    PLACE,
    ROOT,
    ROOT_ID,
)

SERIAL: Final = 7
HERE: Final = replace(PLACE, relative=PurePosixPath("Old/Foo"), here=True)
HOLDER: Final = RehumoveHolder(
    "token", "id", None, "Old/Foo/info.rehu", "pc", "borco", datetime(2026, 12, 16, 10, 41, tzinfo=UTC), "Foo_token"
)
MODULE: Final = "rehuco_agent.documents.document_fields"


@fixture(name="model")
def fixture_model(mocker: MockerFixture) -> RehuDocumentModel:
    """A tutorial record at ``Old/Foo`` under the root, nothing occupying any place.

    :param mocker: pytest-mock fixture.
    :returns: its model.
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, ROOT / "Old" / "Foo" / "info.rehu"))
    mocker.patch.object(model, "move_conflicts", return_value=False)
    mocker.patch(f"{MODULE}.plan_move", return_value=PlaceMarker.COPY)
    return model


@fixture(name="suggestions")
def fixture_suggestions(model: RehuDocumentModel, mocker: MockerFixture) -> NameSuggestionModel:
    """Where the record is and one other place, under the archive.

    :param model: the record.
    :param mocker: pytest-mock fixture.
    :returns: them.
    """
    suggestions = NameSuggestionModel(model)
    mocker.patch.object(suggestions, "root_destinations", return_value=(HERE, ELSEWHERE))
    mocker.patch.object(suggestions, "resolved", side_effect=lambda place: place)
    return suggestions


def moving(
    to: str = "Foo",
    state: JobState = JobState.RUNNING,
    *,
    phase: MovePhase = MovePhase.MOVE,
    stop: StopRequest | None = None,
    message: str | None = None,
) -> Mock:
    """The record's moves, one of them the button's.

    :param to: where under the archive it goes.
    :param state: its row's state.
    :param phase: how far it is.
    :param stop: what it was asked.
    :param message: its row's message.
    :returns: the stand-in.
    """
    target = PurePosixPath(to)
    job = Mock(spec=MoveRecordJob)
    job.into, job.new_name, job.chains, job.bucketed = target.parent, target.name, (), ()
    job.destination_root, job.phase, job.mode, job.pending = ARCHIVE_ID, phase, MoveMode.COPY, None
    moves = Mock(spec=RecordMoves)
    moves.reserved.return_value = False
    moves.button = PendingMove(JobStatus(SERIAL, "Move", state, stop_requested=stop, message=message), job)
    return moves


def rows_of(model: RehuDocumentModel, suggestions: NameSuggestionModel, moves: Mock) -> list[DestinationRow]:
    """What the path row draws.

    :param model: the record.
    :param suggestions: its places.
    :param moves: its moves.
    :returns: the rows.
    """
    return list(root_place_callbacks(model, suggestions, moves)[0]())


@mark.parametrize(
    ("state", "stop", "note"),
    [
        param(JobState.QUEUED, None, "The record is being moved here.", id="queued"),
        param(JobState.PAUSED, None, "The record is being moved here.", id="paused"),
        param(JobState.RUNNING, StopRequest.CANCEL, "The move here is being canceled.", id="canceling"),
        param(JobState.FAILED, None, "The move here failed.", id="failed"),
    ],
)
def test_the_moves_place_is_its_target(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    model: RehuDocumentModel,
    suggestions: NameSuggestionModel,
    mocker: MockerFixture,
    state: JobState,
    stop: StopRequest | None,
    note: str,
) -> None:
    """The place it goes to is the move's, not an occupied one, though its own reservation sits there.

    **Test steps:**

    * have something sit at every place, the archive's being where the record's move goes
    * check that row is the target, with its markers, its note and the task, and is not occupied
    * check the other row has no task
    """
    mocker.patch.object(model, "move_conflicts", return_value=True)

    here, target = rows_of(model, suggestions, moving(state=state, stop=stop))

    assert here.task is None
    assert target.target
    assert not target.occupied
    assert target.blocked == ""
    assert target.markers == PlaceMarker.COPY
    assert target.note == note
    assert target.task is not None
    assert target.task.serial == SERIAL


def test_the_button_wears_what_the_tasks_dock_shows(model: RehuDocumentModel, suggestions: NameSuggestionModel) -> None:
    """The state's icon and color, with its message in the tooltip.

    **Test steps:**

    * draw a failed move with a message
    * check the icon, the color and the tooltip's lines
    """
    _here, target = rows_of(model, suggestions, moving(state=JobState.FAILED, message="OSError: disk full"))

    assert target.task is not None
    assert "task_failed" in target.task.icon
    assert target.task.color is not None
    assert target.task.color.name() == ERROR_COLOR.lower()
    assert "OSError: disk full" in target.task.tooltip
    assert target.task.tooltip.endswith("Show in Tasks")


def test_the_buttons_tooltip_has_the_step_as_it_is_by_then(
    model: RehuDocumentModel, suggestions: NameSuggestionModel
) -> None:
    """The row is not redrawn for a move's progress, so the badge reads it when its tooltip opens (#742), beside a
    place the fields render and on a row of the move's own.

    **Test steps:**

    * draw a move whose row names a step, at each of the two places, and check what is drawn leaves the figures out,
      which would go stale
    * have the row go further, and check what the badge says now has them
    * have the row go from the queue, and check it says what was drawn
    """
    for place in ("Foo", "Bar"):
        moves = moving(place)
        status = replace(moves.button.status, step="copying", progress_unit=PROGRESS_UNIT_BYTES, done=1, total=4)
        moves.button = replace(moves.button, status=status)
        task = next(row.task for row in rows_of(model, suggestions, moves) if row.task is not None)
        assert task.tooltip.splitlines() == ["Running", "Show in Tasks"]
        assert task.now is not None

        moves.button_status.return_value = replace(status, done=2, rate=1.0, remaining=2.0)
        assert task.now().splitlines() == ["Running", "Copying, 2B / 4B, 1 Byte/s, 2s", "Show in Tasks"]

        moves.button_status.return_value = None
        assert task.now() == task.tooltip


def test_a_canceled_moves_place_can_be_chosen_again(model: RehuDocumentModel, suggestions: NameSuggestionModel) -> None:
    """Nothing is going there any more: the button stays, the place is an ordinary one.

    **Test steps:**

    * draw a canceled move whose row is not cleared
    * check its place has the task and is not the target; click it, and check the record is sent there
    """
    moves = moving(state=JobState.CANCELED)
    rows, _redrawn, click = root_place_callbacks(model, suggestions, moves)

    _here, place = rows()
    assert place.task is not None
    assert not place.target
    assert place.note == ""

    click(1)
    moves.move.assert_called_once_with(ELSEWHERE)


@mark.parametrize("own", [True, False])
def test_the_records_own_reservation_does_not_occupy_its_place(
    model: RehuDocumentModel, suggestions: NameSuggestionModel, mocker: MockerFixture, own: bool
) -> None:
    """A canceled move whose copy was kept, or whose place is still being given back, left its reservation there.

    **Test steps:**

    * draw a canceled move's place, held by a reservation of the record's own, and by another record's
    * check the first can be chosen and the second cannot, and that it was told apart by the reservation's token
    """
    mocker.patch.object(model, "move_conflicts", return_value=True)
    mocker.patch(f"{MODULE}.place_holder", return_value=HOLDER)
    moves = moving(state=JobState.CANCELED)
    moves.reserved.return_value = own

    place = rows_of(model, suggestions, moves)[1]

    assert place.task is not None
    assert place.occupied is not own
    assert bool(place.blocked) is not own
    moves.reserved.assert_called_with("token")


def test_a_moves_change_asks_the_disk_nothing(
    model: RehuDocumentModel, suggestions: NameSuggestionModel, mocker: MockerFixture
) -> None:
    """A move waiting for a share that does not answer changes state at every try.

    **Test steps:**

    * draw the places with a move on its way, and check the disk was asked nothing of the one it goes to
    * redraw them for the move waiting, running again and failed, and check nothing was asked and each was drawn
    * redraw for the move sent elsewhere in the same row (#743), and check the disk was asked of the place it left
    * redraw for the move canceled, landed and gone, and check the disk was asked again each time, once however often
      the same is redrawn
    """
    moves = moving()
    other = replace(ELSEWHERE, relative=PurePosixPath("Jane/Foo"))
    mocker.patch.object(suggestions, "root_destinations", return_value=(HERE, ELSEWHERE, other))
    asked = cast(Mock, suggestions.resolved)
    rows, redrawn, _click = root_place_callbacks(model, suggestions, moves)

    rows()
    assert [call.args[0] for call in asked.call_args_list] == [HERE, other]

    asked.reset_mock()
    for state in (JobState.WAITING, JobState.RUNNING, JobState.FAILED):
        moves.button = moving(state=state).button
        task = redrawn()[1].task
        assert task is not None
        assert task.icon == task_badge(moves.button.status, lambda: None).icon
    asked.assert_not_called()

    sent = moving("Jane/Foo").button
    moves.button = replace(sent, status=replace(sent.status, label="Move to Jane"))
    redrawn()
    assert [call.args[0] for call in asked.call_args_list] == [HERE, ELSEWHERE]

    for button in (moving(state=JobState.CANCELED).button, moving(phase=MovePhase.CLEANUP).button, None):
        asked.reset_mock()
        moves.button = button
        redrawn()
        redrawn()
        assert [call.args[0] for call in asked.call_args_list] == [HERE, ELSEWHERE, other]


def test_a_landing_not_settled_is_still_on_its_way(model: RehuDocumentModel, suggestions: NameSuggestionModel) -> None:
    """A move stopped while its copy was put in place has not moved the record yet, as far as anyone knows.

    **Test steps:**

    * draw a move with a step unsettled
    * check its destination has the task, and not where the record is
    """
    moves = moving()
    moves.button.job.pending = Mock()

    here, target = rows_of(model, suggestions, moves)

    assert here.task is None
    assert target.target


def test_a_landed_move_is_beside_where_the_record_is(
    model: RehuDocumentModel, suggestions: NameSuggestionModel
) -> None:
    """Once the original is being removed the record is at its new place, and so is the button.

    **Test steps:**

    * draw a move removing its original
    * check the row the record is at has the task, plain as ever, and the other has none
    """
    here, other = rows_of(model, suggestions, moving(phase=MovePhase.CLEANUP))

    assert here.task is not None
    assert here.here
    assert not here.target
    assert other.task is None


def test_a_place_the_fields_no_longer_render_gets_a_row_of_its_own(
    model: RehuDocumentModel, suggestions: NameSuggestionModel, mocker: MockerFixture
) -> None:
    """A title edited after the move was queued leaves it going to a place no layout offers.

    **Test steps:**

    * draw a move to a place not offered
    * check a disabled row for it comes first, naming its root and path
    * click each row, and check the extra one does nothing and the one after it still sends the record to its own place
    """
    unlisted = RootDestination("Archive", PurePosixPath("Jane/Bar"), ARCHIVE, ARCHIVE_ID, False, None, None)
    find = mocker.patch.object(suggestions, "destination_at", return_value=unlisted)
    moves = moving("Jane/Bar")
    rows, _redrawn, click = root_place_callbacks(model, suggestions, moves)

    extra, here, other = rows()

    find.assert_called_once_with(ARCHIVE_ID, PurePosixPath("Jane/Bar"), ())
    assert extra.text == f"Archive: {Path('Jane', 'Bar')}"
    assert extra.full_path == str(ARCHIVE / "Jane" / "Bar")
    assert extra.target
    assert extra.markers == PlaceMarker.COPY
    assert extra.note == "The record is being moved here."
    assert extra.task is not None
    assert here.task is None
    assert other.task is None

    click(0)
    moves.move.assert_not_called()
    click(2)
    moves.move.assert_called_once_with(ELSEWHERE)


@mark.parametrize("state", [JobState.CANCELED, JobState.RUNNING])
def test_a_place_under_a_root_not_mapped_is_named_by_its_path(
    model: RehuDocumentModel, suggestions: NameSuggestionModel, state: JobState
) -> None:
    """With no root to name, the row still holds the button.

    **Test steps:**

    * draw a move to a root this machine does not map, going and canceled
    * check its row reads its path alone and is no link, with a note only while it goes
    """
    extra = rows_of(model, suggestions, moving("Jane/Bar", state))[0]

    assert extra.text == str(Path("Jane", "Bar"))
    assert extra.target
    assert bool(extra.note) is (state is JobState.RUNNING)


@mark.parametrize(
    ("source", "named"),
    [
        param("Old/Foo/info.rehu", Path("Old", "Foo"), id="a folder record"),
        param("Old/foo.v2.rehu", Path("Old", "foo.v2"), id="a file record"),
    ],
)
def test_a_reserved_place_says_who_holds_it(source: str, named: Path) -> None:
    """The record, the login and machine, and when, in place of *something is already there*.

    **Test steps:**

    * have a move hold a place, and ask why it is taken for each kind of record
    * check the sentence
    """
    reason = held_reason(replace(HOLDER, source=source))

    assert reason == f"Reserved by a move of {named}, queued by borco on pc, since 2026-12-16 10:41 UTC."


@mark.parametrize("held", [True, False])
def test_only_an_occupied_place_is_asked_who_holds_it(
    model: RehuDocumentModel, suggestions: NameSuggestionModel, mocker: MockerFixture, held: bool
) -> None:
    """The reservation is read for a place something occupies, and no other.

    **Test steps:**

    * with no move of its own, draw a free place, and check nothing is read
    * occupy it, with and without a reservation, and check the row gives the holder, or no reason of its own
    """
    find = mocker.patch(f"{MODULE}.place_holder", return_value=HOLDER if held else None)
    moves = Mock(spec=RecordMoves)
    moves.reserved.return_value = False
    moves.button = None
    rows_of(model, suggestions, moves)
    find.assert_not_called()

    mocker.patch.object(model, "move_conflicts", return_value=True)
    row = rows_of(model, suggestions, moves)[1]

    find.assert_called_with(ARCHIVE, "Foo", True)
    assert row.occupied
    assert row.blocked.startswith("Reserved by a move of") is held
    assert bool(row.blocked) is held


def test_the_button_on_the_form_asks_by_serial(
    qtbot: QtBot, model: RehuDocumentModel, suggestions: NameSuggestionModel
) -> None:
    """The form hands the button's two requests to its owner.

    **Test steps:**

    * build the editor with a move pending, click its button and ask for its menu
    * check the owner got the serial, and the menu's position
    """
    shown, menu = Mock(), Mock()
    moves = moving()
    moves.pending_changed = suggestions.changed
    form = build_document_form(
        model,
        suggestions,
        RehuDocumentImageOrganizer(model),
        record_moves=moves,
        on_task_requested=shown,
        on_task_menu_requested=menu,
    )
    editor = form.make_editor(model)[EDITOR_MAIN_TAB]
    qtbot.addWidget(editor)
    column = editor.findChild(PathMiscColumn)
    assert isinstance(column, PathMiscColumn)

    column.button.click()
    column.button.customContextMenuRequested.emit(QPoint(1, 2))

    shown.assert_called_once_with(SERIAL)
    menu.assert_called_once_with(SERIAL, column.button.mapToGlobal(QPoint(1, 2)))


def test_a_place_is_named_under_any_mapped_root(model: RehuDocumentModel) -> None:
    """A place is built from its root alone, by its label, else its location.

    **Test steps:**

    * ask for a place under a root with a label, one without, one not mapped, and with no catalog
    * check each
    """
    roots = Mock()
    labeled = Mock(root_id=ARCHIVE_ID, label="Archive", location="//nas/archive", path=ARCHIVE)
    plain = Mock(root_id=ROOT_ID, label="", location="//nas/tutorials", path=ROOT)
    roots.mapped_roots.return_value = (labeled, plain)
    suggestions, where = NameSuggestionModel(model, roots), PurePosixPath("Jane/Bar")

    found = suggestions.destination_at(ARCHIVE_ID, where, (1,))
    assert found == RootDestination("Archive", where, ARCHIVE, ARCHIVE_ID, False, None, None, bucketed=(1,))
    unlabeled = suggestions.destination_at(ROOT_ID, where)
    assert unlabeled is not None
    assert unlabeled.label == "//nas/tutorials"
    roots.mapped_roots.return_value = ()
    assert suggestions.destination_at(ARCHIVE_ID, where) is None
    assert NameSuggestionModel(model).destination_at(ARCHIVE_ID, where) is None
