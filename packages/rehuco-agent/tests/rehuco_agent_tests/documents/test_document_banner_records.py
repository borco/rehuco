"""Tests for a document's banners as log records (#709): each written to the document's own log as it appears, a
double-click opening that log at it, an outcome dismissed for good."""

import logging
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Final

from borco_pyside.logging import LogModel
from borco_pyside.widgets import MessageBanner
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from pytest import fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.documents.document_sub_docks import (
    CHANGED_ON_DISK_MESSAGE,
    GONE_REMEDY,
    OFFLINE_STORAGE_MESSAGE,
    READING_MESSAGE,
    SAVING_MESSAGE,
    UPGRADE_MESSAGE,
)
from rehuco_agent.documents.document_widget import DocumentWidget
from rehuco_agent.documents.rehu_document_model import RehuDocumentModel
from rehuco_agent.documents.storage_wait import StorageWait
from rehuco_agent.logged_banner import LOG
from rehuco_core import CURRENT_FORMAT_VERSION, FORMAT_VERSION_KEY, RehuDocument
from rehuco_core.access import LoadedRecord

DOCUMENT_PATH: Final = Path("banner-records.rehu").resolve()
"""The document the banners are about: its path is the scope its log is the log of."""

STATES: Final[list[tuple[str, Callable[[RehuDocumentModel], None], str]]] = [
    ("reading", lambda model: setattr(model, "reading", DOCUMENT_PATH), READING_MESSAGE.format(path=DOCUMENT_PATH)),
    ("gone", lambda model: setattr(model, "gone", "Its file is gone."), "Its file is gone." + GONE_REMEDY),
    ("changed on disk", lambda model: setattr(model, "changed_on_disk", True), CHANGED_ON_DISK_MESSAGE),
    ("saving", lambda model: setattr(model, "saving", True), SAVING_MESSAGE),
    ("save pending", lambda model: setattr(model, "pending_save", "Save pending"), "Save pending"),
    ("upgrade", lambda model: setattr(model, "upgradable", True), UPGRADE_MESSAGE),
    (
        "progress unsaved",
        lambda model: setattr(model, "progress_unsaved", "Watch progress could not be saved: refused"),
        "Watch progress could not be saved: refused",
    ),
    (
        "storage offline",
        lambda model: setattr(model, "storage_wait", StorageWait.OFFLINE),
        OFFLINE_STORAGE_MESSAGE.format(path=DOCUMENT_PATH),
    ),
    ("rename failed", lambda model: setattr(model, "rename_error", "Could not rename it."), "Could not rename it."),
]
"""Each state a document's banner shows, how to put the model in it, and what its banner says."""


@fixture
def banner_logger() -> Iterator[None]:
    """Let the banner's logger write at every level for one test -- the root logger may drop infos -- then put it
    back."""
    level = LOG.level
    LOG.setLevel(logging.DEBUG)
    yield
    LOG.setLevel(level)


@fixture
def model() -> RehuDocumentModel:
    """A clean document with a path, so its log surface has a scope.

    :returns: the model.
    """
    return RehuDocumentModel(
        RehuDocument({"type": "Tutorial", "sources": [{"title": "Foo", "primary": True}]}, DOCUMENT_PATH)
    )


@fixture
def widget(qtbot: QtBot, model: RehuDocumentModel, banner_logger: None) -> DocumentWidget:
    """A shown widget over the document, registered for teardown.

    :param qtbot: pytest-qt bot.
    :param model: the document.
    :param banner_logger: the banner's logger, writing every level.
    :returns: the widget.
    """
    del banner_logger
    document = DocumentWidget(model)
    qtbot.addWidget(document)
    document.resize(900, 700)
    document.show()
    qtbot.waitExposed(document)
    return document


def strip(widget: DocumentWidget) -> MessageBanner:
    """The document's banner strip.

    :param widget: the document widget.
    :returns: the strip.
    """
    banner = widget.findChild(MessageBanner)
    assert isinstance(banner, MessageBanner)
    return banner


def log_entries(widget: DocumentWidget) -> list[tuple[int, str]]:
    """Every record the document's own log holds, as level and message.

    :param widget: the document widget.
    :returns: the records, oldest first.
    """
    model = widget.log_widget.model
    entries = [model.data(model.index(row, 0), LogModel.Roles.ENTRY) for row in range(model.rowCount())]
    return [(entry.record.levelno, entry.message) for entry in entries]


