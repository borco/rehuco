"""Tests for the store a record's viewers and its scan share (#801).

Records, packs and sidecars are real files under ``tmp_path``, the subject being what reaches the file and when; the
timer is a stand-in run by hand.
"""

import errno
import sqlite3
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from threading import Event, Thread
from typing import Final
from unittest.mock import MagicMock

from pytest import fixture, mark, param, raises
from pytest_mock import MockerFixture
from rehuco_core import (
    ContentImageListing,
    ContentImageScanner,
    ImageScan,
    ListedImage,
    PreviewStore,
    RecordLockedError,
    RecordMovingError,
    RenameCoordinator,
    ScanKey,
    ScannedImage,
    ScanSidecar,
    ScanSidecarError,
    WorkingImage,
    read_sidecar,
    scan_key,
    scan_sidecar_path,
)
from rehuco_core.preview_store import STORE_BATCH_IMAGES, STORE_BATCH_SECONDS
from rehuco_core.record_file_lock import lock_path_for, locked_record

from rehuco_core_tests.scan_images_helpers import write_resource

MODULE: Final = "rehuco_core.preview_store"
"""The module under test, whose own names the tests patch."""

EXTENSIONS: Final = (".jpg",)


def key(number: int) -> ScanKey:
    """An image's key.

    :param number: which image.
    :returns: the key.
    """
    return f"{number}.jpg", number, "0000000a", 0


def result(number: int) -> ScannedImage:
    """An image's result, with a working image.

    :param number: which image.
    :returns: the result.
    """
    return ScannedImage(key(number), 40, 30, "abc", working=WorkingImage(512, 40, 30, b"webp %d" % number))


def written(record: Path) -> list[ScanKey]:
    """What is in a record's sidecar.

    :param record: the record.
    :returns: the keys of its rows.
    """
    return list(read_sidecar(record, ScanSidecar.scans, {}))


@fixture(name="record")
def fixture_record(tmp_path: Path) -> Path:
    """A resource of one pack of two images.

    :param tmp_path: the test's folder.
    :returns: its ``info.rehu``.
    """
    return write_resource(tmp_path / "pack one", {"a.jpg": b"first", "b.jpg": b"second"})


@fixture(name="timer", autouse=True)
def fixture_timer(mocker: MockerFixture) -> MagicMock:
    """Stand in for the batch timer; a test runs its callback by hand.

    :param mocker: pytest-mock fixture.
    :returns: the stand-in ``threading.Timer`` class.
    """
    return mocker.patch(f"{MODULE}.threading.Timer")


@fixture(name="coordinator")
def fixture_coordinator() -> RenameCoordinator:
    """A rename barrier of the test's own, so no store outlives it into another test."""
    return RenameCoordinator()


@fixture(name="store")
def fixture_store(record: Path, coordinator: RenameCoordinator) -> PreviewStore:
    """The record's store.

    :param record: the record.
    :param coordinator: the barrier.
    :returns: the store.
    """
    return PreviewStore.of(record, coordinator)


def listing_of(record: Path, extensions: tuple[str, ...] = EXTENSIONS) -> ContentImageListing:
    """A record's images as they are now.

    :param record: the record.
    :param extensions: the recognized extensions.
    :returns: the listing.
    """
    return ContentImageScanner(record, extensions).listing()


# region One store per record


def test_a_record_has_one_store_followed_through_a_rename(record: Path, coordinator: RenameCoordinator) -> None:
    """Whoever asks for a record's store gets the one in use, at the record's new path too; another record, and another
    barrier, have their own.

    **Test steps:**

    * ask twice for one record, then for another and with another barrier
    * rename the record, and ask at the new path
    * verify which are the same
    """
    store = PreviewStore.of(record, coordinator)

    assert PreviewStore.of(record, coordinator) is store
    assert PreviewStore.of(record.with_name("other.rehu"), coordinator) is not store
    assert PreviewStore.of(record) is not store

    renamed = coordinator.rename(record, "pack two")
    assert store.record == renamed
    assert PreviewStore.of(renamed, coordinator) is store


# endregion

# region Looking up


