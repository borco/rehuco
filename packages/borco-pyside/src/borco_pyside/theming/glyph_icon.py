"""Render a single icon-font glyph fresh at whatever exact size Qt requests.

Unlike rasterizing once at a fixed size, this keeps the glyph as a real, infinitely-scalable icon --
exactly as crisp at any requested size as an SVG-backed ``QIcon``, since nothing is ever cached at a
fixed resolution (mirrors :mod:`~borco_pyside.theming.svg_recolor`'s approach for the same reason: a
single baked pixmap renders blurry once Qt requests it at any other size, e.g. a HiDPI screen's
actual device pixel size).
"""

from typing import Final, NamedTuple, override

from PySide6.QtCore import QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QIconEngine, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import QApplication

from .utils import engine_icon, painted_pixmap


class Glyph(NamedTuple):
    """A single glyph codepoint paired with the font family it resolves in -- kept together so
    a codepoint is never passed around without knowing which font it needs, or vice versa.

    :param codepoint: the glyph character.
    :param family: the font family ``codepoint`` resolves in; must already be loaded application-wide.
        Empty keeps the inherited UI font, right for a plain Unicode symbol that needs no icon font at
        all (:func:`glyph_icon` then renders it in Qt's default font).
    """

    codepoint: str
    family: str = ""


def glyph_icon(glyph: str, family: str, color: QColor | QPalette.ColorRole) -> QIcon:
    """Build a scalable ``QIcon`` that renders ``glyph`` in ``color``, at any size, on demand.

    :param glyph: the character to draw (typically one codepoint from an icon font).
    :param family: the font family ``glyph`` resolves in; must already be loaded
        (``QFontDatabase.addApplicationFont``) or the glyph renders as tofu.
    :param color: the color to draw the glyph with, or a ``QPalette.ColorRole`` to read from the live
        palette as it paints -- see :class:`GlyphIconEngine`.
    :returns: a scalable ``QIcon`` backed by a :class:`GlyphIconEngine`.
    """
    return engine_icon(GlyphIconEngine(glyph, family, color))


class GlyphIconEngine(QIconEngine):
    """Renders one font glyph fresh at whatever exact size/mode/state Qt requests.

    A single glyph/family/color, unlike
    :class:`~borco_pyside.theming.themed_icons.PaletteSvgIconEngine`'s mode/state corners -- none of
    this toolkit's glyph icons (a line edit's clear/calendar trailing actions) are checkable, so there
    is no On/Off or enabled/disabled variant to carry.

    Given a ``QPalette.ColorRole`` rather than a ``QColor``, the color is read from
    ``QApplication.palette()`` at the moment it paints, so the glyph follows a theme change with
    nothing to rebuild and nothing to subscribe to -- see
    :mod:`~borco_pyside.theming.themed_icons` for why that matters. A plain ``QColor`` stays fixed,
    which is what a deliberately-colored glyph (e.g. one drawn over an image lightbox's dark overlay,
    where the app palette is irrelevant) wants.

    :param glyph: the character to draw.
    :param family: the font family ``glyph`` resolves in.
    :param color: the color to draw the glyph with, or the palette role to read at paint time.
    """

    FILL_FACTOR: Final = 0.7
    """Fraction of the requested rect the glyph's font size fills. An SVG icon's own source already
    bakes in margin around its drawn shape (its viewBox is deliberately larger than the artwork), so
    :class:`~borco_pyside.theming.themed_icons.PaletteSvgIconEngine` can render edge-to-edge; a font
    glyph has no such built-in canvas margin, so filling the *whole* rect at ``1.0`` reads as
    cramped -- confirmed empirically against the actual `QLineEdit` trailing-action size."""

    def __init__(self, glyph: str, family: str, color: QColor | QPalette.ColorRole) -> None:
        super().__init__()
        self.__glyph: Final = glyph
        self.__family: Final = family
        self.__color: Final = color

    def __pen_color(self) -> QColor:
        if isinstance(self.__color, QColor):
            return self.__color
        return QApplication.palette().color(self.__color)

    @override
    def paint(self, painter: QPainter, rect: QRect, mode: QIcon.Mode, state: QIcon.State) -> None:
        del mode, state  # no mode/state variants -- see class docstring
        font = QFont(self.__family)
        font.setPixelSize(round(min(rect.width(), rect.height()) * self.FILL_FACTOR))
        painter.setFont(font)
        painter.setPen(self.__pen_color())
        painter.drawText(QRectF(rect), Qt.AlignmentFlag.AlignCenter, self.__glyph)

    @override
    def pixmap(self, size: QSize, mode: QIcon.Mode, state: QIcon.State) -> QPixmap:
        return painted_pixmap(self, size, mode, state)

    @override
    def clone(self) -> QIconEngine:
        return GlyphIconEngine(self.__glyph, self.__family, self.__color)
