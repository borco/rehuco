"""The detector of the regions to redact: none, a model to download, an ONNX file or a local server, as one settings
value ([[reference-images#model-contracts]], #324)."""

import logging
from collections.abc import Callable
from pathlib import Path
from threading import Thread
from typing import TYPE_CHECKING, Final, override

from PySide6.QtCore import Qt
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import QAbstractButton, QButtonGroup, QFileDialog, QLabel, QPushButton, QRadioButton, QWidget

from ... import redaction_detector
from ...pool_relay import PoolRelay
from ..detector_choice import DetectorChoice, DetectorKind
from .redaction_detector_editor_ui import Ui_RedactionDetectorEditor

if TYPE_CHECKING:
    from rehuco_vision import ModelDescriptor

LOG: Final = logging.getLogger(__name__)

MODEL_FILTER: Final = "ONNX models (*.onnx);;All files (*)"
"""What the Browse dialog offers."""


class ModelRow:  # pylint: disable=too-few-public-methods
    """One model that can be downloaded: its radio, its license and size, and the Download button while it is not there.

    :param model: the model.
    :param parent: the editor.
    """

    def __init__(self, model: ModelDescriptor, parent: QWidget) -> None:
        self.model: Final = model
        self.radio_button: Final = QRadioButton(model.name, parent)
        self.radio_button.setObjectName(f"{model.key}_radio_button")
        self.license_label: Final = QLabel(
            f'<a href="{model.license_url}">{model.license_name}</a>, {model.size / 1_000_000:.0f} MB', parent
        )
        self.license_label.setOpenExternalLinks(True)
        self.download_button: Final = QPushButton(parent)
        self.download_button.setObjectName(f"{model.key}_download_button")
        self.percent: int | None = None
        """How much of the download has come, or ``None`` when there is none going."""

    def refresh(self) -> None:
        """Show whether the model is there. One that is not cannot be picked, only downloaded; one that was picked and
        is gone since stays picked."""
        downloaded = self.model.is_downloaded(redaction_detector.models_folder())
        self.radio_button.setEnabled(downloaded or self.radio_button.isChecked())
        self.radio_button.setToolTip("" if downloaded else "Download it first")
        self.download_button.setVisible(not downloaded)
        self.download_button.setEnabled(self.percent is None)
        self.download_button.setText("Download" if self.percent is None else f"Downloading… {self.percent}%")