def test_an_unwritten_result_is_found(record: Path, store: PreviewStore) -> None:
    """A lookup sees what is in the file and what is not written yet, its working image too.

    **Test steps:**

    * write one image, load the store, and put another
    * verify both are found with their working images, and that the file holds the first only
    * look up an image nothing is known of, and one only measured
    """
    with ScanSidecar.open_to_write(scan_sidecar_path(record)) as sidecar:
        sidecar.write([result(1)])
    store.load()

    store.put([result(2), ScannedImage(key(3), 40, 30)])

    assert store.scan(key(1)) == store.scan(key(2)) == ImageScan(40, 30, "abc", None, 512, 40, 30, 6)
    assert list(store.scans()) == [key(1), key(2), key(3)]
    assert store.working_image(key(1)) == b"webp 1"
    assert store.working_image(key(2)) == b"webp 2"
    assert store.working_image(key(3)) is None
    assert (store.scan(key(4)), store.working_image(key(4))) == (None, None)
    assert written(record) == [key(1)]


def test_a_size_alone_takes_nothing_away(record: Path, store: PreviewStore) -> None:
    """A size read off a header keeps the working image a scan made, written or not (#801).

    **Test steps:**

    * put a scanned image and then its size alone, and verify the working image is still held
    * write, put the size alone again, write, and verify the working image is still in the file
    * put the size alone of a broken image, and verify the size is what is known of it
    """
    store.put([result(1)])
    store.put([ScannedImage(key(1), 4, 3)])
    assert store.scan(key(1)) == replace(result(1).scan, width=4, height=3)
    assert store.working_image(key(1)) == b"webp 1"

    store.write()
    store.put([ScannedImage(key(1), 8, 6)])
    assert store.scan(key(1)) == replace(result(1).scan, width=8, height=6)
    store.write()
    assert read_sidecar(record, ScanSidecar.scans, {})[key(1)] == replace(result(1).scan, width=8, height=6)
    assert store.working_image(key(1)) == b"webp 1"

    store.put([ScannedImage(key(2), error="broken")])
    store.put([ScannedImage(key(2), 4, 3)])
    assert store.scan(key(2)) == ImageScan(4, 3)


def test_loading_again_keeps_what_is_unwritten(record: Path, store: PreviewStore) -> None:
    """Rows someone else wrote are taken in, under what this store has not written yet.

    **Test steps:**

    * put a result, write another of the same image and one more past the store, and load
    * verify the store's own result stands and the other image is known
    """
    store.put([result(1)])
    with ScanSidecar.open_to_write(scan_sidecar_path(record)) as sidecar:
        sidecar.write([ScannedImage(key(1), error="broken"), result(2)])

    store.load()

    assert store.scan(key(1)) == result(1).scan
    assert store.scan(key(2)) == result(2).scan


def test_loading_to_write_says_what_is_wrong(record: Path, store: PreviewStore) -> None:
    """A scan is told about a file it may not write; a viewer is told there is nothing.

    **Test steps:**

    * load to write with no file, and verify there is nothing and no file was made
    * put another program's file there and load both ways
    """
    store.load_to_write()
    assert store.scans() == {}
    assert not scan_sidecar_path(record).exists()

    scan_sidecar_path(record).write_bytes(b"holiday pictures " * 100)
    store.load()
    assert store.scans() == {}
    with raises(ScanSidecarError):
        store.load_to_write()


# endregion

# region Batches


def test_a_full_batch_is_written_at_once(record: Path, store: PreviewStore, timer: MagicMock) -> None:
    """The sixty-fourth result writes them all, and calls the timer's write off.

    **Test steps:**

    * put one result short of a batch, and verify nothing is written
    * put one more, and verify all are, and that the timer was canceled
    """
    store.put(result(number) for number in range(STORE_BATCH_IMAGES - 1))
    assert not scan_sidecar_path(record).exists()

    store.put([result(STORE_BATCH_IMAGES)])

    assert len(written(record)) == STORE_BATCH_IMAGES
    timer.return_value.cancel.assert_called_once()


