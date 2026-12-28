"""What a record's scan sidecar knows, as the Content Images dock reads it ([[reference-images#scan-sidecar]], #323).

The rows are read in one go, off the GUI thread, and held; a working image is read as it is drawn, the sidecar opened
for that one read inside the rename barrier, so it is never what keeps the folder from being renamed. A sidecar that
cannot be read answers as though there were none: the dock has the originals to show.
"""

from collections.abc import Mapping
from pathlib import Path
from typing import Final

from PySide6.QtCore import QSize
from PySide6.QtGui import QImage
from rehuco_core import (
    DEFAULT_RENAME_COORDINATOR,
    ContentImageEntry,
    ImageScan,
    RenameCoordinator,
    ScanKey,
    ScanSidecar,
    read_sidecar,
    scan_key,
)

from ...fields.widgets.image_source import decode_image

NOT_SCANNED: Final = ImageScan()


class ScanReader:
    """One listing's stored sizes and working images.

    Shared by the listing's image sources, so :meth:`adopt` reaches a viewer already open. Read from pool threads while
    the GUI thread adopts: the rows are replaced whole, never changed in place.

    :param record: the ``.rehu`` the images were listed for, or ``None`` for a listing of no record, which has no scan.
    :param scans: the rows, as :meth:`read_rows` read them.
    :param coordinator: the rename barrier to read inside; the process-wide one when ``None``.
    """

    def __init__(
        self,
        record: Path | None = None,
        scans: Mapping[ScanKey, ImageScan] | None = None,
        coordinator: RenameCoordinator | None = None,
    ) -> None:
        self.__record: Final = record
        self.__scans: Mapping[ScanKey, ImageScan] = scans if scans is not None else {}
        self.__coordinator: Final = coordinator if coordinator is not None else DEFAULT_RENAME_COORDINATOR

    @staticmethod
    def read_rows(record: Path, coordinator: RenameCoordinator | None) -> dict[ScanKey, ImageScan]:
        """Read every row of a record's sidecar; called off the GUI thread.

        :param record: the ``.rehu``.
        :param coordinator: the rename barrier to read inside; the process-wide one when ``None``.
        :returns: the rows, none when there is no sidecar or it cannot be read.
        """
        with (coordinator if coordinator is not None else DEFAULT_RENAME_COORDINATOR).holding():
            return read_sidecar(record, ScanSidecar.scans, {})

    @property
    def record(self) -> Path | None:
        """The ``.rehu`` the images were listed for."""
        return self.__record

    def adopt(self, scans: Mapping[ScanKey, ImageScan]) -> None:
        """Take what a scan has written since.

        :param scans: the rows.
        """
        self.__scans = scans

    def size(self, entry: ContentImageEntry) -> QSize | None:
        """An image's stored size.

        :param entry: the image.
        :returns: its size as it is shown, or ``None`` when no scan has read it.
        """
        scan = self.__scans.get(scan_key(entry), NOT_SCANNED)
        return None if scan.width is None or scan.height is None else QSize(scan.width, scan.height)

    def is_sharp_at(self, entry: ContentImageEntry, height: int) -> bool:
        """Whether an image's working image is as good as the image itself at a height.

        :param entry: the image.
        :param height: the height it is drawn at, in the screen's own pixels.
        :returns: whether there is one that is tall enough, or not reduced at all.
        """
        scan = self.__scans.get(scan_key(entry), NOT_SCANNED)
        return scan.working_height is not None and (scan.working_height >= height or scan.working_height == scan.height)

    def working_image(self, entry: ContentImageEntry, height: int) -> QImage:
        """Read and decode an image's working image; called off the GUI thread.

        :param entry: the image.
        :param height: the height to scale it down to; it is never scaled up.
        :returns: it, or a null image when there is none or it cannot be read.
        """
        key = scan_key(entry)
        record = self.__record
        if record is None or self.__scans.get(key, NOT_SCANNED).working_height is None:
            return QImage()
        with self.__coordinator.holding():
            data = read_sidecar(record, lambda sidecar: sidecar.working_image(key), None)
        return QImage() if data is None else decode_image(data, height)
