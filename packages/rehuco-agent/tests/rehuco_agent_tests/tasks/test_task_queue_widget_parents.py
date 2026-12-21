"""Tests for the Tasks dock over parents and their children (#767): the question a Clear asks when it takes tasks
waiting for the ones cleared, and Up and Down over a selected family.

A sibling of ``test_task_queue_widget.py``, which is past the size cap. The queue is real, since what a Clear takes
along is the engine's to say; its jobs fail or wait as a test needs. The dialog's ``exec`` records what it shows and
presses a button by its text.
"""

from collections.abc import Callable, Iterator
from pathlib import Path
from threading import Event
from typing import Final

from borco_core import Presence
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QPlainTextEdit, QPushButton
from pytest import fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.tasks.clear_tasks_dialog import ClearTasksDialog
from rehuco_agent.tasks.task_queue_widget import TaskQueueWidget
from rehuco_core import JobControl, JobFailed, JobState, TaskJobBase, TaskQueue

from rehuco_agent_tests.tasks.test_task_queue_widget import (  # noqa: F401  # pylint: disable=unused-import
    Rig,
    fixture_queue,
    fixture_rig,
    fixture_widget,
    select_rows,
    ui_of,
)
from rehuco_agent_tests.tasks.test_task_queue_widget_partials import (  # noqa: F401  # pylint: disable=unused-import
    add_move,
    answering,
    fixture_jobs,
)

TIMEOUT: Final = 10_000


class FailingJob(TaskJobBase):
    """A job that fails at once, so what waits for it stays waiting."""

    def __init__(self, label: str) -> None:
        super().__init__()
        self.label = label

    def run(self, control: JobControl) -> None:
        """Fail."""
        raise JobFailed("no")


class GatedJob(TaskJobBase):
    """A job that holds the worker until told to finish."""

    def __init__(self, label: str) -> None:
        super().__init__()
        self.label = label
        self.entered: Final = Event()
        self.proceed: Final = Event()

    def run(self, control: JobControl) -> None:
        """Signal entry, then wait to be released."""
        self.entered.set()
        self.proceed.wait(30)


# a record of what was shown, read by the tests, not an API
# pylint: disable-next=too-few-public-methods
class Shown:
    """The dialog as it was shown, and the button pressed on it.

    :param mocker: pytest-mock fixture.
    :param pressed: the text of the button to press.
    """

    def __init__(self, mocker: MockerFixture, pressed: str) -> None:
        self.messages: Final[list[str]] = []
        self.listings: Final[list[str]] = []
        self.defaults: Final[list[str]] = []
        self.buttons: Final[list[list[str]]] = []
        mocker.patch.object(ClearTasksDialog, "exec", new=self.__press(pressed))

    def __press(self, pressed: str) -> Callable[[QDialog], int]:
        def press(dialog: QDialog) -> int:
            ui = dialog._ClearTasksDialog__ui  # type: ignore[attr-defined]  # pylint: disable=protected-access
            self.messages.append(ui.message_label.text())
            edit = dialog.findChild(QPlainTextEdit)
            assert edit is not None
            self.listings.append(edit.toPlainText())
            buttons = {button.text(): button for button in dialog.findChildren(QPushButton)}
            self.buttons.append(sorted(buttons))
            self.defaults.append(next(text for text, button in buttons.items() if button.isDefault()))
            buttons[pressed].click()
            return 0

        return press


@fixture(name="live")
def fixture_live() -> Iterator[TaskQueue]:
    """A real queue, shut down when the test ends.

    :yields: the queue.
    """
    queue = TaskQueue()
    yield queue
    queue.shutdown()


def shown_widget(queue: TaskQueue, qtbot: QtBot) -> TaskQueueWidget:
    """A dock over ``queue``, holding its rows.

    :param queue: the queue.
    :param qtbot: pytest-qt fixture.
    :returns: the widget.
    """
    widget = TaskQueueWidget(queue)
    widget.attach()
    qtbot.addWidget(widget)
    qtbot.waitUntil(lambda: widget.model.rowCount() == len(queue.jobs()), timeout=TIMEOUT)
    return widget


