"""A table browser's model over the cache: one row per record, a column per field the cache holds (#377, #379)."""

from bisect import bisect_right
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path
from typing import Any, Final, cast, override
from uuid import UUID

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QObject, QPersistentModelIndex, Qt
from PySide6.QtGui import QGuiApplication, QPalette
from rehuco_core import (
    ASSET_PLUGIN,
    DEFAULT_PLUGIN_REGISTRY,
    CatalogRow,
    RecordKind,
    catalog_path_key,
    catalog_type_fields,
    natural_path_sort_key,
    natural_sort_key,
)

LIST_SEPARATOR: Final = ", "
"""Joins a record's authors, tags or levels into one cell, in the order the record lists them."""

LEGACY_FORMAT: Final = "tc"
"""What the Format column holds for a legacy ``.tc``: a format of its own, not "version 0"."""

UNKNOWN_FORMAT: Final = "?"
"""What the Format column holds for a ``.rehu`` whose version the cache does not know -- unreadable, or not read since
the cache learned to store it -- so it is never mistaken for a ``.tc``."""

type RowKey = tuple[UUID, str]
"""A resource as a browser names it to others: its root's id and its root-relative path (#379), which
:meth:`~rehuco_agent.rehuco.root_catalog.RootCatalog.resource_key` alone turns into what it is reached by (#414)."""


class CatalogColumn(IntEnum):
    """The table's columns, in their logical order. The first four are #377's and keep their places, so a header state
    saved before the others existed restores onto the same columns."""

    AUTHORS = 0
    TITLE = 1
    TYPE = 2
    PATH = 3
    PUBLISHER = 4
    URL = 5
    TAGS = 6
    RELEASED = 7
    SIZE = 8
    UPDATED = 9
    FORMAT = 10
    ADVERTISED_DURATION = 11
    ORIGINAL_DURATION = 12
    CURRENT_DURATION = 13
    LEVEL = 14
    ADVERTISED_COUNT = 15
    CURRENT_COUNT = 16
    SERVER = 17
    ROOT = 18
    KIND = 19
    LICENSES = 20
    FORMATS = 21
    COMPATIBILITY = 22
    SOURCE_UPDATED = 23
    ADVERTISED_VERSION = 24
    CURRENT_VERSION = 25
    ADVERTISED_SIZE = 26
    ADVERTISED_TRIANGLES = 27
    ADVERTISED_TEXTURE_SIZE = 28
    TRIANGLES = 29
    TEXTURE_SIZE = 30
    ACQUIRED = 31
    BOOKMARK = 32


@dataclass(frozen=True, slots=True)
class ColumnSpec:
    """What one column shows and how it sorts.

    :param title: the header.
    :param value: the cell's actual value -- an ``int`` of bytes or seconds stays an ``int``, for a delegate to format
        and the sort to compare; ``None`` (or ``""``) where the record states none.
    :param default_visible: whether a plain browser starts with it shown.
    :param numeric: whether it is a number, aligned right.
    :param sort_key: what a present value sorts by; the value itself unless given.
    :param is_missing: whether a cell's value is no value -- the record states none. A missing one sorts as the
        smallest value: first ascending, last descending, so one click on a header brings the rows lacking it to the
        top and the other to the bottom.
    :param preset_visible: whether a preset for the column's type shows it; one that does not leaves it to the header
        menu (#678), which an asset's many columns need.
    """

    title: str
    value: Callable[[CatalogRow], object]
    default_visible: bool = True
    numeric: bool = False
    sort_key: Callable[[Any], Any] | None = None
    is_missing: Callable[[object], bool] = lambda value: value is None or value == ""
    preset_visible: bool = True


def title_of(entry: CatalogRow) -> str:
    """A record's title -- or, for one that could not be read and has none, its file name, which still says which it
    is."""
    return entry.record.title or Path(entry.record.path).name


def format_of(entry: CatalogRow) -> int | str:
    """Which file format a record is in: its ``.rehu`` version, :data:`LEGACY_FORMAT` or :data:`UNKNOWN_FORMAT` --
    read from ``kind`` and the version together, never from a missing version alone."""
    record = entry.record
    if record.kind is RecordKind.TC:
        return LEGACY_FORMAT
    return UNKNOWN_FORMAT if record.format_version is None else record.format_version


