"""Tests for :class:`~rehuco_agent.tasks.QuitScheduler` (#770): the Quit row, whether jobs start while it waits, its
row as the quit's handle, and the countdown once its wait is over.

On a real queue and the real model the Tasks dock follows, since the scheduler reads its row off that model.
"""

from collections.abc import Iterable, Iterator
from time import monotonic, sleep
from typing import Final

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton, QWidget
from pytest import fixture, mark, raises
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.tasks import QuitChoice, QuitCountdown, QuitJob, QuitScheduler, TaskQueueModel
from rehuco_agent.tasks.quit_job import COUNTING_DOWN_STEP, QUIT_JOB_LABEL
from rehuco_core import JobState, TaskQueue

from rehuco_agent_tests.tasks.test_task_queue_model import GatedJob

TIMEOUT: Final = 5.0
"""How long the queue's teardown waits for its workers, in seconds."""

WAIT_MS: Final = 5000
"""How long a test waits for something before calling it a failure, in milliseconds."""

NOT_YET_MS: Final = 100
"""How long a test watches for something that must not happen, in milliseconds."""


# region Sample classes


class Rig:
    """A queue, the model over it, a window and the scheduler under test.

    :param qtbot: owns the window.
    :param countdown_seconds: how long the countdown counts down from.
    """

    def __init__(self, qtbot: QtBot, countdown_seconds: int = 60) -> None:
        self.qtbot: Final = qtbot
        self.queue: Final = TaskQueue()
        self.window: Final = QWidget()
        qtbot.addWidget(self.window)
        self.window.show()
        self.model: Final = TaskQueueModel(self.queue, self.window)
        self.model.attach_to()
        self.scheduler: Final = QuitScheduler(self.queue, self.model, self.window, countdown_seconds)
        self.quits = 0
        self.scheduler.quit_now.connect(self.__on_quit)
        self.gates: list[GatedJob] = []

    def __on_quit(self) -> None:
        self.quits += 1

    def run_held(self, label: str) -> int:
        """Run a job held until :meth:`close` or :meth:`let_go`.

        :param label: the job's label.
        :returns: its serial.
        """
        gate = GatedJob(label)
        self.gates.append(gate)
        serial = self.queue.enqueue(gate)
        assert gate.entered.wait(TIMEOUT)
        return serial

    def queue_held(self, label: str) -> tuple[int, GatedJob]:
        """Queue a held job, without waiting for it to start.

        :param label: the job's label.
        :returns: its serial and the job.
        """
        gate = GatedJob(label)
        self.gates.append(gate)
        return self.queue.enqueue(gate), gate

    def let_go(self, serial: int) -> None:
        """Let one held job finish.

        :param serial: which job.
        """
        job = self.queue.job(serial)
        assert isinstance(job, GatedJob)
        job.let_finish()

    def state_of(self, serial: int | None) -> JobState | None:
        """The state one job is in now.

        :param serial: which job.
        :returns: its state, or ``None`` when no row has that serial.
        """
        return next((found.state for found in self.queue.jobs() if found.serial == serial), None)

    def wait_over(self, serial: int | None) -> bool:
        """Whether the Quit row's job has said its wait is over.

        :param serial: the Quit row.
        :returns: whether its row says so.
        """
        return any(found.serial == serial and found.step == COUNTING_DOWN_STEP for found in self.queue.jobs())

    def countdown(self) -> QuitCountdown | None:
        """The countdown shown over the window, if any.

        :returns: it, or ``None``.
        """
        shown = [found for found in self.window.findChildren(QuitCountdown) if found.isVisible()]
        return shown[0] if shown else None

    def close(self) -> None:
        """Let every held job go and shut the queue down."""
        self.model.detach()
        for gate in self.gates:
            gate.let_finish()
        self.queue.shutdown(timeout=TIMEOUT)


# endregion

# region Fixtures


