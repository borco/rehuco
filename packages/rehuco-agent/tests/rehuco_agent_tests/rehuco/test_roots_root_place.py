"""Tests for editing where a root is and where its root file is, from the Roots view's edit mode (#717): the Location
row's *Browse...* points a mapped root at another folder, the Root file row's *Save As...* moves its ``.rehuroot``.

The panel runs over the mock catalog of ``test_catalog_docks``, with the ``.rehuco`` served and its writes captured; the
root's cache is a mock, so what the clear and the scan did is read off it.
"""

import json
from collections.abc import Generator, Sequence
from pathlib import Path
from typing import Final
from unittest.mock import MagicMock, Mock
from uuid import UUID

from PySide6.QtWidgets import QMessageBox
from pytest import fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.rehuco.catalog_jobs import NO_ROOT_TASK_CHOSEN, RootTaskAnswer
from rehuco_agent.rehuco.root_catalog import RootCatalog
from rehuco_agent.rehuco.root_edit_pane import RootEditPane
from rehuco_agent.rehuco.root_holds import RootHolds
from rehuco_agent.rehuco.root_place_editor import RootPlaceEditor
from rehuco_agent.rehuco.roots_preview import RootsPreview
from rehuco_core import MappedRoot, RehucoFile, RootTask, TaskQueue

from rehuco_agent_tests.mapped_roots import location_at, mapped_root

from .test_catalog_docks import (  # noqa: F401  # pylint: disable=unused-import
    PACKS,
    REHUCO_PATH,
    ROOT_IDS,
    TUTORIALS,
    CatalogDocks,
    GateJob,
    build_docks,
    fixture_cache,
    fixture_cached_rows,
    fixture_catalog,
    fixture_dock,
    fixture_machine,
    fixture_no_open_scan,
    fixture_on_disk,
    fixture_queue,
    fixture_saves,
    fixture_served,
    scan_finding,
    select_root,
    wait_for_jobs,
)
from .test_roots_panel_map_root import AWAY_ID, fixture_away_dock  # noqa: F401  # pylint: disable=unused-import

WARNING: Final = "rehuco_agent.rehuco.root_place_editor.QMessageBox.warning"
"""Where the refusals are shown."""

NEW_FOLDER: Final = TUTORIALS.parent / "relocated"
"""A folder this machine could point the first root at: under no root."""

NEW_FILE: Final = Path("/fake/moved/tutorials.rehuroot")
"""Where the first root's file can go: beside no root."""

TUTORIALS_FILE: Final = REHUCO_PATH.parent / f"{ROOT_IDS[0]}.rehuroot"
"""Where the served catalog keeps the first root's file."""

TUTORIALS_ID: Final = UUID(ROOT_IDS[0])


@fixture(name="holds")
def fixture_holds() -> Mock:
    """What keeps a root where it is: nothing, until a test says a move or a record does.

    :returns: the mock holds.
    """
    holds = Mock(spec=RootHolds)
    holds.move_naming.return_value = None
    holds.open_records.return_value = []
    return holds


@fixture(name="held_dock")
def fixture_held_dock(
    qtbot: QtBot, queue: TaskQueue, catalog: Mock, mocker: MockerFixture, holds: Mock
) -> Generator[CatalogDocks]:
    """The docks of ``dock`` with ``holds`` behind the buttons, no catalog open, a folder's location spelled as the
    tests do and a scan that finds nothing.

    :param qtbot: pytest-qt fixture.
    :param queue: the queue its jobs run on.
    :param catalog: the mock catalog.
    :param mocker: pytest-mock fixture.
    :param holds: what keeps a root where it is.
    :yields: the docks.
    """
    mocker.patch("rehuco_agent.rehuco.root_relocation.location_of", side_effect=location_at)
    scan_finding(mocker, {})
    dock = build_docks(qtbot, queue, catalog=catalog, holds=holds)
    yield dock
    dock.detach()


def place_editor(dock: CatalogDocks) -> RootPlaceEditor:
    """The editor behind the Location and Root file buttons.

    :param dock: the docks.
    :returns: the roots panel's place editor.
    """
    editor = dock.roots.findChild(RootPlaceEditor)
    assert editor is not None
    return editor


