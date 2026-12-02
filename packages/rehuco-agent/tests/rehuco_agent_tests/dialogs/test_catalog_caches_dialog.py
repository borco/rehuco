"""Tests for ``Tools`` > ``Manage Caches...`` (#731): the caches listed, the boxes clicked and the buttons pressed as a
user does, over real cache files under ``tmp_path``; what the removal asks is read off the question's call, which is
replaced because a modal box would stop the test."""

import os
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Final
from unittest.mock import Mock
from uuid import UUID

from PySide6.QtCore import QByteArray, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QLabel, QMessageBox, QPushButton, QTableView
from pytest import fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.asking_deleter import AskingDeleter
from rehuco_agent.dialogs import catalog_caches_dialog
from rehuco_agent.dialogs.catalog_caches_dialog import CatalogCachesDialog
from rehuco_agent.rehuco.catalog_caches import CatalogCaches
from rehuco_agent.rehuco.catalog_caches_table_model import CHECKABLE_COLUMNS, CacheColumn
from rehuco_agent.settings.deletion_settings import shared_deletion_settings
from rehuco_core import DEFAULT_DELETER, CatalogCache, NoTrashBinError, rehudb_path

from rehuco_agent_tests.mapped_roots import mapped_root
from rehuco_agent_tests.record_url_isolation import MemorySettings
from rehuco_agent_tests.rehuco.test_catalog_caches import (  # noqa: F401  # pylint: disable=unused-import
    Folders,
    OpenCatalog,
    fixture_folders,
    write_rehuco,
)

pytestmark = mark.usefixtures("real_path_stat")

REMOVE: Final = CHECKABLE_COLUMNS.index(CacheColumn.REMOVE)
VIEW_STATE: Final = CHECKABLE_COLUMNS.index(CacheColumn.VIEW_STATE)
STATUS: Final = CHECKABLE_COLUMNS.index(CacheColumn.STATUS)
QUESTION: Final = "rehuco_agent.dialogs.catalog_caches_dialog.QMessageBox.question"
WARNING: Final = "rehuco_agent.dialogs.catalog_caches_dialog.QMessageBox.warning"
NEWEST, MIDDLE, OLDEST = 1_700_000_300, 1_700_000_200, 1_700_000_100


@fixture(name="settings", autouse=True)
def fixture_settings(mocker: MockerFixture) -> MemorySettings:
    """Keep the dialog off the developer's saved geometry: its settings are in memory.

    :param mocker: pytest-mock fixture.
    :returns: the in-memory store.
    """
    memory = MemorySettings()
    mocker.patch.object(catalog_caches_dialog, "persistent_settings", return_value=memory)
    return memory


class Scene:
    """Three caches -- one in use, one whose catalog was deleted, one never recorded -- and a dialog over them.

    The caches are listed newest first: *in use*, *gone*, *unknown*.
    """

    def __init__(self, folders: Folders) -> None:
        self.folders = folders
        self.open_catalog = OpenCatalog()
        self.in_use = folders.add_cache(view_state=True)
        write_rehuco(folders.elsewhere / "library.rehuco", self.in_use)
        folders.remember(self.in_use, folders.elsewhere / "library.rehuco")
        self.gone = folders.add_cache(view_state=True, sidecars=True)
        folders.remember(self.gone, folders.elsewhere / "deleted.rehuco")
        self.unknown = folders.add_cache()
        for rehuco_id, stamp in ((self.in_use, NEWEST), (self.gone, MIDDLE), (self.unknown, OLDEST)):
            # every file of a cache, since its last use is the newest of them and the view state was just written
            for file in folders.caches.files_of(rehuco_id, view_state=True):
                if file.exists():
                    os.utime(file, (stamp, stamp))
        self.dialog = CatalogCachesDialog(self.open_catalog, caches=folders.caches)

    def row_of(self, rehuco_id: UUID) -> int:
        """The row a cache is listed in.

        :param rehuco_id: the cache's id.
        :returns: its row.
        """
        return next(row for row, cached in enumerate(self.dialog.model.rows()) if cached.entry.rehuco_id == rehuco_id)

    @property
    def table(self) -> QTableView:
        """The dialog's table."""
        table = self.dialog.findChild(QTableView, "caches_table_view")
        assert table is not None
        return table

    def button(self, name: str) -> QPushButton:
        """One of the dialog's buttons.

        :param name: its object name.
        :returns: the button.
        """
        button = self.dialog.findChild(QPushButton, name)
        assert button is not None
        return button

    @property
    def summary(self) -> str:
        """What the summary line says."""
        label = self.dialog.findChild(QLabel, "summary_label")
        assert label is not None
        return label.text()

    def press(self, name: str) -> None:
        """Click a button.

        :param name: its object name.
        """
        QTest.mouseClick(self.button(name), Qt.MouseButton.LeftButton)

    def click_box(self, rehuco_id: UUID, column: int) -> None:
        """Click a cache's box as a user does, on the check indicator of its cell.

        :param rehuco_id: the cache's id.
        :param column: the box's column.
        """
        rect = self.table.visualRect(self.table.model().index(self.row_of(rehuco_id), column))
        QTest.mouseClick(
            self.table.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(rect.left() + 10, rect.center().y())
        )

    def ticked(self) -> list[tuple[UUID, bool]]:
        """What is ticked for removal.

        :returns: each cache, with whether its view state goes too.
        """
        return [(entry.rehuco_id, view_state) for entry, view_state in self.dialog.model.checked()]


