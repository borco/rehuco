"""Tests for the open documents following the open catalog and the current user (#798), over whole windows.

Each test keeps its settings in a folder of its own, so a restart is a second window; the catalogs and records are
real files under ``tmp_path``, their drive a local one unless a test says otherwise. What a switch does to each of its
collaborators is ``test_document_sessions.py``'s.
"""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final

from borco_core import Presence
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox
from pytest import fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.main_window import MainWindow
from rehuco_agent.settings.document_session_settings import SESSION_VERSION, SessionKey, shared_session_path
from rehuco_agent.settings.identity_settings import shared_identity_settings
from rehuco_agent.settings.persistent_settings import persistent_settings, set_settings_dir
from rehuco_agent.settings.rehuco_settings import RehucoSettings
from rehuco_agent.settings.session_restore_settings import SessionRestoreSettings
from rehuco_agent.settings.ui.identity_page import IdentityPage
from rehuco_core import RehucoFile

from rehuco_agent_tests.conftest import MemoryStateFiles
from rehuco_agent_tests.test_main_window import (
    UNSAVED_CHANGES_DIALOG,
    answer,
    documents_dock_of,
    treat_as_remote,
    write_record,
)

pytestmark = mark.usefixtures("stub_settings_pages", "stub_sub_docks", "real_path_stat")
"""Every window here is built over stub settings pages, and every document it opens over stub sub-docks (#545)."""

FIRST_USER: Final = "ana"
SECOND_USER: Final = "bob"


class Desk:
    """Two catalogs and a few records on disk, and the windows opened over them one after another.

    :param mocker: pytest-mock fixture.
    :param qtbot: pytest-qt fixture.
    :param folder: where everything is.
    """

    def __init__(self, mocker: MockerFixture, qtbot: QtBot, folder: Path) -> None:
        self.__qtbot: Final = qtbot
        self.folder: Final = folder
        self.home: Final = self.catalog("home")
        self.work: Final = self.catalog("work")
        mocker.patch.object(QApplication, "quit")
        self.errors: Final = mocker.patch.object(QMessageBox, "critical")
        self.window = self.start()

    def catalog(self, name: str) -> Path:
        """Make a catalog with no roots.

        :param name: the file's stem.
        :returns: its path.
        """
        path = self.folder / f"{name}.rehuco"
        RehucoFile.new().save(path)
        return path

    def record(self, name: str) -> Path:
        """Make a record.

        :param name: the file's stem.
        :returns: its path.
        """
        return write_record(self.folder / f"{name}.rehu")

    def start(self) -> MainWindow:
        """Open a window, as starting the app does.

        :returns: the window, which :attr:`window` is from now on.
        """
        self.window = MainWindow()
        self.__qtbot.addWidget(self.window)
        return self.window

    def quit(self) -> None:
        """Close the window, as quitting does."""
        event = QCloseEvent()
        self.window.closeEvent(event)
        assert event.isAccepted()

    def restart(self) -> None:
        """Quit, and start again."""
        self.quit()
        self.start()

    def open(self, *names: str) -> None:
        """Open records, made when they are not there.

        :param names: their files' stems.
        """
        for name in names:
            path = self.folder / f"{name}.rehu"
            self.window.open_file(path if path.exists() else self.record(name))

    @property
    def documents(self) -> list[str]:
        """The stems of the open documents, sorted."""
        widgets = documents_dock_of(self.window).open_document_widgets()
        return sorted(widget.model.path.stem for widget in widgets if widget.model.path is not None)

    def edit(self, name: str) -> Any:
        """Leave an open document with an unsaved title.

        :param name: its file's stem.
        :returns: its model.
        """
        models = documents_dock_of(self.window).open_document_models()
        model = next(model for model in models if model.path is not None and model.path.stem == name)
        model.title = f"{name} edited"
        assert model.dirty
        return model

    def change_user(self, name: str) -> str:
        """Apply another current user on the Identity page.

        :param name: the name typed.
        :returns: the name the page shows afterward.
        """
        confirm = self.window._MainWindow__confirm_user_change  # type: ignore[attr-defined]  # pylint: disable=protected-access
        page = IdentityPage(confirm)
        self.__qtbot.addWidget(page)
        edit = page._IdentityPage__ui.current_username_edit  # type: ignore[attr-defined]  # pylint: disable=protected-access
        edit.setText(name)
        page.save_changes()
        return edit.text()


