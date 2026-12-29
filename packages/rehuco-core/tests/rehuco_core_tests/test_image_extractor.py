"""Tests for the one image extractor (#802): who is read next, what is read once, and what its askers are told.

Packs are real files under ``tmp_path``. The disk has one read slot here, as a server has, and a test fills it by
holding a read; nothing is ordered by time.
"""

import io
from collections.abc import Callable, Iterator
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Thread
from typing import Any, Final
from unittest.mock import MagicMock

from borco_core import Device, StorageKind
from PIL import Image
from pytest import LogCaptureFixture, fixture, mark, param, raises
from pytest_mock import MockerFixture
from rehuco_core import (
    ArchiveCache,
    ContentImageEntry,
    ContentImageScanner,
    Extraction,
    ImageAsker,
    ImageExtractor,
    ImageScan,
    PreviewStore,
    ReadRank,
    RenameCoordinator,
    ScanKey,
    ServerGates,
    scan_key,
)
from rehuco_core.image_scanning import scan_image

from rehuco_core_tests.scan_images_helpers import WAIT_SECONDS, HeldReads, encoded, write_resource

MODULE: Final = "rehuco_core.image_extractor"
"""The module under test, whose own names the tests patch."""

GATE_MODULE: Final = "rehuco_core.server_gate"
"""Where a disk's read slots are counted, and a path's server is found."""

PACK: Final = {f"{name}.jpg": encoded(60, 40) for name in "abcd"}
"""Four images."""


class Answers:
    """What an asker was told, in order."""

    def __init__(self) -> None:
        self.__queue: Final[Queue[Extraction]] = Queue()

    def __call__(self, extraction: Extraction) -> None:
        """Take an answer.

        :param extraction: the answer.
        """
        self.__queue.put(extraction)

    def next(self) -> Extraction:
        """Wait for the next answer.

        :returns: the answer.
        """
        return self.__queue.get(timeout=WAIT_SECONDS)

    def names(self, count: int) -> list[str]:
        """Wait for some answers.

        :param count: how many.
        :returns: the names of their images.
        """
        return [self.next().entry.name for _ in range(count)]


class HeldDecodes:  # pylint: disable=too-few-public-methods
    """Every decode, kept waiting until :meth:`release`.

    :param mocker: pytest-mock fixture.
    """

    def __init__(self, mocker: MockerFixture) -> None:
        self.begun: Final[Queue[str]] = Queue()
        """The images whose decode has begun."""
        self.__released: Final = Event()

        def held(key: ScanKey, *args: Any) -> object:
            self.begun.put(key[0])
            assert self.__released.wait(WAIT_SECONDS)
            return scan_image(key, *args)

        mocker.patch(f"{MODULE}.scan_image", side_effect=held)

    def release(self) -> None:
        """Let every decode go on."""
        self.__released.set()


@fixture(name="timer", autouse=True)
def fixture_timer(mocker: MockerFixture) -> MagicMock:
    """Stand in for the timers of the store and of the archives, so nothing is written or closed behind a test.

    :param mocker: pytest-mock fixture.
    :returns: the stand-in ``threading.Timer`` class.
    """
    return mocker.patch("rehuco_core.preview_store.threading.Timer")


@fixture(name="one_slot", autouse=True)
def fixture_one_slot(mocker: MockerFixture) -> None:
    """Let one read run at a time on a disk.

    :param mocker: pytest-mock fixture.
    """
    mocker.patch(f"{GATE_MODULE}.LOCAL_READ_SLOTS", 1)


@fixture(name="record")
def fixture_record(tmp_path: Path) -> Path:
    """A resource of one pack of four images.

    :param tmp_path: the test's folder.
    :returns: its ``info.rehu``.
    """
    return write_resource(tmp_path / "pack one", PACK)


@fixture(name="coordinator")
def fixture_coordinator() -> RenameCoordinator:
    """A rename barrier of the test's own."""
    return RenameCoordinator()


