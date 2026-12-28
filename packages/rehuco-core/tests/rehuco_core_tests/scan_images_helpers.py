"""Small encoded images and packs for the image scan's tests (#323): real files, since the subjects are Pillow,
`zipfile` and SQLite reading them."""

import io
import zipfile
from collections.abc import Mapping
from pathlib import Path

from PIL import ExifTags, Image

RECORD_ID = "0f7f6f0e-6d0c-4a1c-9d8e-0b8f4f7b3a11"
"""The UUID a test's record is queued under."""


def encoded(
    width: int,
    height: int,
    image_format: str = "JPEG",
    *,
    orientation: int | None = None,
    color: str = "teal",
) -> bytes:
    """An image of one color.

    :param width: its stored width.
    :param height: its stored height.
    :param image_format: Pillow's name of the format.
    :param orientation: the EXIF orientation it is stamped with, or ``None`` for no EXIF.
    :param color: its color.
    :returns: the encoded bytes.
    """
    buffer = io.BytesIO()
    exif = Image.Exif()
    if orientation is not None:
        exif[ExifTags.Base.Orientation] = orientation
    options = {} if orientation is None else {"exif": exif.tobytes()}
    Image.new("RGB", (width, height), color).save(buffer, image_format, **options)
    return buffer.getvalue()


def write_pack(path: Path, members: Mapping[str, bytes]) -> Path:
    """Write a zip.

    :param path: where.
    :param members: its members by name.
    :returns: ``path``.
    """
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return path


def write_resource(folder: Path, members: Mapping[str, bytes]) -> Path:
    """Write a resource of one pack.

    :param folder: the folder; made.
    :param members: the pack's members by name.
    :returns: its ``info.rehu``.
    """
    folder.mkdir(parents=True)
    record = folder / "info.rehu"
    record.write_text("{}", encoding="utf-8")
    write_pack(folder / "pack.zip", members)
    return record