@fixture(name="rig")
def rig_fixture(qtbot: QtBot) -> Iterator[Rig]:
    """The rig, its queue shut down after the test.

    :param qtbot: owns the window.
    :returns: the rig.
    """
    rig = Rig(qtbot)
    yield rig
    rig.close()


# endregion

# region Finish and Quit


def test_finish_waits_for_the_running_job_and_starts_no_other(rig: Rig, qtbot: QtBot) -> None:
    """The Quit row is added, the queued job stays queued, and the countdown comes once the running job ends.

    **Test steps:**

    * run a held job and queue another behind it
    * schedule Finish and Quit
    * verify a Quit row runs, starts are held, and the queued job never starts
    * let the running job go and verify the countdown is shown, the queued job still queued
    """
    running = rig.run_held("Move")
    queued, _ = rig.queue_held("Verify")

    rig.scheduler.schedule(QuitChoice.FINISH)

    assert rig.scheduler.active
    assert rig.queue.jobs()[-1].label == QUIT_JOB_LABEL
    assert not rig.queue.autostart
    qtbot.waitUntil(lambda: rig.state_of(rig.scheduler.serial) is JobState.RUNNING, timeout=WAIT_MS)
    qtbot.wait(NOT_YET_MS)
    assert rig.state_of(queued) is JobState.QUEUED
    assert rig.countdown() is None

    rig.let_go(running)

    qtbot.waitUntil(lambda: rig.countdown() is not None, timeout=WAIT_MS)
    assert rig.scheduler.counting_down
    assert not rig.queue.autostart
    assert rig.state_of(queued) is JobState.QUEUED


def test_finish_all_lets_the_queued_jobs_run_first(rig: Rig, qtbot: QtBot) -> None:
    """Every job runs to its end, one queued meanwhile too, before the countdown.

    **Test steps:**

    * run a held job, and schedule Finish All and Quit
    * queue another held job meanwhile, and let the first go
    * verify the second runs and the countdown waits for it, then comes once it ends
    """
    first = rig.run_held("Move")

    rig.scheduler.schedule(QuitChoice.FINISH_ALL)
    second, gate = rig.queue_held("Scan")
    assert rig.queue.autostart
    rig.let_go(first)

    assert gate.entered.wait(TIMEOUT)
    qtbot.wait(NOT_YET_MS)
    assert rig.countdown() is None
    gate.let_finish()
    qtbot.waitUntil(lambda: rig.countdown() is not None, timeout=WAIT_MS)
    assert rig.state_of(second) is JobState.DONE
    assert not rig.queue.autostart


def test_finish_after_finish_all_waits_for_the_running_job_only(rig: Rig, qtbot: QtBot) -> None:
    """Asked again, the one Quit row is retargeted, and starts are held from then on.

    **Test steps:**

    * run a held job, queue another, schedule Finish All and Quit
    * schedule Finish and Quit, and verify there is still one Quit row and starts are held
    * let the running job go and verify the countdown comes with the queued job still queued
    """
    running = rig.run_held("Move")
    rig.scheduler.schedule(QuitChoice.FINISH_ALL)
    queued, _ = rig.queue_held("Verify")
    serial = rig.scheduler.serial

    rig.scheduler.schedule(QuitChoice.FINISH)

    assert rig.scheduler.serial == serial
    assert [found.label for found in rig.queue.jobs()].count(QUIT_JOB_LABEL) == 1
    assert not rig.queue.autostart
    rig.let_go(running)
    qtbot.waitUntil(lambda: rig.countdown() is not None, timeout=WAIT_MS)
    assert rig.state_of(queued) is JobState.QUEUED


# endregion

# region The row is the handle