@fixture(name="desk")
def fixture_desk(mocker: MockerFixture, qtbot: QtBot, tmp_path: Path) -> Desk:
    """A window with no catalog and no document open, its settings in a folder of the test's own.

    :param mocker: pytest-mock fixture.
    :param qtbot: pytest-qt fixture.
    :param tmp_path: the test's folder.
    :returns: the desk.
    """
    set_settings_dir(tmp_path / "settings")
    shared_identity_settings().current_username = FIRST_USER
    return Desk(mocker, qtbot, tmp_path)


def answer_question(mocker: MockerFixture, *, accept: bool, save: bool = False) -> Any:
    """Answer the question about unsaved documents.

    :param mocker: pytest-mock fixture.
    :param accept: whether to go on.
    :param save: whether every document is checked, to be saved.
    :returns: the stand-in for the dialog's class; its ``call_count`` is how often it was asked.
    """

    def build(models: list[Any], _parent: object) -> Any:
        """A dialog answered already."""
        dialog = mocker.Mock()
        dialog.exec.return_value = QDialog.DialogCode.Accepted if accept else QDialog.DialogCode.Rejected
        dialog.selected_models.return_value = models if save else []
        return dialog

    return mocker.patch(UNSAVED_CHANGES_DIALOG, side_effect=build)


def keep_unsaved_changes() -> None:
    """Have unsaved edits kept rather than asked about, from now on."""
    settings = SessionRestoreSettings()
    settings.load(persistent_settings())
    settings.keep_unsaved_changes = True
    settings.save(persistent_settings())


# region another catalog


def test_each_catalog_opens_its_own_documents(desk: Desk) -> None:
    """**Test steps:**

    * open a catalog and two documents, then another catalog, and verify none is open
    * open a document there and the first catalog again, and verify its two are open and no other
    * restart, and verify they still are; open the second catalog, and verify its one is
    """
    assert desk.window.open_rehuco_path(desk.home)
    desk.open("a", "b")

    assert desk.window.open_rehuco_path(desk.work)
    assert not desk.documents
    desk.open("c")

    assert desk.window.open_rehuco_path(desk.home)
    assert desk.documents == ["a", "b"]

    desk.restart()
    assert desk.documents == ["a", "b"]
    assert desk.window.open_rehuco_path(desk.work)
    assert desk.documents == ["c"]


def test_the_document_in_front_and_the_recents_come_back_with_their_catalog(desk: Desk) -> None:
    """**Test steps:**

    * open a catalog and three documents, the first in front, switch away and back
    * verify the first is in front again
    """
    assert desk.window.open_rehuco_path(desk.home)
    desk.open("a", "b", "c", "a")
    dock = documents_dock_of(desk.window)
    assert dock.focused_document_path() == desk.folder / "a.rehu"

    assert desk.window.open_rehuco_path(desk.work)
    assert dock.focused_document_path() is None
    assert desk.window.open_rehuco_path(desk.home)

    assert dock.focused_document_path() == desk.folder / "a.rehu"


def test_a_catalog_picked_from_the_recent_ones_opens_its_documents(desk: Desk, mocker: MockerFixture) -> None:
    """**Test steps:**

    * open a catalog and a document, then another catalog and a document, one edited
    * pick the first from *Open Recent*, canceling, and verify nothing changed and no error was shown
    * pick it again, discarding, and verify its document is open
    """
    assert desk.window.open_rehuco_path(desk.home)
    desk.open("a")
    assert desk.window.open_rehuco_path(desk.work)
    desk.open("b")
    desk.edit("b")
    menu = desk.window._MainWindow__ui.open_recent_rehucos_menu  # type: ignore[attr-defined]  # pylint: disable=protected-access

    def pick() -> None:
        """Pick the first catalog from the menu, made anew as it opens."""
        menu.aboutToShow.emit()
        next(action for action in menu.actions() if desk.home.name in action.text()).trigger()

    answer_question(mocker, accept=False)
    pick()
    assert desk.documents == ["b"]
    desk.errors.assert_not_called()

    answer_question(mocker, accept=True)
    pick()
    assert desk.documents == ["a"]


