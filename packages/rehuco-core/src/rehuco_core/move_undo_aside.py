"""Where a move undoes what it did while its run is not there to (#339): a thread of its own, its row told afterward
what stayed (#743).

Split from :mod:`~rehuco_core.move_record_job`, whose module is at pylint's line cap.
"""

import threading
from collections.abc import Callable
from functools import partial
from typing import Final


class UndoAside:
    """Runs a move's undoing on threads of its own, and knows whether one is still at it."""

    def __init__(self) -> None:
        self.__lock: Final = threading.Lock()
        self.__running = 0
        self.__told: Callable[[], None] | None = None

    @property
    def running(self) -> bool:
        """Whether something is still being undone."""
        with self.__lock:
            return self.__running > 0

    def watch(self, told: Callable[[], None]) -> None:
        """Hear whom to tell as each ends.

        :param told: to be called then, on its thread.
        """
        self.__told = told

    def start(self, undo: Callable[[], None]) -> None:
        """Undo something on a thread of its own, and return at once.

        :param undo: what to do there.
        """
        with self.__lock:
            self.__running += 1
        threading.Thread(target=partial(self.__run, undo), name="move-undo", daemon=True).start()

    def __run(self, undo: Callable[[], None]) -> None:
        """Do it, and say so, however it ended.

        :param undo: what to do.
        """
        try:
            undo()
        finally:
            with self.__lock:
                self.__running -= 1
            if self.__told is not None:
                self.__told()