def place_pane(dock: CatalogDocks) -> RootEditPane:
    """The edit pane of the details pane.

    :param dock: the docks.
    :returns: the pane holding the Location and Root file buttons.
    """
    preview = dock.roots.findChild(RootsPreview)
    assert preview is not None
    return preview.root_edit_pane


def editing(dock: CatalogDocks, row: int) -> RootEditPane:
    """Turn the edit mode on with a root selected.

    :param dock: the docks, a catalog open.
    :param row: the root's row.
    :returns: the edit pane.
    """
    select_root(dock, row)
    dock.roots.edit_root_action.setChecked(True)
    return place_pane(dock)


def point_at(
    mocker: MockerFixture, dock: CatalogDocks, folder: Path, *, sure: bool = True, keeping: bool = False
) -> tuple[Mock, Mock]:
    """Answer the Browse dialog and its confirmation, which names the root's tasks when there are any (#772).

    :param mocker: pytest-mock fixture.
    :param dock: the docks.
    :param folder: the folder the dialog answers.
    :param sure: what the confirmation answers.
    :param keeping: whether every task naming the root is chosen to stay, rather than what each says itself.
    :returns: the mocks of the dialog and of the confirmation without tasks.
    """
    ask = mocker.patch.object(place_editor(dock), "ask_folder", return_value=folder)
    confirm = mocker.patch.object(place_editor(dock), "confirm_location", return_value=sure)

    def choose(_root: MappedRoot, _folder: Path, _cached: int, tasks: Sequence[RootTask]) -> RootTaskAnswer:
        return RootTaskAnswer(kept=[task.status.serial for task in tasks]) if keeping else NO_ROOT_TASK_CHOSEN

    mocker.patch.object(place_editor(dock), "choose_tasks", side_effect=choose)
    return ask, confirm


@mark.usefixtures("served", "saves")
# pylint: disable-next=too-many-arguments,too-many-positional-arguments
def test_browse_points_a_mapped_root_at_the_folder_and_starts_its_cache_over(
    mocker: MockerFixture,
    qtbot: QtBot,
    held_dock: CatalogDocks,
    queue: TaskQueue,
    cache: MagicMock,
    catalog: Mock,
    on_disk: dict[Path, str],
) -> None:
    """The root file gets the new location, this machine maps the folder, and the cache is cleared before the new
    folder is scanned -- on the queue, in that order.

    **Test steps:**

    * open a catalog, hold the queue, select the first root and click Browse, answering a folder and Yes
    * verify the question started at the old folder, the root file holds the new location, and this machine maps it
    * verify the root was hidden and the queue holds a clear and then a scan of it
    * release the queue and verify the cache was cleared of that root
    """
    held_dock.catalog.open_rehuco(REHUCO_PATH)
    gate = GateJob()
    queue.enqueue(gate)
    assert gate.entered.wait(10)
    ask, _confirm = point_at(mocker, held_dock, NEW_FOLDER)
    pane = editing(held_dock, 0)
    assert pane.location_button.text() == "Browse..."

    pane.location_button.click()

    assert ask.call_args.args[1] == TUTORIALS
    assert json.loads(on_disk[TUTORIALS_FILE])["location"] == location_at(NEW_FOLDER)
    assert held_dock.catalog.root_paths()[TUTORIALS_ID] == NEW_FOLDER
    catalog.hide.assert_called_with(TUTORIALS_ID)
    labels = [status.label for status in queue.jobs()]
    assert labels[1].startswith("Clear root")
    assert labels[2].startswith("Scan")
    # the scan is the clear's child (#767)
    assert queue.jobs()[2].parent == queue.jobs()[1].serial
    cache.clear_root.assert_not_called()
    gate.let_finish()
    wait_for_jobs(qtbot, queue)
    cache.clear_root.assert_called_once_with(TUTORIALS_ID)


