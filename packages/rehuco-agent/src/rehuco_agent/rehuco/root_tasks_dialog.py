"""The question asked before a root with tasks is removed or pointed at another folder: which of them stay (#772,
[[appendices.task-queue#root-change]])."""

from collections.abc import Sequence
from typing import Final, override

from PySide6.QtCore import QByteArray
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QHeaderView, QWidget
from rehuco_core import RootTask

from ..settings.persistent_settings import persistent_settings
from ..settings.root_tasks_dialog_settings import RootTasksDialogSettings
from ..tasks.task_queue_widget import TASK_STATE_COLORS
from ..tasks.task_state_delegate import STATE_COLUMN_WIDTH, TaskStateDelegate
from .catalog_jobs import RootTaskAnswer
from .root_tasks_dialog_ui import Ui_RootTasksDialog
from .root_tasks_table_model import RootTasksColumn, RootTasksTableModel

TASKS_NOTE: Final = "These tasks name the root. The ticked ones stay in Tasks; the others are canceled."
"""What the ticks mean, said under the question."""


class RootTasksDialog(QDialog):
    """Asks whether to change a root, and lists the tasks that name it, each ticked to stay or not.

    **Refusing is the default button** and what Escape answers: nothing changes. Geometry is restored on construction
    and saved in :meth:`done`, which every exit path funnels through.

    :param title: the dialog's title.
    :param question: the question, saying what changes.
    :param accept: what the button that goes ahead reads.
    :param tasks: the tasks, in the queue's order.
    :param parent: the widget the question is shown over.
    """

    def __init__(
        self, title: str, question: str, accept: str, tasks: Sequence[RootTask], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.__ui: Final = Ui_RootTasksDialog()
        self.__ui.setupUi(self)
        self.setWindowTitle(title)
        self.__ui.message_label.setText(f"{question}\n\n{TASKS_NOTE}")

        self.__model: Final = RootTasksTableModel(tasks, self)
        table = self.__ui.tasks_table_view
        table.setModel(self.__model)
        table.setItemDelegateForColumn(RootTasksColumn.STATE, TaskStateDelegate(self, state_colors=TASK_STATE_COLORS))
        table.setCurrentIndex(self.__model.index(0, RootTasksColumn.STAYS))
        header = table.horizontalHeader()
        for column in (RootTasksColumn.STAYS, RootTasksColumn.KIND):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(RootTasksColumn.STATE, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(RootTasksColumn.STATE, STATE_COLUMN_WIDTH)
        header.setSectionResizeMode(RootTasksColumn.TASK, QHeaderView.ResizeMode.Stretch)

        box = self.__ui.button_box
        go = box.addButton(accept, QDialogButtonBox.ButtonRole.AcceptRole)
        go.setAutoDefault(False)
        refusal = box.addButton("Cancel", QDialogButtonBox.ButtonRole.RejectRole)
        refusal.setDefault(True)
        refusal.setFocus()
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)

        self.__settings: Final = RootTasksDialogSettings()
        self.__settings.load(persistent_settings())
        if self.__settings.geometry:
            self.restoreGeometry(QByteArray(self.__settings.geometry))

    @property
    def answer(self) -> RootTaskAnswer:
        """What the ticks say, whatever button was pressed."""
        return self.__model.answer

    @override
    def done(self, result: int) -> None:
        """Persist the dialog's geometry before closing, on every exit path.

        :param result: the dialog's result code, passed straight through to :meth:`QDialog.done`.
        """
        self.__settings.geometry = bytes(self.saveGeometry().data())
        self.__settings.save(persistent_settings())
        super().done(result)

    @staticmethod
    def choose(
        title: str, question: str, accept: str, tasks: Sequence[RootTask], parent: QWidget
    ) -> RootTaskAnswer | None:
        """Show the dialog and wait for the answer.

        :param title: the dialog's title.
        :param question: the question.
        :param accept: what the button that goes ahead reads.
        :param tasks: the tasks.
        :param parent: the widget the question is shown over.
        :returns: what becomes of the tasks; ``None`` when nothing is to change.
        """
        dialog = RootTasksDialog(title, question, accept, tasks, parent)
        try:
            return dialog.answer if dialog.exec() == QDialog.DialogCode.Accepted else None
        finally:
            dialog.deleteLater()
