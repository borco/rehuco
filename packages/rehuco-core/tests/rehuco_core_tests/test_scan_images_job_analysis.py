"""Tests for the image scan asking for the steps that look at an image (#803).

The fixtures and helpers of :mod:`test_scan_images_job` are imported by name.
"""

import gc
import json
from collections.abc import Callable
from pathlib import Path
from threading import Event, Thread
from typing import Final
from weakref import ref

from borco_core import Presence
from pytest import fixture, mark, param, raises
from pytest_mock import MockerFixture
from rehuco_core import (
    REDACT_STEP,
    TAG_STEP,
    AnalysisStep,
    AnalysisSteps,
    ArchiveCache,
    ContentUnreadableError,
    ImageAnalyzer,
    ImageExtractor,
    JobCanceled,
    JobOutcome,
    JobPaused,
    JobWaiting,
    PreviewStore,
    ReadRank,
    RenameCoordinator,
    ScanImagesJob,
    ScanSidecar,
    TaskQueue,
    read_sidecar,
)
from rehuco_core.record_file_lock import lock_path_for
from rehuco_core.scan_images_job import STATE_REDACTION_KEY

from rehuco_core_tests.scan_images_helpers import WAIT_SECONDS, StandInStep, encoded, write_pack
from rehuco_core_tests.test_scan_images_job import (  # noqa: F401  # pylint: disable=unused-import
    MODULE,
    PACK,
    Control,
    fixture_one_by_one,
    fixture_record,
    fixture_scanned,
    impatient_lock,
    run,
    scans,
)

NAMES: Final = ("a.jpg", "b.jpg", "c.jpg")
"""The record's images."""


@fixture(name="steps")
def fixture_steps() -> AnalysisSteps:
    """The two steps, with nothing to run until a test registers a stand-in."""
    return AnalysisSteps((AnalysisStep(TAG_STEP), AnalysisStep(REDACT_STEP)))


@fixture(name="analyzer")
def fixture_analyzer(steps: AnalysisSteps) -> ImageAnalyzer:
    """An analyzer of those steps.

    :param steps: the steps.
    :returns: the analyzer.
    """
    return ImageAnalyzer(steps)


def stamps(record: Path) -> dict[str, dict[str, int]]:
    """The versions of the steps stamped in a record's sidecar.

    :param record: the record.
    :returns: them, by the images' names.
    """
    stamped = read_sidecar(record, ScanSidecar.stamps, {})
    return {key[0]: {step: kept.version for step, kept in records.items()} for key, records in stamped.items()}


def test_a_scan_with_nothing_to_run_stamps_nothing(record: Path, analyzer: ImageAnalyzer) -> None:
    """Steps at version 0 leave a scan as it was.

    **Test steps:**

    * scan with redaction on
    * verify the outcome, the progress, and that the file has no stamp
    """
    control = Control()

    assert run(ScanImagesJob(record, redaction=True, analyzer=analyzer), control) == JobOutcome(
        "Images scanned: 3 of 3", True
    )

    assert control.reports == [(done, 3) for done in range(4)]
    assert not stamps(record)


@mark.parametrize("redaction", [False, True])
def test_a_scan_runs_the_steps_wanted(
    record: Path, steps: AnalysisSteps, analyzer: ImageAnalyzer, redaction: bool
) -> None:
    """Every image is tagged, and redacted only while redaction is on; each is counted once, after its last step. A
    second scan runs nothing.

    **Test steps:**

    * scan twice with both steps at version 1
    * verify what ran, the stamps and the progress of each
    """
    tag, redact = StandInStep(TAG_STEP), StandInStep(REDACT_STEP)
    steps.register(tag.step)
    steps.register(redact.step)
    first, second = Control(), Control()

    outcome = run(ScanImagesJob(record, redaction=redaction, analyzer=analyzer), first)
    assert run(ScanImagesJob(record, redaction=redaction, analyzer=analyzer), second) == outcome

    assert outcome == JobOutcome("Images scanned: 3 of 3", True)
    assert first.reports == [(done, 3) for done in range(4)]
    assert second.reports == [(3, 3)]
    assert sorted(tag.seen) == [(40, 60), (50, 50), (60, 40)]
    assert len(redact.seen) == (3 if redaction else 0)
    expected = {TAG_STEP: 1} | ({REDACT_STEP: 1} if redaction else {})
    assert stamps(record) == dict.fromkeys(NAMES, expected)


