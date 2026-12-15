"""Tests for naming a root's temporary folder in the Roots view (#739): when its field takes typing and what it says
when it does not, and the rename leaving it starts.

Most look at no disk: what the folder holds and what the rename answers are patched at the two core calls, and the pane
shows roots built by hand. The last region drives the Roots panel over real folders.
"""

import json
import threading
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any, Final
from unittest.mock import MagicMock, Mock
from uuid import UUID

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QWidget
from pytest import fixture, mark, param
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.rehuco import root_temporary_folders
from rehuco_agent.rehuco.root_catalog import RootCatalog
from rehuco_agent.rehuco.root_temporary_folders import (
    AWAY_REASON,
    IN_USE_REASON,
    RENAMING_REASON,
    UNMAPPED_REASON,
    RootTemporaryFolders,
)
from rehuco_agent.rehuco.roots_folder_model import RootsFolderModel
from rehuco_agent.rehuco.roots_management import row_in_transit
from rehuco_agent.rehuco.roots_preview import LOOKING_REASON, RootsPreview
from rehuco_core import (
    MappedRoot,
    RehucoRoot,
    RehurootChangedError,
    RehurootFile,
    RenameCoordinator,
    RootStorage,
    TemporaryFolderInUseError,
    TemporaryFolderState,
    temporary_folder_problem,
)

from .test_catalog_docks import (  # noqa: F401  # pylint: disable=unused-import
    REHUCO_PATH,
    ROOT_IDS,
    CatalogDocks,
    fixture_cache,
    fixture_cached_rows,
    fixture_catalog,
    fixture_dock,
    fixture_folders,
    fixture_machine,
    fixture_no_open_scan,
    fixture_on_disk,
    fixture_queue,
    fixture_saves,
    fixture_served,
    open_root_folder,
    select_root,
    without_separators,
)

MODULE: Final = "rehuco_agent.rehuco.root_temporary_folders"
WARNING: Final = f"{MODULE}.QMessageBox.warning"
TIMEOUT: Final = 5000

LIB: Final = MappedRoot(
    UUID(int=1),
    "lib",
    "//nas/data/Lib",
    Path("/fake/lib"),
    RootStorage.LOCAL,
    file=Path("/fake/lib.rehuroot"),
    temporary_folder="__TMP",
)
OTHER: Final = replace(LIB, root_id=UUID(int=2), label="other", path=Path("/fake/other"), file=Path("/fake/o.rehuroot"))
AWAY: Final = RehucoRoot(UUID(int=3), "away", "//nas/data/Away", file=Path("/fake/away.rehuroot"))


# region a pane over roots built by hand


class Pane:  # pylint: disable=too-many-instance-attributes
    """The details pane in the edit mode over :data:`LIB`, :data:`OTHER` and :data:`AWAY`, its field's object, and a
    catalog that shows a root's file as handed to it.

    :param qtbot: pytest-qt fixture.
    """

    def __init__(self, qtbot: QtBot) -> None:
        self.roots: list[MappedRoot | RehucoRoot] = [LIB, OTHER, AWAY]
        self.row = 0
        self.model: Final = RootsFolderModel()
        self.model.set_roots(self.roots, None)
        self.preview: Final = RootsPreview(self.model, RenameCoordinator())
        qtbot.addWidget(self.preview)
        self.model.setParent(self.preview)  # deleted with the preview qtbot deletes (#529)
        self.catalog: Final = Mock(spec=RootCatalog)
        self.catalog.mapped_roots.side_effect = lambda: [root for root in self.roots if isinstance(root, MappedRoot)]
        self.catalog.adopt_root_file.side_effect = self.adopt
        self.coordinator: Final = RenameCoordinator()
        self.owner: Final = QWidget(self.preview)
        self.folders: Final = RootTemporaryFolders(self.catalog, self.preview, self.coordinator, self.owner)
        self.preview.set_editing(True)

    def adopt(self, file: Mock) -> None:
        """Show a root under the name its file holds now, as the open catalog does.

        :param file: the file.
        """
        self.roots = [
            replace(root, temporary_folder=file.temporary_folder) if root.root_id == file.root_id else root
            for root in self.roots
        ]
        self.model.set_roots(self.roots, None)
        self.show(self.row)

    def show(self, row: int) -> None:
        """Show a root.

        :param row: its row.
        """
        self.row = row
        self.preview.show_index(self.model.index(row, 0))

    @property
    def enabled(self) -> bool:
        """Whether the field takes typing."""
        return self.preview.root_temporary_folder_edit.isEnabled()

    @property
    def tooltip(self) -> str:
        """The field's tooltip."""
        return self.preview.root_temporary_folder_edit.toolTip()

    @property
    def text(self) -> str:
        """What the field says."""
        return self.preview.root_temporary_folder_edit.text()


