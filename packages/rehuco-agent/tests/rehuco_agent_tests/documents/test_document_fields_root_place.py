"""Tests for the path row's roots' places as the document form wires them (#579, #339): what the rows show, and what
a click on one moves."""

from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Final
from unittest.mock import Mock
from uuid import UUID

from pytest import fixture, mark, param
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.documents.document_fields import EDITOR_MAIN_TAB, build_document_form
from rehuco_agent.documents.name_suggestion_model import NameSuggestionModel, RootDestination
from rehuco_agent.documents.record_moves import RecordMoves
from rehuco_agent.documents.rehu_document_image_organizer import RehuDocumentImageOrganizer
from rehuco_agent.documents.rehu_document_model import RehuDocumentModel
from rehuco_agent.fields.widgets import MarkedLabel, PathEditor, PlaceMarker
from rehuco_core import TEMPORARY_FOLDER_LEVEL_PROBLEM, RehuDocument

ROOT: Final = Path(Path.cwd().anchor) / "tutorials"
ARCHIVE: Final = Path(Path.cwd().anchor) / "archive"
ROOT_ID: Final = UUID("00000000-0000-0000-0000-000000000001")
ARCHIVE_ID: Final = UUID("00000000-0000-0000-0000-000000000002")
PLACE: Final = RootDestination("Tutorials", PurePosixPath("Jane/Foo"), ROOT, ROOT_ID, False, ROOT, ROOT_ID)
ELSEWHERE: Final = RootDestination("Archive", PurePosixPath("Foo"), ARCHIVE, ARCHIVE_ID, False, ROOT, ROOT_ID)
ROW_TEXT: Final = f"Tutorials: {Path('Jane', 'Foo')}"
"""The row's text: the root's name and the place, in the platform's separators as every path the app shows."""


@fixture(name="model")
def fixture_model() -> RehuDocumentModel:
    """A tutorial record at ``Old/Foo`` under the root.

    :returns: its model.
    """
    return RehuDocumentModel(RehuDocument({"type": "Tutorial"}, ROOT / "Old" / "Foo" / "info.rehu"))


def path_editor(
    qtbot: QtBot, model: RehuDocumentModel, suggestions: NameSuggestionModel, record_moves: RecordMoves | None = None
) -> tuple[PathEditor, tuple[object, ...]]:
    """Build the main editor and return its path row.

    :param qtbot: pytest-qt fixture.
    :param model: the record.
    :param suggestions: what the path row reads.
    :param record_moves: what a click moves through, if anything.
    :returns: the path row, and what the caller keeps referenced while it inspects it -- the form, whose fields
        outlive their widgets, and the editor, which qtbot tracks only weakly.
    """
    form = build_document_form(model, suggestions, RehuDocumentImageOrganizer(model), record_moves=record_moves)
    editor = form.make_editor(model)[EDITOR_MAIN_TAB]
    qtbot.addWidget(editor)
    found = editor.findChild(PathEditor)
    assert isinstance(found, PathEditor)
    return found, (form, editor)


def moves_stand_in(*, leaving: bool = False) -> Mock:
    """Moves to hand a click to.

    :param leaving: whether the record's pending move is taking it out of the folder a rename would keep it in (#740).
    :returns: the stand-in.
    """
    moves = Mock(spec=RecordMoves)
    moves.leaving.return_value = leaving
    moves.button = None
    moves.reserved.return_value = False
    return moves


def labels_of(editor: PathEditor) -> list[MarkedLabel]:
    """Return a path row's root-place labels.

    :param editor: the path row.
    :returns: the labels, in order.
    """
    return editor._PathEditor__destination_labels  # type: ignore[attr-defined]  # pylint: disable=protected-access


def full_text(label: MarkedLabel) -> str:
    """Return a row's un-elided text.

    :param label: the row to inspect.
    :returns: the full text it was given.
    """
    inner = label._MarkedLabel__label  # type: ignore[attr-defined]  # pylint: disable=protected-access
    return inner._ElidedLabel__full  # type: ignore[attr-defined]  # pylint: disable=protected-access


