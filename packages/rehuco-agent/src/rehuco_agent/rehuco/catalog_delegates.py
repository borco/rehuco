"""How a table browser's numeric, date and bookmark cells read (#379, #623, #785): the model holds the value, a
delegate words or draws it."""

from datetime import tzinfo
from typing import Final, override

import humanize
from borco_pyside.widgets import RowBandDelegate
from borco_pyside.widgets.row_band_delegate import TEXT_PADDING
from PySide6.QtCore import QLocale, QModelIndex, QObject, QPersistentModelIndex, QRect, QSize
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QStyleOptionViewItem

from ..fields.local_time import local_time_text
from ..fields.widgets.duration_edit import DurationEdit
from ..svg_icon_cache import SvgIconCache
from .catalog_table_model import CatalogColumn

BOOKMARK_ICON: Final = ":/icons/bookmarks.svg"
"""What marks a bookmarked record: the Bookmarks dock's own icon."""

BOOKMARK_ICON_SIZE: Final = 16
"""How big the mark is drawn, in pixels, as a bookmark's glyph in the Bookmarks dock."""


class SizeDelegate(RowBandDelegate):
    """A size in bytes as a short human size, ``1.0K``; the exact bytes are the cell's tooltip, and its sort."""

    @override
    def displayText(self, value: object, locale: QLocale | QLocale.Language) -> str:  # noqa: N802  (Qt API name)
        if isinstance(value, int):
            return humanize.naturalsize(value, gnu=True)
        return super().displayText(value, locale)


class DurationDelegate(RowBandDelegate):
    """A duration in seconds as a field shows one, ``2h 15m`` ([[field-schema#duration-format]])."""

    @override
    def displayText(self, value: object, locale: QLocale | QLocale.Language) -> str:  # noqa: N802  (Qt API name)
        if isinstance(value, int):
            return DurationEdit.format(value)
        return super().displayText(value, locale)


class LocalTimeDelegate(RowBandDelegate):
    """A UTC timestamp, ``2026-11-08T15:32:54Z``, in local time, ``2026-11-08 17:32:54`` (#623).

    A value with no time, an empty one or one that is not a timestamp reads as stored; the cell's sort stays on the
    stored value.

    :param parent: optional Qt parent.
    :param tz: the zone to show a moment in; the machine's local zone when omitted.
    """

    def __init__(self, parent: QObject | None = None, *, tz: tzinfo | None = None) -> None:
        super().__init__(parent)
        self.__tz: Final = tz

    @override
    def displayText(self, value: object, locale: QLocale | QLocale.Language) -> str:  # noqa: N802  (Qt API name)
        text = local_time_text(value, self.__tz) if isinstance(value, str) else None
        return text if text is not None else super().displayText(value, locale)


class BookmarkDelegate(RowBandDelegate):
    """A mark in the middle of a bookmarked record's cell, in the row's own text color, and nothing in any other (#785).

    :param parent: optional Qt parent.
    """

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.__icons: Final = SvgIconCache()

    @override
    def paint(
        self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        painter.save()
        try:
            color = self.paint_band(painter, opt, index)
            if index.data():
                box = QRect(0, 0, BOOKMARK_ICON_SIZE, BOOKMARK_ICON_SIZE)
                box.moveCenter(opt.rect.center())
                self.__icons.icon(BOOKMARK_ICON, color).paint(painter, box)
        finally:
            painter.restore()

    @override
    def sizeHint(  # noqa: N802  (Qt API name)
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        height = super().sizeHint(option, index).height()
        return QSize(BOOKMARK_ICON_SIZE + 2 * TEXT_PADDING, max(height, BOOKMARK_ICON_SIZE))


COLUMN_DELEGATES: Final = {
    CatalogColumn.SIZE: SizeDelegate,
    CatalogColumn.ADVERTISED_SIZE: SizeDelegate,
    CatalogColumn.ADVERTISED_DURATION: DurationDelegate,
    CatalogColumn.ORIGINAL_DURATION: DurationDelegate,
    CatalogColumn.CURRENT_DURATION: DurationDelegate,
    CatalogColumn.RELEASED: LocalTimeDelegate,
    CatalogColumn.UPDATED: LocalTimeDelegate,
    CatalogColumn.SOURCE_UPDATED: LocalTimeDelegate,
    CatalogColumn.ACQUIRED: LocalTimeDelegate,
    CatalogColumn.BOOKMARK: BookmarkDelegate,
}
"""The columns whose values a delegate words or draws; every other column reads as its value."""
