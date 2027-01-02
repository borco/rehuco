"""Tests for the regions drawn over a reference pack's images (#325): in the grid, the lightbox and its thumbnail row,
as the settings are at the time.

The packs and the sidecars are real files, with regions a stand-in step finds.
"""

import io
import zipfile
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Final

from PIL import Image
from PySide6.QtCore import QRect, QSize
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QWidget
from pytest import fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.documents.content_images import (
    ArchiveImageSource,
    ContentDisplayFlags,
    ContentImagesModel,
    ContentImagesView,
)
from rehuco_agent.fields.widgets import ThumbnailLoader
from rehuco_agent.fields.widgets.detection_markers import MARKER_INSET, MARKER_SIZE, DetectionMarker
from rehuco_agent.fields.widgets.image_export import ImageExporter
from rehuco_agent.fields.widgets.image_lightbox import ImageLightbox
from rehuco_agent.fields.widgets.image_selector import PreviewLabel
from rehuco_agent.fields.widgets.image_source import PathImageSource, is_unredacted, redaction_of
from rehuco_agent.fields.widgets.overlay_surface import OverlayMode
from rehuco_agent.fields.widgets.redaction_effect import SOLID_COLOR, RedactionEffect
from rehuco_agent.fields.widgets.thumbnail_row import ThumbnailRow
from rehuco_agent.settings.redaction_rules import RedactionRules
from rehuco_core import (
    REDACT_STEP,
    AnalysisStep,
    AnalysisSteps,
    ArchiveCache,
    BlurBox,
    BlurClass,
    ImageAnalyzer,
    ImageExtractor,
    ImageMarks,
    PartRule,
    PreviewStore,
    RedactionLayer,
    RedactionLayers,
    RedactionMode,
    ServerGates,
    StepFindings,
    enumerate_content_images,
    scan_key,
)

pytestmark = mark.usefixtures("real_path_stat", "qapp")

SOLID: Final = RedactionRules(effect=RedactionEffect.SOLID)
"""Every part, filled: a pixel tells whether it was drawn over."""

PAPER: Final = "#ffffff"
"""The images' color."""

BOX: Final = BlurBox(BlurClass.FEMALE_NIPPLES, 0.5, 0.25, 0.25, 0.75, 0.75)
"""What the step finds in every image: its middle."""

type MakeModel = Callable[[], ContentImagesModel]


@fixture(name="record")
def fixture_record(tmp_path: Path) -> Path:
    """A record of one pack of two white images.

    :param tmp_path: where it is.
    :returns: its ``.rehu``.
    """
    with zipfile.ZipFile(tmp_path / "pack.zip", "w") as archive:
        for index, name in enumerate(("a.png", "b.png")):
            contents = io.BytesIO()
            Image.new("RGB", (200, 100 + 2 * index), PAPER).save(contents, "PNG")
            archive.writestr(name, contents.getvalue())
    record = tmp_path / "info.rehu"
    record.write_text("{}", encoding="utf-8")
    return record


@fixture(name="make_model")
def fixture_make_model(record: Path) -> MakeModel:
    """What lists the record's images in a new model, with a step that finds :data:`BOX` in each.

    :param record: the record.
    :returns: it.
    """

    def make() -> ContentImagesModel:
        step = AnalysisStep(REDACT_STEP, 1, lambda _pixels: StepFindings(blur_boxes=(BOX,)))
        model = ContentImagesModel(
            extractor=ImageExtractor(ServerGates(), workers=2),
            analyzer=ImageAnalyzer(AnalysisSteps((step,)), workers=1),
        )
        store = PreviewStore.of(record)
        store.load()
        model.set_entries(enumerate_content_images(record), record.parent, store, 60)
        return model

    return make


@fixture(name="model")
def fixture_model(qtbot: QtBot, make_model: MakeModel) -> ContentImagesModel:
    """The record's images, with their regions found and redaction still off.

    :param qtbot: pytest-qt fixture.
    :param make_model: what lists them.
    :returns: the model.
    """
    model = make_model()
    model.set_analysis(enabled=True, redaction=True, redo_outdated=False)
    source = model.source
    qtbot.waitUntil(lambda: not any(source.is_held(index) for index in range(len(source))))
    model.set_analysis(enabled=False, redaction=False, redo_outdated=False)
    return model


