"""What is known of a record's content images, as the Content Images dock shows it ([[reference-images#scan-sidecar]],
#323).

Read from the record's :class:`~rehuco_core.PreviewStore`, so what a viewer or a scan has just extracted is there before
it is written (#804). The sidecar is opened for one working image at a time, inside the rename barrier, so it is never
what keeps the folder from being renamed. A sidecar that cannot be read answers as though there were none: the dock has
the originals to show.
"""

from typing import Final

from PySide6.QtCore import QSize
from PySide6.QtGui import QImage
from rehuco_core import BlurBox, ContentImageEntry, ImageScan, PreviewStore, scan_key

from ...fields.widgets.image_source import decode_image

NOT_SCANNED: Final = ImageScan()


class ScanReader:
    """One listing's stored sizes and working images. Safe to use from any thread.

    :param store: the record's store, or ``None`` for images of no record, of which nothing is known.
    """

    def __init__(self, store: PreviewStore | None = None) -> None:
        self.__store: Final = store

    def size(self, entry: ContentImageEntry) -> QSize | None:
        """An image's stored size.

        :param entry: the image.
        :returns: its size as it is shown, or ``None`` when nobody has read it.
        """
        scan = self.__scan(entry)
        return None if scan.width is None or scan.height is None else QSize(scan.width, scan.height)

    def is_extracted(self, entry: ContentImageEntry) -> bool:
        """Whether an image has a working image, or is known to be broken.

        :param entry: the image.
        :returns: whether there is nothing more to extract of it.
        """
        return self.__scan(entry).is_extracted

    def is_sharp_at(self, entry: ContentImageEntry, height: int) -> bool:
        """Whether an image's working image is as good as the image itself at a height.

        :param entry: the image.
        :param height: the height it is drawn at, in the screen's own pixels.
        :returns: whether there is one that is tall enough, or not reduced at all.
        """
        scan = self.__scan(entry)
        return scan.working_height is not None and (scan.working_height >= height or scan.working_height == scan.height)

    def working_image(self, entry: ContentImageEntry, height: int) -> QImage:
        """Read and decode an image's working image; called off the GUI thread.

        :param entry: the image.
        :param height: the height to scale it down to; it is never scaled up.
        :returns: it, or a null image when there is none or it cannot be read.
        """
        data = None if self.__store is None else self.__store.working_image(scan_key(entry))
        return QImage() if data is None else decode_image(data, height)

    def blur_boxes(self, entry: ContentImageEntry) -> tuple[BlurBox, ...] | None:
        """The regions of an image that can be redacted.

        :param entry: the image.
        :returns: them, or ``None`` when nobody has looked for any.
        """
        return None if self.__store is None else self.__store.blur_boxes(scan_key(entry))

    def __scan(self, entry: ContentImageEntry) -> ImageScan:
        """What is known of an image.

        :param entry: the image.
        :returns: it, with nothing in it when nothing is.
        """
        scan = None if self.__store is None else self.__store.scan(scan_key(entry))
        return NOT_SCANNED if scan is None else scan
