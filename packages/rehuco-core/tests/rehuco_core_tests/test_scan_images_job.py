"""Tests for the image scan as a task-queue job (#323).

Packs, records and sidecars are real files under ``tmp_path``, the subject being what is on disk after each run; the
share's presence is patched, as is the clock where a test is about it.
"""

import io
import json
import sqlite3
import zipfile
from collections.abc import Callable
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
from typing import Any, Final

from borco_core import Presence
from PIL import Image
from pytest import LogCaptureFixture, fixture, mark, raises
from pytest_mock import MockerFixture
from rehuco_core import (
    DEFAULT_TASK_JOB_REGISTRY,
    PROGRESS_UNIT_IMAGES,
    SCAN_IMAGES_KIND,
    ArchiveCache,
    ContentImageListing,
    ContentImageScanner,
    ImageExtractor,
    ImageScan,
    JobCanceled,
    JobFailed,
    JobOutcome,
    JobPaused,
    JobState,
    JobWaiting,
    RenameCoordinator,
    ScanImagesJob,
    ScanKey,
    ScannedImage,
    ScanSidecar,
    ServerGates,
    TaskQueue,
    read_sidecar,
    scan_key,
    scan_sidecar_path,
)
from rehuco_core.archive_cache import HEADER_BYTES
from rehuco_core.image_scanning import scan_image
from rehuco_core.record_file_lock import lock_path_for, locked_record
from rehuco_core.save_record_job import LOCKED_RETRY_SECONDS, OFFLINE_RETRY_SECONDS

from rehuco_core_tests.scan_images_helpers import RECORD_ID, encoded, write_pack, write_resource
from rehuco_core_tests.test_checksum_jobs import FinishedListener

MODULE: Final = "rehuco_core.scan_images_job"
"""The module under test, whose own names the tests patch."""

EXTRACTOR_MODULE: Final = "rehuco_core.image_extractor"
"""Where the images are read and decoded."""

STORE_MODULE: Final = "rehuco_core.preview_store"
"""Where the sidecar is opened under the record's lock."""

PACK: Final = {"a.jpg": encoded(60, 40), "b.jpg": encoded(40, 60), "c.jpg": encoded(50, 50)}
"""Three images, no two of one size."""


class Control:
    """The engine's face to a job, recording its reports and doing something at one of them.

    :param at: how many images are done when ``then`` is called.
    :param then: what to do.
    """

    def __init__(self, at: int = -1, then: Callable[[], object] = lambda: None) -> None:
        self.reports: Final[list[tuple[int, int | None]]] = []
        self.__at = at
        self.__then: Final = then

    def report(self, done: int, total: int | None = None) -> None:
        """Record a report, and act once at the one asked for.

        :param done: images finished.
        :param total: images in all.
        """
        self.reports.append((done, total))
        if done == self.__at:
            self.__at = -1
            self.__then()

    def begin(self, step: str | None) -> None:
        """Ignore a step: a scan has none."""

    def pace(self, rate: float | None, remaining: float | None) -> None:
        """Ignore a speed: a scan reports none."""

    def capture(self) -> bool:
        """Ignore a state handed over: a scan hands none."""
        return True

    def changed(self) -> None:
        """Ignore a job's say changing."""


@fixture(name="record")
def fixture_record(tmp_path: Path) -> Path:
    """A resource of one pack of three images.

    :param tmp_path: the test's folder.
    :returns: its ``info.rehu``.
    """
    return write_resource(tmp_path / "pack one", PACK)


@fixture(name="scanned")
def fixture_scanned(mocker: MockerFixture) -> list[str]:
    """The names of the images actually decoded, in order.

    :param mocker: pytest-mock fixture.
    :returns: the list, growing as the test runs scans.
    """
    names: list[str] = []

    def recording(key: ScanKey, *args: Any) -> object:
        names.append(key[0])
        return scan_image(key, *args)

    mocker.patch(f"{EXTRACTOR_MODULE}.scan_image", side_effect=recording)
    return names