@fixture(name="store")
def fixture_store(record: Path, coordinator: RenameCoordinator) -> PreviewStore:
    """The record's store.

    :param record: the record.
    :param coordinator: the barrier.
    :returns: the store.
    """
    return PreviewStore.of(record, coordinator)


@fixture(name="extractor")
def fixture_extractor() -> ImageExtractor:
    """An extractor of two threads, with gates of its own."""
    return ImageExtractor(ServerGates(), workers=2)


@fixture(name="job")
def fixture_job(extractor: ImageExtractor, store: PreviewStore, coordinator: RenameCoordinator) -> Iterator[ImageAsker]:
    """A scan's asker.

    :param extractor: the extractor.
    :param store: the record's store.
    :param coordinator: the barrier.
    :yields: the asker, closed after the test.
    """
    with extractor.asker(store, coordinator, ReadRank.JOB) as asker:
        yield asker


@fixture(name="viewer")
def fixture_viewer(
    extractor: ImageExtractor, store: PreviewStore, coordinator: RenameCoordinator
) -> Iterator[ImageAsker]:
    """A viewer's asker of the same record.

    :param extractor: the extractor.
    :param store: the record's store.
    :param coordinator: the barrier.
    :yields: the asker, closed after the test.
    """
    with extractor.asker(store, coordinator, ReadRank.ACTIVE_VIEWER) as asker:
        yield asker


def images_of(record: Path) -> list[ContentImageEntry]:
    """A record's images.

    :param record: the record.
    :returns: them, by name.
    """
    return sorted(ContentImageScanner(record, (".jpg",)).listing().entries, key=lambda entry: entry.name)


# region What is extracted


def test_an_image_is_extracted_into_the_store(record: Path, store: PreviewStore, job: ImageAsker) -> None:
    """What comes back is what the store has; an image it has is not asked for again, and nobody is told of it.

    **Test steps:**

    * ask for an image, and look it up in the store once the answer is there
    * ask again for it and for its size alone, then for a working image of another size
    * verify only the last was asked for
    """
    entry, answers = images_of(record)[0], Answers()

    assert job.ask(entry, 32, answers)
    answer = answers.next()

    assert answer.entry == entry
    assert answer.unreadable is None
    assert answer.image is not None
    scan = store.scan(scan_key(entry))
    assert scan == answer.image.scan
    assert scan is not None and scan.is_finished(32)
    assert store.working_image(scan_key(entry))

    assert not job.ask(entry, 32, answers)
    assert not job.ask(entry, None, answers)
    assert job.ask(entry, 16, answers)
    assert answers.next().image is not None


def test_a_size_alone_is_read_off_the_header(record: Path, store: PreviewStore, job: ImageAsker) -> None:
    """A request with no working image size measures the image and keeps nothing else.

    **Test steps:**

    * ask for an image's size
    * verify the store knows it and no more
    """
    entry, answers = images_of(record)[0], Answers()

    assert job.ask(entry, None, answers)

    image = answers.next().image
    assert image is not None and image.is_size_only
    assert store.scan(scan_key(entry)) == ImageScan(60, 40)


@mark.parametrize("working_size", [param(None, id="its size"), param(32, id="its working image")])
def test_a_damaged_image_is_never_stored_as_good(
    record: Path, store: PreviewStore, job: ImageAsker, working_size: int | None
) -> None:
    """Bytes that do not match the archive's own checksum make the image broken, or tell nothing of its size.

    **Test steps:**

    * change one byte of a small image inside its archive, and ask for it
    * verify it came back broken with a reason, or with nothing
    """
    pack = record.parent / "pack.zip"
    data = bytearray(pack.read_bytes())
    data[data.index(PACK["a.jpg"]) + 300] ^= 0xFF
    pack.write_bytes(data)
    entry, answers = images_of(record)[0], Answers()

    job.ask(entry, working_size, answers)
    answer = answers.next()

    assert answer.unreadable is None
    if working_size is None:
        assert answer.image is None
        assert store.scan(scan_key(entry)) is None
    else:
        assert answer.image is not None and answer.image.error
        scan = store.scan(scan_key(entry))
        assert scan is not None and scan.error and scan.width is None
        # which is known by now, and not tried again
        assert not job.ask(entry, working_size, answers)


