"""Drawing over the areas of an image that are redacted ([[reference-images#modes]], #325, #814), the same in the
Content Images grid, the lightbox and its thumbnail row.

The effect is drawn on a copy as the image is shown. Neither the image's file nor the thumbnails kept in memory have it,
so another choice of what is redacted is a repaint.
"""

import math
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from PySide6.QtCore import QPointF, QRect, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPixmap, QPolygonF
from rehuco_core import RedactedArea


class RedactionEffect(StrEnum):
    """What is drawn over an area. The values are the setting's: never renamed."""

    BLUR = "blur"
    MOSAIC = "mosaic"
    SOLID = "solid"


type Region = tuple[float, float, float, float]
"""A region's left, top, right and bottom edges, as fractions of the image's width and height."""


@dataclass(frozen=True, slots=True)
class Redaction:
    """What is to be drawn over one image.

    :param areas: where; at least one. The outlines of one are filled together, by the non-zero winding rule.
    :param effect: what.
    """

    areas: tuple[RedactedArea, ...]
    effect: RedactionEffect


SOLID_COLOR: Final = "#303030"
"""What an area is filled with."""

CELLS: Final = {RedactionEffect.BLUR: 6, RedactionEffect.MOSAIC: 8}
"""How many colors are left along the longer side of the box around an area. Counted by that box and not in pixels, so
as much is hidden in a thumbnail as in the original."""

EDGE_NUDGE: Final = 0.49
"""How far, in pixels, an area's clip is shifted each way. Qt clips a pixel in by its center, which would leave one that
is covered only in part bare; drawn through all the shifts, one covered by a hundredth or more is hidden."""

FARTHEST: Final = 1e6
"""How many times the image's size a point of an outline may be from it. A record may hold any number, and Qt draws
nothing of a clip whose points are some 1e15 sizes away; one brought in from further moves no edge by a pixel."""


def redacted[Picture: (QPixmap, QImage)](picture: Picture, redaction: Redaction | None) -> Picture:
    """An image with its areas drawn over.

    :param picture: the image, left as it is: a pixmap to be shown, or, off the GUI thread, where a pixmap is not to be
        used, an image of a format `QPainter` draws on.
    :param redaction: what to draw; ``None`` for nothing.
    :returns: a copy with the effect, or ``picture`` itself when there is nothing to draw.
    """
    if redaction is None or picture.isNull():
        return picture
    size = picture.size()
    boxed = [(region_area(outlines_box(area), size), area) for area in redaction.areas]
    # all made before any is drawn, so that areas that overlap each show the image and not one another
    patches = [
        (box, area_path(area, size), make_patch(picture, box, redaction.effect))
        for box, area in boxed
        if not box.isEmpty()
    ]
    result = picture.copy()
    # the areas are in the image's own pixels, whatever screen it was decoded for
    result.setDevicePixelRatio(1.0)
    painter = QPainter(result)
    # replaced and not blended: a patch that is partly transparent would let the region show through
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
    shifts = (-EDGE_NUDGE, 0.0, EDGE_NUDGE)
    for box, path, patch in patches:
        for shift in (QPointF(dx, dy) for dx in shifts for dy in shifts):
            painter.setClipPath(path.translated(shift))
            if isinstance(patch, QImage):
                painter.drawImage(box, patch)
            else:
                painter.drawPixmap(box, patch)
    painter.end()
    result.setDevicePixelRatio(picture.devicePixelRatio())
    return result


def outlines_box(area: RedactedArea) -> Region:
    """The box around an area's outlines.

    :param area: the area; with at least one outline.
    :returns: its edges, as fractions of the image.
    """
    across = [x for outline in area for x, _ in outline]
    down = [y for outline in area for _, y in outline]
    return min(across), min(down), max(across), max(down)


def area_path(area: RedactedArea, size: QSize) -> QPainterPath:
    """An area's outlines as a path over an image.

    :param area: the area.
    :param size: the image's size, in its own pixels.
    :returns: the path, filled by the non-zero winding rule.
    """
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.WindingFill)
    for outline in area:
        points = [
            QPointF(max(-FARTHEST, min(FARTHEST, x)) * size.width(), max(-FARTHEST, min(FARTHEST, y)) * size.height())
            for x, y in outline
        ]
        path.addPolygon(QPolygonF(points))
        path.closeSubpath()
    return path


def region_area(region: Region, size: QSize) -> QRect:
    """The pixels a region touches.

    :param region: the region.
    :param size: the image's size, in its own pixels.
    :returns: them, those covered in part included.
    """
    # cut to the image first: an outline may reach any distance past it, and a `QRect` holds 32 bits
    left, top, right, bottom = (max(0.0, min(1.0, edge)) for edge in region)
    x, y = math.floor(left * size.width()), math.floor(top * size.height())
    return QRect(x, y, math.ceil(right * size.width()) - x, math.ceil(bottom * size.height()) - y)


def make_patch[Picture: (QPixmap, QImage)](picture: Picture, area: QRect, effect: RedactionEffect) -> Picture:
    """What is drawn over one area.

    :param picture: the image.
    :param area: the area, in the image's own pixels.
    :param effect: the effect.
    :returns: the patch, of the area's size and the image's kind.
    """
    patch = picture.copy(area)
    patch.setDevicePixelRatio(1.0)
    if effect is RedactionEffect.SOLID:
        patch.fill(QColor(SOLID_COLOR))
        return patch
    longer = max(area.width(), area.height())
    cells = min(CELLS[effect], longer)
    coarse = QSize(max(1, round(area.width() * cells / longer)), max(1, round(area.height() * cells / longer)))
    smooth = Qt.TransformationMode.SmoothTransformation
    spread = smooth if effect is RedactionEffect.BLUR else Qt.TransformationMode.FastTransformation
    keep = Qt.AspectRatioMode.IgnoreAspectRatio
    return patch.scaled(coarse, keep, smooth).scaled(area.size(), keep, spread)
