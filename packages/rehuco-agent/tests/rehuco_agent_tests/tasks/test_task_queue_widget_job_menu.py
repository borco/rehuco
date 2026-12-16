"""Tests for one job reached from outside the Tasks dock (#741): its row revealed there, and its menu shown elsewhere.

A sibling of ``test_task_queue_widget.py``, which is past the size cap: its rig, fixtures and helpers are imported by
name. The menu is a real one, popped up over a widget of the test's own, and its entries are triggered.
"""

from dataclasses import fields
from pathlib import Path
from typing import Any, Final
from unittest.mock import Mock, create_autospec

from borco_pyside.file_browser import FILE_BROWSER_NAME
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu, QMessageBox, QWidget
from pytest import fixture, mark, param
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.tasks import task_queue_widget as widget_module
from rehuco_agent.tasks.job_verbs import JobVerbs
from rehuco_agent.tasks.partial_copy_question import GiveUp, PartialCopyQuestion
from rehuco_agent.tasks.task_queue_widget import TaskQueueWidget
from rehuco_core import SAVE_RECORD_KIND, JobState, JobStatus, MoveRecordJob, StopRequest

from rehuco_agent_tests.tasks.test_task_queue_widget import (  # noqa: F401  # pylint: disable=unused-import
    QUESTION,
    Rig,
    fixture_queue,
    fixture_rig,
    fixture_widget,
    log_dock_of,
    select_rows,
    ui_of,
)

ORIGIN: Final = Path("T:/Courses/Old/Intro/info.rehu")
LANDING: Final = Path("E:/Courses/Smith/Intro")
SOURCE_TEXT: Final = f"Show Move Source in {FILE_BROWSER_NAME}"
DESTINATION_TEXT: Final = f"Show Move Destination in {FILE_BROWSER_NAME}"


@fixture(name="over")
def fixture_over(qtbot: QtBot) -> QWidget:
    """The widget the menu is shown over, as a path row's button is.

    :param qtbot: pytest-qt fixture.
    :returns: it, shown.
    """
    over = QWidget()
    qtbot.addWidget(over)
    over.show()
    return over


@fixture(name="show_task")
def fixture_show_task() -> Mock:
    """What *Show in Tasks* calls.

    :returns: the stand-in.
    """
    return Mock()


def selected(widget: TaskQueueWidget) -> list[int]:
    """The serials the dock has selected.

    :param widget: the dock.
    :returns: them, in row order.
    """
    return widget._TaskQueueWidget__selected_serials()  # type: ignore[attr-defined]  # pylint: disable=protected-access


def open_menu(widget: TaskQueueWidget, serial: int, over: QWidget, show_task: Mock) -> dict[str, QAction]:
    """Show a job's menu.

    :param widget: the dock.
    :param serial: the job.
    :param over: the widget it is shown over.
    :param show_task: what *Show in Tasks* calls.
    :returns: its entries by text, in order; none when no menu was shown.
    """
    widget.show_job_menu(serial, QPoint(5, 5), over, show_task)
    menus = over.findChildren(QMenu)
    if not menus:
        return {}
    (menu,) = menus
    assert menu.isVisible()
    return {action.text(): action for action in menu.actions() if not action.isSeparator()}


# region what applies to a row


@mark.parametrize(
    ("status", "verbs"),
    [
        param(JobStatus(1, "", JobState.QUEUED), {"pause", "cancel"}, id="queued"),
        param(JobStatus(1, "", JobState.RUNNING), {"pause", "cancel"}, id="running"),
        param(
            JobStatus(1, "", JobState.RUNNING, stop_requested=StopRequest.PAUSE),
            {"pause", "resume", "cancel"},
            id="pausing",
        ),
        param(JobStatus(1, "", JobState.PAUSED), {"resume", "cancel"}, id="paused"),
        param(JobStatus(1, "", JobState.WAITING), {"pause", "resume", "try_now", "cancel"}, id="waiting"),
        param(JobStatus(1, "", JobState.FAILED), {"retry", "clear"}, id="failed"),
        param(JobStatus(1, "", JobState.CANCELED), {"retry", "clear"}, id="canceled"),
        param(JobStatus(1, "", JobState.DONE), {"clear"}, id="done"),
        param(
            JobStatus(1, "", JobState.WAITING, kind=SAVE_RECORD_KIND),
            {"pause", "resume", "try_now", "cancel", "clear"},
            id="a save not landed",
        ),
        param(JobStatus(1, "", JobState.RUNNING, cancelable=False), {"pause"}, id="past the point"),
        param(JobStatus(1, "", JobState.PAUSED, cancelable=False), {"resume"}, id="paused past the point"),
    ],
)
def test_what_applies_to_a_row(status: JobStatus, verbs: set[str]) -> None:
    """One rule for the dock's controls and for a job's menu.

    **Test steps:**

    * ask what applies to a row in each state
    * check exactly those do
    """
    found = JobVerbs.over([status])

    assert {field.name for field in fields(found) if getattr(found, field.name)} == verbs


