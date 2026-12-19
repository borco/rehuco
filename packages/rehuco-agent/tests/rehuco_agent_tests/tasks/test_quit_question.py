"""Tests for :class:`~rehuco_agent.tasks.QuitQuestion` (#770, #202): when a quit asks, which buttons it offers, which is
the default, and what it says.
"""

from collections.abc import Callable, Iterator
from threading import Event
from typing import Final

from PySide6.QtWidgets import QMessageBox, QWidget
from pytest import fixture
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.tasks import QuitChoice, QuitQuestion
from rehuco_agent.tasks.quit_question import FINISH_ALL_TEXT, FINISH_TEXT, NOTHING_RUNNING_MESSAGE, QUIT_TEXT
from rehuco_core import JobControl, JobState, JobStatus, JobWaiting, TaskJobBase, TaskQueue

from rehuco_agent_tests.tasks.test_task_queue_model import GatedJob

TIMEOUT: Final = 5.0
"""How long a test waits for the worker before calling it a failure, in seconds."""

CANCEL_TEXT: Final = "Cancel"
"""What the standard Cancel button reads under the tests' locale."""


# region Sample classes


class WaitingJob(TaskJobBase):
    """A job that waits a minute on every run -- a save whose share does not answer."""

    def __init__(self) -> None:
        super().__init__()
        self.label = "Save"
        self.waited: Final = Event()

    def run(self, control: JobControl) -> None:
        """Wait.

        :param control: unused.
        :raises JobWaiting: always.
        """
        del control
        self.waited.set()
        raise JobWaiting("The share does not answer.", 60.0)


# pylint: disable-next=too-few-public-methods  # one exec stands in for the box's
class Asked:
    """What a question showed, and the button the test answered it with.

    :param answer: the text of the button to press, or ``None`` to press nothing.
    """

    def __init__(self, answer: str | None) -> None:
        self.answer: Final = answer
        self.buttons: list[str] = []
        self.default: str | None = None
        self.text = ""
        self.times = 0

    def exec(self, box: QMessageBox) -> int:
        """Stand in for :meth:`QMessageBox.exec`: read the box, then press :attr:`answer`.

        :param box: the box being shown.
        :returns: 0.
        """
        self.times += 1
        self.buttons = [button.text() for button in box.buttons()]
        default = box.defaultButton()
        self.default = None if default is None else default.text()
        self.text = box.text()
        for button in box.buttons():
            if button.text() == self.answer:
                button.click()
        return 0


# endregion

# region Fixtures


@fixture(name="queue")
def queue_fixture() -> Iterator[TaskQueue]:
    """A fresh, real `TaskQueue`, shut down after the test.

    :returns: the queue.
    """
    built = TaskQueue()
    yield built
    built.shutdown(timeout=TIMEOUT)


@fixture(name="parent")
def parent_fixture(qtbot: QtBot) -> QWidget:
    """The widget every question is shown over.

    :param qtbot: owns the widget.
    :returns: the widget.
    """
    widget = QWidget()
    qtbot.addWidget(widget)
    return widget


@fixture(name="ask")
def ask_fixture(mocker: MockerFixture) -> Callable[[str | None], Asked]:
    """Patch :meth:`QMessageBox.exec` to answer with a button the test names.

    :param mocker: does the patching.
    :returns: a callable taking the button's text, answering what the question showed.
    """

    def ask(answer: str | None) -> Asked:
        asked = Asked(answer)
        # a plain function, which binds as a method: autospec on a Shiboken method is handed no box
        mocker.patch.object(QMessageBox, "exec", lambda box: asked.exec(box))  # pylint: disable=unnecessary-lambda
        return asked

    return ask


@fixture(name="running")
def running_fixture(queue: TaskQueue) -> Iterator[GatedJob]:
    """A job held running for the whole test, let go after it.

    :param queue: the queue under test.
    :returns: the job.
    """
    gate = GatedJob("Move - Blender Course")
    queue.enqueue(gate)
    assert gate.entered.wait(TIMEOUT)
    yield gate
    gate.let_finish()


# endregion

# region When it asks


def test_nothing_is_asked_of_an_idle_queue(
    queue: TaskQueue, parent: QWidget, ask: Callable[[str | None], Asked]
) -> None:
    """No job, no question: the quit goes on.

    **Test steps:**

    * ask of an empty queue, and verify the answer is Quit with no box shown
    """
    asked = ask(None)

    assert QuitQuestion.ask(queue, parent) is QuitChoice.QUIT
    assert asked.times == 0


def test_a_waiting_row_is_no_running_task_to_finish(
    queue: TaskQueue, parent: QWidget, ask: Callable[[str | None], Asked]
) -> None:
    """A waiting row is not waited for, so no Finish is offered; one not saved is still asked about as lost.

    **Test steps:**

    * make a job that is not persistable wait, and ask
    * verify Quit and Cancel only, and the loss line
    """
    job = WaitingJob()
    serial = queue.enqueue(job)
    assert job.waited.wait(TIMEOUT)
    assert queue.wait_until_idle(TIMEOUT)
    assert next(found.state for found in queue.jobs() if found.serial == serial) is JobState.WAITING
    asked = ask(QUIT_TEXT)

    assert QuitQuestion.ask(queue, parent) is QuitChoice.QUIT
    assert asked.buttons == [QUIT_TEXT, CANCEL_TEXT]
    assert "1 will not be saved, and will be lost." in asked.text


