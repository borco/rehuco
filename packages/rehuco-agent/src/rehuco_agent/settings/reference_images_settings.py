"""Which archive entries count as a reference-images resource's content ([[data-model#image-meanings]], #222), and how
large a working image a scan makes of each ([[reference-images#scan-sidecar]], #323).

`rehuco_core.rehu_content_images.enumerate_content_images` takes the recognized image extensions as a
parameter rather than reading a constant, so this is where that set comes from: one editable list, shown
as a block on the `Images` settings page. A pack in a format the shipped set omits (``.bmp``,
``.tif``, ``.tga``, ``.psd``) is a preference change rather than a rebuild. Readers ask
:attr:`ReferenceImagesSettings.content_image_extensions` and never read the stored list directly -- one
naming nothing resolves to :data:`~rehuco_core.CONTENT_IMAGE_EXTENSIONS`, so a list left empty never makes
every reference-images resource count zero images.

A plain ``@dataclass``, unlike `ImageViewerSettings`: that one earns ``SimpleProperty`` because applying it
visibly resizes strips already on screen, whereas these are read only when an enumeration or a scan starts, so there
is nothing to watch it change. Same shape as `ExcludedFilesSettings`, and for the same reason. The settings of
tagging and redaction do change what is on screen, so they are `AnalysisSettings`, a ``QObject`` held by it
([[reference-images#analysis-on-read]], #805).
"""

from dataclasses import dataclass, field
from functools import lru_cache
from typing import Final, cast

from borco_pyside.core import SimpleProperty
from PySide6.QtCore import QObject, QSettings
from rehuco_core import (
    CONTENT_IMAGE_EXTENSIONS,
    DEFAULT_WORKING_IMAGE_SIZE,
    MAX_WORKING_IMAGE_SIZE,
    MIN_WORKING_IMAGE_SIZE,
)

from .detector_choice import DetectorChoice
from .extension_lists import normalize_extensions as normalize_extension_list
from .persistent_settings import persistent_settings, read_stored_strings
from .redaction_rules import RedactionRules

GROUP: Final = "reference_images"
EXTENSIONS_KEY: Final = "extensions"
WORKING_IMAGE_SIZE_KEY: Final = "working_image_size"
REDACTION_ENABLED_KEY: Final = "redaction_enabled"
ANALYZE_ON_READ_KEY: Final = "analyze_on_read"
REDO_OUTDATED_ON_READ_KEY: Final = "redo_outdated_on_read"
DETECTOR_KEY: Final = "redaction_detector"
REDACT_EXPORTS_KEY: Final = "redact_exports"
SHOW_DETECTION_MARKERS_KEY: Final = "show_detection_markers"


def normalize_extensions(values: object) -> tuple[str, ...]:
    """Normalize an extension list into the form the enumeration matches against.

    The shared extension-list rule (:func:`~rehuco_agent.settings.extension_lists.normalize_extensions`)
    under this section's own fallback: a list holding no usable entry at all resolves to
    :data:`~rehuco_core.CONTENT_IMAGE_EXTENSIONS`, since a list left empty must not silently make every
    reference-images resource count zero images.

    :param values: the entries as edited or as stored.
    :returns: the recognized extensions, lower-cased and dot-prefixed, in the order first seen, or the
        shipped set when ``values`` names none.
    """
    return normalize_extension_list(values, CONTENT_IMAGE_EXTENSIONS)


def read_extensions(value: object) -> tuple[str, ...]:
    """Coerce the stored value into the entry list it was saved as.

    Reading the stored shape at all -- including the ini backend's habit of handing a single-element
    list back as a bare string -- is
    :func:`~rehuco_agent.settings.persistent_settings.read_stored_strings`'s job; all this adds is
    dropping a blank entry, which is a row the editor would show as nothing.

    :param value: the raw stored value.
    :returns: the entries, otherwise as typed.
    """
    return tuple(entry for entry in read_stored_strings(value) if entry)


def read_working_image_size(value: object) -> int:
    """Coerce a stored working image size into the range the page offers.

    :param value: the raw stored value.
    :returns: pixels, clamped to :data:`~rehuco_core.MIN_WORKING_IMAGE_SIZE`--
        :data:`~rehuco_core.MAX_WORKING_IMAGE_SIZE`, or the default when the stored value is not a number at all.
    """
    try:
        size = int(cast(int, value))
    except TypeError, ValueError:
        return DEFAULT_WORKING_IMAGE_SIZE
    return max(MIN_WORKING_IMAGE_SIZE, min(MAX_WORKING_IMAGE_SIZE, size))