def test_the_same_catalog_opened_again_changes_nothing(desk: Desk, mocker: MockerFixture) -> None:
    """**Test steps:**

    * open a catalog and a document, edit it, and open the catalog again
    * verify nothing was asked, and the very same document is open with its edit
    """
    asked = answer_question(mocker, accept=True)
    assert desk.window.open_rehuco_path(desk.home)
    desk.open("a")
    model = desk.edit("a")

    assert desk.window.open_rehuco_path(desk.home)

    asked.assert_not_called()
    assert documents_dock_of(desk.window).open_document_models() == [model]
    assert model.dirty
    model.revert()


def test_a_catalog_that_does_not_open_closes_nothing(desk: Desk, mocker: MockerFixture) -> None:
    """**Test steps:**

    * open a catalog and a document, edit it, and open a file that is no catalog
    * verify nothing was asked, the document is still open, and the error was shown
    """
    asked = answer_question(mocker, accept=True)
    assert desk.window.open_rehuco_path(desk.home)
    desk.open("a")
    model = desk.edit("a")
    broken = desk.folder / "broken.rehuco"
    broken.write_text("not a catalog", encoding="utf-8")

    desk.window.open_path(broken)

    asked.assert_not_called()
    assert desk.documents == ["a"]
    desk.errors.assert_called_once()
    model.revert()


@mark.parametrize("save", [True, False], ids=["saved", "discarded"])
def test_unsaved_documents_are_asked_about_before_another_catalog_opens(
    desk: Desk, mocker: MockerFixture, save: bool
) -> None:
    """**Test steps:**

    * open a catalog and a document, edit it, and open another catalog, saving it or not
    * verify it was asked about once, the other catalog is open and the document is not
    * open the first catalog again, and verify the document is back with the edit only when it was saved
    """
    asked = answer_question(mocker, accept=True, save=save)
    assert desk.window.open_rehuco_path(desk.home)
    desk.open("a")
    desk.edit("a")

    assert desk.window.open_rehuco_path(desk.work)

    asked.assert_called_once()
    assert not desk.documents
    assert desk.window.open_rehuco_path(desk.home)
    (model,) = documents_dock_of(desk.window).open_document_models()
    assert not model.dirty
    assert (model.title == "a edited") is save


def open_by_path(desk: Desk, mocker: MockerFixture) -> Path:
    """Open the second catalog as a double click on its file does.

    :param desk: the desk.
    :param mocker: unused.
    :returns: the catalog.
    """
    del mocker
    desk.window.open_path(desk.work)
    return desk.work


def open_by_menu(desk: Desk, mocker: MockerFixture) -> Path:
    """Open the second catalog with *Open...*.

    :param desk: the desk.
    :param mocker: pytest-mock fixture.
    :returns: the catalog.
    """
    mocker.patch.object(QFileDialog, "getOpenFileName", return_value=(str(desk.work), ""))
    desk.window._MainWindow__ui.open_rehuco_action.trigger()  # type: ignore[attr-defined]  # pylint: disable=protected-access
    return desk.work


def create_by_menu(desk: Desk, mocker: MockerFixture) -> Path:
    """Create a catalog with *New...*.

    :param desk: the desk.
    :param mocker: pytest-mock fixture.
    :returns: the catalog.
    """
    path = desk.folder / "new.rehuco"
    mocker.patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), ""))
    desk.window._MainWindow__ui.new_rehuco_action.trigger()  # type: ignore[attr-defined]  # pylint: disable=protected-access
    return path