@mark.usefixtures("served", "saves")
def test_the_root_is_shown_again_when_its_clear_has_ended(
    qtbot: QtBot, held_dock: CatalogDocks, queue: TaskQueue, catalog: Mock, mocker: MockerFixture
) -> None:
    """A root being cleared stays hidden through any reconcile, and is shown again by the one the clear ends with.

    **Test steps:**

    * open a catalog, hold the queue and point the first root at another folder
    * reconcile while the clear waits, and verify the root is hidden again each time
    * release the queue and verify the end of the clear reconciles without hiding the root
    """
    held_dock.catalog.open_rehuco(REHUCO_PATH)
    gate = GateJob()
    queue.enqueue(gate)
    assert gate.entered.wait(10)
    point_at(mocker, held_dock, NEW_FOLDER)
    editing(held_dock, 0).location_button.click()
    hidden = catalog.hide.call_count
    assert hidden >= 1

    held_dock.catalog.commit_roots()
    assert catalog.hide.call_count > hidden
    hidden = catalog.hide.call_count
    reconciles = catalog.reconcile.call_count

    gate.let_finish()
    wait_for_jobs(qtbot, queue)
    qtbot.waitUntil(lambda: catalog.reconcile.call_count > reconciles, timeout=10_000)

    assert catalog.hide.call_count == hidden


@mark.usefixtures("served", "saves")
def test_a_declined_confirmation_changes_nothing(
    mocker: MockerFixture, held_dock: CatalogDocks, queue: TaskQueue, saves: MagicMock, cache: MagicMock
) -> None:
    """Asked to point the root elsewhere, a No leaves its file, its mapping and its cache as they were.

    **Test steps:**

    * open a catalog, select the first root and click Browse, answering a folder and No
    * verify the question named the cached entries, nothing was written, the mapping is the old folder and no job ran
    """
    held_dock.catalog.open_rehuco(REHUCO_PATH)
    saves.reset_mock()
    _ask, confirm = point_at(mocker, held_dock, NEW_FOLDER, sure=False)

    editing(held_dock, 0).location_button.click()

    (root, folder, cached) = confirm.call_args.args
    assert (root.root_id, folder, cached) == (TUTORIALS_ID, NEW_FOLDER, 0)
    saves.assert_not_called()
    assert held_dock.catalog.root_paths()[TUTORIALS_ID] == TUTORIALS
    assert queue.jobs() == ()
    cache.clear_root.assert_not_called()


@mark.usefixtures("served", "saves")
def test_the_same_folder_chosen_is_not_asked_about(mocker: MockerFixture, held_dock: CatalogDocks) -> None:
    """Pointing a root at the folder it is at asks nothing and changes nothing.

    **Test steps:**

    * select the first root and click Browse, answering its own folder
    * verify the confirmation was not asked
    """
    held_dock.catalog.open_rehuco(REHUCO_PATH)
    _ask, confirm = point_at(mocker, held_dock, TUTORIALS)

    editing(held_dock, 0).location_button.click()

    confirm.assert_not_called()


@mark.usefixtures("served", "saves")
def test_a_folder_inside_another_root_is_refused_with_the_reason(
    mocker: MockerFixture, held_dock: CatalogDocks
) -> None:
    """A folder under another root is refused, and the warning says why; nothing is written or queued.

    **Test steps:**

    * select the first root and click Browse, answering a folder inside the second root, and Yes
    * verify a warning titled Change Location with the catalog's reason, and the mapping is as it was
    """
    held_dock.catalog.open_rehuco(REHUCO_PATH)
    warning = mocker.patch(WARNING)
    point_at(mocker, held_dock, PACKS / "inside")

    editing(held_dock, 0).location_button.click()

    warning.assert_called_once_with(held_dock.roots, "Change Location", held_dock.catalog.save_error)
    assert "is inside the root packs" in held_dock.catalog.save_error
    assert held_dock.catalog.root_paths()[TUTORIALS_ID] == TUTORIALS


@mark.usefixtures("served", "saves")
def test_a_folder_holding_a_root_file_of_the_catalog_is_refused(mocker: MockerFixture, held_dock: CatalogDocks) -> None:
    """The root files are never inside a root, so a folder that would hold one is refused.

    **Test steps:**

    * select the first root and click Browse, answering the folder the root files are in, and Yes
    * verify a warning titled Change Location and the mapping as it was
    """
    held_dock.catalog.open_rehuco(REHUCO_PATH)
    warning = mocker.patch(WARNING)
    point_at(mocker, held_dock, REHUCO_PATH.parent)

    editing(held_dock, 0).location_button.click()

    warning.assert_called_once()
    assert warning.call_args.args[1] == "Change Location"
    assert held_dock.catalog.root_paths()[TUTORIALS_ID] == TUTORIALS