@fixture(name="one_by_one")
def fixture_one_by_one(mocker: MockerFixture) -> ImageExtractor:
    """An extractor of one thread, and a job that asks it for one image at a time: for a test about the moment between
    two images, or about how many are written together.

    :param mocker: pytest-mock fixture.
    :returns: the extractor, to be handed to the job.
    """
    mocker.patch(f"{MODULE}.ASKED_PER_WORKER", 1)
    return ImageExtractor(ServerGates(), workers=1)


def scans(record: Path) -> dict[str, ImageScan]:
    """What a record's sidecar holds.

    :param record: the record.
    :returns: each image's scan, by its name.
    """
    return {key[0]: scan for key, scan in read_sidecar(record, ScanSidecar.scans, {}).items()}


def run(job: ScanImagesJob, control: Control | None = None) -> JobOutcome:
    """Run a job to its end.

    :param job: the job.
    :param control: its control.
    :returns: its outcome.
    """
    job.run(control if control is not None else Control())
    assert job.outcome is not None
    return job.outcome


def impatient_lock(mocker: MockerFixture) -> None:
    """Make a busy record lock give up at once instead of after its two seconds.

    :param mocker: pytest-mock fixture.
    """
    mocker.patch(
        f"{STORE_MODULE}.locked_record", side_effect=lambda path, *, user: locked_record(path, user=user, timeout=0)
    )


# region A whole run


def test_a_scan_fills_the_sidecar(record: Path) -> None:
    """Every image, in an archive or loose, gets its size, its hash and a working image; the outcome is clean, and
    nothing but the sidecar is left beside the record.

    **Test steps:**

    * scan a resource with a pack and a loose image, by the size of 32
    * verify the rows, the outcome, the progress reported, and the folder's files
    """
    (record.parent / "loose.png").write_bytes(encoded(20, 10, "PNG"))
    control = Control()

    outcome = run(ScanImagesJob(record, working_size=32), control)

    found = scans(record)
    assert {
        name: (scan.width, scan.height, scan.working_width, scan.working_height) for name, scan in found.items()
    } == {
        "loose.png": (20, 10, 20, 10),
        "a.jpg": (60, 40, 32, 21),
        "b.jpg": (40, 60, 21, 32),
        "c.jpg": (50, 50, 32, 32),
    }
    assert all(scan.xxh3 and scan.made_for == 32 and scan.error is None for scan in found.values())
    assert outcome == JobOutcome("Images scanned: 4 of 4", True)
    assert control.reports == [(done, 4) for done in range(5)]
    assert sorted(path.name for path in record.parent.iterdir()) == [
        "info.rehu",
        "info.rehuimg",
        "loose.png",
        "pack.zip",
    ]


def test_a_second_scan_reads_nothing_again(record: Path, scanned: list[str]) -> None:
    """What is finished is passed over, and reported as done from the start.

    **Test steps:**

    * scan twice
    * verify the second run decoded nothing and reported all of it done
    """
    run(ScanImagesJob(record))
    scanned.clear()
    control = Control()

    outcome = run(ScanImagesJob(record), control)

    assert scanned == []
    assert control.reports == [(3, 3)]
    assert outcome.clean


def test_a_resource_with_no_images_gets_no_sidecar(record: Path) -> None:
    """There is nothing to keep about no images, so no file is made.

    **Test steps:**

    * scan a resource whose pack holds a text file only
    * verify the outcome and that there is no sidecar
    """
    write_pack(record.parent / "pack.zip", {"readme.txt": b"hello"})

    assert run(ScanImagesJob(record)) == JobOutcome("Images scanned: 0 of 0", True)
    assert not scan_sidecar_path(record).exists()


def test_sizes_are_written_before_any_image_is_decoded(record: Path, mocker: MockerFixture) -> None:
    """The sizes come first, so a grid can be laid out long before the scan ends.

    **Test steps:**

    * scan, looking at the sidecar when the first image is decoded
    * verify every image's size was already there, and no hash
    """
    seen: list[dict[str, ImageScan]] = []

    def looking(*args: Any) -> object:
        seen.append(scans(record))
        return scan_image(*args)

    mocker.patch(f"{EXTRACTOR_MODULE}.scan_image", side_effect=looking)

    run(ScanImagesJob(record))

    assert seen[0] == {"a.jpg": ImageScan(60, 40), "b.jpg": ImageScan(40, 60), "c.jpg": ImageScan(50, 50)}


