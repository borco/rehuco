"""Tests for images held back while they are tagged and redacted (#805): the mark in the grid, the lightbox and its
thumbnail row, and what releases them.

The packs and the sidecars are real files. The step is a stand-in, held where a test looks at what is up meanwhile.
"""

import zipfile
from collections.abc import Iterator
from pathlib import Path
from threading import Event
from types import ModuleType
from typing import Final
from unittest.mock import MagicMock

from PIL import Image
from PySide6.QtCore import QRect
from PySide6.QtGui import QColor, QPainter, QPalette
from PySide6.QtWidgets import QWidget
from pytest import fixture, mark, param
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.documents.content_images import ContentDisplayFlags, ContentImagesModel, ContentImagesView
from rehuco_agent.fields.widgets import ThumbnailLoader, image_lightbox, thumbnail_row
from rehuco_agent.fields.widgets.analyzing_mark import paint_analyzing_mark
from rehuco_agent.fields.widgets.image_lightbox import ImageLightbox
from rehuco_agent.fields.widgets.overlay_surface import OverlayMode
from rehuco_agent.fields.widgets.thumbnail_row import ThumbnailRow
from rehuco_core import (
    TAG_STEP,
    AnalysisStep,
    AnalysisSteps,
    ImageAnalyzer,
    ImageExtractor,
    PreviewStore,
    ServerGates,
    StepFindings,
    enumerate_content_images,
)

from rehuco_agent_tests.documents.content_images.conftest import png_bytes

pytestmark = mark.usefixtures("real_path_stat", "qapp")

WAIT_SECONDS: Final = 10.0
"""How long a test waits for another thread before it fails."""

NAMES: Final = ["a.png", "b.png"]
WORKING: Final = 60
"""The working image size."""


class Step:  # pylint: disable=too-few-public-methods
    """A stand-in step: waits until released, then fails if told to.

    :param version: its version.
    """

    def __init__(self, version: int = 1) -> None:
        self.released: Final = Event()
        self.fails = False
        self.runs: Final[list[int]] = []
        self.step: Final = AnalysisStep(TAG_STEP, version, self.__run)

    def __run(self, pixels: Image.Image) -> StepFindings:
        """Take an image.

        :param pixels: it.
        :returns: that nothing was found.
        """
        self.runs.append(pixels.width)
        assert self.released.wait(WAIT_SECONDS)
        if self.fails:
            raise ValueError("no")
        return StepFindings()


@fixture(name="step")
def fixture_step() -> Iterator[Step]:
    """The stand-in step, released as the test ends at the latest.

    :returns: it.
    """
    step = Step()
    yield step
    step.released.set()


@fixture(name="record")
def fixture_record(tmp_path: Path) -> Path:
    """A record of one pack of two images.

    :param tmp_path: where it is.
    :returns: its ``.rehu``.
    """
    with zipfile.ZipFile(tmp_path / "pack.zip", "w") as archive:
        for index, name in enumerate(NAMES):
            archive.writestr(name, png_bytes(200, 100) + bytes([index]))
    record = tmp_path / "info.rehu"
    record.write_text("{}", encoding="utf-8")
    return record


def model_of(step: AnalysisStep, on_read: bool = True) -> ContentImagesModel:
    """A model whose analyzer has one step.

    :param step: it.
    :param on_read: whether images are analyzed as they are shown.
    :returns: the model.
    """
    model = ContentImagesModel(
        extractor=ImageExtractor(ServerGates(), workers=2),
        analyzer=ImageAnalyzer(AnalysisSteps((step,)), workers=1),
    )
    model.set_analysis(enabled=on_read, redaction=False, redo_outdated=False)
    return model


def show(model: ContentImagesModel, record: Path, working_size: int | None = WORKING) -> None:
    """List a record's images in a model, as an enumeration does.

    :param model: the model.
    :param record: the record.
    :param working_size: the working image size, or ``None`` for a record nothing is kept of.
    """
    store = PreviewStore.of(record)
    store.load()
    model.set_entries(enumerate_content_images(record), record.parent, store, working_size)