def test_a_running_job_asks_with_finish_and_quit_as_the_default(
    queue: TaskQueue, parent: QWidget, ask: Callable[[str | None], Asked], running: GatedJob
) -> None:
    """Finish and Quit, Quit and Cancel; no Finish All with nothing queued.

    **Test steps:**

    * ask with one job running, and nothing queued
    * verify the buttons, the default, and that the running job is named
    """
    del running
    asked = ask(FINISH_TEXT)

    assert QuitQuestion.ask(queue, parent) is QuitChoice.FINISH
    assert asked.buttons == [FINISH_TEXT, QUIT_TEXT, CANCEL_TEXT]
    assert asked.default == FINISH_TEXT
    assert asked.text.splitlines()[0] == "A task is running:"
    assert "Move - Blender Course" in asked.text


def test_a_queued_job_adds_finish_all_and_quit(
    queue: TaskQueue, parent: QWidget, ask: Callable[[str | None], Asked], running: GatedJob
) -> None:
    """With a job queued behind the running one, all four buttons, and the count of what is queued.

    **Test steps:**

    * ask with one job running and two queued behind it
    * verify the buttons, the head line, and each answer
    """
    del running
    queue.enqueue(GatedJob("Verify"))
    queue.enqueue(GatedJob("Scan"))

    for text, choice in (
        (FINISH_ALL_TEXT, QuitChoice.FINISH_ALL),
        (QUIT_TEXT, QuitChoice.QUIT),
        (CANCEL_TEXT, QuitChoice.CANCEL),
        (None, QuitChoice.CANCEL),
    ):
        asked = ask(text)
        assert QuitQuestion.ask(queue, parent) is choice
        assert asked.buttons == [FINISH_TEXT, FINISH_ALL_TEXT, QUIT_TEXT, CANCEL_TEXT]
        assert asked.text.splitlines()[0] == "A task is running, 2 more are queued:"


def test_work_quitting_would_lose_asks_with_cancel_as_the_default(
    queue: TaskQueue, parent: QWidget, ask: Callable[[str | None], Asked]
) -> None:
    """The loss question folded in: nothing runs, and the lines say what is lost.

    **Test steps:**

    * pause a job that is not persistable, so it is unfinished and nothing runs
    * ask, and verify Quit and Cancel only, Cancel the default, and the loss lines
    """
    gate = GatedJob("Convert")
    serial = queue.enqueue(gate)
    assert gate.entered.wait(TIMEOUT)
    queue.pause_job(serial)
    assert queue.wait_until_idle(TIMEOUT)
    asked = ask(CANCEL_TEXT)

    assert QuitQuestion.ask(queue, parent) is QuitChoice.CANCEL
    assert asked.buttons == [QUIT_TEXT, CANCEL_TEXT]
    assert asked.default == CANCEL_TEXT
    assert asked.text.splitlines() == [
        "1 unfinished task(s) will not survive quitting now:",
        "1 will not be saved, and will be lost.",
    ]


def test_asked_again_it_asks_with_nothing_to_ask_about(
    queue: TaskQueue, parent: QWidget, ask: Callable[[str | None], Asked]
) -> None:
    """A quit already scheduled is asked about however idle the queue is, and its own row is not counted.

    **Test steps:**

    * ask of an empty queue with ``ask_always``
    * verify Quit and Cancel are offered and the text says nothing runs
    """
    asked = ask(QUIT_TEXT)

    assert QuitQuestion.ask(queue, parent, ask_always=True) is QuitChoice.QUIT
    assert asked.buttons == [QUIT_TEXT, CANCEL_TEXT]
    assert asked.text == NOTHING_RUNNING_MESSAGE


def test_the_scheduled_quits_own_row_is_never_counted(
    queue: TaskQueue, parent: QWidget, ask: Callable[[str | None], Asked]
) -> None:
    """The Quit row runs, but it is no task to finish, nor one quitting would lose.

    **Test steps:**

    * run a job standing in for the Quit row, and ask with it ignored
    * verify nothing is asked
    """
    gate = GatedJob("Quit rehuco")
    serial = queue.enqueue(gate)
    assert gate.entered.wait(TIMEOUT)
    asked = ask(None)

    assert QuitQuestion.ask(queue, parent, ignore=serial) is QuitChoice.QUIT
    assert asked.times == 0
    gate.let_finish()


# endregion

# region What it says


def test_the_message_names_each_running_job_with_what_it_is_doing() -> None:
    """One line a running job: its label, then its step, progress or state.

    **Test steps:**

    * build the message for two running jobs, one with a step, and one queued
    """
    running = [
        JobStatus(serial=1, label="Move", state=JobState.RUNNING, step="copying"),
        JobStatus(serial=2, label="Save", state=JobState.RUNNING, chain="share"),
    ]
    queued = [JobStatus(serial=3, label="Verify", state=JobState.QUEUED)]

    assert QuitQuestion.message(running, queued, []).splitlines() == [
        "2 tasks are running, 1 more is queued:",
        "    Move   Copying",
        "    Save   Running",
    ]


def test_the_message_says_what_quitting_now_would_leave_behind() -> None:
    """Below the running lines, a blank line, then the loss lines: one that cannot stop part-way is named.

    **Test steps:**

    * build the message for a running job that is saved but cannot be stopped safely
    """
    status = JobStatus(serial=1, label="Move", state=JobState.RUNNING, safely_interruptible=False, persistable=True)

    assert QuitQuestion.message([status], [], [status]).splitlines() == [
        "A task is running:",
        "    Move   Running",
        "",
        "1 unfinished task(s) will not survive quitting now:",
        "1 cannot be stopped part-way without leaving something behind.",
    ]


# endregion