def labels(queue: TaskQueue) -> list[str]:
    """The queue's labels, in order."""
    return [status.label for status in queue.jobs()]


def family(queue: TaskQueue, qtbot: QtBot) -> list[int]:
    """A failed parent, its child and that child's own, waiting.

    :param queue: the queue.
    :param qtbot: pytest-qt fixture.
    :returns: their serials.
    """
    parent = queue.enqueue(FailingJob("Import a"))
    child = queue.enqueue(FailingJob("Check a"), parent=parent)
    grandchild = queue.enqueue(FailingJob("Report a"), parent=child)
    qtbot.waitUntil(lambda: queue.jobs()[0].state is JobState.FAILED, timeout=TIMEOUT)
    return [parent, child, grandchild]


def test_clearing_a_failed_parent_lists_what_goes_with_it_and_cancel_deletes_nothing(
    live: TaskQueue, qtbot: QtBot, mocker: MockerFixture
) -> None:
    """The dialog names the parent and, set in below it, each task waiting; Cancel is the default and keeps them all.

    **Test steps:**

    * queue a parent that fails with a child and a grandchild, and an unrelated job; select the parent and press
      Clear, then Cancel
    * check the listing leaves the unrelated job out, the default button and that every row is still there
    """
    family(live, qtbot)
    live.enqueue(FailingJob("Lone"))
    qtbot.waitUntil(lambda: live.jobs()[-1].state is JobState.FAILED, timeout=TIMEOUT)
    widget = shown_widget(live, qtbot)
    shown = Shown(mocker, "Cancel")
    select_rows(widget, 0)

    ui_of(widget).clear_action.trigger()  # type: ignore[attr-defined]

    assert shown.listings == ["Import a\n    Check a\n        Report a"]
    assert "Clear 3 tasks?" in shown.messages[0]
    assert shown.defaults == ["Cancel"]
    assert shown.buttons == [["Cancel", "Clear"]]
    assert labels(live) == ["Import a", "Check a", "Report a", "Lone"]


def test_clearing_a_failed_parent_deletes_the_whole_family_when_confirmed(
    live: TaskQueue, qtbot: QtBot, mocker: MockerFixture
) -> None:
    """Confirmed, the parent goes and takes its children, and theirs.

    **Test steps:**

    * queue a parent that fails with a child and a grandchild, select the parent and press Clear, then Clear
    * check the queue is empty
    """
    family(live, qtbot)
    widget = shown_widget(live, qtbot)
    Shown(mocker, "Clear")
    select_rows(widget, 0)

    ui_of(widget).clear_action.trigger()  # type: ignore[attr-defined]

    assert not labels(live)


def test_clear_failed_jobs_asks_once_for_every_parent(live: TaskQueue, qtbot: QtBot, mocker: MockerFixture) -> None:
    """A sweep over two failed parents shows one dialog listing both families.

    **Test steps:**

    * queue two parents that fail, each with a child, and choose Clear failed jobs
    * check one dialog listed both, each with its child below it
    """
    first = live.enqueue(FailingJob("Import a"))
    second = live.enqueue(FailingJob("Import b"))
    live.enqueue(FailingJob("Check a"), parent=first)
    live.enqueue(FailingJob("Check b"), parent=second)
    qtbot.waitUntil(lambda: live.jobs()[1].state is JobState.FAILED, timeout=TIMEOUT)
    widget = shown_widget(live, qtbot)
    shown = Shown(mocker, "Clear")

    ui_of(widget).clear_failed_action.trigger()  # type: ignore[attr-defined]

    assert shown.listings == ["Import a\n    Check a\nImport b\n    Check b"]
    assert not labels(live)


def test_a_clear_that_takes_no_other_task_asks_nothing(live: TaskQueue, qtbot: QtBot, mocker: MockerFixture) -> None:
    """A failed job with nothing waiting, and a parent cleared together with its finished child, are removed at once.

    **Test steps:**

    * queue a failed job, and a failed parent whose child is canceled, and clear all finished jobs
    * check no dialog was shown and the queue is empty
    """
    live.enqueue(FailingJob("Lone"))
    parent = live.enqueue(FailingJob("Import a"))
    child = live.enqueue(FailingJob("Check a"), parent=parent)
    qtbot.waitUntil(lambda: live.jobs()[1].state is JobState.FAILED, timeout=TIMEOUT)
    live.cancel(child)
    widget = shown_widget(live, qtbot)
    shown = Shown(mocker, "Cancel")

    ui_of(widget).clear_all_action.trigger()  # type: ignore[attr-defined]

    assert not shown.listings
    assert not labels(live)


