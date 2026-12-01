"""Carries a worker's answer to the GUI thread through an object no window can delete
([[appendices.code-conventions#worker-threads]])."""

import atexit
import threading
from collections.abc import Callable
from typing import Final

from PySide6.QtCore import QCoreApplication, QObject, Qt, QThread, Signal, Slot
from shiboken6 import isValid


class PoolRelay(QObject):
    """The one sender every worker posts its answer through -- a pool job, a daemon thread, a scraper's pool -- a child
    of the application.

    A worker that emitted on its owner's own signal raced the GUI thread: deleting the owner -- a document closed while
    its videos were listed, a check torn down while a share was slow (#733) -- while the worker was inside the emit
    crashed the process, and the ``RuntimeError`` guard around the emit caught only an owner deleted *before* it. The
    relay is not deleted while the app runs: it is the application's child, and ``~QCoreApplication`` waits for the
    global pool before it deletes its children. Its single connection is made when it is built and never changes, so a
    worker's emit never meets a connect or a destroy on it ([[appendices.code-conventions#worker-threads]], #529).

    **It closes as the interpreter exits**, before the application is destroyed. A daemon thread is not waited for and
    still runs then: one posting while the relay was destroyed raised, or crashed the process on its way out (measured,
    #733). So a post and the close take one lock: once closed, nothing is being emitted and nothing will be, and a late
    post is dropped -- its answer had no event loop left to be delivered by.

    What is posted is called on the GUI thread, the thread that deletes the owner, and only while the owner is there:
    one gone by then is seen gone, with no race, and its answer goes to nobody -- what a queued connection to it would
    have done.

    :param parent: the application.
    """

    relayed = Signal(object, object, object, object)
    """``(owner, deliver, args, orphaned)``, emitted on a worker's thread and delivered to :meth:`__call` on the GUI
    thread."""

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self.__lock: Final = threading.Lock()
        self.__closed = False
        """Whether the interpreter is exiting: set and read under the lock."""
        self.relayed.connect(self.__call, Qt.ConnectionType.QueuedConnection)
        # exit handlers run last-registered first, and before the application is destroyed
        atexit.register(self.__close)

    @classmethod
    def instance(cls) -> PoolRelay:
        """The application's relay, made on first use.

        Called on the application's thread, where every owner starts its work: the relay lives on the thread that
        builds it, so one built anywhere else would make its calls there, or never.

        :returns: the relay.
        :raises RuntimeError: if there is no application, or this is not its thread.
        """
        app = QCoreApplication.instance()
        if app is None:
            raise RuntimeError("A pool relay needs an application.")
        if QThread.currentThread() != app.thread():
            raise RuntimeError("The pool relay is asked for on the application's thread, before the work is started.")
        relay = app.findChild(PoolRelay, options=Qt.FindChildOption.FindDirectChildrenOnly)
        return relay if relay is not None else PoolRelay(app)

    def post(
        self, owner: QObject, deliver: Callable[..., None], *args: object, orphaned: Callable[[], None] | None = None
    ) -> None:
        """Call ``deliver(*args)`` on the GUI thread if ``owner`` is still there; called on a worker's thread. Nothing
        is posted once the interpreter is exiting.

        :param owner: the object the answer is for, made in Python on the GUI thread.
        :param deliver: the owner's own delivery.
        :param args: what to hand it.
        :param orphaned: called instead, on the GUI thread, when the owner is gone -- for an answer that must not be
            lost with it, such as a failure only the owner would have shown.
        """
        with self.__lock:
            if not self.__closed:
                self.relayed.emit(owner, deliver, args, orphaned)

    def __close(self) -> None:
        """Take no more posts (the interpreter's exit, any thread still running)."""
        with self.__lock:
            self.__closed = True

    @Slot(object, object, object, object)
    def __call(
        self,
        owner: QObject,
        deliver: Callable[..., None],
        args: tuple[object, ...],
        orphaned: Callable[[], None] | None,
    ) -> None:
        """Make the posted call unless its owner was deleted meanwhile (GUI thread).

        :param owner: the object the answer is for.
        :param deliver: the owner's own delivery.
        :param args: what to hand it.
        :param orphaned: what to call instead when the owner is gone, if anything.
        """
        if isValid(owner):
            deliver(*args)
        elif orphaned is not None:
            orphaned()
