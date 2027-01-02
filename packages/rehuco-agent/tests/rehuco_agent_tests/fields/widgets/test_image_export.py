"""Tests for :mod:`rehuco_agent.fields.widgets.image_export` -- an image taken out of the app as a staged file and its
pixels (#395), and the sources' undecoded reads it stages from."""

from pathlib import Path
from typing import Final
from unittest.mock import MagicMock

from PIL import Image, PngImagePlugin
from PySide6.QtCore import QMimeData, Qt
from PySide6.QtGui import QGuiApplication, QImage, QImageWriter, QPixmap
from PySide6.QtWidgets import QWidget
from pytest import fixture, mark, raises
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.documents.content_images.content_images_model import ArchiveImageSource
from rehuco_agent.fields.widgets import (
    ImageExporter,
    ImageVisibility,
    PathImageSource,
    ScreenshotRowsImageSource,
    image_mime,
)
from rehuco_agent.fields.widgets.image_export import DRAG_PIXMAP_SIZE, ClipboardTurn, ExportReport
from rehuco_agent.fields.widgets.redaction_effect import Redaction, RedactionEffect
from rehuco_core import ArchiveCache, ContentImageEntry

pytestmark = mark.usefixtures("real_path_stat")

ID: Final = "0f8fad5b-d9cb-469f-a165-70867728950e"


def write_png(path: Path, width: int = 40, height: int = 20) -> bytes:
    """Write a real PNG and hand back its bytes.

    :param path: where to write it.
    :param width: its pixel width.
    :param height: its pixel height.
    :returns: the bytes written.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.darkMagenta)
    assert image.save(str(path))
    return path.read_bytes()


@fixture
def staging(tmp_path: Path) -> Path:
    """The staging folder, not created yet."""
    return tmp_path / "staged"


@fixture
def resource(tmp_path: Path) -> Path:
    """A resource's folder, holding a screenshot under ``screenshots/``."""
    folder = tmp_path / "Pack"
    write_png(folder / "screenshots" / "a.png")
    return folder


def test_the_mime_data_carries_the_file_and_the_pixels(tmp_path: Path) -> None:
    """One file URL to the staged copy, for a file-aware target; the decoded image, for a bitmap-only one.

    **Test steps:**

    * build the mime data of a real PNG
    * verify one local URL to it and an image of its size
    """
    data = write_png(tmp_path / "a.png", 30, 10)

    mime = image_mime(tmp_path / "a.png", data)

    assert [url.toLocalFile() for url in mime.urls()] == [(tmp_path / "a.png").as_posix()]
    assert mime.hasImage()
    image = mime.imageData()
    assert isinstance(image, QImage)
    assert (image.width(), image.height()) == (30, 10)


def test_bytes_that_do_not_decode_carry_the_file_alone(tmp_path: Path) -> None:
    """An image Qt cannot decode is still handed over as the file it is.

    **Test steps:**

    * build the mime data of bytes that are no image
    * verify the URL is there and the image is not
    """
    mime = image_mime(tmp_path / "a.webp", b"not an image")

    assert len(mime.urls()) == 1
    assert not mime.hasImage()


def test_an_export_stages_the_unchanged_bytes_under_the_resource_name(staging: Path, resource: Path) -> None:
    """The staged copy is byte-identical, named by the origin and the path relative to the record.

    **Test steps:**

    * export a screenshot named relative to its resource's folder
    * verify the URL names the scheme file in the staging folder, holding the original bytes
    """
    source = PathImageSource([resource / "screenshots" / "a.png"], resource)

    mime = ImageExporter(staging, lambda: ID).mime_data(source, 0)

    assert mime is not None
    (url,) = mime.urls()
    staged = Path(url.toLocalFile())
    assert staged == staging / f"rehu-{ID}__screenshots__a.png"
    assert staged.read_bytes() == (resource / "screenshots" / "a.png").read_bytes()


class RedactedSource(PathImageSource):
    """A source that holds its images back, or has a region drawn over them, as a test says."""

    held = False
    unredacted = False
    found: Redaction | None = Redaction(((((0.0, 0.0), (0.5, 0.0), (0.5, 1.0), (0.0, 1.0)),),), RedactionEffect.SOLID)

    @property
    def releases(self) -> None:
        """Never fires."""
        return None

    def is_held(self, index: int) -> bool:
        """See `~rehuco_agent.fields.widgets.image_source.HeldImageSource`."""
        del index
        return self.held

    def redaction(self, index: int) -> Redaction | None:
        """See `~rehuco_agent.fields.widgets.image_source.RedactedImageSource`."""
        del index
        return self.found

    def is_unredacted(self, index: int) -> bool:
        """See `~rehuco_agent.fields.widgets.image_source.RedactedImageSource`."""
        del index
        return self.unredacted