def test_a_clear_taking_a_partial_copy_and_waiting_tasks_asks_once(
    widget: TaskQueueWidget, rig: Rig, jobs: dict[int, object], mocker: MockerFixture, qtbot: QtBot
) -> None:
    """A move's partial copy and a parent's children are one question: the copy's buttons, the list, and refusing the
    default.

    **Test steps:**

    * script a failed move with a partial copy and a failed parent with a child, and clear the failed jobs
    * press Keep Partial Copy
    * check one dialog named the copy and listed the family, and every row was removed
    """
    place = Path("T:/Courses/Smith/Intro")
    add_move(rig, jobs, "Move x", JobState.FAILED, place)  # type: ignore[arg-type]
    parent = rig.add("Import a", JobState.FAILED)
    child = rig.add("Check a", JobState.QUEUED, parent=parent)
    rig.queue.removed_with.return_value = (child,)
    answering(mocker, {place: Presence.PRESENT})
    shown = Shown(mocker, "Keep Partial Copy")
    widget.model.attach_to(rig.queue)

    ui_of(widget).clear_failed_action.trigger()  # type: ignore[attr-defined]
    qtbot.waitUntil(lambda: rig.queue.remove.called, timeout=TIMEOUT)

    assert shown.listings == ["Move x\nImport a\n    Check a"]
    assert str(place) in shown.messages[0]
    assert shown.buttons == [["Don't Clear", "Keep Partial Copy", "Remove Partial Copy"]]
    assert shown.defaults == ["Don't Clear"]
    rig.queue.remove.assert_called_once_with(rig.serial("Move x"), parent)


def test_refusing_the_question_over_a_partial_copy_and_waiting_tasks_removes_nothing(
    widget: TaskQueueWidget, rig: Rig, jobs: dict[int, object], mocker: MockerFixture, qtbot: QtBot
) -> None:
    """Don't Clear keeps the rows, the copy and the waiting task.

    **Test steps:**

    * script a failed move with a partial copy and a failed parent with a child, clear the failed jobs, refuse
    * check nothing was removed
    """
    place = Path("T:/Courses/Smith/Intro")
    add_move(rig, jobs, "Move x", JobState.FAILED, place)  # type: ignore[arg-type]
    parent = rig.add("Import a", JobState.FAILED)
    rig.queue.removed_with.return_value = (rig.add("Check a", JobState.QUEUED, parent=parent),)
    answering(mocker, {place: Presence.PRESENT})
    shown = Shown(mocker, "Don't Clear")
    widget.model.attach_to(rig.queue)

    ui_of(widget).clear_failed_action.trigger()  # type: ignore[attr-defined]
    qtbot.waitUntil(lambda: bool(shown.listings), timeout=TIMEOUT)

    rig.queue.remove.assert_not_called()


def test_up_over_a_parent_and_its_children_keeps_their_order(live: TaskQueue, qtbot: QtBot) -> None:
    """Rows that travel with a selected parent are not moved again, which would reorder the siblings.

    **Test steps:**

    * hold the worker, queue another job and then a parent with two children, select the family and press Up
    * check the family moved above the other job, its children in the order they had
    """
    gate = GatedJob("Gate")
    live.enqueue(gate)
    assert gate.entered.wait(10)
    live.enqueue(FailingJob("Other"))
    parent = live.enqueue(FailingJob("Parent"))
    live.enqueue(FailingJob("First"), parent=parent)
    live.enqueue(FailingJob("Second"), parent=parent)
    widget = shown_widget(live, qtbot)
    select_rows(widget, 2, 3, 4)

    ui_of(widget).move_up_action.trigger()  # type: ignore[attr-defined]

    assert labels(live) == ["Gate", "Parent", "First", "Second", "Other"]
    gate.proceed.set()


