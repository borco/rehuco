"""Tests for Bookmarker: *Bookmark This Rehu*, its key, and what each dialog's end does (#782)."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from borco_pyside.widgets import StringListEditor
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QAbstractItemView, QCheckBox, QLineEdit, QPushButton, QWidget
from pytest import fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.bookmarks.bookmark_dialog import BookmarkDialog
from rehuco_agent.bookmarks.bookmarker import Bookmarker
from rehuco_agent.bookmarks.bookmarks_store import BookmarksStore
from rehuco_agent.commands import BOOKMARKS_ADD, shared_command_registry
from rehuco_agent.settings.identity_settings import shared_identity_settings
from rehuco_agent.settings.root_catalog_settings import RootCatalogSettings
from rehuco_core import RehucoFile
from rehuco_core.bookmarks import ItemKind, ItemRef

from rehuco_agent_tests.bookmarks_isolation import user_bookmarks_path
from rehuco_agent_tests.conftest import MemoryStateFiles
from rehuco_agent_tests.delete_at_teardown import DeleteAtTeardown

from .trees import bookmark, folder, outline, values

WAIT_MS = 2000
RECORD = Path("T:/study/info.rehu")


class Record:  # pylint: disable=too-few-public-methods
    """What of a record the bookmarker reads."""

    def __init__(self) -> None:
        self.id = "a"
        self.title = "Study"
        self.legacy_tc = False


class Model(QObject):
    """A focused document's model."""

    reloaded = Signal()
    path_changed = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.document = Record()
        self.path: Path | None = RECORD
        self.current_name = "study"


class Widget:  # pylint: disable=too-few-public-methods
    """A document's widget."""

    def __init__(self, model: Model) -> None:
        self.model = model


class Documents(QObject):
    """The open documents, one of which may be focused."""

    document_focus_changed = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.focused: Widget | None = None

    def focused_document_widget(self) -> Widget | None:
        """The focused document's widget."""
        return self.focused

    def focus(self, widget: Widget | None) -> None:
        """Focus a document.

        :param widget: its widget, or ``None``.
        """
        self.focused = widget
        self.document_focus_changed.emit(widget)


class Parts:  # pylint: disable=too-few-public-methods
    """A bookmarker with what it works on."""

    def __init__(
        self,
        bookmarker: Bookmarker,
        store: BookmarksStore,
        documents: Documents,
        settings: RootCatalogSettings,
        window: QWidget,
    ) -> None:
        self.bookmarker = bookmarker
        self.store = store
        self.documents = documents
        self.settings = settings
        self.window = window
        self.model = Model()


@fixture(name="parts")
def fixture_parts(qtbot: QtBot, delete_at_teardown: DeleteAtTeardown, state_files: MemoryStateFiles) -> Parts:
    """A bookmarker over a folder and a bookmark in it, with a record's document focused.

    :param qtbot: pytest-qt fixture.
    :param delete_at_teardown: deletes what no widget owns.
    :param state_files: where the bookmarks file is.
    :returns: the parts.
    """
    file = RehucoFile.new()
    items = values(folder("f", bookmark("b")), recent=("f",))
    state_files.files[user_bookmarks_path(file.rehuco_id)] = json.dumps(items)  # pylint: disable=unsupported-assignment-operation
    settings = delete_at_teardown(RootCatalogSettings())
    store = delete_at_teardown(BookmarksStore(settings, shared_identity_settings()))
    store.open_catalog(file)
    documents = delete_at_teardown(Documents())
    window = QWidget()
    qtbot.addWidget(window)
    bookmarker = Bookmarker(store, cast(Any, documents), settings, window)
    parts = Parts(bookmarker, store, documents, settings, window)
    delete_at_teardown(parts.model)
    documents.focus(Widget(parts.model))
    return parts


def answer(mocker: MockerFixture, act: Callable[[BookmarkDialog], None]) -> Any:
    """Replace the wait on the dialog with what a reader does in it.

    :param mocker: pytest-mock fixture.
    :param act: what is done.
    :returns: the mock.
    """
    return mocker.patch.object(Bookmarker, "ask", side_effect=act)


