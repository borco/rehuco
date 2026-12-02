"""Tests for TaskQueueWidget's Needs a Look toggle (#633): the table narrowed to the tasks that failed or finished not
clean, one narrowing at a time, and the toggle in the saved layout.

A sibling of ``test_task_queue_widget.py`` and ``test_task_queue_widget_saves.py``, whose rig and helpers it imports:
a scripted ``Mock(spec=TaskQueue)`` puts each row in the state a test names.
"""

import cbor2
from pytest import fixture
from pytestqt.qtbot import QtBot
from rehuco_agent.tasks.task_queue_widget import NEEDS_A_LOOK_STATE_KEY, TaskQueueWidget
from rehuco_core import SAVE_RECORD_KIND, JobState

from rehuco_agent_tests.tasks.test_task_queue_widget import (  # noqa: F401  # pylint: disable=unused-import
    Rig,
    fixture_queue,
    fixture_rig,
    fixture_scoped_logger,
    fixture_widget,
    ui_of,
    widget_row_count,
)
from rehuco_agent_tests.tasks.test_task_queue_widget_saves import (
    queue_dock_state,
    shown_labels,
)

EVERY_ROW = ["fine", "failed", "unclean", "running", "failed save"]
"""The rows :func:`rows` scripts, top to bottom."""


@fixture
def rows(rig: Rig, widget: TaskQueueWidget) -> None:
    """Script a row of each kind the toggle tells apart, and let the widget hear of them.

    :param rig: the rig.
    :param widget: the widget under test, attached before the rows arrive.
    """
    del widget
    rig.add("fine", JobState.DONE)
    rig.add("failed", JobState.FAILED, message="ValueError: nope")
    rig.add("unclean", JobState.DONE, clean=False)
    rig.add("running", JobState.RUNNING)
    rig.add("failed save", JobState.FAILED, message="OSError: full", kind=SAVE_RECORD_KIND)
    rig.settle()


def test_the_toggle_narrows_the_table_to_the_tasks_that_need_a_look_and_back(
    widget: TaskQueueWidget, rows: None
) -> None:
    """On, the table shows the failed and the unclean rows, a failed save left to the Pending Saves toggle; off, every
    row again.

    **Test steps:**

    * script every kind of row
    * check the Needs a Look toggle, and verify only the failed and the unclean rows are shown
    * uncheck it, and verify every row is back
    """
    del rows
    action = ui_of(widget).needs_a_look_action  # type: ignore[attr-defined]

    action.setChecked(True)
    assert shown_labels(widget) == ["failed", "unclean"]

    action.setChecked(False)
    assert shown_labels(widget) == EVERY_ROW
    assert widget_row_count(widget) == len(EVERY_ROW)


def test_show_needs_a_look_checks_the_toggle(widget: TaskQueueWidget, rows: None) -> None:
    """What the status bar's count asks for is the toggle itself, so the toolbar and the table agree.

    **Test steps:**

    * script every kind of row
    * call ``show_needs_a_look``
    * verify the toggle is checked and the table filtered
    """
    del rows

    widget.show_needs_a_look()

    assert ui_of(widget).needs_a_look_action.isChecked()  # type: ignore[attr-defined]
    assert shown_labels(widget) == ["failed", "unclean"]


def test_the_two_toggles_narrow_one_at_a_time(widget: TaskQueueWidget, rows: None) -> None:
    """Checking either toggle unchecks the other, and unchecking the one showing returns every row.

    **Test steps:**

    * script every kind of row and check Pending Saves, then Needs a Look
    * verify Pending Saves is unchecked and the table shows what needs a look
    * check Pending Saves again, then uncheck it
    * verify the table showed the saves, then every row
    """
    del rows
    ui = ui_of(widget)
    pending, look = ui.pending_saves_action, ui.needs_a_look_action  # type: ignore[attr-defined]

    pending.setChecked(True)
    look.setChecked(True)
    assert not pending.isChecked()
    assert shown_labels(widget) == ["failed", "unclean"]

    pending.setChecked(True)
    assert not look.isChecked()
    assert shown_labels(widget) == ["failed save"]

    pending.setChecked(False)
    assert shown_labels(widget) == EVERY_ROW


def test_the_toggle_rides_the_queue_dock_s_saved_state(
    queue_widget_pair: tuple[TaskQueueWidget, TaskQueueWidget],
) -> None:
    """Checked, the toggle is saved into the queue sub-dock's entry and comes back checked, alone.

    **Test steps:**

    * check the toggle in one shell and save its state
    * verify the queue entry carries only this toggle
    * restore it into a second shell
    * verify the restore succeeded, and the second shell's toggle is checked and Pending Saves is not
    """
    source, restored = queue_widget_pair
    ui_of(source).needs_a_look_action.setChecked(True)  # type: ignore[attr-defined]
    state = source.save_state()

    assert queue_dock_state(state) == cbor2.dumps({NEEDS_A_LOOK_STATE_KEY: True})
    assert restored.restore_state(state) is True
    assert ui_of(restored).needs_a_look_action.isChecked()  # type: ignore[attr-defined]
    assert not ui_of(restored).pending_saves_action.isChecked()  # type: ignore[attr-defined]


@fixture
def queue_widget_pair(queue: object, qtbot: QtBot) -> tuple[TaskQueueWidget, TaskQueueWidget]:
    """Two shells over the same scripted queue.

    :param queue: the scripted queue.
    :param qtbot: registers each for teardown.
    :returns: the two shells.
    """
    shells = (TaskQueueWidget(queue), TaskQueueWidget(queue))  # type: ignore[arg-type]
    for shell in shells:
        qtbot.addWidget(shell)
    return shells