@fixture(name="state")
def fixture_state(mocker: MockerFixture) -> MagicMock:
    """What a look at a root's temporary folder answers: made, and empty.

    :param mocker: pytest-mock fixture.
    :returns: the patched look.
    """
    return mocker.patch(f"{MODULE}.temporary_folder_state", return_value=TemporaryFolderState.EMPTY)


@fixture(name="rename")
def fixture_rename(mocker: MockerFixture) -> MagicMock:
    """The rename, answering the root's file under the new name.

    :param mocker: pytest-mock fixture.
    :returns: the patched rename.
    """
    return mocker.patch(
        f"{MODULE}.rename_temporary_folder",
        side_effect=lambda _file, root_id, _root, _shown, name, _coordinator: written(root_id, name),
    )


@fixture(name="warning")
def fixture_warning(mocker: MockerFixture) -> MagicMock:
    """The message box a refusal is said in, answered at once.

    :param mocker: pytest-mock fixture.
    :returns: the patched call.
    """
    return mocker.patch(WARNING)


@fixture(name="pane")
def fixture_pane(qtbot: QtBot, state: MagicMock) -> Pane:
    """A pane showing no root yet.

    :param qtbot: pytest-qt fixture.
    :param state: the patched look.
    :returns: the pane.
    """
    del state
    return Pane(qtbot)


def written(root_id: UUID, name: str) -> Mock:
    """A root's file holding a name.

    :param root_id: the root.
    :param name: the name.
    :returns: the stand-in.
    """
    file = Mock(spec=RehurootFile)
    file.root_id, file.temporary_folder = root_id, name
    return file


class Held:  # pylint: disable=too-few-public-methods
    """A core call held until let go, so what the pane says meanwhile can be read.

    :param answer: what it does then, given its arguments.
    """

    def __init__(self, answer: Callable[..., object]) -> None:
        self.__answer: Final = answer
        self.entered: Final = threading.Event()
        self.let_go: Final = threading.Event()

    def __call__(self, *args: Any) -> object:
        self.entered.set()
        assert self.let_go.wait(TIMEOUT / 1000), "the test never let the call go"
        return self.__answer(*args)


# endregion


# region when the field takes typing


def test_the_field_takes_typing_once_its_folder_was_seen_empty(qtbot: QtBot, pane: Pane, state: MagicMock) -> None:
    """Until the first look answers the name cannot be edited, the tooltip saying so; then it can, and the tooltip says
    what the folder is.

    **Test steps:**

    * hold the look, show the root, and check the field is grayed with its reason
    * let the look go, and check the field is enabled with its own tooltip, and what was looked at
    """
    held = Held(lambda *_args: TemporaryFolderState.ABSENT)
    state.side_effect = held
    pane.show(0)
    assert not pane.enabled
    assert pane.tooltip == LOOKING_REASON
    assert pane.text == "__TMP"

    held.let_go.set()
    qtbot.waitUntil(lambda: pane.enabled, timeout=TIMEOUT)

    assert "a move stages its copy" in pane.tooltip
    state.assert_called_once_with(LIB.path, "__TMP")