@fixture(name="view")
def fixture_view(qtbot: QtBot, model: ContentImagesModel) -> ContentImagesView:
    """A shown grid over the images.

    :param qtbot: pytest-qt fixture.
    :param model: the images.
    :returns: it.
    """
    view = ContentImagesView(
        model, ThumbnailLoader(), min_height=100, max_height=200, flags=ContentDisplayFlags(banners=False)
    )
    qtbot.addWidget(view)
    view.resize(900, 300)
    view.show()
    qtbot.waitExposed(view)
    return view


@fixture(name="document")
def fixture_document(qtbot: QtBot) -> QWidget:
    """A shown document for a lightbox to cover.

    :param qtbot: pytest-qt fixture.
    :returns: it.
    """
    document = QWidget()
    qtbot.addWidget(document)
    document.resize(800, 600)
    document.show()
    return document


def color_at(image: QImage, area: QRect, across: float) -> str:
    """The color at mid-height of an area.

    :param image: a picture of a widget.
    :param area: where in it an image is.
    :param across: how far across the area, from 0 to 1.
    :returns: the color's name.
    """
    return image.pixelColor(area.left() + round(area.width() * across), area.center().y()).name()


def grid_colors(view: ContentImagesView) -> tuple[str, str]:
    """The colors in the first cell: in its middle, and near its left edge.

    :param view: the grid.
    :returns: them.
    """
    picture = view.viewport().grab().toImage()
    height = next(y for y in range(picture.height() - 1, 0, -1) if picture.pixelColor(10, y).name() == PAPER)
    cell = QRect(0, 0, 2 * height, height)
    return color_at(picture, cell, 0.5), color_at(picture, cell, 0.1)


def lightbox_colors(viewer: ImageLightbox) -> tuple[str, str]:
    """The colors in a lightbox's picture: in its middle, and near its left edge.

    :param viewer: the lightbox.
    :returns: them.
    """
    preview = viewer.findChild(PreviewLabel)
    assert preview is not None
    picture = preview.pixmap().toImage()
    return color_at(picture, picture.rect(), 0.5), color_at(picture, picture.rect(), 0.1)


def test_the_grid_draws_over_the_regions_and_follows_the_rules(
    qtbot: QtBot, model: ContentImagesModel, view: ContentImagesView
) -> None:
    """The thumbnails are drawn over as soon as redaction is on, and shown as they are once it is off.

    **Test steps:**

    * show the images with redaction off, and verify the middle of the first is white
    * turn it on, and verify the middle is filled and the rest is not; raise the threshold over the region's
      probability, and verify it is white again
    * bring it back, and turn redaction off, and verify it is white
    """
    qtbot.waitUntil(lambda: PAPER in {view.viewport().grab().toImage().pixelColor(10, 10).name()})
    assert grid_colors(view) == (PAPER, PAPER)

    model.set_redaction(SOLID)
    assert grid_colors(view) == (SOLID_COLOR, PAPER)

    model.set_redaction(replace(SOLID, female_nipples=PartRule(threshold=51)))
    assert grid_colors(view) == (PAPER, PAPER)

    model.set_redaction(SOLID)
    model.set_redaction(None)
    assert grid_colors(view) == (PAPER, PAPER)


def test_an_open_lightbox_follows_the_rules_without_reading_the_image_again(
    mocker: MockerFixture, model: ContentImagesModel, document: QWidget
) -> None:
    """Turning redaction on or off changes the picture on screen, from the pixels it already has.

    **Test steps:**

    * open an image with redaction off, and verify it is shown as it is
    * turn redaction on, off and on again, and verify the picture each time and that the image was read once
    """
    load = mocker.spy(ArchiveImageSource, "load")
    viewer = ImageLightbox(model.source, 0, OverlayMode.DOCUMENT_OVERLAY, document, strip_visible=False)
    viewer.reveal()
    assert lightbox_colors(viewer) == (PAPER, PAPER)

    for rules, middle in ((SOLID, SOLID_COLOR), (None, PAPER), (SOLID, SOLID_COLOR)):
        model.set_redaction(rules)
        assert lightbox_colors(viewer) == (middle, PAPER)

    assert [call.args[2] for call in load.call_args_list] == [None]


def test_a_lightbox_steps_to_an_image_that_is_redacted_too(model: ContentImagesModel, document: QWidget) -> None:
    """The next image has its own regions drawn over.

    **Test steps:**

    * open the second image with redaction on, and verify it is drawn over
    """
    model.set_redaction(SOLID)

    viewer = ImageLightbox(model.source, 1, OverlayMode.DOCUMENT_OVERLAY, document, strip_visible=False)

    assert lightbox_colors(viewer) == (SOLID_COLOR, PAPER)