def test_with_no_queue_only_the_own_root_is_offered_and_moved_to_by_a_rename(
    qtbot: QtBot, model: RehuDocumentModel, mocker: MockerFixture
) -> None:
    """A host with nothing to queue a move on offers only the record's own root's place, moved by a rename.

    **Test steps:**

    * give the suggestions a place in the record's root and one in another, nothing occupying either
    * build the editor with no moves and check only the first row shows, live
    * click it and check the model was asked to move into ``Jane`` as ``Foo``, its root being the record's
    """
    suggestions = NameSuggestionModel(model)
    mocker.patch.object(suggestions, "root_destinations", return_value=(PLACE, ELSEWHERE))
    mocker.patch.object(model, "move_conflicts", return_value=False)
    move = mocker.patch.object(model, "move_in_root", return_value=True)
    editor, _kept = path_editor(qtbot, model, suggestions)

    (label,) = labels_of(editor)
    assert full_text(label) == ROW_TEXT
    assert label.isEnabled()

    label.linkActivated.emit("#")

    move.assert_called_once_with(ROOT / "Jane", "Foo", ROOT)


def test_every_root_is_offered_and_a_click_moves_through_the_queue(
    qtbot: QtBot, model: RehuDocumentModel, mocker: MockerFixture
) -> None:
    """With moves to hand, every root's place is a row, and a click hands that place to them.

    **Test steps:**

    * give the suggestions a place in the record's root and one in another
    * build the editor with moves, check both rows, click the second
    * check the moves were handed the other root's place, and the model moved nothing itself
    """
    suggestions = NameSuggestionModel(model)
    mocker.patch.object(suggestions, "root_destinations", return_value=(PLACE, ELSEWHERE))
    mocker.patch.object(model, "move_conflicts", return_value=False)
    move = mocker.patch.object(model, "move_in_root")
    record_moves = moves_stand_in()
    editor, _kept = path_editor(qtbot, model, suggestions, record_moves)

    assert [full_text(label) for label in labels_of(editor)] == [ROW_TEXT, "Archive: Foo"]

    labels_of(editor)[1].linkActivated.emit("#")

    record_moves.move.assert_called_once_with(ELSEWHERE)
    move.assert_not_called()


def test_an_occupied_place_is_marked(qtbot: QtBot, model: RehuDocumentModel, mocker: MockerFixture) -> None:
    """A place something else sits at is asked of the model, and shown disabled and marked.

    **Test steps:**

    * give the suggestions a place the model reports occupied
    * check the model was asked about the place's folder and name, and the row is disabled and marked
    """
    suggestions = NameSuggestionModel(model)
    mocker.patch.object(suggestions, "root_destinations", return_value=(PLACE,))
    conflicts = mocker.patch.object(model, "move_conflicts", return_value=True)

    editor, _kept = path_editor(qtbot, model, suggestions)

    (label,) = labels_of(editor)
    conflicts.assert_called_with(ROOT / "Jane", "Foo")
    assert not label.isEnabled()
    assert full_text(label) == ROW_TEXT
    assert label.icon_count() == 1


def test_a_root_with_two_rows_moves_by_the_row_clicked(
    qtbot: QtBot, model: RehuDocumentModel, mocker: MockerFixture
) -> None:
    """The place the record sits at and the place the layout gives are two rows of one root; a click finds its own by
    root and path, not by root alone (#643).

    **Test steps:**

    * give the suggestions the record's current place, then the layout's place, both in the record's root
    * click the second row and check the moves were handed the layout's place
    * click the first and check nothing more moved
    """
    suggestions = NameSuggestionModel(model)
    here = RootDestination("Tutorials", PurePosixPath("Old/Foo"), ROOT, ROOT_ID, True, ROOT, ROOT_ID)
    top = RootDestination("Tutorials", PurePosixPath("Foo"), ROOT, ROOT_ID, False, ROOT, ROOT_ID, "*")
    mocker.patch.object(suggestions, "root_destinations", return_value=(here, top))
    mocker.patch.object(model, "move_conflicts", return_value=False)
    record_moves = moves_stand_in()
    editor, _kept = path_editor(qtbot, model, suggestions, record_moves)

    labels_of(editor)[1].linkActivated.emit("#")
    labels_of(editor)[0].linkActivated.emit("#")

    record_moves.move.assert_called_once_with(top)