def format_sort_key(value: int | str) -> int:
    """What a known format sorts by: its version, a legacy ``.tc`` below them all as the oldest format."""
    return -1 if value == LEGACY_FORMAT else cast(int, value)


def joined(values: Iterable[str]) -> str:
    """A list as one cell."""
    return LIST_SEPARATOR.join(values)


def folded(value: str) -> str:
    """A text cell's sort key: case ignored."""
    return value.casefold()


COLUMNS: Final[Mapping[CatalogColumn, ColumnSpec]] = {
    CatalogColumn.AUTHORS: ColumnSpec("Authors", lambda entry: joined(entry.record.authors), sort_key=folded),
    CatalogColumn.TITLE: ColumnSpec("Title", title_of, sort_key=folded),
    CatalogColumn.TYPE: ColumnSpec("Type", lambda entry: entry.record.type, sort_key=folded),
    CatalogColumn.PATH: ColumnSpec(
        "Path", lambda entry: f"{entry.root_label}/{entry.record.path}", sort_key=natural_path_sort_key
    ),
    CatalogColumn.PUBLISHER: ColumnSpec("Publisher", lambda entry: entry.record.publisher, sort_key=folded),
    CatalogColumn.URL: ColumnSpec("URL", lambda entry: entry.record.url, default_visible=False),
    CatalogColumn.TAGS: ColumnSpec("Tags", lambda entry: joined(entry.record.tags), sort_key=folded),
    CatalogColumn.RELEASED: ColumnSpec("Released", lambda entry: entry.record.released),
    CatalogColumn.SIZE: ColumnSpec("Size", lambda entry: entry.record.current_size, numeric=True),
    CatalogColumn.UPDATED: ColumnSpec("Updated", lambda entry: entry.record.updated),
    CatalogColumn.FORMAT: ColumnSpec(
        "Format",
        format_of,
        numeric=True,
        sort_key=format_sort_key,
        is_missing=lambda value: value == UNKNOWN_FORMAT,
    ),
    CatalogColumn.ADVERTISED_DURATION: ColumnSpec(
        "Advertised duration", lambda entry: entry.record.advertised_duration, default_visible=False, numeric=True
    ),
    CatalogColumn.ORIGINAL_DURATION: ColumnSpec(
        "Original duration", lambda entry: entry.record.original_duration, default_visible=False, numeric=True
    ),
    CatalogColumn.CURRENT_DURATION: ColumnSpec(
        "Current duration", lambda entry: entry.record.current_duration, default_visible=False, numeric=True
    ),
    CatalogColumn.LEVEL: ColumnSpec(
        "Level", lambda entry: joined(entry.record.level), default_visible=False, sort_key=folded
    ),
    CatalogColumn.ADVERTISED_COUNT: ColumnSpec(
        "Advertised count",
        lambda entry: entry.record.advertised_count,
        default_visible=False,
        numeric=True,
        # a claim such as "500+" sorts by its number, not as text
        sort_key=natural_sort_key,
    ),
    CatalogColumn.CURRENT_COUNT: ColumnSpec(
        "Current count", lambda entry: entry.record.current_count, default_visible=False, numeric=True
    ),
    # a row alone does not know where its root is mapped from: the model fills the cell in
    CatalogColumn.SERVER: ColumnSpec("Server", lambda _entry: "", sort_key=folded),
    CatalogColumn.ROOT: ColumnSpec("Root", lambda entry: entry.root_label, default_visible=False, sort_key=folded),
    # an asset's columns (#678): all appended and hidden, and only the one a library is sorted by is shown by its preset
    CatalogColumn.KIND: ColumnSpec(
        "Kind", lambda entry: entry.record.asset_kind, default_visible=False, sort_key=folded, preset_visible=False
    ),
    CatalogColumn.LICENSES: ColumnSpec(
        "Licenses",
        lambda entry: joined(entry.record.licenses),
        default_visible=False,
        sort_key=folded,
        preset_visible=False,
    ),
    CatalogColumn.FORMATS: ColumnSpec(
        "Formats",
        lambda entry: joined(entry.record.formats),
        default_visible=False,
        sort_key=folded,
        preset_visible=False,
    ),
    CatalogColumn.COMPATIBILITY: ColumnSpec(
        "Compatibility",
        lambda entry: joined(f"{name}: {versions}" for name, versions in entry.record.compatibility),
        default_visible=False,
        sort_key=folded,
        preset_visible=False,
    ),
    CatalogColumn.SOURCE_UPDATED: ColumnSpec(
        "Source updated", lambda entry: entry.record.source_updated, default_visible=False, preset_visible=False
    ),
    CatalogColumn.ADVERTISED_VERSION: ColumnSpec(
        "Advertised version",
        lambda entry: entry.record.advertised_version,
        default_visible=False,
        sort_key=natural_sort_key,
        preset_visible=False,
    ),
    CatalogColumn.CURRENT_VERSION: ColumnSpec(
        "Current version",
        lambda entry: entry.record.current_version,
        default_visible=False,
        sort_key=natural_sort_key,
        preset_visible=False,
    ),
    CatalogColumn.ADVERTISED_SIZE: ColumnSpec(
        "Advertised size",
        lambda entry: entry.record.advertised_size,
        default_visible=False,
        numeric=True,
        preset_visible=False,
    ),
    CatalogColumn.ADVERTISED_TRIANGLES: ColumnSpec(
        "Advertised triangles",
        lambda entry: entry.record.advertised_triangles,
        default_visible=False,
        numeric=True,
        # a range such as "12,40-60" sorts by its numbers, not as text
        sort_key=natural_sort_key,
        preset_visible=False,
    ),
    CatalogColumn.ADVERTISED_TEXTURE_SIZE: ColumnSpec(
        "Advertised texture size",
        lambda entry: entry.record.advertised_texture_size,
        default_visible=False,
        numeric=True,
        sort_key=natural_sort_key,
        preset_visible=False,
    ),
    CatalogColumn.TRIANGLES: ColumnSpec(
        "Triangles", lambda entry: entry.record.triangles, default_visible=False, numeric=True, preset_visible=False
    ),
    CatalogColumn.TEXTURE_SIZE: ColumnSpec(
        "Texture size",
        lambda entry: entry.record.texture_size,
        default_visible=False,
        numeric=True,
        preset_visible=False,
    ),
    CatalogColumn.ACQUIRED: ColumnSpec("Acquired", lambda entry: entry.record.acquired, default_visible=False),
    # nor does a row know whether it is bookmarked, which the model fills in too (#785)
    CatalogColumn.BOOKMARK: ColumnSpec("Bookmark", lambda _entry: None, default_visible=False),
}
"""Every column, in :class:`CatalogColumn` order."""