def view_of(qtbot: QtBot, model: ContentImagesModel) -> ContentImagesView:
    """A shown grid over a model.

    :param qtbot: pytest-qt fixture.
    :param model: the model.
    :returns: it.
    """
    view = ContentImagesView(
        model, ThumbnailLoader(), min_height=100, max_height=200, flags=ContentDisplayFlags(banners=False)
    )
    qtbot.addWidget(view)
    view.resize(800, 400)
    view.show()
    qtbot.waitExposed(view)
    return view


@fixture(name="grid_marks")
def fixture_grid_marks(mocker: MockerFixture) -> MagicMock:
    """Every mark the grid paints.

    :param mocker: pytest-mock fixture.
    :returns: the stand-in.
    """
    return mocker.patch("rehuco_agent.documents.content_images.content_images_view.paint_analyzing_mark")


def painted_areas(mocker: MockerFixture, module: ModuleType) -> list[QRect]:
    """Where a module paints the mark from here on.

    Only the areas are kept. A spy would keep the painter too, and one a widget made itself would then outlive its
    paint event and crash the process when it is collected.

    :param mocker: pytest-mock fixture.
    :param module: who paints it.
    :returns: one area for each mark painted, filled as they are.
    """
    areas: list[QRect] = []

    def paint(painter: QPainter, area: QRect, color: QColor | QPalette.ColorRole, *max_size: int) -> None:
        areas.append(QRect(area))
        paint_analyzing_mark(painter, area, color, *max_size)

    mocker.patch.object(module, "paint_analyzing_mark", paint)
    return areas


def held(model: ContentImagesModel) -> list[bool]:
    """Which images are held back.

    :param model: the model.
    :returns: one answer for each.
    """
    source = model.source
    return [source.is_held(index) for index in range(len(source))]


def test_the_grid_shows_the_mark_while_an_image_is_analyzed(
    qtbot: QtBot, record: Path, step: Step, grid_marks: MagicMock
) -> None:
    """A cell carries the mark until its steps are over, and then shows its image.

    **Test steps:**

    * show a pack whose step waits
    * verify both cells are held and the mark is painted
    * release the step, and verify nothing is held and a repaint paints no mark
    """
    model = model_of(step.step)
    show(model, record)
    view = view_of(qtbot, model)

    qtbot.waitUntil(lambda: grid_marks.call_count >= 2)
    assert held(model) == [True, True]

    step.released.set()
    qtbot.waitUntil(lambda: held(model) == [False, False])
    grid_marks.reset_mock()
    view.viewport().repaint()

    grid_marks.assert_not_called()
    assert len(step.runs) == 2


@mark.parametrize(
    ("on_read", "version", "working_size"),
    [
        param(False, 1, WORKING, id="on read off"),
        param(True, 0, WORKING, id="a version 0 step"),
        param(True, 1, None, id="a record nothing is kept of"),
    ],
)
def test_an_image_nothing_is_to_be_done_to_shows_at_once(
    record: Path, on_read: bool, version: int, working_size: int | None
) -> None:
    """Nothing is held with analysis off, with a step that has nothing to run, or where nothing may be kept.

    **Test steps:**

    * show a pack each way
    * verify no image is held and the step did not run
    """
    step = Step(version)
    model = model_of(step.step, on_read)
    show(model, record, working_size)

    assert held(model) == [False, False]
    assert not step.runs


def test_a_failed_step_shows_the_image(qtbot: QtBot, record: Path, step: Step) -> None:
    """A step that fails never keeps an image hidden.

    **Test steps:**

    * show a pack whose step fails
    * verify both images are released, and stay so after being asked about anew
    """
    step.fails = True
    step.released.set()
    model = model_of(step.step)
    show(model, record)

    qtbot.waitUntil(lambda: held(model) == [False, False])
    model.withdraw_screen()

    assert held(model) == [False, False]


