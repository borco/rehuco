"""Tests for MainWindow's quit on close: an accepted close always quits the app, floating docks or not (#507), and
what a close asks while a task runs (#770)."""

from typing import Final

from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton
from pytest import mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.documents.document_sessions import PLAYBACK_WRITE_TIMEOUT
from rehuco_agent.documents.documents_dock import DocumentsDock
from rehuco_agent.main_window import MainWindow
from rehuco_agent.node_host import NodeHost
from rehuco_agent.tasks import QuitChoice, QuitCountdown, QuitQuestion
from rehuco_agent.tasks.quit_job import COUNTING_DOWN_STEP, QUIT_JOB_LABEL
from rehuco_core import TaskQueue

from rehuco_agent_tests.tasks.test_task_queue_model import GatedJob
from rehuco_agent_tests.test_main_window import browsers_dock_widget, float_open_settings_dock

pytestmark = mark.usefixtures("stub_settings_pages", "stub_sub_docks")
"""Every window here is built over stub settings pages, and every document it opens over stub sub-docks (#545), but
where a test asks for the real ones (``real_settings_pages``, ``real_sub_docks``)."""

TIMEOUT: Final = 5.0
"""How long a test waits for a job's worker before calling it a failure, in seconds."""

WAIT_MS: Final = 5000
"""How long a test waits for the window before calling it a failure, in milliseconds."""


def test_an_accepted_close_quits_the_app_even_with_floating_docks_still_up(
    mocker: MockerFixture, qtbot: QtBot, real_path_stat: None
) -> None:
    """Closing the main window with tray mode off quits the app explicitly, so a floated Settings or Browsers
    window -- a top-level window Qt never counts as closed with this one -- cannot keep a headless process alive
    (#507).

    **Test steps:**

    * build the window, float the Settings dock and the Browsers dock, show both containers
    * spy on ``QApplication.quit`` and deliver an accepted close with no tray icon
    * verify ``quit`` was called exactly once
    """
    del real_path_stat
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    settings = float_open_settings_dock(window)
    browsers_dock = browsers_dock_widget(window)
    browsers_dock.toggleView(True)
    browsers_dock.setFloating()
    settings.show()
    quit_call = mocker.patch.object(QApplication, "quit")

    event = QCloseEvent()
    window.closeEvent(event)

    assert event.isAccepted()
    quit_call.assert_called_once()