DEFAULT_HIDDEN: Final = frozenset(column for column, spec in COLUMNS.items() if not spec.default_visible)
"""The columns a plain browser starts with hidden: the URL, the root's label, the bookmark's mark, and the type-specific
ones a preset shows (#400)."""

HIDDEN_WHEN_ADDED_LATER: Final = frozenset({CatalogColumn.SERVER})
"""The columns a new browser shows but one saved before they existed hides -- on top of :data:`DEFAULT_HIDDEN`, which
that one hides too -- so a browser set up by hand does not change under its user (#627)."""

TYPE_COLUMNS: Final[Mapping[str, CatalogColumn]] = {
    "advertised_duration": CatalogColumn.ADVERTISED_DURATION,
    "original_duration": CatalogColumn.ORIGINAL_DURATION,
    "current_duration": CatalogColumn.CURRENT_DURATION,
    "level": CatalogColumn.LEVEL,
    "advertised_count": CatalogColumn.ADVERTISED_COUNT,
    "current_count": CatalogColumn.CURRENT_COUNT,
    "asset_kind": CatalogColumn.KIND,
    "compatibility": CatalogColumn.COMPATIBILITY,
    "source_updated": CatalogColumn.SOURCE_UPDATED,
    "advertised_version": CatalogColumn.ADVERTISED_VERSION,
    "current_version": CatalogColumn.CURRENT_VERSION,
    "advertised_size": CatalogColumn.ADVERTISED_SIZE,
    "advertised_triangles": CatalogColumn.ADVERTISED_TRIANGLES,
    "advertised_texture_size": CatalogColumn.ADVERTISED_TEXTURE_SIZE,
    "triangles": CatalogColumn.TRIANGLES,
    "texture_size": CatalogColumn.TEXTURE_SIZE,
    "acquired": CatalogColumn.ACQUIRED,
    "formats": CatalogColumn.FORMATS,
    "licenses": CatalogColumn.LICENSES,
}
"""The column each of the cache's type-specific fields (:data:`~rehuco_core.TYPE_FIELD_NAMES`) shows in, by the
field's name -- what turns a type's :func:`~rehuco_core.catalog_type_fields` into columns (#400, #678)."""


