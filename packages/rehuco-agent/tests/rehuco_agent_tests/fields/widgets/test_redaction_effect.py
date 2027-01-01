"""Tests for what is drawn over the regions of an image that are redacted (#325)."""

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

pytestmark = mark.usefixtures("qapp")

WIDTH: Final = 100
HEIGHT: Final = 60
REGION: Final[Region] = (0.2, 0.25, 0.6, 0.75)
AREA: Final = QRect(20, 15, 40, 30)
"""The pixels of the region."""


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

    result = redacted(pixmap, Redaction((REGION,), effect)).toImage()

    places = {(x, y) for x in range(AREA.left(), AREA.right() + 1) for y in range(AREA.top(), AREA.bottom() + 1)}
    assert changed(image, result) == places
    assert not changed(image, pixmap.toImage())


def test_the_solid_effect_is_one_color() -> None:
    """The region is filled whole.

    **Test steps:**

    * fill a region
    * verify every pixel of it has the color
    """
    result = redacted(QPixmap.fromImage(checkered()), Redaction((REGION,), RedactionEffect.SOLID)).toImage().copy(AREA)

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
    assert redacted(QPixmap(), Redaction((REGION,), RedactionEffect.BLUR)).isNull()


def test_a_region_is_in_the_images_own_pixels_on_a_scaled_screen() -> None:
    """A thumbnail decoded for a scaled screen keeps its ratio and has the same pixels hidden.

    **Test steps:**

    * redact an image at a device pixel ratio of 2
    * verify the ratio, and that the pixels changed are those of an image at a ratio of 1
    """
    image = checkered()
    pixmap = QPixmap.fromImage(image)
    pixmap.setDevicePixelRatio(2)
    redaction = Redaction((REGION,), RedactionEffect.MOSAIC)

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

    result = redacted(QPixmap.fromImage(image), Redaction(((0, 0, 1, 1),), RedactionEffect.BLUR)).toImage()

    assert all(result.pixelColor(x, y).alpha() < 200 for x in range(40) for y in range(40))


@mark.parametrize(
    ("region", "expected"),
    [
        param((0.2, 0.25, 0.6, 0.75), QRect(20, 15, 40, 30), id="whole pixels"),
        param((0.205, 0.26, 0.595, 0.74), QRect(20, 15, 40, 30), id="rounded outward"),
        param((0.5, 0.5, 0.501, 0.501), QRect(50, 30, 1, 1), id="under a pixel"),
        param((0.9, 0.9, 1.0, 1.0), QRect(90, 54, 10, 6), id="at the edge"),
        param((-0.1, -0.1, 1.1, 1.1), QRect(0, 0, WIDTH, HEIGHT), id="past the edges"),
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

    result = redacted(QPixmap.fromImage(image), Redaction(regions, effect)).toImage()

    assert result.size() == image.size()
    assert {(12, 14), (35, 30), (58, 46)} <= changed(image, result)


@mark.parametrize("effect", list(RedactionEffect))
def test_a_picture_off_the_gui_thread_is_drawn_over_the_same(effect: RedactionEffect) -> None:
    """A `QImage` gives the pixels a `QPixmap` does, and is left alone (#817).

    **Test steps:**

    * draw each effect over a region of an image, as both kinds
    * verify no pixel differs between the two, and that the image given did not change
    """
    image = checkered()
    redaction = Redaction((REGION,), effect)

    result = redacted(image, redaction)

    assert not changed(redacted(QPixmap.fromImage(image), redaction).toImage(), result)
    assert not changed(checkered(), image)
