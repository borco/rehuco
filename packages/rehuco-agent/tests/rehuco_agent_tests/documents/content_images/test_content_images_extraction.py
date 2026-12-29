"""Tests for an open pack's extraction (#804): what is on screen first, then the rest of it, into the record's store.

The packs and the sidecars are real files, read by an extractor of the test's own that reads one image at a time, so the
order they are read in is the subject. A read is held where something must wait behind it.
"""

import zipfile
from collections.abc import Callable
from pathlib import Path
from threading import Event, Thread
from typing import Any, Final

from PySide6.QtCore import QSize
from PySide6.QtGui import QImage
from pytest import fixture, mark, param
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.documents.content_images import ArchiveImageSource, ContentImagesModel
from rehuco_agent.documents.content_images.scan_reader import ScanReader
from rehuco_agent.documents.content_images.screen_images import ScreenImages
from rehuco_agent.pool_relay import PoolRelay
from rehuco_core import (
    ArchiveCache,
    ContentImageEntry,
    ImageAsker,
    ImageExtractor,
    PreviewStore,
    ScannedImage,
    ServerGates,
    enumerate_content_images,
    image_extractor,
    scan_key,
    scan_sidecar_path,
    server_gate,
)

from rehuco_agent_tests.delete_at_teardown import DeleteAtTeardown
from rehuco_agent_tests.documents.content_images.conftest import png_bytes

pytestmark = mark.usefixtures("real_path_stat", "qapp")

WAIT_SECONDS: Final = 10.0
"""How long a test waits for another thread before it fails."""

NAMES: Final = ["a.png", "b.png", "c.png", "d.png"]
SHOWN: Final = (200, 100)
"""Every image's size."""

WORKING: Final = 60
"""The working image size: an image's is 60 by 30."""


class Reads:
    """Every read of an image through an archive cache, in order, some of them held.

    :param mocker: pytest-mock fixture.
    """

    def __init__(self, mocker: MockerFixture) -> None:
        self.images: Final[list[str]] = []
        """The images whose bytes were read, in the order their reads began."""
        self.sizes: Final[list[str]] = []
        """The images whose header was read."""
        self.__held: Final[dict[str, tuple[Event, Event]]] = {}
        fetch = ArchiveCache.fetch

        def recording(cache: ArchiveCache, entry: ContentImageEntry, limit: int | None = None) -> bytes:
            (self.images if limit is None else self.sizes).append(entry.name)
            if limit is None and entry.name in self.__held:
                begun, released = self.__held[entry.name]
                begun.set()
                assert released.wait(WAIT_SECONDS)
            return fetch(cache, entry, limit)

        mocker.patch.object(ArchiveCache, "fetch", autospec=True, side_effect=recording)

    def hold(self, name: str) -> None:
        """Hold an image's read until :meth:`release`.

        :param name: the image.
        """
        self.__held.update({name: (Event(), Event())})

    def wait_for(self, name: str) -> None:
        """Wait until a held read has begun.

        :param name: the image.
        """
        assert self.__held[name][0].wait(WAIT_SECONDS)

    def release(self, name: str) -> None:
        """Let a held read go on.

        :param name: the image.
        """
        self.__held[name][1].set()


class Load(Thread):
    """An image loaded as a loader's thread does it, waiting for its turn.

    :param source: where from.
    :param index: the image.
    :param height: the height asked for, or ``None`` for the full size.
    """

    def __init__(self, source: ArchiveImageSource, index: int, height: int | None) -> None:
        super().__init__(daemon=True)
        self.__source: Final = source
        self.__index: Final = index
        self.__height: Final = height
        self.__image = QImage()
        self.start()

    def run(self) -> None:
        """Load it."""
        self.__image = self.__source.load(self.__index, self.__height)

    def image(self) -> QImage:
        """The image, once it is there.

        :returns: it.
        """
        self.join(WAIT_SECONDS)
        assert not self.is_alive()
        return self.__image


@fixture(name="reads")
def fixture_reads(mocker: MockerFixture) -> Reads:
    """Every read, recorded.

    :param mocker: pytest-mock fixture.
    :returns: them.
    """
    return Reads(mocker)


@fixture(name="extractor")
def fixture_extractor(mocker: MockerFixture, reads: Reads) -> ImageExtractor:
    """An extractor that reads one image at a time.

    :param mocker: pytest-mock fixture.
    :param reads: records what it reads.
    :returns: it.
    """
    del reads
    mocker.patch.object(server_gate, "LOCAL_READ_SLOTS", 1)
    return ImageExtractor(ServerGates(), workers=2)


