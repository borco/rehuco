"""The dots on a thumbnail for what the detector found in its image ([[reference-images#modes]], #813), painted the same
by the Content Images grid and the lightbox's thumbnail row.

They say what was **found**, not what is drawn over: every region kept counts, a covered one, one under its threshold
and one of a part that is not redacted too.
"""

from collections.abc import Iterable
from enum import StrEnum
from typing import Final

from PySide6.QtCore import QRect, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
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
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(OUTLINE, 1, Qt.PenStyle.SolidLine))
    for position, dot in enumerate(dots):
        top = image.top() + DOT_INSET + position * (DOT_SIZE + DOT_GAP)
        painter.setBrush(QColor(dot.value))
        painter.drawEllipse(QRectF(image.left() + DOT_INSET, top, DOT_SIZE, DOT_SIZE))
    painter.restore()
