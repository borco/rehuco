"""Tests for the License Update dialog (#724, [[assets#licenses]]): the licenses whose store text changed, each under a
header spanning the table with its address as a link, their old texts all checked, each with its day and a [Compare] of
a sample beside the store's text, *Update* accepting what is checked and *Cancel* nothing.

The groups and the samples are stand-ins handed to the dialog; the table's model is tested on its own
(:mod:`~rehuco_agent_tests.dialogs.test_license_update_table_model`). The dialog's widgets are reached through its
name-mangled members, as the other dialog tests do.
"""

# pylint: disable=protected-access

import datetime
import logging
import threading
from pathlib import Path
from typing import Any, Final
from unittest.mock import Mock

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialogButtonBox, QLabel, QPushButton
from pytest import LogCaptureFixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.dialogs.license_update_dialog import COMPARE_TEXT, UPDATE_TEXT, LicenseUpdateDialog
from rehuco_agent.dialogs.license_update_table_model import CHECK_COLUMN, COMPARE_COLUMN, DATE_COLUMN, UNREAD_DATE
from rehuco_agent.scraping.license_update_job import LicenseInstance
from rehuco_core import ChangedLicenseGroup, LicenseTerms

EULA: Final = "https://www.fab.com/eula"
CC: Final = "https://creativecommons.org/licenses/by/4.0/"
OLD: Final = ChangedLicenseGroup("fab-standard", EULA, "old-hash", (Path("a") / "info.rehu", Path("b") / "info.rehu"))
CC_OLD: Final = ChangedLicenseGroup("cc-by-4.0", CC, "cc-hash", (Path("c") / "info.rehu",))
SAMPLE: Final = LicenseTerms("Standard License", EULA, datetime.date(2024, 3, 2), "Old terms.")
MODULE: Final = "rehuco_agent.dialogs.license_update_dialog"
TIMEOUT: Final = 5_000

# rows: the Standard License's header, its old text, CC BY's header, its old text
OLD_ROW: Final = 1
CC_ROW: Final = 3


def open_dialog(
    qtbot: QtBot, load_groups: Any = None, read_sample: Any = None
) -> tuple[LicenseUpdateDialog, Mock, Mock]:
    """A shown dialog, once its groups and samples are read.

    :param qtbot: pytest-qt fixture.
    :param load_groups: what finds the groups; :data:`OLD` and :data:`CC_OLD` by default.
    :param read_sample: what reads a sample; :data:`SAMPLE` for every group by default.
    :returns: the dialog, the groups' loader and the samples' reader.
    """
    loader = load_groups or Mock(return_value=[OLD, CC_OLD])
    reader = read_sample or Mock(return_value=SAMPLE)
    dialog = LicenseUpdateDialog(loader, reader)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: bool(rows(dialog)) and all(read(dialog, row) for row in rows(dialog)), timeout=TIMEOUT)
    return dialog, loader, reader


def read(dialog: LicenseUpdateDialog, row: int) -> bool:
    """Whether an old text's sample was read, or found unreadable.

    :param dialog: the dialog.
    :param row: its row.
    :returns: whether its day is no longer awaited.
    """
    return view(dialog).model().index(row, DATE_COLUMN).data() != UNREAD_DATE


def view(dialog: LicenseUpdateDialog) -> Any:
    """The dialog's table.

    :param dialog: the dialog.
    :returns: the view.
    """
    return dialog._LicenseUpdateDialog__ui.instances_view  # type: ignore[attr-defined]


def rows(dialog: LicenseUpdateDialog) -> list[int]:
    """The rows of old texts.

    :param dialog: the dialog.
    :returns: their places.
    """
    model = view(dialog).model()
    return [
        row
        for row in range(model.rowCount())
        if model.flags(model.index(row, CHECK_COLUMN)) != Qt.ItemFlag.ItemIsEnabled
    ]


def button(dialog: LicenseUpdateDialog, which: QDialogButtonBox.StandardButton) -> QPushButton:
    """One of the dialog's buttons.

    :param dialog: the dialog.
    :param which: the button.
    :returns: it.
    """
    return dialog._LicenseUpdateDialog__ui.button_box.button(which)  # type: ignore[attr-defined]