@fixture(name="scene")
def fixture_scene(folders: Folders, qtbot: QtBot) -> Iterator[Scene]:
    """The three caches and a dialog over them, shown and read.

    :param folders: the cache, state and catalog folders.
    :param qtbot: pytest-qt fixture.
    :returns: the scene.
    """
    scene = Scene(folders)
    qtbot.addWidget(scene.dialog)
    scene.dialog.show()
    qtbot.waitUntil(lambda: scene.dialog.model.rowCount() == 3)
    yield scene


@fixture(name="question")
def fixture_question(mocker: MockerFixture) -> Mock:
    """The question before a removal, answered Yes unless a test says otherwise.

    :param mocker: pytest-mock fixture.
    :returns: the stand-in for ``QMessageBox.question``.
    """
    return mocker.patch(QUESTION, return_value=QMessageBox.StandardButton.Yes)


@fixture(name="warning")
def fixture_warning(mocker: MockerFixture) -> Mock:
    """The notice of a removal that failed.

    :param mocker: pytest-mock fixture.
    :returns: the stand-in for ``QMessageBox.warning``.
    """
    return mocker.patch(WARNING)


@fixture(name="permanent_delete", autouse=True)
def fixture_permanent_delete(mocker: MockerFixture) -> None:
    """Make the deleter the one that unlinks, whatever the Recycle Bin setting: no test sends a file to a real bin.

    :param mocker: pytest-mock fixture.
    """
    mocker.patch.object(catalog_caches_dialog, "configured_deleter", return_value=DEFAULT_DELETER)


def names(folder: Path) -> set[str]:
    """The names of the files in a folder.

    :param folder: the folder.
    :returns: the names.
    """
    return {file.name for file in folder.iterdir()}


# region Listing


def test_the_caches_are_listed_with_their_boxes_and_what_became_of_their_catalogs(scene: Scene) -> None:
    """**Test steps:**

    * show the dialog over a cache in use, an orphan whose catalog is gone and one never recorded
    * verify the table has the two boxes ahead of the five columns, the caches newest first with their statuses
    * verify the summary counts them and the buttons that have something to do are enabled
    """
    model = scene.table.model()

    assert [model.headerData(column, Qt.Orientation.Horizontal) for column in range(model.columnCount())] == [
        column.value for column in CHECKABLE_COLUMNS
    ]
    assert [model.index(row, STATUS).data() for row in range(3)] == [
        "In use",
        "Orphan: file gone",
        "Orphan: not recorded",
    ]
    assert scene.summary.startswith("3 caches, ") and "2 orphans, " in scene.summary
    assert scene.button("refresh_button").isEnabled() and scene.button("select_orphans_button").isEnabled()
    assert not scene.button("remove_button").isEnabled()


