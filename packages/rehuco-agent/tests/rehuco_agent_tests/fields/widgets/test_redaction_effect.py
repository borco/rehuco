"""Tests for what is drawn over the areas of an image that are redacted (#325, #814)."""

from typing import Final

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPixmap
from pytest import mark, param
from rehuco_agent.fields.widgets.redaction_effect import (
    SOLID_COLOR,
    Redaction,
    RedactionEffect,
    Region,
    redacted,
    region_area,
)
from rehuco_core import Outline, RedactedArea

pytestmark = mark.usefixtures("qapp")

WIDTH: Final = 100
HEIGHT: Final = 60
REGION: Final[Region] = (0.2, 0.25, 0.6, 0.75)
AREA: Final = QRect(20, 15, 40, 30)
"""The pixels of the region."""


def outline(region: Region, *, hole: bool = False) -> Outline:
    """A region's four corners as an outline.

    :param region: the region.
    :param hole: run them counterclockwise, which a hole does.
    :returns: the outline.
    """
    left, top, right, bottom = region
    corners = ((left, top), (right, top), (right, bottom), (left, bottom))
    return corners[::-1] if hole else corners


def boxed(*regions: Region) -> tuple[RedactedArea, ...]:
    """An area of one outline for each region, as a detector's finds are drawn.

    :param regions: the regions.
    :returns: the areas.
    """
    return tuple((outline(region),) for region in regions)


def pixels(area: QRect) -> set[tuple[int, int]]:
    """The places of a rectangle's pixels.

    :param area: the rectangle.
    :returns: them.
    """
    return {(x, y) for x in range(area.left(), area.right() + 1) for y in range(area.top(), area.bottom() + 1)}


def checkered() -> QImage:
    """An image whose every pixel differs from its neighbors.

    :returns: it.
    """
    image = QImage(WIDTH, HEIGHT, QImage.Format.Format_RGB32)
    for y in range(HEIGHT):
        for x in range(WIDTH):
            image.setPixelColor(x, y, QColor(Qt.GlobalColor.white if (x + y) % 2 else Qt.GlobalColor.black))
    return image


def changed(before: QImage, after: QImage) -> set[tuple[int, int]]:
    """Which pixels differ.

    :param before: an image.
    :param after: another of its size.
    :returns: their places.
    """
    return {
        (x, y)
        for y in range(before.height())
        for x in range(before.width())
        if before.pixelColor(x, y) != after.pixelColor(x, y)
    }


@mark.parametrize("effect", list(RedactionEffect))
def test_an_effect_hides_the_region_and_nothing_else(effect: RedactionEffect) -> None:
    """Every effect changes every pixel of the region, none outside it, and leaves the image given alone.

    **Test steps:**

    * draw each effect over a region of an image whose pixels all differ from their neighbors
    * verify which pixels changed, and that the image given did not
    """
    image = checkered()
    pixmap = QPixmap.fromImage(image)

    result = redacted(pixmap, Redaction(boxed(REGION), effect)).toImage()

    assert changed(image, result) == pixels(AREA)
    assert not changed(image, pixmap.toImage())


def test_the_solid_effect_is_one_color() -> None:
    """The region is filled whole.

    **Test steps:**

    * fill a region
    * verify every pixel of it has the color
    """
    redaction = Redaction(boxed(REGION), RedactionEffect.SOLID)

    result = redacted(QPixmap.fromImage(checkered()), redaction).toImage().copy(AREA)

    colors = {result.pixelColor(x, y).name() for x in range(result.width()) for y in range(result.height())}
    assert colors == {SOLID_COLOR}


def test_nothing_to_draw_gives_the_image_itself() -> None:
    """No copy is made of an image with no region, nor of one that is not there.

    **Test steps:**

    * redact with nothing to draw, and redact a null image
    * verify the same pixmap comes back, and a null one
    """
    pixmap = QPixmap.fromImage(checkered())

    assert redacted(pixmap, None) is pixmap
    assert redacted(QPixmap(), Redaction(boxed(REGION), RedactionEffect.BLUR)).isNull()


