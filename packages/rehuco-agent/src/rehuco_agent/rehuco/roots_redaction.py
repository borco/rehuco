"""Redaction in the Roots view's lightbox ([[reference-images#analysis-on-read]], #812): the same hold and the same
effect as the document's, over the images of the record that manages what is opened.

Only what is shown is extracted and analyzed: opening a pack from the Roots view does not read the rest of it. An image
no record manages has nowhere to keep what a detector found, so it is shown as it is.
"""

import threading
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from PySide6.QtCore import QObject, Signal, SignalInstance
from rehuco_core import (
    AnalysisWish,
    ContentImageEntry,
    ImageAnalyzer,
    ImageExtractor,
    ImageMarks,
    PreviewStore,
    RenameCoordinator,
    ScanKey,
)

from ..documents.content_images.content_images_model import Redacting
from ..documents.content_images.pack_extraction import screen_rank
from ..documents.content_images.scan_reader import ScanReader
from ..documents.content_images.screen_analysis import ScreenAnalysis
from ..fields.widgets import PathImageSource
from ..fields.widgets.detection_markers import DetectionMarker
from ..fields.widgets.redaction_effect import Redaction
from ..settings.reference_images_settings import shared_reference_images_settings


class RecordImageSource(PathImageSource):
    """A folder's images, those of them that are a record's content held back and redacted as a document holds and
    redacts them. Any other, a screenshot among them, is shown as it is.

    :param paths: the files, in navigation order.
    :param base: the record's folder.
    :param entries: the record's content images among the files, by path.
    :param redaction: the record's redaction.
    """

    def __init__(
        self,
        paths: Sequence[Path],
        base: Path,
        entries: Mapping[Path, ContentImageEntry],
        redaction: RootsRedaction,
    ) -> None:
        super().__init__(paths, base)
        self.__entries: Final = dict(entries)
        self.__redaction: Final = redaction

    @property
    def releases(self) -> SignalInstance:
        """See `~rehuco_agent.fields.widgets.image_source.HeldImageSource`."""
        return self.__redaction.released

    def is_held(self, index: int) -> bool:
        """Whether the image waits to be tagged and redacted; a skipped one never does (#814)."""
        entry = self.__entries.get(self.key(index))
        if entry is None or self.__redaction.redacting.marks_of(entry).skip:
            return False
        return self.__redaction.analysis.holds(entry)

    def redaction(self, index: int) -> Redaction | None:
        """What is to be drawn over the image, by its mode and the settings as they are now."""
        entry = self.__entries.get(self.key(index))
        return None if entry is None else self.__redaction.redacting.redaction_of(self.__redaction.scan, entry)

    def is_unredacted(self, index: int) -> bool:
        """Whether the image is a record's, is to be redacted, and nobody has looked for what in it (#817)."""
        entry = self.__entries.get(self.key(index))
        return entry is not None and self.__redaction.redacting.is_unredacted(self.__redaction.scan, entry)

    def markers(self, index: int) -> tuple[DetectionMarker, ...]:
        """The markers on the image's thumbnail (#813); none while they are not shown."""
        entry = self.__entries.get(self.key(index))
        return () if entry is None else self.__redaction.redacting.markers_of(self.__redaction.scan, entry)


class RootsRedaction(QObject):
    """What one viewer holds back and draws over: a record's store, the asking for the steps of what is shown, and the
    settings followed as they change.

    :param store: the record's store, loaded.
    :param coordinator: the rename barrier to read inside.
    :param extractor: who makes an image's working image.
    :param analyzer: who tags and redacts it.
    :param marks: what was made by hand for the record's images, as the record was read (#814).
    :param parent: optional Qt parent.
    """

    released = Signal()
    """Fires when what is held, or what is drawn over an image, may have changed."""

    def __init__(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        store: PreviewStore,
        coordinator: RenameCoordinator,
        extractor: ImageExtractor,
        analyzer: ImageAnalyzer,
        marks: Mapping[ScanKey, ImageMarks],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.__store: Final = store
        self.__analyzer: Final = analyzer
        self.scan: Final = ScanReader(store)
        self.redacting: Final = Redacting(marks=dict(marks))
        settings = shared_reference_images_settings()
        rank = screen_rank(True)
        self.analysis: Final = ScreenAnalysis(
            store,
            extractor.asker(store, coordinator, rank, keeps_other_sizes=True),
            analyzer.asker(store, rank),
            settings.working_image_size,
            self.__wish(),
            self,
        )
        self.analysis.released.connect(self.released)
        self.__set_rules()
        # the `<name>_changed` signals are what `SimpleProperty` synthesizes; the checker cannot see them
        analysis: Any = settings.analysis
        for signal in (
            analysis.redaction_enabled_changed,
            analysis.analyze_on_read_changed,
            analysis.redo_outdated_on_read_changed,
            analysis.detector_changed,
            analysis.rules_changed,
            analysis.show_detection_markers_changed,
        ):
            signal.connect(self.__follow)

    def close(self) -> None:
        """Ask for nothing more, and have what was found written, on a thread of its own: it can wait for the record's
        lock."""
        self.analysis.close()
        threading.Thread(target=self.__store.flush, name="roots-previews-flush", daemon=True).start()

    def __wish(self) -> AnalysisWish:
        """The steps the viewer waits for, as the settings are now."""
        settings = shared_reference_images_settings().analysis
        return self.__analyzer.steps.on_read(
            enabled=settings.analyze_on_read,
            redaction=settings.redaction_enabled,
            redo_outdated=settings.redo_outdated_on_read,
        )

    def __set_rules(self) -> None:
        """Draw what the settings say to now."""
        settings = shared_reference_images_settings().analysis
        self.redacting.rules = settings.rules if settings.redaction_enabled else None
        self.redacting.markers = settings.shows_detection_markers

    def __follow(self) -> None:
        """Take the settings as they have just become."""
        self.__set_rules()
        self.analysis.set_wish(self.__wish())
        self.released.emit()