@dataclass(frozen=True, slots=True)
class Descending:
    """A sort key turned round, so one key function serves both orders -- for :func:`sorted` and for :func:`bisect`
    alike, which takes no ``reverse``.

    :param value: the key it wraps.
    """

    value: Any

    def __lt__(self, other: Descending) -> bool:
        return other.value < self.value


@dataclass(frozen=True, slots=True)
class CatalogTotals:
    """What the rows a model holds add up to (#454). ``None`` is not ``0``: ``0`` is a measurement (an empty pack), and
    ``None`` is a record stating none, so a total says how many rows it left out.

    :param count: the rows.
    :param legacy: how many of them are legacy ``.tc`` files. Their sizes and image counts are old claims -- often a
        literal ``0`` -- so the totals below leave them out and the status line names them instead.
    :param size: the sum of every ``.rehu`` row's ``current_size`` that is not ``None``, in bytes.
    :param unmeasured_size: the ``.rehu`` rows with no ``current_size``.
    :param images: the sum of every ``.rehu`` row's ``current_count`` that is not ``None``.
    :param unmeasured_images: the ``.rehu`` rows of a type that declares ``current_count`` and state none.
    :param has_images: whether any ``.rehu`` row has a ``current_count`` or is of a type that declares one -- whether
        an image total means anything for these rows.
    """

    count: int = 0
    legacy: int = 0
    size: int = 0
    unmeasured_size: int = 0
    images: int = 0
    unmeasured_images: int = 0
    has_images: bool = False


@dataclass(slots=True)
class _Tally:
    """A running :class:`CatalogTotals`: rows added to it and taken out of it, one at a time."""

    count: int = 0
    legacy: int = 0
    size: int = 0
    unmeasured_size: int = 0
    images: int = 0
    unmeasured_images: int = 0
    image_rows: int = 0

    def totals(self) -> CatalogTotals:
        """What it holds now."""
        return CatalogTotals(
            self.count,
            self.legacy,
            self.size,
            self.unmeasured_size,
            self.images,
            self.unmeasured_images,
            self.image_rows > 0,
        )