def test_a_region_is_in_the_images_own_pixels_on_a_scaled_screen() -> None:
    """A thumbnail decoded for a scaled screen keeps its ratio and has the same pixels hidden.

    **Test steps:**

    * redact an image at a device pixel ratio of 2
    * verify the ratio, and that the pixels changed are those of an image at a ratio of 1
    """
    image = checkered()
    pixmap = QPixmap.fromImage(image)
    pixmap.setDevicePixelRatio(2)
    redaction = Redaction(boxed(REGION), RedactionEffect.MOSAIC)

    result = redacted(pixmap, redaction)

    assert result.devicePixelRatio() == 2
    plain = redacted(QPixmap.fromImage(image), redaction).toImage()
    scaled = result.toImage()
    scaled.setDevicePixelRatio(1)
    assert not changed(plain, scaled)


def test_a_transparent_patch_lets_nothing_show_through() -> None:
    """A region that is transparent in part is replaced, not drawn upon.

    **Test steps:**

    * blur a region that is half opaque red and half transparent
    * verify no pixel of it is still opaque red
    """
    image = QImage(40, 40, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    for y in range(40):
        for x in range(0, 40, 2):
            image.setPixelColor(x, y, QColor(Qt.GlobalColor.red))

    result = redacted(QPixmap.fromImage(image), Redaction(boxed((0, 0, 1, 1)), RedactionEffect.BLUR)).toImage()

    assert all(result.pixelColor(x, y).alpha() < 200 for x in range(40) for y in range(40))


@mark.parametrize(
    ("region", "expected"),
    [
        param((0.2, 0.25, 0.6, 0.75), QRect(20, 15, 40, 30), id="whole pixels"),
        param((0.205, 0.26, 0.595, 0.74), QRect(20, 15, 40, 30), id="rounded outward"),
        param((0.5, 0.5, 0.501, 0.501), QRect(50, 30, 1, 1), id="under a pixel"),
        param((0.9, 0.9, 1.0, 1.0), QRect(90, 54, 10, 6), id="at the edge"),
        param((-0.1, -0.1, 1.1, 1.1), QRect(0, 0, WIDTH, HEIGHT), id="past the edges"),
        param((-1e300, 0.5, 1e300, 1e18), QRect(0, 30, WIDTH, 30), id="further than a rectangle can say"),
        param((1e18, 1e18, 1e300, 1e300), QRect(WIDTH, HEIGHT, 0, 0), id="nowhere near"),
    ],
)
def test_a_region_takes_every_pixel_it_touches(region: Region, expected: QRect) -> None:
    """A pixel covered in part is hidden too.

    **Test steps:**

    * take the pixels of a region
    * verify them
    """
    assert region_area(region, QSize(WIDTH, HEIGHT)) == expected


@mark.parametrize("effect", list(RedactionEffect))
def test_small_regions_are_drawn(effect: RedactionEffect) -> None:
    """A region of a pixel, a thin one and two that overlap are drawn as any other.

    **Test steps:**

    * redact them all in one image
    * verify the image's size, and that the overlapping ones are both hidden
    """
    regions: tuple[Region, ...] = (
        (0.5, 0.5, 0.501, 0.501),
        (0, 0, 1, 0.01),
        (0.1, 0.2, 0.4, 0.6),
        (0.3, 0.4, 0.6, 0.8),
    )
    image = checkered()

    result = redacted(QPixmap.fromImage(image), Redaction(boxed(*regions), effect)).toImage()

    assert result.size() == image.size()
    assert {(12, 14), (35, 30), (58, 46)} <= changed(image, result)


def test_a_hole_in_an_outline_is_left_as_it_is() -> None:
    """An outline running the other way inside an area is cut out of it.

    **Test steps:**

    * fill an area with a hole in its middle
    * verify the ring is filled, and the middle of the hole is not
    """
    image = checkered()
    area = (outline(REGION), outline((0.3, 0.4, 0.5, 0.6), hole=True))

    result = redacted(QPixmap.fromImage(image), Redaction((area,), RedactionEffect.SOLID)).toImage()

    places = changed(image, result)
    assert pixels(QRect(20, 15, 10, 30)) | pixels(QRect(50, 15, 10, 30)) <= places
    assert not places & pixels(QRect(31, 25, 18, 10))
    assert places <= pixels(AREA)


@mark.parametrize("effect", list(RedactionEffect))
def test_separate_outlines_of_one_area_are_each_drawn_and_nothing_between_them(effect: RedactionEffect) -> None:
    """The effect is made for the box around them all, and clipped to each.

    **Test steps:**

    * draw each effect over an area of two outlines apart
    * verify their pixels changed, and none between them
    """
    image = checkered()
    area = (outline((0.1, 0.25, 0.3, 0.75)), outline((0.7, 0.25, 0.9, 0.75)))

    result = redacted(QPixmap.fromImage(image), Redaction((area,), effect)).toImage()

    places = changed(image, result)
    both = pixels(QRect(10, 15, 20, 30)) | pixels(QRect(70, 15, 20, 30))
    assert places <= both
    if effect is RedactionEffect.SOLID:
        assert places == both


def test_an_outline_reaching_past_the_edges_is_drawn_up_to_them() -> None:
    """What is outside the image is not there to hide, and one wholly outside draws nothing.

    **Test steps:**

    * fill a triangle reaching past two edges, and an outline past the image altogether
    * verify pixels of the triangle's inside changed, and the far corner did not
    """
    image = checkered()
    triangle: Outline = ((-0.5, -0.5), (0.8, -0.5), (-0.5, 0.8))
    areas = ((triangle,), (outline((1.5, 1.5, 2, 2)),))

    result = redacted(QPixmap.fromImage(image), Redaction(areas, RedactionEffect.SOLID)).toImage()

    places = changed(image, result)
    assert {(1, 1), (10, 1), (1, 10)} <= places
    assert (99, 59) not in places


def test_an_outline_of_absurd_points_is_drawn_and_not_an_error() -> None:
    """A record may hold any finite number, and the image is painted all the same.

    **Test steps:**

    * fill a triangle whose corners are further off than a rectangle can say
    * verify a pixel inside it changed
    """
    image = checkered()
    triangle: Outline = ((-1e300, -1e300), (1e300, -1e300), (0.5, 1e18))

    result = redacted(QPixmap.fromImage(image), Redaction(((triangle,),), RedactionEffect.SOLID)).toImage()

    assert (50, 30) in changed(image, result)


def test_an_edge_pixel_covered_in_part_is_hidden() -> None:
    """The clip takes every pixel an outline touches, not those whose center it holds.

    **Test steps:**

    * fill a box whose edges fall just inside a pixel
    * verify that pixel changed on each side
    """
    image = checkered()

    result = redacted(QPixmap.fromImage(image), Redaction(boxed((0.208, 0.28, 0.592, 0.72)), RedactionEffect.SOLID))

    assert changed(image, result.toImage()) == pixels(QRect(20, 16, 40, 28))


@mark.parametrize("effect", list(RedactionEffect))
def test_a_picture_off_the_gui_thread_is_drawn_over_the_same(effect: RedactionEffect) -> None:
    """A `QImage` gives the pixels a `QPixmap` does, and is left alone (#817).

    **Test steps:**

    * draw each effect over a region of an image, as both kinds
    * verify no pixel differs between the two, and that the image given did not change
    """
    image = checkered()
    redaction = Redaction(boxed(REGION), effect)

    result = redacted(image, redaction)

    assert not changed(redacted(QPixmap.fromImage(image), redaction).toImage(), result)
    assert not changed(checkered(), image)