@mark.parametrize("route", [open_by_path, open_by_menu, create_by_menu])
def test_canceling_leaves_the_catalog_and_every_document_as_they_were(
    desk: Desk, mocker: MockerFixture, route: Callable[[Desk, MockerFixture], Path]
) -> None:
    """Cancel is no failure: no error is shown, and a new catalog's file is not even written. Asked for again and
    accepted, the catalog opens.

    **Test steps:**

    * open a catalog and two documents, edit one, and ask for another catalog by each route, canceling
    * verify the catalog and both documents are open, the edit is there, no error was shown, and a new file was not
      written
    * ask again and accept, and verify the other catalog is open, with no document
    """
    assert desk.window.open_rehuco_path(desk.home)
    desk.open("a", "b")
    model = desk.edit("a")
    catalog = desk.window._MainWindow__root_catalog  # type: ignore[attr-defined]  # pylint: disable=protected-access
    asked = answer_question(mocker, accept=False)

    path = route(desk, mocker)

    asked.assert_called_once()
    assert catalog.rehuco_path == desk.home
    assert desk.documents == ["a", "b"]
    assert model.dirty
    desk.errors.assert_not_called()
    assert path.exists() is (route is not create_by_menu)

    answer_question(mocker, accept=True)
    route(desk, mocker)
    assert catalog.rehuco_path == path
    assert not desk.documents


def test_edits_kept_come_back_with_their_catalog(desk: Desk, mocker: MockerFixture) -> None:
    """**Test steps:**

    * have unsaved edits kept, open a catalog and a document, edit it, and open another catalog
    * verify nothing was asked and no document is open
    * quit from there and start again, and verify none is open still
    * open the first catalog, and verify the document is back with its edit, unsaved
    """
    asked = answer_question(mocker, accept=True)
    keep_unsaved_changes()
    assert desk.window.open_rehuco_path(desk.home)
    desk.open("a")
    desk.edit("a")

    assert desk.window.open_rehuco_path(desk.work)
    assert not desk.documents
    desk.restart()
    assert not desk.documents

    assert desk.window.open_rehuco_path(desk.home)
    (model,) = documents_dock_of(desk.window).open_document_models()
    assert model.dirty
    assert model.title == "a edited"
    asked.assert_not_called()
    model.revert()


def test_a_copy_of_the_open_catalog_starts_with_its_open_documents(desk: Desk, mocker: MockerFixture) -> None:
    """**Test steps:**

    * open a catalog and a document, and open a copy of the catalog's file, giving it an id of its own
    * verify the document is open there; open another, and the original again
    * verify the original has the first document alone, and the copy, opened again, both
    """
    assert desk.window.open_rehuco_path(desk.home)
    desk.open("a")
    copy = desk.folder / "copy.rehuco"
    copy.write_text(desk.home.read_text(encoding="utf-8"), encoding="utf-8")
    ask = mocker.patch.object(desk.window, "ask_split_catalog_copy", return_value=True)

    assert desk.window.open_rehuco_path(copy)
    ask.assert_called_once_with(copy, desk.home)
    assert desk.documents == ["a"]
    desk.open("b")

    assert desk.window.open_rehuco_path(desk.home)
    assert desk.documents == ["a"]
    assert desk.window.open_rehuco_path(copy)
    assert desk.documents == ["a", "b"]


# endregion

# region no catalog open


def test_documents_opened_with_no_catalog_join_the_one_opened(desk: Desk, state_files: MemoryStateFiles) -> None:
    """They stay open beside the catalog's own, and are its own from then on; what they were remembered by with no
    catalog is emptied only once they are saved with it.

    **Test steps:**

    * open a catalog and a document, and restart with no catalog, as the Session page allows
    * open a document, and the catalog; verify both are open, the one opened by hand still in front, and that the file
      of the documents with no catalog still names it
    * restart, and verify both are open and that file names none
    """
    assert desk.window.open_rehuco_path(desk.home)
    desk.open("a")
    restore = SessionRestoreSettings(restore_root_catalog=False)
    restore.save(persistent_settings())
    desk.restart()
    assert not desk.documents
    desk.open("b")
    desk.restart()
    assert desk.documents == ["b"]
    loose = SessionKey(None, FIRST_USER).path

    assert desk.window.open_rehuco_path(desk.home)

    assert desk.documents == ["a", "b"]
    assert documents_dock_of(desk.window).focused_document_path() == desk.folder / "b.rehu"
    assert "b.rehu" in state_files.files[loose]

    SessionRestoreSettings().save(persistent_settings())
    desk.restart()
    assert desk.documents == ["a", "b"]
    assert not json.loads(state_files.files[loose])["items"]