@mark.parametrize("off", ["remove", "cancel"])
def test_clearing_or_canceling_the_row_calls_the_quit_off(rig: Rig, qtbot: QtBot, off: str) -> None:
    """The quit is gone and jobs start again.

    **Test steps:**

    * run a held job, queue another, schedule Finish and Quit
    * clear or cancel the Quit row
    * verify no quit is scheduled, the queued job starts once the running one ends, and no countdown comes
    """
    running = rig.run_held("Move")
    queued, gate = rig.queue_held("Verify")
    rig.scheduler.schedule(QuitChoice.FINISH)
    serial = rig.scheduler.serial
    assert serial is not None

    getattr(rig.queue, off)(serial)

    qtbot.waitUntil(lambda: not rig.scheduler.active, timeout=WAIT_MS)
    assert rig.queue.autostart
    assert rig.state_of(serial) is None
    rig.let_go(running)
    assert gate.entered.wait(TIMEOUT)
    qtbot.wait(NOT_YET_MS)
    assert rig.countdown() is None
    assert rig.state_of(queued) is JobState.RUNNING


def test_pausing_the_row_lets_jobs_start_until_it_is_resumed(rig: Rig, qtbot: QtBot) -> None:
    """A paused quit holds no start; resumed, it holds them again.

    **Test steps:**

    * run a held job, schedule Finish and Quit, then pause the Quit row
    * verify starts are back on; resume the row and verify they are held again
    """
    rig.run_held("Move")
    rig.scheduler.schedule(QuitChoice.FINISH)
    serial = rig.scheduler.serial
    assert serial is not None
    qtbot.waitUntil(lambda: rig.state_of(serial) is JobState.RUNNING, timeout=WAIT_MS)

    rig.queue.pause_job(serial)

    qtbot.waitUntil(lambda: rig.queue.autostart, timeout=WAIT_MS)
    assert rig.scheduler.active
    rig.queue.resume_job(serial)
    qtbot.waitUntil(lambda: not rig.queue.autostart, timeout=WAIT_MS)


# endregion

# region The countdown


def test_the_countdowns_cancel_calls_the_quit_off_and_jobs_start_again(rig: Rig, qtbot: QtBot) -> None:
    """Cancel: nothing scheduled, the Quit row gone, the queued job runs.

    **Test steps:**

    * run a held job, queue another, schedule Finish and Quit, let the first go
    * press Cancel on the countdown
    * verify no quit, the row gone, and the queued job runs
    """
    running = rig.run_held("Move")
    queued, gate = rig.queue_held("Verify")
    rig.scheduler.schedule(QuitChoice.FINISH)
    serial = rig.scheduler.serial
    rig.let_go(running)
    qtbot.waitUntil(lambda: rig.countdown() is not None, timeout=WAIT_MS)
    countdown = rig.countdown()
    assert countdown is not None

    cancel = next(found for found in countdown.findChildren(QPushButton) if found.text() == "Cancel")
    QTest.mouseClick(cancel, Qt.MouseButton.LeftButton)

    assert gate.entered.wait(TIMEOUT)
    assert rig.quits == 0
    assert not rig.scheduler.active
    assert rig.state_of(serial) is None
    assert rig.state_of(queued) is JobState.RUNNING


def test_the_end_of_the_count_quits(qtbot: QtBot) -> None:
    """Nobody answers: the scheduler says quit, once, and the Quit row is gone.

    **Test steps:**

    * schedule Finish and Quit with nothing running, on a one-second countdown
    * verify the quit is asked for once the count has run out
    """
    rig = Rig(qtbot, countdown_seconds=1)
    try:
        rig.scheduler.schedule(QuitChoice.FINISH)
        serial = rig.scheduler.serial

        qtbot.waitUntil(lambda: rig.quits == 1, timeout=WAIT_MS)

        assert not rig.scheduler.active
        assert rig.state_of(serial) is None
    finally:
        rig.close()


