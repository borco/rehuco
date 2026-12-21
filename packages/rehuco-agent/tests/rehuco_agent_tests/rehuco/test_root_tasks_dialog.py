"""Tests for the question asked before a root with tasks changes: ``RootTasksDialog`` and the table it lists them in
(#772). Driven by real clicks and keys; the settings are a mock."""

from typing import Any, Final

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QPushButton, QTableView, QWidget
from pytest import fixture, mark, param
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.fields.colors import LIBRARY_TASK_COLOR, MOVE_TASK_COLOR, SCAN_TASK_COLOR
from rehuco_agent.rehuco.root_tasks_dialog import TASKS_NOTE, RootTasksDialog
from rehuco_agent.rehuco.root_tasks_table_model import RootTasksColumn, RootTasksTableModel
from rehuco_agent.tasks.task_queue_model import TaskQueueModel, state_text
from rehuco_agent.tasks.task_state_delegate import TaskStateDelegate
from rehuco_core import (
    BUCKET_REBALANCE_KIND,
    RECORD_MOVE_KIND,
    REHUDB_CLEAR_ROOT_KIND,
    REHUDB_SCAN_KIND,
    JobState,
    JobStatus,
    RootChange,
    RootTask,
)

CHECKED: Final = Qt.CheckState.Checked
UNCHECKED: Final = Qt.CheckState.Unchecked


# pylint: disable-next=too-many-arguments,too-many-positional-arguments
def task(
    serial: int, label: str, kind: str, change: RootChange, state: JobState = JobState.QUEUED, parent: int | None = None
) -> RootTask:
    """One task as the queue would hand it.

    :param serial: its row's number.
    :param label: its label.
    :param kind: its kind.
    :param change: what it says of the change.
    :param state: its state.
    :param parent: the row it waits for.
    :returns: the task.
    """
    return RootTask(JobStatus(serial, label, state, kind=kind, parent=parent), change)


MOVE: Final = task(1, "Move to Tutorials: Foo", RECORD_MOVE_KIND, RootChange.KEEP)
CLEAR: Final = task(2, "Clear root - Tutorials", REHUDB_CLEAR_ROOT_KIND, RootChange.CANCEL, JobState.RUNNING)
SCAN: Final = task(3, "Scan - Tutorials", REHUDB_SCAN_KIND, RootChange.CANCEL, parent=2)
BALANCE: Final = task(4, "Balance buckets - Tutorials", BUCKET_REBALANCE_KIND, RootChange.KEEP, JobState.WAITING)
TASKS: Final = (MOVE, CLEAR, SCAN, BALANCE)


@fixture(name="settings", autouse=True)
def fixture_settings(mocker: MockerFixture) -> Any:
    """Stand in for the settings, keeping what is written to them, so no geometry touches a real file.

    :param mocker: pytest-mock fixture.
    :returns: what was saved, by key.
    """
    saved: dict[str, Any] = {}
    settings = mocker.MagicMock()
    settings.value.side_effect = lambda key, default=None, type=None: saved.get(key, default)  # noqa: A002
    settings.setValue.side_effect = saved.__setitem__
    mocker.patch("rehuco_agent.rehuco.root_tasks_dialog.persistent_settings", return_value=settings)
    return saved


@fixture(name="dialog")
def fixture_dialog(qtbot: QtBot) -> RootTasksDialog:
    """The dialog over the four tasks, shown.

    :param qtbot: pytest-qt fixture.
    :returns: the dialog.
    """
    dialog = RootTasksDialog("Remove Root", "Remove it?", "Remove", TASKS)
    qtbot.addWidget(dialog)
    dialog.show()
    return dialog


def table_of(dialog: QDialog) -> QTableView:
    """The dialog's table.

    :param dialog: the dialog.
    :returns: its table.
    """
    table = dialog.findChild(QTableView, "tasks_table_view")
    assert isinstance(table, QTableView)
    return table


def button_of(dialog: QDialog, text: str) -> QPushButton:
    """One of the dialog's buttons.

    :param dialog: the dialog.
    :param text: what it reads.
    :returns: the button.
    """
    return next(button for button in dialog.findChildren(QPushButton) if button.text() == text)


def click_tick(qtbot: QtBot, dialog: QDialog, row: int) -> None:
    """Click a row's box in the Keep column.

    :param qtbot: pytest-qt fixture.
    :param dialog: the dialog.
    :param row: the row.
    """
    table = table_of(dialog)
    cell = table.visualRect(table.model().index(row, RootTasksColumn.STAYS))
    qtbot.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(cell.left() + 10, cell.center().y()))