def test_a_changed_size_makes_the_working_images_of_another_size_again(record: Path, scanned: list[str]) -> None:
    """A new working image size remakes the images made at another one, and only those.

    **Test steps:**

    * scan at 32, stamp two of the three as made at 48, add an image and scan at 48
    * verify only the new image and the one of the old size were decoded
    """
    run(ScanImagesJob(record, working_size=32))
    connection = sqlite3.connect(scan_sidecar_path(record), autocommit=True)
    connection.execute(
        "UPDATE working_images SET made_for = 48 WHERE image_id IN (SELECT id FROM images WHERE name <> 'b.jpg')"
    )
    connection.close()
    (record.parent / "new.jpg").write_bytes(encoded(10, 10))
    scanned.clear()

    run(ScanImagesJob(record, working_size=48))

    assert sorted(scanned) == ["b.jpg", "new.jpg"]
    assert {scan.made_for for scan in scans(record).values()} == {48}


def test_results_are_written_every_few_seconds(record: Path, one_by_one: ImageExtractor, mocker: MockerFixture) -> None:
    """A slow scan is written by the clock, however few images it has finished.

    **Test steps:**

    * scan with a clock that moves ten seconds at every look
    * verify each image was written in a batch of its own
    """
    ticks = iter(range(0, 100_000, 10))
    mocker.patch(f"{MODULE}.time", SimpleNamespace(monotonic=lambda: float(next(ticks))))
    write = mocker.spy(ScanSidecar, "write")

    run(ScanImagesJob(record, extractor=one_by_one))

    assert write.call_count == 6
    assert len(scans(record)) == 3


def test_a_full_batch_is_written(record: Path, one_by_one: ImageExtractor, mocker: MockerFixture) -> None:
    """A batch is written when it holds enough images, and the rest at the end.

    **Test steps:**

    * scan three images in batches of two
    * verify the sizes were one write and the images two
    """
    mocker.patch(f"{MODULE}.BATCH_IMAGES", 2)
    write = mocker.spy(ScanSidecar, "write")

    run(ScanImagesJob(record, extractor=one_by_one))

    assert write.call_count == 3


def test_the_listing_is_stored_and_follows_the_pack(record: Path, scanned: list[str]) -> None:
    """The sidecar lists the images in browse order with the archive of each, brought up to date by a scan that has no
    image to read (#801).

    **Test steps:**

    * scan a pack and a loose image, and verify the listing
    * rename the archive and scan again
    * verify the listing names it, and nothing was decoded again
    """
    (record.parent / "loose.jpg").write_bytes(encoded(20, 10))
    run(ScanImagesJob(record))
    listed = read_sidecar(record, ScanSidecar.listing, ())
    assert [(one.archive, one.key[0]) for one in listed] == [
        ("", "loose.jpg"),
        ("pack.zip", "a.jpg"),
        ("pack.zip", "b.jpg"),
        ("pack.zip", "c.jpg"),
    ]
    scanned.clear()

    (record.parent / "pack.zip").rename(record.parent / "zack.zip")
    run(ScanImagesJob(record))

    assert [one.archive for one in read_sidecar(record, ScanSidecar.listing, ())] == ["", *["zack.zip"] * 3]
    assert scanned == []


def test_a_size_behind_a_long_header_is_read_too(record: Path, mocker: MockerFixture) -> None:
    """A JPEG whose own size comes after a color profile longer than what is read of a header is read whole for it.

    **Test steps:**

    * scan a pack of one such image, looking at the sidecar when it is decoded
    * verify its size was already there
    """
    buffer = io.BytesIO()
    Image.new("RGB", (60, 40)).save(buffer, "JPEG", icc_profile=bytes(2 * HEADER_BYTES))
    write_pack(record.parent / "pack.zip", {"a.jpg": buffer.getvalue()})
    seen: list[dict[str, ImageScan]] = []

    def looking(key: ScanKey, *_args: Any) -> ScannedImage:
        seen.append(scans(record))
        return ScannedImage(key, 60, 40, "abc")

    mocker.patch(f"{EXTRACTOR_MODULE}.scan_image", side_effect=looking)

    run(ScanImagesJob(record))

    assert seen == [{"a.jpg": ImageScan(60, 40)}]


