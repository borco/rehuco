"""Draws a log row's level cell -- tinted by band, annotated with the record's serial, and marked when pinned."""

from collections.abc import Mapping
from typing import Final, override

from PySide6.QtCore import QModelIndex, QObject, QPersistentModelIndex, QPoint, QRect, QSize, Qt
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QStyle, QStyledItemDelegate, QStyleOptionViewItem

from ..theming import Glyph
from .log_entry import LogEntry
from .log_level_band import LogLevelBand
from .log_metrics import SERIAL_HPADDING, SERIAL_POINT_SIZE_REDUCTION, SERIAL_VPADDING, TEXT_HPADDING, TEXT_VPADDING
from .log_model import LogModel

type ModelIndex = QModelIndex | QPersistentModelIndex
"""What Qt hands a delegate method; the persistent form arrives from a view holding onto an index."""

BAND_TINT_ALPHA: Final = 48
"""How opaque a band's tint is drawn over the row, out of 255.

The tint is what makes a warning findable by eye, and it has to do that in **both** themes off one set
of colors. A low alpha over whatever the palette already painted is what buys that: the hue comes
from the caller, the lightness from the theme, so the same coral reads as a pale wash on white and a
dim glow on near-black. An opaque fill cannot -- it would have to be two color tables, one per
theme, kept in step by hand, and a caller passing one brand color would get white-on-white or
black-on-black in whichever theme it was not chosen for."""

PIN_FALLBACK_GLYPH: Final = Glyph("*")
"""The pin mark drawn when the host handed over no glyph of its own (:attr:`LogLevelDelegate.pin_glyph`): a character
every font has, since this package ships no icon font -- a host with one passes its own mark."""

PIN_GAP: Final = 4
"""How far after the level name the pin mark is drawn, in pixels."""

LEVEL_COLUMN_WIDTH_HINT: Final = 100
"""Width this delegate asks for the level column, in pixels -- wide enough for the longest level name
plus its serial annotation. A hint, not a fixed width: the view is free to resize the section, and the
message column is the one that should take the space."""