def click(text: str) -> Callable[[BookmarkDialog], None]:
    """A click on one of the dialog's buttons.

    :param text: what it reads.
    :returns: the click.
    """

    def act(dialog: BookmarkDialog) -> None:
        next(b for b in dialog.findChildren(QPushButton) if b.text().replace("&", "") == text).click()

    return act


@mark.parametrize("change", ["none", "no id", "tc", "no path", "no focus", "no catalog"])
def test_what_can_be_bookmarked(parts: Parts, change: str) -> None:
    """**Test steps:**

    * focus a document that has no id, is a legacy ``.tc``, has no location, or none; or close the catalog
    * verify the command is disabled and does nothing, and is enabled only for a document that can be bookmarked
    """
    model = parts.model
    match change:
        case "no id":
            model.document.id = ""
            model.reloaded.emit()
        case "tc":
            model.document.legacy_tc = True
            model.reloaded.emit()
        case "no path":
            model.path = None
            model.path_changed.emit(None)
        case "no focus":
            parts.documents.focus(None)
        case "no catalog":
            parts.store.close_catalog()

    assert parts.bookmarker.action.isEnabled() == (change == "none")

    if change != "none":
        parts.bookmarker.bookmark()
        assert outline(parts.store.tree) in ([["f", "b"]], [])


def test_the_menu_entry_names_the_key_and_follows_the_keymap(parts: Parts) -> None:
    """**Test steps:**

    * read the menu's entry, then unbind the command's key
    * verify the key is named in the text, and then is not, and the action carries none
    """
    registry = shared_command_registry()
    keys = QKeySequence("Ctrl+D").toString(QKeySequence.SequenceFormat.NativeText)
    assert parts.bookmarker.action.text() == f"&Bookmark This Rehu\t{keys}"
    assert not parts.bookmarker.action.shortcuts()

    keymap = registry.keymap
    keymap.set_keys(registry.command(BOOKMARKS_ADD.id), ())
    registry.set_keymap(keymap)

    assert parts.bookmarker.action.text() == "&Bookmark This Rehu"


@mark.parametrize("button, expected", [("Save", [["f", "b", "a"]]), ("Cancel", [["f", "b"]])])
def test_adding_saves_in_the_most_recent_folder_or_nothing(
    parts: Parts, mocker: MockerFixture, button: str, expected: list[Any]
) -> None:
    """**Test steps:**

    * bookmark the document, and leave the dialog by each button
    * verify the tree
    """
    answer(mocker, click(button))

    parts.bookmarker.action.trigger()

    assert outline(parts.store.tree) == expected


def test_a_blank_name_is_the_documents_title(parts: Parts, mocker: MockerFixture) -> None:
    """**Test steps:**

    * bookmark the document with the name emptied
    * verify the bookmark reads the title, and keeps the document's path
    """

    def empty(dialog: BookmarkDialog) -> None:
        edit = dialog.findChild(QLineEdit, "name_edit")
        assert edit is not None and edit.text() == "Study"
        edit.setText("  ")
        click("Save")(dialog)

    answer(mocker, empty)

    parts.bookmarker.bookmark()

    found = parts.store.find("a")
    assert found is not None and (found.name, found.path) == ("Study", RECORD.as_posix())


def test_without_the_editor_it_is_saved_at_once_and_edited_the_next_time(parts: Parts, mocker: MockerFixture) -> None:
    """**Test steps:**

    * bookmark with the box unchecked, and save
    * verify the setting is off and saved
    * remove it, bookmark again, and verify no dialog came
    * bookmark again, and verify the editor came, its box unchecked
    """
    save = mocker.patch.object(RootCatalogSettings, "save")

    def uncheck(dialog: BookmarkDialog) -> None:
        box = dialog.findChild(QCheckBox, "show_editor_check")
        assert box is not None
        box.setChecked(False)
        click("Save")(dialog)

    ask = answer(mocker, uncheck)
    parts.bookmarker.bookmark()
    assert not parts.settings.show_bookmark_editor
    save.assert_called_once()
    parts.store.delete([ItemRef(ItemKind.BOOKMARK, "a")])
    ask.reset_mock()

    parts.bookmarker.bookmark()
    ask.assert_not_called()
    assert outline(parts.store.tree) == [["f", "b", "a"]]

    ask.side_effect = lambda dialog: None
    parts.bookmarker.bookmark()
    ask.assert_called_once()
    box = ask.call_args.args[0].findChild(QCheckBox, "show_editor_check")  # pylint: disable=no-member  # a mock's
    assert box is not None and not box.isChecked()


