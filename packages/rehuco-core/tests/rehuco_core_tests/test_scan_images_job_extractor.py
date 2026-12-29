"""Tests for the image scan running on the one extractor (#802): beside a viewer of the same record, with several images
in work at once, and before a move.

The fixtures and helpers of :mod:`test_scan_images_job` are imported by name.
"""

from collections.abc import Callable, Iterator
from pathlib import Path
from threading import Event, Thread
from typing import Any, Final
from unittest.mock import MagicMock
from uuid import UUID

from borco_core import Presence
from pytest import fixture, mark, param, raises
from pytest_mock import MockerFixture
from rehuco_core import (
    PRIORITY_LOW,
    ArchiveCache,
    ContentImageEntry,
    ContentImageScanner,
    ContentUnreadableError,
    Extraction,
    ImageAsker,
    ImageExtractor,
    JobCanceled,
    JobFailed,
    JobOutcome,
    JobPaused,
    JobWaiting,
    PreviewStore,
    ReadRank,
    RenameCoordinator,
    ScanImagesJob,
    ScanKey,
    ScannedImage,
    ScanSidecar,
    ServerGates,
    generate_checksums,
    locked_record,
)
from rehuco_core.image_scanning import scan_image

from rehuco_core_tests.scan_images_helpers import WAIT_SECONDS, HeldReads, encoded, write_pack
from rehuco_core_tests.test_move_record_job import (  # noqa: F401  # pylint: disable=unused-import
    SOURCE_ROOT,
    fixture_control,
    fixture_host,
    fixture_roots,
    make_record,
    mover,
    target_of,
)
from rehuco_core_tests.test_move_record_job_resume import stopped_after_its_copy
from rehuco_core_tests.test_scan_images_job import (  # noqa: F401  # pylint: disable=unused-import
    EXTRACTOR_MODULE,
    MODULE,
    PACK,
    STORE_MODULE,
    Control,
    fixture_one_by_one,
    fixture_record,
    fixture_scanned,
    run,
    scans,
)

MANY: Final = {f"{number}.jpg": encoded(40 + number, 40) for number in range(9)}
"""More images than are asked for at once."""


class WatchedEvent(Event):
    """An event that says when it is being waited for.

    :param waited: set as a wait begins, which is after its caller last looked at what it waits for.
    """

    def __init__(self, waited: Event) -> None:
        super().__init__()
        self.__waited: Final = waited

    def wait(self, timeout: float | None = None) -> bool:
        """See :meth:`threading.Event.wait`.

        :param timeout: how long to wait at most.
        :returns: whether it was set.
        """
        self.__waited.set()
        return super().wait(timeout)


class BlockedScan:  # pylint: disable=too-few-public-methods
    """A scan on a thread of its own, waiting for an image behind a viewer whose read is held.

    :param record: the record.
    :param mocker: pytest-mock fixture.
    """

    def __init__(self, record: Path, mocker: MockerFixture) -> None:
        mocker.patch("rehuco_core.server_gate.LOCAL_READ_SLOTS", 1)
        waited = Event()
        mocker.patch(f"{MODULE}.Event", side_effect=lambda: WatchedEvent(waited))
        self.coordinator: Final = RenameCoordinator()
        extractor = ImageExtractor(ServerGates(), workers=2)
        self.reads: Final = HeldReads(mocker, "a.jpg")
        self.viewer: Final = viewer_of(record, self.coordinator, extractor)
        """The viewer, reading ``a.jpg`` until ``reads`` releases it."""
        ask_and_wait(record, self.viewer, "a.jpg", self.reads)
        self.job: Final = ScanImagesJob(record, coordinator=self.coordinator, extractor=extractor)
        self.error: Exception | None = None
        """What the run raised."""
        self.__thread: Final = Thread(target=self.__run, daemon=True)
        self.__thread.start()
        assert waited.wait(WAIT_SECONDS)

    def __run(self) -> None:
        """Run the job, keeping what it raises."""
        try:
            self.job.run(Control())
        except (JobPaused, JobCanceled) as error:
            self.error = error

    def ended(self) -> bool:
        """Wait for the run to end.

        :returns: whether it did.
        """
        self.__thread.join(WAIT_SECONDS)
        return not self.__thread.is_alive()