def exported(mime: QMimeData) -> Path:
    """The staged file a drop receives.

    :param mime: what was built.
    :returns: it.
    """
    return Path(mime.urls()[0].toLocalFile())


@mark.parametrize(
    ("name", "written"),
    [("a.png", "a__redacted.png"), ("a.jpg", "a__redacted.jpg"), ("a.gif", "a__redacted.png")],
)
def test_a_redacted_export_is_a_new_file_of_redacted_pixels(
    staging: Path, resource: Path, name: str, written: str
) -> None:
    """In the image's own format where Qt writes it, else as PNG, under a marked name; the pixels too.

    **Test steps:**

    * export, with redaction of exports on, an image whose left half is a region, in each of three formats
    * verify the staged file's name, its filled left half and untouched right half, and the same in the pixels
    """
    image = resource / name
    picture = Image.new("RGB", (40, 20), "#ffffff")
    picture.save(image)
    exporter = ImageExporter(staging, lambda: ID, redacts=lambda: True)

    mime = exporter.mime_data(RedactedSource([image], resource), 0)

    assert mime is not None
    assert exported(mime).name == f"rehu-{ID}__{written}"
    for pixels in (QImage(str(exported(mime))), mime.imageData()):
        assert isinstance(pixels, QImage)
        assert pixels.pixelColor(5, 10).lightness() < 80
        assert pixels.pixelColor(35, 10).lightness() > 240
    assert image.read_bytes() != exported(mime).read_bytes()


@mark.parametrize(("redacts", "found"), [(False, True), (True, False)])
def test_an_export_with_nothing_to_redact_is_the_original(
    staging: Path, resource: Path, redacts: bool, found: bool
) -> None:
    """With the setting off, or nothing found in the image, the bytes and the name are the image's own.

    **Test steps:**

    * export with redaction of exports off, and, with it on, an image with no region
    * verify the unmarked name and the unchanged bytes
    """
    image = resource / "screenshots" / "a.png"
    source = RedactedSource([image], resource)
    if not found:
        source.found = None

    mime = ImageExporter(staging, lambda: ID, redacts=lambda: redacts).mime_data(source, 0)

    assert mime is not None
    assert exported(mime).name == f"rehu-{ID}__screenshots__a.png"
    assert exported(mime).read_bytes() == image.read_bytes()


@mark.parametrize("redacts", [False, True])
def test_a_held_image_goes_out_only_while_exports_are_not_redacted(
    staging: Path, resource: Path, redacts: bool
) -> None:
    """An original never leaves by accident.

    **Test steps:**

    * export a held image with redaction of exports on and off
    * verify nothing is handed over with it on, and the original with it off
    """
    source = RedactedSource([resource / "screenshots" / "a.png"], resource)
    source.held = True
    source.found = None

    mime = ImageExporter(staging, lambda: ID, redacts=lambda: redacts).mime_data(source, 0)

    assert (mime is None) is redacts


@mark.parametrize("redacts", [False, True])
def test_an_image_nobody_has_looked_at_goes_out_only_while_exports_are_not_redacted(
    staging: Path, resource: Path, mocker: MockerFixture, redacts: bool
) -> None:
    """It may show what is to be redacted. It is not asked to be held, which would have it analyzed (#817).

    **Test steps:**

    * export an image nobody has looked at, with redaction of exports on and off
    * verify nothing is handed over with it on, and the original with it off, and that it was never asked to be held
    """
    source = RedactedSource([resource / "screenshots" / "a.png"], resource)
    source.unredacted = True
    source.found = None
    asked = mocker.spy(source, "is_held")
    exporter = ImageExporter(staging, lambda: ID, redacts=lambda: redacts)

    staged = exporter.stage(exporter.plan(source, [0]))

    assert staged.report == (ExportReport(0, 1, 0) if redacts else ExportReport(1, 0, 0))
    assert exporter.is_withheld(source, 0) is redacts
    asked.assert_not_called()