def test_a_lightbox_over_no_images_passes_a_change_of_the_rules(model: ContentImagesModel, document: QWidget) -> None:
    """There is no current image to draw over.

    **Test steps:**

    * open a lightbox over an empty listing, and turn redaction on
    * verify it still shows nothing
    """
    model.set_entries([], None)
    viewer = ImageLightbox(model.source, 0, OverlayMode.DOCUMENT_OVERLAY, document, strip_visible=False)

    model.set_redaction(SOLID)

    preview = viewer.findChild(PreviewLabel)
    assert preview is not None
    assert preview.pixmap().isNull()


def test_the_thumbnail_row_draws_over_the_regions(qtbot: QtBot, model: ContentImagesModel, document: QWidget) -> None:
    """The row under a redacted picture does not give it away, and its items keep their size.

    **Test steps:**

    * open an image with its row shown and redaction on
    * verify the row's thumbnail is drawn over, and is of the size of the one that is not
    """
    model.set_redaction(SOLID)
    viewer = ImageLightbox(model.source, 0, OverlayMode.DOCUMENT_OVERLAY, document, strip_visible=True)
    viewer.reveal()
    row = viewer.findChild(ThumbnailRow)
    assert row is not None
    qtbot.waitUntil(lambda: row.thumbnail(0) is not None)

    thumbnail, plain = row.thumbnail(0), row.cached_thumbnail(0)

    assert thumbnail is not None and plain is not None
    picture = thumbnail.toImage()
    assert (color_at(picture, picture.rect(), 0.5), color_at(picture, picture.rect(), 0.1)) == (SOLID_COLOR, PAPER)
    assert thumbnail.size() == plain.size() != QSize(0, 0)


def test_an_image_nobody_has_looked_at_is_shown_as_it_is(make_model: MakeModel, document: QWidget) -> None:
    """With nothing known of it there is nothing to draw, and it is not held back either.

    **Test steps:**

    * list the images with redaction on, on read off and no region found yet
    * verify none is held or redacted, and the lightbox shows the first as it is
    """
    model = make_model()
    model.set_redaction(SOLID)
    source = model.source

    assert [(source.is_held(index), source.redaction(index)) for index in range(2)] == [(False, None)] * 2
    viewer = ImageLightbox(source, 0, OverlayMode.DOCUMENT_OVERLAY, document, strip_visible=False)
    assert lightbox_colors(viewer) == (PAPER, PAPER)


def test_an_image_held_back_is_redacted_as_it_is_released(
    qtbot: QtBot, make_model: MakeModel, document: QWidget
) -> None:
    """The first picture of it on screen is drawn over already.

    **Test steps:**

    * open an image with redaction and on read on
    * verify every picture shown until it is analyzed is empty, and the one after it is drawn over
    """
    model = make_model()
    model.set_redaction(SOLID)
    model.set_analysis(enabled=True, redaction=True, redo_outdated=False)
    viewer = ImageLightbox(model.source, 0, OverlayMode.DOCUMENT_OVERLAY, document, strip_visible=False)
    preview = viewer.findChild(PreviewLabel)
    assert preview is not None
    assert preview.pixmap().isNull()

    qtbot.waitUntil(lambda: not preview.pixmap().isNull())

    assert lightbox_colors(viewer) == (SOLID_COLOR, PAPER)


def test_a_source_that_knows_no_regions_is_shown_as_it_is(record: Path, tmp_path: Path) -> None:
    """The Roots lightbox's source has no settings to follow yet, and a screenshot has no regions.

    **Test steps:**

    * make a source as the Roots lightbox does, and one over files
    * verify neither has anything to draw, nor anything that lacks a look
    """
    entries = enumerate_content_images(record)

    for source in (
        ArchiveImageSource(entries, ArchiveCache(None), record.parent),
        PathImageSource([tmp_path / "info01.png"]),
    ):
        assert redaction_of(source, 0) is None
        assert not is_unredacted(source, 0)


def test_an_image_taken_out_is_the_original(model: ContentImagesModel, tmp_path: Path) -> None:
    """A copy has the image's own bytes, whatever is drawn over it on screen.

    **Test steps:**

    * describe an image for a paste with redaction on
    * verify the staged file is byte-identical to the archive's, and the pixels are not drawn over
    """
    model.set_redaction(SOLID)
    source = model.source
    assert source.redaction(0) is not None

    mime = ImageExporter(tmp_path / "staged", lambda: "origin").mime_data(source, 0)

    assert mime is not None
    assert Path(mime.urls()[0].toLocalFile()).read_bytes() == source.read(0)
    picture = QImage(mime.imageData())
    assert color_at(picture, picture.rect(), 0.5) == PAPER