class AnalysisSettings(QObject):
    """Whether images are redacted, how and with which detector, and what a viewer has done to them as it shows them.
    All of it is off on a fresh install; turning redaction on redacts every part. Open Content Images docks follow a
    change.

    :param parent: optional Qt parent.
    """

    redaction_enabled = SimpleProperty(False)
    """Whether redaction is on: its step is wanted, and what it found is drawn over, only then."""

    rules = SimpleProperty(RedactionRules())
    """Which parts are redacted, and with what effect (#325)."""

    redact_exports = SimpleProperty(False)
    """Whether an image copied or dragged out is redacted too (#812); it counts only while redaction is on."""

    show_detection_markers = SimpleProperty(False)
    """Whether a thumbnail carries a marker for what the detector found in its image (#813); it counts only while
    redaction is on."""

    analyze_on_read = SimpleProperty(False)
    """Whether an image lacking a wanted step is tagged and redacted as it is shown, and held back until it is."""

    redo_outdated_on_read = SimpleProperty(False)
    """Whether a result made by an older version of a step, or with another model, is made again as its image is
    shown."""

    detector = SimpleProperty("")
    """What finds the regions to redact, as :class:`~rehuco_agent.settings.detector_choice.DetectorChoice` writes it;
    empty for nothing (#324)."""

    @property
    def exports_redacted(self) -> bool:
        """Whether what is copied or dragged out is redacted now."""
        return bool(self.redaction_enabled and self.redact_exports)

    @property
    def shows_detection_markers(self) -> bool:
        """Whether thumbnails carry their markers now."""
        return bool(self.redaction_enabled and self.show_detection_markers)

    def load(self, settings: QSettings) -> None:
        """Replace all of them with what's in persistent storage, inside the group the caller opened.

        :param settings: the ``QSettings`` to read from.
        """
        self.redaction_enabled = cast(bool, settings.value(REDACTION_ENABLED_KEY, False, type=bool))
        self.redact_exports = cast(bool, settings.value(REDACT_EXPORTS_KEY, False, type=bool))
        self.show_detection_markers = cast(bool, settings.value(SHOW_DETECTION_MARKERS_KEY, False, type=bool))
        self.analyze_on_read = cast(bool, settings.value(ANALYZE_ON_READ_KEY, False, type=bool))
        self.redo_outdated_on_read = cast(bool, settings.value(REDO_OUTDATED_ON_READ_KEY, False, type=bool))
        self.detector = DetectorChoice.parse(cast(str, settings.value(DETECTOR_KEY, "", type=str))).text
        self.rules = RedactionRules.load(settings)

    def save(self, settings: QSettings) -> None:
        """Save all of them, inside the group the caller opened.

        :param settings: the ``QSettings`` to write to.
        """
        settings.setValue(REDACTION_ENABLED_KEY, self.redaction_enabled)
        settings.setValue(REDACT_EXPORTS_KEY, self.redact_exports)
        settings.setValue(SHOW_DETECTION_MARKERS_KEY, self.show_detection_markers)
        settings.setValue(ANALYZE_ON_READ_KEY, self.analyze_on_read)
        settings.setValue(REDO_OUTDATED_ON_READ_KEY, self.redo_outdated_on_read)
        settings.setValue(DETECTOR_KEY, self.detector)
        self.rules.save(settings)


@dataclass
class ReferenceImagesSettings:
    """The reference-images plugin's own settings: which entries count as content images, and how large a scan's
    working images are.

    The extensions are stored as the page left them; what everything else consumes is
    :attr:`content_image_extensions`, the set they resolve to.
    """

    extensions: tuple[str, ...] = field(default_factory=tuple)
    """The recognized image extensions as stored -- empty on a fresh install, where the effective set is
    the shipped one rather than nothing."""

    working_image_size: int = DEFAULT_WORKING_IMAGE_SIZE
    """How long the long edge of a scan's working images may be, in pixels. Read as a scan is asked for: one made at
    another size is made again by the next scan of its resource."""

    analysis: AnalysisSettings = field(default_factory=AnalysisSettings)
    """Redaction, and tagging and redaction on read."""

    @property
    def content_image_extensions(self) -> tuple[str, ...]:
        """The effective extension set the content-image enumeration is handed
        ([[data-model#resource-scoping]]): :attr:`extensions` normalized, falling back to
        :data:`~rehuco_core.CONTENT_IMAGE_EXTENSIONS` when it names nothing usable
        (:func:`normalize_extensions`)."""
        return normalize_extensions(self.extensions)

    def load(self, settings: QSettings) -> None:
        """Replace all of them with what's in persistent storage.

        A never-saved, empty or unreadable list comes back as no entries, which resolves to the shipped
        set rather than to no recognized formats at all (:func:`read_extensions`).

        :param settings: the ``QSettings`` to read from.
        """
        settings.beginGroup(GROUP)
        self.extensions = read_extensions(settings.value(EXTENSIONS_KEY))
        self.working_image_size = read_working_image_size(settings.value(WORKING_IMAGE_SIZE_KEY))
        self.analysis.load(settings)
        settings.endGroup()

    def save(self, settings: QSettings) -> None:
        """Save all of them to persistent storage, the extensions as a list the ini backend can round-trip.

        :param settings: the ``QSettings`` to write to.
        """
        settings.beginGroup(GROUP)
        settings.setValue(EXTENSIONS_KEY, list(self.extensions))
        settings.setValue(WORKING_IMAGE_SIZE_KEY, self.working_image_size)
        self.analysis.save(settings)
        settings.endGroup()


@lru_cache(maxsize=1)
def shared_reference_images_settings() -> ReferenceImagesSettings:
    """The single, process-wide `ReferenceImagesSettings` instance, loaded from persistent storage on
    first call -- the same shape, and for the same reason, as
    :func:`~rehuco_agent.settings.identity_settings.shared_identity_settings`: the settings page's Save
    must be what the next enumeration reads, not a disconnected per-reader copy.

    :returns: the shared instance.
    """
    settings = ReferenceImagesSettings()
    settings.load(persistent_settings())
    return settings