# endregion

# region Stopping


@mark.parametrize(
    ("ask", "raised"), [(ScanImagesJob.pause, JobPaused), (ScanImagesJob.cancel, JobCanceled)], ids=["pause", "cancel"]
)
def test_a_stop_keeps_what_is_finished(
    record: Path,
    scanned: list[str],
    one_by_one: ImageExtractor,
    ask: Callable[[ScanImagesJob], None],
    raised: type[Exception],
) -> None:
    """A pause or a cancel writes the finished images first, leaving a valid file; the next run scans the others only.

    **Test steps:**

    * ask for a stop once two images are done
    * verify the run unwound as asked, with two images finished
    * scan again, and verify only the third was decoded and all are finished
    """
    job = ScanImagesJob(record, extractor=one_by_one)

    with raises(raised):
        job.run(Control(2, lambda: ask(job)))

    assert job.outcome is None
    assert [name for name, scan in scans(record).items() if scan.is_finished(512)] == ["a.jpg", "b.jpg"]
    scanned.clear()

    run(ScanImagesJob(record))

    assert scanned == ["c.jpg"]
    assert all(scan.is_finished(512) for scan in scans(record).values())


def test_a_stop_is_obeyed_when_the_last_images_cannot_be_written(
    record: Path, one_by_one: ImageExtractor, mocker: MockerFixture, caplog: LogCaptureFixture
) -> None:
    """A stop that meets a lock held elsewhere still stops; the images not written are scanned again later.

    **Test steps:**

    * ask for a cancel once an image is done, the record's lock being taken by someone else at that moment
    * verify the job is canceled and the log says what was not written
    """
    job = ScanImagesJob(record, extractor=one_by_one)
    impatient_lock(mocker)

    def lock_and_cancel() -> None:
        lock_path_for(record).write_text("someone", encoding="utf-8")
        job.cancel()

    with raises(JobCanceled):
        job.run(Control(1, lock_and_cancel))

    assert "What was found last was not written" in caplog.text


def test_the_queue_runs_a_scan(record: Path) -> None:
    """The queue runs the job to its end, with its outcome on the row and its progress in images.

    **Test steps:**

    * enqueue a scan and wait for the queue
    * verify the row's state, its unit and what it says it found
    """
    queue = TaskQueue()
    listener = FinishedListener(1)
    queue.add_listener(listener)
    try:
        queue.enqueue(ScanImagesJob(record))
        assert listener.wait()
        (row,) = queue.jobs()
    finally:
        queue.shutdown()

    assert (row.state, row.progress_unit, row.done, row.total) == (JobState.DONE, PROGRESS_UNIT_IMAGES, 3, 3)
    assert (row.summary, row.clean) == ("Images scanned: 3 of 3", True)


# endregion

# region Images that changed, broke or went


def test_a_changed_image_is_scanned_again_and_the_old_one_dropped(record: Path, scanned: list[str]) -> None:
    """Another picture under the same name is another image, and what was known of the old one goes; so does what was
    known of an image taken out of the pack.

    **Test steps:**

    * scan, then repack with one image changed and one taken out
    * verify only the changed one is decoded, and the sidecar holds the two images there now
    """
    run(ScanImagesJob(record))
    scanned.clear()
    write_pack(record.parent / "pack.zip", {"a.jpg": encoded(80, 20), "b.jpg": PACK["b.jpg"]})

    run(ScanImagesJob(record))

    assert scanned == ["a.jpg"]
    found = scans(record)
    assert sorted(found) == ["a.jpg", "b.jpg"]
    assert (found["a.jpg"].width, found["a.jpg"].height) == (80, 20)