def viewer_of(record: Path, coordinator: RenameCoordinator, extractor: ImageExtractor) -> ImageAsker:
    """A viewer of a record.

    :param record: the record.
    :param coordinator: the rename barrier.
    :param extractor: the extractor.
    :returns: its asker.
    """
    return extractor.asker(PreviewStore.of(record, coordinator), coordinator, ReadRank.ACTIVE_VIEWER)


def ask_and_wait(record: Path, viewer: ImageAsker, name: str, reads: HeldReads | None = None) -> None:
    """Have a viewer ask for an image.

    :param record: the record.
    :param viewer: the viewer.
    :param name: the image.
    :param reads: what holds its read, when it is to be waited for until then only; else until it is extracted.
    """
    (entry,) = [one for one in ContentImageScanner(record, (".jpg",)).listing().entries if one.name == name]
    done = Event()
    assert viewer.ask(entry, 512, lambda _: done.set())
    if reads is not None:
        reads.wait_for(name)
    else:
        assert done.wait(WAIT_SECONDS)


@fixture(name="blocked")
def fixture_blocked(record: Path, mocker: MockerFixture) -> Iterator[BlockedScan]:
    """A scan of the record, waiting behind a viewer.

    :param record: the record.
    :param mocker: pytest-mock fixture.
    :yields: the scan; its viewer is closed after the test, so no archive's timer goes on into the next one.
    """
    scan = BlockedScan(record, mocker)
    with scan.viewer:
        yield scan


@fixture(name="many")
def fixture_many(record: Path) -> Path:
    """The record, its pack holding :data:`MANY`.

    :param record: the record.
    :returns: it.
    """
    write_pack(record.parent / "pack.zip", MANY)
    return record


# region Beside a viewer


@mark.parametrize(
    ("ask", "raised"),
    [
        param(ScanImagesJob.pause, JobPaused, id="pause"),
        param(ScanImagesJob.cancel, JobCanceled, id="cancel"),
        param(ScanImagesJob.give_way, JobPaused, id="give way"),
    ],
)
def test_a_scan_waiting_behind_a_viewer_stops_at_once(
    record: Path, blocked: BlockedScan, ask: Callable[[ScanImagesJob], object], raised: type[Exception]
) -> None:
    """A stop does not wait for the viewer's read, however long that takes, and leaves nothing of the scan behind.

    **Test steps:**

    * have a scan wait for its first image while a viewer's read is held, and ask it to stop
    * verify it stopped as asked with the read still held
    * let the read go on, and verify nothing the scan had asked for was read
    """
    ask(blocked.job)

    assert blocked.ended()
    assert isinstance(blocked.error, raised)
    blocked.reads.release("a.jpg")
    ask_and_wait(record, blocked.viewer, "b.jpg")
    assert blocked.reads.names == ["a.jpg", "b.jpg"]


def test_a_rename_goes_through_while_a_scan_waits_behind_a_viewer(record: Path, blocked: BlockedScan) -> None:
    """A scan waiting for its turn holds up no rename, and goes on where the record is now.

    **Test steps:**

    * have a scan wait for its first image while a viewer's read is held, and rename the folder
    * let the read go on, and verify the scan ended clean with every image finished at the new place
    """
    renamed = blocked.coordinator.rename(record, "pack two")
    blocked.reads.release("a.jpg")

    assert blocked.ended()
    assert blocked.error is None
    assert blocked.job.outcome == JobOutcome("Images scanned: 3 of 3", True)
    assert blocked.job.source == renamed
    assert all(image.is_finished(512) for image in scans(renamed).values())


