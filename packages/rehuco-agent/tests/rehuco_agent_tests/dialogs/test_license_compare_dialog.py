"""Tests for the comparison of a license's saved text with the store's (#722, [[assets#licenses]]): the read asked for,
the state it shows before and after, a failure said, and the place kept between its two views.

The read is patched: the reader is tested on its own (:mod:`~rehuco_agent_tests.documents.test_license_text_reader`),
and the answers are handed in through its signals.
"""

# pylint: disable=protected-access

import datetime
import logging
import threading
from typing import Any, Final

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QCheckBox
from pytest import LogCaptureFixture, fixture
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.dialogs.license_compare_dialog import (
    BLANKS_TEXT,
    COMPARING_TEXT,
    PANES_PAGE,
    READING_TEXT,
    SAME_TEXT,
    TABLE_PAGE,
    UNCOMPARED_TEXT,
    WHITESPACE_TEXT,
    LicenseCompareDialog,
)
from rehuco_agent.documents.license_text_reader import LicenseTextReader
from rehuco_agent.rehuco.text_comparison import TextComparison
from rehuco_agent.scraping.library_site import StoreLicenseText
from rehuco_agent.settings.license_compare_dialog_settings import LicenseCompareDialogSettings
from rehuco_core import LicenseTerms

from rehuco_agent_tests.conftest import FakeSettings

ID: Final = "fab-standard"
URL: Final = "https://www.fab.com/eula"
TEXT: Final = "\n".join(f"Line {number} of the terms." for number in range(80))
"""A text far taller than the dialog."""
SAVED: Final = LicenseTerms("Standard License", URL, datetime.date(2025, 3, 1), TEXT)
STORE: Final = StoreLicenseText(
    LicenseTerms("Standard License", URL, datetime.date(2026, 12, 5), TEXT.replace("Line 7 ", "Row 7 ")), "store-hash"
)


@fixture(name="reads", autouse=True)
def fixture_reads(mocker: MockerFixture) -> list[tuple[str, str]]:
    """No text is read from the web: each read asked for is recorded instead.

    :param mocker: pytest-mock fixture.
    :returns: the reads asked for, as ``(license id, url)``.
    """
    asked: list[tuple[str, str]] = []
    mocker.patch.object(LicenseTextReader, "read", lambda _self, license_id, url: asked.append((license_id, url)))
    return asked


@fixture(name="stored", autouse=True)
def fixture_stored(mocker: MockerFixture) -> FakeSettings:
    """What the dialog remembers is kept in memory, fresh for each test.

    :param mocker: pytest-mock fixture.
    :returns: the store.
    """
    stored = FakeSettings()
    mocker.patch("rehuco_agent.dialogs.license_compare_dialog.persistent_settings", return_value=stored)
    return stored


def open_dialog(qtbot: QtBot) -> LicenseCompareDialog:
    """A shown dialog comparing :data:`SAVED`, its store's text not read yet.

    :param qtbot: pytest-qt fixture.
    :returns: the dialog.
    """
    dialog = LicenseCompareDialog(ID, URL, SAVED)
    qtbot.addWidget(dialog)
    dialog.resize(800, 300)
    dialog.show()
    return dialog


def parts(dialog: LicenseCompareDialog) -> Any:
    """The dialog's generated UI.

    :param dialog: the dialog.
    :returns: its widgets.
    """
    return dialog._LicenseCompareDialog__ui  # type: ignore[attr-defined]


def reader_of(dialog: LicenseCompareDialog) -> LicenseTextReader:
    """The dialog's reader.

    :param dialog: the dialog.
    :returns: the reader.
    """
    return dialog._LicenseCompareDialog__reader  # type: ignore[attr-defined]


