"""The task queue narrowed to the rows a reader came for: the record saves that have not landed (#497), or the tasks
that need a look (#633).

A save is a job like any other ([[appendices.task-queue#jobs]]), so the dock shows it among the rest; these are the
two views of the queue a reader asking *is my work on disk yet?* or *did something fail?* needs, and what the status
bar's counters open.
"""

from collections.abc import Callable
from typing import Final, override

from PySide6.QtCore import QModelIndex, QObject, QPersistentModelIndex, QSortFilterProxyModel
from rehuco_core import SAVE_RECORD_KIND, JobState, JobStatus

from .task_queue_model import TaskQueueModel
from .task_row_delegate import UNCLEAN_DONE, status_key

type ModelIndex = QModelIndex | QPersistentModelIndex
"""What Qt hands a model method; the persistent form arrives from a view holding onto an index."""

SETTLED_SAVE_STATES: Final = frozenset({JobState.DONE, JobState.CANCELED})
"""The states in which a save is no longer pending: it landed, or it was dropped on purpose.

``FAILED`` is deliberately absent: a failed save's edits are still only in memory, which is exactly what a
reader looking for pending saves has to be shown."""


def is_pending_save(status: JobStatus) -> bool:
    """Whether a row is a record save that has not landed -- the one predicate the filter and the counter share.

    :param status: the row to test.
    :returns: ``True`` for a save-kind job not in :data:`SETTLED_SAVE_STATES`.
    """
    return status.kind == SAVE_RECORD_KIND and status.state not in SETTLED_SAVE_STATES


NEEDS_A_LOOK_KEYS: Final = frozenset({JobState.FAILED, UNCLEAN_DONE})
"""The rows that need a look: failed, or ended with something left to act on (#712, #743) -- *Clear failed jobs*
takes them."""


def needs_a_look(status: JobStatus) -> bool:
    """Whether a row failed or finished not clean -- the one predicate the filter and the status bar's count share
    (#633).

    A save is left out: a failed one is a pending save (:func:`is_pending_save`), and that count already holds it.

    :param status: the row to test.
    :returns: ``True`` for a job that is not a save and whose row failed, or ended done or canceled and not clean.
    """
    return status.kind != SAVE_RECORD_KIND and status_key(status) in NEEDS_A_LOOK_KEYS


type RowPredicate = Callable[[JobStatus], bool]
"""What decides whether a row is shown."""


class TaskRowsFilter(QSortFilterProxyModel):
    """Keeps only the rows its predicate accepts while one is set; passes every row through while none is.

    Rows leave on their own as their saves land, or as they are retried: ``dynamicSortFilter`` (Qt's default)
    re-tests a row on every ``dataChanged`` the :class:`~.task_queue_model.TaskQueueModel` emits, so nothing here has
    to watch the queue.

    :param parent: optional Qt parent.
    """

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.__predicate: RowPredicate | None = None

    @property
    def predicate(self) -> RowPredicate | None:
        """What a row must satisfy to be shown, or ``None`` while every row is."""
        return self.__predicate

    def set_predicate(self, predicate: RowPredicate | None) -> None:
        """Show only the rows ``predicate`` accepts, or every row again.

        :param predicate: the test, or ``None`` to show every row.
        """
        if predicate == self.__predicate:
            return
        self.__predicate = predicate
        # invalidateFilter() is deprecated in this Qt version; invalidate() is the plain equivalent, and the re-sort
        # it adds is harmless -- this proxy never sorts, so rows keep the queue's own order
        self.invalidate()

    @override
    def filterAcceptsRow(self, source_row: int, source_parent: ModelIndex) -> bool:  # noqa: N802  (Qt API name)
        if self.__predicate is None:
            return True
        source = self.sourceModel()
        status = source.data(source.index(source_row, 0, source_parent), TaskQueueModel.Roles.STATUS)
        return isinstance(status, JobStatus) and self.__predicate(status)
