"""Tests for a widget's before-rename listener run on the GUI thread whichever thread renames (#635).

Real threads: the subject is a move's step, renaming on its job's thread, handing the listener to the GUI thread and
waiting -- and an inline rename on the GUI thread meanwhile.
"""

import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Final

from PySide6.QtCore import QCoreApplication, QObject, QThread
from pytest import LogCaptureFixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.documents.gui_thread_listener import GuiThreadBeforeRename
from rehuco_agent.pool_relay import PoolRelay
from rehuco_core import Relocation, RenameCoordinator, RenameYieldTimeout
from shiboken6 import delete

RECORD: Final = Path("/fake/library/Intro/info.rehu")
OTHER: Final = Path("/fake/library/Other/info.rehu")
WAIT_MS: Final = 5000
"""How long a test waits for a worker, in milliseconds -- generous, since it expires only when something is wrong."""
BRIEF: Final = 0.05
"""A hand-over wait a test expects to run out, in seconds."""
HAND_OVER: Final = 0.3
"""A hand-over bound a test waits out on the GUI thread, in seconds: short, as the window stalls for it."""


class Worker:
    """Runs one call on a daemon thread, keeping what it raised.

    :param work: the call.
    """

    def __init__(self, work: Callable[[], object]) -> None:
        self.raised: list[BaseException] = []
        self.__work: Final = work
        self.__thread: Final = threading.Thread(target=self.__run, daemon=True)

    def start(self) -> None:
        """Start the call."""
        self.__thread.start()

    def done(self) -> bool:
        """Whether the call has returned.

        :returns: whether the thread has ended.
        """
        return not self.__thread.is_alive()

    def join(self) -> None:
        """Wait for the call to return, without dispatching, for at most :data:`WAIT_MS`."""
        self.__thread.join(WAIT_MS / 1000)

    def __run(self) -> None:
        """Make the call, keeping what it raises."""
        try:
            self.__work()
        except BaseException as error:  # pylint: disable=broad-exception-caught  # handed back to the test
            self.raised.append(error)


def step_noting(ran: list[Path], record: Path) -> Callable[[], Relocation]:
    """A step that moves nothing and notes that it ran.

    :param ran: where it notes the record.
    :param record: the record it is for.
    :returns: the step.
    """

    def step() -> Relocation:
        """Note the record; answer an empty relocation."""
        ran.append(record)
        return Relocation(())

    return step


@mark.usefixtures("qapp")
def test_on_the_gui_thread_the_listener_is_told_at_once() -> None:
    """A rename the person asks for runs on the GUI thread, where the listener is called directly.

    **Test steps:**

    * build the listener over a widget's own, and call it on the GUI thread
    * verify the widget's listener was told the record, on this thread, before the call returned
    """
    owner = QObject()
    told: list[tuple[Path, QThread]] = []
    listener = GuiThreadBeforeRename(owner, lambda record: told.append((record, QThread.currentThread())))

    listener(RECORD)

    assert told == [(RECORD, owner.thread())]


def test_from_a_worker_the_listener_is_told_on_the_gui_thread_and_waited_for(qtbot: QtBot) -> None:
    """A move's step renaming on its job's thread hands the listener to the GUI thread and returns once it was told.

    **Test steps:**

    * build the listener over a widget's own, and call it from a worker while the GUI thread dispatches
    * verify the worker returned without raising, and the widget's listener was told on the GUI thread
    """
    owner = QObject()
    told: list[tuple[Path, QThread]] = []
    listener = GuiThreadBeforeRename(owner, lambda record: told.append((record, QThread.currentThread())))
    worker = Worker(lambda: listener(RECORD))

    worker.start()
    qtbot.waitUntil(worker.done, timeout=WAIT_MS)

    assert not worker.raised
    assert told == [(RECORD, owner.thread())]