def test_an_image_that_cannot_be_redacted_is_not_handed_over(staging: Path, resource: Path) -> None:
    """Bytes that do not decode have no redacted copy, and the original does not stand in.

    **Test steps:**

    * export, with redaction of exports on, a file that is no image but has a region
    * verify nothing is handed over and nothing staged
    """
    broken = resource / "broken.png"
    broken.write_bytes(b"not an image")

    mime = ImageExporter(staging, lambda: ID, redacts=lambda: True).mime_data(RedactedSource([broken], resource), 0)

    assert mime is None
    assert not staging.exists()


def test_a_redacted_copy_that_cannot_be_written_is_not_handed_over(
    staging: Path, resource: Path, mocker: MockerFixture
) -> None:
    """With no redacted bytes, the original does not stand in.

    **Test steps:**

    * export, with redaction of exports on, an image whose encoding fails
    * verify nothing is handed over and nothing staged
    """
    mocker.patch.object(QImageWriter, "write", return_value=False)
    source = RedactedSource([resource / "screenshots" / "a.png"], resource)

    mime = ImageExporter(staging, lambda: ID, redacts=lambda: True).mime_data(source, 0)

    assert mime is None
    assert not staging.exists()


def test_a_file_outside_the_record_folder_is_named_by_its_file_name(staging: Path, tmp_path: Path) -> None:
    """A source names a file outside its base in full; the staged name keeps only the file's own name.

    **Test steps:**

    * export a file outside the source's base
    * verify the staged name is the origin and the file name
    """
    outside = tmp_path / "elsewhere" / "b.png"
    write_png(outside)
    source = PathImageSource([outside], tmp_path / "Pack")

    mime = ImageExporter(staging, lambda: "Pack").mime_data(source, 0)

    assert mime is not None
    assert Path(mime.urls()[0].toLocalFile()).name == "rehu-Pack__b.png"


def test_the_origin_is_asked_at_every_export(staging: Path, resource: Path) -> None:
    """A record saved or renamed since the exporter was built is named as it is now.

    **Test steps:**

    * export once, change what the origin says, export again
    * verify each export carries the origin of its moment
    """
    origins = iter(["first", "second"])
    exporter = ImageExporter(staging, lambda: next(origins))
    source = PathImageSource([resource / "screenshots" / "a.png"], resource)

    names = [Path(mime.urls()[0].toLocalFile()).name for mime in (exporter.mime_data(source, 0) for _ in "ab") if mime]

    assert names == ["rehu-first__screenshots__a.png", "rehu-second__screenshots__a.png"]


def test_an_image_that_cannot_be_read_or_staged_exports_nothing(
    staging: Path, resource: Path, mocker: MockerFixture
) -> None:
    """A missing file, or a staging folder that cannot be written, hands nothing over.

    **Test steps:**

    * export a file that is not there
    * export a real one with staging failing
    * verify neither gives mime data
    """
    missing = PathImageSource([resource / "gone.png"], resource)
    exporter = ImageExporter(staging, lambda: ID)
    assert exporter.mime_data(missing, 0) is None

    mocker.patch("rehuco_agent.fields.widgets.image_export.stage_image", return_value=None)
    assert exporter.mime_data(PathImageSource([resource / "screenshots" / "a.png"], resource), 0) is None


def test_a_copy_puts_the_file_and_the_pixels_on_the_clipboard(
    staging: Path, resource: Path, clipboard: None, qtbot: QtBot
) -> None:
    """Ctrl+C's half: the clipboard holds the staged file and the image; a failed read leaves it alone.

    **Test steps:**

    * copy a screenshot and read the clipboard back
    * copy a missing one and verify the answer is no
    """
    del clipboard, qtbot
    exporter = ImageExporter(staging, lambda: ID)

    assert exporter.copy(PathImageSource([resource / "screenshots" / "a.png"], resource), 0)

    held = QGuiApplication.clipboard().mimeData()
    assert held is not None
    assert [Path(url.toLocalFile()).name for url in held.urls()] == [f"rehu-{ID}__screenshots__a.png"]
    assert held.hasImage()
    assert not exporter.copy(PathImageSource([resource / "gone.png"], resource), 0)


