"""Tests for the Roots view's handling of a root this machine does not map (#514): it is listed grayed with *Map...* on
its Location row, which asks for a folder and maps it; removing it and adding a root report in terms of the location.

The panel runs over the mock catalog of ``test_catalog_docks``, with the ``.rehuco`` served and its writes captured.
"""

from dataclasses import replace
from pathlib import Path
from typing import Any, Final
from unittest.mock import MagicMock
from uuid import UUID

from pytest import fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.rehuco.root_catalog import RootCatalog
from rehuco_agent.rehuco.root_edit_pane import RootEditPane
from rehuco_agent.rehuco.root_place_editor import RootPlaceEditor
from rehuco_agent.rehuco.root_storage import NOT_MAPPED_ROW
from rehuco_agent.rehuco.roots_folder_model import RootsFolderModel
from rehuco_agent.rehuco.roots_panel import RootsPanel
from rehuco_agent.rehuco.roots_preview import RootsPreview
from rehuco_core import MappedRoot, RehucoRoot

from rehuco_agent_tests.mapped_roots import location_at, mapped_root

from .test_catalog_docks import (  # noqa: F401  # pylint: disable=unused-import
    PACKS,
    REHUCO_PATH,
    TUTORIALS,
    CatalogDocks,
    add_root,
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
    folder_candidate,
    select_root,
)

AWAY: Final = "//nas/data/Tutorials"
"""A location this machine has no mount for."""

AWAY_ID: Final = UUID("a41b9c3d-0000-4000-8000-000000000003")
"""The root served at :data:`AWAY`."""

WARNING: Final = "rehuco_agent.rehuco.root_place_editor.QMessageBox.warning"
"""Where the Map and Browse refusals are shown."""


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


@fixture(name="away_dock")
def fixture_away_dock(dock: CatalogDocks, served: dict[str, Any], saves: MagicMock) -> CatalogDocks:
    """The docks over a catalog of two mapped roots and a third this machine has no mount for, open, with its writes
    captured.

    :param dock: the docks.
    :param served: the served document.
    :param saves: captures the ``.rehuco`` writes.
    :returns: the docks, the unmapped root on row 2.
    """
    del saves
    served["roots"].append({"id": str(AWAY_ID), "location": AWAY, "label": "away"})
    assert dock.catalog.open_rehuco(REHUCO_PATH)
    return dock


def test_an_unmapped_root_is_listed_grayed_and_its_location_button_maps_where_a_mapped_ones_browses(
    away_dock: CatalogDocks,
) -> None:
    """The view lists every root of the file; the one this machine cannot find says so, and its Location row offers
    Map where a mapped root's offers Browse.

    **Test steps:**

    * open a file with a third, unmapped root, and read the view
    * verify the rows in the file's order, the third grayed with its one row, and no Map entry in its menu
    * turn the edit mode on for each kind of root and verify the Location button reads Map for the unmapped one and
      Browse for the mapped one
    """
    roots = away_dock.roots
    model = roots.roots_model
    assert [model.index(row, 0).data() for row in range(model.rowCount())] == ["tutorials", "packs", "away"]
    away = model.index(2, 0)
    assert away.data(RootsFolderModel.GRAYED_ROLE) is True
    assert model.index(0, 0, away).data() == NOT_MAPPED_ROW
    assert "Map..." not in [action.text() for action in roots.roots_context_actions(away)]

    roots.edit_root_action.setChecked(True)
    select_root(away_dock, 2)
    assert place_pane(away_dock).location_button.text() == "Map..."
    select_root(away_dock, 0)
    assert place_pane(away_dock).location_button.text() == "Browse..."


def test_scan_root_is_enabled_for_a_mapped_root_only(mocker: MockerFixture, away_dock: CatalogDocks) -> None:
    """An unmapped root has no folder here to scan (#644).

    **Test steps:**

    * open a file with an unmapped third root, and select each kind of root
    * verify Scan root is enabled for the mapped root only, and is in the menu of both
    * run the action's slot on the unmapped root all the same, and verify nothing is scanned
    """
    roots = away_dock.roots
    model = roots.roots_model
    scan_root = mocker.patch.object(away_dock.catalog, "scan_root")

    select_root(away_dock, 0)
    assert roots.scan_root_action.isEnabled()
    select_root(away_dock, 2)
    assert not roots.scan_root_action.isEnabled()
    assert roots.scan_root_action in roots.roots_context_actions(model.index(2, 0))

    roots._RootsPanel__on_scan_root()  # type: ignore[attr-defined]  # pylint: disable=protected-access
    scan_root.assert_not_called()


