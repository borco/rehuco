"""The table of the tasks a change of a root offers a choice about: each ticked to stay or not (#772,
[[appendices.task-queue#root-change]])."""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import IntEnum
from typing import Any, Final, override

from borco_pyside.logging import BAND_TINT_ALPHA
from PySide6.QtCore import QAbstractTableModel, QModelIndex, QObject, QPersistentModelIndex, Qt
from PySide6.QtGui import QBrush, QColor
from rehuco_core import RECORD_MOVE_KIND, RootChange, RootTask

from ..fields.colors import LIBRARY_TASK_COLOR, MOVE_TASK_COLOR, SCAN_TASK_COLOR
from ..tasks.task_queue_model import TaskQueueModel, state_text
from .catalog_jobs import RootTaskAnswer

INDENT: Final = "    "
"""What a task is set in by under the one it waits for."""

type ModelIndex = QModelIndex | QPersistentModelIndex
"""What Qt hands a model method; the persistent form arrives from a view holding onto an index."""


class RootTasksColumn(IntEnum):
    """The table's columns, in order."""

    STAYS = 0
    STATE = 1
    KIND = 2
    TASK = 3


HEADERS: Final = {
    RootTasksColumn.STAYS: "Keep",
    RootTasksColumn.STATE: "State",
    RootTasksColumn.KIND: "Kind",
    RootTasksColumn.TASK: "Task",
}
"""Each column's header."""


@dataclass(frozen=True)
class TaskCategory:
    """One of the three kinds of task told apart in the table.

    :param name: what the Kind column says.
    :param color: what its cell is tinted with.
    """

    name: str
    color: str

    @staticmethod
    def of(task: RootTask) -> TaskCategory:
        """The category of a task: a move, whatever a change cancels unless it is kept, or the rest.

        :param task: the task.
        :returns: its category.
        """
        if task.status.kind == RECORD_MOVE_KIND:
            return MOVE_CATEGORY
        return SCAN_CATEGORY if task.change is RootChange.CANCEL else LIBRARY_CATEGORY


MOVE_CATEGORY: Final = TaskCategory("Move", MOVE_TASK_COLOR)
SCAN_CATEGORY: Final = TaskCategory("Scan", SCAN_TASK_COLOR)
LIBRARY_CATEGORY: Final = TaskCategory("Library work", LIBRARY_TASK_COLOR)


