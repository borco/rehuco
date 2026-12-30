"""Which of a listing's images are held back until they are tagged and redacted, and the asking for that
([[reference-images#analysis-on-read]], #805).

A surface about to show an image asks :meth:`ScreenAnalysis.holds`. An image lacking a wanted step is held, and the
asking has it extracted and then analyzed, at the place in line its viewer's images have. Only what is asked about is
analyzed: the rest of an open pack is extracted and left as it is.

**A step that fails never keeps an image hidden.** Neither does an image that cannot be read. One that failed with
nothing said to the store, its working image being out of reach, is tried again after :meth:`ScreenAnalysis.withdraw`,
which is when it is next shown.

Everything here is the GUI thread's.
"""

from functools import partial
from typing import Final

from PySide6.QtCore import QObject, Signal
from rehuco_core import (
    Analysis,
    AnalysisAsker,
    AnalysisWish,
    ContentImageEntry,
    Extraction,
    ImageAsker,
    PreviewStore,
    ReadRank,
    ScanKey,
    scan_key,
)

from ...pool_relay import PoolRelay


class ScreenAnalysis(QObject):  # pylint: disable=too-many-instance-attributes
    """One listing's images held back for their steps.

    :param store: the record's store, loaded.
    :param extraction: who asks for an image not extracted yet; closed with this.
    :param analysis: who asks for the steps; closed with this.
    :param working_size: how long a working image's long edge may be.
    :param wish: the steps a viewer waits for; an empty one holds nothing.
    :param parent: optional Qt parent.
    """

    released = Signal()
    """Fires when what is held may have changed: an image's steps are over, or everything is to be asked about anew."""

    def __init__(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        store: PreviewStore,
        extraction: ImageAsker,
        analysis: AnalysisAsker,
        working_size: int,
        wish: AnalysisWish,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.__store: Final = store
        self.__extraction: Final = extraction
        self.__analysis: Final = analysis
        self.__working_size: Final = working_size
        self.__wish = wish
        self.__relay: Final = PoolRelay.instance()
        self.__asked: Final[set[ScanKey]] = set()
        """The images being extracted or analyzed for this."""
        self.__shown: Final[set[ScanKey]] = set()
        """The images shown though they lack a step: something failed, and they are not asked for again for now."""
        self.__closed = False

        def on_destroyed() -> None:
            extraction.close()
            analysis.close()

        # a closure, for the reason ContentImagesModel's is one: it runs with intact state on every path
        self.destroyed.connect(on_destroyed)

    def holds(self, entry: ContentImageEntry) -> bool:
        """Whether an image is not to be shown yet; asking has what it lacks done.

        :param entry: the image, about to be shown.
        :returns: whether it is held back.
        """
        if self.__closed or not self.__wish.steps:
            return False
        key = scan_key(entry)
        if key in self.__shown or not self.__store.missing_steps(key, self.__wish):
            return False
        if key in self.__asked:
            return True
        if self.__extraction.ask(entry, self.__working_size, partial(self.__relay.post, self, self.__on_extracted)):
            self.__asked.add(key)
            return True
        # extracted already
        return self.__analyze(key, None)

    def set_wish(self, wish: AnalysisWish) -> None:
        """Take the steps now wanted.

        :param wish: them.
        """
        if wish == self.__wish:
            return
        self.__wish = wish
        self.__shown.clear()
        self.released.emit()

    def set_rank(self, rank: ReadRank) -> None:
        """Ask at another place in line from now on. What waits keeps its place, so whoever says this withdraws it.

        :param rank: whose images these are now.
        """
        self.__extraction.rank = rank
        self.__analysis.rank = rank

    def withdraw(self) -> None:
        """Take back what still waits, to be asked for again by whoever still shows it."""
        self.__extraction.withdraw()
        self.__analysis.withdraw()
        self.__asked.clear()
        self.__shown.clear()
        self.released.emit()

    def close(self) -> None:
        """Ask for nothing more and hold nothing."""
        self.__closed = True
        self.__extraction.close()
        self.__analysis.close()

    def __analyze(self, key: ScanKey, working: bytes | None) -> bool:
        """Have the steps an extracted image lacks run on it.

        :param key: the image.
        :param working: its working image, or ``None`` to have it read from the store.
        :returns: whether it was asked for; ``False`` when it lacks none.
        """
        on_done = partial(self.__relay.post, self, self.__on_analyzed, self.__wish)
        if not self.__analysis.ask(key, self.__wish, on_done, working):
            return False
        self.__asked.add(key)
        return True

    def __on_extracted(self, extraction: Extraction) -> None:
        """Have an image's steps run now that it has its working image (GUI thread).

        :param extraction: what became of it.
        """
        key = scan_key(extraction.entry)
        if self.__closed or key not in self.__asked:
            return
        image = extraction.image
        if image is None:
            self.__shown.add(key)
        elif self.__analyze(key, None if image.working is None else image.working.webp):
            return
        self.__asked.discard(key)
        self.released.emit()

    def __on_analyzed(self, wish: AnalysisWish, analysis: Analysis) -> None:
        """Let an image be shown (GUI thread).

        :param wish: the steps it was asked for. When others are wanted by now, that these failed says nothing of
            those, and whoever still shows the image asks again.
        :param analysis: what became of its steps.
        """
        if self.__closed:
            return
        self.__asked.discard(analysis.key)
        if analysis.failures and wish == self.__wish:
            self.__shown.add(analysis.key)
        self.released.emit()