def test_an_image_a_scan_leaves_out_is_kept(record: Path) -> None:
    """A viewer may have shown what a scan leaves out, a thumbnail in a pack zipped on a NAS: its row stays while the
    file is there (#801, #804).

    **Test steps:**

    * have such an image's row in the sidecar, and scan
    * verify the outcome counts the others only, and the row is still there
    """
    write_pack(record.parent / "pack.zip", {**PACK, "@eaDir/a.jpg": b"no image"})
    (thumbnail,) = [
        entry for entry in ContentImageScanner(record, (".jpg",)).listing().entries if entry.name.startswith("@eaDir")
    ]
    with ScanSidecar.open_to_write(scan_sidecar_path(record)) as sidecar:
        sidecar.write([ScannedImage(scan_key(thumbnail), error="no image")])

    assert run(ScanImagesJob(record)) == JobOutcome("Images scanned: 3 of 3", True)

    assert sorted(scans(record)) == ["@eaDir/a.jpg", "a.jpg", "b.jpg", "c.jpg"]


def test_every_known_extension_is_scanned_whatever_the_settings_show(record: Path) -> None:
    """The settings' extensions say what this machine shows, and can only add to what a scan takes (#801).

    **Test steps:**

    * scan a pack, a loose PNG and a loose image of an extension only the settings name, with JPEGs and that one set
    * verify all five were scanned
    """
    (record.parent / "loose.png").write_bytes(encoded(20, 10, "PNG"))
    (record.parent / "loose.pic").write_bytes(encoded(20, 10, "PNG"))

    assert run(ScanImagesJob(record, extensions=(".jpg", ".pic"))) == JobOutcome("Images scanned: 5 of 5", True)

    assert sorted(scans(record)) == ["a.jpg", "b.jpg", "c.jpg", "loose.pic", "loose.png"]


def test_an_archive_that_cannot_be_read_loses_nothing(record: Path, caplog: LogCaptureFixture) -> None:
    """An archive that will not open says nothing about its images, so what is known of them stays; the run is not
    clean.

    **Test steps:**

    * scan two packs, then damage one and take an image out of the other
    * verify the second run kept every row, said which archive it was, and asks for a look
    """
    write_pack(record.parent / "second.zip", {"d.jpg": encoded(30, 30)})
    run(ScanImagesJob(record))
    (record.parent / "second.zip").write_bytes(b"damaged")
    write_pack(record.parent / "pack.zip", {"a.jpg": PACK["a.jpg"]})

    outcome = run(ScanImagesJob(record))

    assert sorted(scans(record)) == ["a.jpg", "b.jpg", "c.jpg", "d.jpg"]
    assert outcome == JobOutcome("Images scanned: 1 of 1, archives or files that could not be read: 1", False)
    assert "second.zip could not be read" in caplog.text


def damaged_member(path: Path) -> None:
    """Write a pack whose second member's bytes do not match its CRC.

    :param path: the pack.
    """
    write_pack(path, PACK)
    data = path.read_bytes()
    at = data.index(PACK["b.jpg"]) + 300
    path.write_bytes(data[:at] + bytes([data[at] ^ 0xFF]) + data[at + 1 :])


def encrypted_member(path: Path) -> None:
    """Write a pack whose second member says it is encrypted.

    :param path: the pack.
    """
    write_pack(path, PACK)
    data = bytearray(path.read_bytes())
    with zipfile.ZipFile(path) as archive:
        offset = archive.getinfo("b.jpg").header_offset
    central = data.index(b"PK\x01\x02", data.index(b"PK\x01\x02") + 4)
    data[offset + 6] |= 1
    data[central + 8] |= 1
    path.write_bytes(bytes(data))


def no_image(path: Path) -> None:
    """Write a pack whose second member is no image.

    :param path: the pack.
    """
    write_pack(path, {**PACK, "b.jpg": b"no image"})


@mark.parametrize("make", [damaged_member, encrypted_member, no_image])
def test_a_broken_image_is_told_once_and_left(
    record: Path, scanned: list[str], make: Callable[[Path], None], caplog: LogCaptureFixture
) -> None:
    """A member that cannot be read or decoded is kept with its reason, the others are scanned, and the outcome counts
    it; the next scan does not try it again but still counts it.

    **Test steps:**

    * scan a pack with one broken image, twice
    * verify the reason, the others, the outcome of both runs, and that the second decoded nothing
    """
    make(record.parent / "pack.zip")

    outcome = run(ScanImagesJob(record))

    found = scans(record)
    assert found["b.jpg"].error
    assert found["b.jpg"].made_for is None
    assert found["a.jpg"].is_finished(512) and found["c.jpg"].is_finished(512)
    assert outcome == JobOutcome("Images scanned: 2 of 3, broken: 1", False)
    assert "b.jpg could not be scanned" in caplog.text
    scanned.clear()

    assert run(ScanImagesJob(record)) == outcome
    assert scanned == []