def test_map_asks_for_the_folder_and_maps_the_root(mocker: MockerFixture, away_dock: CatalogDocks) -> None:
    """The folder asked for becomes the root's folder here: the row is no longer grayed, and the file is not written.

    **Test steps:**

    * select the unmapped root, turn the edit mode on and click the Location button, answering a folder
    * verify the question was about that root, the root is mapped to the folder, and the row is a plain root again
    """
    folder = TUTORIALS.parent / "away"
    ask = mocker.patch.object(place_editor(away_dock), "ask_folder", return_value=folder)
    away_dock.roots.edit_root_action.setChecked(True)
    select_root(away_dock, 2)

    place_pane(away_dock).location_button.click()

    assert ask.call_args.args[0] == 'Map "away"'
    assert away_dock.catalog.root_paths()[AWAY_ID] == folder
    assert away_dock.roots.roots_model.index(2, 0).data(RootsFolderModel.GRAYED_ROLE) is False
    assert place_pane(away_dock).location_button.text() == "Browse..."


def test_an_unmapped_root_is_mapped_on_a_catalog_that_cannot_be_saved(
    mocker: MockerFixture, away_dock: CatalogDocks
) -> None:
    """Mapping writes this machine's mappings, not the file, so a read-only catalog still maps; its Save As stays off.

    **Test steps:**

    * make the catalog read-only, select the unmapped root and turn the edit mode on
    * verify the Location button is enabled and the Root file button is not
    * click the Location button, answering a folder, and verify the root is mapped
    """
    folder = TUTORIALS.parent / "away"
    mocker.patch.object(RootCatalog, "editable", new_callable=mocker.PropertyMock, return_value=False)
    mocker.patch.object(place_editor(away_dock), "ask_folder", return_value=folder)
    select_root(away_dock, 2)

    assert away_dock.roots.edit_root_action.isEnabled()
    away_dock.roots.edit_root_action.setChecked(True)
    pane = place_pane(away_dock)
    assert pane.location_button.isEnabled()
    assert not pane.root_file_button.isEnabled()

    pane.location_button.click()

    assert away_dock.catalog.root_paths()[AWAY_ID] == folder


def test_canceling_the_folder_question_maps_nothing(mocker: MockerFixture, away_dock: CatalogDocks) -> None:
    """A canceled question leaves the root as it was, without a word.

    **Test steps:**

    * select the unmapped root and click the Location button, canceling
    * verify nothing was mapped and no warning shown
    """
    warning = mocker.patch(WARNING)
    mocker.patch.object(place_editor(away_dock), "ask_folder", return_value=None)
    map_root = mocker.spy(RootCatalog, "map_root")
    away_dock.roots.edit_root_action.setChecked(True)
    select_root(away_dock, 2)

    place_pane(away_dock).location_button.click()

    map_root.assert_not_called()
    warning.assert_not_called()
    assert AWAY_ID not in away_dock.catalog.root_paths()


def test_a_folder_the_catalog_refuses_is_reported_with_its_reason(
    mocker: MockerFixture, away_dock: CatalogDocks
) -> None:
    """Mapping the root to a folder inside another root is refused, and the warning says why.

    **Test steps:**

    * select the unmapped root and click the Location button, answering a folder inside the first root
    * verify a warning titled Map Root with the catalog's reason, and the root is still unmapped
    """
    warning = mocker.patch(WARNING)
    mocker.patch.object(place_editor(away_dock), "ask_folder", return_value=TUTORIALS / "python")
    away_dock.roots.edit_root_action.setChecked(True)
    select_root(away_dock, 2)

    place_pane(away_dock).location_button.click()

    warning.assert_called_once_with(away_dock.roots, "Map Root", away_dock.catalog.save_error)
    assert "is inside the root tutorials" in away_dock.catalog.save_error
    assert AWAY_ID not in away_dock.catalog.root_paths()