@mark.usefixtures("served")
def test_a_refused_write_puts_the_old_mapping_back(
    mocker: MockerFixture, held_dock: CatalogDocks, saves: MagicMock, queue: TaskQueue
) -> None:
    """When the root file cannot be written, this machine still maps the old folder, and nothing is queued.

    **Test steps:**

    * open a catalog, make the write fail, select the first root and click Browse, answering a folder and Yes
    * verify a warning titled Change Location, the mapping is the old folder and the queue holds nothing
    """
    held_dock.catalog.open_rehuco(REHUCO_PATH)
    warning = mocker.patch(WARNING)
    point_at(mocker, held_dock, NEW_FOLDER)
    saves.side_effect = PermissionError("read-only folder")
    mocker.patch("rehuco_core.rehuroot_file.atomic_write_text", side_effect=PermissionError("read-only folder"))

    editing(held_dock, 0).location_button.click()

    warning.assert_called_once()
    assert warning.call_args.args[1] == "Change Location"
    assert held_dock.catalog.root_paths()[TUTORIALS_ID] == TUTORIALS
    assert queue.jobs() == ()


@mark.usefixtures("served", "saves")
def test_a_move_naming_the_root_refuses_both_edits(
    mocker: MockerFixture, held_dock: CatalogDocks, holds: Mock, queue: TaskQueue
) -> None:
    """While a move names the root, neither its location nor its file is changed, and the warning names the move.

    **Test steps:**

    * open a catalog and say a move named "Move to Library" names the first root
    * click Browse and Save As, and verify each warned with the move's name and asked for no folder or file
    * verify nothing was queued
    """
    held_dock.catalog.open_rehuco(REHUCO_PATH)
    holds.move_naming.return_value = "Move to Library"
    warning = mocker.patch(WARNING)
    ask_folder = mocker.patch.object(place_editor(held_dock), "ask_folder")
    ask_file = mocker.patch.object(place_editor(held_dock), "ask_root_file")
    pane = editing(held_dock, 0)

    pane.location_button.click()
    pane.root_file_button.click()

    assert [call.args[1] for call in warning.call_args_list] == ["Change Location", "Move Root File"]
    assert all('"Move to Library" is on the Tasks list' in call.args[2] for call in warning.call_args_list)
    holds.move_naming.assert_called_with(TUTORIALS_ID)
    ask_folder.assert_not_called()
    ask_file.assert_not_called()
    assert queue.jobs() == ()


@mark.usefixtures("served", "saves")
@mark.parametrize(
    ("records", "said"),
    [
        (["a", "b"], "are open: a, b."),
        ([str(number) for number in range(7)], "are open: 0, 1, 2, 3, 4 and 2 more."),
    ],
)
def test_open_records_refuse_a_location_change_and_are_named(
    mocker: MockerFixture, held_dock: CatalogDocks, holds: Mock, records: list[str], said: str
) -> None:
    """A record open under the root's folder keeps the root where it is: the first few are named, then how many more.

    **Test steps:**

    * open a catalog and say records are open under the first root, two and then seven
    * click Browse and verify the warning names them (five at most), and asked for no folder
    * verify the records were asked about by the root's folder
    """
    held_dock.catalog.open_rehuco(REHUCO_PATH)
    holds.open_records.return_value = records
    warning = mocker.patch(WARNING)
    ask_folder = mocker.patch.object(place_editor(held_dock), "ask_folder")

    editing(held_dock, 0).location_button.click()

    warning.assert_called_once()
    assert warning.call_args.args[1] == "Change Location"
    assert said in warning.call_args.args[2]
    ask_folder.assert_not_called()
    holds.open_records.assert_called_once_with(TUTORIALS)


@mark.usefixtures("served", "saves")
def test_a_record_opened_while_the_question_was_up_refuses_the_change(
    mocker: MockerFixture, held_dock: CatalogDocks, holds: Mock, queue: TaskQueue
) -> None:
    """The holds are asked again after the dialogs, which let the app run on.

    **Test steps:**

    * click Browse with nothing open, and have a record open while the folder question is up
    * verify the change was refused with a warning and nothing was queued
    """
    held_dock.catalog.open_rehuco(REHUCO_PATH)
    warning = mocker.patch(WARNING)
    _ask, confirm = point_at(mocker, held_dock, NEW_FOLDER)
    confirm.side_effect = lambda *_args: holds.open_records.configure_mock(return_value=["late"]) or True

    editing(held_dock, 0).location_button.click()

    warning.assert_called_once()
    assert "late" in warning.call_args.args[2]
    assert held_dock.catalog.root_paths()[TUTORIALS_ID] == TUTORIALS
    assert queue.jobs() == ()