def test_an_archive_that_goes_mid_scan_is_passed_over(
    record: Path, one_by_one: ImageExtractor, mocker: MockerFixture
) -> None:
    """An archive deleted while it is scanned costs its remaining images, not the run.

    **Test steps:**

    * scan two packs, in batches of one, deleting the first once one of its images is done
    * verify the second pack was scanned and the outcome says one could not be read
    """
    write_pack(record.parent / "second.zip", {"d.jpg": encoded(30, 30)})
    mocker.patch(f"{MODULE}.BATCH_IMAGES", 1)

    outcome = run(ScanImagesJob(record, extractor=one_by_one), Control(1, (record.parent / "pack.zip").unlink))

    found = scans(record)
    assert [name for name, scan in found.items() if scan.is_finished(512)] == ["a.jpg", "d.jpg"]
    assert outcome == JobOutcome("Images scanned: 2 of 4, archives or files that could not be read: 1", False)


def test_an_archive_that_goes_before_its_first_image_is_passed_over(record: Path, mocker: MockerFixture) -> None:
    """An archive deleted between the listing and the first read costs its images, not the run.

    **Test steps:**

    * scan, deleting the pack at the end of the listing
    * verify the run ended, not clean, and there is no sidecar
    """
    listing = ContentImageScanner.listing

    def deleting(scanner: ContentImageScanner) -> ContentImageListing:
        listed = listing(scanner)
        (record.parent / "pack.zip").unlink()
        return listed

    mocker.patch.object(ContentImageScanner, "listing", autospec=True, side_effect=deleting)

    outcome = run(ScanImagesJob(record))

    assert outcome == JobOutcome("Images scanned: 0 of 3, archives or files that could not be read: 1", False)
    assert not scan_sidecar_path(record).exists()


# endregion

# region Waiting and failing


def test_a_share_that_does_not_answer_is_waited_for(record: Path, mocker: MockerFixture) -> None:
    """A scan whose share is off waits instead of failing, and validates without asking the disk.

    **Test steps:**

    * scan with the share off
    * verify it can start, waits with a sentence naming the device, and wrote nothing
    """
    mocker.patch(f"{MODULE}.presence_of", return_value=Presence.OFFLINE)
    job = ScanImagesJob(record)

    assert job.validate() is None
    with raises(JobWaiting, match="Waiting for the share") as waiting:
        job.run(Control())

    assert waiting.value.retry_after == OFFLINE_RETRY_SECONDS
    assert not scan_sidecar_path(record).exists()


def test_a_share_that_goes_while_images_are_listed_is_waited_for(record: Path, mocker: MockerFixture) -> None:
    """A listing that could not read an archive because the share went says nothing about the images.

    **Test steps:**

    * scan once, then again with the archive unreadable and the share answering only the first time it is asked
    * verify the run waits and every row is still there
    """
    run(ScanImagesJob(record))
    (record.parent / "pack.zip").unlink()
    (record.parent / "pack.zip").write_bytes(b"")
    mocker.patch(f"{MODULE}.presence_of", side_effect=[Presence.PRESENT, Presence.OFFLINE])

    with raises(JobWaiting):
        ScanImagesJob(record).run(Control())

    assert len(scans(record)) == 3


def test_a_lock_someone_else_holds_is_waited_for(record: Path, mocker: MockerFixture) -> None:
    """The sidecar is written under the record's lock, so a save elsewhere is waited out.

    **Test steps:**

    * scan while someone else's lock file is beside the record
    * verify the run waits, for as long as a save would
    """
    impatient_lock(mocker)
    lock_path_for(record).write_text("someone", encoding="utf-8")

    with raises(JobWaiting, match="is locked by") as waiting:
        ScanImagesJob(record).run(Control())

    assert waiting.value.retry_after == LOCKED_RETRY_SECONDS