@mark.parametrize(("picked", "expected"), [("/picked/folder", Path("/picked/folder")), ("", None)])
def test_the_real_folder_question_returns_the_folder_picked(
    mocker: MockerFixture, away_dock: CatalogDocks, picked: str, expected: Path | None
) -> None:
    """The system's folder dialog is the question, with the title and the folder it opens in; canceling answers
    nothing.

    **Test steps:**

    * ask the real question with the system dialog answering a folder, then nothing
    * verify the folder or none, and the dialog's title and starting folder
    """
    chooser = mocker.patch(
        "rehuco_agent.rehuco.root_place_editor.QFileDialog.getExistingDirectory", return_value=picked
    )

    assert place_editor(away_dock).ask_folder('Map "away"', None) == expected

    assert chooser.call_args.args[1:] == ('Map "away"', "")


def test_removing_an_unmapped_root_asks_with_no_cached_entries_and_removes_it(
    mocker: MockerFixture, away_dock: CatalogDocks
) -> None:
    """Nothing of an unmapped root is in the cache, so the question counts none, and it names the root as the file does.

    **Test steps:**

    * select the unmapped root and remove it
    * verify the question was about the location, with no cached entries, and the root is gone from the view
    """
    confirm = mocker.patch.object(away_dock.roots, "confirm_remove_root", return_value=True)
    select_root(away_dock, 2)

    away_dock.roots.remove_root_action.trigger()

    (asked, cached) = confirm.call_args.args
    assert isinstance(asked, RehucoRoot)
    assert asked.location == AWAY
    assert cached == 0
    assert away_dock.roots.roots_model.rowCount() == 2


@mark.parametrize(
    ("root", "name", "where"),
    [
        (mapped_root(TUTORIALS, "tutorials"), "tutorials", str(TUTORIALS)),
        (mapped_root(TUTORIALS, ""), str(TUTORIALS), str(TUTORIALS)),
        (RehucoRoot(AWAY_ID, "away", AWAY), "away", AWAY),
        (RehucoRoot(AWAY_ID, "", AWAY), AWAY, AWAY),
    ],
)
def test_the_removal_question_names_where_the_files_are(
    mocker: MockerFixture, away_dock: CatalogDocks, root: MappedRoot | RehucoRoot, name: str, where: str
) -> None:
    """The files stay where they are: this machine's folder for a mapped root, the location for one it cannot find.
    The root is named by its name, or by that same place while the name is empty.

    **Test steps:**

    * ask the real question for a mapped and an unmapped root, each with a name and without, the box patched to answer
    * verify the text names the root and the folder or the location
    """
    box = mocker.patch("rehuco_agent.rehuco.roots_panel.QMessageBox.question")

    RootsPanel.confirm_remove_root(away_dock.roots, root, 0)

    assert f'Remove the root "{name}" from this catalog?' in box.call_args.args[2]
    assert f"stay where they are, in {where}." in box.call_args.args[2]


def test_a_root_the_catalog_refuses_to_add_is_reported_with_its_reason(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, served: dict[str, Any], saves: MagicMock
) -> None:
    """Add Roots asks the catalog, and what it refuses -- here a location the file came to list since the dialog
    planned it -- is shown as the warning, with nothing written.

    **Test steps:**

    * open a catalog and add a folder whose line has the first root's location
    * verify a warning titled Add Roots with the file's reason, nothing written, and no new row
    """
    del served
    warning = mocker.patch(WARNING)
    mocker.patch.object(
        dock.roots,
        "ask_roots_to_add",
        side_effect=lambda: (
            replace(folder_candidate(dock, PACKS.parent / "elsewhere"), location=location_at(TUTORIALS)),
        ),
    )
    dock.catalog.open_rehuco(REHUCO_PATH)

    add_root(qtbot, dock)

    warning.assert_called_once_with(dock.roots, "Add Roots", f"Already a root: {location_at(TUTORIALS)}")
    saves.assert_not_called()
    assert dock.roots.roots_model.rowCount() == 2