class CatalogTableModel(QAbstractTableModel):  # pylint: disable=too-many-instance-attributes
    """A read-only table over :class:`~rehuco_core.CatalogRow` entries.

    **Cells hold values, delegates format them.** A size is its ``int`` of bytes and a duration its seconds, so two
    sizes that read alike on screen still sort apart, and a delegate on the view says how each reads.

    **Reset only when every row is replaced** (:meth:`set_rows`, after a scan or a new filter). What the app itself
    renames, writes or deletes arrives through :meth:`update_rows`: each row it touched is changed, moved, inserted or
    removed where it stands, so a selection survives, and the totals are adjusted by that row alone -- never recomputed.

    **Sorted here, not by a proxy and not by the query.** Every row is already in memory, so a header click is one
    Python sort on a typed key per column, where a `QSortFilterProxyModel` calls back into :meth:`data` twice per
    comparison and an ``ORDER BY`` would re-read the whole cache and reset the view. A missing value sorts after every
    value in either order. The sort a view asked for is kept and applied to new rows; column ``-1`` is the cache's own
    order (root, then path).

    **A row's key is worked out once per sorted column** (#455): the rows a filter picks are the very objects the last
    read built, so a keystroke re-sorts by keys already known -- at 100k rows, a sorted browser's new filter went from
    about 500 ms to under 100. A key outlives its row being filtered out, and is dropped only when a full load says the
    catalog no longer has the row (:meth:`set_rows`'s ``catalog``), so the keys never outgrow the catalog. Ties keep
    the cache's order by the sort's stability, never by a key of their own.

    :param parent: optional Qt parent.
    """

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.__source: list[CatalogRow] = []
        """The rows in the cache's own order -- what an unsorted view shows."""
        self.__rows: list[CatalogRow] = []
        self.__by_id: dict[int, CatalogRow] = {}
        self.__root_positions: dict[UUID, int] = {}
        self.__sort_column = -1
        self.__sort_order = Qt.SortOrder.AscendingOrder
        self.__column_keys: dict[int, tuple[CatalogRow, tuple[int, Any]]] = {}
        """Each row's key in the sorted column, by resource id, with the row it was worked out for. A key depends on
        the record and the root's label alone -- the Server's, though, goes when the roots' servers change
        (:meth:`set_servers`), and the Bookmark's when the bookmarks do (:meth:`set_bookmarked`) -- so a read
        that found a row unchanged keeps its key."""
        self.__declares_count: dict[str, bool] = {}
        self.__tally = _Tally()
        self.__offline: dict[UUID, str] = {}
        """Why each root that cannot be reached cannot, by its id: its rows are grayed and say so (#511)."""
        self.__servers: dict[UUID, str] = {}
        """The server each root's files are on, by its id: what the Server column shows (#627)."""
        self.__bookmarked: frozenset[str] = frozenset()
        """The records bookmarked in the open catalog, by their ids: what the Bookmark column marks (#785)."""

    @property
    def totals(self) -> CatalogTotals:
        """What the rows add up to, kept by the model so a status line reads it without calling :meth:`data`."""
        return self.__tally.totals()

    def totals_of(self, rows: Iterable[int]) -> CatalogTotals:
        """What some of the rows add up to, by the same rule as :attr:`totals` (#462) -- one pass over those rows, so
        a selection of every row costs no Qt call per cell.

        :param rows: the row numbers; any out of range are ignored, and a repeated one is counted once.
        :returns: their totals.
        """
        tally, held = _Tally(), self.__rows
        for row in set(rows):
            if 0 <= row < len(held):
                self.__account(held[row], 1, tally)
        return tally.totals()

    def set_rows(
        self, rows: Sequence[CatalogRow], root_ids: Iterable[UUID], *, catalog: Collection[int] | None = None
    ) -> None:
        """Replace every row, in the sort the view last asked for.

        :param rows: the rows, in the cache's order.
        :param root_ids: the roots' ids, in the roots' order -- which places a row inserted later where the cache would.
        :param catalog: the ids of every row the catalog holds now, shown here or not, whose sort keys are worth
            keeping; any other row's is dropped. ``None`` keeps them all: a filter over the same catalog.
        """
        if catalog is not None:
            keys = self.__column_keys
            for resource_id in keys.keys() - catalog:
                del keys[resource_id]
        self.beginResetModel()
        self.__source = list(rows)
        self.__by_id = {entry.resource_id: entry for entry in self.__source}
        self.__root_positions = {root_id: position for position, root_id in enumerate(root_ids)}
        self.__tally = _Tally()
        for entry in self.__source:
            self.__account(entry, 1, self.__tally)
        self.__rows = self.__sorted()
        self.endResetModel()

    def update_rows(self, affected: Iterable[int], fresh: Sequence[CatalogRow]) -> None:
        """Bring the rows a change touched up to date in place -- never a reset (#379).

        :param affected: the ids of every row the change may have touched, whether or not this model shows it.
        :param fresh: those of them that exist and match this model's query now, as the cache reads them.
        """
        current = {entry.resource_id: entry for entry in fresh}
        for resource_id in sorted(set(affected) | set(current)):
            old, new = self.__by_id.get(resource_id), current.get(resource_id)
            if old is not None and new is not None:
                self.__replace(old, new)
            elif old is not None:
                self.__remove(old)
            elif new is not None:
                self.__insert(new)

    def set_offline_roots(self, offline: Mapping[UUID, str]) -> None:
        """Gray the rows of the roots that cannot be reached, each saying why when hovered (#511).

        :param offline: why each such root cannot be reached, by its id; every other root's rows are drawn as usual.
        """
        if dict(offline) == self.__offline:
            return
        self.__offline = dict(offline)
        if self.__rows:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(len(self.__rows) - 1, len(COLUMNS) - 1),
                [Qt.ItemDataRole.ForegroundRole, Qt.ItemDataRole.ToolTipRole],
            )

    def set_servers(self, servers: Mapping[UUID, str]) -> None:
        """Say which server each root's files are on, for the Server column (#627).

        :param servers: the server of each root with a location here, by its id (``local`` for this machine's own
            disks); a root left out shows none.
        """
        if dict(servers) == self.__servers:
            return
        self.__servers = dict(servers)
        self.__refresh_column(CatalogColumn.SERVER)

    def set_bookmarked(self, uids: frozenset[str]) -> None:
        """Say which records are bookmarked, for the Bookmark column ([[plugins#bookmarks]], #785).

        :param uids: their ids. A legacy ``.tc`` has none, so it is never one of them.
        """
        if uids == self.__bookmarked:
            return
        self.__bookmarked = uids
        self.__refresh_column(CatalogColumn.BOOKMARK)

    def __refresh_column(self, column: CatalogColumn) -> None:
        """Show a column whose values come from outside the rows, now that they changed, in the order they now
        give if it is the sorted one.

        :param column: the column.
        """
        if self.__sort_column == column:
            # the keys held are this column's, worked out from its old values
            self.__column_keys.clear()
            self.sort(self.__sort_column, self.__sort_order)
        if self.__rows:
            self.dataChanged.emit(
                self.index(0, column), self.index(len(self.__rows) - 1, column), [Qt.ItemDataRole.DisplayRole]
            )

    def offline_reason(self, root_id: UUID) -> str | None:
        """Why a root cannot be reached, or ``None`` when it can.

        :param root_id: the root.
        :returns: the reason, as its rows' tooltip says it.
        """
        return self.__offline.get(root_id)

    def row_key(self, row: int) -> RowKey | None:
        """Which resource a row is, as a browser names it to others.

        :param row: the row.
        :returns: its root's id and root-relative path; ``None`` out of range.
        """
        if not 0 <= row < len(self.__rows):
            return None
        entry = self.__rows[row]
        return entry.root_id, entry.record.path

    def rows_of(self, keys: Collection[RowKey]) -> list[int]:
        """Which rows hold the given resources; one no row holds is left out.

        :param keys: the resources, as :meth:`row_key` names them.
        :returns: their rows, in row order.
        """
        return [row for row, entry in enumerate(self.__rows) if (entry.root_id, entry.record.path) in keys]

    def authors_of(self, row: int) -> tuple[str, ...]:
        """The individual authors of a row's record, in the record's order.

        :param row: the row.
        :returns: their names; empty out of range or for a record with none.
        """
        if not 0 <= row < len(self.__rows):
            return ()
        return tuple(self.__rows[row].record.authors)

    def is_asset(self, row: int) -> bool:
        """Whether a row's record is an asset ([[assets#licenses]], #688), however it spells its type.

        :param row: the row.
        :returns: whether it is; ``False`` out of range.
        """
        if not 0 <= row < len(self.__rows):
            return False
        return DEFAULT_PLUGIN_REGISTRY.main_key(self.__rows[row].record.type) == ASSET_PLUGIN.key

    def url_of(self, row: int) -> str:
        """The primary source's URL of a row's record, as stored, without the blanks around it.

        :param row: the row.
        :returns: the URL; empty out of range or for a record with none.
        """
        if not 0 <= row < len(self.__rows):
            return ""
        return self.__rows[row].record.url.strip()

    # region Sorting

    @override
    def sort(self, column: int, order: Qt.SortOrder = Qt.SortOrder.AscendingOrder) -> None:
        """Order the rows by ``column``; a row's persistent indexes follow it, so the selection survives.

        :param column: the column to sort on; out of range (``-1``) is the cache's own order.
        :param order: ascending or descending.
        """
        if column != self.__sort_column:
            self.__column_keys.clear()
        self.__sort_column = column
        self.__sort_order = order
        self.layoutAboutToBeChanged.emit()
        persistent = self.persistentIndexList()
        followed = [self.__rows[index.row()] for index in persistent]
        self.__rows = self.__sorted()
        row_of = {id(entry): row for row, entry in enumerate(self.__rows)}
        self.changePersistentIndexList(
            persistent,
            [self.index(row_of[id(entry)], index.column()) for index, entry in zip(persistent, followed, strict=True)],
        )
        self.layoutChanged.emit()

    def __sorted(self) -> list[CatalogRow]:
        """The source rows in the current sort; a stable sort of rows in the cache's order, so equal keys keep it --
        descending too, since a reversed sort keeps equal items in their order."""
        if not self.__sorting():
            return list(self.__source)
        return sorted(self.__source, key=self.__column_key, reverse=self.__sort_order == Qt.SortOrder.DescendingOrder)

    def __sorting(self) -> bool:
        """Whether a column is sorted on, rather than the cache's own order shown."""
        return 0 <= self.__sort_column < len(COLUMNS)

    def __sort_key(self, entry: CatalogRow) -> tuple[Any, ...]:
        """Where ``entry`` sorts in the current order: its column's value, a missing one as the smallest, then the
        cache's order between equals -- which stays ascending whichever way the column runs.

        :param entry: the row.
        :returns: its key.
        """
        if not self.__sorting():
            return self.__cache_key(entry)
        key = self.__column_key(entry)
        if self.__sort_order == Qt.SortOrder.DescendingOrder:
            return Descending(key), self.__cache_key(entry)
        return key, self.__cache_key(entry)

    def __value(self, entry: CatalogRow, column: CatalogColumn) -> object:
        """What a row's cell in ``column`` holds: the column's own value, but for the Server, which is its root's,
        and the Bookmark, which is ``True`` or nothing."""
        if column is CatalogColumn.SERVER:
            return self.__servers.get(entry.root_id, "")
        if column is CatalogColumn.BOOKMARK:
            return True if entry.record.uuid in self.__bookmarked else None
        return COLUMNS[column].value(entry)

    def __column_key(self, entry: CatalogRow) -> tuple[int, Any]:
        """Where ``entry`` sorts by the sorted column alone, ascending: its value, a missing one as the smallest.

        :param entry: the row.
        :returns: its key, worked out once per row as long as its record and root label stay the same.
        """
        # through a local: pylint_qt reads a subscript on a QObject's attribute as a signal's
        keys = self.__column_keys
        cached = keys.get(entry.resource_id)
        if cached is not None:
            held, key = cached
            if held is entry:
                return key
            if held.record == entry.record and held.root_label == entry.root_label:
                # re-pointed at the new object, so the next lookup is the identity test
                keys[entry.resource_id] = (entry, key)
                return key
        column = CatalogColumn(self.__sort_column)
        spec = COLUMNS[column]
        value = self.__value(entry, column)
        if spec.is_missing(value):
            key: tuple[int, Any] = (0, 0)
        else:
            key = (1, spec.sort_key(value) if spec.sort_key is not None else value)
        keys[entry.resource_id] = (entry, key)
        return key

    def __cache_key(self, entry: CatalogRow) -> tuple[int, str]:
        """Where the cache would put ``entry``: by its root's position, then by its path's key."""
        position = self.__root_positions.get(entry.root_id, len(self.__root_positions))
        return position, catalog_path_key(entry.record.path)

    # endregion

    # region Updating in place

    def __replace(self, old: CatalogRow, new: CatalogRow) -> None:
        """Show ``new`` in ``old``'s row, moving it where the sort now puts it."""
        # the containers through locals: pylint_qt reads a subscript on a QObject's attribute as a signal's
        rows, source, by_id = self.__rows, self.__source, self.__by_id
        self.__account(old, -1, self.__tally)
        self.__account(new, 1, self.__tally)
        by_id[new.resource_id] = new
        # a rename changes where the cache would put it, too
        source.remove(old)
        source.insert(bisect_right(source, self.__cache_key(new), key=self.__cache_key), new)
        row = rows.index(old)
        rows.pop(row)
        target = bisect_right(rows, self.__sort_key(new), key=self.__sort_key)
        if target == row:
            rows.insert(row, new)
        else:
            rows.insert(row, old)
            # Qt names the row the moved one goes *before*, counted before it left
            self.beginMoveRows(QModelIndex(), row, row, QModelIndex(), target + 1 if target > row else target)
            rows.pop(row)
            rows.insert(target, new)
            self.endMoveRows()
            row = target
        self.dataChanged.emit(self.index(row, 0), self.index(row, len(COLUMNS) - 1))

    def __insert(self, new: CatalogRow) -> None:
        """Show a row this model did not have, where the sort puts it."""
        rows, source, by_id = self.__rows, self.__source, self.__by_id
        self.__account(new, 1, self.__tally)
        by_id[new.resource_id] = new
        source.insert(bisect_right(source, self.__cache_key(new), key=self.__cache_key), new)
        target = bisect_right(rows, self.__sort_key(new), key=self.__sort_key)
        self.beginInsertRows(QModelIndex(), target, target)
        rows.insert(target, new)
        self.endInsertRows()

    def __remove(self, old: CatalogRow) -> None:
        """Drop a row that is gone or no longer matches."""
        rows, by_id = self.__rows, self.__by_id
        row = rows.index(old)
        self.beginRemoveRows(QModelIndex(), row, row)
        rows.pop(row)
        self.__source.remove(old)
        by_id.pop(old.resource_id)
        self.__column_keys.pop(old.resource_id, None)
        self.__account(old, -1, self.__tally)
        self.endRemoveRows()

    def __account(self, entry: CatalogRow, sign: int, tally: _Tally) -> None:
        """Add one row to ``tally``, or with ``sign`` ``-1`` take it out -- the one rule the totals of a reset, of an
        update in place and of a selection all keep them by; ``None`` is never read as ``0``."""
        record = entry.record
        tally.count += sign
        if record.kind is RecordKind.TC:
            tally.legacy += sign
            return
        if record.current_size is None:
            tally.unmeasured_size += sign
        else:
            tally.size += sign * record.current_size
        declares = self.__declares_count
        declared = declares.get(record.type)
        if declared is None:
            declared = declares[record.type] = "current_count" in catalog_type_fields(record.type)
        if record.current_count is not None:
            tally.images += sign * record.current_count
        elif declared:
            tally.unmeasured_images += sign
        if record.current_count is not None or declared:
            tally.image_rows += sign

    # endregion

    # region Qt

    @override
    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.__rows)

    @override
    def columnCount(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(COLUMNS)

    @override
    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> str | None:
        if (
            orientation == Qt.Orientation.Horizontal
            and role == Qt.ItemDataRole.DisplayRole
            and 0 <= section < len(COLUMNS)
        ):
            return COLUMNS[CatalogColumn(section)].title
        return None

    @override
    def data(self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> object:
        if not index.isValid() or index.row() >= len(self.__rows) or not 0 <= index.column() < len(COLUMNS):
            return None
        entry = self.__rows[index.row()]
        column = CatalogColumn(index.column())
        if role == Qt.ItemDataRole.DisplayRole:
            value = self.__value(entry, column)
            return None if value == "" else value
        offline = self.__offline.get(entry.root_id)
        if role == Qt.ItemDataRole.ToolTipRole:
            return offline if offline is not None else self.__tooltip(entry, column)
        if role == Qt.ItemDataRole.ForegroundRole and offline is not None:
            return QGuiApplication.palette().color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text)
        if role == Qt.ItemDataRole.TextAlignmentRole and COLUMNS[column].numeric:
            return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        return None

    @staticmethod
    def __tooltip(entry: CatalogRow, column: CatalogColumn) -> str | None:
        """What hovering a cell says: why its record could not be read, else what its formatting hides."""
        record = entry.record
        if record.error:
            return record.error
        if column is CatalogColumn.SIZE and record.current_size is not None:
            return f"{record.current_size:,} bytes"
        if column is CatalogColumn.ADVERTISED_SIZE and record.advertised_size is not None:
            return f"{record.advertised_size:,} bytes"
        if column is CatalogColumn.FORMAT and format_of(entry) == UNKNOWN_FORMAT:
            return "Not read since the cache began recording format versions; a scan reads it."
        return None

    # endregion