@mark.usefixtures("served", "saves")
def test_a_catalog_that_cannot_be_saved_offers_no_edit_of_a_mapped_root(
    mocker: MockerFixture, held_dock: CatalogDocks
) -> None:
    """On a read-only catalog a mapped root's location and file are not editable.

    **Test steps:**

    * open a catalog and make it read-only, select the first root and turn the edit mode on
    * verify neither button is enabled
    """
    held_dock.catalog.open_rehuco(REHUCO_PATH)
    mocker.patch.object(RootCatalog, "editable", new_callable=mocker.PropertyMock, return_value=False)
    select_root(held_dock, 0)

    pane = place_pane(held_dock)
    held_dock.roots.edit_root_action.setChecked(True)

    assert not pane.location_button.isEnabled()
    assert not pane.root_file_button.isEnabled()


@mark.usefixtures("served", "saves")
def test_the_edit_mode_fills_the_place_fields(held_dock: CatalogDocks) -> None:
    """The Location and Root file fields hold what the root's rows said, read-only: they change by their buttons.

    **Test steps:**

    * open a catalog, select the first root and turn the edit mode on
    * verify the fields hold the location and the root file and cannot be typed in
    """
    held_dock.catalog.open_rehuco(REHUCO_PATH)
    select_root(held_dock, 0)

    pane = editing(held_dock, 0)

    assert pane.location_edit.text() == str(TUTORIALS)
    assert pane.root_file_edit.text() == str(TUTORIALS_FILE)
    assert pane.location_edit.isReadOnly()
    assert pane.root_file_edit.isReadOnly()


@mark.usefixtures("served")
def test_save_as_moves_the_root_file_and_the_catalog_follows(
    mocker: MockerFixture, held_dock: CatalogDocks, saves: MagicMock, on_disk: dict[Path, str], cache: MagicMock
) -> None:
    """The root file is written where it is sent, the catalog's reference follows, and the cache is not touched.

    **Test steps:**

    * open a catalog, select the first root, turn the edit mode on and click Save As, answering a path
    * verify the dialog opened at the old file, the file is where it was sent and the catalog lists it there
    * verify the written catalog names the new file, and the root's cache was not cleared
    """
    held_dock.catalog.open_rehuco(REHUCO_PATH)
    ask = mocker.patch.object(place_editor(held_dock), "ask_root_file", return_value=NEW_FILE)
    pane = editing(held_dock, 0)

    pane.root_file_button.click()

    assert ask.call_args.args[0] == TUTORIALS_FILE
    assert json.loads(on_disk[NEW_FILE])["id"] == ROOT_IDS[0]
    file = held_dock.catalog.file
    assert isinstance(file, RehucoFile)
    assert file.roots[0].file == NEW_FILE  # pylint: disable=no-member
    assert json.loads(saves.call_args.args[1])["roots"][0] == {"file": "moved/tutorials.rehuroot"}
    cache.clear_root.assert_not_called()


@mark.usefixtures("served", "saves")
def test_save_as_to_the_same_file_does_nothing(mocker: MockerFixture, held_dock: CatalogDocks) -> None:
    """Choosing the file the root is in is not a move.

    **Test steps:**

    * click Save As, answering the root's own file
    * verify the catalog was not asked to move it
    """
    held_dock.catalog.open_rehuco(REHUCO_PATH)
    mocker.patch.object(place_editor(held_dock), "ask_root_file", return_value=TUTORIALS_FILE)
    move = mocker.spy(RootCatalog, "move_root_file")

    editing(held_dock, 0).root_file_button.click()

    move.assert_not_called()


