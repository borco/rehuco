"""The question asked before a Clear that takes more than the rows it was asked of: a parent that has not succeeded
takes the tasks waiting for it (#767, [[appendices.task-queue#parent]]).

**A list that scrolls, not a message box**: one sweep of a failed import can take thousands of rows, and a
`QMessageBox` grows with its text until its buttons are off the screen.
"""

from collections.abc import Sequence
from typing import Final

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QPushButton, QWidget
from rehuco_core import JobStatus, TaskQueue

from .clear_tasks_dialog_ui import Ui_ClearTasksDialog

INDENT: Final = "    "
"""What a task is set in by for each task above it that takes it along."""


class ClearTasksDialog(QDialog):
    """Says what a Clear is about to delete, and reads which way the owner wants it.

    **Refusing is the default button** and what Escape answers: nothing is deleted.

    :param message: the question.
    :param tasks: :meth:`listing`'s answer.
    :param choices: the buttons that go ahead, in the order they are added.
    :param parent: the widget the question is shown over.
    :param refuse: what the button that deletes nothing reads.
    """

    def __init__(
        self,
        message: str,
        tasks: str,
        choices: Sequence[str],
        parent: QWidget | None = None,
        *,
        refuse: str = "Cancel",
    ) -> None:
        super().__init__(parent)
        self.__ui: Final = Ui_ClearTasksDialog()
        self.__ui.setupUi(self)
        self.__ui.message_label.setText(message)
        self.__ui.tasks_edit.setPlainText(tasks)
        box = self.__ui.button_box
        self.__chosen: int | None = None
        self.__buttons: Final[list[QPushButton]] = []
        for index, text in enumerate(choices):
            button = box.addButton(text, QDialogButtonBox.ButtonRole.AcceptRole)
            button.setAutoDefault(False)
            button.clicked.connect(lambda _checked=False, index=index: self.__choose(index))
            self.__buttons.append(button)
        refusal = box.addButton(refuse, QDialogButtonBox.ButtonRole.RejectRole)
        refusal.setDefault(True)
        refusal.setFocus()
        box.rejected.connect(self.reject)

    def __choose(self, index: int) -> None:
        self.__chosen = index
        self.accept()

    def choose(self) -> int | None:
        """Show the dialog and wait for the answer.

        :returns: the index of the choice taken, or ``None`` when nothing is to be deleted.
        """
        self.__chosen = None
        self.exec()
        return self.__chosen

    @staticmethod
    def confirm(queue: TaskQueue, serials: Sequence[int], parent: QWidget) -> bool:
        """Ask before a Clear of ``serials`` that takes other tasks along.

        :param queue: the queue, asked as it is now.
        :param serials: the rows the Clear was asked of.
        :param parent: the widget the question is shown over.
        :returns: whether to go on: ``True`` too when there was nothing to ask.
        """
        tasks = ClearTasksDialog.listing(queue, serials)
        if tasks is None:
            return True
        count = len(tasks.splitlines())
        question = f"Clear {count} tasks? A task set in under another waits for it, and is deleted with it."
        dialog = ClearTasksDialog(question, tasks, ["Clear"], parent)
        picked = dialog.choose()
        dialog.deleteLater()
        return picked is not None

    @staticmethod
    def listing(queue: TaskQueue, serials: Sequence[int]) -> str | None:
        """The tasks a Clear of ``serials`` would delete, each one that takes others with it followed by them, set in.

        :param queue: the queue, asked as it is now.
        :param serials: the rows the Clear was asked of.
        :returns: one label a line; ``None`` when the Clear takes no task but those, so there is nothing to ask.
        """
        taken = queue.removed_with(*serials)
        if not taken:
            return None
        going = {*serials, *taken}
        under: dict[int | None, list[JobStatus]] = {}
        for status in queue.jobs():
            if status.serial in going:
                under.setdefault(status.parent if status.parent in going else None, []).append(status)
        lines: list[str] = []
        # a stack rather than a recursion: a chain of parents has no bound
        left = [(status, 0) for status in reversed(under.get(None, []))]
        while left:
            status, depth = left.pop()
            lines.append(INDENT * depth + status.label)
            left.extend((child, depth + 1) for child in reversed(under.get(status.serial, [])))
        return "\n".join(lines)