def test_an_occupied_layout_place_is_marked_beside_the_current_place(
    qtbot: QtBot, model: RehuDocumentModel, mocker: MockerFixture
) -> None:
    """A layout's place something already occupies is disabled and marked, and the current place stays plain (#643).

    **Test steps:**

    * give the suggestions the current place and the layout's place, the model reporting the latter occupied
    * check the current row is disabled and plain, the other disabled and marked, and the check asked only of it
    """
    suggestions = NameSuggestionModel(model)
    here = RootDestination("Tutorials", PurePosixPath("Old/Foo"), ROOT, ROOT_ID, True, ROOT, ROOT_ID)
    top = RootDestination("Tutorials", PurePosixPath("Foo"), ROOT, ROOT_ID, False, ROOT, ROOT_ID, "*")
    mocker.patch.object(suggestions, "root_destinations", return_value=(here, top))
    conflicts = mocker.patch.object(model, "move_conflicts", return_value=True)

    editor, _kept = path_editor(qtbot, model, suggestions)

    current, occupied = labels_of(editor)
    assert full_text(current) == f"Tutorials: {Path('Old', 'Foo')}"
    assert full_text(occupied) == "Tutorials: Foo"
    assert current.icon_count() == 0 and occupied.icon_count() == 1
    assert not current.isEnabled() and not occupied.isEnabled()
    conflicts.assert_called_with(ROOT, "Foo")


def test_the_place_the_record_is_at_moves_nothing(
    qtbot: QtBot, model: RehuDocumentModel, mocker: MockerFixture
) -> None:
    """Where the record already is is neither asked about nor moved to.

    **Test steps:**

    * give the suggestions the place the record is at
    * check the row is disabled, the conflict check never asked, and a click moves nothing
    """
    suggestions = NameSuggestionModel(model)
    here = RootDestination("Tutorials", PLACE.relative, ROOT, ROOT_ID, True, ROOT, ROOT_ID)
    mocker.patch.object(suggestions, "root_destinations", return_value=(here,))
    conflicts = mocker.patch.object(model, "move_conflicts")
    move = mocker.patch.object(model, "move_in_root")
    editor, _kept = path_editor(qtbot, model, suggestions)

    (label,) = labels_of(editor)
    label.linkActivated.emit("#")

    assert not label.isEnabled()
    conflicts.assert_not_called()
    move.assert_not_called()


def test_a_click_a_render_behind_moves_nothing(qtbot: QtBot, model: RehuDocumentModel, mocker: MockerFixture) -> None:
    """A click on a row whose root no longer offers a place, or on a row there is no longer, moves nothing.

    **Test steps:**

    * show one place, then have the suggestions offer none, and click the row
    * click an index past every row
    * check nothing moved
    """
    suggestions = NameSuggestionModel(model)
    offered = mocker.patch.object(suggestions, "root_destinations", return_value=(PLACE,))
    mocker.patch.object(model, "move_conflicts", return_value=False)
    move = mocker.patch.object(model, "move_in_root")
    editor, _kept = path_editor(qtbot, model, suggestions)
    offered.return_value = ()

    labels_of(editor)[0].linkActivated.emit("#")
    editor.destination_selected.emit(3)

    move.assert_not_called()


def test_no_place_shows_no_row(qtbot: QtBot, model: RehuDocumentModel) -> None:
    """A record no root offers a place shows no row.

    **Test steps:**

    * build the editor over suggestions offering no place
    * check there is no row
    """
    editor, _kept = path_editor(qtbot, model, NameSuggestionModel(model))

    assert not labels_of(editor)


def test_a_place_with_no_path_shows_the_label_alone(
    qtbot: QtBot, model: RehuDocumentModel, mocker: MockerFixture
) -> None:
    """The root itself, a record at its top, is its label with nothing after it, disabled and plain (#641).

    **Test steps:**

    * give the suggestions a place with no path, the record already there
    * check the row reads the root's label alone, disabled, and a click moves nothing
    """
    suggestions = NameSuggestionModel(model)
    top = RootDestination("Tutorials", PurePosixPath(), ROOT, ROOT_ID, True, ROOT, ROOT_ID)
    mocker.patch.object(suggestions, "root_destinations", return_value=(top,))
    move = mocker.patch.object(model, "move_in_root")
    editor, _kept = path_editor(qtbot, model, suggestions)

    (label,) = labels_of(editor)
    label.linkActivated.emit("#")

    assert full_text(label) == "Tutorials"
    assert not label.isEnabled()
    move.assert_not_called()


