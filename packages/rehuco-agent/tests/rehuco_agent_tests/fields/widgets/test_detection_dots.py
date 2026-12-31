"""Tests for the dots on a thumbnail for what the detector found (#813): which an image gets, and how they are
painted."""

from typing import Final

from PySide6.QtCore import QRect
from PySide6.QtGui import QImage, QPainter
from pytest import mark
from rehuco_agent.fields.widgets.detection_dots import (
    DOT_GAP,
    DOT_INSET,
    DOT_SIZE,
    DetectionDot,
    detection_dots,
    paint_detection_dots,
)
from rehuco_core import BlurBox, BlurClass

pytestmark = mark.usefixtures("qapp")

PAPER: Final = "#ffffff"

RED: Final = DetectionDot.RED
YELLOW: Final = DetectionDot.YELLOW


def box(blur_class: BlurClass, exposed: bool = True, probability: float = 0.9) -> BlurBox:
    """A region of one class.

    :param blur_class: what it shows.
    :param exposed: whether that is bare.
    :param probability: how sure the detector is.
    :returns: it.
    """
    return BlurBox(blur_class, exposed, probability, 0.25, 0.25, 0.75, 0.75)


@mark.parametrize(
    ("boxes", "dots"),
    [
        (None, ()),
        ((), (DetectionDot.GRAY,)),
        ((box(BlurClass.MALE_GENITALS),), (RED,)),
        ((box(BlurClass.FEMALE_GENITALS),), (RED,)),
        ((box(BlurClass.FEMALE_NIPPLES),), (YELLOW,)),
        ((box(BlurClass.FEMALE_NIPPLES), box(BlurClass.MALE_GENITALS), box(BlurClass.FEMALE_GENITALS)), (RED, YELLOW)),
        ((box(BlurClass.FEMALE_GENITALS, exposed=False, probability=0.1),), (RED,)),
    ],
)
def test_an_image_gets_a_dot_for_each_kind_found(
    boxes: tuple[BlurBox, ...] | None, dots: tuple[DetectionDot, ...]
) -> None:
    """Every stored region counts, covered and unsure ones too; nothing found is not the same as not looked at.

    **Test steps:**

    * ask for the dots of regions of each kind, of none, and of an image nobody has looked at
    * verify them, from the top
    """
    assert detection_dots(boxes) == dots


def test_the_dots_are_painted_one_under_the_other_at_the_top_left() -> None:
    """Each in its color, over the image's own corner and nowhere else.

    **Test steps:**

    * paint two dots over an image placed inside a white picture
    * verify the middle of each dot, and that the rest of the picture is white
    """
    picture = QImage(100, 100, QImage.Format.Format_ARGB32)
    picture.fill(PAPER)
    painter = QPainter(picture)

    paint_detection_dots(painter, QRect(20, 30, 60, 60), (RED, YELLOW))

    painter.end()
    across = 20 + DOT_INSET + DOT_SIZE // 2
    first = 30 + DOT_INSET + DOT_SIZE // 2
    colors = [picture.pixelColor(across, first + position * (DOT_SIZE + DOT_GAP)).name() for position in (0, 1)]
    assert colors == [RED.value, YELLOW.value]
    assert picture.pixelColor(50, 60).name() == PAPER
    assert picture.pixelColor(10, 10).name() == PAPER


def test_painting_no_dots_leaves_the_picture_as_it_is() -> None:
    """An image nobody has looked at has no dot.

    **Test steps:**

    * paint no dots over a white picture, and verify it is as it was
    """
    picture = QImage(40, 40, QImage.Format.Format_ARGB32)
    picture.fill(PAPER)
    before = picture.copy()
    painter = QPainter(picture)

    paint_detection_dots(painter, picture.rect(), ())

    painter.end()
    assert picture == before
