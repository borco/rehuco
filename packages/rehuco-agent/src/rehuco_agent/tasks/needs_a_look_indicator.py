"""The status bar's count of tasks that failed or finished with something to act on (#633) -- so a failure is told
even when the document that started the task, or the Documents dock itself, is closed.
"""

from typing import Final

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QToolButton, QWidget

from .task_queue_model import TaskQueueModel
from .task_rows_filter import needs_a_look


class NeedsALookIndicator(QToolButton):
    """A compact, permanent status bar widget counting the tasks that need a look.

    Rides :attr:`~.task_queue_model.TaskQueueModel.snapshot_taken`, for the reason
    :class:`~.pending_saves_indicator.PendingSavesIndicator` does: the queue's listener calls arrive on whichever
    thread a job changed on.

    **Quiet.** Hidden at zero, never a popup, and counted off the rows, so it goes when they do (Retry, Clear) and
    comes back after a restart with them. It stands beside the document's own banner, which says the same where the
    document is open.

    Clicking it does nothing on its own -- see :attr:`clicked` (inherited from ``QAbstractButton``); the caller wires
    that to showing those rows (:meth:`~.task_queue_widget.TaskQueueWidget.show_needs_a_look`).

    :param model: the dock's own model to follow, rather than a second listener on the queue itself.
    :param parent: optional Qt parent.
    """

    def __init__(self, model: TaskQueueModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.__model: Final = model
        self.setAutoRaise(True)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Show the tasks that failed or finished with something to look at.")
        model.snapshot_taken.connect(self.__resync)
        self.__resync()

    def __resync(self) -> None:
        """Show or hide, and re-count, off the model's current rows -- called at construction and after every
        re-snapshot.
        """
        count = sum(1 for row in range(self.__model.rowCount()) if needs_a_look(self.__model.status_at(row)))
        self.setVisible(count > 0)
        if count:
            self.setText(f"{count} task needs a look" if count == 1 else f"{count} tasks need a look")
