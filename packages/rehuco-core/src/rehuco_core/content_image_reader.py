"""Reading content images' bytes one after another, their archive opened once ([[reference-images#scan-sidecar]], #323).

For a pass over a whole resource, which meets one archive's images together: the archive stays open from one image to
the next and is closed when an image of another is asked for. A surface asking for images in any order wants a pool
instead.
"""

import zipfile
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from types import TracebackType
from typing import IO, Final, Self

from borco_core import shared_read_open

from .rehu_content_images import ContentImageEntry


class ContentUnreadableError(OSError):
    """The file holding an image -- its archive, or the loose image itself -- could not be read.

    Apart from an image that is there and broken: this says nothing about the image.

    :param path: the file.
    :param reason: what went wrong, as a sentence's end.
    """

    def __init__(self, path: Path, reason: object) -> None:
        super().__init__(f"{path} could not be read: {reason}")
        self.path: Final = path


class ContentImageReader:
    """Opens content images for reading, keeping one archive open between them.

    A context manager, used inside :meth:`~rehuco_core.RenameCoordinator.holding`: what it holds open is closed on the
    way out.
    """

    def __init__(self) -> None:
        self.__path: Path | None = None
        self.__file: IO[bytes] | None = None
        self.__archive: zipfile.ZipFile | None = None
        self.__members: dict[tuple[str, int, int], zipfile.ZipInfo] = {}

    def __enter__(self) -> Self:
        """See :meth:`close`.

        :returns: this reader.
        """
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, traceback: TracebackType | None
    ) -> None:
        """Close whatever is open, whatever the block did.

        :param kind: the exception's type, if the block raised.
        :param error: the exception.
        :param traceback: its traceback.
        """
        self.close()

    def close(self) -> None:
        """Close the archive held open, if any; the reader can go on being used."""
        if self.__archive is not None:
            self.__archive.close()
        if self.__file is not None:
            self.__file.close()
        self.__archive = None
        self.__file = None
        self.__path = None
        self.__members = {}

    @contextmanager
    def opened(self, entry: ContentImageEntry) -> Generator[IO[bytes]]:
        """One image's encoded bytes, open for reading.

        :param entry: the image.
        :yields: the open image, seekable.
        :raises ContentUnreadableError: its archive or file could not be opened or read, or the archive no longer holds
            it as it was listed.
        :raises Exception: whatever :mod:`zipfile` raises for a member that is broken, encrypted, or packed in a way it
            does not know.
        """
        path = entry.archive if entry.archive is not None else entry.file
        assert path is not None  # nosec  # B101: an entry is one or the other
        try:
            if entry.archive is None:
                with shared_read_open(path) as loose:
                    yield loose
                return
            archive = self.__opened_archive(path)
            member = self.__members.get((entry.name, entry.size, entry.crc))
            if member is None:
                raise ContentUnreadableError(path, f"{entry.name} is no longer in it as it was")
            with archive.open(member) as packed:
                yield packed
        except ContentUnreadableError:
            raise
        except OSError as error:
            raise ContentUnreadableError(path, error) from error

    def __opened_archive(self, path: Path) -> zipfile.ZipFile:
        """The archive at ``path``, opened now unless it is the one already open.

        :param path: the archive.
        :returns: the open archive.
        :raises ContentUnreadableError: it is no archive that can be read.
        :raises OSError: it could not be opened.
        """
        if self.__archive is not None and self.__path == path:
            return self.__archive
        self.close()
        self.__file = shared_read_open(path)
        try:
            archive = zipfile.ZipFile(self.__file)  # pylint: disable=consider-using-with  # closed by `close`
        except (zipfile.BadZipFile, UnicodeDecodeError, NotImplementedError) as error:
            self.close()
            raise ContentUnreadableError(path, error) from error
        self.__archive = archive
        self.__path = path
        # by what the listing told apart: an archive may hold two members of one name
        self.__members = {(info.filename, info.file_size, info.CRC): info for info in archive.infolist()}
        return archive