def test_an_image_a_viewer_had_before_the_scan_is_not_read_again(record: Path, scanned: list[str]) -> None:
    """What a viewer extracted counts as done from the start, written or not, and is written with the scan's.

    **Test steps:**

    * have a viewer extract an image, then scan
    * verify the image was decoded once, was counted at the first report, and is in the file with the others
    """
    coordinator, control = RenameCoordinator(), Control()
    extractor = ImageExtractor(ServerGates(), workers=2)

    with viewer_of(record, coordinator, extractor) as viewer:
        ask_and_wait(record, viewer, "b.jpg")
        outcome = run(ScanImagesJob(record, coordinator=coordinator, extractor=extractor), control)

    assert sorted(scanned) == ["a.jpg", "b.jpg", "c.jpg"]
    assert control.reports[0] == (1, 3)
    assert outcome == JobOutcome("Images scanned: 3 of 3", True)
    assert len(scans(record)) == 3


@mark.parametrize(
    ("done", "last", "expected"),
    [
        param(0, PACK["c.jpg"], JobOutcome("Images scanned: 3 of 3", True), id="before the sizes"),
        param(1, PACK["c.jpg"], JobOutcome("Images scanned: 3 of 3", True), id="a good one"),
        param(1, b"no image", JobOutcome("Images scanned: 2 of 3, broken: 1", False), id="a broken one"),
    ],
)
def test_an_image_a_viewer_had_during_the_scan_is_not_read_again(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    record: Path, one_by_one: ImageExtractor, scanned: list[str], done: int, last: bytes, expected: JobOutcome
) -> None:
    """An image extracted for a viewer since the scan began is counted when its turn comes, as good or as broken.

    **Test steps:**

    * scan, a viewer having the last image extracted before the sizes are read, or once the first image is done
    * verify it was decoded once, and the progress and the outcome count it as what it is
    """
    write_pack(record.parent / "pack.zip", {**PACK, "c.jpg": last})
    coordinator = RenameCoordinator()

    with viewer_of(record, coordinator, one_by_one) as viewer:
        control = Control(done, lambda: ask_and_wait(record, viewer, "c.jpg"))
        outcome = run(ScanImagesJob(record, coordinator=coordinator, extractor=one_by_one), control)

    assert sorted(scanned) == ["a.jpg", "b.jpg", "c.jpg"]
    assert control.reports == [(count, 3) for count in range(4)]
    assert outcome == expected


def test_a_canceled_scan_writes_what_a_viewer_had(record: Path) -> None:
    """A scan's end calls the store's timer off, so a scan stopped before it finished an image of its own writes the
    viewer's.

    **Test steps:**

    * have a viewer extract an image, and cancel a scan at its first report
    * verify the image is in the file
    """
    coordinator = RenameCoordinator()
    extractor = ImageExtractor(ServerGates(), workers=2)
    job = ScanImagesJob(record, coordinator=coordinator, extractor=extractor)

    with viewer_of(record, coordinator, extractor) as viewer:
        ask_and_wait(record, viewer, "b.jpg")
        with raises(JobCanceled):
            job.run(Control(1, job.cancel))

    assert [name for name, scan in scans(record).items() if scan.is_finished(512)] == ["b.jpg"]