@fixture(name="record")
def fixture_record(tmp_path: Path) -> Path:
    """A record of one pack of four images.

    :param tmp_path: where it is.
    :returns: its ``.rehu``.
    """
    return pack_at(tmp_path / "hands")


def pack_at(folder: Path, *names: str) -> Path:
    """Write a record of one pack.

    :param folder: its folder; made.
    :param names: its images' names; :data:`NAMES` when none are given.
    :returns: its ``.rehu``.
    """
    folder.mkdir()
    with zipfile.ZipFile(folder / "pack.zip", "w") as archive:
        for index, name in enumerate(names or NAMES):
            # no two alike: images are told apart by their contents
            archive.writestr(name, png_bytes(*SHOWN) + bytes([index]))
    record = folder / "info.rehu"
    record.write_text("{}", encoding="utf-8")
    return record


def store_of(record: Path) -> PreviewStore:
    """A record's store, loaded.

    :param record: the record.
    :returns: it.
    """
    store = PreviewStore.of(record)
    store.load()
    return store


def show(model: ContentImagesModel, record: Path, working_size: int | None = WORKING) -> list[ContentImageEntry]:
    """List a record's images in a model, as an enumeration does.

    :param model: the model.
    :param record: the record.
    :param working_size: the working image size, or ``None`` for a record nothing is kept of.
    :returns: the images.
    """
    entries = enumerate_content_images(record)
    model.set_entries(entries, record.parent, store_of(record), working_size)
    return entries


type MakeModel = Callable[[], ContentImagesModel]


@fixture(name="make_model")
def fixture_make_model(extractor: ImageExtractor, delete_at_teardown: DeleteAtTeardown) -> MakeModel:
    """Makes models over the one extractor, each closed and deleted when the test ends.

    :param extractor: the extractor.
    :param delete_at_teardown: deletes them.
    :returns: the maker.
    """
    return lambda: delete_at_teardown(ContentImagesModel(extractor=extractor))


@fixture(name="model")
def fixture_model(make_model: MakeModel) -> ContentImagesModel:
    """A model with nothing listed.

    :param make_model: makes it.
    :returns: it.
    """
    return make_model()


def finish(model: ContentImagesModel, qtbot: QtBot) -> None:
    """Wait until every image listed is extracted.

    :param model: the model.
    :param qtbot: pytest-qt fixture.
    """
    qtbot.waitUntil(lambda: model.record_left_over is None, timeout=int(WAIT_SECONDS * 1000))


# region the rest of the pack


def test_a_pack_left_open_is_extracted_to_its_last_image(
    model: ContentImagesModel, make_model: MakeModel, record: Path, reads: Reads, qtbot: QtBot
) -> None:
    """Nothing is scrolled and nothing even drawn: the sizes come first, then every image in browse order, and then
    nothing is read any more, the next time it is opened neither.

    **Test steps:**

    * list a pack and wait until nothing is left of it
    * verify the reads' order, and that every size arrived
    * close it, wait for its sidecar and list it again
    * verify nothing was read, and an image is drawn from its working image
    """
    show(model, record)
    assert model.record_left_over == record

    finish(model, qtbot)

    assert (reads.sizes, reads.images) == (NAMES, NAMES)
    qtbot.waitUntil(lambda: [model.dimensions(index) for index in range(4)] == [QSize(*SHOWN)] * 4)

    model.close()
    qtbot.waitUntil(scan_sidecar_path(record).exists)
    again = make_model()
    show(again, record)

    assert again.record_left_over is None
    assert again.source.load(0, 30).size() == QSize(60, 30)
    assert (len(reads.sizes), len(reads.images)) == (4, 4)


def test_what_is_on_screen_goes_before_the_rest(
    model: ContentImagesModel, record: Path, reads: Reads, qtbot: QtBot
) -> None:
    """An image scrolled to is read next, whatever of the rest waits, and the rest goes on after it.

    **Test steps:**

    * hold the rest's first image, and load the last one as a loader does
    * verify it was read second, and the others after it
    """
    reads.hold("a.png")
    show(model, record)
    qtbot.waitUntil(lambda: "a.png" in reads.images)
    load = Load(model.source, 3, 30)
    qtbot.wait(50)

    reads.release("a.png")

    assert load.image().size() == QSize(60, 30)
    finish(model, qtbot)
    assert reads.images == ["a.png", "d.png", "b.png", "c.png"]


