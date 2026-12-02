"""Reads the catalog caches off the GUI thread: finding what became of each one's ``.rehuco`` asks drives and shares
that may be off (#731, [[appendices.code-conventions#worker-threads]])."""

import logging
import threading
from typing import Final
from uuid import UUID

from PySide6.QtCore import QObject, Signal

from ..pool_relay import PoolRelay
from .catalog_caches import CatalogCacheEntry, CatalogCaches

LOG: Final = logging.getLogger(__name__)


class CatalogCachesReader(QObject):
    """Reads the caches on a daemon thread of its own, so a share that does not answer never holds up the window or
    quitting, and says when it is done.

    **Only the newest read is answered**: a read asked for while another is out supersedes it, and the older one's
    answer is dropped. An answer reaches the GUI thread through :class:`~rehuco_agent.pool_relay.PoolRelay`, never
    emitted on the reader, which may be deleted meanwhile (#733).

    :param caches: what to read; the caches of this run's folders when omitted.
    :param parent: optional Qt parent.
    """

    entries_read = Signal(object)
    """The newest read is done: a tuple of :class:`~rehuco_agent.rehuco.catalog_caches.CatalogCacheEntry`. Emitted on
    the GUI thread."""

    read_failed = Signal(str)
    """The newest read failed: why, as a line. Emitted on the GUI thread."""

    def __init__(self, caches: CatalogCaches | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.__caches: Final = caches
        self.__serial = 0

    def read(self, open_id: UUID | None) -> None:
        """Start reading the caches, superseding a read still out.

        :param open_id: the open catalog's id, whose cache is not opened to be counted.
        """
        self.__serial += 1
        caches = CatalogCaches.for_this_app() if self.__caches is None else self.__caches
        threading.Thread(
            target=self.__read,
            args=(PoolRelay.instance(), caches, self.__serial, open_id),
            name="catalog-caches-reader",
            daemon=True,
        ).start()

    def __read(self, relay: PoolRelay, caches: CatalogCaches, serial: int, open_id: UUID | None) -> None:
        """Read the caches and hand them over; on the reading thread.

        :param relay: what carries the answer to the GUI thread.
        :param caches: what to read.
        :param serial: which read this is.
        :param open_id: the open catalog's id.
        """
        try:
            entries = caches.read(open_id)
        except Exception as error:  # pylint: disable=broad-exception-caught  # a worker never lets one escape
            LOG.exception("The catalog caches could not be read.")
            relay.post(self, self.__deliver_failure, serial, f"{type(error).__name__}: {error}")
            return
        relay.post(self, self.__deliver, serial, entries)

    def __deliver(self, serial: int, entries: tuple[CatalogCacheEntry, ...]) -> None:
        """Emit :attr:`entries_read` for a read that is still the newest (GUI thread).

        :param serial: which read this is.
        :param entries: what it found.
        """
        if serial == self.__serial:
            self.entries_read.emit(entries)

    def __deliver_failure(self, serial: int, message: str) -> None:
        """Emit :attr:`read_failed` for a read that is still the newest (GUI thread).

        :param serial: which read this is.
        :param message: why it failed.
        """
        if serial == self.__serial:
            self.read_failed.emit(message)
