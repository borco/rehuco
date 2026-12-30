"""The mark of an image held back while it is tagged and redacted ([[reference-images#analysis-on-read]], #805),
painted the same by the Content Images grid, the lightbox and its thumbnail row."""

from typing import Final

from borco_pyside.theming import glyph_icon
from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPalette

from ...glyphs import ANALYZING_GLYPH

MARK_MAX_SIZE: Final = 48
LIGHTBOX_MARK_SIZE: Final = 96
"""The mark's side at its largest, in pixels: in a cell, and in the lightbox."""


def mark_color_on(backdrop: QColor) -> QColor:
    """The mark's color over a backdrop of the user's choice, whatever the app's theme.

    :param backdrop: it.
    :returns: light over a dark one, dark over a light one.
    """
    color = QColor(Qt.GlobalColor.white if backdrop.lightness() < 128 else Qt.GlobalColor.black)
    color.setAlphaF(0.6)
    return color


def paint_analyzing_mark(
    painter: QPainter, area: QRect, color: QColor | QPalette.ColorRole, max_size: int = MARK_MAX_SIZE
) -> None:
    """Paint the mark centered in an area, half its shorter side and no larger than ``max_size``.

    :param painter: the painter.
    :param area: the cell, or the space the image would take.
    :param color: the mark's color, or the palette role it reads.
    :param max_size: its side at the largest.
    """
    side = min(max_size, min(area.width(), area.height()) // 2)
    target = QRect(0, 0, side, side)
    target.moveCenter(area.center())
    icon = glyph_icon(ANALYZING_GLYPH.codepoint, ANALYZING_GLYPH.family, color)
    painter.drawPixmap(target, icon.pixmap(QSize(side, side), painter.device().devicePixelRatioF()))