def test_a_sidecar_in_use_is_waited_for(record: Path, mocker: MockerFixture) -> None:
    """A program holding the sidecar itself makes the scan wait, not fail.

    **Test steps:**

    * scan, then hold the file's write lock from another connection and scan a new image
    * verify the run waits
    """
    run(ScanImagesJob(record))
    (record.parent / "new.jpg").write_bytes(encoded(10, 10))
    mocker.patch("rehuco_core.scan_sidecar.BUSY_TIMEOUT_SECONDS", 0.0)
    holder = sqlite3.connect(scan_sidecar_path(record), autocommit=True)
    holder.execute("BEGIN IMMEDIATE")
    try:
        with raises(JobWaiting, match="used by another program"):
            ScanImagesJob(record).run(Control())
    finally:
        holder.close()


def test_a_file_that_is_not_ours_fails_the_scan(record: Path) -> None:
    """Another program's file at the sidecar's name is left alone, and the row says so.

    **Test steps:**

    * put a file that is no scan at the sidecar's name and scan
    * verify the job failed with the reason and the file is unchanged
    """
    scan_sidecar_path(record).write_bytes(b"holiday pictures " * 100)

    with raises(JobFailed, match="left as it is"):
        ScanImagesJob(record).run(Control())

    assert scan_sidecar_path(record).read_bytes() == b"holiday pictures " * 100


def test_a_folder_that_cannot_be_written_fails_the_scan(record: Path, mocker: MockerFixture) -> None:
    """A read-only folder fails the job with the reason.

    **Test steps:**

    * scan with the record's lock refused, as a read-only folder refuses it
    * verify the failure's sentence
    """
    mocker.patch(f"{STORE_MODULE}.locked_record", side_effect=PermissionError("Access is denied"))

    with raises(JobFailed, match="could not be written: Access is denied"):
        ScanImagesJob(record).run(Control())


def test_a_record_that_is_gone_fails_the_scan(record: Path) -> None:
    """A record deleted before the scan fails it, and one deleted during it gets no sidecar.

    **Test steps:**

    * scan a record that is not there
    * scan another, deleting it once an image is done
    * verify both failures
    """
    with raises(JobFailed, match="no longer exists"):
        ScanImagesJob(record.with_name("other.rehu")).run(Control())

    with raises(JobFailed, match="no longer exists"):
        ScanImagesJob(record).run(Control(1, record.unlink))


@mark.parametrize(
    ("path", "problem"),
    [
        (None, "no resource"),
        (Path("info.tc"), "Only the images of a .rehu record"),
        (Path("info.rehu"), None),
    ],
)
def test_only_a_record_can_be_scanned(path: Path | None, problem: str | None) -> None:
    """A job with no record, or a legacy one's, says why it cannot start.

    **Test steps:**

    * validate each
    * verify the sentence, or none
    """
    reason = ScanImagesJob(path).validate()

    assert reason is None if problem is None else reason is not None and problem in reason


def test_a_job_without_a_record_does_not_run() -> None:
    """Running a job that was never given a record is a programming error.

    **Test steps:**

    * run one
    * verify it raises
    """
    with raises(ValueError, match="no resource"):
        ScanImagesJob().run(Control())


# endregion

# region Renames


def test_a_rename_mid_scan_goes_on_at_the_new_name(record: Path, scanned: list[str]) -> None:
    """A folder renamed while it is scanned waits for one image, not for the scan, which goes on where the folder is
    now with nothing scanned twice.

    **Test steps:**

    * scan, renaming the folder from another thread once an image is done, and going on when the rename asks readers to
      let go
    * verify every image is finished at the new place, each decoded once, and nothing is left at the old one
    """
    coordinator = RenameCoordinator()
    asked = Event()
    coordinator.add_yield_listener(asked.set)
    renaming = Thread(target=coordinator.rename, args=(record, "pack two"), daemon=True)

    def rename() -> None:
        renaming.start()
        assert asked.wait(10)

    job = ScanImagesJob(record, coordinator=coordinator)
    outcome = run(job, Control(1, rename))
    renaming.join(10)

    renamed = record.parent.with_name("pack two") / record.name
    assert job.source == renamed
    assert outcome.clean
    assert sorted(scanned) == ["a.jpg", "b.jpg", "c.jpg"]
    assert all(scan.is_finished(512) for scan in scans(renamed).values())
    assert not record.parent.exists()


