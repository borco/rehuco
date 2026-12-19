"""The question a quit asks while a task runs, or when quitting would lose work (#770, #202,
[[appendices.task-queue#teardown]]): *Finish and Quit*, *Finish All and Quit*, *Quit* or *Cancel*.
"""

from collections.abc import Sequence
from enum import Enum, auto, unique
from typing import Final

from PySide6.QtWidgets import QAbstractButton, QMessageBox, QWidget
from rehuco_core import FINISHED_JOB_STATES, JobState, JobStatus, TaskQueue

from .quit_job import QuitJob
from .task_progress_renderers import progress_text, step_text
from .task_queue_model import state_text

QUIT_QUESTION_TITLE: Final = "Quit rehuco"
"""The question's window title."""

FINISH_TEXT: Final = "Finish and Quit"
"""The button that lets the running jobs end, then quits."""

FINISH_ALL_TEXT: Final = "Finish All and Quit"
"""The button that lets every job end, then quits."""

QUIT_TEXT: Final = "Quit"
"""The button that quits now."""

NOTHING_RUNNING_MESSAGE: Final = "No task is running."
"""What a question asked again says when nothing runs."""


@unique
class QuitChoice(Enum):
    """What a quit was answered with."""

    FINISH = auto()
    """Let the running jobs end, start no other, then quit."""

    FINISH_ALL = auto()
    """Let every job end, those queued meanwhile too, then quit."""

    QUIT = auto()
    """Quit now: *pause, wait, save, shut down*."""

    CANCEL = auto()
    """Stay open, nothing changed."""


class QuitQuestion:
    """Asks how to quit, and names what the answer is about.

    **Asked only when there is something to ask** (#202): a job running, or one that quitting would lose -- one not
    :attr:`~rehuco_core.JobStatus.safely_interruptible`, or not :attr:`~rehuco_core.JobStatus.persistable`. A queue
    of waiting rows only is saved waiting, so it asks nothing. The scheduled quit's own row is never counted.

    **Finish and Quit** is shown while a job runs, and is the default; **Finish All and Quit** while a queued job could
    still start. **Quit** and **Cancel** always; Cancel is what Escape answers, and the default when no Finish is shown,
    as the loss question's *No* was.
    """

    @staticmethod
    def ask(queue: TaskQueue, parent: QWidget, *, ask_always: bool = False, ignore: int | None = None) -> QuitChoice:
        """Ask, when there is something to ask.

        :param queue: the queue, read as it is now.
        :param parent: the window the question is shown over.
        :param ask_always: whether to ask even with nothing to ask about: a quit is already scheduled.
        :param ignore: the scheduled quit's own serial, or ``None``.
        :returns: the answer; :attr:`QuitChoice.QUIT` without a question when there was nothing to ask.
        """
        statuses = [status for status in queue.jobs() if status.serial != ignore]
        running = [status for status in statuses if status.state is JobState.RUNNING]
        queued = [
            status for status in QuitJob.left(statuses, None, starts=True, me=None) if status.state is JobState.QUEUED
        ]
        at_risk = [
            status
            for status in statuses
            if status.state not in FINISHED_JOB_STATES and not (status.safely_interruptible and status.persistable)
        ]
        if not (running or at_risk or ask_always):
            return QuitChoice.QUIT

        box = QMessageBox(parent)
        box.setWindowTitle(QUIT_QUESTION_TITLE)
        box.setIcon(QMessageBox.Icon.Question if not at_risk else QMessageBox.Icon.Warning)
        box.setText(QuitQuestion.message(running, queued, at_risk))
        choices: dict[QAbstractButton, QuitChoice] = {}
        finish = box.addButton(FINISH_TEXT, QMessageBox.ButtonRole.AcceptRole) if running else None
        if finish is not None:
            choices[finish] = QuitChoice.FINISH
        finish_all = box.addButton(FINISH_ALL_TEXT, QMessageBox.ButtonRole.AcceptRole) if queued else None
        if finish_all is not None:
            choices[finish_all] = QuitChoice.FINISH_ALL
        choices[box.addButton(QUIT_TEXT, QMessageBox.ButtonRole.AcceptRole)] = QuitChoice.QUIT
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        choices[cancel] = QuitChoice.CANCEL
        box.setDefaultButton(finish or finish_all or cancel)
        box.setEscapeButton(cancel)
        box.exec()
        answer = choices.get(box.clickedButton(), QuitChoice.CANCEL)
        box.deleteLater()
        return answer

    @staticmethod
    def message(running: Sequence[JobStatus], queued: Sequence[JobStatus], at_risk: Sequence[JobStatus]) -> str:
        """What the question says: what runs, how much more is queued, and what quitting now would lose.

        :param running: the running jobs, one per chain.
        :param queued: the queued jobs that could still start.
        :param at_risk: the unfinished jobs quitting would lose.
        :returns: the text.
        """
        lines: list[str] = []
        if running:
            head = "A task is running" if len(running) == 1 else f"{len(running)} tasks are running"
            if queued:
                head += f", {len(queued)} more {'is' if len(queued) == 1 else 'are'} queued"
            lines.append(head + ":")
            lines.extend(f"    {QuitQuestion.__line(status)}" for status in running)
        if at_risk:
            unsafe = sum(1 for status in at_risk if not status.safely_interruptible)
            unsaved = sum(1 for status in at_risk if not status.persistable)
            if lines:
                lines.append("")
            lines.append(f"{len(at_risk)} unfinished task(s) will not survive quitting now:")
            if unsafe:
                lines.append(f"{unsafe} cannot be stopped part-way without leaving something behind.")
            if unsaved:
                lines.append(f"{unsaved} will not be saved, and will be lost.")
        return "\n".join(lines) or NOTHING_RUNNING_MESSAGE

    @staticmethod
    def __line(status: JobStatus) -> str:
        """One running job, as the question names it.

        :param status: the job.
        :returns: its label, then what it is doing.
        """
        detail = step_text(status) or progress_text(status) or state_text(status)
        return f"{status.label}   {detail}"