def test_a_rename_as_an_archive_turns_out_unreadable_lists_the_images_again(
    record: Path, one_by_one: ImageExtractor, mocker: MockerFixture
) -> None:
    """An archive that could not be read is not passed over when the folder was renamed after the scan last looked, not
    even for the last image, after which it does not look again.

    **Test steps:**

    * scan two packs, renaming the folder as the second's only image is read, each answer coming before the scan looks
      where it is
    * verify the outcome is clean and every image was scanned at the new place
    """
    # an archive opened before the rename is followed through it
    write_pack(record.parent / "second.zip", {"d.jpg": encoded(30, 30)})
    coordinator = RenameCoordinator()
    fetch, ask = ArchiveCache.fetch, ImageAsker.ask

    def renaming(cache: ArchiveCache, entry: ContentImageEntry, limit: int | None = None) -> bytes:
        if entry.name == "d.jpg" and limit is None and record.parent.exists():
            coordinator.rename(record, "pack two")
        return fetch(cache, entry, limit)

    def answered(
        asker: ImageAsker, entry: ContentImageEntry, working_size: int | None, on_done: Callable[[Extraction], None]
    ) -> bool:
        told = Event()

        def tell(extraction: Extraction) -> None:
            on_done(extraction)
            told.set()

        asked = ask(asker, entry, working_size, tell)
        assert told.wait(WAIT_SECONDS)
        return asked

    mocker.patch.object(ArchiveCache, "fetch", autospec=True, side_effect=renaming)
    mocker.patch.object(ImageAsker, "ask", autospec=True, side_effect=answered)

    job = ScanImagesJob(record, coordinator=coordinator, extractor=one_by_one)
    assert run(job) == JobOutcome("Images scanned: 4 of 4", True)

    assert len(scans(record.parent.with_name("pack two") / record.name)) == 4


# endregion

# region Several images in work


def test_a_stop_keeps_every_image_in_work(many: Path, scanned: list[str]) -> None:
    """A pause waits for the images being extracted, writes them, and drops the others unread, so none is decoded
    twice over.

    **Test steps:**

    * pause a scan of many images by two threads once the first is done
    * verify what was decoded is what the file has, and not everything
    * scan again, and verify every image was decoded once in all
    """
    extractor = ImageExtractor(ServerGates(), workers=2)
    job = ScanImagesJob(many, extractor=extractor)

    with raises(JobPaused):
        job.run(Control(1, job.pause))

    assert sorted(scanned) == sorted(name for name, scan in scans(many).items() if scan.is_finished(512))
    assert len(scanned) < len(MANY)

    assert run(ScanImagesJob(many, extractor=extractor)) == JobOutcome("Images scanned: 9 of 9", True)
    assert sorted(scanned) == sorted(MANY)


def test_results_are_written_while_the_next_image_takes_long(
    record: Path, one_by_one: ImageExtractor, mocker: MockerFixture
) -> None:
    """What is finished reaches the file in time though nothing else is answered.

    **Test steps:**

    * scan with next to no time between writes, keeping the second image's decode waiting
    * verify the first image is written meanwhile, then let the scan end
    """
    release, first_written = Event(), Event()
    write = ScanSidecar.write

    def held(key: ScanKey, *args: Any) -> object:
        assert key[0] != "b.jpg" or release.wait(WAIT_SECONDS)
        return scan_image(key, *args)

    def noted(sidecar: ScanSidecar, images: list[ScannedImage]) -> None:
        write(sidecar, images)
        if any(image.key[0] == "a.jpg" and image.working for image in images):
            first_written.set()

    mocker.patch(f"{MODULE}.BATCH_SECONDS", 0.05)
    mocker.patch(f"{EXTRACTOR_MODULE}.scan_image", side_effect=held)
    mocker.patch.object(ScanSidecar, "write", autospec=True, side_effect=noted)
    job = ScanImagesJob(record, extractor=one_by_one)
    scanning = Thread(target=run, args=(job,), daemon=True)
    scanning.start()

    assert first_written.wait(WAIT_SECONDS)
    assert job.outcome is None
    release.set()
    scanning.join(WAIT_SECONDS)
    assert job.outcome == JobOutcome("Images scanned: 3 of 3", True)


