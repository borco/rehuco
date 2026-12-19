"""The scheduled quit (#770, [[appendices.task-queue#teardown]]): the Quit row in Tasks, whether the queue starts its
jobs meanwhile, and the countdown once the row's wait is over.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Final

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QWidget
from rehuco_core import JobState, TaskQueue

from .quit_countdown import QUIT_COUNTDOWN_SECONDS, QuitCountdown
from .quit_job import QuitJob
from .quit_question import QuitChoice
from .task_queue_model import TaskQueueModel


# Each one thing the quit is: the queue and the window it acts on, the countdown's length, the row's job and serial,
# whether it holds starts, the countdown shown, how the window comes forward, what was last seen of the row, the
# holds on its due, and the marshaler its job's word crosses threads by.
# pylint: disable-next=too-many-instance-attributes
class QuitScheduler(QObject):
    """Owns the one scheduled quit, on the GUI thread.

    - **Finish and Quit** waits for the jobs running now and turns the queue's
      :attr:`~rehuco_core.TaskQueue.autostart` off, so no other job starts; every row keeps its state.
      **Finish All and Quit** waits for every job and leaves the queue starting them. Asked again, the Quit row is
      retargeted rather than added twice: Finish after Finish All waits for the running jobs only.
    - **The row is the quit's handle**: cleared or canceled, the quit is called off and jobs start again; paused, jobs
      start again until it is resumed. Read off :attr:`~.task_queue_model.TaskQueueModel.snapshot_taken`.
    - **Its wait over**, no job starts while :class:`~.quit_countdown.QuitCountdown` counts down: its Quit, or the end
      of the count, emits :attr:`quit_now`; its Cancel calls the quit off. The row runs on under it until the
      countdown is answered, and the countdown, modal over the whole app, is the quit's only handle meanwhile.

    :param queue: the app's queue.
    :param model: the Tasks dock's model, followed rather than a second listener on the queue.
    :param window: the window the countdown is shown over.
    :param countdown_seconds: how long the countdown counts down from.
    :param bring_forward: how the window is brought forward before the countdown, a window hidden to tray included;
        ``show`` and ``raise_`` when not given.
    """

    quit_now = Signal()
    """The app is to quit now, asking nothing more about its tasks."""

    class Marshaler(QObject):
        """Carries "the Quit row's wait is over" from its worker thread to the GUI thread, and nothing else -- the
        shape :class:`~.task_queue_model.TaskQueueModel.Marshaler` has, for its reason."""

        due_reached = Signal(object, int)
        """The wait of a Quit row's job is over, for the round given."""

    def __init__(
        self,
        queue: TaskQueue,
        model: TaskQueueModel,
        window: QWidget,
        countdown_seconds: int = QUIT_COUNTDOWN_SECONDS,
        bring_forward: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(window)
        self.__queue: Final = queue
        self.__window: Final = window
        self.__countdown_seconds: Final = countdown_seconds
        self.__job: QuitJob | None = None
        self.__serial: int | None = None
        self.__holds_starts = False
        """Whether the quit asked for, while its row waits, holds every other start: Finish and Quit."""
        self.__countdown: QuitCountdown | None = None
        self.__bring_forward: Final = bring_forward or (lambda: (window.show(), window.raise_()))
        self.__row_paused = False
        """Whether the Quit row was paused when last seen: starts are set as it goes in or out of paused, and only
        then, so a look at a running row never undoes what its own job set."""
        self.__due_holds = 0
        """How many :meth:`holding_due` blocks are open."""
        self.__due_waiting: int | None = None
        """The round the Quit row came due for while held, or ``None``."""
        self.__marshaler: Final = QuitScheduler.Marshaler(self)
        self.__marshaler.due_reached.connect(self.__on_due, Qt.ConnectionType.QueuedConnection)
        model.snapshot_taken.connect(self.__follow_row)

    @property
    def active(self) -> bool:
        """Whether a quit is scheduled."""
        return self.__serial is not None

    @property
    def serial(self) -> int | None:
        """The Quit row's serial, or ``None`` when no quit is scheduled."""
        return self.__serial

    @property
    def counting_down(self) -> bool:
        """Whether the countdown is shown."""
        return self.__countdown is not None

    def schedule(self, choice: QuitChoice) -> None:
        """Schedule the quit, or change what the one scheduled waits for.

        :param choice: :attr:`~.quit_question.QuitChoice.FINISH` or :attr:`~.quit_question.QuitChoice.FINISH_ALL`.
        :raises ValueError: for any other choice.
        """
        if choice not in (QuitChoice.FINISH, QuitChoice.FINISH_ALL):
            raise ValueError(f"A quit is scheduled to finish, never to {choice.name}.")
        self.__holds_starts = choice is QuitChoice.FINISH
        waits_for = None
        if self.__holds_starts:
            waits_for = [
                status.serial
                for status in self.__queue.jobs()
                if status.state is JobState.RUNNING and status.serial != self.__serial
            ]
        if self.__job is not None and self.__serial is not None:
            # starts first, the new target second: its job, woken by the retarget, must look at the queue as it is to
            # be, or a Finish All would find starts still held, nothing bound to run, and its wait over at once
            self.__queue.autostart = not self.__holds_starts
            self.__job.wait_for(waits_for)
            status = next((found for found in self.__queue.jobs() if found.serial == self.__serial), None)
            if status is not None and status.state is JobState.PAUSED:
                self.__row_paused = False
                self.__queue.resume_job(self.__serial)  # asked again, the quit is wanted now
            return
        self.__queue.autostart = not self.__holds_starts
        job = QuitJob(self.__queue, waits_for, self.__marshaler.due_reached.emit)
        self.__job = job
        self.__serial = self.__queue.enqueue(job, always_starts=True)

    @contextmanager
    def holding_due(self) -> Iterator[None]:
        """Hold the countdown back through the block: a close's own dialogs, whose event loop would otherwise show it,
        and run it out into a close Qt ignores as re-entrant. A row due meanwhile counts down once the block ends.

        :yields: nothing.
        """
        self.__due_holds += 1
        try:
            yield
        finally:
            self.__due_holds -= 1
        if not self.__due_holds and self.__due_waiting is not None:
            waited, self.__due_waiting = self.__due_waiting, None
            self.__on_due(self.__job, waited)

    def call_off(self) -> None:
        """Call the scheduled quit off, its row cleared, and let the jobs start again."""
        self.__forget()
        self.__queue.autostart = True

    def stop(self) -> None:
        """Take the scheduled quit's row away for a quit that goes on now, leaving starts as they are: whatever the
        quit's own pause holds is held anyway, and nothing must start before it.
        """
        self.__forget()

    def __forget(self) -> None:
        serial, job = self.__serial, self.__job
        self.__job = None
        self.__serial = None
        self.__row_paused = False
        self.__due_waiting = None
        self.__take_countdown_away()
        if job is not None:
            job.release()  # it runs on under the countdown
        if serial is not None:
            self.__queue.remove(serial)

    def __take_countdown_away(self) -> None:
        """Take the countdown off the screen with no answer, if it is shown."""
        if self.__countdown is not None:
            countdown, self.__countdown = self.__countdown, None
            countdown.withdraw()  # a deferred delete waits out any nested loop, and the count must not go on in it
            countdown.deleteLater()

    def __follow_row(self) -> None:
        """Follow the Quit row: cleared or canceled, the quit is called off; paused, it holds no start."""
        if self.__serial is None or self.__countdown is not None:
            return
        status = next((status for status in self.__queue.jobs() if status.serial == self.__serial), None)
        if status is None or status.state in (JobState.CANCELED, JobState.FAILED):
            self.__forget()
            self.__queue.autostart = True
            return
        paused = status.state is JobState.PAUSED
        if paused != self.__row_paused and status.state is not JobState.DONE:
            self.__row_paused = paused
            self.__queue.autostart = paused or not self.__holds_starts

    def __on_due(self, job: QuitJob | None, waited: int) -> None:
        """The Quit row's wait is over: hold every start and count down.

        :param job: the job whose wait is over; a word from one no longer the quit's is passed over.
        :param waited: the round its wait was for; a word about an earlier one is passed over too.
        """
        if job is None or job is not self.__job or waited != job.round or self.__countdown is not None:
            return
        if self.__due_holds:
            self.__due_waiting = waited
            return
        self.__queue.autostart = False
        self.__bring_forward()  # hidden to tray too: the countdown is to be seen
        countdown = QuitCountdown(self.__window, self.__countdown_seconds)
        self.__countdown = countdown
        countdown.quit_now.connect(self.__on_quit_now)
        countdown.called_off.connect(self.call_off)
        countdown.start()

    def __on_quit_now(self) -> None:
        self.stop()
        self.quit_now.emit()