def test_a_name_is_not_applied_to_a_record_that_is_its_roots_folder(
    qtbot: QtBot, model: RehuDocumentModel, mocker: MockerFixture
) -> None:
    """A rename asked for a record at its root's top is dropped, and one asked for any other is applied (#641).

    **Test steps:**

    * build the editor over suggestions saying the record is its root's folder, and emit a name
    * check the model renamed nothing
    * say it is not, emit the name, and check the model renamed to it
    """
    suggestions = NameSuggestionModel(model)
    is_root = mocker.patch.object(suggestions, "is_root_folder", return_value=True)
    rename = mocker.patch.object(model, "rename_location")
    editor, _kept = path_editor(qtbot, model, suggestions)

    editor.suggestion_selected.emit("Bar")
    rename.assert_not_called()

    is_root.return_value = False
    editor.suggestion_selected.emit("Bar")
    rename.assert_called_once_with("Bar")


def test_a_record_that_is_its_roots_folder_shows_no_name_to_click(
    qtbot: QtBot, model: RehuDocumentModel, mocker: MockerFixture
) -> None:
    """The path row of a record at its root's top shows no suggestion, even for names it is handed, and does not draw
    the current name as the wrong one; any other record's shows them (#641).

    **Test steps:**

    * build the editor over suggestions saying the record is its root's folder yet offering a name
    * check the name's label is hidden and the current name is not warned about
    * say it is not the root's folder, announce the change, and check the label shows and the name is warned about
    """
    suggestions = NameSuggestionModel(model)
    is_root = mocker.patch.object(suggestions, "is_root_folder", return_value=True)
    mocker.patch.object(suggestions, "suggestions", return_value=["Bar"])
    editor, _kept = path_editor(qtbot, model, suggestions)
    names = editor._PathEditor__suggestion_labels  # type: ignore[attr-defined]  # pylint: disable=protected-access
    name_line = editor._PathEditor__name_line  # type: ignore[attr-defined]  # pylint: disable=protected-access
    warned = mocker.spy(name_line, "set_warning")

    suggestions.changed.emit()
    assert names["Bar"].isHidden()
    warned.assert_called_with(False)

    is_root.return_value = False
    suggestions.changed.emit()
    assert not names["Bar"].isHidden()
    warned.assert_called_with(True)


def test_a_place_row_carries_what_its_tooltip_shows(
    qtbot: QtBot, model: RehuDocumentModel, mocker: MockerFixture
) -> None:
    """A place's row hands the editor the rendered path, the full path on this machine and the template (#639).

    **Test steps:**

    * give the suggestions a place with a template
    * verify the row's tooltip holds the rendered path, the root's folder joined with it, and the template
    """
    suggestions = NameSuggestionModel(model)
    place = RootDestination("Tutorials", PurePosixPath("Jane/Foo"), ROOT, ROOT_ID, False, ROOT, ROOT_ID, "{authors}/*")
    mocker.patch.object(suggestions, "root_destinations", return_value=(place,))
    mocker.patch.object(model, "move_conflicts", return_value=False)
    editor, _kept = path_editor(qtbot, model, suggestions)

    (label,) = labels_of(editor)
    tip = label.toolTip()
    assert tip.startswith(f'<div style="white-space:pre">{Path("Jane", "Foo")}</div>')
    assert str(ROOT / "Jane" / "Foo") in tip
    assert "{authors}/*" in tip