class LogLevelDelegate(QStyledItemDelegate):
    """Paints the level name, tinted by the record's :class:`~.log_level_band.LogLevelBand`, with the
    record's serial in the corner.

    **Bands, not named levels.** The band is resolved through
    :meth:`~.log_level_band.LogLevelBand.of`, so a record logged at 15, at 5, or past ``CRITICAL``
    still gets painted -- where a ladder over ``DEBUG``/``INFO``/``WARNING``/``ERROR`` would leave it
    with whatever the last ``elif`` happened to be, or nothing.

    **The colors come from the caller.** This package ships no palette: an application passes the
    colors its own design already uses, and they are applied as a tint (:data:`BAND_TINT_ALPHA`) so
    one set works in either theme. A band left out of ``band_colors`` is drawn plain, which is the
    natural treatment for debugs -- there is nothing to draw attention to.

    **The corner number is the serial, not the row.** :attr:`~.log_entry.LogEntry.serial` counts from
    the first record of the run and is never reused, so it stays the same number as the ring buffer
    drops entries underneath it. A row index would renumber every record above a discarded one, so the
    same record would read as a different number depending on when it was looked at, and two surfaces
    showing it would disagree.

    **A pinned row is marked** (:attr:`~.log_model.LogModel.Roles.PINNED`) just after its level name, at the
    text's own height, with :attr:`pin_glyph`: a record kept by a notice on screen, so a Clear that leaves it is not
    read as a defect.

    A row whose :attr:`~.log_model.LogModel.Roles.ENTRY` is not a :class:`~.log_entry.LogEntry` is
    handed to the base delegate untouched -- the same deference
    :meth:`~.log_filter_model.LogFilterModel.filterAcceptsRow` shows, so neither breaks when this is
    put over a model that is not a log.

    :param parent: optional Qt parent.
    :param band_colors: the tint per band; bands absent from it are drawn plain.
    """

    def __init__(
        self, parent: QObject | None = None, *, band_colors: Mapping[LogLevelBand, QColor] | None = None
    ) -> None:
        super().__init__(parent)
        self.__band_colors: dict[LogLevelBand, QColor] = dict(band_colors or {})
        self.__pin_glyph: Glyph | None = None

    @property
    def pin_glyph(self) -> Glyph | None:
        """The glyph a pinned row is marked with (:attr:`~.log_model.LogModel.Roles.PINNED`), drawn as text in the
        row's own pen -- so it takes the selected row's highlighted-text color as the level name does; ``None`` draws
        :data:`PIN_FALLBACK_GLYPH`, so a host that hands over none still shows which rows are pinned."""
        return self.__pin_glyph

    @pin_glyph.setter
    def pin_glyph(self, glyph: Glyph | None) -> None:
        """Replace the pin mark. A host must repaint its view; this class has none to repaint.

        :param glyph: the new mark, or ``None`` for the fallback.
        """
        self.__pin_glyph = glyph

    @property
    def band_colors(self) -> dict[LogLevelBand, QColor]:
        """The tint per band, as passed in -- without this class's own alpha; see :meth:`tint_for`.

        A copy, so a caller cannot mutate what this delegate paints from without going through the
        setter, which is what a view watches to know it must repaint.
        """
        return dict(self.__band_colors)

    @band_colors.setter
    def band_colors(self, band_colors: Mapping[LogLevelBand, QColor]) -> None:
        """Replace the tints. A host must repaint its view; this class has none to repaint.

        :param band_colors: the new tint per band; bands absent from it are drawn plain.
        """
        self.__band_colors = dict(band_colors)

    def tint_for(self, band: LogLevelBand) -> QColor | None:
        """The color this delegate fills ``band``'s rows with, alpha already applied.

        Public because it is what a test asserts against and what a legend beside the view would draw
        from: the alpha is this class's decision, so asking it beats re-deriving the same product from
        the map that was passed in.

        :param band: the band to look up.
        :returns: the tint, or ``None`` when ``band`` is drawn plain.
        """
        color = self.__band_colors.get(band)
        if color is None:
            return None
        tint = QColor(color)
        tint.setAlpha(BAND_TINT_ALPHA)
        return tint

    @override
    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: ModelIndex) -> None:
        entry = index.data(LogModel.Roles.ENTRY)
        if not isinstance(entry, LogEntry):
            super().paint(painter, option, index)
            return

        painter.save()
        try:
            self.__paint_background(painter, option, entry)
            self.__paint_serial(painter, option, entry)
            text_rect = option.rect.adjusted(TEXT_HPADDING, TEXT_VPADDING, -TEXT_HPADDING, -TEXT_VPADDING)
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter, entry.record.levelname)
            if index.data(LogModel.Roles.PINNED):
                self.__paint_pin(painter, text_rect, entry.record.levelname)
        finally:
            painter.restore()

    def __paint_background(self, painter: QPainter, option: QStyleOptionViewItem, entry: LogEntry) -> None:
        """Fill the cell: the selection color when selected, then the band's tint over it.

        The tint goes on **after** the highlight rather than instead of it, and inset by a pixel, so a
        selected row still reads as selected while keeping the band it belongs to -- a row that lost
        its color on selection would be exactly the row a reader had just picked out by that color.

        :param painter: the painter to draw with.
        :param option: the item's rect, palette and state.
        :param entry: the row's entry.
        """
        selected = QStyle.StateFlag.State_Selected in option.state
        if selected:
            painter.fillRect(option.rect, option.palette.highlight())
        tint = self.tint_for(LogLevelBand.of(entry.record.levelno))
        if tint is not None:
            painter.fillRect(option.rect.adjusted(1, 1, -1, -1) if selected else option.rect, tint)
        if selected:
            pen = painter.pen()
            pen.setBrush(option.palette.highlightedText())
            painter.setPen(pen)

    @staticmethod
    def __paint_serial(painter: QPainter, option: QStyleOptionViewItem, entry: LogEntry) -> None:
        """Draw the record's serial, small, in the cell's top-right corner.

        Saves and restores around the smaller font rather than keeping one built at construction: the
        font to reduce is whichever one the view is painting with now, which a theme or a settings
        change can replace after this delegate exists.

        :param painter: the painter to draw with.
        :param option: the item's rect.
        :param entry: the row's entry.
        """
        painter.save()
        try:
            font = painter.font()
            font.setPointSize(max(1, font.pointSize() - SERIAL_POINT_SIZE_REDUCTION))
            painter.setFont(font)
            painter.drawText(
                option.rect.adjusted(0, SERIAL_VPADDING, -SERIAL_HPADDING, 0),
                Qt.AlignmentFlag.AlignRight,
                str(entry.serial),
            )
        finally:
            painter.restore()

    def __paint_pin(self, painter: QPainter, text_rect: QRect, level_name: str) -> None:
        """Draw the pin mark just after the level name, as tall as its text and centered on it, in the pen the name
        was drawn with -- the selected row's highlighted-text color included.

        Saved and restored around the glyph's own font, so nothing this cell paints after it is drawn in that font.

        :param painter: the painter the level name was drawn with.
        :param text_rect: the rect the level name was drawn in.
        :param level_name: the level name drawn.
        """
        metrics = painter.fontMetrics()
        size = metrics.height()
        rect = QRect(text_rect.left() + metrics.horizontalAdvance(level_name) + PIN_GAP, 0, size, size)
        rect.moveCenter(QPoint(rect.center().x(), text_rect.center().y()))
        glyph = self.__pin_glyph or PIN_FALLBACK_GLYPH
        painter.save()
        try:
            if glyph.family:
                font = QFont(glyph.family)
                font.setPixelSize(metrics.ascent())
                painter.setFont(font)
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, glyph.codepoint)
        finally:
            painter.restore()

    @override
    def sizeHint(self, option: QStyleOptionViewItem, index: ModelIndex) -> QSize:  # noqa: N802  (Qt API name)
        del option, index  # a fixed width hint: the level names are short and of a known set
        return QSize(LEVEL_COLUMN_WIDTH_HINT, 0)