def test_a_refused_close_does_not_quit(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A close the dirty-document guard refuses leaves the app running (#507 must not quit past a canceled
    prompt).

    **Test steps:**

    * build the window and make the dirty-document guard refuse
    * spy on ``QApplication.quit`` and deliver a close
    * verify the event is ignored and ``quit`` was never called
    """
    window = MainWindow()
    qtbot.addWidget(window)
    mocker.patch("rehuco_agent.main_window.confirm_and_save_dirty", return_value=False)
    quit_call = mocker.patch.object(QApplication, "quit")

    event = QCloseEvent()
    window.closeEvent(event)

    assert not event.isAccepted()
    quit_call.assert_not_called()


def test_an_accepted_close_stops_the_node_before_anything_else_is_torn_down(
    mocker: MockerFixture, qtbot: QtBot, real_path_stat: None
) -> None:
    """The node host is stopped first thing once the guards pass (#506), ahead of the catalog's detach.

    **Test steps:**

    * build the window; record the order of ``NodeHost.stop`` and the root catalog's ``detach``
    * deliver an accepted close
    * verify ``stop`` ran once, before ``detach``
    """
    del real_path_stat
    window = MainWindow()
    qtbot.addWidget(window)
    order: list[str] = []
    mocker.patch.object(NodeHost, "stop", side_effect=lambda: order.append("stop"))
    mocker.patch.object(window._MainWindow__root_catalog, "detach", side_effect=lambda: order.append("detach"))  # type: ignore[attr-defined]  # pylint: disable=protected-access
    mocker.patch.object(QApplication, "quit")

    window.closeEvent(QCloseEvent())

    assert order == ["stop", "detach"]


def test_an_accepted_close_stops_the_players_and_waits_for_what_they_recorded(
    mocker: MockerFixture, qtbot: QtBot, real_path_stat: None
) -> None:
    """A video still playing as the app quits is stopped where it is, and the progress it recorded is written before
    the process goes: the thread that writes it is a daemon (#317).

    **Test steps:**

    * build the window and spy on the Documents dock's ``stop_playback``
    * deliver an accepted close
    * verify it was called once, with the time quitting allows for the writes
    """
    del real_path_stat
    window = MainWindow()
    qtbot.addWidget(window)
    mocker.patch.object(QApplication, "quit")
    stop_playback = mocker.patch.object(DocumentsDock, "stop_playback")

    window.closeEvent(QCloseEvent())

    stop_playback.assert_called_once_with(PLAYBACK_WRITE_TIMEOUT)


def test_a_refused_close_leaves_the_players_playing(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Stopping a video is part of going, not of being asked: a close the dirty-document guard refuses leaves it
    playing (#317).

    **Test steps:**

    * build the window, make the dirty-document guard refuse, and spy on ``stop_playback``
    * deliver a close
    * verify nothing was stopped
    """
    window = MainWindow()
    qtbot.addWidget(window)
    mocker.patch("rehuco_agent.main_window.confirm_and_save_dirty", return_value=False)
    stop_playback = mocker.patch.object(DocumentsDock, "stop_playback")

    window.closeEvent(QCloseEvent())

    stop_playback.assert_not_called()


# region Asking while a task runs (#770)


def countdown_of(window: MainWindow) -> QuitCountdown | None:
    """The countdown a scheduled quit shows over the window, if it is shown.

    :param window: the window.
    :returns: the countdown, or ``None``.
    """
    shown = [found for found in window.findChildren(QuitCountdown) if found.isVisible()]
    return shown[0] if shown else None


def queue_of(window: MainWindow) -> TaskQueue:
    """The window's task queue.

    :param window: the window.
    :returns: its queue.
    """
    return window._MainWindow__task_queue  # type: ignore[attr-defined]  # pylint: disable=protected-access


def test_finish_and_quit_keeps_the_window_open_until_the_countdown_quits(
    mocker: MockerFixture, qtbot: QtBot, real_path_stat: None
) -> None:
    """The close is refused while the running job ends, no queued job starts, and the countdown's Quit quits without
    asking again.

    **Test steps:**

    * run a held job and queue another; answer the quit question with Finish and Quit
    * deliver a close, and verify it was refused, nothing quit, and a Quit row was added
    * let the running job go, and verify the countdown is shown and the queued job never started
    * click the countdown's Quit, and verify the app quit with the question asked only once
    """
    del real_path_stat
    window = MainWindow()
    qtbot.addWidget(window)
    queue = queue_of(window)
    running = GatedJob("Move")
    queue.enqueue(running)
    assert running.entered.wait(TIMEOUT)
    queued = GatedJob("Verify")
    queue.enqueue(queued)
    ask = mocker.patch.object(QuitQuestion, "ask", return_value=QuitChoice.FINISH)
    quit_call = mocker.patch.object(QApplication, "quit")

    event = QCloseEvent()
    window.closeEvent(event)

    assert not event.isAccepted()
    quit_call.assert_not_called()
    assert queue.jobs()[-1].label == QUIT_JOB_LABEL

    running.let_finish()
    qtbot.waitUntil(lambda: countdown_of(window) is not None, timeout=WAIT_MS)
    countdown = countdown_of(window)
    assert countdown is not None
    assert not queued.entered.is_set()
    quit_button = next(found for found in countdown.findChildren(QPushButton) if found.text() == "Quit")
    QTest.mouseClick(quit_button, Qt.MouseButton.LeftButton)

    quit_call.assert_called_once()
    ask.assert_called_once()
    assert not queued.entered.is_set()


def test_a_second_close_asks_again_and_its_cancel_keeps_the_quit(
    mocker: MockerFixture, qtbot: QtBot, real_path_stat: None
) -> None:
    """Asked again, the question is told a quit is scheduled and to leave its row out; Cancel changes nothing.

    **Test steps:**

    * run a held job; answer Finish and Quit, then Cancel
    * deliver two closes, and verify the second asked with ``ask_always`` and the Quit row's serial
    * verify the Quit row is still there, then let the job go and call the countdown off
    """
    del real_path_stat  # the teardown's close is accepted, and writes the queue
    window = MainWindow()
    qtbot.addWidget(window)
    queue = queue_of(window)
    running = GatedJob("Move")
    queue.enqueue(running)
    assert running.entered.wait(TIMEOUT)
    ask = mocker.patch.object(
        QuitQuestion, "ask", side_effect=[QuitChoice.FINISH, QuitChoice.CANCEL, QuitChoice.QUIT]
    )  # the last for the teardown's close
    quit_call = mocker.patch.object(QApplication, "quit")

    window.closeEvent(QCloseEvent())
    serial = queue.jobs()[-1].serial
    second = QCloseEvent()
    window.closeEvent(second)

    assert not second.isAccepted()
    _, kwargs = ask.call_args_list[1]
    assert kwargs == {"ask_always": True, "ignore": serial}
    assert queue.jobs()[-1].label == QUIT_JOB_LABEL
    running.let_finish()
    qtbot.waitUntil(lambda: countdown_of(window) is not None, timeout=WAIT_MS)
    countdown = countdown_of(window)
    assert countdown is not None
    QTest.keyClick(countdown, Qt.Key.Key_Escape)
    # on macOS a message box's Escape is an animated click: its Cancel lands a moment later, from the event loop
    qtbot.waitUntil(lambda: all(found.serial != serial for found in queue.jobs()), timeout=WAIT_MS)
    quit_call.assert_not_called()


def test_a_second_close_answered_with_a_finish_retargets_the_one_quit_row(
    mocker: MockerFixture, qtbot: QtBot, real_path_stat: None
) -> None:
    """Finish All and Quit on a second close lets the queued jobs start; Finish and Quit on a third holds them again;
    the window stays open and the Quit row is the same one throughout.

    **Test steps:**

    * run a held job; answer Finish and Quit, then Finish All and Quit, then Finish and Quit
    * deliver three closes, and verify each was refused, the queue starts its jobs after the second and not after the
      third, and one Quit row is in the queue, the first's
    """
    del real_path_stat  # the teardown's close is accepted, and writes the queue
    window = MainWindow()
    qtbot.addWidget(window)
    queue = queue_of(window)
    running = GatedJob("Move")
    queue.enqueue(running)
    assert running.entered.wait(TIMEOUT)
    mocker.patch.object(
        QuitQuestion,
        "ask",
        side_effect=[QuitChoice.FINISH, QuitChoice.FINISH_ALL, QuitChoice.FINISH, QuitChoice.QUIT],
    )  # the last for the teardown's close
    quit_call = mocker.patch.object(QApplication, "quit")

    window.closeEvent(QCloseEvent())
    serial = queue.jobs()[-1].serial
    assert not queue.autostart
    second = QCloseEvent()
    window.closeEvent(second)

    assert not second.isAccepted()
    assert queue.autostart
    third = QCloseEvent()
    window.closeEvent(third)

    assert not third.isAccepted()
    assert not queue.autostart
    assert [found.serial for found in queue.jobs() if found.label == QUIT_JOB_LABEL] == [serial]
    quit_call.assert_not_called()
    running.let_finish()


def test_a_quit_due_while_a_closes_question_is_open_counts_down_once_it_is_answered(
    mocker: MockerFixture, qtbot: QtBot, real_path_stat: None
) -> None:
    """The running job ends while a second close's question is open: no countdown comes over the question, and it
    comes once the question is answered Cancel.

    **Test steps:**

    * run a held job, and answer Finish and Quit
    * on the second close, let the job go while the question is open, turn the event loop, and answer Cancel
    * verify no countdown was shown while the question was open, and one is once it is answered
    """
    del real_path_stat  # the teardown's close is accepted, and writes the queue
    window = MainWindow()
    qtbot.addWidget(window)
    queue = queue_of(window)
    running = GatedJob("Move")
    queue.enqueue(running)
    assert running.entered.wait(TIMEOUT)
    shown_meanwhile: list[bool] = []

    def answer_while_the_job_ends(*_args: object, **_kwargs: object) -> QuitChoice:
        running.let_finish()
        qtbot.waitUntil(lambda: any(found.step == COUNTING_DOWN_STEP for found in queue.jobs()), timeout=WAIT_MS)
        qtbot.wait(100)  # the row's word reaches the window, which must hold it back
        shown_meanwhile.append(countdown_of(window) is not None)
        return QuitChoice.CANCEL

    mocker.patch.object(QuitQuestion, "ask", return_value=QuitChoice.FINISH)
    mocker.patch.object(QApplication, "quit")
    window.closeEvent(QCloseEvent())
    mocker.patch.object(QuitQuestion, "ask", answer_while_the_job_ends)

    second = QCloseEvent()
    window.closeEvent(second)

    assert not second.isAccepted()
    assert shown_meanwhile == [False]
    qtbot.waitUntil(lambda: countdown_of(window) is not None, timeout=WAIT_MS)


def test_quit_asked_while_a_quit_is_scheduled_takes_its_row_away_and_quits(
    mocker: MockerFixture, qtbot: QtBot, real_path_stat: None
) -> None:
    """Quit, the second time: the close goes on at once, and the Quit row is not left for the queue to write down.

    **Test steps:**

    * run a held job; answer Finish and Quit, then Quit
    * deliver two closes, and verify the second was accepted, the app quit and the Quit row is gone
    """
    del real_path_stat
    window = MainWindow()
    qtbot.addWidget(window)
    queue = queue_of(window)
    running = GatedJob("Move")
    queue.enqueue(running)
    assert running.entered.wait(TIMEOUT)
    mocker.patch.object(QuitQuestion, "ask", side_effect=[QuitChoice.FINISH, QuitChoice.QUIT, QuitChoice.QUIT])
    quit_call = mocker.patch.object(QApplication, "quit")

    window.closeEvent(QCloseEvent())
    second = QCloseEvent()
    window.closeEvent(second)

    assert second.isAccepted()
    quit_call.assert_called_once()
    assert all(found.label != QUIT_JOB_LABEL for found in queue.jobs())
    running.let_finish()


def test_a_close_while_the_countdown_is_shown_quits_without_asking_again(
    mocker: MockerFixture, qtbot: QtBot, real_path_stat: None
) -> None:
    """The countdown is the quit: the tray's Quit, or a close, while it counts goes straight on.

    **Test steps:**

    * schedule Finish and Quit over a running job, and let the job end so the countdown shows
    * deliver a close, and verify it was accepted, the app quit, and the question was asked once
    """
    del real_path_stat
    window = MainWindow()
    qtbot.addWidget(window)
    queue = queue_of(window)
    running = GatedJob("Move")
    queue.enqueue(running)
    assert running.entered.wait(TIMEOUT)
    ask = mocker.patch.object(QuitQuestion, "ask", return_value=QuitChoice.FINISH)
    quit_call = mocker.patch.object(QApplication, "quit")
    window.closeEvent(QCloseEvent())
    running.let_finish()
    qtbot.waitUntil(lambda: countdown_of(window) is not None, timeout=WAIT_MS)

    assert window.close()

    quit_call.assert_called_once()
    ask.assert_called_once()


def test_refusing_the_documents_on_a_scheduled_close_calls_the_quit_off(
    mocker: MockerFixture, qtbot: QtBot, real_path_stat: None
) -> None:
    """The countdown's close stopped at the dirty documents: the quit is over and the jobs start again.

    **Test steps:**

    * schedule Finish and Quit over a running job, and let the job end so the countdown shows
    * make the dirty-document guard refuse, and deliver a close
    * verify it was refused, the app did not quit, no quit is scheduled and the queue starts its jobs
    """
    del real_path_stat
    window = MainWindow()
    qtbot.addWidget(window)
    queue = queue_of(window)
    running = GatedJob("Move")
    queue.enqueue(running)
    assert running.entered.wait(TIMEOUT)
    mocker.patch.object(QuitQuestion, "ask", return_value=QuitChoice.FINISH)
    quit_call = mocker.patch.object(QApplication, "quit")
    window.closeEvent(QCloseEvent())
    running.let_finish()
    qtbot.waitUntil(lambda: countdown_of(window) is not None, timeout=WAIT_MS)
    mocker.patch("rehuco_agent.main_window.confirm_and_save_dirty", return_value=False)

    assert not window.close()

    quit_call.assert_not_called()
    assert countdown_of(window) is None
    assert queue.autostart
    assert all(found.label != QUIT_JOB_LABEL for found in queue.jobs())


# endregion
