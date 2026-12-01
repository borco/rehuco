"""Tests for the relay every worker posts its answer through: :class:`~rehuco_agent.pool_relay.PoolRelay`."""

import threading
from collections.abc import Callable
from typing import Final

import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QThreadPool
from pytest import mark, raises
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.pool_relay import PoolRelay

from rehuco_agent_tests.delete_at_teardown import DeleteAtTeardown

WAIT_MS: Final = 2000


def test_the_application_has_one_relay_as_its_child(qtbot: QtBot) -> None:
    """**Test steps:**

    * ask for the relay twice
    * verify it is the same object, the application's child
    """
    del qtbot
    relay = PoolRelay.instance()

    assert PoolRelay.instance() is relay
    assert relay.parent() is QCoreApplication.instance()


def test_there_is_no_relay_without_an_application(mocker: MockerFixture) -> None:
    """**Test steps:**

    * ask for the relay with no application
    * verify it is refused
    """
    mocker.patch("rehuco_agent.pool_relay.QCoreApplication").instance.return_value = None

    with raises(RuntimeError, match="needs an application"):
        PoolRelay.instance()


def test_the_relay_is_refused_off_the_applications_thread(qtbot: QtBot) -> None:
    """A relay built on another thread would live there, and its calls would never be made on the GUI thread.

    **Test steps:**

    * ask for the relay on another thread
    * verify it is refused there
    """
    del qtbot
    refused: list[str] = []

    def ask() -> None:
        try:
            PoolRelay.instance()
        except RuntimeError as error:
            refused.append(str(error))

    thread = threading.Thread(target=ask)
    thread.start()
    thread.join(WAIT_MS / 1000)

    assert len(refused) == 1
    assert "application's thread" in refused[0]


@mark.usefixtures("qapp")
def test_a_call_posted_on_a_pool_thread_is_made_on_the_gui_thread_in_order(
    delete_at_teardown: DeleteAtTeardown,
) -> None:
    """**Test steps:**

    * post two calls from a pool thread
    * let the pool settle and the calls be delivered
    * verify both were made on this thread, in the order posted, with their arguments
    """
    relay = PoolRelay.instance()
    calls: list[tuple[int, str, int]] = []

    def deliver(tag: str, value: int) -> None:
        calls.append((threading.get_ident(), tag, value))

    owner = delete_at_teardown(QObject())

    def work() -> None:
        relay.post(owner, deliver, "first", 1)
        relay.post(owner, deliver, "second", 2)

    QThreadPool.globalInstance().start(work)
    assert QThreadPool.globalInstance().waitForDone(WAIT_MS)
    QCoreApplication.sendPostedEvents()

    here = threading.get_ident()
    assert calls == [(here, "first", 1), (here, "second", 2)]


def test_a_call_for_an_owner_deleted_meanwhile_is_not_made(qtbot: QtBot) -> None:
    """The owner is deleted on the GUI thread, the thread the call is made on, so a gone owner is seen gone.

    **Test steps:**

    * post a call for an owner from a pool thread, and delete the owner before the call is delivered
    * let the call be delivered
    * verify it was not made
    """
    del qtbot
    relay = PoolRelay.instance()
    owner = QObject()
    calls: list[str] = []

    QThreadPool.globalInstance().start(lambda: relay.post(owner, calls.append, "late"))
    assert QThreadPool.globalInstance().waitForDone(WAIT_MS)
    owner.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
    QCoreApplication.sendPostedEvents()

    assert not calls


def test_an_orphaned_call_is_made_instead_for_an_owner_deleted_meanwhile(qtbot: QtBot) -> None:
    """An answer that must not be lost with its owner names what to do then: it is called on the GUI thread, in place
    of the delivery (#733).

    **Test steps:**

    * post a call with an orphaned one for an owner, and delete the owner before it is delivered
    * let the call be delivered
    * verify the orphaned call alone was made
    """
    del qtbot
    relay = PoolRelay.instance()
    owner = QObject()
    calls: list[str] = []

    relay.post(owner, calls.append, "late", orphaned=lambda: calls.append("orphaned"))
    shiboken6.delete(owner)
    QCoreApplication.sendPostedEvents()

    assert calls == ["orphaned"]


@mark.usefixtures("qapp")
def test_an_orphaned_call_is_not_made_for_an_owner_still_there(delete_at_teardown: DeleteAtTeardown) -> None:
    """**Test steps:**

    * post a call with an orphaned one for an owner that stays
    * let the call be delivered
    * verify the delivery alone was made
    """
    relay = PoolRelay.instance()
    owner = delete_at_teardown(QObject())
    calls: list[str] = []

    relay.post(owner, calls.append, "answer", orphaned=lambda: calls.append("orphaned"))
    QCoreApplication.sendPostedEvents()

    assert calls == ["answer"]


@mark.usefixtures("qapp")
def test_a_relay_closed_as_the_interpreter_exits_drops_what_is_posted_after(
    mocker: MockerFixture, delete_at_teardown: DeleteAtTeardown
) -> None:
    """A daemon thread still runs while the interpreter exits and the application is destroyed: a post then raised, or
    crashed the process on its way out. The relay closes first, from an exit handler, and a late post is dropped (#733).

    **Test steps:**

    * build a relay, and take the handler it registered for the interpreter's exit
    * post a call, run the handler, post another, and let the calls be delivered
    * verify one handler was registered, and only the call posted before it ran was made
    """
    handlers: list[Callable[[], None]] = []
    mocker.patch("rehuco_agent.pool_relay.atexit.register", side_effect=handlers.append)
    owner = delete_at_teardown(QObject())
    relay = delete_at_teardown(PoolRelay(owner))
    calls: list[str] = []
    relay.post(owner, calls.append, "before")

    assert len(handlers) == 1
    handlers[0]()
    relay.post(owner, calls.append, "after")
    QCoreApplication.sendPostedEvents()

    assert calls == ["before"]