def test_an_archive_that_went_is_given_up_on(
    model: ContentImagesModel, record: Path, reads: Reads, qtbot: QtBot
) -> None:
    """The rest asks a missing archive for no more than was under way; its images are still to be extracted by a scan.

    **Test steps:**

    * list a pack and take its archive away before anything is read
    * load an image, and wait until nothing more is read
    * verify it is null, no image was asked for twice, and the record is left over
    """
    model.set_moving(True)
    show(model, record)
    (record.parent / "pack.zip").unlink()
    model.set_moving(False)

    assert model.source.load(0, 30).isNull()
    assert model.source.load(0, None).isNull()

    qtbot.waitUntil(lambda: len(reads.sizes) == 4)
    qtbot.wait(100)
    assert reads.images == ["a.png", "a.png"]
    assert model.record_left_over == record


def test_a_broken_image_does_not_stop_the_rest(
    model: ContentImagesModel, tmp_path: Path, reads: Reads, qtbot: QtBot
) -> None:
    """It is stored as broken, which is all there is to know of it.

    **Test steps:**

    * list a pack whose first image is not one, and wait until nothing is left
    * verify it has no size, and the other was read after it
    """
    record = tmp_path / "info.rehu"
    record.write_text("{}", encoding="utf-8")
    with zipfile.ZipFile(tmp_path / "pack.zip", "w") as archive:
        archive.writestr("a.png", b"no image")
        archive.writestr("b.png", png_bytes(*SHOWN))

    show(model, record)
    finish(model, qtbot)

    assert reads.images[-1] == "b.png"
    assert model.dimensions(0) is None


def test_a_file_that_may_not_be_written_ends_the_rest(
    model: ContentImagesModel, record: Path, reads: Reads, qtbot: QtBot, mocker: MockerFixture
) -> None:
    """What is extracted would be thrown away, so only what is looked at is; a scan could keep nothing either.

    **Test steps:**

    * list a pack whose store found that the file may not be written
    * load an image
    * verify it is the only one read, and nothing is left over
    """
    mocker.patch.object(PreviewStore, "writes_refused", new_callable=mocker.PropertyMock, return_value=True)
    show(model, record)

    assert model.source.load(1, 30).size() == QSize(60, 30)

    qtbot.wait(50)
    assert (reads.sizes, reads.images) == ([], ["b.png"])
    assert model.record_left_over is None


def test_trash_alone_is_nothing_left_over(model: ContentImagesModel, tmp_path: Path) -> None:
    """A scan leaves it out, so queuing one for it would find nothing to do, every time.

    **Test steps:**

    * list a pack holding nothing but a NAS's thumbnails, the rest held
    * verify nothing is left over
    """
    record = pack_at(tmp_path / "thumbnails", "@eaDir/a.png")
    model.set_moving(True)
    entries = show(model, record)
    model.set_moving(False)

    assert len(entries) == 1
    assert model.record_left_over is None


def test_a_record_nothing_is_kept_of_is_read_without_the_extractor(
    model: ContentImagesModel, record: Path, reads: Reads, qtbot: QtBot
) -> None:
    """An unsaved record, a legacy one and a move's staged copy are shown as before, and nothing is written.

    **Test steps:**

    * list a pack with no working image size, load an image and ask for a size
    * close it
    * verify both came, nothing went through the extractor, and there is no sidecar
    """
    show(model, record, None)

    assert model.source.load(0, 30).size() == QSize(60, 30)
    with qtbot.waitSignal(model.dimensions_changed):
        model.request_dimensions([1])
    assert model.dimensions(1) == QSize(*SHOWN)
    assert model.record_left_over is None
    model.close()
    model.flush()

    qtbot.wait(50)
    assert (reads.sizes, reads.images) == ([], [])
    assert not scan_sidecar_path(record).exists()


# endregion

# region what is drawn


@mark.parametrize(
    ("height", "size"),
    [
        param(20, QSize(40, 20), id="smaller than the working image"),
        param(30, QSize(60, 30), id="as tall as it"),
        param(50, QSize(100, 50), id="taller than it"),
        param(80, QSize(160, 80), id="taller than any could be"),
        param(500, QSize(*SHOWN), id="taller than the image"),
    ],
)
def test_a_first_view_is_as_sharp_as_asked(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    model: ContentImagesModel, record: Path, reads: Reads, qtbot: QtBot, height: int, size: QSize
) -> None:
    """Drawn off the decode where that is tall enough, else off the bytes that were read for it: one read either way,
    and the working image is kept.

    **Test steps:**

    * list a pack with the rest held, and load an image at a height
    * verify its size, one read, and its working image in the store
    """
    model.set_moving(True)
    entries = show(model, record)

    assert model.source.load(0, height).size() == size

    # drawn before it is put in the store
    store, key = store_of(record), scan_key(entries[0])
    qtbot.waitUntil(lambda: store.scan(key) is not None)
    assert (scan := store.scan(key)) is not None
    assert (scan.working_width, scan.working_height) == (60, 30)
    assert reads.images == ["a.png"]