def ticks(dialog: QDialog) -> list[Any]:
    """Every row's tick.

    :param dialog: the dialog.
    :returns: the check states, in order.
    """
    model = table_of(dialog).model()
    return [
        model.index(row, RootTasksColumn.STAYS).data(Qt.ItemDataRole.CheckStateRole) for row in range(model.rowCount())
    ]


# region The table
def test_the_tasks_are_one_list_in_the_queues_order_ticked_as_each_says(dialog: RootTasksDialog) -> None:
    """One flat table under one question: a task that stays by itself is ticked, one that goes is not.

    **Test steps:**

    * show the four tasks
    * verify the question with what the ticks mean, the labels in order, the child set in, and the ticks
    """
    label = dialog.findChild(QLabel, "message_label")
    assert label is not None
    assert label.text() == f"Remove it?\n\n{TASKS_NOTE}"
    model = table_of(dialog).model()
    headers = [model.headerData(column, Qt.Orientation.Horizontal) for column in RootTasksColumn]
    assert headers == ["Keep", "State", "Kind", "Task"]
    shown = [model.index(row, RootTasksColumn.TASK).data() for row in range(model.rowCount())]
    assert shown == [MOVE.status.label, CLEAR.status.label, f"    {SCAN.status.label}", BALANCE.status.label]
    assert ticks(dialog) == [CHECKED, UNCHECKED, UNCHECKED, CHECKED]
    assert dialog.answer.kept == {1, 4}
    assert dialog.answer.dropped == {2, 3}


def test_the_three_kinds_of_task_are_told_apart_by_name_and_tint(dialog: RootTasksDialog) -> None:
    """The Kind column says Move, Scan or Library work, each on a tint of its own.

    **Test steps:**

    * read the Kind cells
    * verify the names and the tints' colors
    """
    model = table_of(dialog).model()
    cells = [model.index(row, RootTasksColumn.KIND) for row in range(model.rowCount())]

    assert [cell.data() for cell in cells] == ["Move", "Scan", "Scan", "Library work"]
    tints = [cell.data(Qt.ItemDataRole.BackgroundRole).color().name() for cell in cells]
    colors = [MOVE_TASK_COLOR, SCAN_TASK_COLOR, SCAN_TASK_COLOR, LIBRARY_TASK_COLOR]
    assert tints == [color.lower() for color in colors]


def test_a_tasks_state_is_the_tasks_docks_own_icon_and_words(dialog: RootTasksDialog) -> None:
    """The State column is drawn by the Tasks dock's delegate, off the same status, and its tooltip says the state.

    **Test steps:**

    * verify the column's delegate, the status each cell hands it and its tooltip
    """
    table = table_of(dialog)
    assert isinstance(table.itemDelegateForColumn(RootTasksColumn.STATE), TaskStateDelegate)
    for row, each in enumerate(TASKS):
        cell = table.model().index(row, RootTasksColumn.STATE)
        assert cell.data(TaskQueueModel.Roles.STATUS) == each.status
        assert cell.data(Qt.ItemDataRole.ToolTipRole) == state_text(each.status)


def test_a_click_on_a_tick_changes_that_task_alone(qtbot: QtBot, dialog: RootTasksDialog) -> None:
    """Ticks are what the user makes them, whatever each task said.

    **Test steps:**

    * untick the move, and click the balance twice
    * verify only the move changed
    """
    click_tick(qtbot, dialog, 0)
    click_tick(qtbot, dialog, 3)
    click_tick(qtbot, dialog, 3)

    assert ticks(dialog) == [UNCHECKED, UNCHECKED, UNCHECKED, CHECKED]
    assert dialog.answer.kept == {4}


def test_a_scan_shares_the_tick_of_the_clear_it_waits_for(qtbot: QtBot, dialog: RootTasksDialog) -> None:
    """The scan could never run without its clear, so it takes no tick of its own and follows the clear's.

    **Test steps:**

    * click the scan's box, and verify nothing changed
    * click the clear's, and verify both are ticked
    """
    click_tick(qtbot, dialog, 2)
    assert ticks(dialog) == [CHECKED, UNCHECKED, UNCHECKED, CHECKED]

    click_tick(qtbot, dialog, 1)

    assert ticks(dialog) == [CHECKED, CHECKED, CHECKED, CHECKED]
    assert dialog.answer.kept == {1, 2, 3, 4}