LEFT: Final = ((0.0, 0.25), (0.2, 0.25), (0.2, 0.75), (0.0, 0.75))
"""An outline drawn by hand at an image's left edge, away from :data:`BOX`."""

BY_HAND: Final = ImageMarks(
    mode=RedactionMode.MANUAL, layers=RedactionLayers(female_nipples=RedactionLayer(True, (LEFT,)))
)
"""An image on *Manual*, with that outline on its ticked layer."""


def mark_first(model: ContentImagesModel, marks: ImageMarks) -> None:
    """Give the first image marks.

    :param model: the images.
    :param marks: its marks.
    """
    model.set_marks({scan_key(model.entries[0]): marks})


def test_every_open_surface_follows_an_images_mode_without_reading_it_again(
    qtbot: QtBot, mocker: MockerFixture, model: ContentImagesModel, view: ContentImagesView, document: QWidget
) -> None:
    """A *Manual* image draws its layers and nothing found, and a skipped one nothing (#814).

    **Test steps:**

    * with redaction on, open a lightbox with its row beside the grid, and verify the found region is filled
    * make the image *Manual*, and verify each surface fills the drawn outline instead, whatever the threshold
    * skip it, and verify each shows it as it is
    * take the marks away, and verify the found region is filled again, and that the image was read once in full
    """
    load = mocker.spy(ArchiveImageSource, "load")
    qtbot.waitUntil(lambda: PAPER in {view.viewport().grab().toImage().pixelColor(10, 10).name()})
    model.set_redaction(SOLID)
    viewer = ImageLightbox(model.source, 0, OverlayMode.DOCUMENT_OVERLAY, document, strip_visible=True)
    viewer.reveal()
    row = viewer.findChild(ThumbnailRow)
    assert row is not None
    qtbot.waitUntil(lambda: row.thumbnail(0) is not None)

    def row_colors() -> tuple[str, str]:
        thumbnail = row.thumbnail(0)
        assert thumbnail is not None
        picture = thumbnail.toImage()
        return color_at(picture, picture.rect(), 0.5), color_at(picture, picture.rect(), 0.1)

    def shows(middle: str, left: str) -> None:
        assert grid_colors(view) == lightbox_colors(viewer) == row_colors() == (middle, left)

    shows(SOLID_COLOR, PAPER)

    mark_first(model, BY_HAND)
    shows(PAPER, SOLID_COLOR)

    model.set_redaction(replace(SOLID, female_nipples=PartRule(threshold=100)))
    shows(PAPER, SOLID_COLOR)

    model.set_redaction(SOLID)
    mark_first(model, replace(BY_HAND, skip=True))
    shows(PAPER, PAPER)

    model.set_marks({})
    shows(SOLID_COLOR, PAPER)
    assert [call.args[2] for call in load.call_args_list if call.args[2] is None] == [None]


def test_a_manual_image_taken_out_redacted_has_the_screens_outlines(model: ContentImagesModel, tmp_path: Path) -> None:
    """A copy is drawn over as the screen is (#814).

    **Test steps:**

    * with redaction of copies on, describe a *Manual* image for a paste
    * verify the drawn outline is filled and the found region is not
    """
    model.set_redaction(SOLID)
    mark_first(model, BY_HAND)

    mime = ImageExporter(tmp_path / "staged", lambda: "origin", redacts=lambda: True).mime_data(model.source, 0)

    assert mime is not None
    picture = QImage(mime.imageData())
    assert (color_at(picture, picture.rect(), 0.5), color_at(picture, picture.rect(), 0.1)) == (PAPER, SOLID_COLOR)


def test_a_skipped_image_is_never_held_back(make_model: MakeModel) -> None:
    """Nothing is drawn over it, so there is nothing to wait for (#814).

    **Test steps:**

    * list the images with redaction and on read on, none analyzed, the first skipped
    * verify only the second is held
    """
    model = make_model()
    model.set_redaction(SOLID)
    model.set_analysis(enabled=True, redaction=True, redo_outdated=False)
    mark_first(model, ImageMarks(skip=True))
    source = model.source

    assert [source.is_held(index) for index in range(2)] == [False, True]


def corner_colors(picture: QImage, image: QRect) -> str:
    """The color where an image's first marker is.

    :param picture: a picture of a widget.
    :param image: where in it the image is.
    :returns: its name.
    """
    middle = MARKER_INSET + MARKER_SIZE // 2
    return picture.pixelColor(image.left() + middle, image.top() + middle).name()


