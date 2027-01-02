"""Tests for the markers on a thumbnail for what the detector found (#813): which an image gets, and how they are
painted."""

from typing import Final

from PySide6.QtCore import QRect
from PySide6.QtGui import QImage, QPainter
from pytest import mark
from rehuco_agent.fields.widgets.detection_markers import (
    MARKER_GAP,
    MARKER_INSET,
    MARKER_SIZE,
    DetectionMarker,
    detection_markers,
    paint_detection_markers,
)
from rehuco_core import BlurBox, BlurClass, ImageMarks, RedactionLayer, RedactionLayers, RedactionMode

pytestmark = mark.usefixtures("qapp")

PAPER: Final = "#ffffff"

RED: Final = DetectionMarker.RED
YELLOW: Final = DetectionMarker.YELLOW


def box(blur_class: BlurClass, probability: float = 0.9) -> BlurBox:
    """A region of one class.

    :param blur_class: what it shows.
    :param probability: how sure the detector is.
    :returns: it.
    """
    return BlurBox(blur_class, probability, 0.25, 0.25, 0.75, 0.75)


@mark.parametrize(
    ("boxes", "markers"),
    [
        (None, ()),
        ((), (DetectionMarker.GRAY,)),
        ((box(BlurClass.MALE_GENITALS),), (RED,)),
        ((box(BlurClass.FEMALE_GENITALS),), (RED,)),
        ((box(BlurClass.FEMALE_NIPPLES),), (YELLOW,)),
        ((box(BlurClass.FEMALE_NIPPLES), box(BlurClass.MALE_GENITALS), box(BlurClass.FEMALE_GENITALS)), (RED, YELLOW)),
        ((box(BlurClass.FEMALE_GENITALS, probability=0.1),), (RED,)),
    ],
)
def test_an_image_gets_a_marker_for_each_kind_found(
    boxes: tuple[BlurBox, ...] | None, markers: tuple[DetectionMarker, ...]
) -> None:
    """Every stored region counts, however unsure; nothing found is not the same as not looked at.

    **Test steps:**

    * ask for the markers of regions of each kind, of none, and of an image nobody has looked at
    * verify them, from the top
    """
    assert detection_markers(boxes, ImageMarks()) == markers


@mark.parametrize("boxes", [None, (box(BlurClass.MALE_GENITALS), box(BlurClass.FEMALE_NIPPLES))])
@mark.parametrize(
    ("ticked", "markers"),
    [
        ((), (DetectionMarker.GRAY,)),
        ((BlurClass.FEMALE_NIPPLES,), (YELLOW,)),
        ((BlurClass.FEMALE_GENITALS,), (RED,)),
        ((BlurClass.MALE_GENITALS,), (RED,)),
        ((BlurClass.FEMALE_GENITALS, BlurClass.MALE_GENITALS), (RED,)),
        ((BlurClass.FEMALE_NIPPLES, BlurClass.FEMALE_GENITALS), (RED, YELLOW)),
        ((BlurClass.FEMALE_NIPPLES, BlurClass.MALE_GENITALS), (RED, YELLOW)),
        (tuple(BlurClass), (RED, YELLOW)),
    ],
)
def test_a_manual_image_gets_the_markers_of_its_ticked_layers(
    boxes: tuple[BlurBox, ...] | None, ticked: tuple[BlurClass, ...], markers: tuple[DetectionMarker, ...]
) -> None:
    """The stored finds play no part (#814).

    **Test steps:**

    * tick some layers of a *Manual* image, with finds of other kinds stored or none looked for
    * verify the markers follow the ticks
    """
    layers = RedactionLayers()
    for one in ticked:
        layers = layers.with_layer(one, RedactionLayer(True))

    assert detection_markers(boxes, ImageMarks(mode=RedactionMode.MANUAL, layers=layers)) == markers


@mark.parametrize("mode", list(RedactionMode))
@mark.parametrize("boxes", [None, (box(BlurClass.MALE_GENITALS),)])
def test_a_skipped_image_gets_the_gray_marker(boxes: tuple[BlurBox, ...] | None, mode: RedactionMode) -> None:
    """Whatever was found or drawn (#814).

    **Test steps:**

    * ask for the markers of a skipped image in each mode
    * verify the gray one alone
    """
    assert detection_markers(boxes, ImageMarks(skip=True, mode=mode)) == (DetectionMarker.GRAY,)


def test_the_markers_are_painted_one_under_the_other_at_the_top_left() -> None:
    """Each in its color, over the image's own corner and nowhere else.

    **Test steps:**

    * paint two markers over an image placed inside a white picture
    * verify the middle of each marker, and that the rest of the picture is white
    """
    picture = QImage(100, 100, QImage.Format.Format_ARGB32)
    picture.fill(PAPER)
    painter = QPainter(picture)

    paint_detection_markers(painter, QRect(20, 30, 60, 60), (RED, YELLOW))

    painter.end()
    across = 20 + MARKER_INSET + MARKER_SIZE // 2
    first = 30 + MARKER_INSET + MARKER_SIZE // 2
    colors = [picture.pixelColor(across, first + position * (MARKER_SIZE + MARKER_GAP)).name() for position in (0, 1)]
    assert colors == [RED.value, YELLOW.value]
    assert picture.pixelColor(50, 60).name() == PAPER
    assert picture.pixelColor(10, 10).name() == PAPER


def test_painting_no_markers_leaves_the_picture_as_it_is() -> None:
    """An image nobody has looked at has no marker.

    **Test steps:**

    * paint no markers over a white picture, and verify it is as it was
    """
    picture = QImage(40, 40, QImage.Format.Format_ARGB32)
    picture.fill(PAPER)
    before = picture.copy()
    painter = QPainter(picture)

    paint_detection_markers(painter, picture.rect(), ())

    painter.end()
    assert picture == before


def first_run(colors: list[str]) -> list[str]:
    """The first stretch of a line of pixels that is not white.

    :param colors: the line's colors.
    :returns: the stretch's.
    """
    start = next(at for at, color in enumerate(colors) if color != PAPER)
    end = next(at for at in range(start, len(colors)) if colors[at] == PAPER)
    return colors[start:end]


@mark.parametrize(("ratio", "side", "border"), [(1.0, 8, 1), (1.25, 10, 1), (1.5, 12, 2), (2.0, 16, 2)])
def test_a_square_has_sides_of_one_width_on_a_scaled_screen(ratio: float, side: int, border: int) -> None:
    """Its edges are on the screen's own pixels, whatever the scale and wherever the image is.

    **Test steps:**

    * paint a marker on a picture of a screen's scale, over an image at an odd place
    * verify a line across it and one down it each cross the same outline on both sides of the fill
    """
    picture = QImage(200, 200, QImage.Format.Format_ARGB32)
    picture.setDevicePixelRatio(ratio)
    picture.fill(PAPER)
    painter = QPainter(picture)

    paint_detection_markers(painter, QRect(21, 31, 60, 60), (RED,))

    painter.end()
    across = round((21 + MARKER_INSET) * ratio) + side // 2
    down = round((31 + MARKER_INSET) * ratio) + side // 2
    row = first_run([picture.pixelColor(x, down).name() for x in range(picture.width())])
    column = first_run([picture.pixelColor(across, y).name() for y in range(picture.height())])
    outline = row[0]
    assert outline not in (PAPER, RED.value)
    assert row == column == [outline] * border + [RED.value] * (side - 2 * border) + [outline] * border