def test_a_row_carries_what_moving_there_involves(
    qtbot: QtBot, model: RehuDocumentModel, mocker: MockerFixture
) -> None:
    """Each clickable row is marked with the answer of ``plan_move`` for its place, given the shared move settings when
    there is a queue to move on (#649); the record's own place and an occupied one are never asked.

    **Test steps:**

    * give the suggestions the record's own place and two others, the model reporting only the last occupied
    * make ``plan_move`` answer network and copy
    * build the editor with moves and check the live row alone has two icons, ``plan_move`` asked once, of that place
    """
    suggestions = NameSuggestionModel(model)
    here = RootDestination("Tutorials", PurePosixPath("Old/Foo"), ROOT, ROOT_ID, True, ROOT, ROOT_ID)
    taken = RootDestination("Tutorials", PurePosixPath("Taken"), ROOT, ROOT_ID, False, ROOT, ROOT_ID)
    mocker.patch.object(suggestions, "root_destinations", return_value=(here, ELSEWHERE, taken))
    mocker.patch.object(model, "move_conflicts", side_effect=lambda _into, name: name == "Taken")
    plan = mocker.patch(
        "rehuco_agent.documents.document_fields.plan_move", return_value=PlaceMarker.NETWORK | PlaceMarker.COPY
    )
    settings = mocker.patch("rehuco_agent.documents.document_fields.shared_move_settings")

    editor, _kept = path_editor(qtbot, model, suggestions, moves_stand_in())

    own, live, occupied = labels_of(editor)
    assert (own.icon_count(), live.icon_count(), occupied.icon_count()) == (0, 2, 1)
    plan.assert_called_once_with(model.path, ELSEWHERE.into, settings.return_value)


def test_with_no_queue_a_row_is_planned_as_a_rename_at_once(
    qtbot: QtBot, model: RehuDocumentModel, mocker: MockerFixture
) -> None:
    """With nothing to queue a move on, the move settings are not consulted: a click renames at once, unverified (#649).

    **Test steps:**

    * give the suggestions a place in the record's root and build the editor with no moves
    * check ``plan_move`` was asked with no settings
    """
    suggestions = NameSuggestionModel(model)
    mocker.patch.object(suggestions, "root_destinations", return_value=(PLACE,))
    mocker.patch.object(model, "move_conflicts", return_value=False)
    plan = mocker.patch("rehuco_agent.documents.document_fields.plan_move", return_value=PlaceMarker.NETWORK)

    editor, _kept = path_editor(qtbot, model, suggestions)

    (label,) = labels_of(editor)
    assert label.icon_count() == 1
    plan.assert_called_once_with(model.path, PLACE.into, None)


# region bucketed places (#680)

BUCKETED: Final = replace(PLACE, bucketed=(1,))
"""The place, its name in prefix buckets."""


READ: Final = replace(PLACE, relative=PurePosixPath("Jane/f/Foo"))
"""The bucketed place with its buckets read off the disk (#681)."""

BLOCKED: Final = replace(PLACE, blocked="Jane is split")
"""The place, its folder split where its template has no buckets (#681)."""


def test_a_taken_bucketed_place_is_marked_by_its_buckets_on_the_disk(
    qtbot: QtBot, model: RehuDocumentModel, mocker: MockerFixture
) -> None:
    """A bucketed place is asked about, and drawn, where the record would land now (#681).

    **Test steps:**

    * give the suggestions a bucketed place read off the disk, the model saying it is taken
    * check the row's text has its buckets, it is disabled and marked, and what the model was asked
    """
    suggestions = NameSuggestionModel(model)
    mocker.patch.object(suggestions, "root_destinations", return_value=(BUCKETED,))
    resolved = mocker.patch.object(suggestions, "resolved", return_value=READ)
    conflicts = mocker.patch.object(model, "move_conflicts", return_value=True)

    editor, _kept = path_editor(qtbot, model, suggestions)

    (label,) = labels_of(editor)
    assert full_text(label) == f"Tutorials: {Path('Jane', 'f', 'Foo')}"
    assert not label.isEnabled()
    assert label.icon_count() == 1
    resolved.assert_called_with(BUCKETED)
    conflicts.assert_called_with(ROOT / "Jane" / "f", "Foo")