def test_sizes_alone_wait_for_the_timer(record: Path, store: PreviewStore, timer: MagicMock) -> None:
    """Sizes read off headers come by the thousand, so they never make a batch full, only a timer start.

    **Test steps:**

    * put many sizes, and verify nothing is written and the timer was started
    * put images until one short of a batch, then one more, and verify all are written
    """
    store.put(ScannedImage(key(number), 40, 30) for number in range(1000, 1000 + 2 * STORE_BATCH_IMAGES))
    store.put(result(number) for number in range(1, STORE_BATCH_IMAGES))
    timer.assert_called_once()
    assert not scan_sidecar_path(record).exists()

    store.put([result(STORE_BATCH_IMAGES)])

    assert len(written(record)) == 3 * STORE_BATCH_IMAGES


def test_a_few_results_are_written_after_a_while(record: Path, store: PreviewStore, timer: MagicMock) -> None:
    """The first unwritten result starts the one timer; the next one after its write starts another.

    **Test steps:**

    * put two results, and verify one timer of five seconds was started
    * run its callback, and verify both are written
    * put another, and verify a second timer
    """
    store.put([result(1)])
    store.put([result(2)])
    timer.assert_called_once()
    assert timer.call_args.args[0] == STORE_BATCH_SECONDS
    assert not scan_sidecar_path(record).exists()

    timer.call_args.args[1]()
    assert written(record) == [key(1), key(2)]

    store.put([result(3)])
    assert timer.call_count == 2


def test_results_are_written_when_asked(record: Path, store: PreviewStore) -> None:
    """A dock hidden or a document closed has what is there written; with nothing there, no file is made.

    **Test steps:**

    * flush an empty store, and verify no file
    * put a result and flush, and verify it is written, and its working image now read from the file
    """
    store.flush()
    assert not scan_sidecar_path(record).exists()

    store.put([result(1)])
    store.flush()

    assert written(record) == [key(1)]
    assert store.working_image(key(1)) == b"webp 1"


def test_a_result_that_comes_during_a_write_is_kept(record: Path, store: PreviewStore, mocker: MockerFixture) -> None:
    """A write lets go of what it wrote only.

    **Test steps:**

    * put a newer result of the same image, and another image, while the first is being written
    * verify the file has the first, the store the newer, and the next write both
    """
    newer = ScannedImage(key(1), error="broken")
    write = ScanSidecar.write

    def putting(sidecar: ScanSidecar, images: list[ScannedImage]) -> None:
        write(sidecar, images)
        store.put([newer, result(2)])

    patched = mocker.patch.object(ScanSidecar, "write", autospec=True, side_effect=putting)
    store.put([result(1)])
    store.flush()
    mocker.stop(patched)

    assert read_sidecar(record, ScanSidecar.scans, {}) == {key(1): result(1).scan}
    assert store.scan(key(1)) == newer.scan

    store.flush()
    assert read_sidecar(record, ScanSidecar.scans, {}) == {key(1): newer.scan, key(2): result(2).scan}


# endregion

# region What keeps a batch from being written


def test_a_lock_held_elsewhere_keeps_the_batch(
    record: Path, store: PreviewStore, mocker: MockerFixture, timer: MagicMock
) -> None:
    """A viewer says nothing of it, and the batch goes with the next write; whoever asked for an error gets it.

    **Test steps:**

    * put a result while someone else's lock is beside the record, and flush
    * verify nothing is written, the result is still found, and an outright write raises
    * remove the lock, put another, run the timer it starts, and verify both are written
    """
    mocker.patch(f"{MODULE}.locked_record", side_effect=lambda path, *, user: locked_record(path, user=user, timeout=0))
    lock_path_for(record).write_text("someone", encoding="utf-8")
    store.put([result(1)])

    store.flush()
    assert not scan_sidecar_path(record).exists()
    assert store.working_image(key(1)) == b"webp 1"
    with raises(RecordLockedError):
        store.write()

    lock_path_for(record).unlink()
    store.put([result(2)])
    timer.call_args.args[1]()
    assert written(record) == [key(1), key(2)]


def sqlite_error(code: int) -> sqlite3.OperationalError:
    """An error SQLite raises.

    :param code: its code.
    :returns: the error.
    """
    error = sqlite3.OperationalError("refused")
    error.sqlite_errorcode = code
    return error