def grid_marker(view: ContentImagesView) -> str:
    """The color where the first cell's first marker is.

    :param view: the grid.
    :returns: its name.
    """
    return corner_colors(view.viewport().grab().toImage(), QRect(0, 0, 1, 1))


def test_the_grid_marks_what_was_found_and_follows_the_setting(
    qtbot: QtBot, model: ContentImagesModel, view: ContentImagesView
) -> None:
    """An open grid gets and loses its markers as the setting changes, whatever is redacted.

    **Test steps:**

    * show the images with markers off, and verify the corner of the first is white
    * turn markers on with a part switched off, and verify the marker is yellow all the same
    * turn them off, and verify the corner is white
    """
    qtbot.waitUntil(lambda: PAPER in {view.viewport().grab().toImage().pixelColor(30, 30).name()})
    model.set_redaction(SOLID)
    assert grid_marker(view) == PAPER

    with qtbot.waitSignal(model.released):
        model.set_redaction(replace(SOLID, female_nipples=PartRule(redacted=False)), markers=True)
    assert grid_marker(view) == DetectionMarker.YELLOW.value
    assert model.source.markers(1) == (DetectionMarker.YELLOW,)

    model.set_redaction(SOLID)
    assert grid_marker(view) == PAPER


def test_an_image_nobody_has_looked_at_has_no_marker(make_model: MakeModel) -> None:
    """A gray marker is for one looked at.

    **Test steps:**

    * list the images with markers on and no region found yet
    * verify neither has a marker
    """
    model = make_model()
    model.set_redaction(SOLID, markers=True)

    assert [model.source.markers(index) for index in range(2)] == [()] * 2


def test_the_thumbnail_row_marks_what_was_found(qtbot: QtBot, model: ContentImagesModel, document: QWidget) -> None:
    """The row under the maximized image carries the markers, and follows them being turned off.

    **Test steps:**

    * open an image with its row shown and markers on, and verify the first thumbnail's corner is yellow
    * turn markers off, and verify it is white
    """
    model.set_redaction(SOLID, markers=True)
    viewer = ImageLightbox(model.source, 0, OverlayMode.DOCUMENT_OVERLAY, document, strip_visible=True)
    viewer.reveal()
    row = viewer.findChild(ThumbnailRow)
    assert row is not None
    qtbot.waitUntil(lambda: row.thumbnail(0) is not None)

    def row_marker() -> str:
        area = row.visualRect(row.model().index(0, 0))
        return corner_colors(row.viewport().grab().toImage(), area)

    qtbot.waitUntil(lambda: row_marker() == DetectionMarker.YELLOW.value)

    model.set_redaction(SOLID)

    qtbot.waitUntil(lambda: row_marker() == PAPER)


def test_selecting_all_leaves_out_what_nobody_has_looked_at(
    qtbot: QtBot, make_model: MakeModel, mocker: MockerFixture
) -> None:
    """With redaction on, an image that was not scanned may show what is to be redacted; with it off, every image is
    selected (#817).

    **Test steps:**

    * have one of two images scanned, and select all with redaction on, with nothing said to be redacted, and off
    * verify what is selected and what the status line says
    * have none scanned, and verify nothing is selected
    """
    model = make_model()
    model.set_analysis(enabled=True, redaction=True, redo_outdated=False)
    source = model.source
    qtbot.waitUntil(lambda: not source.is_held(1))
    model.set_analysis(enabled=False, redaction=False, redo_outdated=False)
    view = ContentImagesView(
        model, ThumbnailLoader(), min_height=100, max_height=200, flags=ContentDisplayFlags(banners=False)
    )
    qtbot.addWidget(view)
    view.resize(900, 300)
    view.show()
    qtbot.waitUntil(lambda: view.layout_table is not None)
    said: list[str] = []
    view.status_changed.connect(said.append)

    model.set_redaction(SOLID)
    view.select_all()
    assert view.selection == (1,)
    assert said[-1] == "Left out 1 image still to be redacted"

    off = PartRule(redacted=False)
    for rules in (RedactionRules(off, off, off), None):
        view.set_selected(None)
        model.set_redaction(rules)
        view.select_all()
        assert view.selection == (0, 1)
        assert said[-1] == "pack.zip/a.png"

    mocker.patch("rehuco_agent.documents.content_images.content_images_view.is_unredacted", return_value=True)
    view.select_all()
    assert not view.selection
    assert said[-1] == "Left out 2 images still to be redacted"