def compare_of(dialog: LicenseUpdateDialog, row: int) -> QPushButton:
    """An old text's [Compare].

    :param dialog: the dialog.
    :param row: its row.
    :returns: the button.
    """
    table = view(dialog)
    widget = table.indexWidget(table.model().index(row, COMPARE_COLUMN))
    assert isinstance(widget, QPushButton)
    return widget


def header_of(dialog: LicenseUpdateDialog, row: int) -> QLabel:
    """A license's header.

    :param dialog: the dialog.
    :param row: its row.
    :returns: the label.
    """
    table = view(dialog)
    widget = table.indexWidget(table.model().index(row, CHECK_COLUMN))
    assert isinstance(widget, QLabel)
    return widget


def toggle(dialog: LicenseUpdateDialog, row: int) -> None:
    """Check or uncheck an old text from the keyboard, as the reader does.

    :param dialog: the dialog.
    :param row: its row.
    """
    table = view(dialog)
    table.setFocus()
    table.setCurrentIndex(table.model().index(row, CHECK_COLUMN))
    QTest.keyClick(table, Qt.Key.Key_Space)


def test_the_groups_and_their_samples_are_read_off_the_gui_thread_and_shown_under_their_licenses(
    qtbot: QtBot,
) -> None:
    """**Test steps:**

    * open the dialog, recording the threads the groups and the samples are read on
    * verify both were read on another thread, a sample asked of each group's first record
    * verify each license's header spans the table with its id and its address as a link, and each old text shows its
      count and its sample's day, checked, its [Compare] offered, and *Update* offered
    """
    threads: list[threading.Thread] = []

    def load() -> list[ChangedLicenseGroup]:
        threads.append(threading.current_thread())
        return [OLD, CC_OLD]

    loader = Mock(side_effect=load, return_value=[OLD, CC_OLD])
    reader = Mock(return_value=SAMPLE)
    dialog = LicenseUpdateDialog(loader, reader)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: compare_of(dialog, CC_ROW).isEnabled(), timeout=TIMEOUT)

    assert threads and threads[0] is not threading.main_thread()
    assert [call.args for call in reader.call_args_list] == [
        (OLD.records[0], "fab-standard"),
        (CC_OLD.records[0], "cc-by-4.0"),
    ]
    table = view(dialog)
    assert (table.columnSpan(0, CHECK_COLUMN), table.columnSpan(2, CHECK_COLUMN)) == (4, 4)
    assert header_of(dialog, 0).text() == f'<b>fab-standard</b>&nbsp;&nbsp;<a href="{EULA}">{EULA}</a>'
    model = table.model()
    assert [model.index(OLD_ROW, column).data() for column in (1, 2)] == ["2", "2024-03-02"]
    assert model.index(OLD_ROW, CHECK_COLUMN).data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked
    assert compare_of(dialog, OLD_ROW).text() == COMPARE_TEXT
    assert button(dialog, QDialogButtonBox.StandardButton.Ok).text() == UPDATE_TEXT
    assert button(dialog, QDialogButtonBox.StandardButton.Ok).isEnabled()


@mark.parametrize(("href", "opened"), [(EULA, True), ("file:///c:/windows", False)])
def test_a_header_s_link_opens_in_the_browser_if_it_is_a_web_page(
    qtbot: QtBot, mocker: MockerFixture, href: str, opened: bool
) -> None:
    """**Test steps:**

    * open the dialog, and activate a link in a header
    * verify the system's browser was asked to open it only for a web page
    """
    open_url = mocker.patch(f"{MODULE}.QDesktopServices.openUrl")
    dialog, _, _ = open_dialog(qtbot)

    header_of(dialog, 0).linkActivated.emit(href)

    assert open_url.called is opened


