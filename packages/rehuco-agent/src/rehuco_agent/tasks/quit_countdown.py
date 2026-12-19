"""The last word before a scheduled quit (#770, [[appendices.task-queue#teardown]]): the tasks it waited for have
ended, and the app quits when the count reaches 0, unless someone says otherwise first.
"""

from typing import Final, override

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QMessageBox, QWidget

QUIT_COUNTDOWN_SECONDS: Final = 60
"""How long the countdown gives someone to stay, in seconds."""

QUIT_COUNTDOWN_TITLE: Final = "Quit rehuco"
"""The countdown's window title."""

QUIT_COUNTDOWN_MESSAGE: Final = "The tasks have finished. rehuco quits in {seconds} s."
"""What it says, formatted with the seconds left."""

QUIT_COUNTDOWN_TICK_MS: Final = 1000
"""How often the seconds left are counted down, in milliseconds."""


class QuitCountdown(QMessageBox):
    """Counts down to the quit, with **Quit** (the default) and **Cancel** (Escape too).

    **Shown, never executed**: :meth:`start` shows it and returns, so the event loop keeps turning -- the timer, and
    the queue's rows behind it. **Modal over the whole app**, a torn-out document or Tasks window included: nothing
    is saved, started or cleared under it, so the countdown is the quit's only handle while it is shown. The answer
    is a signal, whichever comes first, and only one: Quit
    or the count reaching 0 emits :attr:`quit_now`; Cancel, Escape or its window's close emits :attr:`called_off`.

    :param parent: the window the countdown is shown over.
    :param seconds: how long it counts down from.
    """

    quit_now = Signal()
    """The app is to quit now: Quit was pressed, or the count reached 0."""

    called_off = Signal()
    """The quit is called off: Cancel, Escape, or its window closed."""

    def __init__(self, parent: QWidget | None = None, seconds: int = QUIT_COUNTDOWN_SECONDS) -> None:
        super().__init__(parent)
        self.__left = seconds
        self.__answered = False
        self.setWindowTitle(QUIT_COUNTDOWN_TITLE)
        self.setIcon(QMessageBox.Icon.Question)
        self.__quit: Final = self.addButton("Quit", QMessageBox.ButtonRole.AcceptRole)
        self.__cancel: Final = self.addButton(QMessageBox.StandardButton.Cancel)
        self.setDefaultButton(self.__quit)
        self.setEscapeButton(self.__cancel)
        self.__timer: Final = QTimer(self)
        self.__timer.setInterval(QUIT_COUNTDOWN_TICK_MS)
        self.__timer.timeout.connect(self.__tick)
        self.buttonClicked.connect(self.__on_clicked)
        self.__reword()

    @property
    def seconds_left(self) -> int:
        """How many seconds are left before the quit."""
        return self.__left

    def start(self) -> None:
        """Show the countdown, modal over the whole app, and start counting; returns at once."""
        self.setWindowModality(Qt.WindowModality.ApplicationModal)  # open() would make it modal over its window only
        self.__timer.start()
        self.show()

    def withdraw(self) -> None:
        """Take the countdown away with no answer: it stops counting and hides, and never says anything after."""
        self.__answered = True
        self.__timer.stop()
        self.hide()

    @override
    def reject(self) -> None:
        """Closed by its title bar, or by a close of its own: the quit is called off, as by Cancel."""
        self.__answer(quits=False)

    def __tick(self) -> None:
        self.__left -= 1
        if self.__left <= 0:
            self.__answer(quits=True)
            return
        self.__reword()

    def __reword(self) -> None:
        self.setText(QUIT_COUNTDOWN_MESSAGE.format(seconds=self.__left))

    def __on_clicked(self, button: object) -> None:
        self.__answer(quits=button is self.__quit)

    def __answer(self, *, quits: bool) -> None:
        """Stop counting, close, and say which way it went -- once, whatever comes after.

        :param quits: whether the app is to quit.
        """
        if self.__answered:
            return
        self.__answered = True
        self.__timer.stop()
        self.done(0)
        if quits:
            self.quit_now.emit()
        else:
            self.called_off.emit()