def test_a_new_version_of_a_step_reads_no_archive(
    record: Path, steps: AnalysisSteps, analyzer: ImageAnalyzer, mocker: MockerFixture
) -> None:
    """A pack scanned already is brought up to date from its working images, whatever the *on read* settings say.

    **Test steps:**

    * scan with nothing to run, then with a step at version 1, then at version 2
    * verify the later scans read no image from the archive, and the file has the last version
    """
    run(ScanImagesJob(record, analyzer=analyzer))
    fetch = mocker.spy(ArchiveCache, "fetch")

    for version in (1, 2):
        step = StandInStep(version=version)
        steps.register(step.step)
        assert run(ScanImagesJob(record, analyzer=analyzer)) == JobOutcome("Images scanned: 3 of 3", True)
        assert len(step.seen) == 3
        assert stamps(record) == dict.fromkeys(NAMES, {TAG_STEP: version})

    fetch.assert_not_called()


def test_a_failed_step_is_said_and_tried_again(record: Path, steps: AnalysisSteps, analyzer: ImageAnalyzer) -> None:
    """The images are scanned, the outcome says which were not analyzed, and the next scan tries them again.

    **Test steps:**

    * scan with a step that fails, and verify the outcome and that the images are kept
    * scan with one of the same version that does not, and verify it ran on each and the outcome is clean
    """
    steps.register(StandInStep(error=ValueError("no such layer")).step)
    coordinator = RenameCoordinator()
    # kept, as an open dock keeps it, so the failures are still known to the second scan
    store = PreviewStore.of(record, coordinator)

    outcome = run(ScanImagesJob(record, coordinator=coordinator, analyzer=analyzer))

    assert outcome == JobOutcome("Images scanned: 3 of 3, not analyzed: 3", False)
    assert all(scan.is_finished(512) for scan in scans(record).values())
    assert not stamps(record)

    better = StandInStep()
    steps.register(better.step)
    assert run(ScanImagesJob(record, coordinator=coordinator, analyzer=analyzer)).clean
    assert len(better.seen) == 3
    assert len(store.scans()) == 3


def test_a_broken_image_is_not_analyzed(record: Path, steps: AnalysisSteps, analyzer: ImageAnalyzer) -> None:
    """There is nothing to look at, now or in a later scan.

    **Test steps:**

    * add a broken image and scan twice
    * verify the step ran on the three others, once
    """
    (record.parent / "broken.jpg").write_bytes(b"no image")
    step = StandInStep()
    steps.register(step.step)

    for _ in range(2):
        outcome = run(ScanImagesJob(record, analyzer=analyzer))
        assert outcome == JobOutcome("Images scanned: 3 of 4, broken: 1", False)

    assert len(step.seen) == 3


@mark.parametrize(
    ("ask", "raised"),
    [param(ScanImagesJob.pause, JobPaused, id="pause"), param(ScanImagesJob.cancel, JobCanceled, id="cancel")],
)
def test_a_stop_waits_for_the_step_in_work(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    record: Path,
    one_by_one: ImageExtractor,
    steps: AnalysisSteps,
    analyzer: ImageAnalyzer,
    ask: object,
    raised: type[Exception],
) -> None:
    """A run stopped while a step runs ends after it, its stamp written; the next run does the rest.

    **Test steps:**

    * hold the step on the first image, and stop the job meanwhile
    * let the step go on, and verify the run ends with that image stamped alone
    * scan again, and verify the step ran once on each image in all
    """
    step = StandInStep(held=True)
    steps.register(step.step)
    job = ScanImagesJob(record, extractor=one_by_one, analyzer=analyzer)
    errors: list[Exception] = []

    def running() -> None:
        try:
            job.run(Control())
        except (JobPaused, JobCanceled) as error:
            errors.append(error)

    thread = Thread(target=running, daemon=True)
    thread.start()
    assert step.begun.wait(WAIT_SECONDS)
    assert callable(ask)
    ask(job)
    step.release()
    thread.join(WAIT_SECONDS)

    assert [type(error) for error in errors] == [raised]
    assert stamps(record) == {"a.jpg": {TAG_STEP: 1}}
    assert run(ScanImagesJob(record, analyzer=analyzer)).clean
    assert len(step.seen) == 3


