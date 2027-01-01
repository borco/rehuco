"""Tests for the redaction detector's editor (#324): what can be picked, what is said about it, and what is saved.

Trying a detector, hashing a file and downloading are stand-ins; the threads they run on are real.
"""

from collections.abc import Callable
from pathlib import Path
from threading import Event
from typing import Any, Final
from unittest.mock import MagicMock

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QLineEdit, QPushButton, QRadioButton
from pytest import fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent import redaction_detector
from rehuco_agent.settings.detector_choice import DetectorChoice, DetectorKind
from rehuco_agent.settings.ui.redaction_detector_editor import RedactionDetectorEditor
from rehuco_vision import ModelDescriptor

MODULE: Final = "rehuco_agent.settings.ui.redaction_detector_editor"
SMALL: Final = "nudenet_320n"
LARGE: Final = "nudenet_640m"
ADDRESS: Final = "http://localhost:8080/infer"
WAIT_SECONDS: Final = 10.0
"""How long a test waits for another thread before it fails."""


@fixture(name="there")
def fixture_there(mocker: MockerFixture) -> set[str]:
    """The keys of the models that are downloaded: the small one, to begin with.

    :param mocker: pytest-mock fixture.
    :returns: the keys, for a test to change.
    """
    there = {SMALL}
    mocker.patch.object(
        ModelDescriptor, "is_downloaded", autospec=True, side_effect=lambda model, _folder: model.key in there
    )
    return there


@fixture(name="tried", autouse=True)
def fixture_tried(mocker: MockerFixture) -> MagicMock:
    """Stand in for trying a detector.

    :param mocker: pytest-mock fixture.
    :returns: the stand-in, answering with the choice.
    """
    return mocker.patch.object(redaction_detector, "try_detector", side_effect=lambda choice: f"tried {choice.text}")


@fixture(name="editor")
def fixture_editor(qtbot: QtBot, there: set[str]) -> RedactionDetectorEditor:
    """The editor, shown, with no detector chosen.

    :param qtbot: pytest-qt fixture.
    :param there: the models that are downloaded.
    :returns: it.
    """
    assert there
    editor = RedactionDetectorEditor()
    qtbot.addWidget(editor)
    editor.show()
    qtbot.waitUntil(lambda: status(editor) == "tried ")
    return editor


def child[T](editor: RedactionDetectorEditor, kind: type[T], name: str) -> T:
    """One of the editor's widgets.

    :param editor: the editor.
    :param kind: its class.
    :param name: its name.
    :returns: it.
    """
    found: Any = editor.findChild(kind, name)  # type: ignore[call-overload]
    assert isinstance(found, kind)
    return found


def radio(editor: RedactionDetectorEditor, name: str) -> QRadioButton:
    """A detector's radio.

    :param editor: the editor.
    :param name: the model's key, ``none``, ``file`` or ``server``.
    :returns: it.
    """
    return child(editor, QRadioButton, f"{name}_radio_button")


def status(editor: RedactionDetectorEditor) -> str:
    """What the editor says of the choice.

    :param editor: the editor.
    :returns: the line.
    """
    return child(editor, QLabel, "status_label").text()


# region The choice


@mark.parametrize("value", ["", f"model:{SMALL}", f"model:{LARGE}", "file:aa:C:/mine.onnx", f"server:{ADDRESS}"])
def test_a_saved_choice_is_shown_and_read_back(qtbot: QtBot, editor: RedactionDetectorEditor, value: str) -> None:
    """Each kind has its row, a model that is not downloaded included; it can be saved as it is, and it is tried.

    **Test steps:**

    * show a saved choice
    * verify it reads back, one radio is checked, nothing is wrong with it, and what trying it said
    """
    editor.set_settings_value(value)

    assert editor.settings_value() == value
    assert sum(button.isChecked() for button in editor.findChildren(QRadioButton)) == 1
    assert not editor.problem
    qtbot.waitUntil(lambda: status(editor) == f"tried {value}")


def test_picking_a_row_changes_the_choice(qtbot: QtBot, editor: RedactionDetectorEditor) -> None:
    """A downloaded model can be picked, one that is not cannot.

    **Test steps:**

    * click the model that is there, and verify the choice and that it was tried
    * verify the other cannot be clicked and offers its download, with its license and size
    """
    qtbot.mouseClick(radio(editor, SMALL), Qt.MouseButton.LeftButton)
    assert editor.settings_value() == f"model:{SMALL}"
    qtbot.waitUntil(lambda: status(editor) == f"tried model:{SMALL}")

    assert not radio(editor, LARGE).isEnabled()
    assert child(editor, QPushButton, f"{LARGE}_download_button").isVisible()
    assert not child(editor, QPushButton, f"{SMALL}_download_button").isVisible()
    licenses = [label.text() for label in editor.findChildren(QLabel) if "AGPL-3.0" in label.text()]
    assert [text.rpartition(", ")[2] for text in licenses] == ["12 MB", "104 MB"]