def test_a_drag_is_a_copy_carrying_the_staged_file_and_a_small_picture(
    staging: Path, resource: Path, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """A copy and nothing else, so a file manager never moves the staged file; the picture under the pointer is
    shrunk and held by its middle.

    **Test steps:**

    * with ``QDrag`` replaced, drag a screenshot with a picture larger than the bound
    * verify one copy drag carrying the staged file's URL, the picture bounded, the hot spot at its middle
    """
    widget = QWidget()
    qtbot.addWidget(widget)
    drag_class = mocker.patch("rehuco_agent.fields.widgets.image_export.QDrag")
    picture = QPixmap(4 * DRAG_PIXMAP_SIZE, 2 * DRAG_PIXMAP_SIZE)

    started = ImageExporter(staging, lambda: ID).drag(
        widget, PathImageSource([resource / "screenshots" / "a.png"], resource), 0, picture
    )

    assert started
    drag = drag_class.return_value
    drag.exec.assert_called_once_with(Qt.DropAction.CopyAction)
    (mime,) = drag.setMimeData.call_args.args
    assert Path(mime.urls()[0].toLocalFile()).name == f"rehu-{ID}__screenshots__a.png"
    (shown,) = drag.setPixmap.call_args.args
    assert (shown.width(), shown.height()) == (DRAG_PIXMAP_SIZE, DRAG_PIXMAP_SIZE // 2)
    (hot_spot,) = drag.setHotSpot.call_args.args
    assert (hot_spot.x(), hot_spot.y()) == (DRAG_PIXMAP_SIZE // 2, DRAG_PIXMAP_SIZE // 4)


def test_a_drag_measures_a_high_dpi_picture_in_logical_pixels(
    staging: Path, resource: Path, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """QDrag's picture and hot spot are logical pixels, so a pixmap of ratio 2 is capped and held by its logical middle.

    **Test steps:**

    * with ``QDrag`` replaced, drag a 400x200 device-pixel picture of ratio 2 (200x100 logical, under the cap)
    * verify it is kept whole, the hot spot at its logical middle
    * drag a 1200x600 one of ratio 2 (600x300 logical)
    * verify it is shrunk to 256 logical pixels wide, ratio kept, the hot spot at its logical middle
    """
    widget = QWidget()
    qtbot.addWidget(widget)
    drag_class = mocker.patch("rehuco_agent.fields.widgets.image_export.QDrag")
    exporter = ImageExporter(staging, lambda: ID)
    source = PathImageSource([resource / "screenshots" / "a.png"], resource)
    small = QPixmap(400, 200)
    small.setDevicePixelRatio(2)
    large = QPixmap(1200, 600)
    large.setDevicePixelRatio(2)
    drag = drag_class.return_value

    exporter.drag(widget, source, 0, small)
    (kept,) = drag.setPixmap.call_args.args
    (hot_spot,) = drag.setHotSpot.call_args.args
    exporter.drag(widget, source, 0, large)
    (shown,) = drag.setPixmap.call_args.args
    (shrunk_hot_spot,) = drag.setHotSpot.call_args.args

    assert (kept.width(), kept.height()) == (400, 200)
    assert (hot_spot.x(), hot_spot.y()) == (100, 50)
    assert shown.deviceIndependentSize().toSize().width() == DRAG_PIXMAP_SIZE
    assert shown.deviceIndependentSize().toSize().height() == DRAG_PIXMAP_SIZE // 2
    assert shown.devicePixelRatio() == 2
    assert (shrunk_hot_spot.x(), shrunk_hot_spot.y()) == (DRAG_PIXMAP_SIZE // 2, DRAG_PIXMAP_SIZE // 4)


def test_a_drag_keeps_a_small_picture_and_goes_without_a_null_one(
    staging: Path, resource: Path, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """A picture already inside the bound is shown as it is; with none, the platform's default cursor is.

    **Test steps:**

    * drag with a small picture, then with a null one
    * verify the first is shown unscaled and the second sets no picture
    """
    widget = QWidget()
    qtbot.addWidget(widget)
    drag_class = mocker.patch("rehuco_agent.fields.widgets.image_export.QDrag")
    exporter = ImageExporter(staging, lambda: ID)
    source = PathImageSource([resource / "screenshots" / "a.png"], resource)

    exporter.drag(widget, source, 0, QPixmap(50, 30))
    (shown,) = drag_class.return_value.setPixmap.call_args.args
    assert (shown.width(), shown.height()) == (50, 30)

    drag_class.reset_mock()
    exporter.drag(widget, source, 0, QPixmap())
    drag_class.return_value.setPixmap.assert_not_called()
    drag_class.return_value.exec.assert_called_once()


def test_an_image_that_cannot_be_read_starts_no_drag(
    staging: Path, resource: Path, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """Nothing to hand over, nothing dragged.

    **Test steps:**

    * with ``QDrag`` replaced, drag a missing file
    * verify the answer is no and no drag was built
    """
    widget = QWidget()
    qtbot.addWidget(widget)
    drag_class = mocker.patch("rehuco_agent.fields.widgets.image_export.QDrag")

    assert not ImageExporter(staging, lambda: ID).drag(
        widget, PathImageSource([resource / "gone.png"], resource), 0, QPixmap(10, 10)
    )
    drag_class.assert_not_called()


def test_every_source_reads_the_bytes_as_stored(resource: Path) -> None:
    """A file's bytes from disk, a screenshot row's from its file, a content image's through the archive cache.

    **Test steps:**

    * read through a path source, a screenshot-rows source and an archive source
    * verify the bytes, and nothing for a missing file
    """
    path = resource / "screenshots" / "a.png"
    data = path.read_bytes()
    rows = ScreenshotRowsImageSource([(path, ImageVisibility.VISIBLE)], resource)
    cache = MagicMock(spec=ArchiveCache)
    cache.read.return_value = b"member"
    member = ContentImageEntry(resource / "pack.zip", "a.jpg", 6, 0)

    assert PathImageSource([path], resource).read(0) == data
    assert PathImageSource([resource / "gone.png"], resource).read(0) is None
    assert rows.read(0) == data
    assert ArchiveImageSource([member], cache, resource).read(0) == b"member"
    cache.read.assert_called_once_with(member)


# region Several images


@mark.parametrize(
    ("held", "failed", "text"),
    [
        (0, 0, ""),
        (1, 0, "Left out 1 image still to be redacted"),
        (0, 3, "Left out 3 images that could not be copied"),
        (1, 2, "Left out 1 image still to be redacted and 2 that could not be copied"),
        (12, 1, "Left out 12 images still to be redacted and 1 that could not be copied"),
    ],
)
def test_a_report_says_how_many_were_left_out_and_why(held: int, failed: int, text: str) -> None:
    """Nothing when every image was handed over (#817).

    **Test steps:**

    * build reports with none, one and several left out for either reason
    * verify each text
    """
    assert ExportReport(4, held, failed).left_out == text


def test_several_images_go_out_as_files_alone_in_the_order_asked_for(staging: Path, resource: Path) -> None:
    """One file each and no pixels; one that cannot be read is left out and counted (#817).

    **Test steps:**

    * plan and stage three images, the second one missing
    * verify the two files in order, no pixels, and the report
    """
    write_png(resource / "b.png")
    source = PathImageSource([resource / "b.png", resource / "gone.png", resource / "screenshots" / "a.png"], resource)
    exporter = ImageExporter(staging, lambda: ID)

    staged = exporter.stage(exporter.plan(source, [0, 1, 2]))
    mime = staged.mime_data()

    assert mime is not None
    assert [Path(url.toLocalFile()).name for url in mime.urls()] == [
        f"rehu-{ID}__b.png",
        f"rehu-{ID}__screenshots__a.png",
    ]
    assert not mime.hasImage()
    assert staged.report == ExportReport(2, 0, 1)


def test_the_only_file_left_of_several_carries_its_pixels(staging: Path, resource: Path) -> None:
    """What is handed over decides, not how many were asked for (#817).

    **Test steps:**

    * stage a missing image and one that is there
    * verify one file, with pixels
    """
    source = PathImageSource([resource / "gone.png", resource / "screenshots" / "a.png"], resource)
    exporter = ImageExporter(staging, lambda: ID)

    mime = exporter.stage(exporter.plan(source, [0, 1])).mime_data()

    assert mime is not None
    assert len(mime.urls()) == 1
    assert mime.hasImage()


def test_a_second_image_of_one_staged_name_is_left_out(staging: Path, resource: Path) -> None:
    """A PNG and a GIF of one name are both redacted to a PNG: the first one's file is not written over (#817).

    **Test steps:**

    * stage a red and a blue image whose redacted copies share a name
    * verify one file, with the first one's color, and the second counted as left out
    """
    for name, color in (("x.png", "#ff0000"), ("x.gif", "#0000ff")):
        Image.new("RGB", (40, 20), color).save(resource / name)
    exporter = ImageExporter(staging, lambda: ID, redacts=lambda: True)

    staged = exporter.stage(exporter.plan(RedactedSource([resource / "x.png", resource / "x.gif"], resource), [0, 1]))

    (file,) = staged.files
    assert QImage(str(file)).pixelColor(35, 10).name() == "#ff0000"
    assert staged.report == ExportReport(1, 0, 1)


def test_staging_stops_when_it_is_told_to(staging: Path, resource: Path) -> None:
    """It is told how many are done before each image, and goes no further than the answer allows (#817).

    **Test steps:**

    * stage two images, going on for the first only
    * verify what was asked and the one file staged
    """
    write_png(resource / "b.png")
    source = PathImageSource([resource / "b.png", resource / "screenshots" / "a.png"], resource)
    exporter = ImageExporter(staging, lambda: ID)
    asked: list[int] = []

    def goes_on(done: int) -> bool:
        asked.append(done)
        return done < 1

    staged = exporter.stage(exporter.plan(source, [0, 1]), goes_on)

    assert asked == [0, 1]
    assert [file.name for file in staged.files] == [f"rehu-{ID}__b.png"]


def test_the_wait_cursor_stands_while_a_drags_files_are_staged_and_no_longer(
    staging: Path, resource: Path, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """Gone before the drag starts, and also when a read raises (#817).

    **Test steps:**

    * with ``QDrag`` replaced, drag two images and note the cursor at each read and at the drag
    * have a read raise, and verify no wait cursor is left
    """
    widget = QWidget()
    qtbot.addWidget(widget)
    drag_class = mocker.patch("rehuco_agent.fields.widgets.image_export.QDrag")
    write_png(resource / "b.png")
    source = PathImageSource([resource / "b.png", resource / "screenshots" / "a.png"], resource)
    exporter = ImageExporter(staging, lambda: ID)
    cursors: list[Qt.CursorShape | None] = []

    def note(*_args: object) -> None:
        cursor = QGuiApplication.overrideCursor()
        cursors.append(None if cursor is None else cursor.shape())

    read = mocker.patch.object(source, "read", side_effect=lambda index: (note(), b"bytes of %d" % index)[1])
    drag_class.return_value.exec.side_effect = note

    assert exporter.drag_several(widget, source, [0, 1], QPixmap()) == ExportReport(2, 0, 0)
    assert cursors == [Qt.CursorShape.WaitCursor, Qt.CursorShape.WaitCursor, None]

    read.side_effect = RuntimeError("boom")
    with raises(RuntimeError):
        exporter.drag_several(widget, source, [0, 1], QPixmap())
    assert QGuiApplication.overrideCursor() is None


def test_the_clipboards_turn_is_the_applications(qtbot: QtBot, mocker: MockerFixture) -> None:
    """One for the whole app, and none without an app (#817).

    **Test steps:**

    * ask for it twice, then with no application
    * verify it is the same, and that the last raises
    """
    del qtbot
    assert ClipboardTurn.instance() is ClipboardTurn.instance()
    mocker.patch("rehuco_agent.fields.widgets.image_export.QCoreApplication").instance.return_value = None
    with raises(RuntimeError):
        ClipboardTurn.instance()


# endregion


def test_a_redacted_copy_has_none_of_the_originals_texts(staging: Path, resource: Path) -> None:
    """An author or a comment kept in the image file does not leave with its redacted copy (#812).

    **Test steps:**

    * export, redacted, a PNG with an author and a comment
    * verify the original has both, and the staged file and the pixels neither
    """
    texts = PngImagePlugin.PngInfo()
    texts.add_text("Author", "Somebody")
    texts.add_text("Comment", "private")
    image = resource / "a.png"
    Image.new("RGB", (40, 20), "#ffffff").save(image, pnginfo=texts)
    assert sorted(QImage(str(image)).textKeys()) == ["Author", "Comment"]

    mime = ImageExporter(staging, lambda: ID, redacts=lambda: True).mime_data(RedactedSource([image], resource), 0)

    assert mime is not None
    assert not QImage(str(exported(mime))).textKeys()
    assert b"Somebody" not in exported(mime).read_bytes()
    pixels = mime.imageData()
    assert isinstance(pixels, QImage)
    assert not pixels.textKeys()