def test_an_image_extracted_as_the_run_ends_waits_for_the_next_one(
    record: Path, one_by_one: ImageExtractor, steps: AnalysisSteps, analyzer: ImageAnalyzer, mocker: MockerFixture
) -> None:
    """A stop during an extraction keeps the image and starts no step on it.

    **Test steps:**

    * pause the job while its first image is being read whole
    * verify the image is in the file, no step ran, and it was not counted as finished
    """
    step = StandInStep()
    steps.register(step.step)
    control = Control()
    job = ScanImagesJob(record, extractor=one_by_one, analyzer=analyzer)
    fetch = ArchiveCache.fetch

    def pausing(cache: ArchiveCache, entry: object, limit: int | None = None) -> bytes:
        if limit is None:
            job.pause()
        return fetch(cache, entry, limit)  # pyright: ignore[reportArgumentType]

    mocker.patch.object(ArchiveCache, "fetch", autospec=True, side_effect=pausing)

    with raises(JobPaused):
        job.run(control)

    assert [name for name, scan in scans(record).items() if scan.is_finished(512)] == ["a.jpg"]
    assert not step.seen
    assert control.reports == [(0, 3)]


def test_a_share_that_goes_during_a_step_is_waited_for(
    record: Path, one_by_one: ImageExtractor, steps: AnalysisSteps, analyzer: ImageAnalyzer, mocker: MockerFixture
) -> None:
    """Working images that cannot be read because the share went are not failures of the pack: the scan waits.

    **Test steps:**

    * scan, then scan again with a step, the share gone and with it every working image
    * verify the run waits
    * bring it back, and verify the next run stamps every image
    """
    run(ScanImagesJob(record, analyzer=analyzer))
    presence = mocker.patch(f"{MODULE}.presence_of", return_value=Presence.PRESENT)
    read = PreviewStore.working_image

    def gone(*_: object) -> None:
        presence.return_value = Presence.OFFLINE

    working_image = mocker.patch.object(PreviewStore, "working_image", autospec=True, side_effect=gone)
    steps.register(StandInStep().step)

    with raises(JobWaiting):
        ScanImagesJob(record, extractor=one_by_one, analyzer=analyzer).run(Control())

    presence.return_value = Presence.PRESENT
    working_image.side_effect = read
    assert run(ScanImagesJob(record, analyzer=analyzer)).clean
    assert stamps(record) == dict.fromkeys(NAMES, {TAG_STEP: 1})


def test_steps_run_before_a_lock_was_waited_for_are_not_run_again(
    record: Path, steps: AnalysisSteps, analyzer: ImageAnalyzer, scanned: list[str], mocker: MockerFixture
) -> None:
    """What a run could not write under someone else's lock is written by the same job's next run.

    **Test steps:**

    * scan with a step, someone else taking the record's lock as the last image is done
    * verify the run waits and nothing of the images is in the file
    * remove the lock and run the job again, nobody else having the record open
    * verify no image was decoded and no step run a second time
    """
    impatient_lock(mocker)
    step = StandInStep()
    steps.register(step.step)
    job = ScanImagesJob(record, analyzer=analyzer)

    with raises(JobWaiting):
        job.run(Control(3, lambda: lock_path_for(record).write_text("someone", encoding="utf-8")))
    assert not stamps(record)

    lock_path_for(record).unlink()
    assert run(job).clean
    assert (len(scanned), len(step.seen)) == (3, 3)
    assert stamps(record) == dict.fromkeys(NAMES, {TAG_STEP: 1})


