"""The markers on a thumbnail for what is in its image ([[reference-images#modes]], #813): small colored squares,
painted the same by the Content Images grid and the lightbox's thumbnail row.

On an *Auto* image they say what was **found**, not what is drawn over: every region kept counts, one under its
threshold and one of a part that is not redacted too. On a *Manual* one they say which of its layers are ticked, and a
skipped one has the gray one (#814).
"""

from collections.abc import Iterable
from enum import StrEnum
from typing import Final

from PySide6.QtCore import QPointF, QRect, QRectF
from PySide6.QtGui import QColor, QPainter
from rehuco_core import BlurBox, BlurClass, ImageMarks, RedactionLayers, RedactionMode


class DetectionMarker(StrEnum):
    """One marker; its value is the color it is painted."""

    RED = "#e53935"
    """A region of genitals."""

    YELLOW = "#fdd835"
    """A region of female nipples."""

    GRAY = "#9e9e9e"
    """Looked at, and nothing found."""


MARKER_SIZE: Final = 8
"""A marker's side, in pixels."""

MARKER_INSET: Final = 8
"""How far the first marker is from the image's left and top edges: clear of the ring of a selected image."""

MARKER_GAP: Final = 3
"""The room between two markers, one under the other."""

OUTLINE: Final = QColor(0, 0, 0, 170)
"""What a marker is outlined with, so it reads on a picture of its own color."""


def detection_markers(boxes: Iterable[BlurBox] | None, marks: ImageMarks) -> tuple[DetectionMarker, ...]:
    """The markers of one image.

    :param boxes: the regions found in it, or ``None`` when nobody has looked.
    :param marks: what was made by hand for it.
    :returns: them, from the top; none for an *Auto* image nobody has looked at.
    """
    if marks.skip:
        return (DetectionMarker.GRAY,)
    if marks.mode is RedactionMode.MANUAL:
        layers = marks.layers or RedactionLayers()
        found = {one for one in BlurClass if layers.layer(one).shown}
    elif boxes is None:
        return ()
    else:
        found = {box.blur_class for box in boxes}
    if not found:
        return (DetectionMarker.GRAY,)
    markers: list[DetectionMarker] = []
    if found & {BlurClass.MALE_GENITALS, BlurClass.FEMALE_GENITALS}:
        markers.append(DetectionMarker.RED)
    if BlurClass.FEMALE_NIPPLES in found:
        markers.append(DetectionMarker.YELLOW)
    return tuple(markers)


def paint_detection_markers(painter: QPainter, image: QRect, markers: tuple[DetectionMarker, ...]) -> None:
    """Paint an image's markers over its top left corner, one under the other.

    :param painter: the painter; left as it was.
    :param image: where the image is drawn.
    :param markers: the markers, from the top.
    """
    if not markers:
        return
    # laid out in the screen's own pixels and handed back in the painter's: on a screen scaled by 125% or 150% a
    # square whose edges fall between pixels gets sides of unequal width
    to_device = painter.deviceTransform()
    to_painter, _ = to_device.inverted()
    scale = to_device.m11()
    corner = to_device.map(QPointF(image.left() + MARKER_INSET, image.top() + MARKER_INSET))
    left, first = round(corner.x()), round(corner.y())
    side, step = round(MARKER_SIZE * scale), round((MARKER_SIZE + MARKER_GAP) * scale)
    border = max(1, round(scale))
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    for position, marker in enumerate(markers):
        square = QRectF(left, first + position * step, side, side)
        painter.fillRect(to_painter.mapRect(square), OUTLINE)
        square.adjust(border, border, -border, -border)
        painter.fillRect(to_painter.mapRect(square), QColor(marker.value))
    painter.restore()