@mark.parametrize(("other", "cancel"), [(JobState.QUEUED, True), (JobState.DONE, False)])
def test_cancel_applies_while_any_row_takes_one(other: JobState, cancel: bool) -> None:
    """A move past its point of no return beside another job: Cancel is for the other, if it is not over (#742).

    **Test steps:**

    * ask what applies to such a move and a job in each state
    * check whether Cancel does
    """
    past = JobStatus(1, "", JobState.RUNNING, cancelable=False)

    assert JobVerbs.over([past, JobStatus(2, "", other)]).cancel is cancel


def test_nothing_applies_to_no_rows() -> None:
    """No selection, nothing to do.

    **Test steps:**

    * ask what applies to no rows
    * check nothing does
    """
    assert JobVerbs.over([]) == JobVerbs(False, False, False, False, False, False)


# endregion
# region reveal


def test_a_job_is_selected_and_made_current(widget: TaskQueueWidget, rig: Rig) -> None:
    """The row alone is selected, current and on screen.

    **Test steps:**

    * fill the queue past the view's height, select the first row, and reveal the last
    * check it alone is selected, is the current row, and is inside the viewport
    """
    for number in range(60):
        rig.add(f"job {number}", JobState.QUEUED)
    rig.settle()
    widget.resize(600, 300)
    widget.show()
    select_rows(widget, 0)
    view = ui_of(widget).task_view  # type: ignore[attr-defined]

    widget.reveal_job(rig.serial("job 59"))

    assert selected(widget) == [rig.serial("job 59")]
    assert view.currentIndex().row() == 59
    assert view.viewport().rect().intersects(view.visualRect(view.currentIndex()))


@mark.parametrize("toggle", ["pending_saves_action", "needs_a_look_action"])
def test_a_filter_hiding_the_job_is_switched_off(widget: TaskQueueWidget, rig: Rig, toggle: str) -> None:
    """A click on the button always ends at the job.

    **Test steps:**

    * narrow the table so that a queued move is hidden, and reveal it
    * check the toggle is off and the row selected
    """
    rig.add("move", JobState.QUEUED)
    rig.settle()
    action = getattr(ui_of(widget), toggle)
    action.setChecked(True)

    widget.reveal_job(rig.serial("move"))

    assert not action.isChecked()
    assert selected(widget) == rig.serials("move")


def test_a_filter_showing_the_job_is_kept(widget: TaskQueueWidget, rig: Rig) -> None:
    """The reader's own view is left alone when it does not stand in the way.

    **Test steps:**

    * narrow the table to what needs a look, a failed move among it, and reveal that
    * check the toggle stays, and the right row of the narrowed table is selected
    """
    rig.add("queued", JobState.QUEUED)
    rig.add("failed", JobState.FAILED)
    rig.settle()
    action = ui_of(widget).needs_a_look_action  # type: ignore[attr-defined]
    action.setChecked(True)

    widget.reveal_job(rig.serial("failed"))

    assert action.isChecked()
    assert selected(widget) == rig.serials("failed")


def test_a_maximized_log_gives_the_table_back(widget: TaskQueueWidget, rig: Rig) -> None:
    """A row selected behind a maximized Log would show nothing.

    **Test steps:**

    * maximize the Log sub-dock and reveal a job
    * check nothing is maximized any more and the row is selected
    """
    rig.add("move", JobState.QUEUED)
    rig.settle()
    widget.show()
    handler = widget._TaskQueueWidget__maximize_handler  # type: ignore[attr-defined]  # pylint: disable=protected-access
    handler.maximize(log_dock_of(widget))
    assert handler.maximized_dock is log_dock_of(widget)

    widget.reveal_job(rig.serial("move"))

    assert handler.maximized_dock is None
    assert selected(widget) == rig.serials("move")


def test_a_job_gone_from_the_queue_changes_nothing(widget: TaskQueueWidget, rig: Rig) -> None:
    """A button clicked as its row was cleared leaves the dock as it was.

    **Test steps:**

    * select a row with a filter on, and reveal a serial the queue does not have
    * check the filter and the selection stand
    """
    rig.add("failed", JobState.FAILED)
    rig.settle()
    action = ui_of(widget).needs_a_look_action  # type: ignore[attr-defined]
    action.setChecked(True)
    select_rows(widget, 0)

    widget.reveal_job(999)

    assert action.isChecked()
    assert selected(widget) == rig.serials("failed")


# endregion
# region the menu