def click(qtbot: QtBot, box: QCheckBox) -> None:
    """Click a checkbox on its box, as the reader does.

    :param qtbot: pytest-qt fixture.
    :param box: the checkbox.
    """
    qtbot.mouseClick(box, Qt.MouseButton.LeftButton, pos=QPoint(8, box.height() // 2))


def test_opening_reads_the_store_s_text_and_says_so_meanwhile(qtbot: QtBot, reads: list[tuple[str, str]]) -> None:
    """**Test steps:**

    * open the dialog
    * verify it asked for the license's text at its address, says it is reading, names the license and the saved
      text's day, offers no switch yet, and deletes itself when closed
    """
    dialog = open_dialog(qtbot)

    ui = parts(dialog)
    assert reads == [(ID, URL)]
    assert ui.status_label.text() == READING_TEXT
    assert ID in dialog.windowTitle()
    assert ui.saved_label.text() == "Saved, read 2025-03-01"
    assert not ui.two_panes_checkbox.isEnabled()
    assert dialog.testAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)


def hand_store_text(qtbot: QtBot, dialog: LicenseCompareDialog) -> None:
    """Hand a dialog :data:`STORE` as read, and wait for the comparison off the GUI thread to be shown.

    :param qtbot: pytest-qt fixture.
    :param dialog: the dialog.
    """
    reader_of(dialog).text_read.emit(ID, URL, STORE)
    qtbot.waitUntil(parts(dialog).two_panes_checkbox.isEnabled)


def test_the_store_s_text_read_is_compared_off_the_gui_thread_and_shown_in_both_views(
    qtbot: QtBot, mocker: MockerFixture
) -> None:
    """Two long texts much alike take seconds to compare: never on the GUI thread.

    **Test steps:**

    * open the dialog and hand it the store's text, one line changed
    * verify the store's header names the day and the address, and the status says the texts are being compared
    * wait for the comparison, and verify it ran on another thread
    * verify the status counts the line, both views show the texts, the table first, and the switch is offered
    """
    threads: list[threading.Thread] = []
    compare = TextComparison

    def comparison(saved: str, store: str, *, ignore_whitespace: bool) -> TextComparison:
        threads.append(threading.current_thread())
        return compare(saved, store, ignore_whitespace=ignore_whitespace)

    mocker.patch("rehuco_agent.dialogs.license_compare_dialog.TextComparison", comparison)
    dialog = open_dialog(qtbot)
    ui = parts(dialog)

    reader_of(dialog).text_read.emit(ID, URL, STORE)

    assert ui.store_label.text() == f"Store's, read 2026-12-05 from {URL}"
    assert ui.status_label.text() == COMPARING_TEXT
    qtbot.waitUntil(ui.two_panes_checkbox.isEnabled)
    assert threads and threads[0] is not threading.main_thread()
    assert ui.status_label.text() == "1 line differs."
    assert "Row 7 of the terms." in ui.table_view.toPlainText()
    assert ui.panes_view.store.toPlainText() == STORE.terms.text
    assert ui.views_stack.currentIndex() == TABLE_PAGE
    assert ui.two_panes_checkbox.isEnabled()


def test_the_status_says_the_texts_are_the_same_only_when_they_are_and_counts_lines_otherwise() -> None:
    """Blank lines are left out of the views and the count, but in Markdown they break paragraphs: texts differing in
    them alone are not called the same.

    **Test steps:**

    * verify the line for the same texts, texts differing in a blank line alone, in whitespace alone while it is
      ignored, and one and many differing lines
    """
    many = "\n".join(f"line {number}" for number in range(1200))

    assert LicenseCompareDialog.describe(TextComparison("A\nB", "A\nB")) == SAME_TEXT
    assert LicenseCompareDialog.describe(TextComparison("A\nB", "A\n\nB")) == BLANKS_TEXT
    assert LicenseCompareDialog.describe(TextComparison("A\nB", "A \n\nB", ignore_whitespace=True)) == WHITESPACE_TEXT
    assert LicenseCompareDialog.describe(TextComparison("A\nUse it freely.", "A\nUse it rarely.")) == "1 line differs."
    assert LicenseCompareDialog.describe(TextComparison("", many)) == "1,200 lines differ."


def store_text(text: str) -> StoreLicenseText:
    """The store's text, as a read hands it over.

    :param text: the terms' text.
    :returns: the read.
    """
    return StoreLicenseText(LicenseTerms("Standard License", URL, datetime.date(2026, 12, 5), text), "store-hash")


def test_ignore_whitespace_checked_before_the_text_is_read_applies_to_its_comparison(qtbot: QtBot) -> None:
    """**Test steps:**

    * open the dialog and click *Ignore whitespace* before the store's text is read
    * verify it still says it is reading
    * hand it the store's text, differing in a trailing blank alone
    * verify the status says only whitespace differs
    """
    dialog = open_dialog(qtbot)
    ui = parts(dialog)

    click(qtbot, ui.ignore_whitespace_checkbox)

    assert ui.status_label.text() == READING_TEXT

    reader_of(dialog).text_read.emit(
        ID, URL, store_text(TEXT.replace("Line 30 of the terms.", "Line 30 of the terms. "))
    )
    qtbot.waitUntil(ui.two_panes_checkbox.isEnabled)

    assert ui.status_label.text() == WHITESPACE_TEXT


def test_two_panes_and_ignore_whitespace_are_remembered_for_the_next_comparison(
    qtbot: QtBot, stored: FakeSettings
) -> None:
    """**Test steps:**

    * open the dialog, verify both checkboxes start unchecked and the table is shown
    * hand it the store's text, and click *Two panes* and *Ignore whitespace*
    * verify both choices are stored at once, the dialog still open: quitting the app closes it by no path of its own
    * open another, and verify both start checked and the panes are shown, the switch offered only once compared
    * hand it the store's text, differing in a trailing blank alone
    * verify the status says only whitespace differs, and the panes show the texts
    """
    first = open_dialog(qtbot)
    ui = parts(first)
    assert not ui.two_panes_checkbox.isChecked()
    assert not ui.ignore_whitespace_checkbox.isChecked()
    assert ui.views_stack.currentIndex() == TABLE_PAGE
    hand_store_text(qtbot, first)
    click(qtbot, ui.two_panes_checkbox)
    click(qtbot, ui.ignore_whitespace_checkbox)

    remembered = LicenseCompareDialogSettings()
    remembered.load(stored)  # type: ignore[arg-type]
    assert remembered.two_panes
    assert remembered.ignore_whitespace

    second = open_dialog(qtbot)
    ui = parts(second)
    assert ui.two_panes_checkbox.isChecked()
    assert ui.ignore_whitespace_checkbox.isChecked()
    assert ui.views_stack.currentIndex() == PANES_PAGE
    assert not ui.two_panes_checkbox.isEnabled()
    spaced = TEXT.replace("Line 30 of the terms.", "Line 30 of the terms. ")
    reader_of(second).text_read.emit(ID, URL, store_text(spaced))
    qtbot.waitUntil(ui.two_panes_checkbox.isEnabled)

    assert ui.status_label.text() == WHITESPACE_TEXT
    assert ui.views_stack.currentIndex() == PANES_PAGE
    assert ui.panes_view.store.toPlainText() == spaced


def test_ignore_whitespace_compares_again_and_keeps_the_place_in_either_view(qtbot: QtBot) -> None:
    """**Test steps:**

    * hand the dialog the store's text, a trailing blank added to one line and a new line after another
    * verify both are counted
    * show a row far down the table and click *Ignore whitespace*
    * verify the blank is no longer counted, and the table is still at that row
    * switch to the panes, show the new line, and click *Ignore whitespace* again
    * verify both are counted again, and the panes are still at the new line
    """
    dialog = open_dialog(qtbot)
    ui = parts(dialog)
    text = TEXT.replace("Line 30 of the terms.", "Line 30 of the terms. ")
    reader_of(dialog).text_read.emit(
        ID, URL, store_text(text.replace("Line 40 of the terms.", "Line 40 of the terms.\nNew."))
    )
    qtbot.waitUntil(ui.two_panes_checkbox.isEnabled)

    assert ui.status_label.text() == "2 lines differ."

    ui.table_view.show_row(60)
    click(qtbot, ui.ignore_whitespace_checkbox)
    qtbot.waitUntil(lambda: ui.status_label.text() == "1 line differs.")

    assert ui.table_view.current_row() == 60

    click(qtbot, ui.two_panes_checkbox)
    ui.panes_view.show_row(41)
    click(qtbot, ui.ignore_whitespace_checkbox)
    qtbot.waitUntil(lambda: ui.status_label.text() == "2 lines differ.")

    assert ui.views_stack.currentIndex() == PANES_PAGE
    assert ui.panes_view.current_row() == 41


def test_a_comparison_that_fails_is_said_in_the_status_line_and_logged(
    qtbot: QtBot, mocker: MockerFixture, caplog: LogCaptureFixture
) -> None:
    """**Test steps:**

    * open the dialog with the comparison raising, and hand it the store's text
    * verify the status line says the texts could not be compared and why, the error is logged with its stack, and no
      switch is offered
    """
    mocker.patch("rehuco_agent.dialogs.license_compare_dialog.TextComparison", side_effect=ValueError("broken"))
    dialog = open_dialog(qtbot)
    ui = parts(dialog)

    with caplog.at_level(logging.ERROR):
        reader_of(dialog).text_read.emit(ID, URL, STORE)
        qtbot.waitUntil(lambda: ui.status_label.text() != COMPARING_TEXT)

    assert ui.status_label.text() == f"{UNCOMPARED_TEXT} broken"
    assert any(record.exc_info is not None for record in caplog.records)
    assert not ui.two_panes_checkbox.isEnabled()


def test_a_text_that_cannot_be_read_is_said_in_the_status_line(qtbot: QtBot) -> None:
    """**Test steps:**

    * open the dialog and have the read fail
    * verify the status line is the reason, and the views stay empty with no switch offered
    """
    dialog = open_dialog(qtbot)

    reader_of(dialog).read_failed.emit(ID, URL, "The license text could not be read: offline")

    ui = parts(dialog)
    assert ui.status_label.text() == "The license text could not be read: offline"
    assert ui.panes_view.store.toPlainText() == ""
    assert not ui.two_panes_checkbox.isEnabled()


def test_an_answer_for_another_address_is_ignored(qtbot: QtBot) -> None:
    """**Test steps:**

    * open the dialog and hand it a text, then a failure, each for another address
    * verify it still says it is reading
    """
    dialog = open_dialog(qtbot)

    reader_of(dialog).text_read.emit(ID, "https://example.com/other", STORE)
    reader_of(dialog).read_failed.emit(ID, "https://example.com/other", "offline")

    assert parts(dialog).status_label.text() == READING_TEXT


def test_switching_views_keeps_the_place_both_ways(qtbot: QtBot) -> None:
    """**Test steps:**

    * hand the dialog the store's text and show a row far down the table
    * click *Two panes*
    * verify the panes are shown, at that row
    * show another row in the panes and click *Two panes* again
    * verify the table is shown, at that row
    """
    dialog = open_dialog(qtbot)
    hand_store_text(qtbot, dialog)
    ui = parts(dialog)
    ui.table_view.show_row(50)

    click(qtbot, ui.two_panes_checkbox)

    assert ui.views_stack.currentIndex() == PANES_PAGE
    assert ui.panes_view.current_row() == 50

    ui.panes_view.show_row(20)
    click(qtbot, ui.two_panes_checkbox)

    assert ui.views_stack.currentIndex() == TABLE_PAGE
    assert ui.table_view.current_row() == 20