@mark.parametrize(
    ("answer", "reason"),
    [
        param(TemporaryFolderState.IN_USE, IN_USE_REASON, id="not-empty"),
        param(OSError("the share is off"), AWAY_REASON, id="offline"),
    ],
)
def test_a_folder_that_cannot_be_renamed_grays_the_field_with_the_reason(
    qtbot: QtBot, pane: Pane, state: MagicMock, answer: TemporaryFolderState | OSError, reason: str
) -> None:
    """A folder holding something, or one that cannot be looked at, is not renamed, and the tooltip says which.

    **Test steps:**

    * make the look answer, and show the root
    * check the field is grayed with the reason
    """
    state.side_effect = [answer]

    pane.show(0)
    qtbot.waitUntil(lambda: pane.tooltip == reason, timeout=TIMEOUT)

    assert not pane.enabled


def test_a_root_not_mapped_here_is_not_looked_at(pane: Pane, state: MagicMock) -> None:
    """With no folder on this machine nobody can say whether the temporary one is empty.

    **Test steps:**

    * show the unmapped root
    * check the field is grayed with the reason, and nothing was looked at
    """
    pane.show(2)

    assert not pane.enabled
    assert pane.tooltip == UNMAPPED_REASON
    state.assert_not_called()


def test_the_folder_is_looked_at_again_while_it_is_edited(
    qtbot: QtBot, mocker: MockerFixture, state: MagicMock
) -> None:
    """A copy leaving the folder lets it be renamed, with nothing to press: the folder is looked at again while the
    editors are on screen, and not while they are hidden.

    **Test steps:**

    * show a root whose folder is not empty, the pane hidden, and check the folder was looked at only once
    * show the pane, empty the folder, and check the field comes on
    """
    mocker.patch.object(root_temporary_folders, "LOOK_INTERVAL_MS", 10)
    state.return_value = TemporaryFolderState.IN_USE
    pane = Pane(qtbot)
    pane.show(0)
    qtbot.waitUntil(lambda: pane.tooltip == IN_USE_REASON, timeout=TIMEOUT)
    qtbot.wait(60)
    state.assert_called_once()

    pane.preview.show()
    state.return_value = TemporaryFolderState.EMPTY

    qtbot.waitUntil(lambda: pane.enabled, timeout=TIMEOUT)


def test_a_look_still_out_is_not_asked_again(qtbot: QtBot, pane: Pane, state: MagicMock) -> None:
    """A share that does not answer holds one thread, not one more for every time its root is shown.

    **Test steps:**

    * hold the look and show the root three times
    * check it was asked once; let it go and check it is asked again the next time
    """
    held = Held(lambda *_args: TemporaryFolderState.EMPTY)
    state.side_effect = held
    for _ in range(3):
        pane.show(0)
    assert held.entered.wait(TIMEOUT / 1000)
    state.assert_called_once()

    held.let_go.set()
    qtbot.waitUntil(lambda: pane.enabled, timeout=TIMEOUT)
    pane.show(0)
    qtbot.waitUntil(lambda: state.call_count == 2, timeout=TIMEOUT)


def test_an_answer_for_another_root_is_dropped(qtbot: QtBot, pane: Pane, state: MagicMock) -> None:
    """A late answer says nothing of the root shown by then.

    **Test steps:**

    * hold the first root's look, which will say empty, and show the second, whose folder is not
    * let the first go, and check the field stays grayed for the second's reason
    """
    held = Held(lambda *_args: TemporaryFolderState.EMPTY)
    state.side_effect = lambda root, name: held(root, name) if root == LIB.path else TemporaryFolderState.IN_USE
    pane.show(0)
    pane.show(1)
    qtbot.waitUntil(lambda: pane.tooltip == IN_USE_REASON, timeout=TIMEOUT)

    held.let_go.set()
    qtbot.wait(50)

    assert not pane.enabled
    assert pane.tooltip == IN_USE_REASON


# endregion


# region the rename


def ready(qtbot: QtBot, pane: Pane) -> None:
    """Show the first root and wait until its field takes typing.

    :param qtbot: pytest-qt fixture.
    :param pane: the pane.
    """
    pane.show(0)
    qtbot.waitUntil(lambda: pane.enabled, timeout=TIMEOUT)