@mark.usefixtures("served", "saves")
def test_save_as_inside_a_root_is_refused_with_the_reason(mocker: MockerFixture, held_dock: CatalogDocks) -> None:
    """A root file is never inside a root this machine maps; the warning says which.

    **Test steps:**

    * click Save As, answering a path inside the second root
    * verify a warning titled Move Root File with the catalog's reason, and the file is where it was
    """
    held_dock.catalog.open_rehuco(REHUCO_PATH)
    warning = mocker.patch(WARNING)
    mocker.patch.object(place_editor(held_dock), "ask_root_file", return_value=PACKS / "tutorials.rehuroot")

    editing(held_dock, 0).root_file_button.click()

    warning.assert_called_once_with(held_dock.roots, "Move Root File", held_dock.catalog.save_error)
    assert "is inside the root packs" in held_dock.catalog.save_error
    file = held_dock.catalog.file
    assert file is not None
    assert file.roots[0].file == TUTORIALS_FILE  # pylint: disable=no-member


@mark.usefixtures("served", "saves")
def test_the_real_root_file_question_offers_the_root_file_suffix(
    mocker: MockerFixture, held_dock: CatalogDocks
) -> None:
    """The system's save dialog is the question, opening at the root's file and offering root files; canceling answers
    nothing.

    **Test steps:**

    * ask the real question with the system dialog answering a path, then nothing
    * verify the path or none, and the dialog's starting file and filter
    """
    chooser = mocker.patch(
        "rehuco_agent.rehuco.root_place_editor.QFileDialog.getSaveFileName",
        side_effect=[("/picked/x.rehuroot", ""), ("", "")],
    )

    assert place_editor(held_dock).ask_root_file(TUTORIALS_FILE) == Path("/picked/x.rehuroot")
    assert place_editor(held_dock).ask_root_file(TUTORIALS_FILE) is None

    assert chooser.call_args.args[1:] == ("Root File", str(TUTORIALS_FILE), "Root files (*.rehuroot)")


@mark.parametrize(("cached", "said"), [(1, "1 cached entry is dropped"), (3, "3 cached entries are dropped")])
def test_the_real_confirmation_says_what_the_change_does(
    mocker: MockerFixture, held_dock: CatalogDocks, cached: int, said: str
) -> None:
    """The question names the root, the folder and the cache, and defaults to No.

    **Test steps:**

    * ask the real question for a root with one and then three cached entries, the box patched to answer Yes
    * verify the text names the root and the folder and counts the entries, and No is the default button
    """
    box = mocker.patch(
        "rehuco_agent.rehuco.root_place_editor.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes
    )
    root = mapped_root(TUTORIALS, "tutorials")

    assert place_editor(held_dock).confirm_location(root, NEW_FOLDER, cached)

    text = box.call_args.args[2]
    assert 'Point the root "tutorials"' in text
    assert str(NEW_FOLDER) in text
    assert said in text
    assert box.call_args.args[4] == QMessageBox.StandardButton.No


@mark.usefixtures("served", "saves")
def test_an_unmapped_roots_file_is_moved(
    mocker: MockerFixture, away_dock: CatalogDocks, on_disk: dict[Path, str]
) -> None:
    """The root file moves whether or not this machine maps the root: only the file and the reference change.

    **Test steps:**

    * open a catalog with an unmapped third root, select it, turn the edit mode on and click Save As
    * verify the file is where it was sent, the catalog lists it there, and the root is still unmapped
    """
    target = Path("/fake/moved/away.rehuroot")
    mocker.patch.object(place_editor(away_dock), "ask_root_file", return_value=target)

    pane = editing(away_dock, 2)
    assert pane.root_file_button.isEnabled()
    pane.root_file_button.click()

    assert json.loads(on_disk[target])["id"] == str(AWAY_ID)
    file = away_dock.catalog.file
    assert file is not None
    assert file.roots[2].file == target  # pylint: disable=no-member
    assert AWAY_ID not in away_dock.catalog.root_paths()


@mark.usefixtures("served", "saves")
def test_a_skipped_roots_file_is_moved(
    mocker: MockerFixture, away_dock: CatalogDocks, on_disk: dict[Path, str]
) -> None:
    """A root the owner chose to skip on this machine has its file moved all the same.

    **Test steps:**

    * skip the unmapped third root, select it, turn the edit mode on and click Save As
    * verify the file is where it was sent and the root is still not mapped
    """
    target = Path("/fake/moved/away.rehuroot")
    assert away_dock.catalog.skip_roots([AWAY_ID])
    mocker.patch.object(place_editor(away_dock), "ask_root_file", return_value=target)

    pane = editing(away_dock, 2)
    assert pane.root_file_button.isEnabled()
    pane.root_file_button.click()

    assert json.loads(on_disk[target])["id"] == str(AWAY_ID)
    assert AWAY_ID not in away_dock.catalog.root_paths()


