"""Tests for the Content Images dock's reading of an image scan (#323): what is stored of an image, and when its working
image stands in for it.

The sidecars are real files: what is asked is whether a scan written by core reads here, as Qt shows it.
"""

from pathlib import Path
from typing import Final

from PySide6.QtCore import QSize
from pytest import fixture, mark, param
from pytest_mock import MockerFixture
from rehuco_agent.documents.content_images.scan_reader import ScanReader
from rehuco_core import (
    ContentImageEntry,
    RenameCoordinator,
    ScannedImage,
    ScanSidecar,
    WorkingImage,
    scan_key,
    scan_sidecar_path,
)
from rehuco_core.image_scanning import scan_image

from rehuco_agent_tests.documents.content_images.conftest import PACK, entry, png_bytes

pytestmark = mark.usefixtures("real_path_stat")

LARGE: Final = entry(PACK, "large.png", (400, 200))
"""An image larger than its working image, which is 100 by 50."""

SMALL: Final = entry(PACK, "small.png", (40, 20))
"""An image smaller than a working image may be: its working image is as large as itself."""

BROKEN: Final = entry(PACK, "broken.png")
UNSCANNED: Final = entry(PACK, "new.png")


def scanned(image: ContentImageEntry) -> ScannedImage:
    """An image as a scan at 100 pixels leaves it.

    :param image: the image, whose size its ``size`` spells as the conftest's `entry` does.
    :returns: the result.
    """
    return scan_image(scan_key(image), png_bytes(image.size // 1000, image.size % 1000), 100)


@fixture(name="record")
def fixture_record(tmp_path: Path) -> Path:
    """A record whose scan holds a large image, a small one and a broken one.

    :param tmp_path: where it is.
    :returns: the ``.rehu``, itself not there.
    """
    record = tmp_path / "info.rehu"
    with ScanSidecar.open_to_write(scan_sidecar_path(record)) as sidecar:
        sidecar.write([scanned(LARGE), scanned(SMALL), ScannedImage(scan_key(BROKEN), error="cut short")])
    return record


@fixture(name="reader")
def fixture_reader(record: Path) -> ScanReader:
    """The reader over that scan.

    :param record: the record.
    :returns: the reader.
    """
    return ScanReader(record, ScanReader.read_rows(record, None))


def test_the_stored_sizes_are_read_at_once(reader: ScanReader) -> None:
    """A scanned image has its size; a broken one and one never scanned have none.

    **Test steps:**

    * ask for each image's size
    * verify the two sizes, and none for the others
    """
    assert reader.size(LARGE) == QSize(400, 200)
    assert reader.size(SMALL) == QSize(40, 20)
    assert reader.size(BROKEN) is None
    assert reader.size(UNSCANNED) is None


@mark.parametrize(
    ("image", "height", "sharp"),
    [
        param(LARGE, 50, True, id="exactly as tall"),
        param(LARGE, 51, False, id="too small"),
        param(SMALL, 500, True, id="not reduced"),
        param(BROKEN, 10, False, id="broken"),
        param(UNSCANNED, 10, False, id="never scanned"),
    ],
)
def test_a_working_image_is_sharp_up_to_its_own_height(
    reader: ScanReader, image: ContentImageEntry, height: int, sharp: bool
) -> None:
    """It stands in for the image where it need not be scaled up, or where the image itself would be too.

    **Test steps:**

    * ask about each image at a height
    * verify the answer
    """
    assert reader.is_sharp_at(image, height) is sharp


def test_a_working_image_is_scaled_down_to_the_height_asked(reader: ScanReader) -> None:
    """It is decoded as any image is: scaled down to fit, never up; an image with none is null.

    **Test steps:**

    * read the large image's at 25 and at 300 pixels, and the broken one's
    * verify 50 by 25, then its own 100 by 50, then nothing
    """
    assert reader.working_image(LARGE, 25).size() == QSize(50, 25)
    assert reader.working_image(LARGE, 300).size() == QSize(100, 50)
    assert reader.working_image(BROKEN, 25).isNull()


def test_the_sidecar_is_read_inside_the_rename_barrier_and_let_go(record: Path, mocker: MockerFixture) -> None:
    """Neither read holds the file once it is over, so the folder can be renamed or its scan deleted.

    **Test steps:**

    * read the rows and a working image through a coordinator that is watched
    * verify each took its turn, and that the file can be deleted afterward
    * read the working image again and verify there is none, without an error
    """
    coordinator = RenameCoordinator()
    holding = mocker.spy(coordinator, "holding")

    reader = ScanReader(record, ScanReader.read_rows(record, coordinator), coordinator)
    assert not reader.working_image(LARGE, 50).isNull()
    assert holding.call_count == 2

    scan_sidecar_path(record).unlink()
    assert reader.working_image(LARGE, 50).isNull()


def test_a_scan_that_cannot_be_read_is_no_scan(tmp_path: Path) -> None:
    """The dock has the originals to show, so a damaged sidecar is not its error.

    **Test steps:**

    * read the rows beside a record with no sidecar, then beside one holding plain text
    * verify there are none
    """
    record = tmp_path / "info.rehu"
    assert ScanReader.read_rows(record, None) == {}

    scan_sidecar_path(record).write_text("no database at all" * 50, encoding="utf-8")
    assert ScanReader.read_rows(record, None) == {}


def test_a_damaged_working_image_is_null(tmp_path: Path) -> None:
    """Bytes that are no image decode to nothing, so the caller goes on to the original.

    **Test steps:**

    * store a working image of junk bytes
    * verify it reads as null
    """
    record = tmp_path / "info.rehu"
    with ScanSidecar.open_to_write(scan_sidecar_path(record)) as sidecar:
        sidecar.write([ScannedImage(scan_key(LARGE), 400, 200, "0", working=WorkingImage(100, 100, 50, b"junk"))])

    assert ScanReader(record, ScanReader.read_rows(record, None)).working_image(LARGE, 50).isNull()