def test_a_name_typed_is_renamed_and_shown(qtbot: QtBot, pane: Pane, rename: MagicMock, warning: MagicMock) -> None:
    """The name is renamed off the GUI thread inside the app's barrier; the catalog takes the file as written, and the
    field shows the new name, open to typing again.

    **Test steps:**

    * hold the rename, type a name with spaces around it, and check the field is grayed saying so
    * let it go, and check what was asked, what the catalog was handed and what the field shows
    """
    ready(qtbot, pane)
    held = Held(lambda *_args: written(LIB.root_id, "__STAGE"))
    rename.side_effect = held

    pane.folders.rename(LIB.root_id, " __STAGE ")

    assert pane.tooltip == RENAMING_REASON
    assert not pane.enabled
    assert pane.text == "__STAGE"
    held.let_go.set()
    qtbot.waitUntil(lambda: pane.enabled, timeout=TIMEOUT)

    rename.assert_called_once_with(LIB.file, LIB.root_id, LIB.path, "__TMP", "__STAGE", pane.coordinator)
    pane.catalog.adopt_root_file.assert_called_once()
    assert pane.text == "__STAGE"
    warning.assert_not_called()


def test_leaving_the_field_twice_renames_once(qtbot: QtBot, pane: Pane, rename: MagicMock) -> None:
    """Graying the field takes the keyboard from it, which ends the edit a second time.

    **Test steps:**

    * hold the rename and end the edit twice
    * check one rename was asked
    """
    ready(qtbot, pane)
    held = Held(lambda *_args: written(LIB.root_id, "__STAGE"))
    rename.side_effect = held

    pane.folders.rename(LIB.root_id, "__STAGE")
    pane.folders.rename(LIB.root_id, "__STAGE")
    held.let_go.set()
    qtbot.waitUntil(lambda: pane.enabled, timeout=TIMEOUT)

    rename.assert_called_once()


@mark.parametrize("typed", ["", "  ", "__TMP", " __TMP "])
def test_nothing_new_typed_renames_nothing(
    qtbot: QtBot, pane: Pane, rename: MagicMock, warning: MagicMock, typed: str
) -> None:
    """Leaving the field empty, or as it was, puts the name back and says nothing.

    **Test steps:**

    * put the text in the field and end the edit
    * check the field shows the name in use, and no rename and no warning
    """
    ready(qtbot, pane)
    pane.preview.root_temporary_folder_edit.setText(typed)

    pane.folders.rename(LIB.root_id, typed)

    assert pane.text == "__TMP"
    rename.assert_not_called()
    warning.assert_not_called()


def test_a_name_that_cannot_be_a_folders_is_refused_with_the_reason(
    qtbot: QtBot, pane: Pane, rename: MagicMock, warning: MagicMock
) -> None:
    """Nothing is asked of the disk for a name no temporary folder may have.

    **Test steps:**

    * type a name that is two folders
    * check the warning says why, the field shows the name in use, and nothing was renamed
    """
    ready(qtbot, pane)
    pane.preview.root_temporary_folder_edit.setText("a/b")

    pane.folders.rename(LIB.root_id, "a/b")

    warning.assert_called_once_with(pane.owner, "Edit Root", temporary_folder_problem("a/b"))
    assert pane.text == "__TMP"
    rename.assert_not_called()


def test_a_refused_rename_says_why_and_puts_the_name_back(
    qtbot: QtBot, pane: Pane, rename: MagicMock, warning: MagicMock
) -> None:
    """A folder that filled up meanwhile is not renamed, and nothing is taken into the catalog.

    **Test steps:**

    * make the rename refuse
    * check the warning says why, the field shows the old name, open to typing, and the catalog was handed nothing
    """
    ready(qtbot, pane)
    rename.side_effect = TemporaryFolderInUseError("it is not empty")

    pane.folders.rename(LIB.root_id, "__STAGE")
    qtbot.waitUntil(lambda: warning.called, timeout=TIMEOUT)

    warning.assert_called_once_with(pane.owner, "Edit Root", "it is not empty")
    assert pane.text == "__TMP"
    assert pane.enabled
    pane.catalog.adopt_root_file.assert_not_called()