def test_the_keyboard_ticks_the_current_row(qtbot: QtBot, dialog: RootTasksDialog) -> None:
    """The table starts at the first box, Space changes it, and the arrows move on to the next.

    **Test steps:**

    * give the table the focus, press Space, then Down and Space
    * verify the first two rows' ticks changed
    """
    table = table_of(dialog)
    table.setFocus()

    qtbot.keyClick(table, Qt.Key.Key_Space)
    qtbot.keyClick(table, Qt.Key.Key_Down)
    qtbot.keyClick(table, Qt.Key.Key_Space)

    assert ticks(dialog) == [UNCHECKED, CHECKED, CHECKED, CHECKED]


def test_the_model_answers_nothing_it_was_not_asked_for() -> None:
    """The cells and roles without a value say so, and no value but a tick is taken.

    **Test steps:**

    * read an invalid cell, a vertical header, and roles no column answers
    * set a value under another role, and the tick a row already has
    * verify each is refused
    """
    model = RootTasksTableModel(TASKS)
    first = model.index(0, RootTasksColumn.STAYS)

    assert model.data(model.index(-1, -1)) is None
    assert model.headerData(0, Qt.Orientation.Vertical) is None
    assert first.data() is None
    assert model.index(0, RootTasksColumn.KIND).data(Qt.ItemDataRole.DecorationRole) is None
    assert model.index(0, RootTasksColumn.TASK).data(Qt.ItemDataRole.ToolTipRole) == MOVE.status.label
    assert model.rowCount(first) == model.columnCount(first) == 0
    assert not model.setData(first, UNCHECKED, Qt.ItemDataRole.EditRole)
    assert not model.setData(first, CHECKED, Qt.ItemDataRole.CheckStateRole)


# endregion


# region How it closes
def test_refusing_is_the_default(dialog: RootTasksDialog) -> None:
    """Enter pressed without looking changes nothing.

    **Test steps:**

    * verify Cancel is the default button and the one that goes ahead is not
    """
    assert button_of(dialog, "Cancel").isDefault()
    assert not button_of(dialog, "Remove").isDefault()
    assert not button_of(dialog, "Remove").autoDefault()


@mark.parametrize("way", [param(way, id=way) for way in ("Remove", "Cancel", "Escape", "close")])
def test_the_size_is_kept_however_the_dialog_closes(
    qtbot: QtBot, dialog: RootTasksDialog, settings: dict[str, Any], way: str
) -> None:
    """A size chosen once is the next dialog's, one that was refused included.

    **Test steps:**

    * resize the dialog and close it: by either button, by Escape, by the window's own button
    * open another, and verify it has the size
    """
    dialog.resize(700, 333)
    if way == "Escape":
        qtbot.keyClick(dialog, Qt.Key.Key_Escape)
    elif way == "close":
        dialog.close()
    else:
        qtbot.mouseClick(button_of(dialog, way), Qt.MouseButton.LeftButton)
    assert not dialog.isVisible()
    assert dialog.result() == (QDialog.DialogCode.Accepted if way == "Remove" else QDialog.DialogCode.Rejected)
    assert settings

    again = RootTasksDialog("Remove Root", "Remove it?", "Remove", TASKS)
    qtbot.addWidget(again)

    assert (again.width(), again.height()) == (700, 333)


@mark.parametrize(("button", "kept"), [param("Change", {4}, id="change"), param("Cancel", None, id="cancel")])
def test_choose_answers_the_ticks_only_when_told_to_go_ahead(qtbot: QtBot, button: str, kept: set[int] | None) -> None:
    """The modal hands back what was ticked at the moment of going ahead, and nothing when refused.

    **Test steps:**

    * open the dialog, untick the move and press a button
    * verify the answer
    """
    owner = QWidget()
    qtbot.addWidget(owner)

    def press() -> None:
        dialog = QApplication.activeModalWidget()
        assert isinstance(dialog, RootTasksDialog)
        click_tick(qtbot, dialog, 0)
        qtbot.mouseClick(button_of(dialog, button), Qt.MouseButton.LeftButton)

    QTimer.singleShot(0, press)
    answer = RootTasksDialog.choose("Change Location", "Point it there?", "Change", TASKS, owner)

    assert (None if answer is None else answer.kept) == kept


# endregion