@mark.parametrize(
    "error",
    [
        param(PermissionError("Access is denied"), id="a folder that may not be written"),
        param(OSError(errno.EROFS, "Read-only file system"), id="a read-only volume"),
        param(sqlite_error(sqlite3.SQLITE_READONLY_DBMOVED), id="a read-only file"),
        param(sqlite3.DatabaseError("malformed"), id="a damaged file"),
        param(ScanSidecarError("another program's file"), id="another program's file"),
    ],
)
def test_a_file_that_may_not_be_written_stops_the_writing(
    record: Path, store: PreviewStore, mocker: MockerFixture, timer: MagicMock, error: Exception
) -> None:
    """The first refusal is the last try: what was measured stays known, and no working image is held for a file it
    will never reach. Whoever asks for an error still has the file tried.

    **Test steps:**

    * refuse a write, then put a full batch and flush
    * verify the file was tried once, no timer was started again, and the images' sizes are known without a working
      image
    * let it be written, write one image outright, and verify it is there and quiet writing goes on
    """
    opened = mocker.patch(f"{MODULE}.locked_record", side_effect=error)
    store.put([result(1)])
    store.flush()

    store.put(result(number) for number in range(2, STORE_BATCH_IMAGES + 5))
    store.flush()

    assert opened.call_count == 1
    timer.assert_called_once()
    assert store.scan(key(1)) == store.scan(key(2)) == ImageScan(40, 30, "abc")
    assert store.working_image(key(2)) is None

    opened.side_effect = locked_record
    store.write([result(1)])
    store.put([result(2)])
    store.flush()
    assert written(record) == [key(1), key(2)]


@mark.parametrize(
    "error",
    [
        param(OSError("the network path was not found"), id="a share that is away"),
        param(sqlite_error(sqlite3.SQLITE_BUSY), id="a file in use"),
    ],
)
def test_a_failure_that_may_pass_keeps_the_batch(
    record: Path, store: PreviewStore, mocker: MockerFixture, error: Exception
) -> None:
    """Anything that may be over by the next write is no reason to give up.

    **Test steps:**

    * fail a flush, then let the next one through
    * verify the result was written by the second
    """
    opened = mocker.patch(f"{MODULE}.locked_record", side_effect=error)
    store.put([result(1)])
    store.flush()
    assert not scan_sidecar_path(record).exists()

    opened.side_effect = locked_record
    store.flush()

    assert written(record) == [key(1)]


def test_a_write_waiting_for_another_holds_up_no_rename(
    record: Path, store: PreviewStore, coordinator: RenameCoordinator, mocker: MockerFixture
) -> None:
    """Two writes that meet a lock held elsewhere wait for it in turn, and a rename goes in between: it waits for one
    of them, never for both (#802).

    **Test steps:**

    * keep a write waiting for the record's lock, and start another behind it
    * rename another record, the first write giving up as the rename asks readers to let go, and the second only after
    * verify the rename went through
    """
    other = write_resource(record.parent.with_name("other"), {})
    waiting, give_up, renamed = Event(), Event(), Event()
    patience = iter([give_up, renamed])

    def busy(path: Path, *, user: str | None) -> None:
        del user
        waiting.set()
        assert next(patience).wait(10)
        raise RecordLockedError(lock_path_for(path), None)

    mocker.patch(f"{MODULE}.locked_record", side_effect=busy)
    coordinator.add_yield_listener(give_up.set)
    store.put([result(1)])
    writers = [Thread(target=store.flush, daemon=True) for _ in range(2)]
    writers[0].start()
    assert waiting.wait(10)
    writers[1].start()
    writers[1].join(0.1)

    try:
        assert coordinator.rename(other, "renamed").exists()
    finally:
        renamed.set()
        for writer in writers:
            writer.join(10)


def test_a_record_that_is_gone_gets_no_file(record: Path, store: PreviewStore) -> None:
    """Results of a deleted record are written nowhere.

    **Test steps:**

    * put a result, delete the record, flush and write outright
    * verify no sidecar was made and the write raised
    """
    store.put([result(1)])
    record.unlink()

    store.flush()
    with raises(FileNotFoundError, match="no longer exists"):
        store.write()

    assert not scan_sidecar_path(record).exists()


# endregion

# region A scan at the store