def test_a_selected_child_of_an_unselected_parent_still_moves(live: TaskQueue, qtbot: QtBot) -> None:
    """A child selected without its parent is moved on its own, among its siblings.

    **Test steps:**

    * hold the worker, queue a parent with two children, select the second child and press Up
    * check it moved above the first
    """
    gate = GatedJob("Gate")
    live.enqueue(gate)
    assert gate.entered.wait(10)
    parent = live.enqueue(FailingJob("Parent"))
    live.enqueue(FailingJob("First"), parent=parent)
    live.enqueue(FailingJob("Second"), parent=parent)
    widget = shown_widget(live, qtbot)
    select_rows(widget, 3)

    ui_of(widget).move_up_action.trigger()  # type: ignore[attr-defined]

    assert labels(live) == ["Gate", "Parent", "Second", "First"]
    gate.proceed.set()


def test_up_on_two_rows_below_the_running_one_keeps_their_order(live: TaskQueue, qtbot: QtBot) -> None:
    """The first row cannot move above the running one, and the second does not take its place (#773).

    **Test steps:**

    * hold the worker, queue two jobs, select both and press Up
    * check the order is unchanged
    """
    gate = GatedJob("Gate")
    live.enqueue(gate)
    assert gate.entered.wait(10)
    live.enqueue(FailingJob("First"))
    live.enqueue(FailingJob("Second"))
    widget = shown_widget(live, qtbot)
    select_rows(widget, 1, 2)

    ui_of(widget).move_up_action.trigger()  # type: ignore[attr-defined]

    assert labels(live) == ["Gate", "First", "Second"]
    gate.proceed.set()


def test_down_on_two_rows_at_the_bottom_keeps_their_order(live: TaskQueue, qtbot: QtBot) -> None:
    """The last row cannot move down, and the one above it does not take its place (#773).

    **Test steps:**

    * hold the worker, queue two jobs, select both and press Down
    * check the order is unchanged
    """
    gate = GatedJob("Gate")
    live.enqueue(gate)
    assert gate.entered.wait(10)
    live.enqueue(FailingJob("First"))
    live.enqueue(FailingJob("Second"))
    widget = shown_widget(live, qtbot)
    select_rows(widget, 1, 2)

    ui_of(widget).move_down_action.trigger()  # type: ignore[attr-defined]

    assert labels(live) == ["Gate", "First", "Second"]
    gate.proceed.set()


def test_up_on_two_children_right_below_their_parent_keeps_their_order(live: TaskQueue, qtbot: QtBot) -> None:
    """The first child stops below its unselected parent, and the second stays behind it (#773).

    **Test steps:**

    * hold the worker, queue a parent with two children, select both children and press Up
    * check the order is unchanged
    """
    gate = GatedJob("Gate")
    live.enqueue(gate)
    assert gate.entered.wait(10)
    parent = live.enqueue(FailingJob("Parent"))
    live.enqueue(FailingJob("First"), parent=parent)
    live.enqueue(FailingJob("Second"), parent=parent)
    widget = shown_widget(live, qtbot)
    select_rows(widget, 2, 3)

    ui_of(widget).move_up_action.trigger()  # type: ignore[attr-defined]

    assert labels(live) == ["Gate", "Parent", "First", "Second"]
    gate.proceed.set()


def test_up_moves_the_rows_that_can_and_keeps_those_pressed_against_the_one_that_cannot(
    live: TaskQueue, qtbot: QtBot
) -> None:
    """A selection split by an unselected row moves where it can, in order (#773).

    **Test steps:**

    * hold the worker, queue four jobs, select the first, second and fourth and press Up
    * check the first two stayed, and the fourth moved above the third
    """
    gate = GatedJob("Gate")
    live.enqueue(gate)
    assert gate.entered.wait(10)
    for name in ("A", "B", "C", "D"):
        live.enqueue(FailingJob(name))
    widget = shown_widget(live, qtbot)
    select_rows(widget, 1, 2, 4)

    ui_of(widget).move_up_action.trigger()  # type: ignore[attr-defined]

    assert labels(live) == ["Gate", "A", "B", "D", "C"]
    gate.proceed.set()


