"""Drawing over the regions of an image that are redacted ([[reference-images#modes]], #325), the same in the Content
Images grid, the lightbox and its thumbnail row.

The effect is drawn on a copy as the image is shown. Neither the image's file nor the thumbnails kept in memory have it,
so another choice of what is redacted is a repaint.
"""

import math
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap


class RedactionEffect(StrEnum):
    """What is drawn over a region. The values are the setting's: never renamed."""

    BLUR = "blur"
    MOSAIC = "mosaic"
    SOLID = "solid"


type Region = tuple[float, float, float, float]
"""A region's left, top, right and bottom edges, as fractions of the image's width and height."""


@dataclass(frozen=True, slots=True)
class Redaction:
    """What is to be drawn over one image.

    :param regions: where; at least one.
    :param effect: what.
    """

    regions: tuple[Region, ...]
    effect: RedactionEffect


SOLID_COLOR: Final = "#303030"
"""What a region is filled with."""

CELLS: Final = {RedactionEffect.BLUR: 6, RedactionEffect.MOSAIC: 8}
"""How many colors are left along a region's longer side. Counted by the region and not in pixels, so as much is hidden
in a thumbnail as in the original."""


def redacted[Picture: (QPixmap, QImage)](picture: Picture, redaction: Redaction | None) -> Picture:
    """An image with its regions drawn over.

    :param picture: the image, left as it is: a pixmap to be shown, or, off the GUI thread, where a pixmap is not to be
        used, an image of a format `QPainter` draws on.
    :param redaction: what to draw; ``None`` for nothing.
    :returns: a copy with the effect, or ``picture`` itself when there is nothing to draw.
    """
    if redaction is None or picture.isNull():
        return picture
    areas = [area for region in redaction.regions if not (area := region_area(region, picture.size())).isEmpty()]
    # all made before any is drawn, so that regions that overlap each show the image and not one another
    patches = [(area, make_patch(picture, area, redaction.effect)) for area in areas]
    result = picture.copy()
    # the areas are in the image's own pixels, whatever screen it was decoded for
    result.setDevicePixelRatio(1.0)
    painter = QPainter(result)
    # replaced and not blended: a patch that is partly transparent would let the region show through
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
    for area, patch in patches:
        if isinstance(patch, QImage):
            painter.drawImage(area, patch)
        else:
            painter.drawPixmap(area, patch)
    painter.end()
    result.setDevicePixelRatio(picture.devicePixelRatio())
    return result


def region_area(region: Region, size: QSize) -> QRect:
    """The pixels a region touches.

    :param region: the region.
    :param size: the image's size, in its own pixels.
    :returns: them, those covered in part included.
    """
    left, top, right, bottom = region
    x, y = math.floor(left * size.width()), math.floor(top * size.height())
    area = QRect(x, y, math.ceil(right * size.width()) - x, math.ceil(bottom * size.height()) - y)
    return area & QRect(0, 0, size.width(), size.height())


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