@mark.parametrize(("enter", "text"), [state[1:] for state in STATES], ids=[state[0] for state in STATES])
def test_each_banner_is_written_once_to_the_documents_own_log(
    widget: DocumentWidget,
    model: RehuDocumentModel,
    qtbot: QtBot,
    enter: Callable[[RehuDocumentModel], None],
    text: str,
) -> None:
    """Every banner a document shows is a record in its own log, in the banner's words, written once as it appears --
    including the ones that wrote none before #709.

    **Test steps:**

    * put the model in the state, and refresh the strip again with nothing changed
    * verify the banner shows, and the document's log holds its text exactly once, pinned
    """
    enter(model)
    model.reloaded.emit()
    qtbot.wait(10)

    assert text in [row.text for row in strip(widget).rows]
    messages = [message for _level, message in log_entries(widget)]
    assert messages.count(text) == 1
    pin = next(row.pin for row in strip(widget).rows if row.text == text)
    assert pin is not None
    assert widget.log_widget.model.row_for_pin(pin) is not None


def test_a_dismissed_rename_error_does_not_come_back(widget: DocumentWidget, model: RehuDocumentModel) -> None:
    """The ``[x]`` on a failed rename clears it on the model, and the next refresh leaves it out.

    **Test steps:**

    * say a rename failed
    * click its banner's dismiss button with the mouse
    * refresh the strip, and verify the banner is gone and ``rename_error`` empty
    """
    model.rename_error = "Could not rename it."
    row = next(
        widget_row
        for widget_row in strip(widget).findChildren(MessageBanner.RowWidget)
        if widget_row.row.text == "Could not rename it."
    )
    assert row.dismiss_button is not None

    QTest.mouseClick(row.dismiss_button, Qt.MouseButton.LeftButton)
    model.reloaded.emit()

    assert model.rename_error == ""
    assert "Could not rename it." not in [banner.text for banner in strip(widget).rows]


def test_a_state_banner_has_no_dismiss_button(widget: DocumentWidget, model: RehuDocumentModel) -> None:
    """A condition -- here a save in flight -- goes when its cause goes, so its banner has no ``[x]``.

    **Test steps:**

    * say a save is in flight
    * verify its banner has no dismiss button
    """
    model.saving = True

    row = next(
        widget_row
        for widget_row in strip(widget).findChildren(MessageBanner.RowWidget)
        if widget_row.row.text == SAVING_MESSAGE
    )
    assert row.dismiss_button is None


def test_a_double_click_opens_the_documents_log_at_the_banners_record(
    widget: DocumentWidget, model: RehuDocumentModel, qtbot: QtBot
) -> None:
    """A double-click on a document's banner shows its Log sub-dock, hidden until then, with the banner's record
    selected.

    **Test steps:**

    * say a rename failed, with the Log sub-dock hidden
    * double-click the banner's text with the mouse
    * verify the Log sub-dock is shown and the rename failure is the record selected
    """
    model.rename_error = "Could not rename it."
    qtbot.wait(10)
    log_dock = widget.sub_docks._DocumentSubDocks__log_dock  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert log_dock.isClosed()
    row = strip(widget).findChildren(MessageBanner.RowWidget)[0]

    QTest.mouseDClick(row.text_label, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(4, 4))

    assert not log_dock.isClosed()
    view = widget.log_widget._LogWidget__ui.log_view  # type: ignore[attr-defined]  # pylint: disable=protected-access
    selected = view.selectionModel().selectedRows()
    assert [index.data(LogModel.Roles.ENTRY).message for index in selected] == ["Could not rename it."]
    qtbot.wait(20)
    assert view.viewport().rect().intersects(view.visualRect(selected[0]))


def test_another_record_loaded_in_place_writes_its_own_banners(
    qtbot: QtBot, mocker: MockerFixture, banner_logger: None
) -> None:
    """A preview moving on to another record empties the document's log, and a banner the new record shows -- even
    one reading the same as the last record's -- is written again, as the new record's, and pinned.

    **Test steps:**

    * show a document locked by a newer format, then load another record locked the same way in its place
    * verify the document's log holds the lock's text once, pinned by the banner now shown
    """
    del banner_logger
    locked = {FORMAT_VERSION_KEY: CURRENT_FORMAT_VERSION + 1, "type": "Tutorial"}
    model = RehuDocumentModel(RehuDocument(dict(locked), DOCUMENT_PATH))
    widget = DocumentWidget(model)
    qtbot.addWidget(widget)
    widget.show()
    qtbot.waitExposed(widget)
    qtbot.wait(10)
    other_path = DOCUMENT_PATH.with_name("other.rehu")
    other = RehuDocument(dict(locked), other_path)
    mocker.patch(
        "rehuco_agent.documents.record_reader.RecordReader.read_record",
        return_value=LoadedRecord(other, None, tuple(other.lock_reasons), None),
    )

    model.load(other_path)
    qtbot.waitUntil(lambda: model.path == other_path and not model.loading, timeout=5000)
    qtbot.wait(10)

    lock = other.lock_reasons[0].message  # pylint: disable=no-member  # astroid reads a reason's field as a signal's
    assert [message for _level, message in log_entries(widget)].count(lock) == 1
    pin = next(row.pin for row in strip(widget).rows if row.text == lock)
    assert pin is not None
    assert widget.log_widget.model.row_for_pin(pin) is not None