def test_an_answer_about_an_earlier_choice_is_dropped(
    qtbot: QtBot, editor: RedactionDetectorEditor, tried: MagicMock
) -> None:
    """A slow server's answer does not stand under the model picked meanwhile.

    **Test steps:**

    * pick a server whose try is held, then a model, and wait for what is said of the model
    * let the server's end, and verify the line stays
    """
    held, ended = Event(), Event()

    def slow(choice: DetectorChoice) -> str:
        if choice.kind is DetectorKind.SERVER:
            assert held.wait(WAIT_SECONDS)
            ended.set()
        return f"tried {choice.text}"

    tried.side_effect = slow
    editor.set_settings_value(f"server:{ADDRESS}")
    editor.set_settings_value(f"model:{SMALL}")
    qtbot.waitUntil(lambda: status(editor) == f"tried model:{SMALL}")

    held.set()
    assert ended.wait(WAIT_SECONDS)
    qtbot.wait(50)
    assert status(editor) == f"tried model:{SMALL}"


def test_what_goes_wrong_is_said(qtbot: QtBot, editor: RedactionDetectorEditor, tried: MagicMock) -> None:
    """A reason is shown as it is; a defect points at the log.

    **Test steps:**

    * have trying fail with a reason, then with something unexpected
    * verify the line after each
    """
    tried.side_effect = ValueError("the file has changed")
    editor.set_settings_value(f"model:{SMALL}")
    qtbot.waitUntil(lambda: status(editor) == "the file has changed")

    tried.side_effect = RuntimeError("a defect")
    editor.set_settings_value(f"server:{ADDRESS}")
    qtbot.waitUntil(lambda: "the Log has the reason" in status(editor))


def test_a_hidden_editor_tries_nothing(qtbot: QtBot, there: set[str], tried: MagicMock) -> None:
    """The page is built as the app starts, and must load no model then.

    **Test steps:**

    * build an editor that is not shown, and choose a model
    * verify nothing was tried
    """
    assert there
    editor = RedactionDetectorEditor()
    qtbot.addWidget(editor)
    editor.set_settings_value(f"model:{SMALL}")

    tried.assert_not_called()


# endregion

# region Without the package


@mark.parametrize("value", ["", f"model:{SMALL}", "file:aa:C:/mine.onnx", f"server:{ADDRESS}"])
def test_without_the_package_a_saved_choice_is_kept(qtbot: QtBot, mocker: MockerFixture, value: str) -> None:
    """Only none can be picked, the reason is said, and saving the page does not lose what was chosen.

    **Test steps:**

    * build the editor without the package, and show a saved choice, twice
    * verify it reads back and can be saved, the reason, and that no row but none is enabled
    * pick none, and verify the choice
    """
    mocker.patch.object(redaction_detector, "vision", None)
    editor = RedactionDetectorEditor()
    qtbot.addWidget(editor)
    editor.show()

    editor.set_settings_value(value)
    editor.set_settings_value(value)

    assert editor.settings_value() == value
    assert not editor.problem
    assert status(editor) == redaction_detector.NO_PACKAGE_TEXT
    assert [button for button in editor.findChildren(QRadioButton) if button.isEnabled()] == [radio(editor, "none")]

    radio(editor, "none").click()
    assert editor.settings_value() == ""


# endregion

# region A model's download