def test_the_buttons_do_nothing_with_no_root_current(mocker: MockerFixture, held_dock: CatalogDocks) -> None:
    """Called directly, as a stray trigger might, the slots ask nothing when no root is current.

    **Test steps:**

    * with no catalog open, call the Location and Root file slots
    * verify neither dialog was asked
    """
    editor = place_editor(held_dock)
    ask_folder = mocker.patch.object(editor, "ask_folder")
    ask_file = mocker.patch.object(editor, "ask_root_file")

    editor._RootPlaceEditor__on_location()  # type: ignore[attr-defined]  # pylint: disable=protected-access
    editor._RootPlaceEditor__on_root_file()  # type: ignore[attr-defined]  # pylint: disable=protected-access

    ask_folder.assert_not_called()
    ask_file.assert_not_called()


@mark.usefixtures("served", "saves")
def test_the_location_slot_changes_no_mapped_root_of_a_catalog_that_cannot_be_saved(
    mocker: MockerFixture, held_dock: CatalogDocks
) -> None:
    """Called directly on a read-only catalog, the Location slot asks nothing for a mapped root.

    **Test steps:**

    * open a catalog, make it read-only, select the first root and call the Location slot
    * verify the folder was not asked
    """
    held_dock.catalog.open_rehuco(REHUCO_PATH)
    mocker.patch.object(RootCatalog, "editable", new_callable=mocker.PropertyMock, return_value=False)
    ask_folder = mocker.patch.object(place_editor(held_dock), "ask_folder")
    select_root(held_dock, 0)

    place_editor(held_dock)._RootPlaceEditor__on_location()  # type: ignore[attr-defined]  # pylint: disable=protected-access

    ask_folder.assert_not_called()


def test_nothing_is_relocated_or_moved_with_no_catalog_open(held_dock: CatalogDocks) -> None:
    """With no file open there is no root to point elsewhere or to move.

    **Test steps:**

    * ask a catalog with nothing open to relocate a root and to move a root file
    * verify both say no
    """
    assert not held_dock.catalog.relocate_root(0, NEW_FOLDER)
    assert not held_dock.catalog.move_root_file(0, NEW_FILE)


def test_an_unmapped_root_is_not_relocated(away_dock: CatalogDocks) -> None:
    """Relocating is for a root this machine maps; an unmapped one is mapped first.

    **Test steps:**

    * open a catalog with an unmapped third root and ask to relocate it
    * verify it is refused, saying to map it first
    """
    assert not away_dock.catalog.relocate_root(2, NEW_FOLDER)
    assert "map it first" in away_dock.catalog.save_error


@mark.usefixtures("served", "saves")
def test_mappings_that_cannot_be_saved_refuse_the_relocation(mocker: MockerFixture, held_dock: CatalogDocks) -> None:
    """The mapping is written before the file; when it cannot be, nothing else is, and the file is read again.

    **Test steps:**

    * open a catalog and make saving this machine's mappings fail
    * relocate the first root and verify it is refused, and the mapping and the root file are as they were
    """
    held_dock.catalog.open_rehuco(REHUCO_PATH)
    mocker.patch.object(RootCatalog, "_RootCatalog__save_mappings", return_value=False)

    assert not held_dock.catalog.relocate_root(0, NEW_FOLDER)

    file = held_dock.catalog.file
    assert file is not None
    assert file.roots[0].location == location_at(TUTORIALS)  # pylint: disable=no-member
    assert held_dock.catalog.root_paths()[TUTORIALS_ID] == TUTORIALS


@mark.usefixtures("served", "saves")
def test_a_root_file_another_root_has_is_refused_with_the_reason(held_dock: CatalogDocks) -> None:
    """The catalog's reason for a file it already lists is the warning's text.

    **Test steps:**

    * open a catalog and move the first root's file onto the second root's
    * verify it is refused, saying a root file is already there
    """
    held_dock.catalog.open_rehuco(REHUCO_PATH)

    assert not held_dock.catalog.move_root_file(0, REHUCO_PATH.parent / f"{ROOT_IDS[1]}.rehuroot")
    assert "already there" in held_dock.catalog.save_error


