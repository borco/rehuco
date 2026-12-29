"""An open pack's extraction ([[reference-images#extraction]], #804): what its viewers show first, then all the rest of
it, into the record's store.

**An open pack is extracted to its last image**, whether or not anything is scrolled: the sizes first, so the grid
settles, then the images in browse order. That goes on while the dock is hidden or another document is in front, behind
everything any viewer has on screen, and ends with the listing. Only a few are asked for at a time, each answer asking
for the next, so nothing waits in line for the whole pack.

**Nothing is written while a move of the record is unfinished**, and the rest waits for it: a long copy would otherwise
gather a whole pack's working images in memory.
"""

from collections import deque
from collections.abc import Iterable
from functools import partial
from pathlib import Path
from typing import Final

from PySide6.QtCore import QObject, QSize, Signal
from rehuco_core import (
    ContentImageEntry,
    Extraction,
    ImageExtractor,
    PreviewStore,
    ReadRank,
    RenameCoordinator,
    is_known_trash,
    scan_key,
)

from ...pool_relay import PoolRelay
from .scan_reader import ScanReader
from .screen_images import ScreenImages

IMAGES_ASKED_PER_WORKER: Final = 2
"""How many images of the rest are asked for at once, for each the extractor works on: enough that none of it waits for
the GUI thread to ask for the next."""


class PackExtraction(QObject):  # pylint: disable=too-many-instance-attributes
    """One listing's extraction, for as long as the listing is shown.

    :param store: the record's store, loaded.
    :param entries: the images listed, in browse order.
    :param working_size: how long a working image's long edge may be.
    :param coordinator: the rename barrier to read inside: the store's own.
    :param extractor: who reads.
    :param active: whether the document is the active one (:meth:`set_active`).
    :param parent: optional Qt parent.
    """

    measured = Signal(object, QSize)
    """Fires with an image's tier-0 key and its pixel size, invalid when it could not be read."""

    def __init__(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        store: PreviewStore,
        entries: Iterable[ContentImageEntry],
        working_size: int,
        coordinator: RenameCoordinator,
        extractor: ImageExtractor,
        active: bool = False,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.__store: Final = store
        self.__entries: Final = tuple(entries)
        self.__relay: Final = PoolRelay.instance()
        # a stored image of another size than the setting's now is good enough to look at: only a scan the user asks
        # for makes those again
        self.__screen: Final = extractor.asker(store, coordinator, self.__screen_rank(active), keeps_other_sizes=True)
        self.__rest: Final = extractor.asker(store, coordinator, ReadRank.OPEN_PACK, keeps_other_sizes=True)
        full = extractor.asker(store, coordinator, ReadRank.FULL_VIEW, keeps_other_sizes=True)
        self.__images: Final = ScreenImages(ScanReader(store), full, self.__screen, working_size)

        scans = store.scans()
        unsized = [entry for entry in self.__entries if scan_key(entry) not in scans]
        self.__waiting: Final[deque[tuple[ContentImageEntry, int | None]]] = deque((entry, None) for entry in unsized)
        """The rest still to be asked for: an image, and the working image size, or ``None`` for its size alone."""
        self.__waiting.extend((entry, working_size) for entry in self.__missing())
        self.__asked = 0
        self.__asked_limit: Final = extractor.workers * IMAGES_ASKED_PER_WORKER
        self.__unreadable: Final[set[Path | None]] = set()
        """The archives and files that could not be read, asked for no more by the rest."""
        self.__held = True
        self.__closed = False

        images, rest = self.__images, self.__rest

        def on_destroyed() -> None:
            images.close()
            rest.close()

        # a closure, for the reason ContentImagesModel's is one: it runs with intact state on every path
        self.destroyed.connect(on_destroyed)

    @property
    def images(self) -> ScreenImages:
        """What the viewers draw from."""
        return self.__images

    @property
    def record(self) -> Path:
        """The ``.rehu``, where it is now."""
        return self.__store.record

    @property
    def images_left(self) -> bool:
        """Whether an image a scan would take is still to be extracted, and its result could be written."""
        return not self.__store.writes_refused and any(not is_known_trash(entry.name) for entry in self.__missing())

    def measure(self, entry: ContentImageEntry) -> bool:
        """Have an image's size read, as something on screen: told by :attr:`measured`.

        :param entry: the image.
        :returns: whether it was asked for; ``False`` when the store has its size, or knows it to be broken.
        """
        return self.__screen.ask(entry, None, partial(self.__relay.post, self, self.__on_measured))

    def set_active(self, active: bool) -> None:
        """Say whether this is the active document's pack, whose images go before every other viewer's. What waits
        already keeps its place, so whoever says this withdraws it (:meth:`withdraw_screen`).

        :param active: whether it is.
        """
        self.__screen.rank = self.__screen_rank(active)

    def withdraw_screen(self) -> None:
        """Take back what was asked for to be shown and still waits, the sizes too; whoever waits is released."""
        self.__images.withdraw()

    def hold_rest(self, held: bool) -> None:
        """Hold the rest of the pack, or let it go on; held as it is made. What is asked for already comes.

        :param held: whether to hold it.
        """
        self.__held = held
        self.__ask_for_more()

    def close_idle_archives(self) -> None:
        """Close the record's archives nobody is reading right now."""
        self.__rest.close_idle_archives()

    def close(self) -> None:
        """Ask for nothing more, take back what waits and tell nobody anything; nothing the second time."""
        self.__closed = True
        self.__waiting.clear()
        self.__images.close()
        self.__rest.close()

    @staticmethod
    def __screen_rank(active: bool) -> ReadRank:
        """Whose images the ones on screen are.

        :param active: whether the document is the active one.
        :returns: the rank.
        """
        return ReadRank.ACTIVE_VIEWER if active else ReadRank.VIEWER

    def __missing(self) -> list[ContentImageEntry]:
        """The images listed with neither a working image nor an error, in browse order."""
        scans = self.__store.scans()
        return [
            entry for entry in self.__entries if (scan := scans.get(scan_key(entry))) is None or not scan.is_extracted
        ]

    def __ask_for_more(self) -> None:
        """Ask for the rest's next images, up to the limit. A file that may not be written ends it: what is extracted
        now would be thrown away."""
        if self.__store.writes_refused:
            self.__waiting.clear()
        while self.__waiting and not self.__held and self.__asked < self.__asked_limit:
            entry, working_size = self.__waiting.popleft()
            if self.__source_of(entry) in self.__unreadable:
                continue
            self.__asked += self.__rest.ask(entry, working_size, partial(self.__relay.post, self, self.__on_extracted))

    @staticmethod
    def __source_of(entry: ContentImageEntry) -> Path | None:
        """The file an image is read from.

        :param entry: the image.
        :returns: its archive, or itself.
        """
        return entry.archive if entry.archive is not None else entry.file

    def __on_measured(self, extraction: Extraction) -> None:
        """Pass an image's size on (GUI thread).

        :param extraction: what became of it.
        """
        if self.__closed:
            return
        image, size = extraction.image, QSize()
        if image is not None and image.width is not None and image.height is not None:
            size = QSize(image.width, image.height)
        self.measured.emit(extraction.entry.key, size)

    def __on_extracted(self, extraction: Extraction) -> None:
        """Pass one of the rest's sizes on, and ask for the next (GUI thread).

        :param extraction: what became of the image.
        """
        if self.__closed:
            return
        self.__asked -= 1
        if extraction.unreadable is not None:
            self.__unreadable.add(self.__source_of(extraction.entry))
        elif extraction.image is not None and extraction.image.width is not None:
            self.__on_measured(extraction)
        self.__ask_for_more()