def test_a_folder_that_turns_read_only_still_fails_the_scan(
    record: Path, one_by_one: ImageExtractor, mocker: MockerFixture
) -> None:
    """A write the store tries on its own and is refused does not let go of the images quietly: the row says so.

    **Test steps:**

    * have the store write after every image, and refuse the record's lock once the first is done
    * verify the scan failed with the reason
    """
    mocker.patch(f"{STORE_MODULE}.STORE_BATCH_IMAGES", 1)
    locked = mocker.patch(f"{STORE_MODULE}.locked_record", side_effect=locked_record)

    def refuse() -> None:
        locked.side_effect = PermissionError("Access is denied")

    with raises(JobFailed, match="could not be written: Access is denied"):
        ScanImagesJob(record, extractor=one_by_one).run(Control(1, refuse))


# endregion

# region What comes after


def test_a_scan_whose_share_went_leaves_no_write_behind(
    record: Path, one_by_one: ImageExtractor, mocker: MockerFixture
) -> None:
    """A run that ends with results it could not write calls their write off, since the next task may be a move. While
    the store is still in use, as here, the next run writes them and does not extract them again.

    **Test steps:**

    * scan, the share going once the first image is done
    * verify the run waits, and every timer it started was called off
    * bring it back and scan again, and verify the first image was not decoded again
    """
    timers: list[MagicMock] = []

    def timer(*_: object) -> MagicMock:
        timers.append(MagicMock())
        return timers[-1]

    mocker.patch(f"{STORE_MODULE}.threading.Timer", side_effect=timer)
    presence = mocker.patch(f"{MODULE}.presence_of", return_value=Presence.PRESENT)
    fetch = ArchiveCache.fetch

    def fetched(cache: ArchiveCache, entry: ContentImageEntry, limit: int | None = None) -> bytes:
        if presence.return_value is Presence.OFFLINE:
            raise ContentUnreadableError(record.parent / "pack.zip", "the network path was not found")
        return fetch(cache, entry, limit)

    def go() -> None:
        presence.return_value = Presence.OFFLINE

    mocker.patch.object(ArchiveCache, "fetch", autospec=True, side_effect=fetched)
    coordinator = RenameCoordinator()
    store = PreviewStore.of(record, coordinator)
    with raises(JobWaiting):
        ScanImagesJob(record, coordinator=coordinator, extractor=one_by_one).run(Control(1, go))

    assert timers
    assert all(started.cancel.called for started in timers)
    assert [scan.is_finished(512) for scan in store.scans().values()].count(True) == 1

    presence.return_value = Presence.PRESENT
    decoded = mocker.patch(f"{EXTRACTOR_MODULE}.scan_image", side_effect=scan_image)
    run(ScanImagesJob(record, coordinator=coordinator, extractor=one_by_one))

    assert [call.args[0][0] for call in decoded.call_args_list] == ["b.jpg", "c.jpg"]
    assert all(scan.is_finished(512) for scan in scans(record).values())


def test_a_record_scanned_during_its_move_lands_with_the_new_scan(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A copying move that stopped after its copy goes on with the record scanned meanwhile: the newer sidecar is
    copied again, and nothing else is in the way.

    **Test steps:**

    * scan a record, stop its move once its files are copied, and scan it again by another size
    * go on with the move
    * verify the original is gone, and the record landed with the second scan
    """
    record = make_record(roots[SOURCE_ROOT], checksums=False)
    (record.parent / "content.zip").unlink()
    write_pack(record.parent / "pack.zip", PACK)
    generate_checksums(record)
    run(ScanImagesJob(record, working_size=32))
    move = mover(record, host)
    stopped_after_its_copy(move, control, mocker)

    run(ScanImagesJob(record, working_size=16))
    move.run(control)

    assert not record.parent.exists()
    moved = scans(target_of(roots) / record.name)
    assert sorted(moved) == sorted(PACK)
    assert all(scan.is_finished(16) for scan in moved.values())


def test_a_scan_runs_after_everything_else_queued() -> None:
    """A scan is long and nobody waits for it, so it takes the lowest of the queue's usual priorities.

    **Test steps:**

    * verify a scan's priority
    """
    assert ScanImagesJob().priority == PRIORITY_LOW


# endregion
