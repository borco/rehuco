"""What the open catalog's cache says of the bookmarked records ([[plugins#bookmarks]], #781)."""

import logging
from collections.abc import Callable, Collection
from functools import partial
from typing import Final
from uuid import UUID

from PySide6.QtCore import QObject, Signal
from rehuco_core import CatalogRow, server_of

from ..documents.latest_runner import LatestRunner
from ..rehuco.catalog_table_model import COLUMNS, CatalogColumn
from ..rehuco.root_catalog import RootCatalog
from .bookmarks_store import BookmarksStore

LOG: Final = logging.getLogger(__name__)

RECORDS_TAG: Final = "bookmarked records"
"""What the runner is told its work is about; the one kind of read made here."""


class BookmarkRecords(QObject):  # pylint: disable=too-many-instance-attributes
    """The row of each bookmarked record, read from the cache off the GUI thread.

    A record with several copies answers the one opening its bookmark would open: the first whose root is online, or the
    first of all when none is.

    **A record not read yet is not a missing one**: it is held, with nothing to show, until its read says otherwise, so
    no row turns red only to turn back. What is known is read again when other records are bookmarked, the catalog's
    roots or rows change -- a scan's end included -- or a root goes or comes back; a read asked for while one is out
    follows it.

    :param store: the bookmarks.
    :param catalog: the open catalog.
    :param parent: optional Qt parent.
    """

    changed = Signal()
    """Emitted when what is known of the records was read again."""

    def __init__(self, store: BookmarksStore, catalog: RootCatalog, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.__store: Final = store
        self.__catalog: Final = catalog
        self.__rows: dict[str, CatalogRow | None] = {}
        """What the last read found, by uid; ``None`` for a record the cache has no row for."""
        self.__servers: dict[UUID, str] = {}
        self.__uids: frozenset[str] = frozenset()
        """The records the last read asked for."""
        self.__is_reading = False
        self.__is_outdated = False
        """Whether something changed since the read that is out began."""
        self.__runner: Final = LatestRunner(self)
        self.__runner.read.connect(self.__on_read)
        store.changed.connect(self.__on_bookmarks_changed)
        store.catalog_changed.connect(self.__on_catalog_changed)
        catalog.roots_changed.connect(self.__read)
        catalog.rows_changed.connect(self.__read)
        catalog.root_reachable.connect(self.__read)
        self.__read()

    def row(self, uid: str) -> CatalogRow | None:
        """A record's row.

        :param uid: its id.
        :returns: the row; ``None`` when the cache has none, or it was not read yet.
        """
        return self.__rows.get(uid)

    def holds(self, uid: str) -> bool:
        """Whether the open catalog holds a record, as far as is known.

        :param uid: its id.
        :returns: ``False`` only once a read found no row for it.
        """
        return uid not in self.__rows or self.__rows[uid] is not None

    def cell(self, uid: str, column: CatalogColumn) -> object:
        """A record's value in one of the browsers' columns.

        :param uid: its id.
        :param column: the column.
        :returns: the value; ``None`` with no row to read it from.
        """
        row = self.__rows.get(uid)
        if row is None:
            return None
        return self.__servers.get(row.root_id, "") if column is CatalogColumn.SERVER else COLUMNS[column].value(row)

    def refresh(self) -> None:
        """Have the records read, :attr:`changed` saying when they were. A read that is out already is that read: a
        change of the catalog since it began has it done again."""
        if not self.__is_reading:
            self.__read()

    def __on_bookmarks_changed(self) -> None:
        """Read again if other records are bookmarked now; a rename or a move changes nothing here."""
        if self.__store.uids() != self.__uids:
            self.__read()

    def __on_catalog_changed(self) -> None:
        """Forget what another catalog's cache said."""
        self.__rows = {}
        self.__read()

    def __read(self, *_what_changed: object) -> None:
        """Read every bookmarked record's rows on the pool, after the read that is out if one is.

        :param _what_changed: what the signal carried, which every read covers.
        """
        if self.__is_reading:
            self.__is_outdated = True
            return
        self.__uids = self.__store.uids()
        self.__servers = {root.root_id: server_of(root.location) for root in self.__catalog.mapped_roots()}
        if not self.__uids:
            self.__rows = {}
            self.changed.emit()
            return
        self.__is_reading = True
        unreachable = self.__catalog.unreachable_roots()
        self.__runner.start(
            RECORDS_TAG,
            partial(BookmarkRecords.__read_rows, self.__catalog.find_by_uuid, self.__uids, unreachable),
        )

    @staticmethod
    def __read_rows(
        find: Callable[[str], list[CatalogRow]], uids: Collection[str], unreachable: frozenset[UUID]
    ) -> dict[str, CatalogRow | None]:
        """Look the records up (a pool thread).

        :param find: finds the rows of a record.
        :param uids: the records.
        :param unreachable: the roots that cannot be reached.
        :returns: each record's row, or ``None``.
        """
        rows: dict[str, CatalogRow | None] = {}
        for uid in uids:
            copies = find(uid)
            online = (row for row in copies if row.root_id not in unreachable)
            rows[uid] = next(online, copies[0] if copies else None)
        return rows

    def __on_read(self, _tag: str, result: object) -> None:
        """Take what a read found, unless something changed since it began, which is read first (GUI thread).

        :param _tag: what the read was about.
        :param result: the rows by uid, or the exception the read raised.
        """
        self.__is_reading = False
        if self.__is_outdated:
            self.__is_outdated = False
            self.__read()
        elif isinstance(result, dict):
            self.__rows = result
            self.changed.emit()
        else:
            LOG.warning("The bookmarked records could not be read from the cache: %s", result)