def test_an_unreadable_working_image_is_tried_again_when_reshown(
    qtbot: QtBot, mocker: MockerFixture, record: Path, step: Step
) -> None:
    """A working image out of reach for a moment releases its image, and is not remembered as a failure.

    **Test steps:**

    * extract the pack with analysis off, then have its working images unreadable and turn analysis on
    * verify the images are released without the step running
    * have them readable again and withdraw what is shown: verify they are held, analyzed and released
    """
    step.released.set()
    model = model_of(step.step, on_read=False)
    show(model, record)
    store = PreviewStore.of(record)
    qtbot.waitUntil(lambda: sum(scan.is_extracted for scan in store.scans().values()) == 2)
    unreadable = mocker.patch.object(PreviewStore, "working_image", return_value=None)

    model.set_analysis(enabled=True, redaction=False, redo_outdated=False)
    assert held(model) == [True, True]
    qtbot.waitUntil(lambda: held(model) == [False, False])
    assert not step.runs

    mocker.stop(unreadable)
    model.withdraw_screen()
    assert held(model) == [True, True]
    qtbot.waitUntil(lambda: held(model) == [False, False])
    assert len(step.runs) == 2


def test_turning_analysis_off_releases_what_is_held(qtbot: QtBot, record: Path, step: Step) -> None:
    """A change of the settings is heard by whoever shows the images.

    **Test steps:**

    * hold the images on a waiting step, then turn analysis off
    * verify the release is announced and nothing is held
    """
    model = model_of(step.step)
    show(model, record)
    assert held(model) == [True, True]

    with qtbot.waitSignal(model.released):
        model.set_analysis(enabled=False, redaction=False, redo_outdated=False)

    assert held(model) == [False, False]


def test_a_document_moving_to_the_front_asks_again(qtbot: QtBot, record: Path, step: Step) -> None:
    """A rank change and a withdrawal leave what is shown still to be done.

    **Test steps:**

    * hold the images on a waiting step, make the pack the active one and withdraw what is shown
    * verify the images are held still, and released once the step goes on
    """
    model = model_of(step.step)
    show(model, record)
    assert held(model) == [True, True]

    model.set_active(True)
    model.withdraw_screen()
    assert held(model) == [True, True]

    step.released.set()
    qtbot.waitUntil(lambda: held(model) == [False, False])


def test_the_lightbox_holds_its_picture_and_its_row_back(
    qtbot: QtBot, mocker: MockerFixture, record: Path, step: Step
) -> None:
    """The full view shows the mark, its thumbnail row too, and neither loads the image until it is released.

    **Test steps:**

    * open a held image in the lightbox, its row shown
    * verify the mark is painted on both and no full image was loaded
    * release the step, and verify the full image is loaded
    """
    viewer_marks = painted_areas(mocker, image_lightbox)
    row_marks = painted_areas(mocker, thumbnail_row)
    model = model_of(step.step)
    show(model, record)
    source = model.source
    load = mocker.spy(type(source), "load")
    document = QWidget()
    qtbot.addWidget(document)
    document.resize(800, 600)
    document.show()

    viewer = ImageLightbox(source, 0, OverlayMode.DOCUMENT_OVERLAY, document, strip_visible=True)
    viewer.reveal()
    qtbot.waitUntil(lambda: bool(viewer_marks) and bool(row_marks))
    load.assert_not_called()

    step.released.set()
    qtbot.waitUntil(lambda: any(call.args[2] is None for call in load.call_args_list))

    row = viewer.findChild(ThumbnailRow)
    assert row is not None
    qtbot.waitUntil(lambda: row.thumbnail(0) is not None)


def test_the_lightbox_follows_the_source_it_is_given(qtbot: QtBot, record: Path, step: Step) -> None:
    """A viewer re-pointed at another source hears that one, and holds what it holds.

    **Test steps:**

    * open a held image, then hand the viewer the same images again, then release the step
    * verify the release is taken without error and nothing is held
    """
    model = model_of(step.step)
    show(model, record)
    document = QWidget()
    qtbot.addWidget(document)
    document.show()
    viewer = ImageLightbox(model.source, 0, OverlayMode.DOCUMENT_OVERLAY, document)

    viewer.set_source(model.source)
    step.released.set()

    qtbot.waitUntil(lambda: held(model) == [False, False])