@mark.parametrize("working_size", [param(None, id="its size"), param(32, id="its working image")])
def test_an_archive_that_cannot_be_read_says_nothing_of_the_image(
    record: Path, store: PreviewStore, job: ImageAsker, working_size: int | None
) -> None:
    """An archive that is gone is said to be unreadable, and nothing is stored of its images.

    **Test steps:**

    * list the images, delete the pack and ask for one
    * verify the answer names the pack, and the store knows nothing
    """
    entry, answers = images_of(record)[0], Answers()
    (record.parent / "pack.zip").unlink()

    job.ask(entry, working_size, answers)
    answer = answers.next()

    assert answer.image is None
    assert answer.unreadable is not None and answer.unreadable.path == record.parent / "pack.zip"
    assert store.scan(scan_key(entry)) is None


# endregion

# region Asked for twice


def test_an_image_asked_for_twice_is_read_once(
    record: Path, job: ImageAsker, viewer: ImageAsker, mocker: MockerFixture
) -> None:
    """Whoever asks for an image already in work gets it when it is done, its pixels too.

    **Test steps:**

    * have a scan ask for an image, and a viewer while it is being read
    * verify both were told, the viewer handed the pixels, and it was read once
    """
    reads = HeldReads(mocker, "a.jpg")
    entry, scans, views = images_of(record)[0], Answers(), Answers()
    pixels: list[tuple[int, int]] = []

    job.ask(entry, 32, scans)
    reads.wait_for("a.jpg")
    assert viewer.ask(entry, 32, views, lambda image: pixels.append(image.size))
    reads.release("a.jpg")

    assert scans.next() is views.next()
    assert reads.names == ["a.jpg"]
    assert pixels == [(32, 21)]


def test_a_viewer_lifts_a_scans_image(record: Path, job: ImageAsker, viewer: ImageAsker, mocker: MockerFixture) -> None:
    """An image a scan waits for is read ahead of the scan's others once a viewer wants it, and what a viewer asked
    for again goes ahead of what it asked for since.

    **Test steps:**

    * while a scan's first image is being read, have the scan ask for the others
    * have a viewer ask for the last two, then again for the last but one
    * verify the order they were read in
    """
    reads = HeldReads(mocker, "a.jpg")
    images, answers = images_of(record), Answers()
    for entry in images:
        job.ask(entry, 32, answers)
        reads.wait_for("a.jpg")

    for entry in (images[2], images[3], images[2]):
        viewer.ask(entry, 32, lambda _: None)
    reads.release("a.jpg")

    answers.names(4)
    assert reads.names == ["a.jpg", "c.jpg", "d.jpg", "b.jpg"]


def test_a_scan_does_not_lower_a_viewers_image(
    record: Path, job: ImageAsker, viewer: ImageAsker, mocker: MockerFixture
) -> None:
    """A scan asking for an image a viewer waits for changes nothing about its turn, and neither does its withdrawing.

    **Test steps:**

    * while an image is being read, have a scan ask for the other three, and a viewer for the last two, before the scan
    * have the scan withdraw the last, and verify the viewer's were read before the second
    """
    reads = HeldReads(mocker, "a.jpg")
    images, answers = images_of(record), Answers()
    job.ask(images[0], 32, answers)
    reads.wait_for("a.jpg")

    job.ask(images[1], 32, answers)
    for entry in images[2:]:
        viewer.ask(entry, 32, lambda _: None)
        job.ask(entry, 32, answers)
    assert job.withdraw(images[3]) == 1
    reads.release("a.jpg")

    assert sorted(answers.names(3)) == ["a.jpg", "b.jpg", "c.jpg"]
    assert reads.names == ["a.jpg", "d.jpg", "c.jpg", "b.jpg"]