def test_a_catalog_found_gone_at_start_leaves_its_documents_open(desk: Desk) -> None:
    """**Test steps:**

    * open a catalog and a document, quit, delete the catalog and start again
    * verify the document is open; open another catalog, and verify it still is
    """
    assert desk.window.open_rehuco_path(desk.home)
    desk.open("a")
    desk.quit()
    desk.home.unlink()

    desk.start()
    assert desk.documents == ["a"]
    assert desk.window.open_rehuco_path(desk.work)

    assert desk.documents == ["a"]


def test_a_catalog_unreadable_at_start_leaves_its_documents_open(desk: Desk) -> None:
    """**Test steps:**

    * open a catalog and a document, quit, damage the catalog's file and start again
    * verify the document is open; open another catalog, and verify it still is
    """
    assert desk.window.open_rehuco_path(desk.home)
    desk.open("a")
    desk.quit()
    desk.home.write_text("not a catalog", encoding="utf-8")

    desk.start()
    assert desk.documents == ["a"]
    assert desk.window.open_rehuco_path(desk.work)

    assert desk.documents == ["a"]


def test_a_catalog_on_a_share_has_its_documents_open_before_it_answers(desk: Desk, mocker: MockerFixture) -> None:
    """**Test steps:**

    * open a catalog and a document, quit, and start again with the catalog on a share
    * verify the document is open; have the share answer, and verify the document is the same one
    * open the other catalog, and verify it closed
    """
    assert desk.window.open_rehuco_path(desk.home)
    desk.open("a")
    desk.quit()
    treat_as_remote(mocker, desk.home)

    window = desk.start()
    before = documents_dock_of(window).open_document_models()
    assert desk.documents == ["a"]
    answer(window, desk.home, Presence.PRESENT)

    assert documents_dock_of(window).open_document_models() == before
    assert window.open_rehuco_path(desk.work)
    assert not desk.documents


def lose_file(path: Path) -> None:
    """Delete a catalog.

    :param path: its file.
    """
    path.unlink()


def damage_file(path: Path) -> None:
    """Make a catalog unreadable.

    :param path: its file.
    """
    path.write_text("not a catalog", encoding="utf-8")


@mark.parametrize("lose", [lose_file, damage_file])
@mark.parametrize("remote", [False, True], ids=["local", "share"])
def test_edits_kept_with_a_catalog_lost_come_back_with_no_catalog(
    desk: Desk, mocker: MockerFixture, lose: Callable[[Path], None], remote: bool
) -> None:
    """**Test steps:**

    * have edits kept, open a catalog and a document, edit it, quit, and lose the catalog, on a local drive or a share
    * start, and verify the document is open with its edit; restart, and verify it still is
    """
    keep_unsaved_changes()
    assert desk.window.open_rehuco_path(desk.home)
    desk.open("a")
    desk.edit("a")
    desk.quit()
    lose(desk.home)
    if remote:
        treat_as_remote(mocker, desk.home)

    window = desk.start()
    if remote:
        answer(window, desk.home, Presence.GONE if lose is lose_file else Presence.PRESENT)

    for _start in range(2):
        (model,) = documents_dock_of(desk.window).open_document_models()
        assert model.dirty and model.title == "a edited"
        desk.restart()
    documents_dock_of(desk.window).open_document_models()[0].revert()


def test_an_edit_made_since_is_not_replaced_as_its_catalog_opens(desk: Desk) -> None:
    """**Test steps:**

    * have edits kept, open a catalog and a document, edit it, and restart with no catalog
    * open the document, edit it otherwise, and open the catalog
    * verify it has the later edit; restart, and verify it still has
    """
    keep_unsaved_changes()
    assert desk.window.open_rehuco_path(desk.home)
    desk.open("a")
    desk.edit("a")
    SessionRestoreSettings(restore_root_catalog=False, keep_unsaved_changes=True).save(persistent_settings())
    desk.restart()
    assert not desk.documents
    desk.open("a")
    desk.edit("a").title = "later"

    assert desk.window.open_rehuco_path(desk.home)
    (model,) = documents_dock_of(desk.window).open_document_models()
    assert model.title == "later"

    SessionRestoreSettings(keep_unsaved_changes=True).save(persistent_settings())
    desk.restart()
    (model,) = documents_dock_of(desk.window).open_document_models()
    assert model.dirty and model.title == "later"
    model.revert()