@mark.parametrize("readable", [True, False])
def test_a_folder_named_by_another_machine_meanwhile_shows_that_name(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    qtbot: QtBot, mocker: MockerFixture, pane: Pane, rename: MagicMock, warning: MagicMock, readable: bool
) -> None:
    """A root's file written elsewhere since it was read refuses the rename, and the pane takes what it holds now; one
    that cannot be read again leaves the pane as it was.

    **Test steps:**

    * make the rename refuse because the file changed, the file naming another folder now, or not readable
    * check the warning, and that the field shows the name now known
    """
    ready(qtbot, pane)
    rename.side_effect = RehurootChangedError("changed on disk")
    mocker.patch.object(
        RehurootFile, "load", side_effect=[written(LIB.root_id, "__THEIRS") if readable else OSError("gone")]
    )

    pane.folders.rename(LIB.root_id, "__STAGE")
    qtbot.waitUntil(lambda: warning.called, timeout=TIMEOUT)

    warning.assert_called_once_with(pane.owner, "Edit Root", "changed on disk")
    assert pane.text == ("__THEIRS" if readable else "__TMP")
    assert pane.catalog.adopt_root_file.called is readable


def test_a_rename_ending_under_another_root_still_reaches_the_catalog(
    qtbot: QtBot, pane: Pane, rename: MagicMock, warning: MagicMock
) -> None:
    """The root renamed is not the one shown any more: its file is taken all the same, and the field stays the other
    root's, refused or not.

    **Test steps:**

    * hold the rename, show the second root, let it go, and check the catalog took the file and the field is the
      second root's
    * do the same with a rename that refuses, and check the warning is shown and the field is not touched
    """
    ready(qtbot, pane)
    held = Held(lambda *_args: written(LIB.root_id, "__STAGE"))
    rename.side_effect = held
    pane.folders.rename(LIB.root_id, "__STAGE")
    pane.show(1)
    held.let_go.set()
    qtbot.waitUntil(lambda: pane.catalog.adopt_root_file.called, timeout=TIMEOUT)
    assert pane.text == "__TMP"
    assert pane.catalog.mapped_roots()[0].temporary_folder == "__STAGE"

    pane.preview.root_temporary_folder_edit.setText("typing")
    rename.side_effect = OSError("no")
    pane.folders.rename(LIB.root_id, "__AGAIN")
    qtbot.waitUntil(lambda: warning.called, timeout=TIMEOUT)
    assert pane.text == "typing"


def test_a_rename_refused_with_no_root_in_the_editors_is_still_said(
    qtbot: QtBot, pane: Pane, rename: MagicMock, warning: MagicMock
) -> None:
    """The root renamed was left for one this machine does not map, so there is no field to put a name back in.

    **Test steps:**

    * hold a rename that will refuse, and show the unmapped root
    * let it go, and check the warning is shown and the field keeps that root's reason
    """
    ready(qtbot, pane)
    held = Held(Mock(side_effect=OSError("no")))
    rename.side_effect = held
    pane.folders.rename(LIB.root_id, "__STAGE")
    pane.show(2)

    held.let_go.set()
    qtbot.waitUntil(lambda: warning.called, timeout=TIMEOUT)

    assert pane.tooltip == UNMAPPED_REASON


def test_a_row_of_a_root_not_mapped_here_is_in_no_temporary_folder(pane: Pane) -> None:
    """With no folder on this machine, nothing of the root is.

    **Test steps:**

    * ask of the unmapped root's row, and of a mapped root's own
    * check neither is in transit
    """
    assert not row_in_transit(pane.model, pane.model.index(2, 0))
    assert not row_in_transit(pane.model, pane.model.index(0, 0))


def test_a_root_that_is_gone_or_has_no_file_is_not_renamed(pane: Pane, rename: MagicMock) -> None:
    """There is nothing to write the name to.

    **Test steps:**

    * ask for a root the catalog does not map, and for one with no file
    * check nothing was renamed
    """
    pane.roots = [replace(LIB, file=None), OTHER, AWAY]

    pane.folders.rename(UUID(int=9), "__STAGE")
    pane.folders.rename(LIB.root_id, "__STAGE")
    QCoreApplication.processEvents()

    rename.assert_not_called()


