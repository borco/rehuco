"""The images a document's viewers have on screen, read through the one extractor ([[reference-images#extraction]],
#804).

A thumbnail comes from the record's store where that has a working image sharp enough. Otherwise the image is asked of
the extractor, which leaves its working image in the store on the way: whoever looks at a pack fills its sidecar. An
image shown at its full size is asked for in the same line, ahead of every thumbnail.

Plain Python, no ``QObject``: this is all an image source touches from a loader's thread, so one that outlives its
document finds something closed rather than a dead object.
"""

import threading
from collections.abc import Callable
from typing import Final

from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from rehuco_core import ContentImageEntry, Extraction, ImageAsker

from ...fields.widgets.image_source import decode_image, pillow_qimage
from .scan_reader import ScanReader


class ImageWait:
    """One thread's wait for one image. The extractor's threads fill it in, and it is read once :meth:`wait` returns.

    :param bytes_will_do: whether the wait is over with the image's bytes, before it is decoded.
    """

    def __init__(self, bytes_will_do: bool) -> None:
        self.__over: Final = threading.Event()
        self.__bytes_will_do: Final = bytes_will_do
        self.data: bytes | None = None
        """The image as its archive or its folder holds it; ``None`` when it could not be read."""
        self.pixels: QImage | None = None
        """The working image's pixels, when the image was decoded for one."""
        self.withdrawn = False
        """Whether the image is not wanted any more, so nothing here says anything about it."""

    def on_read(self, data: bytes) -> None:
        """Take the bytes.

        :param data: them.
        """
        self.data = data
        if self.__bytes_will_do:
            self.__over.set()

    def on_decoded(self, pixels: Image.Image) -> None:
        """Take the working image's pixels, copied: they are the extractor's.

        :param pixels: them.
        """
        self.pixels = pillow_qimage(pixels)
        self.__over.set()

    def on_done(self, extraction: Extraction) -> None:
        """The image is over with, whatever became of it.

        :param extraction: what did; what matters here came before.
        """
        del extraction
        self.__over.set()

    def withdraw(self) -> None:
        """Wait no longer."""
        self.withdrawn = True
        self.__over.set()

    def wait(self) -> None:
        """Wait until there is something to show, or there will not be."""
        self.__over.wait()


class ScreenImages:
    """What one listing's viewers show, waited for by whoever draws it. Safe to use from any thread.

    :param reader: what the record's store has.
    :param full: who asks for the image shown at its full size; closed with this.
    :param screen: who asks for the thumbnails; closed with this.
    :param working_size: how long a working image's long edge may be.
    """

    def __init__(self, reader: ScanReader, full: ImageAsker, screen: ImageAsker, working_size: int) -> None:
        self.__reader: Final = reader
        self.__full: Final = full
        self.__screen: Final = screen
        self.__working_size: Final = working_size
        self.__lock: Final = threading.Lock()
        self.__waits: Final[set[ImageWait]] = set()
        self.__closed = False

    @property
    def closed(self) -> bool:
        """Whether the listing was replaced or its document closed, after which nothing is asked for here."""
        with self.__lock:
            return self.__closed

    def thumbnail(self, entry: ContentImageEntry, height: int) -> QImage | None:
        """An image at a height, waited for; called on a loader's thread.

        :param entry: the image.
        :param height: the height to scale it down to; it is never scaled up.
        :returns: it, or its smaller working image when the image itself does not read; null when there is neither, or
            it was withdrawn; ``None`` once closed.
        """
        reader = self.__reader
        if reader.is_sharp_at(entry, height):
            image = reader.working_image(entry, height)
            if not image.isNull():
                return image
        # the pixels made on the way are no help where there are none to make, or where the working image could only be
        # as tall as this if it were the image itself, which decodes as fast from its bytes
        wait = ImageWait(bytes_will_do=reader.is_extracted(entry) or height > self.__working_size)
        if not self.__wait_for(self.__screen, entry, wait):
            return None
        if wait.withdrawn:
            return QImage()
        pixels = wait.pixels
        if pixels is not None and (
            pixels.height() >= height or max(pixels.width(), pixels.height()) < self.__working_size
        ):
            if pixels.height() <= height:
                return pixels
            return pixels.scaledToHeight(height, Qt.TransformationMode.SmoothTransformation)
        image = QImage() if wait.data is None else decode_image(wait.data, height)
        return reader.working_image(entry, height) if image.isNull() else image

    def original(self, entry: ContentImageEntry) -> bytes | None:
        """An image's bytes for its full size, read before every thumbnail that waits; waited for.

        :param entry: the image.
        :returns: them; ``None`` when they cannot be read, or once closed.
        """
        wait = ImageWait(bytes_will_do=True)
        return wait.data if self.__wait_for(self.__full, entry, wait) else None

    def withdraw(self) -> None:
        """Ask for no thumbnail that is still waited for: nothing of them is on screen any more, or it is to be asked
        for in another place in line. One being read already is stored all the same."""
        self.__release(self.__screen.withdraw)

    def close(self) -> None:
        """Take back everything asked for and release whoever waits; nothing the second time."""
        with self.__lock:
            self.__closed = True

        def close() -> None:
            """Close both askers."""
            self.__screen.close()
            self.__full.close()

        self.__release(close)

    def __release(self, take_back: Callable[[], object]) -> None:
        """Take requests back, and release those who wait for them: a request taken back is never answered.

        :param take_back: takes them back.
        """
        with self.__lock:
            waits = tuple(self.__waits)
        take_back()
        for wait in waits:
            wait.withdraw()

    def __wait_for(self, asker: ImageAsker, entry: ContentImageEntry, wait: ImageWait) -> bool:
        """Ask for an image and wait.

        :param asker: who asks.
        :param entry: the image.
        :param wait: the wait.
        :returns: ``False`` once closed, before the wait or during it.
        """
        with self.__lock:
            if self.__closed:
                return False
            self.__waits.add(wait)
        try:
            # its bytes are wanted though the store has it: what that has was not enough
            if asker.ask(entry, self.__working_size, wait.on_done, wait.on_decoded, on_read=wait.on_read, reread=True):
                wait.wait()
        finally:
            with self.__lock:
                self.__waits.discard(wait)
        return not self.closed
