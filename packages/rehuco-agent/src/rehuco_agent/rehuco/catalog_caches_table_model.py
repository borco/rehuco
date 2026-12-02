"""The table of catalog caches: the Settings page shows it read-only, and the Manage Caches dialog adds two checkboxes
a row, one to remove the cache and one to remove its view state with it (#731).

**The open catalog's row has neither box**: its cache is in use, and :meth:`~.catalog_caches.CatalogCaches.remove`
refuses it besides. A catalog with no view-state file has no second box, and the second box is enabled only while the
first is ticked, so that ticking both is two clicks side by side.
"""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Final, override
from uuid import UUID

import humanize
from PySide6.QtCore import QAbstractTableModel, QModelIndex, QObject, QPersistentModelIndex, Qt

from .catalog_caches import CacheStatus, CatalogCacheEntry

type ModelIndex = QModelIndex | QPersistentModelIndex
"""What Qt hands a model method; the persistent form arrives from a view holding onto an index."""


class CacheColumn(StrEnum):
    """What a column of the table shows; the value is its header."""

    REMOVE = "Remove"
    VIEW_STATE = "View state"
    CATALOG = "Catalog"
    SIZE = "Size"
    LAST_USED = "Last used"
    OPENED_FROM = "Opened from"
    STATUS = "Status"


READ_ONLY_COLUMNS: Final = (
    CacheColumn.CATALOG,
    CacheColumn.SIZE,
    CacheColumn.LAST_USED,
    CacheColumn.OPENED_FROM,
    CacheColumn.STATUS,
)
"""The columns of the table as the Settings page shows it."""

CHECKABLE_COLUMNS: Final = (CacheColumn.REMOVE, CacheColumn.VIEW_STATE, *READ_ONLY_COLUMNS)
"""The columns of the table as the dialog shows it: the two boxes first, side by side."""

LAST_USED_FORMAT: Final = "%Y-%m-%d %H:%M"

READING_STATUS: Final = "Reading the caches…"
"""What the summary line says while a read is out, on the page and in the dialog."""

READ_FAILED_STATUS: Final = "The caches could not be read: {message}"
"""What the summary line says for a read that failed."""

STATUS_HINTS: Final = {
    CacheStatus.OPEN: "The catalog open now. Its cache is never removed.",
    CacheStatus.IN_USE: "The catalog is where this cache was last opened from. Removing the cache makes the next open "
    "of the catalog scan its roots again.",
    CacheStatus.NOT_RECORDED: "No catalog file is remembered for this cache: its catalog is gone, or was not opened "
    "since the app began remembering them (0.5.0). A catalog that still holds this id would open it.",
    CacheStatus.FILE_GONE: "The catalog file this cache was last opened from is not there any more. A catalog moved "
    "or renamed reads the same until it is opened again.",
    CacheStatus.ANOTHER_ID: "The catalog file this cache was last opened from holds another id now, so it opens "
    "another cache.",
}
"""What a status's tooltip says; a status that cannot be checked says why instead."""

VIEW_STATE_GOES_WITH: Final = (CacheStatus.FILE_GONE, CacheStatus.ANOTHER_ID)
"""The statuses whose view state starts ticked to go with the cache: the catalog is known to be gone. Not a cache
with no catalog remembered: one last opened before paths were remembered (#730) has a view state and may well have
its catalog, whose browsers must not go by default."""

VIEW_STATE_HINT: Final = (
    "Also remove the catalog's browsers, their layout and the Roots row it remembered. A catalog opened again starts "
    "with one default browser."
)


def counted(count: int, noun: str) -> str:
    """A count and what it counts.

    :param count: how many.
    :param noun: what, in the singular.
    :returns: for example ``"3 orphans"``.
    """
    return f"{count} {noun}{'' if count == 1 else 's'}"


def catalog_name(entry: CatalogCacheEntry) -> str:
    """What a cache is called: the file its catalog was last opened from, less its extension, or its id.

    :param entry: the cache.
    :returns: the name.
    """
    return entry.rehuco_path.stem if entry.rehuco_path is not None else str(entry.rehuco_id)


@dataclass
class CatalogCachesRow:
    """One cache, and what is ticked of it."""

    entry: CatalogCacheEntry
    """What a read found."""

    remove: bool = False
    """Whether the cache is ticked for removal."""

    view_state: bool = False
    """Whether its view state goes with it, once the cache is ticked; always ``False`` with none to remove."""


