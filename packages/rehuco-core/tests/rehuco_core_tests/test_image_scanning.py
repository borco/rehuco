"""Tests for what a scan reads out of one image's bytes (#323): its upright size, its hash and its working image."""

import io
from typing import Any, Final

import xxhash
from PIL import Image, ImageCms
from pytest import approx, mark, param
from pytest_mock import MockerFixture
from rehuco_core import ScanKey, WorkingImage, image_scanning
from rehuco_core.image_scanning import decode_error_text, read_image_size, scan_image

from rehuco_core_tests.scan_images_helpers import encoded

KEY: Final[ScanKey] = ("one.jpg", 1, "00000001", 0)


def saved(image: Image.Image, image_format: str = "PNG", **options: object) -> bytes:
    """An image's encoded bytes.

    :param image: the image.
    :param image_format: Pillow's name of the format.
    :param options: what the encoder is told.
    :returns: the bytes.
    """
    buffer = io.BytesIO()
    image.save(buffer, image_format, **options)
    return buffer.getvalue()


def opened(webp: bytes) -> Image.Image:
    """A working image, decoded.

    :param webp: its bytes.
    :returns: the image.
    """
    image = Image.open(io.BytesIO(webp))
    image.load()
    assert image.format == "WEBP"
    return image


@mark.parametrize(
    ("size", "expected"),
    [((3000, 2000), (512, 341)), ((1000, 2000), (256, 512)), ((400, 300), (400, 300)), ((512, 512), (512, 512))],
)
def test_a_working_image_fits_and_is_never_enlarged(size: tuple[int, int], expected: tuple[int, int]) -> None:
    """The long edge is the size asked for, and an image smaller than that keeps its own.

    **Test steps:**

    * scan a landscape, a portrait, a small and an exactly fitting image at 512
    * verify the full size, the working image's size and that its bytes decode to it
    """
    result = scan_image(KEY, encoded(*size), 512)

    assert (result.width, result.height, result.error) == (*size, None)
    working = result.working
    assert working is not None
    assert (working.made_for, working.width, working.height) == (512, *expected)
    assert opened(working.webp).size == expected


def test_the_hash_is_of_the_whole_file() -> None:
    """An image is identified by the XXH3 of its encoded bytes, a broken one too.

    **Test steps:**

    * scan an image and a file that is none
    * verify each hash
    """
    image = encoded(40, 30)

    assert scan_image(KEY, image, 512).xxh3 == xxhash.xxh3_64(image).hexdigest()
    assert scan_image(KEY, b"nothing", 512).xxh3 == xxhash.xxh3_64(b"nothing").hexdigest()


def test_the_pixels_are_handed_over_before_they_are_encoded(mocker: MockerFixture) -> None:
    """Whoever can show an image does not wait for its WebP (#802): the pixels come first, upright and at the working
    image's size; a broken image has none.

    **Test steps:**

    * scan an image stored on its side, noting what is handed over and when the WebP is made
    * verify the pixels came first, and are of the size of the working image
    * scan a file that is no image, and the first half of one that needs no scaling down, and verify nothing is handed
      over
    """
    order: list[object] = []
    cut = encoded(30, 20, "PNG")[:60]
    encode = image_scanning.encoded_working_image

    def noted(pixels: Image.Image, working_size: int) -> WorkingImage:
        order.append("encoded")
        return encode(pixels, working_size)

    mocker.patch.object(image_scanning, "encoded_working_image", side_effect=noted)

    working = scan_image(KEY, encoded(60, 40, orientation=6), 30, lambda pixels: order.append(pixels.size)).working
    for broken in (b"nothing", cut):
        assert scan_image(KEY, broken, 30, lambda _: order.append("pixels of a broken image")).error
    assert read_image_size(io.BytesIO(cut)) == (30, 20)

    assert order == [(20, 30), "encoded"]
    assert working is not None and (working.width, working.height) == (20, 30)