def test_finish_asked_again_on_a_paused_row_resumes_it(rig: Rig, qtbot: QtBot) -> None:
    """Asked for again, a paused quit is wanted now: the row runs again and starts are held.

    **Test steps:**

    * run a held job, schedule Finish and Quit, pause the Quit row
    * schedule Finish and Quit again, and verify the row runs and starts are held
    * let the job go and verify the countdown comes
    """
    running = rig.run_held("Move")
    rig.scheduler.schedule(QuitChoice.FINISH)
    serial = rig.scheduler.serial
    assert serial is not None
    qtbot.waitUntil(lambda: rig.state_of(serial) is JobState.RUNNING, timeout=WAIT_MS)
    rig.queue.pause_job(serial)
    qtbot.waitUntil(lambda: rig.queue.autostart, timeout=WAIT_MS)

    rig.scheduler.schedule(QuitChoice.FINISH)

    qtbot.waitUntil(lambda: rig.state_of(serial) is JobState.RUNNING, timeout=WAIT_MS)
    qtbot.wait(NOT_YET_MS)
    assert not rig.queue.autostart
    rig.let_go(running)
    qtbot.waitUntil(lambda: rig.countdown() is not None, timeout=WAIT_MS)


def test_a_job_started_while_the_row_was_paused_is_waited_for(rig: Rig, qtbot: QtBot) -> None:
    """The countdown never comes over a running job, however it came to run.

    **Test steps:**

    * run a held job, queue another, schedule Finish and Quit, pause the Quit row so the queued one starts
    * resume the row and let the first job go
    * verify no countdown while the second runs, and the countdown once it ends
    """
    first = rig.run_held("Move")
    _, second = rig.queue_held("Verify")
    rig.scheduler.schedule(QuitChoice.FINISH)
    serial = rig.scheduler.serial
    assert serial is not None
    qtbot.waitUntil(lambda: rig.state_of(serial) is JobState.RUNNING, timeout=WAIT_MS)
    rig.queue.pause_job(serial)
    qtbot.waitUntil(lambda: rig.queue.autostart, timeout=WAIT_MS)
    rig.let_go(first)
    assert second.entered.wait(TIMEOUT)

    rig.queue.resume_job(serial)

    qtbot.waitUntil(lambda: rig.state_of(serial) is JobState.RUNNING, timeout=WAIT_MS)
    qtbot.wait(NOT_YET_MS)
    assert rig.countdown() is None
    second.let_finish()
    qtbot.waitUntil(lambda: rig.countdown() is not None, timeout=WAIT_MS)


def test_a_row_due_while_the_countdown_is_held_counts_down_once_the_hold_ends(rig: Rig, qtbot: QtBot) -> None:
    """A close's questions hold the countdown back; once they are answered, it comes.

    **Test steps:**

    * open a hold, schedule Finish and Quit with nothing running, and wait for the row's wait to be over
    * verify no countdown while held, and the countdown as the hold ends
    """
    with rig.scheduler.holding_due():
        rig.scheduler.schedule(QuitChoice.FINISH)
        serial = rig.scheduler.serial
        qtbot.waitUntil(lambda: rig.wait_over(serial), timeout=WAIT_MS)
        qtbot.wait(NOT_YET_MS)
        assert rig.countdown() is None

    qtbot.waitUntil(lambda: rig.countdown() is not None, timeout=WAIT_MS)


@mark.parametrize("choice", [QuitChoice.QUIT, QuitChoice.CANCEL])
def test_only_a_finish_is_scheduled(rig: Rig, choice: QuitChoice) -> None:
    """Quit and Cancel are no quit to wait for.

    **Test steps:**

    * schedule Quit or Cancel, and verify it is refused and nothing was scheduled
    """
    with raises(ValueError):
        rig.scheduler.schedule(choice)

    assert not rig.scheduler.active
    assert rig.queue.autostart