@mark.parametrize(
    ("state", "resume", "enabled"),
    [
        param(JobState.QUEUED, "Resume", {"Pause", "Cancel"}, id="queued"),
        param(JobState.PAUSED, "Resume", {"Resume", "Cancel"}, id="paused"),
        param(JobState.WAITING, "Try Now", {"Pause", "Try Now", "Cancel"}, id="waiting"),
        param(JobState.FAILED, "Resume", {"Retry", "Clear job"}, id="failed"),
    ],
)
def test_the_menu_offers_what_the_dock_would(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    widget: TaskQueueWidget,
    rig: Rig,
    over: QWidget,
    show_task: Mock,
    state: JobState,
    resume: str,
    enabled: set[str],
) -> None:
    """Show in Tasks first and the default, then the dock's own verbs, enabled by its own rule.

    **Test steps:**

    * open the menu of a job in each state
    * check the entries, their order, the default one, and which are enabled
    """
    serial = rig.add("move", state)
    rig.settle()

    entries = open_menu(widget, serial, over, show_task)

    assert list(entries) == ["Show in Tasks", "Pause", resume, "Cancel", "Retry", "Clear job"]
    assert over.findChildren(QMenu)[0].defaultAction() is entries["Show in Tasks"]
    assert {text for text, action in entries.items() if action.isEnabled()} == enabled | {"Show in Tasks"}


@mark.parametrize(
    ("state", "entry", "call"),
    [
        param(JobState.RUNNING, "Pause", "pause_job", id="pause"),
        param(JobState.PAUSED, "Resume", "resume_job", id="resume"),
        param(JobState.WAITING, "Try Now", "resume_job", id="try now"),
        param(JobState.FAILED, "Retry", "retry", id="retry"),
        param(JobState.CANCELED, "Clear job", "remove", id="clear"),
    ],
)
def test_an_entry_acts_on_its_job_and_not_on_the_selection(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    widget: TaskQueueWidget,
    rig: Rig,
    over: QWidget,
    show_task: Mock,
    state: JobState,
    entry: str,
    call: str,
) -> None:
    """The dock's selection is neither used nor changed.

    **Test steps:**

    * select one job in the dock and choose an entry of another's menu
    * check the queue was asked about that other alone, and the selection stands
    """
    rig.add("selected", state)
    serial = rig.add("move", state)
    rig.settle()
    select_rows(widget, 0)

    open_menu(widget, serial, over, show_task)[entry].trigger()

    getattr(rig.queue, call).assert_called_once_with(serial)
    assert selected(widget) == rig.serials("selected")
    show_task.assert_not_called()


def test_show_in_tasks_is_the_clicks_own_way(widget: TaskQueueWidget, rig: Rig, over: QWidget, show_task: Mock) -> None:
    """The first entry does what a click on the button does.

    **Test steps:**

    * choose it
    * check the job was asked to be shown
    """
    serial = rig.add("move", JobState.QUEUED)
    rig.settle()

    open_menu(widget, serial, over, show_task)["Show in Tasks"].trigger()

    show_task.assert_called_once_with(serial)


@mark.parametrize("answer", [QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No])
def test_cancel_asks_over_the_button(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    widget: TaskQueueWidget,
    rig: Rig,
    over: QWidget,
    show_task: Mock,
    mocker: MockerFixture,
    answer: QMessageBox.StandardButton,
) -> None:
    """The dock's own question, over the widget the menu was opened from, the dock being perhaps closed.

    **Test steps:**

    * choose Cancel, and answer each way
    * check the question's parent, and that only a Yes cancels
    """
    serial = rig.add("move", JobState.RUNNING)
    rig.settle()
    question = mocker.patch(QUESTION, return_value=answer)

    open_menu(widget, serial, over, show_task)["Cancel"].trigger()

    assert question.call_args.args[:3] == (over, "Cancel", "Cancel this job?")
    assert rig.queue.cancel.called is (answer is QMessageBox.StandardButton.Yes)


def test_a_partial_copy_is_asked_about_over_the_button(
    widget: TaskQueueWidget, rig: Rig, over: QWidget, show_task: Mock, mocker: MockerFixture
) -> None:
    """The question about a partial copy is handed the same parent, for Cancel and for Clear.

    **Test steps:**

    * have the partial copies' question take over, and choose Cancel, then Clear
    * check what it was asked, and that the queue was left to it
    """
    ask = mocker.patch.object(PartialCopyQuestion, "ask", return_value=True)
    running, failed = rig.add("running", JobState.RUNNING), rig.add("failed", JobState.FAILED)
    rig.settle()

    open_menu(widget, running, over, show_task)["Cancel"].trigger()
    ask.assert_called_once_with(GiveUp.CANCEL, [running], over)
    other = QWidget(over)
    open_menu(widget, failed, other, show_task)["Clear job"].trigger()

    ask.assert_called_with(GiveUp.CLEAR, [failed], other)
    rig.queue.cancel.assert_not_called()
    rig.queue.remove.assert_not_called()