# endregion

# region Taken back


def test_a_withdrawn_image_is_never_read(record: Path, job: ImageAsker, mocker: MockerFixture) -> None:
    """What still waits is taken back, one image or all, and its asker told nothing; the image being read is finished
    and told of.

    **Test steps:**

    * while the first image is being read, ask for the other three
    * take back the second, then the first, then all, and verify how many each time
    * verify only the first was read and told of
    """
    reads = HeldReads(mocker, "a.jpg")
    images, answers = images_of(record), Answers()
    job.ask(images[0], 32, answers)
    reads.wait_for("a.jpg")
    for entry in images[1:]:
        job.ask(entry, 32, answers)

    assert job.withdraw(images[1]) == 1
    assert job.withdraw(images[0]) == 0
    assert job.withdraw() == 2
    assert job.withdraw() == 0
    reads.release("a.jpg")

    assert answers.names(1) == ["a.jpg"]
    # asked for last and told of next, so none of the others was
    job.ask(images[3], 32, answers)
    assert answers.names(1) == ["d.jpg"]
    assert reads.names == ["a.jpg", "d.jpg"]


def test_a_viewer_that_withdraws_leaves_the_scans_request(
    record: Path, job: ImageAsker, viewer: ImageAsker, mocker: MockerFixture
) -> None:
    """An image a viewer no longer wants is the scan's again, and waits among the scan's.

    **Test steps:**

    * while an image is being read, have a scan ask for two more, and a viewer for the second of them
    * have the viewer withdraw, and the scan ask for a fourth
    * verify the scan was told of all, in the order it asked, and the viewer of none
    """
    reads = HeldReads(mocker, "a.jpg")
    images, answers = images_of(record), Answers()
    told = MagicMock()
    for entry in images[:3]:
        job.ask(entry, 32, answers)
        reads.wait_for("a.jpg")
    viewer.ask(images[2], 32, told)

    assert viewer.withdraw() == 1
    job.ask(images[3], 32, answers)
    reads.release("a.jpg")

    answers.names(4)
    assert reads.names == ["a.jpg", "b.jpg", "c.jpg", "d.jpg"]
    told.assert_not_called()


# endregion

# region The threads


def test_an_image_is_read_while_another_is_decoded(record: Path, job: ImageAsker, mocker: MockerFixture) -> None:
    """The slot is given back when the read ends, so one reader feeds every decoder; and no more images are in work
    than there are threads.

    **Test steps:**

    * keep every decode waiting, and ask for three images of an extractor of two threads
    * verify two are being decoded, and the third is not even read
    * let the decodes go on, and verify all three are told of
    """
    decodes, reads, answers = HeldDecodes(mocker), HeldReads(mocker), Answers()

    for entry in images_of(record)[:3]:
        job.ask(entry, 32, answers)

    assert [decodes.begun.get(timeout=WAIT_SECONDS) for _ in range(2)] == ["a.jpg", "b.jpg"]
    with raises(Empty):
        decodes.begun.get(timeout=0.1)
    assert reads.names == ["a.jpg", "b.jpg"]
    decodes.release()
    assert sorted(answers.names(3)) == ["a.jpg", "b.jpg", "c.jpg"]


def test_the_threads_end_when_nothing_is_left(record: Path, job: ImageAsker, mocker: MockerFixture) -> None:
    """No thread is kept for later, none holds the process open, and the next request starts one again.

    **Test steps:**

    * ask for an image, wait for the answer and for the thread to end
    * ask for another, and verify it is told of
    """
    started: list[Thread] = []

    def recorded(target: Callable[[], None], name: str, daemon: bool) -> Thread:
        started.append(Thread(target=target, name=name, daemon=daemon))
        return started[-1]

    mocker.patch(f"{MODULE}.threading.Thread", side_effect=recorded)
    images, answers = images_of(record), Answers()

    job.ask(images[0], 32, answers)
    answers.next()
    for thread in started:
        thread.join(WAIT_SECONDS)
        assert not thread.is_alive()
        assert thread.daemon

    job.ask(images[1], 32, answers)
    assert answers.names(1) == ["b.jpg"]


