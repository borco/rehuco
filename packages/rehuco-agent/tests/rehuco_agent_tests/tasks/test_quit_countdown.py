"""Tests for :class:`~rehuco_agent.tasks.QuitCountdown` (#770): it counts down, Quit quits at once, Cancel and Escape
call the quit off, the end of the count quits, and only one answer ever comes.
"""

from typing import Final

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton, QWidget
from pytest import fixture
from pytestqt.qtbot import QtBot
from rehuco_agent.tasks import QuitCountdown
from rehuco_agent.tasks.quit_countdown import QUIT_COUNTDOWN_MESSAGE, QUIT_COUNTDOWN_SECONDS

WAIT_MS: Final = 5000
"""How long a test waits for the countdown before calling it a failure, in milliseconds."""


# region Sample classes


# pylint: disable-next=too-few-public-methods  # it only listens
class Answers:
    """Counts the countdown's answers.

    :param countdown: the countdown listened to.
    """

    def __init__(self, countdown: QuitCountdown) -> None:
        self.quits = 0
        self.called_off = 0
        countdown.quit_now.connect(self.__on_quit)
        countdown.called_off.connect(self.__on_called_off)

    def __on_quit(self) -> None:
        self.quits += 1

    def __on_called_off(self) -> None:
        self.called_off += 1


def button(countdown: QuitCountdown, text: str) -> QPushButton:
    """The countdown's button reading ``text``.

    :param countdown: the countdown.
    :param text: what the button reads.
    :returns: the button.
    """
    return next(found for found in countdown.findChildren(QPushButton) if found.text() == text)


# endregion

# region Fixtures


@fixture(name="window")
def window_fixture(qtbot: QtBot) -> QWidget:
    """The window a countdown is shown over, shown.

    :param qtbot: owns the window.
    :returns: the window.
    """
    widget = QWidget()
    qtbot.addWidget(widget)
    widget.show()
    return widget


# endregion

# region Counting down


def test_it_says_how_long_is_left_and_starts_at_a_minute(window: QWidget) -> None:
    """Sixty seconds unless told otherwise, Quit the default.

    **Test steps:**

    * build a countdown with the default length
    * verify its text, the seconds left and the default button
    """
    countdown = QuitCountdown(window)

    assert countdown.seconds_left == QUIT_COUNTDOWN_SECONDS == 60
    assert countdown.text() == QUIT_COUNTDOWN_MESSAGE.format(seconds=60)
    assert countdown.defaultButton() is button(countdown, "Quit")
    countdown.deleteLater()


def test_the_end_of_the_count_quits(qtbot: QtBot, window: QWidget) -> None:
    """Nobody answers: it counts each second down, then quits, once.

    **Test steps:**

    * start a countdown of two seconds, and verify it is modal over the whole app
    * verify it reads one second left, then quits and closes
    """
    countdown = QuitCountdown(window, seconds=2)
    answers = Answers(countdown)

    countdown.start()
    assert countdown.windowModality() is Qt.WindowModality.ApplicationModal
    qtbot.waitUntil(lambda: countdown.seconds_left == 1, timeout=WAIT_MS)
    assert countdown.text() == QUIT_COUNTDOWN_MESSAGE.format(seconds=1)
    assert answers.quits == 0

    qtbot.waitUntil(lambda: answers.quits == 1, timeout=WAIT_MS)
    assert countdown.isHidden()
    qtbot.wait(50)
    assert (answers.quits, answers.called_off) == (1, 0)
    countdown.deleteLater()


def test_a_countdown_withdrawn_never_answers(qtbot: QtBot, window: QWidget) -> None:
    """Taken away with no answer, it hides and stops counting: its end never comes, nor does a later close answer.

    **Test steps:**

    * start a countdown of one second, and withdraw it
    * wait past the end of its count, then reject it
    * verify it is hidden and said nothing
    """
    countdown = QuitCountdown(window, seconds=1)
    answers = Answers(countdown)
    countdown.start()

    countdown.withdraw()
    qtbot.wait(1500)
    countdown.reject()

    assert countdown.isHidden()
    assert (answers.quits, answers.called_off) == (0, 0)
    countdown.deleteLater()


# endregion

# region Answering


def test_quit_quits_at_once(qtbot: QtBot, window: QWidget) -> None:
    """A click on Quit, long before the end.

    **Test steps:**

    * start a minute's countdown, click Quit, then close it
    * verify it quit once, never called off, and the count stopped
    """
    countdown = QuitCountdown(window)
    answers = Answers(countdown)
    countdown.start()
    qtbot.waitExposed(countdown)

    QTest.mouseClick(button(countdown, "Quit"), Qt.MouseButton.LeftButton)
    countdown.reject()  # a second answer, after the first, changes nothing

    assert (answers.quits, answers.called_off) == (1, 0)
    assert countdown.isHidden()
    assert countdown.seconds_left == 60
    countdown.deleteLater()


def test_cancel_and_escape_call_the_quit_off(qtbot: QtBot, window: QWidget) -> None:
    """Either way the quit is called off, and the end of the count never comes after it.

    **Test steps:**

    * start a one-second countdown and click Cancel; start another and press Escape
    * verify each called off once, and neither quit even after its count would have ended
    """
    clicked = QuitCountdown(window, seconds=1)
    by_click = Answers(clicked)
    clicked.start()
    qtbot.waitExposed(clicked)
    QTest.mouseClick(button(clicked, "Cancel"), Qt.MouseButton.LeftButton)

    escaped = QuitCountdown(window, seconds=1)
    by_key = Answers(escaped)
    escaped.start()
    qtbot.waitExposed(escaped)
    QTest.keyClick(escaped, Qt.Key.Key_Escape)

    qtbot.wait(1200)
    assert (by_click.quits, by_click.called_off) == (0, 1)
    assert (by_key.quits, by_key.called_off) == (0, 1)
    clicked.deleteLater()
    escaped.deleteLater()


def test_closing_its_window_calls_the_quit_off(qtbot: QtBot, window: QWidget) -> None:
    """Closed by its title bar, the countdown says Cancel, and the end of its count never quits after it.

    **Test steps:**

    * start a one-second countdown and close its window
    * verify it called off once, and did not quit once its count would have ended
    """
    countdown = QuitCountdown(window, seconds=1)
    answers = Answers(countdown)
    countdown.start()
    qtbot.waitExposed(countdown)

    countdown.close()

    qtbot.wait(1200)
    assert (answers.quits, answers.called_off) == (0, 1)
    countdown.deleteLater()


# endregion
