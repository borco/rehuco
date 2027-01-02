"""Tests for the Roots view's lightbox under the redaction settings (#812): images of a record held back and drawn
over as a document's are, and copies of them.

The packs, the pictures and the sidecars are real files, with regions a stand-in step finds.
"""

import io
import zipfile
from collections.abc import Iterator
from pathlib import Path
from threading import Event
from typing import Final

from PIL import Image
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QGuiApplication, QImage
from PySide6.QtWidgets import QWidget
from pytest import LogCaptureFixture, fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.fields.widgets import ImageLightbox
from rehuco_agent.fields.widgets.detection_markers import DetectionMarker
from rehuco_agent.fields.widgets.image_selector import PreviewLabel
from rehuco_agent.fields.widgets.image_source import is_held, is_unredacted, markers_of, redaction_of
from rehuco_agent.fields.widgets.redaction_effect import SOLID_COLOR, Redaction, RedactionEffect
from rehuco_agent.fields.widgets.thumbnail_row import ThumbnailRow
from rehuco_agent.rehuco.roots_lightbox import ImagesOwner, RootsLightbox
from rehuco_agent.settings.redaction_rules import RedactionRules
from rehuco_agent.settings.reference_images_settings import AnalysisSettings, shared_reference_images_settings
from rehuco_core import (
    REDACT_STEP,
    AnalysisStep,
    AnalysisSteps,
    BlurBox,
    BlurClass,
    ImageAnalyzer,
    ImageExtractor,
    ImageMarks,
    PreviewStore,
    RedactionLayer,
    RedactionLayers,
    RedactionMode,
    RehuDocument,
    RenameCoordinator,
    ServerGates,
    StepFindings,
    list_archive_images,
    parse_staged_name,
    scan_key,
    set_image_marks,
)

pytestmark = mark.usefixtures("real_path_stat", "qapp")

WAIT_SECONDS: Final = 10.0
WAIT_TIMEOUT_MS: Final = 10_000

PAPER: Final = "#ffffff"
"""The images' color."""

BOX: Final = BlurBox(BlurClass.FEMALE_NIPPLES, 0.9, 0.25, 0.25, 0.75, 0.75)
"""What the step finds in every image: its middle."""


class Step:  # pylint: disable=too-few-public-methods
    """A stand-in redaction step that waits until released, then finds :data:`BOX`."""

    def __init__(self) -> None:
        self.released: Final = Event()
        self.step: Final = AnalysisStep(REDACT_STEP, 1, self.__run)

    def __run(self, _pixels: Image.Image) -> StepFindings:
        """Take an image.

        :returns: the box.
        """
        assert self.released.wait(WAIT_SECONDS)
        return StepFindings(blur_boxes=(BOX,))


@fixture(name="step")
def fixture_step() -> Iterator[Step]:
    """The stand-in step, released as the test ends at the latest.

    :returns: it.
    """
    step = Step()
    yield step
    step.released.set()


@fixture(name="analysis")
def fixture_analysis() -> AnalysisSettings:
    """The app's redaction settings, on, with images analyzed as they are shown and regions filled.

    :returns: them.
    """
    analysis = shared_reference_images_settings().analysis
    analysis.rules = RedactionRules(effect=RedactionEffect.SOLID)
    analysis.analyze_on_read = True
    analysis.redaction_enabled = True
    return analysis


def png(width: int = 200, height: int = 100) -> bytes:
    """A white picture.

    :param width: its width.
    :param height: its height.
    :returns: its bytes.
    """
    contents = io.BytesIO()
    Image.new("RGB", (width, height), PAPER).save(contents, "PNG")
    return contents.getvalue()


@fixture(name="record")
def fixture_record(tmp_path: Path) -> Path:
    """A record with a pack, two loose pictures and a screenshot.

    :param tmp_path: where it is.
    :returns: its ``.rehu``.
    """
    with zipfile.ZipFile(tmp_path / "pack.zip", "w") as archive:
        archive.writestr("a.png", png())
        archive.writestr("b.png", png(height=102))
    (tmp_path / "loose.png").write_bytes(png(height=104))
    (tmp_path / "info00.png").write_bytes(png(height=106))
    record = tmp_path / "info.rehu"
    record.write_text("{}", encoding="utf-8")
    return record