@mark.parametrize("gone", [True, False])
def test_an_entry_that_no_longer_applies_does_nothing(
    widget: TaskQueueWidget, rig: Rig, over: QWidget, show_task: Mock, gone: bool
) -> None:
    """The job goes on while the menu is open.

    **Test steps:**

    * open a running job's menu, have the job end or its row go, and choose Pause
    * check the queue was asked nothing
    """
    serial = rig.add("move", JobState.RUNNING)
    rig.settle()
    entries = open_menu(widget, serial, over, show_task)
    if gone:
        rig.statuses.clear()
    else:
        rig.set_state("move", JobState.DONE)

    entries["Pause"].trigger()

    rig.queue.pause_job.assert_not_called()


def test_a_move_past_its_point_of_no_return_is_not_canceled(
    widget: TaskQueueWidget, rig: Rig, over: QWidget, show_task: Mock, mocker: MockerFixture
) -> None:
    """It may pass the point while its menu is open, or after the dock last drew its row (#742).

    **Test steps:**

    * open a running move's menu, have it pass the point before the dock hears, and choose Cancel there, then the
      dock's own over the selected row
    * check nothing was asked or canceled
    * have the dock hear, and check its Cancel and a new menu's are disabled
    """
    question = mocker.patch(QUESTION, return_value=QMessageBox.StandardButton.Yes)
    serial = rig.add("move", JobState.RUNNING)
    rig.settle()
    select_rows(widget, 0)
    cancel = ui_of(widget).cancel_action  # type: ignore[attr-defined]
    entries = open_menu(widget, serial, over, show_task)
    rig.set_state("move", JobState.RUNNING, cancelable=False)

    entries["Cancel"].trigger()
    assert cancel.isEnabled()
    cancel.trigger()

    question.assert_not_called()
    rig.queue.cancel.assert_not_called()

    rig.settle()
    assert not cancel.isEnabled()
    assert not open_menu(widget, serial, QWidget(over), show_task)["Cancel"].isEnabled()


def test_no_menu_for_a_job_that_is_gone(widget: TaskQueueWidget, over: QWidget, show_task: Mock) -> None:
    """Nothing to show, nothing shown.

    **Test steps:**

    * ask for the menu of a serial the queue does not have
    * check no menu came
    """
    assert not open_menu(widget, 999, over, show_task)


def test_a_moves_menu_shows_its_two_places(
    widget: TaskQueueWidget, rig: Rig, over: QWidget, show_task: Mock, mocker: MockerFixture
) -> None:
    """A move's menu ends with its source and destination, each disabled while the move cannot name it.

    **Test steps:**

    * open a move's menu and choose each place, and check the file browser was shown it
    * have the move unable to name either any more, choose both again, and check nothing more was shown
    * open its menu anew, and check both are disabled
    """
    reveal = mocker.patch.object(widget_module, "reveal_in_file_browser", return_value=True)
    job = create_autospec(MoveRecordJob, instance=True)
    job.configure_mock(origin=ORIGIN, landing=LANDING)
    serial = rig.add("move", JobState.RUNNING)
    rig.queue.job.side_effect = {serial: job}.get
    rig.settle()

    entries = open_menu(widget, serial, over, show_task)
    assert list(entries)[-2:] == [SOURCE_TEXT, DESTINATION_TEXT]
    entries[SOURCE_TEXT].trigger()
    entries[DESTINATION_TEXT].trigger()
    assert [call.args[0] for call in reveal.call_args_list] == [ORIGIN, LANDING]

    job.configure_mock(origin=None, landing=None)
    entries[SOURCE_TEXT].trigger()
    entries[DESTINATION_TEXT].trigger()
    assert reveal.call_count == 2
    nowhere: dict[str, Any] = open_menu(widget, serial, QWidget(over), show_task)
    assert not nowhere[SOURCE_TEXT].isEnabled()
    assert not nowhere[DESTINATION_TEXT].isEnabled()


def test_a_closed_menu_is_not_kept(
    qtbot: QtBot, widget: TaskQueueWidget, rig: Rig, over: QWidget, show_task: Mock
) -> None:
    """A menu opened time after time does not pile up on the button.

    **Test steps:**

    * open a menu and close it
    * check it is gone from the widget it was shown over
    """
    serial = rig.add("move", JobState.RUNNING)
    rig.settle()
    open_menu(widget, serial, over, show_task)
    (menu,) = over.findChildren(QMenu)
    assert menu.testAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)

    menu.close()

    qtbot.waitUntil(lambda: not over.findChildren(QMenu))


# endregion