def test_an_image_smaller_than_a_working_image_is_drawn_as_it_is(
    make_model: MakeModel, record: Path, reads: Reads
) -> None:
    """Its working image is the image itself, so it is decoded once however tall the row is.

    **Test steps:**

    * list a pack at a working size longer than its images, and load one at more than its height
    * verify it came at its own size, decoded by the extractor alone
    """
    model = make_model()
    model.set_moving(True)
    show(model, record, 400)

    assert model.source.load(0, 300).size() == QSize(*SHOWN)
    assert reads.images == ["a.png"]


def test_an_image_the_extractor_cannot_decode_is_drawn_if_qt_can(
    model: ContentImagesModel, record: Path, reads: Reads, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """A cut JPEG is broken for a scan and shown in part here, as before; its size is still read for the grid.

    **Test steps:**

    * have every image fail to decode, and load one twice
    * verify it is drawn both times
    * ask for its size, unknown to the store
    * verify it came
    """
    mocker.patch.object(image_extractor, "scan_image", side_effect=lambda key, *_: ScannedImage(key, error="cut short"))
    model.set_moving(True)
    show(model, record)

    assert model.source.load(0, 30).size() == QSize(60, 30)
    assert model.source.load(0, 30).size() == QSize(60, 30)
    assert reads.images == ["a.png", "a.png"]

    with qtbot.waitSignal(model.dimensions_changed):
        model.request_dimensions([0])
    assert model.dimensions(0) == QSize(*SHOWN)


def test_a_size_asked_for_the_screen_is_read_once(
    model: ContentImagesModel, record: Path, reads: Reads, qtbot: QtBot
) -> None:
    """Asked for by the view while the rest waits, and known from then on; one found meanwhile is not read at all.

    **Test steps:**

    * list a pack with the rest held, ask twice for an image's size
    * have another view's result for another image in the store, and ask for its size
    * verify both sizes, and one header read
    """
    model.set_moving(True)
    entries = show(model, record)

    with qtbot.waitSignal(model.dimensions_changed):
        model.request_dimensions([2])
        model.request_dimensions([2])
    store_of(record).put([ScannedImage(scan_key(entries[1]), 20, 10)])
    model.request_dimensions([1])

    assert (model.dimensions(2), model.dimensions(1)) == (QSize(*SHOWN), QSize(20, 10))
    assert reads.sizes == ["c.png"]


def test_a_size_that_cannot_be_read_stays_unknown(
    model: ContentImagesModel, record: Path, reads: Reads, qtbot: QtBot
) -> None:
    """**Test steps:**

    * list a pack with the rest held, take its archive away and ask for a size
    * verify it was tried once, and the view was told there is none
    """
    model.set_moving(True)
    show(model, record)
    (record.parent / "pack.zip").unlink()

    with qtbot.waitSignal(model.dimensions_changed):
        model.request_dimensions([0])
    model.request_dimensions([0])

    assert reads.sizes == ["a.png"]
    assert model.dimensions(0) == QSize()


def test_a_working_image_that_cannot_be_read_gives_way_to_the_original(
    model: ContentImagesModel, record: Path, reads: Reads, qtbot: QtBot, mocker: MockerFixture
) -> None:
    """The sidecar can go, or be locked, while the pack is open.

    **Test steps:**

    * extract a pack, have its working images read as nothing, and load an image
    * verify it is drawn from the original
    """
    show(model, record)
    finish(model, qtbot)
    mocker.patch.object(ScanReader, "working_image", return_value=QImage())

    assert model.source.load(1, 30).size() == QSize(60, 30)
    assert reads.images == [*NAMES, "b.png"]


def test_an_image_nobody_reads_any_more_is_not_waited_for(mocker: MockerFixture) -> None:
    """The document can close between a loader's asking and its request.

    **Test steps:**

    * load a thumbnail through an asker that takes no request
    * verify it came back null at once
    """
    asker = mocker.Mock(spec=ImageAsker)
    asker.ask.return_value = False
    images = ScreenImages(ScanReader(), asker, asker, WORKING)

    image = images.thumbnail(ContentImageEntry(Path("pack.zip"), "a.png", 1), 30)

    assert image is not None and image.isNull()


# endregion

# region the full size


def test_the_full_size_is_read_before_every_thumbnail(
    model: ContentImagesModel, record: Path, reads: Reads, qtbot: QtBot
) -> None:
    """The image opened is what is waited for: read next, though thumbnails were asked for after it, and once with its
    own.

    **Test steps:**

    * hold a thumbnail's read, then ask for another's thumbnail, its full size, and a third's thumbnail
    * verify the full size was read next and once, and each came as asked for
    """
    model.set_moving(True)
    show(model, record)
    reads.hold("a.png")
    loads = [Load(model.source, 0, 30)]
    reads.wait_for("a.png")
    for index, height in ((1, 30), (1, None), (2, 30)):
        loads.append(Load(model.source, index, height))
        qtbot.wait(50)

    reads.release("a.png")

    assert [load.image().height() for load in loads] == [30, 30, SHOWN[1], 30]
    assert reads.images == ["a.png", "b.png", "c.png"]


def test_the_full_size_is_read_though_the_store_has_the_image(
    model: ContentImagesModel, record: Path, reads: Reads, qtbot: QtBot
) -> None:
    """The working image is no stand-in for it.

    **Test steps:**

    * wait until a pack is extracted, and load an image at full size
    * verify its size and that it was read again
    """
    show(model, record)
    finish(model, qtbot)

    assert model.source.load(2, None).size() == QSize(*SHOWN)
    assert reads.images == [*NAMES, "c.png"]


# endregion

# region letting go


def test_withdrawing_releases_whoever_waits(
    model: ContentImagesModel, record: Path, reads: Reads, qtbot: QtBot
) -> None:
    """A hidden dock leaves no loader's thread waiting, and nothing of what it asked for is read; what it asks for later
    is, the sizes too.

    **Test steps:**

    * hold an image's read, have another image and another's size waiting, and withdraw
    * verify the load came back with nothing
    * ask for both again and let the read go on
    * verify both came
    """
    model.set_moving(True)
    show(model, record)
    reads.hold("a.png")
    first = Load(model.source, 0, 30)
    reads.wait_for("a.png")
    waiting = Load(model.source, 1, 30)
    model.request_dimensions([2])
    qtbot.wait(50)

    model.withdraw_screen()

    assert waiting.image().isNull()
    assert first.image().isNull()
    again = Load(model.source, 1, 30)
    model.request_dimensions([2])
    reads.release("a.png")
    assert again.image().size() == QSize(60, 30)
    qtbot.waitUntil(lambda: model.dimensions(2) == QSize(*SHOWN))


def test_a_viewer_over_a_listing_that_was_replaced_still_shows_its_images(
    model: ContentImagesModel, record: Path, reads: Reads, qtbot: QtBot
) -> None:
    """A lightbox stays open as the grid is listed again: what it waits for and what it asks for later is read beside
    the extractor.

    **Test steps:**

    * hold an image's read with another waiting, and list the pack again
    * verify the waiting one came, and that the old source shows its full size
    """
    model.set_moving(True)
    show(model, record)
    source = model.source
    reads.hold("a.png")
    Load(source, 0, 30)
    reads.wait_for("a.png")
    waiting = Load(source, 1, 40)
    qtbot.wait(50)

    show(model, record)

    assert waiting.image().size() == QSize(80, 40)
    assert source.load(3, None).size() == QSize(*SHOWN)
    assert reads.images == ["a.png"]
    reads.release("a.png")


def test_closing_ends_everything_and_keeps_what_was_found(
    model: ContentImagesModel, record: Path, reads: Reads, qtbot: QtBot
) -> None:
    """The image being read is finished and nothing else is read; nobody is told any more; what was found is written.

    **Test steps:**

    * hold the rest's second image, wait for the first, and close
    * verify no size is told from then on, the first image is in the sidecar and no third is read
    """
    reads.hold("b.png")
    show(model, record)
    qtbot.waitUntil(lambda: "b.png" in reads.images)
    store = store_of(record)
    first = scan_key(model.entries[0])
    qtbot.waitUntil(lambda: (scan := store.scan(first)) is not None and scan.is_extracted)

    model.close()
    with qtbot.assertNotEmitted(model.dimensions_changed, wait=100):
        reads.release("b.png")

    qtbot.waitUntil(scan_sidecar_path(record).exists)
    assert reads.images == ["a.png", "b.png"]
    assert model.record_left_over is None


@mark.parametrize("moving", [param(True, id="asked for the screen"), param(False, id="asked for the rest")])
def test_an_answer_on_its_way_as_the_record_is_closed_reaches_nobody(
    model: ContentImagesModel, record: Path, qtbot: QtBot, mocker: MockerFixture, moving: bool
) -> None:
    """It was sent from the extractor's thread, and the GUI thread had not got to it yet.

    **Test steps:**

    * have a size read, by the view's request or by the rest, and wait for its answer without taking it
    * close the record, then take what came
    * verify nobody was told
    """
    sent = Event()
    post = PoolRelay.post

    def posted(relay: PoolRelay, *args: Any) -> None:
        post(relay, *args)
        sent.set()

    mocker.patch.object(PoolRelay, "post", autospec=True, side_effect=posted)
    model.set_moving(moving)
    show(model, record)
    if moving:
        model.request_dimensions([0])
    assert sent.wait(WAIT_SECONDS)

    with qtbot.assertNotEmitted(model.dimensions_changed, wait=100):
        model.close()

    assert model.dimensions(0) is None


def test_a_model_that_is_deleted_releases_whoever_waits(
    extractor: ImageExtractor, record: Path, reads: Reads, qtbot: QtBot
) -> None:
    """A document that goes without a word leaves no loader's thread waiting for good.

    **Test steps:**

    * hold an image's read with another waiting, and delete the model
    * verify the waiting load came back
    """
    model = ContentImagesModel(extractor=extractor)
    model.set_moving(True)
    show(model, record)
    reads.hold("a.png")
    Load(model.source, 0, 30)
    reads.wait_for("a.png")
    waiting = Load(model.source, 1, 30)
    qtbot.wait(50)

    model.deleteLater()
    qtbot.waitUntil(lambda: model.stopped)

    waiting.image()
    reads.release("a.png")


# endregion

# region a move of the record


def test_nothing_is_written_while_the_record_is_being_moved(
    model: ContentImagesModel, record: Path, reads: Reads, qtbot: QtBot
) -> None:
    """The move compares the original's files. What is looked at is extracted and held, the rest waits, and leaving the
    record queues nothing; once the move is over it all goes on.

    **Test steps:**

    * list a pack while its record is being moved, load an image and have what is held written
    * verify the one read, no sidecar, and nothing left over
    * end the move
    * verify the rest was read, and the image looked at not again, and that all is written
    """
    model.set_moving(True)
    show(model, record)
    assert model.source.load(1, 30).size() == QSize(60, 30)

    model.flush()
    qtbot.wait(100)
    assert (reads.sizes, reads.images) == ([], ["b.png"])
    assert not scan_sidecar_path(record).exists()
    assert model.record_left_over is None

    model.set_moving(False)
    assert model.record_left_over == record
    finish(model, qtbot)
    assert reads.images == ["b.png", "a.png", "c.png", "d.png"]
    model.flush()
    qtbot.waitUntil(scan_sidecar_path(record).exists)


# endregion

# region the active document


def test_the_active_documents_images_go_first(
    make_model: MakeModel, record: Path, tmp_path: Path, reads: Reads, qtbot: QtBot
) -> None:
    """Two documents on one disk: whichever is active has its images read before the other's, also after they changed
    places.

    **Test steps:**

    * list two packs, one active; hold a read, and ask for an image of the active one, then of the other
    * verify the active one's was read first
    * have the other active, and do the same again
    * verify the order turned
    """
    first, second = make_model(), make_model()
    for model, path in (
        (first, record),
        (second, pack_at(tmp_path / "feet", "w.png", "x.png", "y.png", "z.png")),
    ):
        model.set_moving(True)
        show(model, path)
    # what is asked for last goes first among equals, so the active one asks first
    for active, passive, held, rest in ((first, second, 0, 1), (second, first, 2, 3)):
        active.set_active(True)
        passive.set_active(False)
        name = NAMES[held]
        reads.hold(name)
        loads = [Load(first.source, held, 30)]
        reads.wait_for(name)
        for model in (active, passive):
            loads.append(Load(model.source, rest, 30))
            qtbot.wait(50)
        reads.release(name)
        assert not any(load.image().isNull() for load in loads)

    assert reads.images == ["a.png", "b.png", "x.png", "c.png", "z.png", "d.png"]


# endregion