class RedactionDetectorEditor(QWidget):  # pylint: disable=too-many-instance-attributes
    """One radio per detector, and a line that says what is wrong with the one picked, or what it finds.

    The editor is one settings value for the frame snapshot ([[appendices.settings-pages#dirty-state-ui]]), the text
    :class:`~rehuco_agent.settings.detector_choice.DetectorChoice` writes. A file is chosen with its SHA-256, so one
    replaced later is noticed; reading it, trying a detector out and downloading a model are done on threads of their
    own. A detector is tried while the editor is shown only.

    :param parent: optional Qt parent.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.__ui: Final = Ui_RedactionDetectorEditor()
        self.__ui.setupUi(self)
        self.__file = DetectorChoice(DetectorKind.FILE)
        self.__file_problem = ""
        self.__unlisted = ""
        """A saved choice no row stands for: another version's model, or any while the package is missing."""
        self.__typing = False
        self.__tried = 0
        """Counts what the status line was last asked to say, so an answer about an earlier choice is dropped."""

        self.__rows: Final = [ModelRow(model, self) for model in redaction_detector.downloadable_models()]
        for index, row in enumerate(self.__rows):
            self.__ui.models_layout.addWidget(row.radio_button, index, 0)
            self.__ui.models_layout.addWidget(row.license_label, index, 1)
            self.__ui.models_layout.addWidget(row.download_button, index, 2, Qt.AlignmentFlag.AlignRight)
            row.download_button.clicked.connect(lambda _checked=False, row=row: self.__download(row))
            row.refresh()
        self.__group: Final = QButtonGroup(self)
        for button in (
            self.__ui.none_radio_button,
            *(row.radio_button for row in self.__rows),
            self.__ui.file_radio_button,
            self.__ui.server_radio_button,
        ):
            self.__group.addButton(button)
        for widget in (
            self.__ui.file_radio_button,
            self.__ui.browse_button,
            self.__ui.server_radio_button,
            self.__ui.server_edit,
        ):
            widget.setEnabled(redaction_detector.has_vision())

        self.__group.buttonToggled.connect(self.__on_toggled)
        self.__ui.browse_button.clicked.connect(self.__on_browse_clicked)
        self.__ui.server_edit.textEdited.connect(self.__on_server_edited)
        self.__ui.server_edit.editingFinished.connect(self.__on_server_finished)

    @property
    def problem(self) -> str:
        """Why the choice cannot be saved; empty when it can."""
        choice = self.__choice()
        if choice.kind is DetectorKind.FILE:
            if not choice.value:
                return "Choose a file."
            if not choice.sha256:
                return self.__file_problem or "Reading the file…"
        # what no row stands for is only kept as it was saved
        return "" if self.__group.checkedButton() is None else redaction_detector.problem_with(choice)

    @property
    def is_typing(self) -> bool:
        """Whether an address is being typed: each letter of it would be another server."""
        return self.__typing

    def settings_value(self) -> str:
        """The staged choice, as :class:`~rehuco_agent.settings.detector_choice.DetectorChoice` writes it."""
        return self.__choice().text

    def set_settings_value(self, value: object) -> None:
        """Show ``value``.

        :param value: what :meth:`settings_value` returned.
        """
        choice = DetectorChoice.parse(str(value))
        self.__unlisted = ""
        self.__typing = False
        button: QAbstractButton | None = None
        match choice.kind:
            case DetectorKind.NONE:
                button = self.__ui.none_radio_button
            case DetectorKind.MODEL:
                button = next((row.radio_button for row in self.__rows if row.model.key == choice.value), None)
            case DetectorKind.FILE if redaction_detector.has_vision():
                self.__set_file(choice)
                button = self.__ui.file_radio_button
            case DetectorKind.SERVER if redaction_detector.has_vision():
                self.__ui.server_edit.setText(choice.value)
                button = self.__ui.server_radio_button
        # looked at once below, not at the toggle too
        self.__group.blockSignals(True)
        if button is not None:
            button.setChecked(True)
        else:
            self.__unlisted = choice.text
            self.__uncheck()
        self.__group.blockSignals(False)
        self.__refresh()

    @override
    def showEvent(self, event: QShowEvent) -> None:
        """Look at the models' files and try the detector again: either may have changed since.

        :param event: the event.
        """
        super().showEvent(event)
        self.__refresh()

    def __choice(self) -> DetectorChoice:
        """The staged choice."""
        if self.__ui.none_radio_button.isChecked():
            return DetectorChoice()
        if self.__ui.server_radio_button.isChecked():
            return DetectorChoice(DetectorKind.SERVER, self.__ui.server_edit.text().strip())
        if self.__ui.file_radio_button.isChecked():
            return self.__file
        for row in self.__rows:
            if row.radio_button.isChecked():
                return DetectorChoice(DetectorKind.MODEL, row.model.key)
        return DetectorChoice.parse(self.__unlisted)

    def __uncheck(self) -> None:
        """Leave no radio checked, which an exclusive group does not allow."""
        if (button := self.__group.checkedButton()) is not None:
            self.__group.setExclusive(False)
            button.setChecked(False)
            self.__group.setExclusive(True)

    def __set_file(self, choice: DetectorChoice) -> None:
        """Take a file.

        :param choice: the file.
        """
        self.__file = choice
        self.__file_problem = ""
        self.__ui.file_edit.setText(choice.value)
        self.__ui.file_edit.setToolTip(choice.value)

    # region The status line

    def __refresh(self) -> None:
        """Show which models are there, and say what is wrong with the choice or what it finds."""
        for row in self.__rows:
            row.refresh()
        self.__tried += 1
        if problem := self.problem:
            self.__ui.status_label.setText(problem)
        elif not redaction_detector.has_vision():
            self.__ui.status_label.setText(redaction_detector.NO_PACKAGE_TEXT)
        elif self.isVisible():
            choice, tried = self.__choice(), self.__tried
            self.__ui.status_label.setText("Trying it…" if choice.kind is not DetectorKind.NONE else "")
            self.__start(
                lambda: redaction_detector.try_detector(choice),
                lambda text, problem: self.__on_tried(tried, text or problem),
            )

    def __on_tried(self, tried: int, text: str) -> None:
        """Say how trying a detector went, unless another was picked meanwhile.

        :param tried: which try it was.
        :param text: what to say.
        """
        if tried == self.__tried:
            self.__ui.status_label.setText(text)

    def __start[T](self, work: Callable[[], T], deliver: Callable[[T | None, str], None]) -> None:
        """Do something slow on a thread of its own, and take the answer on this one.

        :param work: what to do; a ``ValueError`` it raises says why it could not.
        :param deliver: given the answer, or ``None`` and why there is none.
        """
        relay = PoolRelay.instance()

        def run() -> None:
            try:
                answer = work()
            except ValueError as error:
                relay.post(self, deliver, None, str(error))
            except Exception:  # pylint: disable=broad-exception-caught
                # nothing else would say so, and the line would go on promising an answer
                LOG.exception("The redaction detector could not be set up.")
                relay.post(self, deliver, None, "It failed; the Log has the reason.")
            else:
                relay.post(self, deliver, answer, "")

        # a daemon: a server that does not answer, or a share that is slow, must not keep the app from quitting
        Thread(target=run, name="redaction-detector", daemon=True).start()

    # endregion

    # region The rows

    def __on_toggled(self, _button: QAbstractButton, checked: bool) -> None:
        """Follow the radios.

        :param checked: whether the radio is now checked; only the one going on is followed, so a switch counts once.
        """
        if checked:
            self.__refresh()

    def __download(self, row: ModelRow) -> None:
        """Download a model.

        :param row: its row.
        """
        relay = PoolRelay.instance()
        row.percent = 0
        row.refresh()
        said = 0

        def progress(received: int) -> None:
            nonlocal said
            percent = received * 100 // row.model.size
            if percent != said:
                said = percent
                relay.post(self, self.__on_progress, row, percent)

        self.__start(
            lambda: redaction_detector.download(row.model, progress),
            lambda _answer, problem: self.__on_downloaded(row, problem),
        )

    def __on_progress(self, row: ModelRow, percent: int) -> None:
        """Show how far a download is.

        :param row: the model's row.
        :param percent: how much of it has come.
        """
        row.percent = percent
        row.refresh()

    def __on_downloaded(self, row: ModelRow, problem: str) -> None:
        """Offer a downloaded model, or say why it is not there.

        :param row: its row.
        :param problem: why; empty when it is.
        """
        row.percent = None
        self.__refresh()
        if problem:
            # in place of what is being tried
            self.__tried += 1
            self.__ui.status_label.setText(problem)

    def __on_browse_clicked(self) -> None:
        """Pick a file, and read it for its hash; a canceled pick changes nothing."""
        path, _ = QFileDialog.getOpenFileName(self, "Choose a detector", self.__file.value, MODEL_FILTER)
        if not path:
            return
        choice = DetectorChoice(DetectorKind.FILE, str(Path(path)))
        self.__set_file(choice)
        self.__ui.file_radio_button.setChecked(True)
        self.__refresh()
        self.__start(
            lambda: redaction_detector.hash_of(Path(path)),
            lambda sha256, problem: self.__on_hashed(choice, sha256 or "", problem),
        )

    def __on_hashed(self, choice: DetectorChoice, sha256: str, problem: str) -> None:
        """Take a file's hash, unless another file was picked meanwhile.

        :param choice: the file.
        :param sha256: its hash; empty when it could not be read.
        :param problem: why.
        """
        if self.__file is not choice:
            return
        self.__file = DetectorChoice(choice.kind, choice.value, sha256)
        self.__file_problem = problem
        self.__refresh()

    def __on_server_edited(self) -> None:
        """Typing an address picks the server."""
        self.__typing = True
        self.__ui.server_radio_button.setChecked(True)
        self.__tried += 1
        self.__ui.status_label.setText(self.problem)

    def __on_server_finished(self) -> None:
        """Try the server once its address is typed."""
        if self.__typing:
            self.__typing = False
            self.__refresh()

    # endregion