def test_a_model_is_downloaded_and_can_then_be_picked(
    qtbot: QtBot, mocker: MockerFixture, editor: RedactionDetectorEditor, there: set[str]
) -> None:
    """The button says how far it is; once the model is there its row can be picked, and nothing is picked by itself.

    **Test steps:**

    * click Download, held half way and told of twice, and verify the button says so and cannot be clicked again
    * let it end, and verify the row can be picked, the button is gone and the choice is as it was
    """
    go_on = Event()

    def download(model: ModelDescriptor, progress: Callable[[int], None]) -> None:
        progress(model.size // 2)
        progress(model.size // 2)
        assert go_on.wait(WAIT_SECONDS)
        there.add(model.key)

    mocker.patch.object(redaction_detector, "download", side_effect=download)
    button = child(editor, QPushButton, f"{LARGE}_download_button")

    button.click()
    qtbot.waitUntil(lambda: button.text() == "Downloading… 50%")
    assert not button.isEnabled()

    go_on.set()
    qtbot.waitUntil(radio(editor, LARGE).isEnabled)
    assert button.isHidden()
    assert editor.settings_value() == ""


def test_a_download_that_fails_says_why(qtbot: QtBot, mocker: MockerFixture, editor: RedactionDetectorEditor) -> None:
    """The button is there to try again, and the reason stays on the line.

    **Test steps:**

    * have a download fail
    * verify the reason and the button, also after what is chosen would have been tried
    """
    mocker.patch.object(redaction_detector, "download", side_effect=ValueError("no network"))
    button = child(editor, QPushButton, f"{LARGE}_download_button")

    button.click()

    qtbot.waitUntil(lambda: status(editor) == "no network")
    qtbot.wait(50)
    assert status(editor) == "no network"
    assert (button.text(), button.isEnabled()) == ("Download", True)


# endregion

# region A file, and a server


def test_a_file_is_chosen_with_its_hash(qtbot: QtBot, mocker: MockerFixture, editor: RedactionDetectorEditor) -> None:
    """It cannot be saved until it has been read, and a canceled dialog changes nothing.

    **Test steps:**

    * pick the file's row with no file, and verify what is wrong
    * browse to a file whose hash is held, and verify it is not savable yet
    * let it be read, and verify the choice
    * browse and cancel, and verify the choice is as it was
    """
    radio(editor, "file").click()
    assert (editor.problem, status(editor)) == ("Choose a file.", "Choose a file.")

    path = Path("C:/models/mine.onnx")
    read = Event()

    def hashed(_path: Path) -> str:
        assert read.wait(WAIT_SECONDS)
        return "aa"

    mocker.patch.object(redaction_detector, "hash_of", side_effect=hashed)
    dialog = mocker.patch(f"{MODULE}.QFileDialog.getOpenFileName")
    dialog.return_value = (str(path), "")
    child(editor, QPushButton, "browse_button").click()
    assert editor.problem == "Reading the file…"

    read.set()
    qtbot.waitUntil(lambda: not editor.problem)
    assert editor.settings_value() == f"file:aa:{path}"
    qtbot.waitUntil(lambda: status(editor) == f"tried file:aa:{path}")

    dialog.return_value = ("", "")
    child(editor, QPushButton, "browse_button").click()
    assert editor.settings_value() == f"file:aa:{path}"


def test_a_file_that_cannot_be_read_is_not_savable(
    qtbot: QtBot, mocker: MockerFixture, editor: RedactionDetectorEditor
) -> None:
    """The reason stays until another file is picked.

    **Test steps:**

    * browse to a file that cannot be read
    * verify the reason is what is wrong with the choice
    """
    mocker.patch.object(redaction_detector, "hash_of", side_effect=ValueError("it cannot be read"))
    mocker.patch(f"{MODULE}.QFileDialog.getOpenFileName", return_value=("C:/mine.onnx", ""))

    child(editor, QPushButton, "browse_button").click()

    qtbot.waitUntil(lambda: editor.problem == "it cannot be read")
    assert status(editor) == "it cannot be read"


def test_the_hash_of_a_file_no_longer_picked_is_dropped(
    qtbot: QtBot, mocker: MockerFixture, editor: RedactionDetectorEditor
) -> None:
    """A large file read slowly does not give its hash to the one picked after it.

    **Test steps:**

    * browse to a file whose reading is held, then to another that is read at once
    * let the first end, and verify the choice is the second with its own hash
    """
    slow, quick = Path("C:/models/slow.onnx"), Path("C:/models/quick.onnx")
    held, ended = Event(), Event()

    def hashed(path: Path) -> str:
        if path == slow:
            assert held.wait(WAIT_SECONDS)
            ended.set()
        return path.stem

    mocker.patch.object(redaction_detector, "hash_of", side_effect=hashed)
    dialog = mocker.patch(f"{MODULE}.QFileDialog.getOpenFileName")
    for path in (slow, quick):
        dialog.return_value = (str(path), "")
        child(editor, QPushButton, "browse_button").click()
    qtbot.waitUntil(lambda: editor.settings_value() == f"file:quick:{quick}")

    held.set()
    assert ended.wait(WAIT_SECONDS)
    qtbot.wait(50)
    assert editor.settings_value() == f"file:quick:{quick}"


def test_a_server_is_asked_once_its_address_is_typed(
    qtbot: QtBot, editor: RedactionDetectorEditor, tried: MagicMock
) -> None:
    """Typing picks the row and says what is wrong so far; the server is tried at the end, not at each letter.

    **Test steps:**

    * type an address, and verify the row, that typing is said, and that no server was asked
    * press Enter twice, and verify it was asked once
    * type an address of another computer, and verify what is wrong
    """
    edit = child(editor, QLineEdit, "server_edit")
    tried.reset_mock()

    qtbot.keyClicks(edit, "http://localhos")
    assert radio(editor, "server").isChecked()
    assert status(editor) == "Images are only sent to localhost, this computer, never to localhos."
    qtbot.keyClicks(edit, "t:80")
    assert editor.is_typing
    assert (editor.problem, status(editor)) == ("", "")
    tried.assert_not_called()

    qtbot.keyClick(edit, Qt.Key.Key_Return)
    assert not editor.is_typing
    qtbot.waitUntil(lambda: status(editor) == "tried server:http://localhost:80")
    qtbot.keyClick(edit, Qt.Key.Key_Return)
    tried.assert_called_once()

    edit.clear()
    qtbot.keyClicks(edit, "http://10.0.0.1/")
    assert "never to 10.0.0.1" in editor.problem


# endregion
