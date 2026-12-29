"""Which open document is the active one, whose images are read before every other's ([[reference-images#extraction]],
#804)."""

import weakref
from collections.abc import Callable
from typing import Final

from PySide6.QtCore import QObject
from shiboken6 import isValid


class ActiveViewer:
    """The one document whose images go first, until another takes its place. Used on the GUI thread only.

    Held weakly, so a document that went without a word is nobody's.
    """

    def __init__(self) -> None:
        self.__owner: weakref.ref[QObject] | None = None
        self.__on_lost: weakref.WeakMethod[Callable[[], None]] | None = None

    def is_held_by(self, owner: QObject) -> bool:
        """Whether a document is the active one.

        :param owner: the document.
        :returns: whether it is.
        """
        return self.__owner is not None and self.__owner() is owner

    def claim(self, owner: QObject, on_lost: Callable[[], None]) -> bool:
        """Make a document the active one, and tell the one before it that it is not any more.

        :param owner: the document.
        :param on_lost: the document's own method, called when another becomes the active one.
        :returns: whether it was not already.
        """
        if self.is_held_by(owner):
            return False
        before = None if self.__owner is None else self.__owner()
        lost = None if self.__on_lost is None else self.__on_lost()
        self.__owner, self.__on_lost = weakref.ref(owner), weakref.WeakMethod(on_lost)
        if before is not None and lost is not None and isValid(before):
            lost()
        return True

    def release(self, owner: QObject) -> None:
        """Leave no document active, if this one is.

        :param owner: the document.
        """
        if self.is_held_by(owner):
            self.__owner = self.__on_lost = None


ACTIVE_VIEWER: Final = ActiveViewer()
"""The app's active document."""