def test_a_due_heard_after_the_quit_was_called_off_shows_nothing(rig: Rig, qtbot: QtBot) -> None:
    """The row said it was due, and the quit was called off before the window heard it: no countdown.

    **Test steps:**

    * schedule Finish and Quit with nothing running, and wait for the row's wait to be over without turning the
      event loop
    * call the quit off, then let the window hear the row
    * verify no countdown, and starts back on
    """
    rig.scheduler.schedule(QuitChoice.FINISH)
    serial = rig.scheduler.serial
    deadline = monotonic() + TIMEOUT
    while not rig.wait_over(serial) and monotonic() < deadline:
        sleep(0.005)  # not qtbot.wait: the due it posted must not be delivered yet
    assert rig.wait_over(serial)

    rig.scheduler.call_off()
    qtbot.wait(NOT_YET_MS)

    assert rig.countdown() is None
    assert rig.queue.autostart


def test_finish_all_answered_after_the_row_came_due_runs_the_queued_jobs_first(rig: Rig, qtbot: QtBot) -> None:
    """The running job ended while a second close's question was open, and Finish All and Quit was its answer: the
    queued job runs, and the countdown comes only after it.

    **Test steps:**

    * run a held job, queue another, schedule Finish and Quit
    * with the countdown held back, let the first job go, wait for the row's wait to be over, and schedule Finish All
    * verify no countdown comes, and the queued job runs
    * let it go, and verify the countdown comes
    """
    running = rig.run_held("Move")
    _, gate = rig.queue_held("Verify")
    rig.scheduler.schedule(QuitChoice.FINISH)
    serial = rig.scheduler.serial
    with rig.scheduler.holding_due():
        rig.let_go(running)
        qtbot.waitUntil(lambda: rig.wait_over(serial), timeout=WAIT_MS)
        qtbot.wait(NOT_YET_MS)
        rig.scheduler.schedule(QuitChoice.FINISH_ALL)

    assert gate.entered.wait(TIMEOUT)
    qtbot.wait(NOT_YET_MS)
    assert rig.countdown() is None
    assert rig.scheduler.serial == serial

    gate.let_finish()
    qtbot.waitUntil(lambda: rig.countdown() is not None, timeout=WAIT_MS)


def test_a_retarget_sets_starts_before_it_wakes_the_row(rig: Rig, mocker: MockerFixture) -> None:
    """The row looks at the queue as soon as it is retargeted, so starts are as the new answer wants them by then:
    woken first, a Finish All would find starts still held, nothing bound to run, and its wait over at once.

    **Test steps:**

    * run a held job, schedule Finish and Quit, then Finish All and Quit, then Finish and Quit again
    * verify starts were on as the row was retargeted to everything, and off as it was retargeted to the running job
    """
    running = rig.run_held("Move")
    rig.scheduler.schedule(QuitChoice.FINISH)
    starts: list[tuple[bool, bool]] = []
    real = QuitJob.wait_for

    def wait_for(job: QuitJob, waits_for: Iterable[int] | None) -> None:
        starts.append((waits_for is None, rig.queue.autostart))
        real(job, waits_for)

    mocker.patch.object(QuitJob, "wait_for", wait_for)

    rig.scheduler.schedule(QuitChoice.FINISH_ALL)
    rig.scheduler.schedule(QuitChoice.FINISH)

    assert starts == [(True, True), (False, False)]
    rig.let_go(running)


def test_under_the_countdown_the_row_runs_on_until_the_quit_is_called_off(rig: Rig, qtbot: QtBot) -> None:
    """The row still runs while the countdown is shown, and goes with the quit.

    **Test steps:**

    * schedule Finish and Quit with nothing running, and wait for the countdown
    * verify the row is running
    * call the quit off, and verify the row is gone
    """
    rig.scheduler.schedule(QuitChoice.FINISH)
    serial = rig.scheduler.serial
    assert serial is not None
    qtbot.waitUntil(lambda: rig.countdown() is not None, timeout=WAIT_MS)

    row = next(found for found in rig.queue.jobs() if found.serial == serial)
    assert row.state is JobState.RUNNING

    rig.scheduler.call_off()

    assert rig.state_of(serial) is None


# endregion