def test_a_server_that_does_not_answer_holds_up_no_other(
    record: Path, extractor: ImageExtractor, viewer: ImageAsker, tmp_path: Path, mocker: MockerFixture
) -> None:
    """A read stuck on one server leaves another's images going, even a scan's behind a viewer's.

    **Test steps:**

    * hold a viewer's read of one server, with two more of its images waiting
    * have a scan ask for an image of a record on another server
    * verify it is told of while the first read is still stuck
    """
    mocker.patch(
        f"{GATE_MODULE}.device_of",
        side_effect=lambda path: Device(StorageKind.NETWORK, Path(path.anchor), path.parent.name),
    )
    other = write_resource(tmp_path / "pack two", {"other.jpg": encoded(20, 10)})
    coordinator = RenameCoordinator()
    reads, answers = HeldReads(mocker, "a.jpg"), Answers()
    images = images_of(record)

    with (
        extractor.asker(PreviewStore.of(record, coordinator), coordinator, ReadRank.ACTIVE_VIEWER) as stuck,
        extractor.asker(PreviewStore.of(other, coordinator), coordinator, ReadRank.JOB) as scan,
    ):
        stuck.ask(images[0], 32, answers)
        reads.wait_for("a.jpg")
        for entry in images[1:3]:
            stuck.ask(entry, 32, answers)
        scan.ask(images_of(other)[0], 32, answers)

        assert answers.names(1) == ["other.jpg"]
        assert reads.names == ["a.jpg", "other.jpg"]
        reads.release("a.jpg")
        assert sorted(answers.names(3)) == ["a.jpg", "b.jpg", "c.jpg"]
    assert viewer.gate is not stuck.gate


# endregion

# region What the askers are told


def test_the_pixels_come_before_the_working_image(record: Path, store: PreviewStore, job: ImageAsker) -> None:
    """Whoever wants the pixels has them while the working image is still to be encoded and stored.

    **Test steps:**

    * ask for an image with a listener for its pixels that looks it up in the store
    * verify the pixels came first, at the working image's size, and the store did not have the image yet
    """
    entry, answers = images_of(record)[0], Answers()
    decoded: Queue[tuple[tuple[int, int], ImageScan | None]] = Queue()

    job.ask(entry, 32, answers, lambda image: decoded.put((image.size, store.scan(scan_key(entry)))))
    image = answers.next().image

    assert decoded.get_nowait() == ((32, 21), None)
    assert image is not None and image.working is not None
    assert Image.open(io.BytesIO(image.working.webp)).size == (32, 21)


def failing(_: object) -> None:
    """A listener that raises.

    :param _: what it is told.
    :raises RuntimeError: always.
    """
    raise RuntimeError("no room on screen")


@mark.parametrize(
    "ask",
    [
        param(lambda asker, entry: asker.ask(entry, 32, failing), id="the answer"),
        param(lambda asker, entry: asker.ask(entry, 32, lambda _: None, failing), id="the pixels"),
    ],
)
def test_a_listener_that_raises_costs_nobody_else(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    record: Path,
    job: ImageAsker,
    viewer: ImageAsker,
    mocker: MockerFixture,
    caplog: LogCaptureFixture,
    ask: Callable[[ImageAsker, ContentImageEntry], bool],
) -> None:
    """A viewer that fails to take an image is logged; the scan that wanted it too gets it, and the next one.

    **Test steps:**

    * have a viewer whose listener raises ask for an image first, and a scan while it is being read
    * verify the scan was told of it and of another, and the failure was logged
    """
    reads = HeldReads(mocker, "a.jpg")
    images, answers = images_of(record), Answers()

    ask(viewer, images[0])
    reads.wait_for("a.jpg")
    job.ask(images[0], 32, answers)
    reads.release("a.jpg")
    assert answers.next().image is not None

    job.ask(images[1], 32, answers)
    assert answers.names(1) == ["b.jpg"]
    assert "no room on screen" in caplog.text