def test_a_free_bucketed_place_is_moved_to_with_its_buckets_unread(
    qtbot: QtBot, model: RehuDocumentModel, mocker: MockerFixture
) -> None:
    """The row is drawn by the buckets on the disk; the move is handed the place itself, and reads them as it starts.

    **Test steps:**

    * give the suggestions a bucketed place read off the disk, nothing there
    * click the row and check the moves were handed the place as offered
    """
    suggestions = NameSuggestionModel(model)
    mocker.patch.object(suggestions, "root_destinations", return_value=(BUCKETED,))
    mocker.patch.object(suggestions, "resolved", return_value=READ)
    mocker.patch.object(model, "move_conflicts", return_value=False)
    record_moves = moves_stand_in()
    editor, _kept = path_editor(qtbot, model, suggestions, record_moves)

    (label,) = labels_of(editor)
    assert label.isEnabled()
    label.linkActivated.emit("#")

    record_moves.move.assert_called_once_with(BUCKETED)


def test_a_bucketed_place_that_cannot_be_read_is_left_to_its_move(
    qtbot: QtBot, model: RehuDocumentModel, mocker: MockerFixture
) -> None:
    """With its buckets unread, a place reads with an ellipsis and is not asked about.

    **Test steps:**

    * give the suggestions a bucketed place whose buckets cannot be read
    * check the row's text, that it is enabled, and that the model was not asked
    """
    suggestions = NameSuggestionModel(model)
    mocker.patch.object(suggestions, "root_destinations", return_value=(BUCKETED,))
    mocker.patch.object(suggestions, "resolved", return_value=BUCKETED)
    conflicts = mocker.patch.object(model, "move_conflicts", return_value=True)

    editor, _kept = path_editor(qtbot, model, suggestions)

    (label,) = labels_of(editor)
    assert full_text(label) == f"Tutorials: {Path('Jane', '…', 'Foo')}"
    assert label.isEnabled()
    conflicts.assert_not_called()


def test_a_place_in_a_folder_no_rule_buckets_is_marked_and_refused(
    qtbot: QtBot, model: RehuDocumentModel, mocker: MockerFixture
) -> None:
    """Such a place is disabled, marked and says why; a click on a row drawn before the folder was split is refused the
    same way (#681).

    **Test steps:**

    * give the suggestions a blocked place: check the row is disabled, marked with the reason, and the model not asked
    * draw it as free, then click it once it is blocked
    * check nothing was moved and the model was told why
    """
    suggestions = NameSuggestionModel(model)
    mocker.patch.object(suggestions, "root_destinations", return_value=(PLACE,))
    resolved = mocker.patch.object(suggestions, "resolved", return_value=BLOCKED)
    conflicts = mocker.patch.object(model, "move_conflicts", return_value=False)
    failed = mocker.patch.object(model, "move_failed")
    record_moves = moves_stand_in()

    editor, _kept = path_editor(qtbot, model, suggestions, record_moves)
    (label,) = labels_of(editor)
    assert not label.isEnabled()
    assert label.icon_count() == 1
    assert "Jane is split" in label.toolTip()
    conflicts.assert_not_called()

    resolved.return_value = PLACE
    free, _kept_too = path_editor(qtbot, model, suggestions, record_moves)
    resolved.return_value = BLOCKED
    labels_of(free)[0].linkActivated.emit("#")

    record_moves.move.assert_not_called()
    failed.assert_called_once_with("Cannot move to Tutorials: Jane is split")


def test_a_rename_where_the_records_name_is_bucketed_moves_it_to_its_new_buckets(
    qtbot: QtBot, model: RehuDocumentModel, mocker: MockerFixture
) -> None:
    """A record whose own name is bucketed is renamed by a move to the same place under its new name, whose buckets
    the move reads; its current name, or one starting with a dot, goes to the rename as ever.

    **Test steps:**

    * build the editor with moves, over suggestions that put a new name in its bucket
    * emit a new name, then the current one, then one starting with a dot
    * check the moves were handed the place under the new name, and the rename only the dot name
    """
    suggestions = NameSuggestionModel(model)
    place = replace(BUCKETED, relative=PurePosixPath("Jane/Bar"))
    mocker.patch.object(suggestions, "bucket_place", return_value=place)
    rename = mocker.patch.object(model, "rename_location")
    record_moves = moves_stand_in()
    editor, _kept = path_editor(qtbot, model, suggestions, record_moves)

    editor.suggestion_selected.emit("Bar")
    editor.suggestion_selected.emit(model.current_name)
    editor.suggestion_selected.emit(".Bar")

    record_moves.move.assert_called_once_with(place)
    rename.assert_called_once_with(".Bar")