def test_compare_shows_an_old_text_s_sample_beside_the_store_s(qtbot: QtBot, mocker: MockerFixture) -> None:
    """**Test steps:**

    * open the dialog, and click the CC BY row's [Compare]
    * verify the comparison opened over that license, its address and the sample read
    """
    compare = mocker.patch(f"{MODULE}.LicenseCompareDialog")
    dialog, _, _ = open_dialog(qtbot)

    QTest.mouseClick(compare_of(dialog, CC_ROW), Qt.MouseButton.LeftButton)

    assert compare.call_args.args == ("cc-by-4.0", CC, SAMPLE, dialog)
    compare.return_value.show.assert_called_once()


@mark.parametrize("failure", [None, OSError("gone")], ids=["no-text", "an-error"])
def test_a_sample_that_cannot_be_read_offers_no_compare(qtbot: QtBot, failure: Exception | None) -> None:
    """**Test steps:**

    * open the dialog with samples that read no text, or fail
    * verify each old text shows no day and offers no [Compare], and is still checked for an update
    """
    reader = Mock(side_effect=failure, return_value=None)
    dialog, _, _ = open_dialog(qtbot, read_sample=reader)

    assert view(dialog).model().index(OLD_ROW, DATE_COLUMN).data() == ""
    assert not compare_of(dialog, OLD_ROW).isEnabled()
    assert button(dialog, QDialogButtonBox.StandardButton.Ok).isEnabled()


def test_update_is_offered_while_an_old_text_is_checked(qtbot: QtBot) -> None:
    """**Test steps:**

    * open the dialog, and uncheck both old texts
    * verify *Update* is not offered
    * check one again and verify it is
    """
    dialog, _, _ = open_dialog(qtbot)
    update = button(dialog, QDialogButtonBox.StandardButton.Ok)

    toggle(dialog, OLD_ROW)
    toggle(dialog, CC_ROW)
    assert not update.isEnabled()
    toggle(dialog, CC_ROW)

    assert update.isEnabled()


def test_update_accepts_with_what_is_checked(qtbot: QtBot) -> None:
    """**Test steps:**

    * open the dialog, uncheck the Standard License's old text, and click *Update*
    * verify the dialog accepted, choosing CC BY's old text alone
    """
    dialog, _, _ = open_dialog(qtbot)
    toggle(dialog, OLD_ROW)

    with qtbot.waitSignal(dialog.accepted, timeout=TIMEOUT):
        QTest.mouseClick(button(dialog, QDialogButtonBox.StandardButton.Ok), Qt.MouseButton.LeftButton)

    assert dialog.chosen == (LicenseInstance("cc-by-4.0", CC, "cc-hash", CC_OLD.records),)


def test_cancel_rejects_and_stops_reading_samples(qtbot: QtBot) -> None:
    """**Test steps:**

    * open the dialog with a sample read that waits, and click *Cancel* while it does
    * verify the dialog rejected, and no sample was read past the one under way
    """
    release = threading.Event()
    reader = Mock(side_effect=lambda record, license_id: release.wait(5) and None)
    dialog = LicenseUpdateDialog(Mock(return_value=[OLD, CC_OLD]), reader)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: reader.call_count == 1, timeout=TIMEOUT)

    with qtbot.waitSignal(dialog.rejected, timeout=TIMEOUT):
        QTest.mouseClick(button(dialog, QDialogButtonBox.StandardButton.Cancel), Qt.MouseButton.LeftButton)
    release.set()
    qtbot.wait(100)

    assert reader.call_count == 1


def test_groups_that_cannot_be_found_show_nothing_to_update_and_are_logged(
    qtbot: QtBot, caplog: LogCaptureFixture
) -> None:
    """**Test steps:**

    * open the dialog with a loader that fails
    * verify the table is empty, *Update* not offered, and the failure logged
    """
    caplog.set_level(logging.ERROR, logger=MODULE)
    dialog = LicenseUpdateDialog(Mock(side_effect=RuntimeError("boom")), Mock())
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: "could not be found" in caplog.text, timeout=TIMEOUT)
    qtbot.wait(50)

    assert view(dialog).model().rowCount() == 0
    assert not button(dialog, QDialogButtonBox.StandardButton.Ok).isEnabled()