def test_the_end_of_a_job_after_the_file_closed_says_nothing(held_dock: CatalogDocks) -> None:
    """A clear ending after its catalog closed changes nothing.

    **Test steps:**

    * with nothing open, tell the catalog a job ended
    * verify nothing was announced
    """
    heard = Mock()
    held_dock.catalog.roots_changed.connect(heard)
    held_dock.catalog.rows_changed.connect(heard)

    held_dock.catalog._RootCatalog__on_jobs_ended([])  # type: ignore[attr-defined]  # pylint: disable=protected-access

    heard.assert_not_called()


@mark.usefixtures("served", "saves")
def test_a_root_pointed_elsewhere_twice_is_shown_again_only_when_both_clears_ended(
    qtbot: QtBot, held_dock: CatalogDocks, queue: TaskQueue, mocker: MockerFixture
) -> None:
    """Each change of location queues a clear, and with the first one's chosen to stay, the root stays hidden until the
    last of them ends, so the first folder's rows are never shown between the two.

    **Test steps:**

    * open a catalog, hold the queue and point the first root at one folder and then at another, keeping its tasks
    * verify two clears are counted for the root
    * release the queue and verify none is left
    """
    held_dock.catalog.open_rehuco(REHUCO_PATH)
    gate = GateJob()
    queue.enqueue(gate)
    assert gate.entered.wait(10)
    for folder in (NEW_FOLDER, NEW_FOLDER.parent / "relocated-again"):
        point_at(mocker, held_dock, folder, keeping=True)
        editing(held_dock, 0).location_button.click()

    clearing = held_dock.catalog._RootCatalog__clearing  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert clearing._RootClears__counts == {TUTORIALS_ID: 2}  # pylint: disable=protected-access

    gate.let_finish()
    wait_for_jobs(qtbot, queue)
    qtbot.waitUntil(lambda: not list(clearing), timeout=10_000)


@mark.usefixtures("served", "saves")
def test_a_root_pointed_back_at_a_folder_whose_scan_still_waits_is_scanned_after_its_last_clear(
    qtbot: QtBot, held_dock: CatalogDocks, queue: TaskQueue, mocker: MockerFixture
) -> None:
    """A scan of the folder queued before the last clear is wiped by it, so it does not stand for the scan the change
    of location asks for: every clear is followed by a scan of its own.

    **Test steps:**

    * open a catalog, hold the queue and point the first root at one folder, at another, and back at the first,
      keeping its tasks each time
    * verify the queue holds a clear and then a scan three times over
    """
    held_dock.catalog.open_rehuco(REHUCO_PATH)
    gate = GateJob()
    queue.enqueue(gate)
    assert gate.entered.wait(10)
    for folder in (NEW_FOLDER, NEW_FOLDER.parent / "relocated-again", NEW_FOLDER):
        point_at(mocker, held_dock, folder, keeping=True)
        editing(held_dock, 0).location_button.click()

    verbs = [status.label.split(" ")[0] for status in queue.jobs()[1:]]
    assert verbs == ["Clear", "Scan", "Clear", "Scan", "Clear", "Scan"]

    gate.let_finish()
    wait_for_jobs(qtbot, queue)


@mark.usefixtures("served", "saves")
def test_a_root_being_cleared_stays_hidden_when_its_catalog_is_opened_again(
    mocker: MockerFixture, held_dock: CatalogDocks, queue: TaskQueue, catalog: Mock
) -> None:
    """Opening the same catalog again attaches a fresh cache session with every root visible; a root still being
    cleared is hidden in it again.

    **Test steps:**

    * open a catalog, hold the queue and point the first root at another folder
    * open the same file again
    * verify the root was hidden again after the first hide
    """
    held_dock.catalog.open_rehuco(REHUCO_PATH)
    gate = GateJob()
    queue.enqueue(gate)
    assert gate.entered.wait(10)
    point_at(mocker, held_dock, NEW_FOLDER)
    editing(held_dock, 0).location_button.click()
    hidden = catalog.hide.call_count

    held_dock.catalog.open_rehuco(REHUCO_PATH)

    assert catalog.hide.call_count > hidden
    catalog.hide.assert_called_with(TUTORIALS_ID)
    gate.let_finish()