def test_down_on_a_family_above_a_row_at_the_bottom_keeps_their_order(live: TaskQueue, qtbot: QtBot) -> None:
    """The last row cannot move down, and the family above it does not go past it (#773).

    **Test steps:**

    * hold the worker, queue a parent with two children and then another job, select the parent and that job, press Down
    * check the order is unchanged
    """
    gate = GatedJob("Gate")
    live.enqueue(gate)
    assert gate.entered.wait(10)
    parent = live.enqueue(FailingJob("Parent"))
    live.enqueue(FailingJob("First"), parent=parent)
    live.enqueue(FailingJob("Second"), parent=parent)
    live.enqueue(FailingJob("Other"))
    widget = shown_widget(live, qtbot)
    select_rows(widget, 1, 4)

    ui_of(widget).move_down_action.trigger()  # type: ignore[attr-defined]

    assert labels(live) == ["Gate", "Parent", "First", "Second", "Other"]
    gate.proceed.set()


def test_up_on_a_row_below_a_family_that_cannot_move_keeps_their_order(live: TaskQueue, qtbot: QtBot) -> None:
    """A family stopped below the running row keeps the selected row below it out of its children (#773).

    **Test steps:**

    * hold the worker, queue a parent with two children and then another job, select the parent and that job, press Up
    * check the order is unchanged
    """
    gate = GatedJob("Gate")
    live.enqueue(gate)
    assert gate.entered.wait(10)
    parent = live.enqueue(FailingJob("Parent"))
    live.enqueue(FailingJob("First"), parent=parent)
    live.enqueue(FailingJob("Second"), parent=parent)
    live.enqueue(FailingJob("Other"))
    widget = shown_widget(live, qtbot)
    select_rows(widget, 1, 4)

    ui_of(widget).move_up_action.trigger()  # type: ignore[attr-defined]

    assert labels(live) == ["Gate", "Parent", "First", "Second", "Other"]
    gate.proceed.set()


def test_down_on_a_family_moves_it_below_the_next_row(live: TaskQueue, qtbot: QtBot) -> None:
    """A family free to move down still does, whole.

    **Test steps:**

    * hold the worker, queue a parent with two children and then another job, select the parent and press Down
    * check the family is below the other job, its children in the order they had
    """
    gate = GatedJob("Gate")
    live.enqueue(gate)
    assert gate.entered.wait(10)
    parent = live.enqueue(FailingJob("Parent"))
    live.enqueue(FailingJob("First"), parent=parent)
    live.enqueue(FailingJob("Second"), parent=parent)
    live.enqueue(FailingJob("Other"))
    widget = shown_widget(live, qtbot)
    select_rows(widget, 1)

    ui_of(widget).move_down_action.trigger()  # type: ignore[attr-defined]

    assert labels(live) == ["Gate", "Other", "Parent", "First", "Second"]
    gate.proceed.set()


@mark.parametrize("key", [Qt.Key.Key_Return, Qt.Key.Key_Escape])
def test_enter_and_escape_delete_nothing(qtbot: QtBot, key: Qt.Key) -> None:
    """The dialog opens with Cancel holding the focus, so a key pressed without reading it keeps every task.

    **Test steps:**

    * show the dialog, and press Enter or Escape on whatever has the focus
    * check it answered that nothing is to be deleted
    """
    dialog = ClearTasksDialog("Clear 2 tasks?", "Import a\n    Check a", ["Clear"])
    qtbot.addWidget(dialog)
    pressed: list[str] = []

    stuck: list[bool] = []

    def press() -> None:
        # the dialog's own focus widget: whether the window is active is the desktop's say, not the dialog's
        focused = dialog.focusWidget()
        if isinstance(focused, QPushButton):
            pressed.append(focused.text())
            QTest.keyClick(focused, key)

    def give_up() -> None:
        stuck.append(True)
        dialog.reject()

    QTimer.singleShot(0, press)
    # a dialog the key did not close would hang the run rather than fail it
    watchdog = QTimer(dialog)
    watchdog.setSingleShot(True)
    watchdog.timeout.connect(give_up)
    watchdog.start(TIMEOUT)

    assert dialog.choose() is None
    assert pressed == ["Cancel"]
    assert not stuck
