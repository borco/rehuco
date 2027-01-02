"""What a scan reads out of one image's bytes ([[reference-images#scan-sidecar]], #323): its upright size, its XXH3 and
its working image.

Everything is **upright**, as every surface of the app shows the image: a photo's EXIF orientation is applied, a PNG's
or a WebP's is not (:data:`ORIENTED_FORMATS`). An image that cannot be decoded is a result like any other, its reason in
:attr:`~rehuco_core.scan_sidecar.ScannedImage.error`, so one broken file never ends a scan.
"""

import io
from collections.abc import Callable
from typing import IO, Final

import xxhash
from pi_heif import register_heif_opener
from PIL import ExifTags, Image, ImageOps

from .image_keys import ScanKey
from .scan_sidecar import ScannedImage, WorkingImage

DEFAULT_WORKING_IMAGE_SIZE: Final = 512
"""How long a working image's long edge may be unless a caller says otherwise, in pixels."""

MIN_WORKING_IMAGE_SIZE: Final = 128
"""The smallest working image worth keeping: nothing on screen can use a smaller one."""

MAX_WORKING_IMAGE_SIZE: Final = 1024
"""The largest working image kept, so the sidecar stays a store of small copies."""

WEBP_QUALITY: Final = 80
"""The WebP quality a working image is encoded at."""

QUARTER_TURNS: Final = frozenset({5, 6, 7, 8})
"""The EXIF orientations that show an image's stored width as its height."""

ORIENTED_FORMATS: Final = frozenset({"JPEG", "MPO", "HEIF", "AVIF"})
"""The formats, as Pillow names them, whose EXIF orientation is applied. Qt, which shows a PNG and a WebP, passes theirs
over, and a grid cell must be turned the way its full view is."""

register_heif_opener()


def upright_size(image: Image.Image) -> tuple[int, int]:
    """An image's size as it is shown, without decoding its pixels.

    :param image: the image, as opened.
    :returns: its width and height, swapped for a quarter-turned photo.
    """
    turned = image.format in ORIENTED_FORMATS and image.getexif().get(ExifTags.Base.Orientation) in QUARTER_TURNS
    return (image.height, image.width) if turned else (image.width, image.height)


def read_image_size(source: IO[bytes]) -> tuple[int, int] | None:
    """An image's upright size off its header alone.

    :param source: the encoded image, seekable; only as much is read as the header takes.
    :returns: its width and height, or ``None`` when its header cannot be made sense of -- which the scan that decodes
        it then says the reason of.
    """
    try:
        with Image.open(source) as image:
            return upright_size(image)
    # Pillow's decoders raise whatever a malformed header trips over
    except Exception:  # pylint: disable=broad-exception-caught
        return None


def scan_image(
    key: ScanKey, data: bytes, working_size: int, on_decoded: Callable[[Image.Image], None] | None = None
) -> ScannedImage:
    """Scan one image: hash its bytes, decode it once and make its working image.

    :param key: the image.
    :param data: its encoded bytes, all of them.
    :param working_size: the longest the working image's long edge may be, in pixels.
    :param on_decoded: handed the working image's pixels (:func:`reduced_image`) before they are encoded, which takes a
        third of the time (#802): to be read and not changed. It must not raise.
    :returns: the result; one with an ``error``, and no size or working image, when it does not decode.
    """
    xxh3 = xxhash.xxh3_64(data).hexdigest()
    try:
        with Image.open(io.BytesIO(data)) as image:
            width, height = upright_size(image)
            pixels = reduced_image(image, working_size)
            if on_decoded is not None:
                on_decoded(pixels)
            working = encoded_working_image(pixels, working_size)
    # Pillow's decoders raise whatever a malformed file trips over, and none of it may end the scan
    except Exception as error:  # pylint: disable=broad-exception-caught
        return ScannedImage(key, xxh3=xxh3, error=decode_error_text(error))
    return ScannedImage(key, width, height, xxh3, working=working)


def decode_error_text(error: Exception) -> str:
    """Why an image did not decode, as the sidecar keeps it.

    :param error: what the decoder raised.
    :returns: the reason, its type named when it says nothing itself.
    """
    if isinstance(error, Image.UnidentifiedImageError):
        # its own text names a buffer's address in memory
        return "not an image in a format that can be read"
    return str(error) or type(error).__name__


def reduced_image(image: Image.Image, working_size: int) -> Image.Image:
    """An image's pixels as its working image has them: upright, scaled down to fit, never up.

    A JPEG is decoded at a fraction of its size, which is most of what makes a scan affordable: Pillow asks its
    decoder for the smallest one that is still large enough.

    :param image: the image, as opened; reduced in place.
    :param working_size: the longest its long edge may be, in pixels.
    :returns: the pixels, RGB or RGBA; ``info["icc_profile"]`` is the color profile that describes them, or ``None``.
    """
    # a CMYK profile does not describe the RGB pixels kept
    oriented = image.format in ORIENTED_FORMATS
    profile = image.info.get("icc_profile") if image.mode in ("RGB", "RGBA", "P") else None
    if image.mode.startswith("I;16"):
        # converting straight to eight bits clips everything brighter than 255 of 65535 to white
        image = image.point(lambda value: value * (1 / 256)).convert("L")
    if image.mode in ("1", "P", "PA"):
        # these are not scaled smoothly: a palette's neighbors are not neighboring colors
        image = image.convert("RGBA" if image.has_transparency_data else "RGB")
    image.thumbnail((working_size, working_size), Image.Resampling.LANCZOS)
    upright = ImageOps.exif_transpose(image) if oriented else image
    if upright.mode not in ("RGB", "RGBA"):
        upright = upright.convert("RGBA" if upright.has_transparency_data else "RGB")
    # an image that fits as it is has only been opened so far, and may still turn out to be broken
    upright.load()
    upright.info["icc_profile"] = profile
    return upright


def encoded_working_image(pixels: Image.Image, working_size: int) -> WorkingImage:
    """Encode a working image.

    :param pixels: what :func:`reduced_image` made.
    :param working_size: the size it was made for.
    :returns: the working image.
    """
    encoded = io.BytesIO()
    pixels.save(encoded, "WEBP", quality=WEBP_QUALITY, icc_profile=pixels.info["icc_profile"])
    return WorkingImage(working_size, pixels.width, pixels.height, encoded.getvalue())