def test_with_no_queue_a_bucketed_record_is_renamed_where_it_is(
    qtbot: QtBot, model: RehuDocumentModel, mocker: MockerFixture
) -> None:
    """With nothing to queue a move on, a rename is a rename, buckets or not.

    **Test steps:**

    * build the editor without moves, over suggestions that put a new name in its bucket
    * emit a name and check the model renamed to it, the bucket never asked
    """
    suggestions = NameSuggestionModel(model)
    place = mocker.patch.object(suggestions, "bucket_place", return_value=BUCKETED)
    rename = mocker.patch.object(model, "rename_location")
    editor, _kept = path_editor(qtbot, model, suggestions)

    editor.suggestion_selected.emit("Bar")

    rename.assert_called_once_with("Bar")
    place.assert_not_called()


def test_a_bucketed_record_about_to_leave_is_renamed_where_it_is(
    qtbot: QtBot, model: RehuDocumentModel, mocker: MockerFixture
) -> None:
    """With a move pending to elsewhere, a rename is not a new destination: it is made where the record is, its taken
    names asked there too, and the pending move is left alone (#740).

    **Test steps:**

    * build the editor with moves taking the record elsewhere, over a suggestion in another bucket, its name taken
      beside the record but free in the bucket
    * check the suggestion is disabled; emit another name
    * check the model renamed to it and the moves were handed nothing
    """
    suggestions = NameSuggestionModel(model)
    mocker.patch.object(suggestions, "suggestions", return_value=["Bar"])
    mocker.patch.object(suggestions, "bucket_place", return_value=replace(BUCKETED, relative=PurePosixPath("Jane/Bar")))
    mocker.patch.object(model, "rename_conflicts", return_value=True)
    mocker.patch.object(model, "move_conflicts", return_value=False)
    rename = mocker.patch.object(model, "rename_location")
    record_moves = moves_stand_in(leaving=True)
    editor, _kept = path_editor(qtbot, model, suggestions, record_moves)

    assert not names_of(editor)["Bar"].isEnabled()
    editor.suggestion_selected.emit("Baz")

    rename.assert_called_once_with("Baz")
    record_moves.move.assert_not_called()


def names_of(editor: PathEditor) -> dict[str, MarkedLabel]:
    """Return a path row's rename-suggestion labels.

    :param editor: the path row.
    :returns: the labels, by name.
    """
    return editor._PathEditor__suggestion_labels  # type: ignore[attr-defined]  # pylint: disable=protected-access


@mark.parametrize(
    "landing, taken",
    [
        param(replace(PLACE, relative=PurePosixPath("Jane/b/Bar")), True, id="taken-in-the-new-bucket"),
        param(replace(PLACE, relative=PurePosixPath("Jane/b/Bar")), False, id="free-in-the-new-bucket"),
        param(replace(BUCKETED, relative=PurePosixPath("Jane/Bar")), False, id="buckets-unread"),
    ],
)
def test_a_rename_is_taken_where_its_new_bucket_says(
    qtbot: QtBot, model: RehuDocumentModel, mocker: MockerFixture, landing: RootDestination, taken: bool
) -> None:
    """A name is asked about in the bucket the rename would move the record to, not beside it in its old one (#681).

    **Test steps:**

    * offer a name whose bucket is read, or cannot be, the old bucket holding that name
    * check the suggestion is disabled only when the new bucket holds it
    """
    suggestions = NameSuggestionModel(model)
    mocker.patch.object(suggestions, "suggestions", return_value=["Bar"])
    mocker.patch.object(suggestions, "bucket_place", return_value=replace(BUCKETED, relative=PurePosixPath("Jane/Bar")))
    mocker.patch.object(suggestions, "resolved", return_value=landing)
    beside = mocker.patch.object(model, "rename_conflicts", return_value=True)
    mocker.patch.object(model, "move_conflicts", side_effect=lambda into, _name: taken and into == ROOT / "Jane" / "b")

    editor, _kept = path_editor(qtbot, model, suggestions, moves_stand_in())

    assert names_of(editor)["Bar"].isEnabled() is not taken
    beside.assert_not_called()


