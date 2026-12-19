"""The visible task queue: a nested dock shell over a table of every job, a toolbar and a context menu
acting on the selection, and a Log sub-dock following the selected job
(#202, #276, [[architecture-design#components]], [[appendices.task-queue#dock]]).
"""

from collections.abc import Callable
from functools import partial
from typing import Any, Final, cast

import cbor2
import PySide6QtAds as QtAds
from borco_pyside.file_browser import FILE_BROWSER_NAME, reveal_in_file_browser
from borco_pyside.logging import LogWidget
from borco_pyside.qtads import (
    QtAdsAutoHideButtonSuppressor,
    QtAdsEmptyingGuard,
    QtAdsFocusTracker,
    QtAdsLayout,
    QtAdsPinGuard,
)
from borco_pyside.theming import ActionIconThemeHandler
from PySide6.QtCore import QItemSelectionModel, QPoint, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor
from PySide6.QtWidgets import QHeaderView, QMainWindow, QMenu, QMessageBox, QWidget
from rehuco_core import (
    FINISHED_JOB_STATES,
    MOVABLE_JOB_STATES,
    SAVE_RECORD_KIND,
    JobScope,
    JobState,
    JobStatus,
    MoveRecordJob,
    StopRequest,
    TaskQueue,
)

from ..app_logging import LOG_VIEW_ICON_RESOURCE, build_log_widget, shared_log_bridge
from ..dock_maximize import attach_maximize_handler
from ..fields.colors import DONE_COLOR, ERROR_COLOR, INFO_COLOR, QUEUED_COLOR, WARNING_COLOR
from ..glyphs import TAB_CLOSE_GLYPH
from ..settings.logs_settings import shared_logs_settings
from .clear_tasks_dialog import ClearTasksDialog
from .job_verbs import PAUSABLE_STATES, TRY_NOW_TEXT, TRY_NOW_TOOLTIP, JobVerbs, cancelable_serials, movable_serials
from .partial_copy_question import GiveUp, PartialCopyQuestion
from .task_info_delegate import TaskInfoDelegate
from .task_queue_model import INFO_COLUMN, LABEL_COLUMN, STARTS_OVER_HINT, STATE_COLUMN, TaskQueueModel
from .task_queue_widget_ui import Ui_TaskQueueWidget
from .task_row_delegate import UNCLEAN_DONE, TaskRowKey, status_key
from .task_rows_filter import RowPredicate, TaskRowsFilter, is_pending_save, needs_a_look
from .task_state_delegate import STATE_COLUMN_WIDTH, TaskStateDelegate
from .task_text_delegate import TaskTextDelegate

TASK_PAUSE_ICON: Final = ":/icons/task_pause.svg"
TASK_RUN_ICON: Final = ":/icons/task_run.svg"
TASK_CANCEL_ICON: Final = ":/icons/task_cancel.svg"
ITEMS_RESTORE_ICON: Final = ":/icons/items_restore.svg"
ITEMS_DELETE_ICON: Final = ":/icons/items_delete.svg"
TASK_CLEAR_DONE_ICON: Final = ":/icons/task_clear_done.svg"
ITEMS_TOP_ICON: Final = ":/icons/items_top.svg"
ITEMS_UP_ICON: Final = ":/icons/items_up.svg"
ITEMS_DOWN_ICON: Final = ":/icons/items_down.svg"
ITEMS_BOTTOM_ICON: Final = ":/icons/items_bottom.svg"

QUEUE_DOCK_NAME: Final = "queue"
LOG_DOCK_NAME: Final = "log"
"""Object names of this shell's two sub-docks -- the queue table and the selected job's log (#276) --
and the keys their layout is restored under."""

QUEUE_DOCK_TITLE: Final = "Queue"
LOG_DOCK_TITLE: Final = "Log"
"""Tab titles of the two sub-docks. ``Log`` matches the window's own dock and every resource's, because
all three are the same surface about a different subject ([[appendices.logging#surfaces]])."""

CLEAR_ONE_TEXT: Final = "Clear job"
"""What Clear reads over one row."""

SHOW_TASK_TEXT: Final = "Show in Tasks"
"""What a job's menu shown outside this dock leads with (#741)."""

SHOW_SOURCE_TEXT: Final = f"Show Move Source in {FILE_BROWSER_NAME}"
SHOW_DESTINATION_TEXT: Final = f"Show Move Destination in {FILE_BROWSER_NAME}"
"""What a move's two reveal actions read, naming this platform's file browser (#712)."""

INSPECTABLE_SAVE_STATES: Final = frozenset({JobState.FAILED, JobState.WAITING})
"""The states a save can be inspected in (#497) -- the two with a reason it has not landed to look into."""

PENDING_SAVES_STATE_KEY: Final = "pending_saves"
"""The key the queue sub-dock's saved state keeps the Pending Saves toggle under (#497)."""

NEEDS_A_LOOK_STATE_KEY: Final = "needs_a_look"
"""The key the queue sub-dock's saved state keeps the Needs a Look toggle under (#633)."""

MAXIMIZED_DOCK_STATE_KEY: Final = "maximized_dock"
"""The key the saved layout keeps the name of its maximized sub-dock under, beside the tree (#576)."""

TASK_STATE_COLORS: Final[dict[TaskRowKey, QColor]] = {
    JobState.QUEUED: QColor(QUEUED_COLOR),
    JobState.WAITING: QColor(QUEUED_COLOR),
    JobState.RUNNING: QColor(INFO_COLOR),
    JobState.DONE: QColor(DONE_COLOR),
    UNCLEAN_DONE: QColor(WARNING_COLOR),
    JobState.FAILED: QColor(ERROR_COLOR),
    JobState.CANCELED: QColor(ERROR_COLOR),
}
"""What a task row is tinted by (#251), from the same tokens the log dock and the inline notice banner
use (`rehuco_agent.fields.colors`) -- ``FAILED``/``CANCELED`` sharing :data:`~.fields.colors.ERROR_COLOR`
by decision: both are *did not finish*, and what separates a job that broke from one that was stopped
on purpose is left to the state column's text. A done job that is not clean takes
:data:`~.fields.colors.WARNING_COLOR` (#712): it finished, so it is not an error, and it is not a success either.
``WAITING`` shares the queued color for the same kind of reason:
both are *will run by itself*, and the glyph tells them apart.

``JobState.PAUSED`` is deliberately absent, which paints it plain, the same way
:attr:`~borco_pyside.logging.LogLevelBand.DEBUGS` is left out of the log dock's own map -- there is
nothing to draw attention to about a job someone parked."""

