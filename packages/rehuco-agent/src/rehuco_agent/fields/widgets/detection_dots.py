"""The dots on a thumbnail for what the detector found in its image ([[reference-images#modes]], #813), painted the same
by the Content Images grid and the lightbox's thumbnail row.

They say what was **found**, not what is drawn over: every region kept counts, a covered one, one under its threshold
and one of a part that is not redacted too.
"""

from collections.abc import Iterable
from enum import StrEnum
from typing import Final

from PySide6.QtCore import QPointF, QRect, QRectF
from PySide6.QtGui import QColor, QPainter
from rehuco_core import BlurBox, BlurClass


class DetectionDot(StrEnum):
    """One dot; its value is the color it is painted."""

    RED = "#e53935"
    """A region of genitals."""

    YELLOW = "#fdd835"
    """A region of female nipples."""

    GRAY = "#9e9e9e"
    """Looked at, and nothing found."""


DOT_SIZE: Final = 8
"""A dot's diameter, in pixels."""

DOT_INSET: Final = 4
"""How far the first dot is from the image's left and top edges: clear of the current image's ring."""

DOT_GAP: Final = 3
"""The room between two dots, one under the other."""

OUTLINE: Final = QColor(0, 0, 0, 170)
"""What a dot is ringed with, so it reads on a picture of its own color."""


def detection_dots(boxes: Iterable[BlurBox] | None) -> tuple[DetectionDot, ...]:
    """The dots of one image.

    :param boxes: the regions found in it, or ``None`` when nobody has looked.
    :returns: them, from the top; none for an image nobody has looked at.
    """
    if boxes is None:
        return ()
    found = {box.blur_class for box in boxes}
    if not found:
        return (DetectionDot.GRAY,)
    dots: list[DetectionDot] = []
    if found & {BlurClass.MALE_GENITALS, BlurClass.FEMALE_GENITALS}:
        dots.append(DetectionDot.RED)
    if BlurClass.FEMALE_NIPPLES in found:
        dots.append(DetectionDot.YELLOW)
    return tuple(dots)


def paint_detection_dots(painter: QPainter, image: QRect, dots: tuple[DetectionDot, ...]) -> None:
    """Paint an image's dots over its top left corner, one under the other.

    :param painter: the painter; left as it was.
    :param image: where the image is drawn.
    :param dots: the dots, from the top.
    """
    if not dots:
        return
    # laid out in the screen's own pixels and handed back in the painter's: on a screen scaled by 125% or 150% a
    # square whose edges fall between pixels gets sides of unequal width
    to_device = painter.deviceTransform()
    to_painter, _ = to_device.inverted()
    scale = to_device.m11()
    corner = to_device.map(QPointF(image.left() + DOT_INSET, image.top() + DOT_INSET))
    left, first = round(corner.x()), round(corner.y())
    side, step = round(DOT_SIZE * scale), round((DOT_SIZE + DOT_GAP) * scale)
    border = max(1, round(scale))
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    for position, dot in enumerate(dots):
        square = QRectF(left, first + position * step, side, side)
        painter.fillRect(to_painter.mapRect(square), OUTLINE)
        square.adjust(border, border, -border, -border)
        painter.fillRect(to_painter.mapRect(square), QColor(dot.value))
    painter.restore()