def test_a_result_that_cannot_be_stored_is_still_told(
    record: Path, store: PreviewStore, job: ImageAsker, mocker: MockerFixture, caplog: LogCaptureFixture
) -> None:
    """Nobody is left waiting for an answer, whatever goes wrong in the store.

    **Test steps:**

    * make the store raise as it takes a result, and ask for an image
    * verify the asker was told, and the failure logged
    """
    mocker.patch.object(store, "put", side_effect=RuntimeError("out of memory"))
    answers = Answers()

    job.ask(images_of(record)[0], 32, answers)

    assert answers.names(1) == ["a.jpg"]
    assert "a.jpg could not be stored" in caplog.text


# endregion

# region The archives


def test_the_archives_are_closed_after_the_last_user(
    record: Path,
    extractor: ImageExtractor,
    store: PreviewStore,
    coordinator: RenameCoordinator,
    mocker: MockerFixture,
) -> None:
    """A record's askers share its open archives, which close with the last asker, or with the last read of one that
    closed in the middle; whoever comes later opens its own.

    **Test steps:**

    * open two askers, and close one of them twice: nothing is closed
    * have the other close while its image is being read: still nothing, until the read is over
    * verify a later asker has archives of its own
    """
    reads, answers = HeldReads(mocker, "a.jpg"), Answers()
    closed = mocker.spy(ArchiveCache, "close")
    first = extractor.asker(store, coordinator, ReadRank.VIEWER)
    second = extractor.asker(store, coordinator, ReadRank.JOB)
    assert first.reads is second.reads

    first.close()
    first.close()
    second.ask(images_of(record)[0], 32, answers)
    reads.wait_for("a.jpg")
    second.close()
    assert closed.call_count == 0

    reads.release("a.jpg")
    answers.next()
    closed.assert_called_once_with(second.reads.cache)
    with extractor.asker(store, coordinator, ReadRank.JOB) as later:
        assert later.reads is not second.reads


def test_a_closed_asker_is_asked_for_nothing(
    record: Path, extractor: ImageExtractor, store: PreviewStore, coordinator: RenameCoordinator
) -> None:
    """A viewer that asks while it is being torn down gets nothing, and costs the extractor no thread.

    **Test steps:**

    * close an asker, and ask it for an image
    * verify nothing was asked for, and another asker of an extractor of one thread still gets the image
    """
    single = ImageExtractor(ServerGates(), workers=1)
    entry, told, answers = images_of(record)[0], MagicMock(), Answers()
    for one in (extractor, single):
        closed = one.asker(store, coordinator, ReadRank.VIEWER)
        closed.close()
        assert not closed.ask(entry, 32, told)

    with single.asker(store, coordinator, ReadRank.JOB) as later:
        assert later.ask(entry, 32, answers)
        assert answers.names(1) == ["a.jpg"]
    told.assert_not_called()


def test_idle_archives_are_closed_on_request(record: Path, job: ImageAsker) -> None:
    """An asker about to do something else for a while leaves no archive open.

    **Test steps:**

    * ask for an image, then close the idle archives
    * verify the pack can be deleted, and the next image says the pack is gone
    """
    images, answers = images_of(record), Answers()
    job.ask(images[0], 32, answers)
    answers.next()

    job.close_idle_archives()
    (record.parent / "pack.zip").unlink()

    job.ask(images[1], 32, answers)
    assert answers.next().unreadable is not None


# endregion