@mark.parametrize("give_up", [param(TaskQueue.cancel, id="canceled"), param(TaskQueue.remove, id="removed")])
def test_a_scan_given_up_on_while_it_waits_lets_go_of_what_it_kept(
    record: Path, mocker: MockerFixture, give_up: Callable[[TaskQueue, int], None]
) -> None:
    """A job that is not run again holds no working images, however long its row stays.

    **Test steps:**

    * have a run wait for the record's lock, and verify the record's store is still there
    * have a queue that runs nothing cancel or remove the job, and verify it is gone
    """
    impatient_lock(mocker)
    of = mocker.spy(PreviewStore, "of")
    job = ScanImagesJob(record)
    with raises(JobWaiting):
        job.run(Control(3, lambda: lock_path_for(record).write_text("someone", encoding="utf-8")))
    store = ref(of.spy_return)
    of.reset_mock()
    of.spy_return = None
    of.spy_return_list = []
    gc.collect()
    assert store() is not None

    queue = TaskQueue()
    queue.pause()
    try:
        give_up(queue, queue.enqueue(job))
        gc.collect()
        assert store() is None
    finally:
        queue.shutdown()


def test_an_archive_that_fails_costs_the_images_extracted_before_nothing(
    record: Path, one_by_one: ImageExtractor, steps: AnalysisSteps, analyzer: ImageAnalyzer, mocker: MockerFixture
) -> None:
    """Images that only lack a step are analyzed though their archive cannot be read any more.

    **Test steps:**

    * scan, add an image to the front of the pack, and scan with a step, every read of the pack failing
    * verify the three images known before were analyzed, and the outcome names the archive
    """
    run(ScanImagesJob(record, analyzer=analyzer))
    write_pack(record.parent / "pack.zip", {"0.jpg": encoded(30, 30)} | PACK)
    step = StandInStep()
    steps.register(step.step)
    error = ContentUnreadableError(record.parent / "pack.zip", "the file is damaged")
    mocker.patch.object(ArchiveCache, "fetch", autospec=True, side_effect=error)

    outcome = run(ScanImagesJob(record, extractor=one_by_one, analyzer=analyzer))

    assert outcome == JobOutcome("Images scanned: 3 of 4, archives or files that could not be read: 1", False)
    assert len(step.seen) == 3


def test_a_step_a_viewer_had_run_is_not_run_again(
    record: Path, steps: AnalysisSteps, analyzer: ImageAnalyzer, scanned: list[str]
) -> None:
    """A viewer and a scan of one record share the images and their stamps.

    **Test steps:**

    * scan with nothing to run, then have a viewer ask for one image's step
    * scan, and verify the step ran once on each image, and none was extracted again
    """
    coordinator = RenameCoordinator()
    store = PreviewStore.of(record, coordinator)
    run(ScanImagesJob(record, coordinator=coordinator, analyzer=analyzer))
    scanned.clear()
    step = StandInStep()
    steps.register(step.step)
    done = Event()
    with analyzer.asker(store, ReadRank.ACTIVE_VIEWER) as viewer:
        wish = steps.on_read(enabled=True, redaction=False, redo_outdated=False)
        assert viewer.ask(next(iter(store.scans())), wish, lambda _: done.set())
        assert done.wait(WAIT_SECONDS)

    assert run(ScanImagesJob(record, coordinator=coordinator, analyzer=analyzer)).clean

    assert sorted(step.seen) == [(40, 60), (50, 50), (60, 40)]
    assert not scanned
    assert stamps(record) == dict.fromkeys(NAMES, {TAG_STEP: 1})


def test_whether_redaction_is_on_is_kept_with_the_job(record: Path) -> None:
    """A saved scan runs the steps it was asked for with; one saved before there were any redacts nothing.

    **Test steps:**

    * capture a scan with redaction on, and restore it from JSON
    * restore it without that key, and verify redaction is off
    """
    state = json.loads(json.dumps(ScanImagesJob(record, redaction=True).capture_state()))
    restored, older = ScanImagesJob(), ScanImagesJob(redaction=True)

    restored.restore_state(state)
    older.restore_state({name: value for name, value in state.items() if name != STATE_REDACTION_KEY})

    assert (restored.redaction, older.redaction) == (True, False)