def test_the_dialog_says_it_is_reading_and_holds_its_buttons_until_the_caches_are_read(
    folders: Folders, qtbot: QtBot, mocker: MockerFixture
) -> None:
    """**Test steps:**

    * hold the read, and show the dialog
    * verify the summary says the caches are being read, and Refresh, Select Orphans and Remove are all off
    * let the read finish and verify the summary counts the caches and Refresh is on
    """
    folders.add_cache()
    release = threading.Event()
    caches = mocker.create_autospec(CatalogCaches, instance=True)
    real = folders.caches
    caches.read.side_effect = lambda open_id: release.wait(5) and real.read(open_id)
    dialog = CatalogCachesDialog(lambda: None, caches=caches)
    qtbot.addWidget(dialog)

    dialog.show()
    qtbot.waitUntil(lambda: caches.read.call_count == 1)
    buttons = {
        name: dialog.findChild(QPushButton, name)
        for name in ("refresh_button", "select_orphans_button", "remove_button")
    }
    summary = dialog.findChild(QLabel, "summary_label")

    assert summary is not None and summary.text() == "Reading the caches…"
    assert not any(button.isEnabled() for button in buttons.values() if button is not None)

    release.set()
    qtbot.waitUntil(lambda: summary.text().startswith("1 cache"))
    assert buttons["refresh_button"] is not None and buttons["refresh_button"].isEnabled()


def test_refresh_reads_the_caches_again(scene: Scene, qtbot: QtBot) -> None:
    """**Test steps:**

    * add a cache behind the dialog's back and press Refresh
    * verify the new cache is listed
    """
    scene.folders.add_cache()

    scene.press("refresh_button")

    qtbot.waitUntil(lambda: scene.dialog.model.rowCount() == 4)


def test_a_cache_that_cannot_be_read_says_so_and_leaves_only_refresh(qtbot: QtBot, mocker: MockerFixture) -> None:
    """**Test steps:**

    * make the read raise, and show the dialog
    * verify the summary says why, Refresh is on, and Select Orphans and Remove are off
    """
    caches = mocker.create_autospec(CatalogCaches, instance=True)
    caches.read.side_effect = PermissionError("denied")
    dialog = CatalogCachesDialog(lambda: None, caches=caches)
    qtbot.addWidget(dialog)
    summary = dialog.findChild(QLabel, "summary_label")
    assert summary is not None

    dialog.show()
    qtbot.waitUntil(lambda: summary.text().startswith("The caches could not be read"))

    assert summary.text() == "The caches could not be read: PermissionError: denied"
    assert dialog.findChild(QPushButton, "refresh_button").isEnabled()  # type: ignore[union-attr]
    assert not dialog.findChild(QPushButton, "select_orphans_button").isEnabled()  # type: ignore[union-attr]
    assert not dialog.findChild(QPushButton, "remove_button").isEnabled()  # type: ignore[union-attr]


def test_the_open_catalogs_row_reads_open_and_cannot_be_ticked(folders: Folders, qtbot: QtBot) -> None:
    """**Test steps:**

    * open the catalog of the cache in use, and show the dialog
    * verify its row reads *Open*, and clicking where its box would be ticks nothing
    """
    scene = Scene(folders)
    scene.open_catalog.rehuco_id = scene.in_use
    qtbot.addWidget(scene.dialog)
    scene.dialog.show()
    qtbot.waitUntil(lambda: scene.dialog.model.rowCount() == 3)

    scene.click_box(scene.in_use, REMOVE)

    assert scene.table.model().index(scene.row_of(scene.in_use), STATUS).data() == "Open"
    assert scene.ticked() == []


# endregion

# region Ticking


def test_select_orphans_ticks_the_orphans_and_their_view_states_and_leaves_the_rest(scene: Scene) -> None:
    """**Test steps:**

    * press Select Orphans
    * verify the two orphans are ticked, the orphan that has a view state with it, and the cache in use is not
    * verify Remove Checked is enabled
    """
    scene.press("select_orphans_button")

    assert scene.ticked() == [(scene.gone, True), (scene.unknown, False)]
    assert scene.button("remove_button").isEnabled()


def test_clicking_the_boxes_ticks_a_cache_and_then_its_view_state(scene: Scene) -> None:
    """The view state box is the cache's neighbor, enabled once the cache is ticked, so ticking both is two clicks.

    **Test steps:**

    * click the cache in use's view state box, which is not enabled yet
    * click its remove box, then its view state box
    * verify the first click did nothing, and the cache is then ticked with its view state
    * click the remove box again and verify nothing is ticked and Remove Checked is off
    """
    scene.click_box(scene.in_use, VIEW_STATE)
    assert scene.ticked() == []

    scene.click_box(scene.in_use, REMOVE)
    assert scene.ticked() == [(scene.in_use, False)]
    scene.click_box(scene.in_use, VIEW_STATE)
    assert scene.ticked() == [(scene.in_use, True)]

    scene.click_box(scene.in_use, REMOVE)
    assert scene.ticked() == []
    assert not scene.button("remove_button").isEnabled()


# endregion

# region Removing