def test_a_scan_keeps_what_a_quiet_write_is_refused(record: Path, store: PreviewStore, mocker: MockerFixture) -> None:
    """While a scan is at the store, a file that may not be written costs no working image: the scan's own write says
    so, and once the last scan is gone the store gives up as for a viewer.

    **Test steps:**

    * refuse the writes, one before a scan begins, then one with two scans at the store, one of which ends
    * verify the image put meanwhile still has its working image, and an outright write raises
    * end the other scan and flush, and verify the working image is let go
    """
    mocker.patch(f"{MODULE}.locked_record", side_effect=PermissionError("Access is denied"))
    store.put([result(1)])
    store.flush()
    assert store.working_image(key(1)) is None

    with store.scanning():
        with store.scanning():
            store.put([result(2)])
        store.flush()
        assert store.working_image(key(2)) == b"webp 2"
        with raises(PermissionError):
            store.write()

    store.flush()
    assert store.working_image(key(2)) is None
    assert not scan_sidecar_path(record).exists()


def test_a_scan_that_ends_leaves_no_write_behind(store: PreviewStore, timer: MagicMock, mocker: MockerFixture) -> None:
    """When a scan is over, however it ended, no write is to come and none is running; the next result is written as
    any other.

    **Test steps:**

    * put a result with a scan at the store, hold a write of it, and end the scan with an error on another thread
    * verify the scan has not ended, then let the write go and verify it does
    * put another result in a scan that ends, and verify the timer was called off, and starts again with the next
    """
    writing, release, ended = Event(), Event(), Event()
    write = ScanSidecar.write

    def held(sidecar: ScanSidecar, images: list[ScannedImage]) -> None:
        writing.set()
        assert release.wait(10)
        write(sidecar, images)

    def scan() -> None:
        with suppress(RuntimeError), store.scanning():
            assert writing.wait(10)
            raise RuntimeError("the share is gone")
        ended.set()

    patched = mocker.patch.object(ScanSidecar, "write", autospec=True, side_effect=held)
    scanning = Thread(target=scan, daemon=True)
    scanning.start()
    store.put([result(1)])
    writer = Thread(target=store.flush, daemon=True)
    writer.start()
    assert not ended.wait(0.1)
    release.set()
    assert ended.wait(10)
    writer.join(10)
    mocker.stop(patched)

    timer.reset_mock()
    with store.scanning():
        store.put([result(2)])
        timer.return_value.cancel.assert_not_called()
    timer.return_value.cancel.assert_called_once()
    store.put([result(3)])
    assert timer.call_count == 2


# endregion

# region A move of the record


def test_nothing_is_written_while_the_record_moves(
    record: Path, store: PreviewStore, coordinator: RenameCoordinator, timer: MagicMock
) -> None:
    """A copying move compares the original's files, so the sidecar must not change under it; what gathered is written
    where the record ends up.

    **Test steps:**

    * write one image and put another, then pause and take the file's bytes and date
    * put a full batch, flush, and verify the file is as it was, no timer runs, and asking for an error gets one
    * move the record, resume, run the timer that starts, and verify everything is at the new place
    """
    path = scan_sidecar_path(record)
    store.write([result(0)])
    store.put([result(1)])
    store.pause_writes()
    timer.return_value.cancel.assert_called_once()
    before = (path.read_bytes(), path.stat().st_mtime_ns)
    timer.reset_mock()

    store.put(result(number) for number in range(2, STORE_BATCH_IMAGES + 2))
    store.flush()

    assert (path.read_bytes(), path.stat().st_mtime_ns) == before
    timer.assert_not_called()
    with raises(RecordMovingError):
        store.write()
    with raises(RecordMovingError):
        store.load_to_write()

    moved = coordinator.rename(record, "pack two")
    store.resume_writes()
    timer.call_args.args[1]()

    assert len(written(moved)) == STORE_BATCH_IMAGES + 2
    assert not path.exists()