# endregion

# region the first start after the update


@mark.parametrize("remote", [False, True], ids=["local", "share"])
def test_the_one_session_of_before_is_taken_once(
    desk: Desk, mocker: MockerFixture, state_files: MemoryStateFiles, remote: bool
) -> None:
    """The documents 0.5.2 left open become those of the catalog it left open; its file is neither read again nor
    touched.

    **Test steps:**

    * write the settings and session of a run of 0.5.2: a catalog, on a local drive or a share, and a document open
    * start, have the share answer, and verify the document is open; restart, and verify it is
    * open the other catalog, and verify it has none
    * close the document in the first, restart, and verify it stays closed, and that the old file is as it was
    """
    RehucoSettings(current_path=desk.home).save(persistent_settings())
    old = {"version": SESSION_VERSION, "items": [{"path": desk.record("a").as_posix(), "open": True}]}
    state_files.files[shared_session_path()] = json.dumps(old)  # pylint: disable=unsupported-assignment-operation
    if remote:
        treat_as_remote(mocker, desk.home)

    window = desk.start()
    if remote:
        answer(window, desk.home, Presence.PRESENT)
    assert desk.documents == ["a"]
    desk.quit()

    window = desk.start()
    assert desk.documents == ["a"]
    if remote:
        answer(window, desk.home, Presence.PRESENT)
    assert desk.window.open_rehuco_path(desk.work)
    assert not desk.documents

    assert desk.window.open_rehuco_path(desk.home)
    documents_dock_of(window).close_focused_document()
    desk.restart()
    assert not desk.documents
    assert json.loads(state_files.files[shared_session_path()]) == old


# endregion

# region another user


def test_each_user_has_their_own_documents_in_a_catalog(desk: Desk) -> None:
    """**Test steps:**

    * open a catalog and a document, and apply another user; verify none is open
    * open another document, apply the first user again, and verify theirs is open; restart, and verify it is still
    * apply the first user's name in other letter case, and verify the same document is open
    """
    assert desk.window.open_rehuco_path(desk.home)
    desk.open("a")

    assert desk.change_user(SECOND_USER) == SECOND_USER
    assert not desk.documents
    desk.open("b")
    assert desk.change_user(FIRST_USER) == FIRST_USER
    assert desk.documents == ["a"]

    desk.restart()
    assert desk.documents == ["a"]
    desk.change_user(FIRST_USER.upper())
    assert desk.documents == ["a"]


def test_a_reopened_document_is_the_new_users(desk: Desk) -> None:
    """**Test steps:**

    * open a catalog and a document as one user, and as another; rate it there
    * apply the first user again, and verify the document is not rated
    """
    assert desk.window.open_rehuco_path(desk.home)
    desk.open("a")
    desk.change_user(SECOND_USER)
    desk.open("a")
    (model,) = documents_dock_of(desk.window).open_document_models()
    model.resource_type = "tutorial"
    model.rating = 4
    model.save()

    desk.change_user(FIRST_USER)

    (model,) = documents_dock_of(desk.window).open_document_models()
    assert model.rating != 4


def test_canceling_another_user_keeps_the_name_and_the_documents(desk: Desk, mocker: MockerFixture) -> None:
    """**Test steps:**

    * open a document, edit it, and apply another user, canceling
    * verify the page shows the former name, which is still the current one, and the document is open with its edit
    """
    desk.open("a")
    model = desk.edit("a")
    asked = answer_question(mocker, accept=False)

    assert desk.change_user(SECOND_USER) == FIRST_USER

    asked.assert_called_once()
    assert shared_identity_settings().current_username == FIRST_USER
    assert documents_dock_of(desk.window).open_document_models() == [model]
    assert model.dirty
    model.revert()


# endregion
