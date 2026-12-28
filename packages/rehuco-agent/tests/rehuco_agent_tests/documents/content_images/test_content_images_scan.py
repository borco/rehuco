"""Tests for the Content Images dock over an image scan (#323): laid out from the stored sizes, drawn from the working
images, and brought up to date as a scan stops.

The archive is the conftest's fake one; the scan is a real sidecar in ``tmp_path``.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Final

from PySide6.QtCore import QRect, QSize
from PySide6.QtGui import QAction, QContextMenuEvent
from PySide6.QtWidgets import QApplication, QMenu, QToolBar
from pytest import MonkeyPatch, fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.documents.content_images import (
    ArchiveCache,
    ArchiveImageSource,
    ContentImagesModel,
    ContentImagesPanel,
    ContentImagesView,
)
from rehuco_agent.documents.content_images import content_images_model as model_module
from rehuco_agent.documents.content_images.scan_reader import ScanReader
from rehuco_agent.fields.widgets import ThumbnailLoader
from rehuco_core import ContentImageEntry, ScannedImage, ScanSidecar, scan_key, scan_sidecar_path
from rehuco_core.image_scanning import scan_image

from rehuco_agent_tests.documents.content_images.conftest import PACK, TALL, WIDE, entry, png_bytes

pytestmark = mark.usefixtures("real_path_stat")

ENTRIES: Final = [entry(PACK, "a.png", WIDE), entry(PACK, "b.png", TALL)]
STORED: Final = 60
"""The size the working images are made at: a wide one is 60 by 30, a tall one 30 by 60."""


class RecordingMenu(QMenu):
    """A menu that records what it was asked to show instead of running a modal loop."""

    shown: list[list[QAction]] = []

    def exec(self, *_args: object) -> None:  # type: ignore[override]
        """Record the menu's actions."""
        RecordingMenu.shown.append(self.actions())