@mark.parametrize(
    ("image_format", "expected"),
    [
        param("JPEG", (30, 40), id="jpeg"),
        param("AVIF", (30, 40), id="avif"),
        param("PNG", (40, 30), id="png"),
        param("WEBP", (40, 30), id="webp"),
    ],
)
def test_an_image_is_turned_as_the_app_shows_it(image_format: str, expected: tuple[int, int]) -> None:
    """A photo taken with the camera turned is measured and copied upright; a PNG's or a WebP's orientation is passed
    over, as the viewer passes it over.

    **Test steps:**

    * scan an image stamped with a quarter turn in each format, and read its size off its header
    * verify both sizes, and the working image's, are the shown one
    """
    data = encoded(40, 30, image_format, orientation=6)

    result = scan_image(KEY, data, 512)

    assert read_image_size(io.BytesIO(data)) == expected
    assert (result.width, result.height) == expected
    assert result.working is not None
    assert opened(result.working.webp).size == expected


def test_a_sixteen_bit_image_keeps_its_brightness() -> None:
    """A 16-bit gray image is brought to eight bits by scale, not clipped to white.

    **Test steps:**

    * scan a mid-gray 16-bit PNG
    * verify the working image is mid-gray
    """
    result = scan_image(KEY, saved(Image.new("I;16", (20, 20), 32768)), 512)

    assert result.working is not None
    assert opened(result.working.webp).convert("L").getpixel((10, 10)) == approx(128, abs=3)


@mark.parametrize(
    ("image", "options", "mode"),
    [
        param(Image.new("P", (20, 20)), {}, "RGB", id="palette"),
        param(Image.new("P", (20, 20)), {"transparency": 0}, "RGBA", id="palette with transparency"),
        param(Image.new("LA", (20, 20), (128, 100)), {}, "RGBA", id="gray with alpha"),
        param(Image.new("1", (20, 20)), {}, "RGB", id="black and white"),
        param(Image.new("RGBA", (20, 20), (1, 2, 3, 100)), {}, "RGBA", id="color with alpha"),
    ],
)
def test_every_kind_of_pixel_is_kept(image: Image.Image, options: dict[str, Any], mode: str) -> None:
    """Palettes, gray and black-and-white images become color ones, their transparency kept.

    **Test steps:**

    * scan a PNG of each kind
    * verify the working image's mode
    """
    result = scan_image(KEY, saved(image, **options), 512)

    assert result.error is None
    assert result.working is not None
    assert opened(result.working.webp).mode == mode


def test_a_color_profile_goes_along_only_with_the_pixels_it_describes() -> None:
    """A color image keeps its profile; a CMYK one, whose pixels are converted, does not.

    **Test steps:**

    * scan an RGB and a CMYK JPEG, each carrying a profile
    * verify the first working image has it and the second has none
    """
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()

    color = scan_image(KEY, saved(Image.new("RGB", (20, 20)), "JPEG", icc_profile=profile), 512).working
    print_ready = scan_image(KEY, saved(Image.new("CMYK", (20, 20)), "JPEG", icc_profile=profile), 512).working

    assert color is not None
    assert print_ready is not None
    assert opened(color.webp).info.get("icc_profile") == profile
    assert "icc_profile" not in opened(print_ready.webp).info


@mark.parametrize("data", [b"", b"no image", encoded(400, 300)[:900]], ids=["empty", "other", "cut off"])
def test_a_broken_image_is_a_result_with_a_reason(data: bytes) -> None:
    """An image that does not decode has a reason that names no memory address, and no size or working image.

    **Test steps:**

    * scan an empty file, one that is no image, and a JPEG cut off
    * verify each result
    """
    result = scan_image(KEY, data, 512)

    assert result.error
    assert "0x" not in result.error
    assert (result.width, result.height, result.working) == (None, None, None)


def test_a_reason_is_never_empty() -> None:
    """An error that says nothing is named by its type.

    **Test steps:**

    * ask for the text of an error with a message and of one without
    * verify the message, and the type's name
    """
    assert decode_error_text(ValueError("bad table")) == "bad table"
    assert decode_error_text(EOFError()) == "EOFError"


def test_a_header_that_is_none_has_no_size() -> None:
    """A file whose header is no image's has no size to lay out by.

    **Test steps:**

    * read the size of a file that is no image
    * verify there is none
    """
    assert read_image_size(io.BytesIO(b"nothing")) is None