def test_a_rename_while_images_are_listed_lists_them_again(record: Path, mocker: MockerFixture) -> None:
    """A folder renamed during the listing is listed again where it is now.

    **Test steps:**

    * scan, renaming the folder at the end of the first listing
    * verify the images were listed twice and scanned at the new place
    """
    coordinator = RenameCoordinator()
    listing = ContentImageScanner.listing

    def renaming(scanner: ContentImageScanner) -> ContentImageListing:
        listed = listing(scanner)
        if record.parent.exists():
            coordinator.rename(record, "pack two")
        return listed

    listed = mocker.patch.object(ContentImageScanner, "listing", autospec=True, side_effect=renaming)

    assert run(ScanImagesJob(record, coordinator=coordinator)).clean

    assert listed.call_count == 2
    assert len(scans(record.parent.with_name("pack two") / record.name)) == 3


def test_a_rename_just_before_an_archive_is_opened_lists_the_images_again(
    record: Path, one_by_one: ImageExtractor, mocker: MockerFixture
) -> None:
    """An archive that is not where it was listed, because the folder was renamed, is not taken for one that cannot be
    read.

    **Test steps:**

    * scan, renaming the folder as the first image is about to be read
    * verify the outcome is clean and every image was scanned at the new place
    """
    coordinator = RenameCoordinator()
    fetch = ArchiveCache.fetch

    def renaming(cache: ArchiveCache, *args: Any) -> bytes:
        if record.parent.exists():
            coordinator.rename(record, "pack two")
        return fetch(cache, *args)

    mocker.patch.object(ArchiveCache, "fetch", autospec=True, side_effect=renaming)

    job = ScanImagesJob(record, coordinator=coordinator, extractor=one_by_one)
    assert run(job) == JobOutcome("Images scanned: 3 of 3", True)

    assert len(scans(record.parent.with_name("pack two") / record.name)) == 3


# endregion

# region Saved and restored


def test_a_saved_scan_comes_back_as_it_was(record: Path) -> None:
    """The job is written down as plain JSON and restored through the registry with everything it was queued with.

    **Test steps:**

    * capture a job's state, pass it through JSON, and restore it by its kind
    * verify each part, and that it runs
    """
    job = ScanImagesJob(record, resource_id=RECORD_ID, extensions=(".jpg",), working_size=256)
    state = json.loads(json.dumps(job.capture_state()))

    restored = DEFAULT_TASK_JOB_REGISTRY.create(SCAN_IMAGES_KIND, state)
    assert isinstance(restored, ScanImagesJob)

    assert (restored.source, restored.resource_id, restored.label) == (record, RECORD_ID, "Scan images - pack one")
    assert (restored.extensions, restored.working_size) == ((".jpg",), 256)
    assert run(restored).clean
    restored.reset()
    assert restored.outcome is None


def test_a_job_with_no_record_is_written_down_as_such() -> None:
    """A job never given a record captures a state naming none.

    **Test steps:**

    * capture it
    * verify the path is empty
    """
    job = ScanImagesJob()

    assert job.label == "Scan images"
    assert job.capture_state()["path"] == ""


@mark.parametrize(
    "change",
    [
        {"path": ""},
        {"path": 5},
        {"extensions": "jpg"},
        {"extensions": [1]},
        {"extensions": None},
        {"working_size": 0},
        {"working_size": "big"},
    ],
)
def test_a_state_that_describes_no_scan_is_refused(record: Path, change: dict[str, object]) -> None:
    """A saved item an editor damaged raises, so the queue drops it.

    **Test steps:**

    * restore a state with one value damaged
    * verify it is refused
    """
    state = ScanImagesJob(record).capture_state() | change

    with raises(ValueError, match="A saved image scan"):
        ScanImagesJob().restore_state(state)


# endregion