@fixture(name="host")
def fixture_host(qtbot: QtBot) -> QWidget:
    """A shown widget for the viewer to cover.

    :param qtbot: pytest-qt fixture.
    :returns: it.
    """
    host = QWidget()
    qtbot.addWidget(host)
    host.resize(800, 600)
    host.show()
    return host


@fixture(name="lightbox")
def fixture_lightbox(host: QWidget, step: Step) -> RootsLightbox:
    """The lightbox over the host, with the stand-in step.

    :param host: the widget it covers.
    :param step: the step.
    :returns: the lightbox.
    """
    return RootsLightbox(
        host,
        RenameCoordinator(),
        extractor=ImageExtractor(ServerGates(), workers=2),
        analyzer=ImageAnalyzer(AnalysisSteps((step.step,)), workers=1),
    )


def owner(record: Path) -> ImagesOwner:
    """The record's images' owner.

    :param record: the record.
    :returns: it.
    """
    return ImagesOwner("pack", record.parent, record=record)


def opened(qtbot: QtBot, lightbox: RootsLightbox) -> ImageLightbox:
    """The viewer, once it is up.

    :param qtbot: pytest-qt fixture.
    :param lightbox: the lightbox.
    :returns: the viewer.
    """
    qtbot.waitUntil(lambda: lightbox.viewer is not None, timeout=WAIT_TIMEOUT_MS)
    viewer = lightbox.viewer
    assert viewer is not None
    return viewer


def middle_color(viewer: ImageLightbox) -> str | None:
    """The color in the middle of the picture on screen.

    :param viewer: the viewer.
    :returns: its name, or ``None`` with no picture up.
    """
    preview = viewer.findChild(PreviewLabel)
    assert preview is not None
    if preview.pixmap().isNull():
        return None
    picture = preview.pixmap().toImage()
    return picture.pixelColor(QRect(0, 0, picture.width(), picture.height()).center()).name()


def test_a_packs_images_are_held_back_and_then_redacted(
    qtbot: QtBot, record: Path, lightbox: RootsLightbox, step: Step, analysis: AnalysisSettings
) -> None:
    """The viewer and its thumbnail row wait for the step, then draw over what it found.

    **Test steps:**

    * open the pack of a record with redaction on, the step not finished
    * verify the image is held and no picture is up
    * let the step finish, and verify the picture's middle is filled, and the row's thumbnail too
    """
    del analysis
    lightbox.open_archive(record.parent / "pack.zip", owner(record))
    viewer = opened(qtbot, lightbox)

    assert is_held(viewer.source, 0)
    assert middle_color(viewer) is None

    step.released.set()

    qtbot.waitUntil(lambda: middle_color(viewer) == SOLID_COLOR, timeout=WAIT_TIMEOUT_MS)
    row = viewer.findChild(ThumbnailRow)
    assert row is not None

    def thumbnail_color() -> str | None:
        thumbnail = row.thumbnail(0)
        if thumbnail is None:
            return None
        image = thumbnail.toImage()
        return image.pixelColor(image.rect().center()).name()

    qtbot.waitUntil(lambda: thumbnail_color() == SOLID_COLOR, timeout=WAIT_TIMEOUT_MS)


def test_with_redaction_off_a_packs_images_show_at_once_and_follow_the_setting(
    qtbot: QtBot, record: Path, lightbox: RootsLightbox, step: Step, analysis: AnalysisSettings
) -> None:
    """Nothing is held with redaction off, and an open viewer follows it being turned on.

    **Test steps:**

    * open the pack with redaction off, and verify the original is up
    * turn redaction on, and verify the viewer redacts it once the step has run
    """
    analysis.redaction_enabled = False
    step.released.set()

    lightbox.open_archive(record.parent / "pack.zip", owner(record))
    viewer = opened(qtbot, lightbox)

    assert not is_held(viewer.source, 0)
    assert middle_color(viewer) == PAPER

    analysis.redaction_enabled = True

    qtbot.waitUntil(lambda: middle_color(viewer) == SOLID_COLOR, timeout=WAIT_TIMEOUT_MS)