# endregion


# region the Roots panel over real folders


def root_file(row: int) -> dict[str, Any]:
    """A root's file as it is now.

    :param row: the root's row.
    :returns: the parsed file.
    """
    return json.loads((REHUCO_PATH.parent / f"{ROOT_IDS[row]}.rehuroot").read_text(encoding="utf-8"))


@mark.usefixtures("served", "saves")
def test_leaving_the_field_renames_the_folder_and_the_roots_file(
    qtbot: QtBot, dock: CatalogDocks, folders: Path, warning: MagicMock
) -> None:
    """The folder on disk and the name in the ``.rehuroot`` change together, and the next edit of the root is written
    over the file as the rename left it.

    **Test steps:**

    * make the first root's temporary folder, open the catalog, select the root and turn the edit mode on
    * once the field takes typing, type a name and end the edit
    * check the folder was renamed, the file names it, and the read-only row shows it
    * rename the root itself, and check the file holds both
    """
    (folders / "__TMP").mkdir()
    dock.catalog.open_rehuco(REHUCO_PATH)
    select_root(dock, 0)
    dock.roots.edit_root_action.setChecked(True)
    pane = dock.roots.findChild(RootsPreview)
    assert pane is not None
    edit = pane.root_temporary_folder_edit
    qtbot.waitUntil(edit.isEnabled, timeout=TIMEOUT)

    edit.setText("__STAGE")
    edit.editingFinished.emit()
    qtbot.waitUntil(lambda: dock.catalog.mapped_roots()[0].temporary_folder == "__STAGE", timeout=TIMEOUT)

    assert (folders / "__STAGE").is_dir()
    assert not (folders / "__TMP").exists()
    assert root_file(0)["temporary_folder"] == "__STAGE"
    assert pane.root_texts["temporary_folder"] == "__STAGE"
    dock.roots.root_name_edit.setText("Courses")
    dock.roots.root_name_edit.editingFinished.emit()
    assert (root_file(0)["label"], root_file(0)["temporary_folder"]) == ("Courses", "__STAGE")
    warning.assert_not_called()


@fixture(name="quick_looks")
def fixture_quick_looks(mocker: MockerFixture) -> None:
    """Looks made again at once; asked for before the docks, which read the interval as they are built.

    :param mocker: pytest-mock fixture.
    """
    mocker.patch.object(root_temporary_folders, "LOOK_INTERVAL_MS", 20)


@mark.usefixtures("quick_looks", "served", "saves")
def test_a_name_half_typed_is_never_taken_for_one_finished(
    qtbot: QtBot, mocker: MockerFixture, dock: CatalogDocks, folders: Path, warning: MagicMock
) -> None:
    """Graying a field takes the keyboard from it, which Qt reports as its edit finished: nobody pressed anything, so
    nothing is renamed. A look that fails leaves the name being typed alone, and grays the field once it is left.

    **Test steps:**

    * open the catalog, turn the edit mode on for the first root, and type part of a name
    * make every look fail, wait for some, and check the field is as it was left and nothing was renamed
    * gray the field under the keyboard, and check nothing was renamed, nor warned of
    * put the name in use back, and check the next look grays the field with its reason
    """
    look = mocker.patch(f"{MODULE}.temporary_folder_state", return_value=TemporaryFolderState.EMPTY)
    rename = mocker.patch(f"{MODULE}.rename_temporary_folder")
    del folders
    dock.catalog.open_rehuco(REHUCO_PATH)
    select_root(dock, 0)
    dock.roots.edit_root_action.setChecked(True)
    dock.roots.show()
    dock.roots.activateWindow()
    pane = dock.roots.findChild(RootsPreview)
    assert pane is not None
    edit = pane.root_temporary_folder_edit
    qtbot.waitUntil(edit.isEnabled, timeout=TIMEOUT)
    edit.setFocus()
    qtbot.waitUntil(edit.hasFocus, timeout=TIMEOUT)
    edit.selectAll()
    qtbot.keyClicks(edit, "st")

    look.side_effect = OSError("the share blinked")
    failed = look.call_count
    qtbot.waitUntil(lambda: look.call_count > failed + 3, timeout=TIMEOUT)
    assert edit.isEnabled() and edit.text() == "st"

    finished = mocker.Mock()
    edit.editingFinished.connect(finished)
    pane.set_temporary_folder_note(AWAY_REASON)
    finished.assert_called()
    qtbot.wait(50)
    rename.assert_not_called()
    warning.assert_not_called()

    edit.setText("__TMP")
    qtbot.waitUntil(lambda: edit.toolTip() == AWAY_REASON and not edit.isEnabled(), timeout=TIMEOUT)


