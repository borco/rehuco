"""A widget's before-rename listener, run on the GUI thread whichever thread renames (#635).

A move's last step runs on its job's thread, and the rename barrier tells its before-listeners on the thread that
renames (:meth:`~rehuco_core.RenameCoordinator.add_before_rename_listener`). A video player letting go of its file is a
widget, so the call is handed to the GUI thread through the application's :class:`~rehuco_agent.pool_relay.PoolRelay`
and waited for, the barrier's lock held so nothing takes the file back before the step. Never longer than a rename waits
for its readers: a GUI thread that is busy -- in a rename of its own, waiting for that same lock, or gone at a quit --
makes the move wait in the queue rather than hang, and the window stalls no longer than that.
"""

import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Final

from PySide6.QtCore import QObject, QThread
from rehuco_core import DEFAULT_RENAME_YIELD_TIMEOUT, RenameYieldTimeout

from ..pool_relay import PoolRelay

LOG: Final = logging.getLogger(__name__)


class GuiThreadBeforeRename:  # pylint: disable=too-few-public-methods  # a callable: __call__ is its one method
    """A before-rename listener that runs ``listener`` on its owner's thread: at once when called there -- a rename the
    person asks for -- and handed over and waited for when called from any other.

    Built on the GUI thread, where the relay is taken. One instance is added and removed, so removing finds the one
    that was added.

    :param owner: the widget the listener belongs to; a call handed over once it is deleted does nothing.
    :param listener: the widget's own listener, told the ``.rehu`` of the resource about to move.
    :param timeout: how long a call handed over is waited for, in seconds.
    """

    def __init__(
        self, owner: QObject, listener: Callable[[Path], None], timeout: float = DEFAULT_RENAME_YIELD_TIMEOUT
    ) -> None:
        self.__owner: Final = owner
        self.__listener: Final = listener
        self.__timeout: Final = timeout
        self.__thread: Final = owner.thread()
        self.__relay: Final = PoolRelay.instance()

    def __call__(self, record: Path) -> None:
        """Tell the listener a resource is about to move, on its owner's thread, and return once it has been told.

        :param record: the resource's ``.rehu`` file.
        :raises RenameYieldTimeout: the owner's thread did not run the listener in time; the rename does not go on.
        """
        if QThread.currentThread() == self.__thread:
            self.__listener(record)
            return
        told = threading.Event()
        abandoned = threading.Event()

        def tell() -> None:
            """Run the listener (owner's thread), unless the rename gave up waiting: nothing is then about to move.
            A failure is logged, as the barrier logs a listener's."""
            if abandoned.is_set():
                return
            try:
                self.__listener(record)
            except Exception:  # pylint: disable=broad-exception-caught
                LOG.exception("A before-rename listener failed; its files may block this rename.")
            finally:
                told.set()

        self.__relay.post(self.__owner, tell, orphaned=told.set)
        if not told.wait(self.__timeout):
            abandoned.set()
            raise RenameYieldTimeout(
                f"The window did not let go of {record.parent.name}'s files within {self.__timeout:.0f}s."
            )