def test_remove_asks_what_goes_and_where_and_defaults_to_no(scene: Scene, question: Mock) -> None:
    """**Test steps:**

    * tick the orphans, with their view states, and press Remove Checked with the Recycle Bin on
    * verify one question was asked, naming the two caches and the one view state, the Recycle Bin and what a view
      state loses, and that its default answer is No
    """
    shared_deletion_settings().use_recycle_bin = True
    scene.press("select_orphans_button")

    scene.press("remove_button")

    question.assert_called_once()
    parent, title, text, buttons, default = question.call_args.args
    assert (parent, title, default) == (scene.dialog, "Remove Caches", QMessageBox.StandardButton.No)
    assert buttons == QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
    assert text.startswith("Remove 2 caches (") and " and 1 view state?" in text
    assert "The files go to the Recycle Bin." in text
    assert "loses the catalog's browsers and their layout" in text


def test_remove_says_when_the_files_are_deleted_permanently(scene: Scene, question: Mock) -> None:
    """**Test steps:**

    * tick one orphan with no view state, turn the Recycle Bin off and press Remove Checked
    * verify the question says the files are deleted permanently and cannot be got back, and says nothing of a view
      state
    """
    shared_deletion_settings().use_recycle_bin = False
    scene.click_box(scene.unknown, REMOVE)

    scene.press("remove_button")

    text = str(question.call_args.args[2])
    assert text.startswith("Remove 1 cache (") and "view state" not in text
    assert "deleted permanently. This cannot be undone." in text


def test_remove_warns_of_a_cache_holding_rows_of_a_root_that_is_away(
    folders: Folders, qtbot: QtBot, question: Mock
) -> None:
    """**Test steps:**

    * make a cache holding a root marked unreachable, and tick it
    * press Remove Checked
    * verify the question says those rows come back only when the root is reachable again
    """
    rehuco_id = UUID(int=7)
    root = mapped_root(folders.cache / "away", "away")
    with CatalogCache.open(rehudb_path(folders.cache, rehuco_id)) as cache:
        cache.reconcile_roots([root])
        cache.mark_root_unreachable(root.root_id)
    scene = Scene(folders)
    qtbot.addWidget(scene.dialog)
    scene.dialog.show()
    qtbot.waitUntil(lambda: scene.dialog.model.rowCount() == 4)
    scene.click_box(rehuco_id, REMOVE)

    scene.press("remove_button")

    assert "rows of a root that is not reachable now" in question.call_args.args[2]


def test_answering_no_removes_nothing(scene: Scene, question: Mock, qtbot: QtBot) -> None:
    """**Test steps:**

    * tick the orphans, press Remove Checked and answer No
    * verify every file is still there and the dialog did not announce a removal
    """
    question.return_value = QMessageBox.StandardButton.No
    before = (names(scene.folders.cache), names(scene.folders.state))
    scene.press("select_orphans_button")

    with qtbot.assertNotEmitted(scene.dialog.caches_removed):
        scene.press("remove_button")

    assert (names(scene.folders.cache), names(scene.folders.state)) == before


def test_answering_yes_removes_the_ticked_caches_with_their_files_and_reads_again(
    scene: Scene, question: Mock, qtbot: QtBot
) -> None:
    """**Test steps:**

    * tick the two orphans, the one with a view state to go with it, and press Remove Checked, answering Yes
    * verify the dialog announced a removal, and the orphans' databases, sidecars and view state are gone
    * verify the cache in use and its view state are untouched, and the table lists it alone
    """
    del question
    scene.press("select_orphans_button")

    with qtbot.waitSignal(scene.dialog.caches_removed):
        scene.press("remove_button")

    qtbot.waitUntil(lambda: scene.dialog.model.rowCount() == 1)
    assert names(scene.folders.cache) == {rehudb_path(scene.folders.cache, scene.in_use).name}
    assert names(scene.folders.state) == {f"{scene.in_use}.json"}
    assert scene.dialog.model.rows()[0].entry.rehuco_id == scene.in_use
    assert scene.summary.startswith("1 cache, ")


def test_a_view_state_is_kept_unless_its_box_is_ticked(scene: Scene, question: Mock, qtbot: QtBot) -> None:
    """**Test steps:**

    * tick the orphan that has a view state, and untick the view state
    * press Remove Checked, answering Yes
    * verify the cache is gone and its view state file is still there
    """
    del question
    scene.click_box(scene.gone, REMOVE)
    scene.click_box(scene.gone, VIEW_STATE)
    assert scene.ticked() == [(scene.gone, False)]

    with qtbot.waitSignal(scene.dialog.caches_removed):
        scene.press("remove_button")

    assert rehudb_path(scene.folders.cache, scene.gone).name not in names(scene.folders.cache)
    assert f"{scene.gone}.json" in names(scene.folders.state)