class RootTasksTableModel(QAbstractTableModel):
    """The tasks in the queue's order, each ticked as its job says: :attr:`~rehuco_core.RootChange.KEEP` stays.

    **A task waiting for another of them has no tick of its own**: it goes with the one it waits for, without which it
    could never run ([[appendices.task-queue#parent]]), so it is set in, grayed, and shows that one's tick.

    :param tasks: the tasks.
    :param parent: optional Qt parent.
    """

    def __init__(self, tasks: Sequence[RootTask], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.__tasks: Final = tuple(tasks)
        self.__kept: Final = {task.status.serial for task in tasks if task.change is RootChange.KEEP}
        """The serials ticked, among the tasks that wait for no other of them."""
        parents = {task.status.serial: task.status.parent for task in tasks}
        self.__above: Final[dict[int, tuple[int, ...]]] = {}
        """The listed tasks each one waits for, the nearest first."""
        for serial in parents:
            above: list[int] = []
            waits_for = parents[serial]
            while waits_for is not None and waits_for in parents:
                above.append(waits_for)
                waits_for = parents[waits_for]
            self.__above[serial] = tuple(above)  # pylint: disable=unsupported-assignment-operation

    @property
    def answer(self) -> RootTaskAnswer:
        """What the ticks say of every task."""
        serials = {task.status.serial for task in self.__tasks}
        kept = {serial for serial in serials if self.__stays(serial)}
        return RootTaskAnswer(frozenset(kept), frozenset(serials - kept))

    def __stays(self, serial: int) -> bool:
        """Whether a task is ticked, by itself or by the topmost one it waits for."""
        above = self.__above[serial]
        return (above[-1] if above else serial) in self.__kept

    @override
    def rowCount(self, parent: ModelIndex = QModelIndex()) -> int:  # noqa: B008  # Qt's own default
        """How many tasks there are.

        :param parent: the parent; only the root has rows.
        :returns: the count.
        """
        return 0 if parent.isValid() else len(self.__tasks)

    @override
    def columnCount(self, parent: ModelIndex = QModelIndex()) -> int:  # noqa: B008  # Qt's own default
        """How many columns there are.

        :param parent: the parent; only the root has columns.
        :returns: the count.
        """
        return 0 if parent.isValid() else len(RootTasksColumn)

    @override
    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        """A column's header.

        :param section: the column.
        :param orientation: only horizontal headers are named.
        :param role: only the display role is answered.
        :returns: its name; ``None`` otherwise.
        """
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return HEADERS[RootTasksColumn(section)]
        return None

    @override
    def data(self, index: ModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        """What a cell shows; the state's glyph is drawn off the status, as the Tasks dock's is.

        :param index: the cell.
        :param role: the role asked.
        :returns: the value; ``None`` for one the cell does not answer.
        """
        if not index.isValid():
            return None
        task = self.__tasks[index.row()]
        status = task.status
        if role == TaskQueueModel.Roles.STATUS:
            return status
        value: Any = None
        match RootTasksColumn(index.column()):
            case RootTasksColumn.STAYS if role == Qt.ItemDataRole.CheckStateRole:
                value = Qt.CheckState.Checked if self.__stays(status.serial) else Qt.CheckState.Unchecked
            case RootTasksColumn.STATE if role in (Qt.ItemDataRole.ToolTipRole, Qt.ItemDataRole.AccessibleTextRole):
                value = state_text(status)
            case RootTasksColumn.KIND:
                value = self.__kind_data(TaskCategory.of(task), role)
            case RootTasksColumn.TASK if role == Qt.ItemDataRole.DisplayRole:
                value = INDENT * len(self.__above[status.serial]) + status.label
            case RootTasksColumn.TASK if role == Qt.ItemDataRole.ToolTipRole:
                value = status.label
        return value

    @staticmethod
    def __kind_data(category: TaskCategory, role: int) -> Any:
        """What a Kind cell shows: the category's name on its tint.

        :param category: the category.
        :param role: the role asked.
        :returns: the value; ``None`` for one the cell does not answer.
        """
        if role == Qt.ItemDataRole.DisplayRole:
            return category.name
        if role == Qt.ItemDataRole.BackgroundRole:
            tint = QColor(category.color)
            tint.setAlpha(BAND_TINT_ALPHA)
            return QBrush(tint)
        return None

    @override
    def setData(self, index: ModelIndex, value: Any, role: int = Qt.ItemDataRole.EditRole) -> bool:
        """Tick or untick a task, and with it those that wait for it.

        :param index: the cell; only the Keep column of a task with its own tick takes a value.
        :param value: the check state.
        :param role: only the check state role is taken.
        :returns: whether it changed.
        """
        if role != Qt.ItemDataRole.CheckStateRole or not self.flags(index) & Qt.ItemFlag.ItemIsUserCheckable:
            return False
        serial = self.__tasks[index.row()].status.serial
        ticked = Qt.CheckState(value) == Qt.CheckState.Checked
        if ticked == (serial in self.__kept):
            return False
        if ticked:
            self.__kept.add(serial)
        else:
            self.__kept.discard(serial)
        last = self.index(self.rowCount() - 1, RootTasksColumn.STAYS)
        self.dataChanged.emit(self.index(0, RootTasksColumn.STAYS), last, [Qt.ItemDataRole.CheckStateRole])
        return True

    @override
    def flags(self, index: ModelIndex) -> Qt.ItemFlag:
        """How a cell takes input: the Keep column is checkable; a task that goes with another takes none.

        :param index: the cell.
        :returns: its flags.
        """
        if not index.isValid() or self.__above[self.__tasks[index.row()].status.serial]:
            return Qt.ItemFlag.NoItemFlags
        base = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        return base | Qt.ItemFlag.ItemIsUserCheckable if index.column() == RootTasksColumn.STAYS else base