PAUSE_TOOLTIP: Final = "Ask the selected jobs to pause."
STARTS_OVER_SOME_TOOLTIP: Final = "Some of them start again from the beginning when resumed."
"""Said on Pause when a *multi*-selection mixes jobs that keep their work with jobs that do not --
:data:`~.task_queue_model.STARTS_OVER_HINT` names one row's cost, this names a batch's."""


class TaskQueueWidget(QMainWindow):  # pylint: disable=too-many-instance-attributes
    """A pure view over a :class:`~rehuco_core.TaskQueue`: every control here calls into the queue and
    waits for :class:`~.task_queue_model.TaskQueueModel` to say what happened, never redraws itself
    optimistically ([[appendices.task-queue#observation]]).

    **Reorder by buttons only, no drag-and-drop** ([[appendices.task-queue#reorder]]): Qt's internal-move
    drag-and-drop needs the *model* to perform the move, which contradicts being a pure view, and the
    engine clamps an out-of-range move -- a drop would visibly spring back. Buttons are also the only
    usable gesture at thousands of rows.

    **Pausing never prompts.** A row that starts over on resume says so on its own tooltip and on the
    Pause action (:meth:`__pause_tooltip`), and stays every bit as enabled as one that keeps its work:
    starting over is *wasteful, not wrong* ([[appendices.task-queue#job-responsibility]]), so a modal on
    every pause of a cheap job would be worse than the thing it warns about. Cancel is the one action
    that prompts, and once per batch rather than once per row.

    **A nested dock shell, like a document's** ([[appendices.task-queue#dock]], #276): a `CDockManager`
    of its own holding the queue table in one sub-dock and a **Log** sub-dock beside it, hidden until its
    toolbar toggle asks for it -- the table alone is what a reader who only wants progress sees. That log
    is the same surface the window and every resource host ([[appendices.logging#surfaces]]), attached to
    the :class:`~rehuco_core.JobScope` of whichever row is current and to nothing while none is, so
    selecting a job is how its records are reached from here. Because a record carries every scope that
    was open when it was written ([[appendices.logging#scopes]]), those records also stay in the log of
    the document the job was enqueued for and in the window's own -- three ways to the same records, not
    three copies of the routing.

    Deliberately **no** ``FocusHighlighting``: this is a fourth `CDockManager` in a window that already
    shares one native `QWindow` between three, and QtAds keeps the focused dock on that shared window
    ([[appendices.qt-ads#focus-highlighting]]). :class:`~borco_pyside.qtads.QtAdsFocusTracker` is the
    equivalent that keeps its own bookkeeping, and carries the ``stylesheet_host`` seam that keeps this
    manager from holding a fifth copy of QtAds' default sheet
    ([[appendices.qt-ads#per-manager-stylesheet]]).

    **A save is acted on by its owner, not here** (#497): Inspect Save and Discard Save only say which rows were
    asked for (:attr:`inspect_save_requested`, :attr:`discard_saves_requested`), because what a save carries --
    a document's edits -- is the document's to show or drop. The Pending Saves toggle narrows the table to the
    saves that have not landed, the Needs a Look toggle (#633) to the tasks that failed or finished not clean, one at
    a time (:class:`~.task_rows_filter.TaskRowsFilter`), and every row this widget reads off the view is mapped
    through it to the model's own.

    :param queue: the queue to show and act on.
    :param parent: optional Qt parent.
    :param stylesheet_host: the widget carrying the dock styling for the whole nest -- normally the
        window's outermost ``CDockManager``. Given one, this shell's manager sets no stylesheet of its
        own at all, since the host's already cascades over it.
    """

    inspect_save_requested = Signal(int)
    """Inspect Save was triggered over one failed or waiting save; carries its serial."""

    discard_saves_requested = Signal(list)
    """Discard Save was triggered; carries the serials of the selected saves that have not landed."""

    open_record_requested = Signal(object)
    """Show Rehu was triggered over one move (#712); carries the ``.rehu`` it is moving, where it is now."""

    def __init__(
        self, queue: TaskQueue, parent: QWidget | None = None, *, stylesheet_host: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.__queue: Final = queue
        self.__model: Final = TaskQueueModel(queue, self)
        self.__partial_copies: Final = PartialCopyQuestion(queue, self)

        # the generated form is set up on a plain panel rather than on `self`: this is a QMainWindow now,
        # whose central widget is the nested CDockManager, so a layout laid directly on it would have
        # nowhere to go. The panel is what the queue sub-dock hosts, and the toolbar the form's actions
        # fill moves to this window's own toolbar area (__setup_toolbar).
        self.__panel: Final = QWidget(self)
        self.__ui: Final = Ui_TaskQueueWidget()
        self.__ui.setupUi(self.__panel)
        self.__filter: Final = TaskRowsFilter(self)
        self.__filter.setSourceModel(self.__model)
        self.__ui.task_view.setModel(self.__filter)
        # what Resume reads as while it is not offering Try Now (#497), as the form wrote it
        self.__resume_text: Final = self.__ui.resume_action.text()
        self.__resume_tooltip: Final = self.__ui.resume_action.toolTip()
        self.__ui.task_view.setItemDelegateForColumn(
            LABEL_COLUMN, TaskTextDelegate(self, state_colors=TASK_STATE_COLORS)
        )
        self.__ui.task_view.setItemDelegateForColumn(
            STATE_COLUMN, TaskStateDelegate(self, state_colors=TASK_STATE_COLORS)
        )
        self.__ui.task_view.setItemDelegateForColumn(
            INFO_COLUMN, TaskInfoDelegate(self, state_colors=TASK_STATE_COLORS)
        )
        # fixed, and to the header rather than the contents: the state cells hold one 16px glyph and
        # would collapse to a letter of their own title (#248)
        header = self.__ui.task_view.horizontalHeader()
        header.setSectionResizeMode(STATE_COLUMN, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(STATE_COLUMN, STATE_COLUMN_WIDTH)
        # selectionModel() is None only before a model is set (setModel just did)
        self.__selection_model: Final = cast(QItemSelectionModel, self.__ui.task_view.selectionModel())

        self.__log_scope: JobScope | None = None
        """The job whose log this shell's surface is currently attached under, or ``None`` while no row
        is selected. Held rather than re-read off the selection, because a change has to detach the sink
        from the scope it was attached with, not the new one (the same reason ``DocumentSubDocks`` holds
        its own)."""

        self.__log_widget: Final = build_log_widget(limit=shared_logs_settings().effective_resource_limit)
        """The selected job's log surface, capped like a resource's rather than like the app's: a job's
        surface has the same lifetime shape as a document's, and shows one subject's records
        ([[appendices.logging#configured-limits]])."""

        self.__dock_manager: Final = QtAds.CDockManager(self)
        # nothing holds onto it: the tracker parents itself to the manager it tracks, so Qt frees the two
        # together and there is no state here to read back off it (the current sub-dock of a two-dock
        # shell is not worth persisting, unlike a document's split)
        QtAdsFocusTracker(self.__dock_manager, close_glyph=TAB_CLOSE_GLYPH, stylesheet_host=stylesheet_host)
        # same for the pin button, and for the same reason (#279): pinning belongs to the window's own
        # docks, and this shell's two sub-docks live inside one of them
        QtAdsAutoHideButtonSuppressor(self.__dock_manager)
        # and a pin the button never offered is undone as it happens (#491)
        QtAdsPinGuard(self.__dock_manager, pins=False)
        # never emptied under a floating window, which QtAds would delete with everything in it (#493)
        QtAdsEmptyingGuard(self.__dock_manager)
        # the maximize toggle on each sub-dock's tab (#341); kept so save_state can read the layout un-maximized and
        # say which dock it was, and restore_state maximize that one again (#576)
        self.__maximize_handler: Final = attach_maximize_handler(self.__dock_manager)
        self.__queue_dock: Final = self.__add_queue_dock()
        self.__log_dock: Final = self.__add_log_dock()

        self.__setup_toolbar()
        self.__setup_context_menu()
        self.__selection_model.selectionChanged.connect(self.__update_enablement)
        self.__model.snapshot_taken.connect(self.__update_enablement)
        self.__model.snapshot_taken.connect(self.__update_bulk_toggle)
        # three ways the selected job can change, and all of them have to re-point the log: the current
        # row moving, the selection being cleared (which leaves the current index right where it was),
        # and a snapshot removing or reordering rows under a selection that never moved at all
        self.__selection_model.currentChanged.connect(self.__sync_log_scope)
        self.__selection_model.selectionChanged.connect(self.__sync_log_scope)
        self.__model.snapshot_taken.connect(self.__sync_log_scope)
        self.__update_enablement()
        self.__update_bulk_toggle()

    def attach(self) -> None:
        """Start showing the queue's current jobs.

        Not done at construction: the model seeds itself from the queue's own snapshot the same moment
        it starts listening, so a caller controls exactly when that happens relative to a restore.
        """
        self.__model.attach_to(self.__queue)
        self.__update_bulk_toggle()

    def detach(self) -> None:
        """Stop listening, before the queue is shut down ([[appendices.task-queue#teardown]])."""
        self.__model.detach()

    @property
    def model(self) -> TaskQueueModel:
        """The dock's own table model -- what :class:`~.task_queue_status_indicator.TaskQueueStatusIndicator`
        (#239) follows, rather than becoming a second listener on the queue itself."""
        return self.__model

    def show_pending_saves(self) -> None:
        """Narrow the table to the saves that have not landed (#497) -- what the status bar's pending-saves
        counter asks for. Checking the toggle is what filters, so the toolbar and the table cannot disagree.
        """
        self.__ui.pending_saves_action.setChecked(True)

    def show_needs_a_look(self) -> None:
        """Narrow the table to the tasks that failed or finished not clean (#633) -- what the status bar's count asks
        for. Checking the toggle is what filters, so the toolbar and the table cannot disagree.
        """
        self.__ui.needs_a_look_action.setChecked(True)

    def reveal_job(self, serial: int) -> None:
        """Select one job's row and scroll to it (#741), whatever the table is narrowed to: a toggle that hides the row
        is unchecked, one that shows it stays. Nothing changes for a job that is no longer in the queue.

        :param serial: the job's serial.
        """
        rows = range(self.__model.rowCount())
        row = next((row for row in rows if self.__model.status_at(row).serial == serial), None)
        if row is None:
            return
        source = self.__model.index(row, LABEL_COLUMN)
        if not self.__filter.mapFromSource(source).isValid():
            self.__ui.pending_saves_action.setChecked(False)
            self.__ui.needs_a_look_action.setChecked(False)
        if self.__maximize_handler.maximized_dock is self.__log_dock:
            self.__maximize_handler.restore()
        index = self.__filter.mapFromSource(source)
        flags = QItemSelectionModel.SelectionFlag
        self.__selection_model.setCurrentIndex(index, flags.ClearAndSelect | flags.Rows)
        self.__ui.task_view.scrollTo(index)

    # region toolbar and context menu

    def __setup_toolbar(self) -> None:
        ui = self.__ui
        toolbar = self.addToolBar("Tasks")
        # the bulk pause/resume pair stands alone, separated by layout as well as by label from the
        # per-selection controls that follow -- the issue's own requirement, so a reader is never one
        # misclick away from stopping every job instead of the one they meant
        toolbar.addActions([ui.pause_all_action, ui.resume_all_action])
        toolbar.addSeparator()
        toolbar.addActions([ui.pause_action, ui.resume_action, ui.cancel_action, ui.retry_action])
        toolbar.addSeparator()
        toolbar.addActions([ui.inspect_save_action, ui.discard_save_action])
        toolbar.addSeparator()
        toolbar.addActions([ui.move_to_top_action, ui.move_up_action, ui.move_down_action, ui.move_to_bottom_action])
        toolbar.addSeparator()
        # acts on the whole queue rather than the selection, so it gets its own trailing slot rather
        # than joining the per-selection run above (#249)
        toolbar.addAction(ui.clear_done_action)
        toolbar.addSeparator()
        # the one control here that acts on this shell rather than on the queue, so it gets the trailing
        # slot of its own that Clear Done used to have -- a view toggle among the job controls would read
        # as a third thing done *to* the selection (#276)
        toolbar.addAction(self.__log_dock.toggleViewAction())
        # beside it for the same reason: it changes what this shell shows, not the queue (#497)
        toolbar.addAction(ui.pending_saves_action)
        toolbar.addAction(ui.needs_a_look_action)

        for action, icon in (
            (ui.pause_all_action, TASK_PAUSE_ICON),
            (ui.resume_all_action, TASK_RUN_ICON),
            (ui.pause_action, TASK_PAUSE_ICON),
            (ui.resume_action, TASK_RUN_ICON),
            (ui.cancel_action, TASK_CANCEL_ICON),
            (ui.retry_action, ITEMS_RESTORE_ICON),
            (ui.clear_action, ITEMS_DELETE_ICON),
            (ui.clear_done_action, TASK_CLEAR_DONE_ICON),
            (ui.move_to_top_action, ITEMS_TOP_ICON),
            (ui.move_up_action, ITEMS_UP_ICON),
            (ui.move_down_action, ITEMS_DOWN_ICON),
            (ui.move_to_bottom_action, ITEMS_BOTTOM_ICON),
        ):
            ActionIconThemeHandler(action, icon)

        ui.pause_all_action.triggered.connect(self.__queue.pause)
        ui.resume_all_action.triggered.connect(self.__queue.resume)
        ui.pause_action.triggered.connect(self.__pause_selection)
        ui.resume_action.triggered.connect(self.__resume_selection)
        ui.cancel_action.triggered.connect(self.__cancel_selection)
        ui.retry_action.triggered.connect(self.__retry_selection)
        ui.clear_action.triggered.connect(self.__clear_selection)
        ui.clear_done_action.triggered.connect(lambda: self.__clear_in({JobState.DONE}))
        ui.clear_failed_action.triggered.connect(lambda: self.__clear_in({JobState.FAILED, UNCLEAN_DONE}))
        ui.clear_all_action.triggered.connect(self.__clear_all)
        ui.move_to_top_action.triggered.connect(lambda: self.__move_to_end(top=True))
        ui.move_up_action.triggered.connect(lambda: self.__move_by(-1))
        ui.move_down_action.triggered.connect(lambda: self.__move_by(1))
        ui.move_to_bottom_action.triggered.connect(lambda: self.__move_to_end(top=False))
        ui.inspect_save_action.triggered.connect(self.__inspect_selection)
        ui.discard_save_action.triggered.connect(self.__discard_selection)
        # one narrowing at a time: either toggle checked unchecks the other, and both may be off
        group = QActionGroup(self)
        group.setExclusionPolicy(QActionGroup.ExclusionPolicy.ExclusiveOptional)
        group.addAction(ui.pending_saves_action)
        group.addAction(ui.needs_a_look_action)
        ui.pending_saves_action.toggled.connect(self.__narrow)
        ui.needs_a_look_action.toggled.connect(self.__narrow)

    def __narrow(self) -> None:
        """Show only the rows of the toggle that is checked, every row while neither is -- read off the toggles, so
        the order the group unchecks one and checks the other in does not matter."""
        predicate: RowPredicate | None = None
        if self.__ui.pending_saves_action.isChecked():
            predicate = is_pending_save
        elif self.__ui.needs_a_look_action.isChecked():
            predicate = needs_a_look
        self.__filter.set_predicate(predicate)

    def __setup_context_menu(self) -> None:
        ui = self.__ui
        ui.task_view.customContextMenuRequested.connect(self.__show_context_menu)
        ui.show_source_action.setText(SHOW_SOURCE_TEXT)
        ui.show_destination_action.setText(SHOW_DESTINATION_TEXT)
        ui.show_rehu_action.triggered.connect(self.__show_rehu)
        ui.show_source_action.triggered.connect(self.__show_source)
        ui.show_destination_action.triggered.connect(self.__show_destination)

    def __show_context_menu(self, position: QPoint) -> None:
        ui = self.__ui
        count = len(self.__selected_serials())
        ui.clear_action.setText(f"Clear {count} jobs" if count > 1 else CLEAR_ONE_TEXT)

        menu = QMenu(self)
        move = self.__selected_move()
        if move is not None:
            # a move's places lead its menu (#712): what a reader of a move row most often wants is to look at them
            ui.show_rehu_action.setEnabled(move.source is not None)
            ui.show_source_action.setEnabled(move.origin is not None)
            ui.show_destination_action.setEnabled(move.landing is not None)
            menu.addActions([ui.show_rehu_action, ui.show_source_action, ui.show_destination_action])
            menu.addSeparator()
        menu.addAction(ui.pause_action)
        menu.addAction(ui.resume_action)
        menu.addAction(ui.cancel_action)
        menu.addAction(ui.retry_action)
        menu.addAction(ui.clear_action)
        menu.addSeparator()
        menu.addAction(ui.inspect_save_action)
        menu.addAction(ui.discard_save_action)
        menu.addSeparator()
        menu.addAction(ui.clear_done_action)
        menu.addAction(ui.clear_failed_action)
        menu.addAction(ui.clear_all_action)
        menu.addSeparator()
        menu.addAction(ui.pending_saves_action)
        menu.addAction(ui.needs_a_look_action)
        menu.exec(ui.task_view.viewport().mapToGlobal(position))

    def show_job_menu(self, serial: int, position: QPoint, over: QWidget, show_task: Callable[[int], None]) -> None:
        """Show one job's menu outside this dock (#741): what this dock's own does to a selected row, done to that job,
        the selection here left as it is. An entry acts only if it still applies once chosen: the job goes on while
        the menu is open. Nothing is shown for a job that is no longer in the queue.

        :param serial: the job's serial.
        :param position: where, in global coordinates.
        :param over: the widget the menu, and a question it asks, is shown over: this dock may be closed.
        :param show_task: shows the job in this dock.
        """
        status = self.__status_of(serial)
        if status is None:
            return
        menu = QMenu(over)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.setDefaultAction(menu.addAction(SHOW_TASK_TEXT, lambda: show_task(serial)))
        menu.addSeparator()
        self.__add_verbs(menu, status, over)
        job = self.__queue.job(serial)
        if isinstance(job, MoveRecordJob):
            menu.addSeparator()
            menu.addAction(SHOW_SOURCE_TEXT, partial(self.__reveal_source, job)).setEnabled(job.origin is not None)
            shown = menu.addAction(SHOW_DESTINATION_TEXT, partial(self.__reveal_destination, job))
            shown.setEnabled(job.landing is not None)
        menu.popup(position)

    def __add_verbs(self, menu: QMenu, status: JobStatus, over: QWidget) -> None:
        """Put the dock's verbs in one job's menu.

        :param menu: the menu.
        :param status: the job as it is now.
        :param over: the widget a question is shown over.
        """
        ui, serial, verbs = self.__ui, status.serial, JobVerbs.over([status])
        entries: tuple[tuple[QAction, str, Callable[[JobVerbs], bool], Callable[[], None]], ...] = (
            (ui.pause_action, ui.pause_action.text(), lambda now: now.pause, lambda: self.__pause([serial])),
            (
                ui.resume_action,
                TRY_NOW_TEXT if verbs.try_now else self.__resume_text,
                lambda now: now.resume,
                lambda: self.__resume([serial]),
            ),
            (ui.cancel_action, ui.cancel_action.text(), lambda now: now.cancel, lambda: self.__cancel([serial], over)),
            (ui.retry_action, ui.retry_action.text(), lambda now: now.retry, lambda: self.__retry([serial])),
            (ui.clear_action, CLEAR_ONE_TEXT, lambda now: now.clear, lambda: self.__clear([serial], over)),
        )
        for action, text, applies, act in entries:
            entry = menu.addAction(action.icon(), text)
            entry.setEnabled(applies(verbs))
            entry.triggered.connect(partial(self.__act_on, serial, applies, act))

    def __status_of(self, serial: int) -> JobStatus | None:
        """One job as the queue has it now.

        :param serial: its serial.
        :returns: its status, or ``None`` when it is gone.
        """
        return next((status for status in self.__queue.jobs() if status.serial == serial), None)

    def __act_on(
        self, serial: int, applies: Callable[[JobVerbs], bool], act: Callable[[], None], _checked: bool = False
    ) -> None:
        """Do what an entry of a job's menu says, if it still applies.

        :param serial: the job's serial.
        :param applies: whether the entry applies, asked of the job as it is now.
        :param act: what it does.
        """
        status = self.__status_of(serial)
        if status is not None and applies(JobVerbs.over([status])):
            act()

    # endregion

    # region the dock shell and the selected job's log

    def __add_queue_dock(self) -> QtAds.CDockWidget:
        """Put the queue table in this shell's first sub-dock.

        **Not closable**, unlike the log beside it: closing the only thing this dock exists to show
        would leave the Tasks dock empty with no control on it to bring the table back. The manager it is
        registered with owns it; the handle kept is only so its entry in a saved layout can carry the Pending
        Saves toggle (#497).

        :returns: the dock.
        """
        dock = QtAds.CDockWidget(self.__dock_manager, QUEUE_DOCK_TITLE)
        dock.setObjectName(QUEUE_DOCK_NAME)
        features = QtAds.CDockWidget.DockWidgetFeature
        dock.setFeatures(features.DockWidgetFocusable | features.DockWidgetMovable)
        dock.setWidget(self.__panel)
        self.__dock_manager.addDockWidget(QtAds.CenterDockWidgetArea, dock)
        return dock

    def __add_log_dock(self) -> QtAds.CDockWidget:
        """Put the selected job's log surface beside the table, hidden (#276).

        Nothing is attached here: the scope is a *selection*, so :meth:`__sync_log_scope` owns every
        attach and detach, including the first one.

        :returns: the dock, hidden.
        """
        settings = shared_logs_settings()
        dock = QtAds.CDockWidget(self.__dock_manager, LOG_DOCK_TITLE)
        dock.setObjectName(LOG_DOCK_NAME)
        features = QtAds.CDockWidget.DockWidgetFeature
        dock.setFeatures(
            features.DockWidgetFocusable
            | features.DockWidgetClosable
            | features.DockWidgetForceCloseWithArea
            | features.DockWidgetMovable
        )
        dock.setWidget(self.__log_widget)
        self.__dock_manager.addDockWidget(QtAds.RightDockWidgetArea, dock)
        ActionIconThemeHandler(dock.toggleViewAction(), LOG_VIEW_ICON_RESOURCE)
        dock.toggleView(False)
        settings.resource_limit_changed.connect(self.__on_resource_log_limit_changed)  # type: ignore[attr-defined]
        settings.app_limit_changed.connect(self.__on_resource_log_limit_changed)  # type: ignore[attr-defined]
        return dock

    def __sync_log_scope(self) -> None:
        """Point the log surface at the currently selected job, or at nothing.

        A no-op while the scope has not actually changed, which is what makes it safe to connect to
        every signal that *might* have moved the selection -- a snapshot arrives for every progress
        report, and re-attaching on each would replay the job's whole history several times a second.

        **The rows do not survive the swap**, unlike a resource's re-scope: this surface has moved to a
        different job rather than followed the same one under a new name, so what was shown is another
        subject's history. The replay on attach is what refills it, which is why a finished job's records
        still show ([[appendices.logging#replay]]).
        """
        scope = self.__current_job_scope()
        if scope == self.__log_scope:
            return
        bridge = shared_log_bridge()
        if self.__log_scope is not None:
            self.__log_widget.detach_from(bridge)
        self.__log_scope = scope
        self.__log_widget.clear()
        if scope is not None:
            self.__log_widget.attach_to(bridge, scope)

    def __current_job_scope(self) -> JobScope | None:
        """The :class:`~rehuco_core.JobScope` of the row the log follows, or ``None`` when there is none.

        Read off the *current* index, which is the one row of a multi-selection a reader is actually
        pointing at -- but gated on there being a selection at all, since clearing one leaves the current
        index exactly where it was and the surface would otherwise go on showing a job nothing points to.
        A selection whose current index is not part of it falls back to its topmost row: a selection made
        programmatically moves no current index at all, and answering ``None`` for one would make the
        surface depend on *how* the rows came to be selected.

        The row needs no bounds check, for the reason :meth:`__update_enablement` needs none either: Qt
        drops a removed row from the selection inside ``endRemoveRows`` and clears the selection outright
        on a reset, both of which run before ``snapshot_taken`` reaches this -- so a selected row is
        always a row the model still holds.

        :returns: the selected job's scope, or ``None``.
        """
        rows = self.__selected_row_indices()
        if not rows:
            return None
        current = self.__filter.mapToSource(self.__selection_model.currentIndex()).row()
        row = current if current in rows else rows[0]
        return self.__model.status_at(row).scope

    def __on_resource_log_limit_changed(self, limit: int) -> None:
        """Re-cap this shell's log surface as either configured limit changes.

        Connected to **both** signals and reading neither payload, exactly as a document's is: what
        applies here is :attr:`~rehuco_agent.settings.logs_settings.LogsSettings.effective_resource_limit`,
        the per-resource limit held down to the app-wide one, so raising the app limit can raise this
        surface's cap without the per-resource number having changed at all (#236).

        :param limit: the newly-configured limit; unused, see above.
        """
        del limit
        self.__log_widget.limit = shared_logs_settings().effective_resource_limit

    @property
    def log_widget(self) -> LogWidget:
        """The selected job's log surface (#276) -- empty while no row is selected."""
        return self.__log_widget

    def save_state(self) -> bytes:
        """Serialize this shell's nested dock layout, its log surface's own filters folded into the log dock's entry
        and the Pending Saves toggle into the queue dock's (`~borco_pyside.qtads.QtAdsLayout`, #102, #497).

        :returns: cbor2-encoded state, suitable for :meth:`restore_state`.
        """
        with self.__maximize_handler.unmaximized():
            layout = QtAdsLayout(self.__dock_manager).save(self.__dock_state)
        return cbor2.dumps({**layout, MAXIMIZED_DOCK_STATE_KEY: self.__maximize_handler.maximized_name})

    def __dock_state(self, dock: QtAds.CDockWidget) -> bytes | None:
        """What a sub-dock's entry in a saved layout carries.

        :param dock: the sub-dock being saved.
        :returns: the log's filters, the queue's toggles while one is on, or ``None`` for a dock with
            no state -- the queue's while both toggles are off, which reads back as off like a layout older than them.
        """
        if dock is self.__log_dock:
            return self.__log_widget.save_state()
        if dock is self.__queue_dock:
            on = {
                key: True
                for key, action in (
                    (PENDING_SAVES_STATE_KEY, self.__ui.pending_saves_action),
                    (NEEDS_A_LOOK_STATE_KEY, self.__ui.needs_a_look_action),
                )
                if action.isChecked()
            }
            if on:
                return cbor2.dumps(on)
        return None

    def restore_state(self, state: bytes) -> bool:
        """Restore a layout previously captured by :meth:`save_state`.

        :param state: the cbor2-encoded state to restore.
        :returns: ``True`` if the nested layout was restored; ``False`` if ``state`` was empty or not a layout (in
            which case the built default layout is kept).
        """
        try:
            values: Any = cbor2.loads(state)
        except cbor2.CBORDecodeError:
            return False
        restored = QtAdsLayout(self.__dock_manager, pins=False).restore(
            values,
            place_unnamed=self.__place_unnamed_dock,
            restore_dock_state=self.__restore_dock_state,
        )
        maximized = values.get(MAXIMIZED_DOCK_STATE_KEY) if restored and isinstance(values, dict) else None
        if isinstance(maximized, str):
            self.__maximize_handler.maximize_named(maximized)
        return restored

    def __restore_dock_state(self, dock: QtAds.CDockWidget, saved: bytes) -> None:
        """Hand a sub-dock the state its saved entry carries.

        A queue entry with no state -- both toggles were off, or the layout is older than them -- is never handed
        here: they stay off, as they were built.

        :param dock: the sub-dock being restored.
        :param saved: what :meth:`__dock_state` wrote for it.
        """
        if dock is self.__log_dock:
            self.__log_widget.restore_state(saved)
        elif dock is self.__queue_dock:
            try:
                values: Any = cbor2.loads(saved)
            except cbor2.CBORDecodeError:
                return
            if isinstance(values, dict):
                self.__ui.pending_saves_action.setChecked(values.get(PENDING_SAVES_STATE_KEY) is True)
                self.__ui.needs_a_look_action.setChecked(values.get(NEEDS_A_LOOK_STATE_KEY) is True)

    def __place_unnamed_dock(self, dock: QtAds.CDockWidget) -> None:
        """Show a sub-dock the saved layout does not name as it is built: the table open, the log hidden. Both
        are built into an area before the restore, so each already has its place.

        :param dock: the dock the layout left out.
        """
        dock.toggleView(dock is not self.__log_dock)

    # endregion

    # region selection and enablement

    def __selected_row_indices(self) -> list[int]:
        """Every selected row as the model's own row, sorted, deduplicated across columns of the same row.

        Mapped through the Pending Saves filter (#497), which the view shows: a view row is not a model row
        while it filters. Its rows keep the model's order, so sorted model rows are still view order.
        """
        return sorted({self.__filter.mapToSource(index).row() for index in self.__selection_model.selectedRows()})

    def __selected_serials(self) -> list[int]:
        """The serial behind every currently selected row, in view order."""
        return [self.__model.status_at(row).serial for row in self.__selected_row_indices()]

    def __update_enablement(self) -> None:
        """Enable each per-selection action for exactly the states it can act on, and say on Pause
        what pausing the selection would cost.

        Connected to both the selection and :attr:`~.task_queue_model.TaskQueueModel.snapshot_taken`:
        a job the user has selected can change state on its own (a running one finishing), and the
        controls must follow that without the selection itself having moved.
        """
        statuses = [self.__model.status_at(row) for row in self.__selected_row_indices()]
        states = {status.state for status in statuses}
        ui, verbs = self.__ui, JobVerbs.over(statuses)
        ui.pause_action.setEnabled(verbs.pause)
        ui.pause_action.setToolTip(TaskQueueWidget.__pause_tooltip(statuses))
        # worded *Try Now* when all it would act on is waiting (#497)
        ui.resume_action.setEnabled(verbs.resume)
        ui.resume_action.setText(TRY_NOW_TEXT if verbs.try_now else self.__resume_text)
        ui.resume_action.setToolTip(TRY_NOW_TOOLTIP if verbs.try_now else self.__resume_tooltip)
        ui.cancel_action.setEnabled(verbs.cancel)
        ui.retry_action.setEnabled(verbs.retry)
        ui.clear_action.setEnabled(verbs.clear)
        movable = bool(states) and states <= MOVABLE_JOB_STATES
        for action in (ui.move_to_top_action, ui.move_up_action, ui.move_down_action, ui.move_to_bottom_action):
            action.setEnabled(movable)
        ui.inspect_save_action.setEnabled(
            len(statuses) == 1 and statuses[0].kind == SAVE_RECORD_KIND and statuses[0].state in INSPECTABLE_SAVE_STATES
        )
        ui.discard_save_action.setEnabled(any(is_pending_save(status) for status in statuses))

    @staticmethod
    def __pause_tooltip(statuses: list[JobStatus]) -> str:
        """What Pause says it will cost over ``statuses`` -- **inform, never block**
        ([[appendices.task-queue#job-responsibility]]).

        Starting over is *wasteful, not wrong*, so this is the whole of the warning: the action stays
        enabled either way, and there is no prompt. Only rows Pause would actually act on are
        considered -- a finished job in the selection is not about to lose anything.

        :param statuses: the currently selected jobs.
        :returns: the Pause action's tooltip.
        """
        pausable = [status for status in statuses if status.state in PAUSABLE_STATES]
        starting_over = [status for status in pausable if not status.resumes_where_it_stopped]
        if not starting_over:
            return PAUSE_TOOLTIP
        cost = STARTS_OVER_HINT if len(pausable) == 1 else STARTS_OVER_SOME_TOOLTIP
        return f"{PAUSE_TOOLTIP}\n{cost}"

    def __update_bulk_toggle(self) -> None:
        """Enable the bulk Pause/Resume pair for exactly what the engine's own bulk calls would touch.

        **Not** off :attr:`~rehuco_core.TaskQueue.paused`, which the engine documents as a derived
        convenience meaning *every* unfinished job is paused: one job paused beside one still running
        makes it ``False``, which would disable Resume All even though
        :meth:`~rehuco_core.TaskQueue.resume` has a paused job to put back in line
        ([[appendices.task-queue#pause-concept]]). Each control instead mirrors its own call's
        predicate -- ``pause()`` asks every *unfinished* job, ``resume()`` touches exactly those whose
        pending request is a pause or which are already paused. Neither touches a waiting job (#497), so one
        alone enables neither.

        Read here, on the GUI thread, off :attr:`~.task_queue_model.TaskQueueModel.snapshot_taken`
        rather than from a second `TaskQueueListener` of this widget's own: ``queue_paused_changed`` is
        called on whichever thread the queue's last unfinished job stopped on, and touching a `QAction`
        there would be a plain GUI-thread-safety bug the model's already-marshaled signal avoids.
        """
        statuses = [self.__model.status_at(row) for row in range(self.__model.rowCount())]
        self.__ui.pause_all_action.setEnabled(
            any(
                status.state not in FINISHED_JOB_STATES
                and status.state is not JobState.WAITING
                and not TaskQueueWidget.__held(status)
                for status in statuses
            )
        )
        self.__ui.resume_all_action.setEnabled(any(TaskQueueWidget.__held(status) for status in statuses))

    @staticmethod
    def __held(status: JobStatus) -> bool:
        """Whether :meth:`~rehuco_core.TaskQueue.resume` would put this job back in line -- its own
        predicate: already paused, or pausing.

        :param status: the job to test.
        :returns: whether a bulk resume touches it.
        """
        return status.state is JobState.PAUSED or status.stop_requested is StopRequest.PAUSE

    # endregion

    # region actions

    def __pause_selection(self) -> None:
        self.__pause(self.__selected_serials())

    def __pause(self, serials: list[int]) -> None:
        for serial in serials:
            self.__queue.pause_job(serial)

    def __resume_selection(self) -> None:
        self.__resume(self.__selected_serials())

    def __resume(self, serials: list[int]) -> None:
        for serial in serials:
            self.__queue.resume_job(serial)

    def __cancel_selection(self) -> None:
        self.__cancel(self.__selected_serials(), self)

    def __cancel(self, serials: list[int], over: QWidget) -> None:
        """Cancel jobs, asking first, those a cancel does nothing to left out (#742).

        :param serials: the rows.
        :param over: the widget the question is shown over.
        """
        serials = cancelable_serials(self.__queue, self.__without_pending_saves(serials))
        if not serials or self.__partial_copies.ask(GiveUp.CANCEL, serials, over):
            return
        count = len(serials)
        question = f"Cancel {count} jobs?" if count > 1 else "Cancel this job?"
        buttons = QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        if QMessageBox.question(over, "Cancel", question, buttons) != QMessageBox.StandardButton.Yes:
            return
        for serial in serials:
            self.__queue.cancel(serial)

    def __retry_selection(self) -> None:
        self.__retry(self.__selected_serials())

    def __retry(self, serials: list[int]) -> None:
        for serial in serials:
            self.__queue.retry(serial)

    def __clear_selection(self) -> None:
        self.__clear(self.__selected_serials(), self)

    def __clear(self, serials: list[int], over: QWidget) -> None:
        self.__remove(self.__without_pending_saves(serials), over)

    def __remove(self, serials: list[int], over: QWidget) -> None:
        """Remove finished rows -- asking first, when a job among them left a partial copy, whether it goes too (#634),
        and when a row among them takes tasks waiting for it along, whether all of them go (#767). One Clear asks once.

        :param serials: the rows.
        :param over: the widget the question is shown over.
        """
        if not serials or self.__partial_copies.ask(GiveUp.CLEAR, serials, over):
            return
        if ClearTasksDialog.confirm(self.__queue, serials, over):
            self.__queue.remove(*serials)

    def __without_pending_saves(self, serials: list[int]) -> list[int]:
        """``serials`` but the saves that have not landed, which leave only as a *Drop* the save owner asks about
        ([[sync#unlanded-save]], #497) -- so they go to it, and the rest is this dock's to act on.

        :param serials: the rows a Cancel or a Clear was asked of.
        :returns: the rows that are no save not landed.
        """
        pending = {status.serial for status in self.__queue.jobs() if is_pending_save(status)}
        dropped = [serial for serial in serials if serial in pending]
        if dropped:
            self.discard_saves_requested.emit(dropped)
        return [serial for serial in serials if serial not in pending]

    def __clear_in(self, keys: set[TaskRowKey]) -> None:
        """Remove every job currently drawn as one of ``keys`` -- a dock sweep, not an engine feature
        (#237 deleted ``clear_finished()`` for exactly this reason: deciding *which* jobs a sweep drops
        is a view's business). A failed save is not swept: it has not landed, and still holds the edits it could not
        write ([[sync#unlanded-save]], #497). A done job that is not clean is swept with the failed ones, not the done
        ones (#712): it is the row a reader has still to look at.

        :param keys: which finished states to drop, :data:`~.task_row_delegate.UNCLEAN_DONE` for the done and
            canceled jobs that are not clean.
        """
        self.__remove(
            [
                status.serial
                for status in self.__queue.jobs()
                if status_key(status) in keys and not is_pending_save(status)
            ],
            self,
        )

    def __clear_all(self) -> None:
        """Remove every finished row -- but the saves that have not landed: each still holds edits, and is dropped only
        by asking for it ([[sync#unlanded-save]], #497). An unfinished job stays: it leaves by Cancel (#634)."""
        self.__clear_in({*FINISHED_JOB_STATES, UNCLEAN_DONE})

    def __selected_move(self) -> MoveRecordJob | None:
        """The one selected row's move, when that is what it is (#712).

        :returns: the job; ``None`` for no row, several, or a row that is not a move.
        """
        serials = self.__selected_serials()
        job = self.__queue.job(serials[0]) if len(serials) == 1 else None
        return job if isinstance(job, MoveRecordJob) else None

    def __show_rehu(self) -> None:
        """Ask the owner to open the record the selected move is moving, where it is now (#712)."""
        if (move := self.__selected_move()) is not None and (path := move.source) is not None:
            self.open_record_requested.emit(path)

    def __show_source(self) -> None:
        """Show where the selected move takes its record from (#712)."""
        if (move := self.__selected_move()) is not None:
            self.__reveal_source(move)

    @staticmethod
    def __reveal_source(move: MoveRecordJob) -> None:
        """Show where a move takes its record from (#712); once the record left, what is still there of the folder it
        was in.

        :param move: the move.
        """
        if (path := move.origin) is not None:
            # the record's .rehu, else its folder; else, the original removed, the folder that held it
            if not reveal_in_file_browser(path):
                reveal_in_file_browser(path.parent.parent)

    def __show_destination(self) -> None:
        """Show where the selected move takes its record to (#712)."""
        if (move := self.__selected_move()) is not None:
            self.__reveal_destination(move)

    @staticmethod
    def __reveal_destination(move: MoveRecordJob) -> None:
        """Show where a move takes its record to (#712): there, or the folder it goes in until it is.

        :param move: the move.
        """
        if (path := move.landing) is not None:
            reveal_in_file_browser(path)

    def __inspect_selection(self) -> None:
        """Ask the owner to show the one selected save (#497)."""
        serials = self.__selected_serials()
        if len(serials) == 1:
            self.inspect_save_requested.emit(serials[0])

    def __discard_selection(self) -> None:
        """Ask the owner to drop the selected saves that have not landed (#497); the rest of the selection is
        not a save to discard, and is left out.
        """
        serials = [
            self.__model.status_at(row).serial
            for row in self.__selected_row_indices()
            if is_pending_save(self.__model.status_at(row))
        ]
        if serials:
            self.discard_saves_requested.emit(serials)

    def __move_by(self, delta: int) -> None:
        """Move every selected, movable row by ``delta`` positions.

        Re-reads the queue's own order before each move: a prior move in the same batch has already
        shifted everyone else's index, and moving off a snapshot taken before the batch started would
        send a row somewhere the queue never agreed to.

        :param delta: ``-1`` for Up, ``1`` for Down.
        """
        serials = self.__movable_selected_serials()
        ordered = serials if delta < 0 else list(reversed(serials))
        for serial in ordered:
            order = [status.serial for status in self.__queue.jobs()]
            current = order.index(serial)
            self.__queue.move(serial, max(0, current + delta))

    def __move_to_end(self, *, top: bool) -> None:
        """Move every selected, movable row to the top or the bottom of the movable run, preserving
        their relative order there.

        Both ends are built the same way: each move inserts its job right at the target index, ahead
        of whatever is already there, so the row processed *last* ends up closest to the edge. To land
        with the original top-to-bottom order intact, Top therefore processes its serials back to
        front (the first-selected job is moved into place last, landing first) and Bottom processes
        them front to back (the first-selected job is moved into place first, landing first after it).

        :param top: ``True`` for Top, ``False`` for Bottom.
        """
        serials = self.__movable_selected_serials()
        ordered = list(reversed(serials)) if top else serials
        target = 0 if top else self.__model.rowCount()
        for serial in ordered:
            self.__queue.move(serial, target)

    def __movable_selected_serials(self) -> list[int]:
        """The selected serials to move, in view order."""
        return movable_serials(self.__queue, [self.__model.status_at(row) for row in self.__selected_row_indices()])

    # endregion