def test_pausing_waits_for_a_write_that_is_running(store: PreviewStore, mocker: MockerFixture) -> None:
    """Once the pause has returned, no write is left for the move to meet.

    **Test steps:**

    * hold a write in the middle on another thread, and pause from a third
    * verify the pause has not returned, then let the write go and verify it does
    """
    writing, release, paused = Event(), Event(), Event()
    write = ScanSidecar.write

    def held(sidecar: ScanSidecar, images: list[ScannedImage]) -> None:
        writing.set()
        assert release.wait(10)
        write(sidecar, images)

    mocker.patch.object(ScanSidecar, "write", autospec=True, side_effect=held)
    writer = Thread(target=store.write, args=([result(1)],), daemon=True)
    writer.start()
    assert writing.wait(10)

    pauser = Thread(target=lambda: (store.pause_writes(), paused.set()), daemon=True)
    pauser.start()
    assert not paused.wait(0.1)

    release.set()
    assert paused.wait(10)
    writer.join(10)
    pauser.join(10)


def test_the_gui_pauses_without_waiting(record: Path, store: PreviewStore, mocker: MockerFixture) -> None:
    """A write can wait for the record's lock, which the GUI thread never does: it has the pause at once, and only
    writes that have not begun are stopped (#804).

    **Test steps:**

    * hold a write in the middle on another thread, and pause without waiting
    * verify the pause returned with the write still held, and that a flush after it writes nothing
    """
    writing, release = Event(), Event()
    opened = ScanSidecar.open_to_write

    def held(path: Path) -> ScanSidecar:
        writing.set()
        assert release.wait(10)
        return opened(path)

    mocker.patch.object(ScanSidecar, "open_to_write", side_effect=held)
    store.put([result(1)])
    writer = Thread(target=store.flush, daemon=True)
    writer.start()
    assert writing.wait(10)

    store.pause_writes(wait=False)

    assert writer.is_alive()
    release.set()
    writer.join(10)
    store.put([result(2)])
    store.flush()
    assert written(record) == [key(1)]


def test_a_store_says_that_its_writes_are_refused(store: PreviewStore, mocker: MockerFixture) -> None:
    """Whoever extracts what nobody asked to see stops when nothing of it is kept (#804).

    **Test steps:**

    * verify a new store refuses nothing
    * have a quiet write refused, and verify it says so
    """
    assert not store.writes_refused
    mocker.patch.object(ScanSidecar, "open_to_write", side_effect=PermissionError("read-only"))
    store.put([result(1)])

    store.flush()

    assert store.writes_refused


def test_a_move_with_nothing_gathered_starts_no_timer(store: PreviewStore, timer: MagicMock) -> None:
    """The end of a move is no reason to write by itself.

    **Test steps:**

    * pause and resume an empty store
    * verify no timer was started
    """
    store.pause_writes()
    store.resume_writes()

    timer.assert_not_called()


# endregion

# region The listing


def test_a_listing_is_written_with_the_images(record: Path, store: PreviewStore, mocker: MockerFixture) -> None:
    """The listing goes with a batch, never makes a file by itself, and is written again only when it differs.

    **Test steps:**

    * take a listing and write, and verify there is no file
    * write a result, and verify the listing is there
    * take the same listing again and one with the pack renamed, and verify only the second was written
    """
    listing = listing_of(record)
    store.take_listing(listing, record)
    store.write()
    assert not scan_sidecar_path(record).exists()

    store.write([ScannedImage(scan_key(listing.entries[0]), 1, 1)])
    listed = read_sidecar(record, ScanSidecar.listing, ())
    assert [(one.archive, one.key[0]) for one in listed] == [("pack.zip", "a.jpg"), ("pack.zip", "b.jpg")]

    replaced = mocker.spy(ScanSidecar, "replace_listing")
    store.take_listing(listing_of(record), record)
    store.write()
    replaced.assert_not_called()

    (record.parent / "pack.zip").rename(record.parent / "renamed.zip")
    store.take_listing(listing_of(record), record)
    store.write()
    replaced.assert_called_once()
    assert [one.archive for one in read_sidecar(record, ScanSidecar.listing, ())] == ["renamed.zip", "renamed.zip"]