class CatalogCachesTableModel(QAbstractTableModel):
    """One row for each catalog cache found.

    :param checkable: whether the table has the two boxes, as the dialog's has; the Settings page's has none.
    :param parent: optional Qt parent.
    """

    def __init__(self, *, checkable: bool, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.__columns: Final = CHECKABLE_COLUMNS if checkable else READ_ONLY_COLUMNS
        self.__rows: list[CatalogCachesRow] = []
        self.__open_id: UUID | None = None

    # region Building and reading

    def set_entries(self, entries: tuple[CatalogCacheEntry, ...]) -> None:
        """Replace every row, as one model reset. What was ticked of a cache still there stays ticked.

        :param entries: what a read found.
        """
        before = {row.entry.rehuco_id: row for row in self.__rows}
        self.beginResetModel()
        self.__rows = [self.__row_of(entry, before.get(entry.rehuco_id)) for entry in entries]
        self.endResetModel()

    def set_open_catalog(self, open_id: UUID | None) -> None:
        """Say which catalog is open now: its row loses its boxes, and is unticked if it was ticked.

        :param open_id: the open catalog's id, or ``None`` for none.
        """
        self.__open_id = open_id
        for row in self.__rows:
            if self.__is_open(row.entry):
                row.remove = False
        if self.__rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.__rows) - 1, len(self.__columns) - 1))

    def rows(self) -> tuple[CatalogCachesRow, ...]:
        """Every row, in the order listed."""
        return tuple(self.__rows)

    def check_orphans(self) -> None:
        """Tick for removal every cache no catalog can open: not the open one, and not one that cannot be checked."""
        for position, row in enumerate(self.__rows):
            if row.entry.status.is_orphan and not self.__is_open(row.entry) and not row.remove:
                row.remove = True
                self.dataChanged.emit(
                    self.index(position, 0), self.index(position, 1), [Qt.ItemDataRole.CheckStateRole]
                )

    def checked(self) -> tuple[tuple[CatalogCacheEntry, bool], ...]:
        """What is ticked for removal.

        :returns: each cache ticked, with whether its view state goes with it.
        """
        return tuple((row.entry, row.view_state) for row in self.__rows if row.remove)

    def summary(self) -> str:
        """What the caches amount to, in a line.

        :returns: the count and size of all of them, of the orphans, and how many cannot be checked.
        """
        if not self.__rows:
            return "No catalog caches."
        entries = [row.entry for row in self.__rows]
        orphans = [entry for entry in entries if entry.status.is_orphan and not self.__is_open(entry)]
        parts = [f"{counted(len(entries), 'cache')}, {humanize.naturalsize(sum(e.size for e in entries))}"]
        if orphans:
            parts.append(f"{counted(len(orphans), 'orphan')}, {humanize.naturalsize(sum(e.size for e in orphans))}")
        unchecked = sum(
            1 for entry in entries if entry.status is CacheStatus.CANNOT_CHECK and not self.__is_open(entry)
        )
        if unchecked:
            parts.append(f"{unchecked} can't be checked")
        return " · ".join(parts)

    def status_text(self, entry: CatalogCacheEntry) -> str:
        """The status a cache shows: the open catalog's is *Open*, whatever its file was found to be.

        :param entry: the cache.
        :returns: its status.
        """
        return str(CacheStatus.OPEN) if self.__is_open(entry) else entry.status_text

    # endregion

    # region Qt model interface

    @override
    def rowCount(self, parent: ModelIndex = QModelIndex()) -> int:  # noqa: N802  (Qt API name)
        return 0 if parent.isValid() else len(self.__rows)

    @override
    def columnCount(self, parent: ModelIndex = QModelIndex()) -> int:  # noqa: N802  (Qt API name)
        return 0 if parent.isValid() else len(self.__columns)

    @override
    def headerData(  # noqa: N802  (Qt API name)
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.__columns[section].value
        return None

    @override
    def flags(self, index: ModelIndex) -> Qt.ItemFlag:
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        row, column = self.__rows[index.row()], self.__columns[index.column()]
        if column is CacheColumn.REMOVE and not self.__is_open(row.entry):
            return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable
        if column is CacheColumn.VIEW_STATE:
            # greyed while its cache is not ticked, still showing what it will do once it is
            usable = row.remove and row.entry.has_view_state
            return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable if usable else Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled

    @override
    def data(self, index: ModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        row, column = self.__rows[index.row()], self.__columns[index.column()]
        if role == Qt.ItemDataRole.CheckStateRole:
            return self.__check_state(row, column)
        if role == Qt.ItemDataRole.DisplayRole:
            return self.__text(row.entry, column)
        if role == Qt.ItemDataRole.ToolTipRole:
            return self.__hint(row.entry, column)
        if role == Qt.ItemDataRole.TextAlignmentRole and column is CacheColumn.SIZE:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None

    @override
    def setData(  # noqa: N802  (Qt API name)
        self, index: ModelIndex, value: Any, role: int = Qt.ItemDataRole.EditRole
    ) -> bool:
        if not index.isValid() or role != Qt.ItemDataRole.CheckStateRole:
            return False
        row, column = self.__rows[index.row()], self.__columns[index.column()]
        ticked = Qt.CheckState(value) == Qt.CheckState.Checked
        if column is CacheColumn.REMOVE and not self.__is_open(row.entry):
            row.remove = ticked
        elif column is CacheColumn.VIEW_STATE and row.remove and row.entry.has_view_state:
            row.view_state = ticked
        else:
            return False
        # the second box is enabled by the first, so both are repainted whichever was clicked
        self.dataChanged.emit(self.index(index.row(), 0), self.index(index.row(), 1), [Qt.ItemDataRole.CheckStateRole])
        return True

    # endregion

    def __row_of(self, entry: CatalogCacheEntry, before: CatalogCachesRow | None) -> CatalogCachesRow:
        """The row of a cache just read.

        :param entry: the cache.
        :param before: its row until now, if it had one: what was ticked stays ticked while the cache's status is
            what it was. A cache ticked as an orphan and found in use by the next read starts over unticked, or a
            Refresh would leave a live catalog's cache and browsers ticked to go.
        :returns: the row; a cache whose catalog is known gone starts with its view state to go, once the cache
            itself is ticked, and any other with it kept.
        """
        if before is None or before.entry.status is not entry.status:
            return CatalogCachesRow(entry, view_state=entry.status in VIEW_STATE_GOES_WITH and entry.has_view_state)
        return CatalogCachesRow(
            entry, before.remove and not self.__is_open(entry), before.view_state and entry.has_view_state
        )

    def __is_open(self, entry: CatalogCacheEntry) -> bool:
        """Whether a cache is the open catalog's.

        :param entry: the cache.
        :returns: ``True`` when it is.
        """
        return entry.rehuco_id == self.__open_id

    def __check_state(self, row: CatalogCachesRow, column: CacheColumn) -> Qt.CheckState | None:
        """What a box shows, or nothing where the row has no such box.

        :param row: the row.
        :param column: the column.
        :returns: the state; ``None`` for a cell with no box.
        """
        if self.__is_open(row.entry):
            return None
        if column is CacheColumn.REMOVE:
            return Qt.CheckState.Checked if row.remove else Qt.CheckState.Unchecked
        if column is CacheColumn.VIEW_STATE and row.entry.has_view_state:
            return Qt.CheckState.Checked if row.view_state else Qt.CheckState.Unchecked
        return None

    def __text(self, entry: CatalogCacheEntry, column: CacheColumn) -> str | None:
        """What a cell says.

        :param entry: the cache.
        :param column: the column.
        :returns: its text; ``None`` for a box.
        """
        match column:
            case CacheColumn.CATALOG:
                return catalog_name(entry)
            case CacheColumn.SIZE:
                return humanize.naturalsize(entry.size)
            case CacheColumn.LAST_USED:
                return datetime.fromtimestamp(entry.last_used).strftime(LAST_USED_FORMAT)
            case CacheColumn.OPENED_FROM:
                return "" if entry.rehuco_path is None else str(entry.rehuco_path)
            case CacheColumn.STATUS:
                return self.status_text(entry)
            case _:
                return None

    def __hint(self, entry: CatalogCacheEntry, column: CacheColumn) -> str | None:
        """What a cell's tooltip says.

        :param entry: the cache.
        :param column: the column.
        :returns: the tooltip; ``None`` for a cell with none.
        """
        match column:
            case CacheColumn.CATALOG:
                return str(entry.rehuco_id)
            case CacheColumn.OPENED_FROM:
                return None if entry.rehuco_path is None else str(entry.rehuco_path)
            case CacheColumn.VIEW_STATE:
                return VIEW_STATE_HINT if entry.has_view_state else None
            case CacheColumn.STATUS:
                return self.__status_hint(entry)
            case _:
                return None

    def __status_hint(self, entry: CatalogCacheEntry) -> str:
        """What a status's tooltip says.

        :param entry: the cache.
        :returns: the tooltip.
        """
        if self.__is_open(entry):
            return STATUS_HINTS[CacheStatus.OPEN]
        if entry.status is CacheStatus.CANNOT_CHECK:
            return f"Nothing is known of the catalog file: {entry.reason}."
        return STATUS_HINTS[entry.status]