def test_loose_images_of_a_record_are_redacted_and_its_screenshot_is_not(
    qtbot: QtBot, record: Path, lightbox: RootsLightbox, step: Step, analysis: AnalysisSettings
) -> None:
    """Only the record's content is held and drawn over.

    **Test steps:**

    * open a loose picture and a screenshot beside it, the step already finished
    * verify the content picture is redacted and the screenshot is neither held nor redacted
    * turn the detection markers on, and verify only the content picture has one (#813)
    """
    del analysis
    step.released.set()
    images = [record.parent / "loose.png", record.parent / "info00.png"]

    lightbox.open_images(images, 0, owner(record))
    viewer = opened(qtbot, lightbox)

    qtbot.waitUntil(lambda: middle_color(viewer) == SOLID_COLOR, timeout=WAIT_TIMEOUT_MS)
    assert not is_held(viewer.source, 1)
    assert redaction_of(viewer.source, 1) is None

    shared_reference_images_settings().analysis.show_detection_markers = True

    assert [markers_of(viewer.source, index) for index in range(2)] == [(DetectionMarker.YELLOW,), ()]


def test_a_records_store_that_cannot_be_read_still_shows_the_images(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    qtbot: QtBot,
    mocker: MockerFixture,
    record: Path,
    lightbox: RootsLightbox,
    analysis: AnalysisSettings,
    caplog: LogCaptureFixture,
) -> None:
    """A failure to read what is stored costs the redaction, never the viewer.

    **Test steps:**

    * open a record's loose picture with its store failing to load
    * verify the viewer is up with the original, nothing held, and the failure logged
    """
    del analysis
    mocker.patch.object(PreviewStore, "load", side_effect=RuntimeError("no"))

    lightbox.open_images([record.parent / "loose.png"], 0, owner(record))
    viewer = opened(qtbot, lightbox)

    assert not is_held(viewer.source, 0)
    assert middle_color(viewer) == PAPER
    assert "failed" in caplog.text


def test_images_of_no_record_are_shown_at_once_as_they_are(
    record: Path, lightbox: RootsLightbox, analysis: AnalysisSettings
) -> None:
    """With nowhere to keep what a detector finds, nothing waits.

    **Test steps:**

    * open a loose picture with no record, redaction on
    * verify the viewer is up at once, with nothing held and the original shown
    """
    del analysis
    lightbox.open_images([record.parent / "loose.png"], 0)
    viewer = lightbox.viewer

    assert viewer is not None
    assert not is_held(viewer.source, 0)
    assert middle_color(viewer) == PAPER


def test_a_held_image_is_not_copied_and_a_redacted_one_is_copied_redacted(
    qtbot: QtBot, record: Path, lightbox: RootsLightbox, step: Step, analysis: AnalysisSettings
) -> None:
    """With redaction of copies on, no original leaves.

    **Test steps:**

    * open the pack with the step not finished, press Ctrl+C, and verify the clipboard is untouched
    * let it finish, press Ctrl+C again, and verify a marked file of redacted pixels and the pixels themselves
    """
    analysis.redact_exports = True
    clipboard = QGuiApplication.clipboard()
    clipboard.setText("before")

    lightbox.open_archive(record.parent / "pack.zip", owner(record))
    viewer = opened(qtbot, lightbox)
    qtbot.keyClick(viewer, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)

    assert clipboard.text() == "before"

    step.released.set()
    qtbot.waitUntil(lambda: middle_color(viewer) == SOLID_COLOR, timeout=WAIT_TIMEOUT_MS)
    qtbot.keyClick(viewer, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)

    mime = clipboard.mimeData()
    path = Path(mime.urls()[0].toLocalFile())
    name = parse_staged_name(path.name)
    assert name is not None and name.redacted and name.path == "pack.zip/a.png"
    for image in (QImage(str(path)), mime.imageData()):
        assert isinstance(image, QImage)
        assert image.pixelColor(image.rect().center()).name() == SOLID_COLOR