def test_a_listing_that_comes_during_a_write_is_kept(record: Path, store: PreviewStore, mocker: MockerFixture) -> None:
    """A write lets go of the listing it wrote only.

    **Test steps:**

    * take a newer listing, of a pack with one more image, while the first is being written
    * verify the next write stores the newer
    """
    listing = listing_of(record)
    (record.parent / "loose.jpg").write_bytes(b"loose")
    newer = listing_of(record)
    replace_listing = ScanSidecar.replace_listing

    def taking(sidecar: ScanSidecar, listed: tuple[ListedImage, ...]) -> None:
        replace_listing(sidecar, listed)
        store.take_listing(newer, record)

    patched = mocker.patch.object(ScanSidecar, "replace_listing", autospec=True, side_effect=taking)
    store.take_listing(listing, record)
    store.write([ScannedImage(scan_key(listing.entries[0]), 1, 1)])
    mocker.stop(patched)
    assert len(read_sidecar(record, ScanSidecar.listing, ())) == 2

    store.write()

    assert len(read_sidecar(record, ScanSidecar.listing, ())) == 3


def test_images_that_are_gone_are_forgotten(record: Path, store: PreviewStore) -> None:
    """An image a complete listing does not have is forgotten, written or not; one that comes back is known again.

    **Test steps:**

    * write one image that is in the pack and one that is not, put another that is not, and take the listing
    * verify both strangers are forgotten at once and in the file, even when it is loaded again first
    * put one of them again, and verify it is written
    """
    here = scan_key(listing_of(record).entries[0])
    store.write([ScannedImage(here, 1, 1), result(1)])
    store.put([result(2)])

    assert store.take_listing(listing_of(record), record) == 2
    assert list(store.scans()) == [here]
    store.load()
    assert list(store.scans()) == [here]
    store.write()
    assert key(1) not in written(record) and key(2) not in written(record)

    store.take_listing(listing_of(record), record)
    store.write([result(1)])
    assert key(1) in written(record)


def test_an_incomplete_listing_says_nothing(record: Path, store: PreviewStore) -> None:
    """With an archive unread, a missing image may be in it, and the listing is not the pack's.

    **Test steps:**

    * write an image that is not in the pack, damage a second archive and take the listing
    * verify the image is kept and no listing is written
    """
    store.write([result(1)])
    (record.parent / "damaged.zip").write_bytes(b"damaged")

    assert store.take_listing(listing_of(record), record) == 0
    store.write()

    assert written(record) == [key(1)]
    assert read_sidecar(record, ScanSidecar.listing, None) == ()


def test_an_image_hidden_by_the_settings_is_kept(record: Path, store: PreviewStore) -> None:
    """The extensions and the exclusions are this machine's, the sidecar everyone's: what they leave out of a listing
    stays, and what is gone as well goes.

    **Test steps:**

    * write the pack's images, a loose PNG's, and a stranger's
    * take a listing that leaves the PNG out by its extension, and the pack by a pattern
    * verify only the stranger is forgotten, and the listing written is the one taken
    """
    (record.parent / "loose.png").write_bytes(b"loose")
    images = [scan_key(entry) for entry in listing_of(record, (".jpg", ".png")).entries]
    assert len(images) == 3
    store.write([*(ScannedImage(image, 1, 1) for image in images), result(1)])

    hiding = ContentImageScanner(record, EXTENSIONS, None, ("pack.*",)).listing()
    assert not hiding.entries
    assert store.take_listing(hiding, record) == 1
    store.write()

    assert sorted(written(record)) == sorted(images)


def test_a_check_that_could_not_read_everything_forgets_nothing(
    record: Path, store: PreviewStore, mocker: MockerFixture
) -> None:
    """The share may go between the listing and the look at what is hidden.

    **Test steps:**

    * write a stranger, take a listing, and make the second look miss an archive
    * verify the stranger is kept
    """
    store.write([result(1)])
    listing = listing_of(record)
    mocker.patch.object(
        ContentImageScanner, "listing", return_value=ContentImageListing((), (record.parent / "pack.zip",))
    )

    assert store.take_listing(listing, record) == 0
    assert store.scan(key(1)) is not None


def test_a_listing_from_before_a_rename_is_ignored(
    record: Path, store: PreviewStore, coordinator: RenameCoordinator
) -> None:
    """Its files are not where it says, which is no reason to forget them.

    **Test steps:**

    * write a stranger, take a listing's data, rename the record, and hand the listing over
    * verify nothing is forgotten
    """
    store.write([result(1)])
    listing = listing_of(record)
    coordinator.rename(record, "pack two")

    assert store.take_listing(listing, record) == 0
    assert store.scan(key(1)) is not None


# endregion