@mark.usefixtures("served", "saves")
def test_a_file_written_elsewhere_in_the_app_is_taken_and_one_of_another_root_is_not(
    qtbot: QtBot, dock: CatalogDocks, folders: Path
) -> None:
    """A copy names its root's folder in the file itself: the open catalog takes that file and tells who shows the
    root; with no catalog open, or for a root it does not list, nothing is told.

    **Test steps:**

    * hand the catalog a file with nothing open, then open it and hand it a file of a root it does not list
    * check nothing was told
    * name the first root's folder in its file and hand it over; check the root has the name and the roots were told
    """
    del folders
    stranger = Mock(spec=RehurootFile)
    stranger.root_id = UUID(int=9)
    told: list[None] = []
    dock.catalog.roots_changed.connect(lambda: told.append(None))
    dock.catalog.adopt_root_file(stranger)
    dock.catalog.open_rehuco(REHUCO_PATH)
    told.clear()
    dock.catalog.adopt_root_file(stranger)
    assert not told

    file = RehurootFile.load(REHUCO_PATH.parent / f"{ROOT_IDS[0]}.rehuroot")
    file.temporary_folder = "__STAGE"
    dock.catalog.adopt_root_file(file)

    assert told
    assert dock.catalog.mapped_roots()[0].temporary_folder == "__STAGE"
    del qtbot


@mark.usefixtures("served", "saves")
def test_a_copy_in_transit_gets_no_rehu_and_no_checksum_verb(qtbot: QtBot, dock: CatalogDocks, folders: Path) -> None:
    """A row in the root's temporary folder is opened, shown and copied from, and nothing is made beside it or checked:
    the same rows beside the folder get both.

    **Test steps:**

    * put a record with a checksum file and a folder with none in the temporary folder, and the same beside it
    * compare the menu, the buttons and the double-click of each row
    """
    for place in (folders / "__TMP", folders / "alpha"):
        (place / "Foo").mkdir(parents=True)
        (place / "Bare").mkdir()
        (place / "Foo" / "info.rehu").write_text("{}", encoding="utf-8")
        (place / "Foo" / "info.checksum").write_text("{}", encoding="utf-8")
    dock.catalog.open_rehuco(REHUCO_PATH)
    roots = dock.roots
    pane = roots.findChild(RootsPreview)
    assert pane is not None
    checks = {
        roots.verify_record_action,
        roots.generate_record_action,
        roots.verify_checksums_action,
        roots.verify_old_checksums_action,
        roots.create_companion_action,
    }

    def offered(*names: str) -> set[QAction]:
        """The checking and creating verbs a row is offered, anywhere."""
        index = open_root_folder(qtbot, dock, *names)
        menu = roots.roots_context_actions(index)
        assert not menu[-1].isSeparator()
        assert roots.open_explorer_action in menu
        buttons = [button.defaultAction() for button in pane.buttons]
        bold = [action for action in checks if action.font().bold()]  # what a double-click runs
        return checks & {*without_separators(menu), *buttons, *bold}

    assert offered("alpha", "Bare") == {roots.create_companion_action}
    assert offered("alpha", "Foo") == {roots.verify_record_action}
    assert offered("alpha", "Foo", "info.checksum") == {
        roots.verify_checksums_action,
        roots.verify_old_checksums_action,
    }
    for names in ((), ("Bare",), ("Foo",), ("Foo", "info.rehu"), ("Foo", "info.checksum")):
        assert offered("__TMP", *names) == set()


# endregion