@mark.usefixtures("qapp")
def test_a_gui_thread_that_does_not_answer_in_time_stops_the_rename() -> None:
    """A GUI thread busy past the bound makes the listener raise the barrier's timeout, so the move waits in the queue
    rather than hanging -- and the call it handed over then does nothing: no rename is about to happen any more.

    **Test steps:**

    * build the listener with a brief bound, and call it from a worker while the GUI thread does not dispatch
    * let the GUI thread dispatch the late call
    * verify the worker raised the timeout, and the widget's listener was never told
    """
    owner = QObject()
    told: list[Path] = []
    listener = GuiThreadBeforeRename(owner, told.append, timeout=BRIEF)
    worker = Worker(lambda: listener(RECORD))

    worker.start()
    worker.join()
    QCoreApplication.processEvents()

    assert len(worker.raised) == 1 and isinstance(worker.raised[0], RenameYieldTimeout)
    assert "Intro" in str(worker.raised[0])
    assert not told


def test_a_listener_that_fails_on_the_gui_thread_is_logged_and_the_rename_goes_on(
    qtbot: QtBot, caplog: LogCaptureFixture
) -> None:
    """A widget's listener that raises once handed over is logged, as the barrier logs a listener's failure, and the
    worker is released rather than left waiting out its bound.

    **Test steps:**

    * build the listener over one that raises, and call it from a worker while the GUI thread dispatches
    * verify the worker returned without raising, and the failure was logged
    """
    owner = QObject()

    def failing(_record: Path) -> None:
        """Fail."""
        raise RuntimeError("wrapped C/C++ object has been deleted")

    listener = GuiThreadBeforeRename(owner, failing)
    worker = Worker(lambda: listener(RECORD))

    with caplog.at_level(logging.ERROR):
        worker.start()
        qtbot.waitUntil(worker.done, timeout=WAIT_MS)

    assert not worker.raised
    assert "A before-rename listener failed" in caplog.text


def test_a_listener_whose_widget_is_gone_lets_the_rename_go_on(qtbot: QtBot) -> None:
    """A widget deleted before its hand-over runs has nothing to let go of: the worker is released, nothing told.

    **Test steps:**

    * build the listener over a widget, delete the widget, then call the listener from a worker
    * verify the worker returned without raising, and nothing was told
    """
    owner = QObject()
    told: list[Path] = []
    listener = GuiThreadBeforeRename(owner, told.append)
    delete(owner)
    worker = Worker(lambda: listener(RECORD))

    worker.start()
    qtbot.waitUntil(worker.done, timeout=WAIT_MS)

    assert not worker.raised
    assert not told


def test_an_inline_rename_while_a_moves_step_waits_for_the_gui_thread_runs_once_that_wait_ran_out(
    qtbot: QtBot, mocker: MockerFixture
) -> None:
    """A move's step waits for the GUI thread with the barrier's lock held, so the player cannot take its file back
    before the step; a rename the person asks for on the GUI thread meanwhile waits for that lock -- never a deadlock:
    the step's wait is bounded, the move stops with nothing touched, and the inline rename then runs (#635).

    **Test steps:**

    * register the listener, with a short bound, with a real coordinator; run a step for one record on a worker, held
      until it has handed the listener over
    * on the GUI thread, before dispatching, run a step for another record
    * verify it ran, the worker raised the barrier's timeout without running its step, and the listener was told of
      the inline rename
    """
    owner = QObject()
    told: list[Path] = []
    coordinator = RenameCoordinator()
    coordinator.add_before_rename_listener(GuiThreadBeforeRename(owner, told.append, timeout=HAND_OVER))
    post = PoolRelay.post
    handed = threading.Event()

    def post_noted(relay: PoolRelay, *args: object, **options: object) -> None:
        """Post, then note the hand-over."""
        post(relay, *args, **options)  # type: ignore[arg-type]
        handed.set()

    mocker.patch.object(PoolRelay, "post", autospec=True, side_effect=post_noted)
    ran: list[Path] = []
    worker = Worker(lambda: coordinator.run(RECORD, step_noting(ran, RECORD)))

    worker.start()
    assert handed.wait(WAIT_MS / 1000)
    coordinator.run(OTHER, step_noting(ran, OTHER))
    qtbot.waitUntil(worker.done, timeout=WAIT_MS)
    QCoreApplication.processEvents()

    assert len(worker.raised) == 1 and isinstance(worker.raised[0], RenameYieldTimeout)
    assert ran == [OTHER]
    assert told == [OTHER]