def test_a_rename_in_a_folder_no_rule_buckets_is_marked_and_refused(
    qtbot: QtBot, model: RehuDocumentModel, mocker: MockerFixture
) -> None:
    """Every suggestion is disabled with the reason, and one emitted all the same is refused (#681).

    **Test steps:**

    * build the editor over suggestions that say a rename is blocked
    * check the suggestion is disabled, marked and says why; emit it
    * check nothing was renamed and the model was told why
    """
    suggestions = NameSuggestionModel(model)
    mocker.patch.object(suggestions, "suggestions", return_value=["Bar"])
    mocker.patch.object(suggestions, "rename_blocked", return_value="Jane is split")
    rename = mocker.patch.object(model, "rename_location")
    failed = mocker.patch.object(model, "move_failed")
    editor, _kept = path_editor(qtbot, model, suggestions)

    label = names_of(editor)["Bar"]
    assert not label.isEnabled()
    assert label.icon_count() == 1
    assert label.toolTip() == "Jane is split"

    editor.suggestion_selected.emit("Bar")

    rename.assert_not_called()
    failed.assert_called_once_with("Cannot rename to 'Bar': Jane is split")


@mark.parametrize("with_moves", [param(False, id="no-queue"), param(True, id="with-moves")])
def test_a_rename_to_the_roots_temporary_folder_is_refused(
    qtbot: QtBot, model: RehuDocumentModel, mocker: MockerFixture, with_moves: bool
) -> None:
    """A name the suggestions say is the root's temporary folder is refused with the reason, whether the record would
    be renamed where it is or moved into its new name's bucket (#735).

    **Test steps:**

    * build the editor, with moves or not, over suggestions that call the name the root's temporary folder and put it
      in a bucket
    * emit the name
    * check nothing was renamed or moved, and the model was told why
    """
    suggestions = NameSuggestionModel(model)
    mocker.patch.object(suggestions, "name_problem", return_value=TEMPORARY_FOLDER_LEVEL_PROBLEM)
    mocker.patch.object(suggestions, "bucket_place", return_value=replace(BUCKETED, relative=PurePosixPath("Jane/x")))
    rename = mocker.patch.object(model, "rename_location")
    failed = mocker.patch.object(model, "move_failed")
    record_moves = moves_stand_in() if with_moves else None
    editor, _kept = path_editor(qtbot, model, suggestions, record_moves)

    editor.suggestion_selected.emit("__TMP")

    rename.assert_not_called()
    if record_moves is not None:
        record_moves.move.assert_not_called()
    failed.assert_called_once_with(f"Cannot rename to '__TMP': {TEMPORARY_FOLDER_LEVEL_PROBLEM}")


@mark.parametrize("with_moves", [param(False, id="no-queue"), param(True, id="with-moves")])
def test_the_records_own_name_is_not_refused_as_the_roots_temporary_folder(
    qtbot: QtBot, model: RehuDocumentModel, mocker: MockerFixture, with_moves: bool
) -> None:
    """A name the record already has is never refused: it goes to the rename as ever, and nothing is moved (#735).

    **Test steps:**

    * build the editor, with moves or not, over suggestions that call every name the root's temporary folder
    * emit the record's current name
    * check the model was told no failure, nothing was moved, and the rename was handed the name
    """
    suggestions = NameSuggestionModel(model)
    mocker.patch.object(suggestions, "name_problem", return_value=TEMPORARY_FOLDER_LEVEL_PROBLEM)
    mocker.patch.object(suggestions, "bucket_place", return_value=BUCKETED)
    rename = mocker.patch.object(model, "rename_location")
    failed = mocker.patch.object(model, "move_failed")
    record_moves = moves_stand_in() if with_moves else None
    editor, _kept = path_editor(qtbot, model, suggestions, record_moves)

    editor.suggestion_selected.emit(model.current_name)

    failed.assert_not_called()
    if record_moves is not None:
        record_moves.move.assert_not_called()
    rename.assert_called_once_with(model.current_name)


# endregion
