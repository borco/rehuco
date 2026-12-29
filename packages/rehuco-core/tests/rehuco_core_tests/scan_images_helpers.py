"""Small encoded images and packs for the image scan's tests (#323): real files, since the subjects are Pillow,
`zipfile` and SQLite reading them."""

import io
import zipfile
from collections.abc import Mapping
from pathlib import Path
from threading import Event
from typing import Final

from PIL import ExifTags, Image
from pytest_mock import MockerFixture
from rehuco_core import ArchiveCache, ContentImageEntry

WAIT_SECONDS: Final = 10.0
"""How long a test waits for another thread before it fails; never how long anything takes."""

RECORD_ID = "0f7f6f0e-6d0c-4a1c-9d8e-0b8f4f7b3a11"
"""The UUID a test's record is queued under."""


class HeldReads:
    """Every read of an image through an :class:`~rehuco_core.ArchiveCache`, recorded, the chosen ones kept waiting
    (#802): how a test fills a server's slot, or a disk's.

    A read is held before it begins, so outside the rename barrier.

    :param mocker: pytest-mock fixture.
    :param held: the names of the images whose reads wait for :meth:`release`.
    """

    def __init__(self, mocker: MockerFixture, *held: str) -> None:
        self.names: Final[list[str]] = []
        """The images read, in the order their reads began."""
        self.__begun: Final = {name: Event() for name in held}
        self.__released: Final = {name: Event() for name in held}
        fetch = ArchiveCache.fetch

        def recording(cache: ArchiveCache, entry: ContentImageEntry, limit: int | None = None) -> bytes:
            self.names.append(entry.name)
            if entry.name in held:
                self.__begun[entry.name].set()
                assert self.__released[entry.name].wait(WAIT_SECONDS)
            return fetch(cache, entry, limit)

        mocker.patch.object(ArchiveCache, "fetch", autospec=True, side_effect=recording)

    def wait_for(self, name: str) -> None:
        """Wait until a held read has begun.

        :param name: the image.
        """
        assert self.__begun[name].wait(WAIT_SECONDS)

    def release(self, name: str) -> None:
        """Let a held read go on, and every later one of that image.

        :param name: the image.
        """
        self.__released[name].set()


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