def scan(record: Path, *images: ContentImageEntry) -> None:
    """Write what a scan of some images leaves beside a record.

    :param record: the record.
    :param images: the images.
    """
    with ScanSidecar.open_to_write(scan_sidecar_path(record)) as sidecar:
        sidecar.write(
            [scan_image(scan_key(one), png_bytes(one.size // 1000, one.size % 1000), STORED) for one in images]
        )


def reader_over(record: Path) -> ScanReader:
    """The reader an enumeration of ``record`` hands over.

    :param record: the record.
    :returns: the reader.
    """
    return ScanReader(record, ScanReader.read_rows(record, None))


@fixture(name="record")
def fixture_record(tmp_path: Path) -> Path:
    """A record with no scan yet.

    :param tmp_path: where it is.
    :returns: the ``.rehu``, itself not there.
    """
    return tmp_path / "info.rehu"


# region the source


def source_over(record: Path) -> ArchiveImageSource:
    """The image source over both images and the record's scan.

    :param record: the record.
    :returns: the source.
    """
    return ArchiveImageSource(ENTRIES, ArchiveCache(), record.parent, reader_over(record))


@mark.usefixtures("archive")
def test_a_thumbnail_comes_from_the_working_image_and_the_full_size_from_the_original(
    record: Path, mocker: MockerFixture
) -> None:
    """The original is read only where the working image is too small, and always for the full size.

    **Test steps:**

    * scan both images, then load the first at 30 pixels, at 40, and at full size
    * verify the first read no archive, and the other two did
    """
    scan(record, *ENTRIES)
    source = source_over(record)
    read = mocker.spy(ArchiveCache, "read")

    assert source.load(0, 30).size() == QSize(60, 30)
    read.assert_not_called()

    assert source.load(0, 40).size() == QSize(80, 40)
    assert source.load(0, None).size() == QSize(*WIDE)
    assert read.call_count == 2


def test_a_thumbnail_of_an_image_that_cannot_be_read_comes_from_its_working_image(
    record: Path, mocker: MockerFixture
) -> None:
    """With the archive gone the grid still shows its images, smaller than asked if need be; the full size does not
    pass a small copy off as the image.

    **Test steps:**

    * scan both images and make every archive read fail
    * load the first at 40 pixels and at full size
    * verify its working image, then nothing
    """
    scan(record, *ENTRIES)
    mocker.patch.object(ArchiveCache, "read", return_value=None)
    source = source_over(record)

    assert source.load(0, 40).size() == QSize(60, 30)
    assert source.load(0, None).isNull()


@mark.usefixtures("archive")
def test_a_scan_deleted_since_it_was_listed_leaves_the_original(record: Path) -> None:
    """A working image that does not read is no reason to show nothing.

    **Test steps:**

    * scan both images, build the source and delete the sidecar
    * load the first at 30 pixels
    * verify it is decoded from the original
    """
    scan(record, *ENTRIES)
    source = source_over(record)
    scan_sidecar_path(record).unlink()

    assert source.load(0, 30).size() == QSize(60, 30)


def test_a_stored_size_is_answered_without_reading_the_header(record: Path, mocker: MockerFixture) -> None:
    """The overlay's size line takes what the scan stored.

    **Test steps:**

    * scan the first image only and watch the header reads, which fail
    * verify the first's size with none, and the second's asked of its header
    """
    scan(record, ENTRIES[0])
    head = mocker.patch.object(ArchiveCache, "read_head", return_value=None)
    source = source_over(record)

    assert source.pixel_size(0) == QSize(*WIDE)
    head.assert_not_called()
    assert not source.pixel_size(1).isValid()
    head.assert_called_once()


# endregion

# region the model


def test_listing_the_images_brings_their_stored_sizes(
    content_model: ContentImagesModel, record: Path, qtbot: QtBot, mocker: MockerFixture
) -> None:
    """Every stored size is there as the model resets, so nothing is laid out twice and no header is read for it.

    **Test steps:**

    * scan the first image only, and list both
    * as the reset fires, note both aspects
    * request both dimensions, and verify only the second's header was read
    """
    scan(record, ENTRIES[0])
    mocker.patch.object(model_module, "enumerate_content_images", return_value=ENTRIES)
    head = mocker.spy(ArchiveCache, "read_head")
    aspects: list[float | None] = []
    content_model.modelReset.connect(lambda: aspects.extend(content_model.aspect(index) for index in (0, 1)))

    with qtbot.waitSignal(content_model.modelReset):
        content_model.refresh(record, (".png",))
    assert aspects == [2.0, None]

    with qtbot.waitSignal(content_model.dimensions_changed):
        content_model.request_dimensions([0, 1])
    head.assert_called_once()


def test_a_scan_that_stopped_brings_new_sizes_without_a_reset(
    content_model: ContentImagesModel, record: Path, qtbot: QtBot
) -> None:
    """The listing stays, and an image source already handed out draws from the new working images too.

    **Test steps:**

    * list both images with no scan, and take the source, as an open viewer has it
    * write a scan and refresh it
    * verify the sizes, no reset, and the source answering from the scan
    """
    content_model.set_entries(ENTRIES, record.parent, reader_over(record))
    source = content_model.source
    resets: list[bool] = []
    content_model.modelReset.connect(lambda: resets.append(True))
    scan(record, *ENTRIES)

    with qtbot.waitSignal(content_model.dimensions_changed):
        content_model.refresh_scan()

    assert (content_model.aspect(0), content_model.aspect(1)) == (2.0, 0.5)
    assert not resets
    assert source.load(0, 30).size() == QSize(60, 30)


def test_a_scan_that_found_nothing_new_moves_nothing(
    content_model: ContentImagesModel, record: Path, qtbot: QtBot
) -> None:
    """Rows that say what is known already lay nothing out again.

    **Test steps:**

    * list both images with their scan and refresh it
    * verify the rows landed and no dimensions were said to change
    """
    scan(record, *ENTRIES)
    content_model.set_entries(ENTRIES, record.parent, reader_over(record))

    with qtbot.assertNotEmitted(content_model.dimensions_changed):
        with qtbot.waitSignal(content_model.scan_read):
            content_model.refresh_scan()


def test_the_rows_of_a_listing_since_replaced_are_dropped(content_model: ContentImagesModel, record: Path) -> None:
    """Rows read for one listing say nothing of the next, which came with its own.

    **Test steps:**

    * list both images, keep the reader, and list them again
    * deliver a scan's rows for the first reader
    * verify no size was taken
    """
    first = reader_over(record)
    content_model.set_entries(ENTRIES, record.parent, first)
    content_model.set_entries(ENTRIES, record.parent, reader_over(record))
    scan(record, *ENTRIES)

    content_model.scan_read.emit(first, ScanReader.read_rows(record, None))

    assert content_model.aspect(0) is None


def test_a_model_of_no_record_has_no_scan_to_refresh(content_model: ContentImagesModel, mocker: MockerFixture) -> None:
    """Nothing is listed, so nothing is read.

    **Test steps:**

    * refresh the scan of an empty model
    * verify no rows were asked for
    """
    rows = mocker.patch.object(ScanReader, "read_rows")

    content_model.refresh_scan()

    rows.assert_not_called()


# endregion

# region the grid


def test_the_grid_keeps_its_place_and_selection_as_a_scan_stops(
    view: ContentImagesView, content_model: ContentImagesModel, record: Path, qtbot: QtBot, mocker: MockerFixture
) -> None:
    """New sizes re-pack the rows under the reader, not from the top.

    **Test steps:**

    * list eighty images whose headers cannot be read, select the fortieth and scroll to it
    * write a scan of them all and refresh it
    * verify the rows moved, the fortieth is still selected, and it is on screen
    """
    images = [entry(PACK, f"{index:02}.png", TALL if index % 3 else WIDE) for index in range(80)]
    mocker.patch.object(ArchiveCache, "read_head", return_value=None)
    content_model.set_entries(images, record.parent, reader_over(record))
    qtbot.waitUntil(lambda: view.layout_table is not None and len(view.layout_table.rects) == len(images))
    view.reveal(39)
    qtbot.waitUntil(lambda: view.verticalScrollBar().value() > 0)
    before = view.layout_table
    scan(record, *images)

    content_model.refresh_scan()
    qtbot.waitUntil(lambda: content_model.aspect(79) is not None and view.layout_table is not before)

    assert view.selected == 39
    layout = view.layout_table
    assert layout is not None
    _, top, _, height = layout.rects[39]
    scrolled = view.verticalScrollBar().value()
    assert scrolled > 0
    assert scrolled <= top and top + height <= scrolled + view.viewport().height()


def test_scan_images_is_on_the_toolbar_and_in_an_images_menu(
    content_model: ContentImagesModel,
    loader: ThumbnailLoader,
    qtbot: QtBot,
    monkeypatch: MonkeyPatch,
    archive: Callable[[ContentImageEntry], bytes | None],
) -> None:
    """The document's action, the one object on both surfaces, after the grid's own.

    **Test steps:**

    * build the panel around a grid given a scan action, over one image
    * ask for the image's context menu, recorded
    * verify the toolbar ends with the action, and so does the menu, below a separator
    """
    del archive
    action = QAction("Scan Images")
    grid = ContentImagesView(content_model, loader, scan_action=action)
    panel = ContentImagesPanel(grid)
    qtbot.addWidget(panel)
    panel.resize(600, 400)
    panel.show()
    qtbot.waitExposed(panel)
    content_model.set_entries(ENTRIES[:1], PACK.parent)
    qtbot.waitUntil(lambda: grid.layout_table is not None and len(grid.layout_table.rects) == 1)
    monkeypatch.setattr("rehuco_agent.documents.content_images.content_images_view.QMenu", RecordingMenu)
    RecordingMenu.shown = []
    layout = grid.layout_table
    assert layout is not None
    point = QRect(*layout.rects[0]).center()

    QApplication.sendEvent(
        grid.viewport(),
        QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, grid.viewport().mapToGlobal(point)),
    )

    toolbar = panel.findChild(QToolBar)
    assert isinstance(toolbar, QToolBar)
    assert toolbar.actions() == [panel.refresh_action, grid.copy_action, action]
    assert len(RecordingMenu.shown) == 1
    menu = RecordingMenu.shown[0]
    assert [menu[0], menu[2]] == [grid.copy_action, action]
    assert len(menu) == 3


# endregion


def test_a_broken_images_header_is_still_asked(
    content_model: ContentImagesModel, record: Path, qtbot: QtBot, archive: Callable[..., bytes | None]
) -> None:
    """A scan that could not read an image stored no size, so the dock asks as it would with no scan.

    **Test steps:**

    * store the first image as broken, and list it
    * request its dimensions
    * verify they were read off its header
    """
    del archive
    with ScanSidecar.open_to_write(scan_sidecar_path(record)) as sidecar:
        sidecar.write([ScannedImage(scan_key(ENTRIES[0]), error="cut short")])
    content_model.set_entries(ENTRIES[:1], record.parent, reader_over(record))
    assert content_model.dimensions(0) is None

    with qtbot.waitSignal(content_model.dimensions_changed):
        content_model.request_dimensions([0])

    assert content_model.dimensions(0) == QSize(*WIDE)