def test_a_cache_in_use_can_be_removed_with_its_view_state(scene: Scene, question: Mock, qtbot: QtBot) -> None:
    """**Test steps:**

    * tick the cache in use and its view state, and press Remove Checked, answering Yes
    * verify its database and its view state are gone and the orphans are left
    """
    del question
    scene.click_box(scene.in_use, REMOVE)
    scene.click_box(scene.in_use, VIEW_STATE)

    with qtbot.waitSignal(scene.dialog.caches_removed):
        scene.press("remove_button")

    assert rehudb_path(scene.folders.cache, scene.in_use).name not in names(scene.folders.cache)
    assert f"{scene.in_use}.json" not in names(scene.folders.state)
    assert rehudb_path(scene.folders.cache, scene.gone).name in names(scene.folders.cache)


def test_the_deleter_is_the_apps_with_no_box_and_lists_what_it_deletes(
    scene: Scene, question: Mock, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """The caches have no *without asking* box, so an unreachable Recycle Bin always asks, naming every file.

    **Test steps:**

    * tick the orphan with sidecars and a view state, and press Remove Checked, answering Yes
    * verify the deleter was made over the app's own, for no kind, over the dialog and with the files that exist
    """
    del question
    asking = mocker.patch.object(catalog_caches_dialog, "AskingDeleter", wraps=AskingDeleter)
    scene.click_box(scene.gone, REMOVE)

    with qtbot.waitSignal(scene.dialog.caches_removed):
        scene.press("remove_button")

    asking.assert_called_once()
    assert asking.call_args.args == (DEFAULT_DELETER, None, scene.dialog)
    database = rehudb_path(scene.folders.cache, scene.gone)
    assert {file.name for file in asking.call_args.kwargs["files"]} == {
        database.name,
        f"{database.name}-wal",
        f"{database.name}-shm",
        f"{scene.gone}.json",
    }


def test_a_cache_that_cannot_be_removed_is_reported_and_the_others_still_go(
    scene: Scene, question: Mock, warning: Mock, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """**Test steps:**

    * tick both orphans, and have the deleter refuse the first one's database as a file in use
    * press Remove Checked
    * verify the other orphan was removed, a notice names the one that was not and why, the removal was announced, and
      the cache that was not removed is listed after the read
    """
    del question
    stuck = rehudb_path(scene.folders.cache, scene.gone)

    def delete(path: Path) -> None:
        if path == stuck:
            raise PermissionError("in use by another process")
        path.unlink()

    deleter = Mock()
    deleter.delete.side_effect = delete
    mocker.patch.object(catalog_caches_dialog, "configured_deleter", return_value=deleter)
    scene.press("select_orphans_button")

    with qtbot.waitSignal(scene.dialog.caches_removed):
        scene.press("remove_button")

    warning.assert_called_once()
    assert warning.call_args.args[:2] == (scene.dialog, "Could Not Remove")
    assert warning.call_args.args[2] == "deleted: in use by another process"
    assert rehudb_path(scene.folders.cache, scene.unknown).name not in names(scene.folders.cache)
    qtbot.waitUntil(lambda: scene.dialog.model.rowCount() == 2)
    assert {row.entry.rehuco_id for row in scene.dialog.model.rows()} == {scene.in_use, scene.gone}


def test_a_removal_that_removed_nothing_announces_nothing(
    scene: Scene, question: Mock, warning: Mock, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """**Test steps:**

    * tick one orphan, and have the deleter refuse every file
    * press Remove Checked
    * verify a notice was shown and no removal was announced
    """
    del question
    deleter = Mock()
    deleter.delete.side_effect = PermissionError("locked")
    mocker.patch.object(catalog_caches_dialog, "configured_deleter", return_value=deleter)
    scene.click_box(scene.unknown, REMOVE)

    with qtbot.assertNotEmitted(scene.dialog.caches_removed):
        scene.press("remove_button")

    warning.assert_called_once()


def test_a_catalog_opened_after_its_cache_was_ticked_is_not_removed(
    scene: Scene, question: Mock, warning: Mock, qtbot: QtBot
) -> None:
    """The cache's refusal of the open catalog's cache is what holds when the dialog's own table has not heard yet.

    **Test steps:**

    * tick the cache in use, then open its catalog behind the dialog's table
    * press Remove Checked, answering Yes
    * verify a notice says the cache of the open catalog is not removed, and its files are all there
    """
    del question
    scene.click_box(scene.in_use, REMOVE)
    scene.open_catalog.rehuco_id = scene.in_use
    before = names(scene.folders.cache)

    with qtbot.assertNotEmitted(scene.dialog.caches_removed):
        scene.press("remove_button")

    assert "open catalog" in warning.call_args.args[2]
    assert names(scene.folders.cache) == before


# endregion

# region Closing


def test_close_closes_the_dialog_and_remembers_its_geometry(scene: Scene, settings: MemorySettings) -> None:
    """**Test steps:**

    * resize the dialog and press Close
    * verify it was accepted and its geometry was saved
    * build another dialog and verify it comes back at the saved geometry
    """
    scene.dialog.resize(777, 333)

    scene.press("close_button")

    assert scene.dialog.result() == QDialog.DialogCode.Accepted
    saved = settings.value("catalog_caches_dialog/geometry")
    assert isinstance(saved, QByteArray) and not saved.isEmpty()

    again = CatalogCachesDialog(lambda: None, caches=scene.folders.caches)
    try:
        assert (again.width(), again.height()) == (777, 333)
    finally:
        again.deleteLater()


def test_listing_the_caches_changes_no_file(scene: Scene, qtbot: QtBot) -> None:
    """Listing is not removing: opening the dialog and pressing Refresh changes no file.

    **Test steps:**

    * note every file, press Refresh and wait for the read to start and to finish
    * verify the files are the same
    """
    before = (names(scene.folders.cache), names(scene.folders.state))

    scene.press("refresh_button")
    qtbot.waitUntil(lambda: scene.summary == "Reading the caches…")
    qtbot.waitUntil(lambda: scene.summary.startswith("3 caches"))

    assert (names(scene.folders.cache), names(scene.folders.state)) == before


class NoBinDeleter:  # pylint: disable=too-few-public-methods  # a deleter, as the real ones are
    """A deleter whose Recycle Bin takes nothing."""

    def delete(self, path: Path) -> None:
        """Refuse ``path``.

        :param path: the file.
        :raises NoTrashBinError: always.
        """
        raise NoTrashBinError(f"No Recycle Bin is available for {path.parent}")


def test_no_to_deleting_permanently_what_the_bin_cannot_take_removes_nothing_and_reports_nothing(
    scene: Scene, question: Mock, warning: Mock, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """A No to the second question is the owner's answer, not a failure: no notice, no error in the log's terms, and
    the question is put once for the whole removal.

    **Test steps:**

    * tick both orphans, over a Recycle Bin that takes nothing, and answer the second question No
    * press Remove Checked
    * verify the second question was asked once, no notice was shown, no removal announced and every file is there
    """
    del question
    mocker.patch.object(catalog_caches_dialog, "configured_deleter", return_value=NoBinDeleter())
    second = mocker.patch("rehuco_agent.asking_deleter.ask_permanent_delete", return_value=False)
    before = (names(scene.folders.cache), names(scene.folders.state))
    scene.press("select_orphans_button")

    with qtbot.assertNotEmitted(scene.dialog.caches_removed):
        scene.press("remove_button")

    second.assert_called_once()
    warning.assert_not_called()
    assert (names(scene.folders.cache), names(scene.folders.state)) == before


def test_yes_to_deleting_permanently_what_the_bin_cannot_take_removes_the_ticked_caches(
    scene: Scene, question: Mock, warning: Mock, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """**Test steps:**

    * tick both orphans, over a Recycle Bin that takes nothing, and answer the second question Yes
    * press Remove Checked
    * verify the second question was asked once, with no kind, and both orphans are gone with no notice
    """
    del question
    mocker.patch.object(catalog_caches_dialog, "configured_deleter", return_value=NoBinDeleter())
    second = mocker.patch("rehuco_agent.asking_deleter.ask_permanent_delete", return_value=True)
    scene.press("select_orphans_button")

    with qtbot.waitSignal(scene.dialog.caches_removed):
        scene.press("remove_button")

    second.assert_called_once()
    assert second.call_args.args[1] is None
    warning.assert_not_called()
    assert names(scene.folders.cache) == {rehudb_path(scene.folders.cache, scene.in_use).name}