def test_the_box_is_kept_however_the_dialog_is_left(parts: Parts, mocker: MockerFixture) -> None:
    """**Test steps:**

    * bookmark, uncheck the box and cancel
    * verify nothing was added, and the setting is off and saved
    """
    save = mocker.patch.object(RootCatalogSettings, "save")

    def uncheck(dialog: BookmarkDialog) -> None:
        box = dialog.findChild(QCheckBox, "show_editor_check")
        assert box is not None
        box.setChecked(False)
        click("Cancel")(dialog)

    answer(mocker, uncheck)

    parts.bookmarker.bookmark()

    assert outline(parts.store.tree) == [["f", "b"]]
    assert not parts.settings.show_bookmark_editor
    save.assert_called_once()


@mark.parametrize("button, expected", [("Save", [["f", "b"], "a"]), ("Remove Bookmark", [["f", "b"]])])
def test_editing_moves_or_removes_the_bookmark(
    parts: Parts, mocker: MockerFixture, button: str, expected: list[Any]
) -> None:
    """**Test steps:**

    * bookmark the focused record, which is bookmarked already, and in *Edit Bookmark* pick the top level and save,
      or remove it
    * verify the tree
    """
    assert parts.store.add("a", "Old", RECORD, "f")

    def act(dialog: BookmarkDialog) -> None:
        assert dialog.windowTitle() == "Edit Bookmark"
        assert (dialog.name, dialog.folder_id) == ("Old", "f")
        dialog.findChild(QWidget, "location_combo").activated.emit(0)  # type: ignore[union-attr]
        click(button)(dialog)

    answer(mocker, act)

    parts.bookmarker.bookmark()

    assert outline(parts.store.tree) == expected


def test_an_answer_over_another_catalog_changes_nothing(parts: Parts, mocker: MockerFixture) -> None:
    """**Test steps:**

    * open another catalog while the dialog is up, then save
    * verify its tree is left empty
    """

    def act(dialog: BookmarkDialog) -> None:
        parts.store.open_catalog(RehucoFile.new())
        click("Save")(dialog)

    answer(mocker, act)

    parts.bookmarker.bookmark()

    assert not outline(parts.store.tree)


def test_a_list_editors_own_key_is_left_to_it(qtbot: QtBot, parts: Parts, mocker: MockerFixture) -> None:
    """**Test steps:**

    * put a list editor in the window, focus its list and press Ctrl+D
    * verify the entry was duplicated and no dialog came
    * focus the window's other widget, press it again, and verify the dialog came
    """
    ask = answer(mocker, lambda dialog: None)
    shared_command_registry()
    editor = StringListEditor(parts.window)
    editor.values = ["one"]
    other = QLineEdit(parts.window)
    other.move(0, 200)
    parts.window.resize(400, 300)
    parts.window.show()
    parts.window.activateWindow()
    view = next(
        view
        for view in editor.findChildren(QAbstractItemView)
        if any(action.text() == "Duplicate" for action in view.actions())
    )
    view.setFocus()
    view.setCurrentIndex(view.model().index(0, 0))
    qtbot.waitUntil(view.hasFocus, timeout=WAIT_MS)

    qtbot.keyClick(view, Qt.Key.Key_D, Qt.KeyboardModifier.ControlModifier)

    assert editor.values == ("one", "one")
    ask.assert_not_called()
    other.setFocus()
    qtbot.waitUntil(other.hasFocus, timeout=WAIT_MS)
    qtbot.keyClick(other, Qt.Key.Key_D, Qt.KeyboardModifier.ControlModifier)
    ask.assert_called_once()


def test_the_wait_is_the_dialogs_own(parts: Parts, mocker: MockerFixture) -> None:
    """**Test steps:**

    * ask a dialog whose own wait is replaced
    * verify its answer is handed on
    """
    dialog = mocker.Mock()
    dialog.exec.return_value = 1

    assert parts.bookmarker.ask(dialog) == 1