def test_an_image_nobody_has_looked_at_is_not_copied(
    qtbot: QtBot, record: Path, lightbox: RootsLightbox, step: Step, analysis: AnalysisSettings
) -> None:
    """Shown as it is with *Tag and redact on read* off, it may show what is to be redacted (#817).

    **Test steps:**

    * with that off and redaction of copies on, open the pack and press Ctrl+C
    * verify the clipboard is untouched
    * turn redaction of copies off, press Ctrl+C, and verify the original is copied
    """
    del step
    analysis.redact_exports = True
    analysis.analyze_on_read = False
    clipboard = QGuiApplication.clipboard()
    clipboard.setText("before")

    lightbox.open_archive(record.parent / "pack.zip", owner(record))
    viewer = opened(qtbot, lightbox)
    qtbot.waitUntil(lambda: middle_color(viewer) is not None, timeout=WAIT_TIMEOUT_MS)
    qtbot.keyClick(viewer, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    assert clipboard.text() == "before"

    analysis.redact_exports = False
    qtbot.keyClick(viewer, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    assert clipboard.mimeData().hasUrls()


def test_of_loose_images_only_a_records_content_lacks_a_look(
    qtbot: QtBot, record: Path, lightbox: RootsLightbox, step: Step, analysis: AnalysisSettings
) -> None:
    """A screenshot beside it is not redacted, so it is never left out of a copy (#817).

    **Test steps:**

    * with *Tag and redact on read* off, open a loose picture and a screenshot beside it
    * verify only the content picture is said to lack a look, and with redaction off, neither
    """
    del step
    analysis.analyze_on_read = False
    lightbox.open_images([record.parent / "loose.png", record.parent / "info00.png"], 0, owner(record))
    viewer = opened(qtbot, lightbox)

    assert [is_unredacted(viewer.source, index) for index in range(2)] == [True, False]

    analysis.redaction_enabled = False
    assert not is_unredacted(viewer.source, 0)


def test_what_the_record_says_of_an_image_by_hand_counts_here_too(
    qtbot: QtBot, record: Path, lightbox: RootsLightbox, step: Step, analysis: AnalysisSettings
) -> None:
    """A skipped image is neither held nor redacted, and a *Manual* one draws its layers (#814).

    **Test steps:**

    * have the record skip the pack's first image and give the second a hand-drawn layer
    * open the pack with the step not finished, and verify the first is not held and shown as it is
    * let the step finish, and verify the second draws the layer's outline and not the found region
    """
    del analysis
    left = ((0.0, 0.25), (0.2, 0.25), (0.2, 0.75), (0.0, 0.75))
    layers = RedactionLayers(female_nipples=RedactionLayer(True, (left,)))
    first, second = (scan_key(entry) for entry in list_archive_images(record.parent / "pack.zip", (".png",)))
    document = RehuDocument({"type": "ReferenceImages", "sources": [{"title": "pack"}]}, record)
    set_image_marks(
        document, {first: ImageMarks(skip=True), second: ImageMarks(mode=RedactionMode.MANUAL, layers=layers)}
    )
    document.save()

    lightbox.open_archive(record.parent / "pack.zip", owner(record))
    viewer = opened(qtbot, lightbox)

    assert not is_held(viewer.source, 0)
    assert redaction_of(viewer.source, 0) is None
    qtbot.waitUntil(lambda: middle_color(viewer) == PAPER, timeout=WAIT_TIMEOUT_MS)

    step.released.set()
    qtbot.waitUntil(lambda: not is_held(viewer.source, 1), timeout=WAIT_TIMEOUT_MS)

    assert redaction_of(viewer.source, 1) == Redaction(((left,),), RedactionEffect.SOLID)
