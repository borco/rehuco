"""Tests for the threads that run the steps on working images (#803): which runs next, what runs once, and what the
askers are told.

A step is a stand-in, held where a test needs one thread busy; nothing is ordered by time.
"""

from pathlib import Path
from queue import Empty, Queue
from threading import Event
from typing import Final
from unittest.mock import MagicMock

from PIL import Image
from pytest import LogCaptureFixture, fixture, mark
from pytest_mock import MockerFixture
from rehuco_core import (
    REDACT_STEP,
    TAG_STEP,
    Analysis,
    AnalysisAsker,
    AnalysisStep,
    AnalysisSteps,
    AnalysisWish,
    ImageAnalyzer,
    PreviewStore,
    ReadRank,
    RenameCoordinator,
    ScanKey,
    ScannedImage,
    StepFindings,
    StepRecord,
)
from rehuco_core.image_scanning import scan_image

from rehuco_core_tests.scan_images_helpers import WAIT_SECONDS, StandInStep, encoded, write_resource

ON_READ: Final = {"enabled": True, "redaction": True, "redo_outdated": False}
"""A viewer's settings with everything on but the redoing."""


class Answers:
    """What an asker was told, in order."""

    def __init__(self) -> None:
        self.__queue: Final[Queue[Analysis]] = Queue()

    def __call__(self, analysis: Analysis) -> None:
        """Take an answer.

        :param analysis: the answer.
        """
        self.__queue.put(analysis)

    def next(self) -> Analysis:
        """Wait for the next answer.

        :returns: the answer.
        """
        return self.__queue.get(timeout=WAIT_SECONDS)

    @property
    def none_left(self) -> bool:
        """Whether nothing more was said."""
        try:
            self.__queue.get_nowait()
        except Empty:
            return True
        return False


def key(number: int) -> ScanKey:
    """An image's key.

    :param number: which image.
    :returns: the key.
    """
    return f"{number}.jpg", number, "0000000a", 0


def scanned(number: int) -> ScannedImage:
    """An image as a scan leaves it, ``number`` pixels wide.

    :param number: which image.
    :returns: the result, with a real working image.
    """
    return scan_image(key(number), encoded(number, 20), 512)


@fixture(name="timer", autouse=True)
def fixture_timer(mocker: MockerFixture) -> MagicMock:
    """Stand in for the store's timer, so nothing is written behind a test.

    :param mocker: pytest-mock fixture.
    :returns: the stand-in ``threading.Timer`` class.
    """
    return mocker.patch("rehuco_core.preview_store.threading.Timer")


@fixture(name="store")
def fixture_store(tmp_path: Path) -> PreviewStore:
    """A record's store holding four images, 1 to 4 pixels wide, unwritten.

    :param tmp_path: the test's folder.
    :returns: the store.
    """
    store = PreviewStore.of(write_resource(tmp_path / "pack one", {}), RenameCoordinator())
    store.put(scanned(number) for number in range(1, 5))
    return store


def analyzer_of(*stand_ins: StandInStep) -> ImageAnalyzer:
    """An analyzer of one thread.

    :param stand_ins: its steps.
    :returns: the analyzer.
    """
    return ImageAnalyzer(AnalysisSteps(one.step for one in stand_ins), workers=1)


def on_read(analyzer: ImageAnalyzer) -> AnalysisWish:
    """What a viewer wants with everything on but the redoing.

    :param analyzer: the analyzer.
    :returns: the wish.
    """
    return analyzer.steps.on_read(**ON_READ)


# region One image


def test_an_images_steps_run_once(store: PreviewStore) -> None:
    """Each step runs on the working image, the store has it before the asker is told, and viewing the image again
    runs nothing.

    **Test steps:**

    * ask for an image, and verify both steps ran on it and none failed
    * verify in the answer's own call that the store lacks nothing
    * ask again, and verify nothing was asked for
    """
    tag, redact = StandInStep(TAG_STEP), StandInStep(REDACT_STEP)
    analyzer = analyzer_of(tag, redact)
    wish = on_read(analyzer)
    answers = Answers()
    lacked: list[object] = []

    def told(analysis: Analysis) -> None:
        lacked.append(store.missing_steps(key(3), wish))
        answers(analysis)

    with analyzer.asker(store, ReadRank.VIEWER) as viewer:
        assert viewer.ask(key(3), wish, told)
        assert answers.next() == Analysis(key(3), {})
        assert not viewer.ask(key(3), wish, answers)

    assert (tag.seen, redact.seen) == ([(3, 20)], [(3, 20)])
    assert lacked == [()]


def test_only_the_step_an_image_lacks_runs(store: PreviewStore) -> None:
    """A tagged image is not tagged again when redaction is turned on; off and on again runs nothing.

    **Test steps:**

    * have an image tagged with redaction off, then ask with it on, off and on
    * verify the tagging and the redaction ran once each
    """
    tag, redact = StandInStep(TAG_STEP), StandInStep(REDACT_STEP)
    analyzer = analyzer_of(tag, redact)
    answers = Answers()

    asked: list[bool] = []
    with analyzer.asker(store, ReadRank.VIEWER) as viewer:
        for redaction in (False, True, False, True):
            wish = analyzer.steps.on_read(enabled=True, redaction=redaction, redo_outdated=False)
            asked.append(viewer.ask(key(1), wish, answers))
            if asked[-1]:
                answers.next()

    assert asked == [True, True, False, False]
    assert (len(tag.seen), len(redact.seen)) == (1, 1)


def test_nothing_runs_on_read_unless_that_is_on(store: PreviewStore) -> None:
    """With *on read* off a viewer asks for nothing.

    **Test steps:**

    * ask for an image under the wish of that setting
    * verify nothing was asked for
    """
    tag = StandInStep()
    analyzer = analyzer_of(tag)

    with analyzer.asker(store, ReadRank.VIEWER) as viewer:
        assert not viewer.ask(
            key(1), analyzer.steps.on_read(enabled=False, redaction=True, redo_outdated=True), Answers()
        )
    assert not tag.seen


def test_a_step_with_nothing_to_run_leaves_no_mark(store: PreviewStore) -> None:
    """Version 0 is not run and not stamped, so the first real version runs on the image.

    **Test steps:**

    * ask at version 0, and verify nothing was asked for
    * register version 1, ask, and verify it ran
    """
    analyzer = analyzer_of(StandInStep(version=0))
    answers = Answers()
    real = StandInStep()

    with analyzer.asker(store, ReadRank.VIEWER) as viewer:
        assert not viewer.ask(key(1), on_read(analyzer), answers)
        analyzer.steps.register(real.step)
        assert viewer.ask(key(1), on_read(analyzer), answers)
        answers.next()

    assert real.seen == [(1, 20)]


# endregion

# region What can go wrong


def test_a_step_that_raises_costs_nothing_else(store: PreviewStore) -> None:
    """A failure is an answer with its reason; the other step ran, and no viewer has the failed one run again.

    **Test steps:**

    * ask for an image with a step that raises before one that does not
    * verify the reason, that the other ran, and that the viewer has nothing left to ask for
    * verify a scan has
    """
    tag, redact = StandInStep(TAG_STEP, error=ValueError("no such layer")), StandInStep(REDACT_STEP)
    analyzer = analyzer_of(tag, redact)
    answers = Answers()

    with analyzer.asker(store, ReadRank.VIEWER) as viewer:
        assert viewer.ask(key(1), on_read(analyzer), answers)
        assert answers.next().failures == {TAG_STEP: "no such layer"}
        assert not viewer.ask(key(1), on_read(analyzer), answers)

    assert len(redact.seen) == 1
    assert store.missing_steps(key(1), analyzer.steps.for_scan(redaction=True)) == (tag.step,)


@mark.parametrize("working", [None, b"no image"])
def test_an_image_without_a_working_image_is_a_failure(store: PreviewStore, working: bytes | None) -> None:
    """Every step fails when there is nothing to look at, so nobody is left waiting.

    **Test steps:**

    * ask for an image the store has only the size of, and for one with a damaged working image
    * verify the step failed with a reason and did not run
    """
    tag = StandInStep()
    analyzer = analyzer_of(tag)
    answers = Answers()
    store.put([ScannedImage(key(9), 40, 30)])

    with analyzer.asker(store, ReadRank.VIEWER) as viewer:
        assert viewer.ask(key(9), on_read(analyzer), answers, working)
        assert answers.next().failures[TAG_STEP]
    assert not tag.seen


def test_a_working_image_out_of_reach_is_not_remembered_as_a_failure(
    store: PreviewStore, mocker: MockerFixture
) -> None:
    """A share away for a moment fails the request and no more: whoever asks again has the step run (#805).

    **Test steps:**

    * ask for an image whose working image cannot be read, and verify the answer says so
    * have it readable again, ask again, and verify the step ran
    """
    tag = StandInStep()
    analyzer = analyzer_of(tag)
    answers = Answers()
    unreadable = mocker.patch.object(PreviewStore, "working_image", return_value=None)

    with analyzer.asker(store, ReadRank.VIEWER) as viewer:
        assert viewer.ask(key(1), on_read(analyzer), answers)
        assert answers.next().failures[TAG_STEP]
        mocker.stop(unreadable)

        assert viewer.ask(key(1), on_read(analyzer), answers)
        assert not answers.next().failures

    assert len(tag.seen) == 1


def test_a_pack_that_cannot_be_written_is_analyzed_from_what_is_handed_over(
    store: PreviewStore, mocker: MockerFixture
) -> None:
    """The working image the asker has just made is looked at, there being no other copy; a second asker's will do.

    **Test steps:**

    * have the store refused its file, which lets go of the working images
    * hold the thread on another image, ask for one without its working image, then for the same with it
    * verify the step ran on it
    """
    mocker.patch("rehuco_core.preview_store.locked_record", side_effect=PermissionError("Access is denied"))
    store.flush()
    assert store.working_image(key(2)) is None
    tag = StandInStep(held=True)
    analyzer = analyzer_of(tag)
    answers = Answers()
    made = {number: result.working.webp for number in (1, 2) if (result := scanned(number)).working}

    with analyzer.asker(store, ReadRank.VIEWER) as viewer:
        viewer.ask(key(1), on_read(analyzer), answers, made[1])
        assert tag.begun.wait(WAIT_SECONDS)
        viewer.ask(key(2), on_read(analyzer), answers)
        viewer.ask(key(2), on_read(analyzer), answers, made[2])
        viewer.ask(key(2), on_read(analyzer), answers, b"not needed")
        tag.release()
        assert [answers.next().failures for _ in range(4)] == [{}] * 4

    assert tag.seen == [(1, 20), (2, 20)]


def test_an_asker_or_a_store_that_raises_ends_nothing(
    store: PreviewStore, caplog: LogCaptureFixture, mocker: MockerFixture
) -> None:
    """A listener that raises keeps no other from being told, and a store that raises none from being answered.

    **Test steps:**

    * ask for an image with a listener that raises and with one that does not, and verify the second was told
    * have the store raise as it is stamped, and verify the next answer says why
    """
    tag = StandInStep(held=True)
    analyzer = analyzer_of(tag)
    answers = Answers()

    def broken(_: Analysis) -> None:
        raise RuntimeError("gone")

    with analyzer.asker(store, ReadRank.VIEWER) as viewer:
        viewer.ask(key(1), on_read(analyzer), broken)
        viewer.ask(key(1), on_read(analyzer), answers)
        tag.release()
        assert answers.next() == Analysis(key(1), {})

        mocker.patch.object(PreviewStore, "stamp", autospec=True, side_effect=RuntimeError("no more threads"))
        viewer.ask(key(2), on_read(analyzer), answers)
        assert answers.next().failures == {TAG_STEP: "no more threads"}

    assert "failed to take it" in caplog.text
    assert "could not be kept" in caplog.text


# endregion

# region Several requests


def busy(analyzer: ImageAnalyzer, store: PreviewStore, step: StandInStep) -> AnalysisAsker:
    """Keep an analyzer's one thread on image 4 until ``step`` is released.

    :param analyzer: the analyzer.
    :param store: the store.
    :param step: the step, held.
    :returns: the asker whose image it is.
    """
    asker = analyzer.asker(store, ReadRank.JOB)
    assert asker.ask(key(4), on_read(analyzer), lambda _: None)
    assert step.begun.wait(WAIT_SECONDS)
    return asker


def test_a_viewers_image_goes_before_a_jobs(store: PreviewStore) -> None:
    """By rank, and an image a job already waits for moves up when a viewer wants it, never down.

    **Test steps:**

    * with the thread busy, have a job ask for 1 and 2, a viewer for 3, and the active viewer for 2
    * have the job ask for 3 too
    * verify 2 was analyzed first, then 3, then 1, each once
    """
    tag = StandInStep(held=True)
    analyzer = analyzer_of(tag)
    wish = on_read(analyzer)
    answers = Answers()

    with (
        busy(analyzer, store, tag),
        analyzer.asker(store, ReadRank.JOB) as job,
        analyzer.asker(store, ReadRank.VIEWER) as viewer,
        analyzer.asker(store, ReadRank.ACTIVE_VIEWER) as active,
    ):
        job.ask(key(1), wish, answers)
        job.ask(key(2), wish, answers)
        viewer.ask(key(3), wish, answers)
        active.ask(key(2), wish, answers)
        job.ask(key(3), wish, answers)
        tag.release()
        assert [answers.next().key[1] for _ in range(5)] == [2, 2, 3, 3, 1]

    assert [width for width, _ in tag.seen] == [4, 2, 3, 1]


def test_what_waits_can_be_withdrawn(store: PreviewStore) -> None:
    """An image nobody wants any more is not analyzed; one somebody else wants is, at their rank; one in work is
    finished.

    **Test steps:**

    * with the thread busy, have a viewer ask for 1, 2 and 3 and a job for 3 and then 1
    * withdraw the viewer's 2, then all of its, and verify the counts
    * verify the busy image's own request is not withdrawn
    * verify the rest ran in the job's order, and the viewer was told nothing
    """
    tag = StandInStep(held=True)
    analyzer = analyzer_of(tag)
    wish = on_read(analyzer)
    told_viewer, told_job = Answers(), Answers()

    with (
        busy(analyzer, store, tag) as first,
        analyzer.asker(store, ReadRank.VIEWER) as viewer,
        analyzer.asker(store, ReadRank.JOB) as job,
    ):
        for number in (1, 2, 3):
            viewer.ask(key(number), wish, told_viewer)
        for number in (3, 1):
            job.ask(key(number), wish, told_job)

        assert viewer.withdraw(key(2)) == 1
        assert viewer.withdraw() == 2
        assert viewer.withdraw() == 0
        assert first.withdraw() == 0
        tag.release()
        assert {told_job.next().key[1] for _ in range(2)} == {1, 3}

    assert told_viewer.none_left
    assert sorted(width for width, _ in tag.seen) == [1, 3, 4]


def test_two_askers_of_one_rank_keep_the_place(store: PreviewStore) -> None:
    """Withdrawing one of two equal requests leaves the image where it was in line.

    **Test steps:**

    * with the thread busy, have two jobs ask for 1 and one of them for 2, and withdraw the other's 1
    * verify 1 is still analyzed before 2
    """
    tag = StandInStep(held=True)
    analyzer = analyzer_of(tag)
    wish = on_read(analyzer)
    answers = Answers()

    with (
        busy(analyzer, store, tag),
        analyzer.asker(store, ReadRank.JOB) as one,
        analyzer.asker(store, ReadRank.JOB) as other,
    ):
        other.ask(key(1), wish, answers)
        one.ask(key(1), wish, answers)
        one.ask(key(2), wish, answers)
        assert other.withdraw(key(1)) == 1
        tag.release()
        assert [answers.next().key[1] for _ in range(2)] == [1, 2]


def test_a_closed_asker_asks_for_nothing(store: PreviewStore) -> None:
    """Closing withdraws what waits, twice without harm.

    **Test steps:**

    * with the thread busy, ask for an image, close twice, and ask again
    * verify only the busy image was analyzed
    """
    tag = StandInStep(held=True)
    analyzer = analyzer_of(tag)
    done = Event()
    blocking = busy(analyzer, store, tag)
    blocking.ask(key(4), on_read(analyzer), lambda _: done.set())
    viewer = analyzer.asker(store, ReadRank.VIEWER)
    assert viewer.ask(key(1), on_read(analyzer), Answers())

    viewer.close()
    viewer.close()

    assert not viewer.ask(key(2), on_read(analyzer), Answers())
    tag.release()
    assert done.wait(WAIT_SECONDS)
    assert tag.seen == [(4, 20)]


def test_two_threads_never_run_a_step_twice_on_an_image(store: PreviewStore) -> None:
    """An image asked for with other steps while it is in work waits for that to end, and the other thread takes the
    next image instead.

    **Test steps:**

    * have two threads, one held at an image's tagging, and ask for both its steps, then for another image
    * verify the other image is analyzed meanwhile
    * let the first go on, and verify its tagging ran once
    """
    tag, redact = StandInStep(TAG_STEP, held=True), StandInStep(REDACT_STEP)
    steps = AnalysisSteps((tag.step, redact.step))
    analyzer = ImageAnalyzer(steps, workers=2)
    answers, first = Answers(), Answers()
    redact_only = AnalysisWish((redact.step,))

    with analyzer.asker(store, ReadRank.VIEWER) as viewer, analyzer.asker(store, ReadRank.JOB) as job:
        viewer.ask(key(1), steps.on_read(enabled=True, redaction=False, redo_outdated=False), first)
        assert tag.begun.wait(WAIT_SECONDS)
        job.ask(key(1), steps.for_scan(redaction=True), first)
        job.ask(key(2), redact_only, answers)
        assert answers.next().key == key(2)
        assert [width for width, _ in tag.seen] == [1]

        tag.release()
        assert [first.next().failures for _ in range(2)] == [{}, {}]

    assert (tag.seen, redact.seen) == ([(1, 20)], [(2, 20), (1, 20)])


@mark.parametrize(("scan_too", "runs"), [(False, 1), (True, 2)])
def test_a_step_that_failed_while_an_image_waited_is_tried_again_for_a_scan_only(
    store: PreviewStore, scan_too: bool, runs: int
) -> None:
    """A viewer whose image waits for more steps is told of the one that failed meanwhile, and it is not run again.

    **Test steps:**

    * hold a step that will fail on an image, and have a viewer, and a scan or not, ask for both steps of it
    * let it go on, and verify how often it ran, and that everyone was told it failed
    """
    tag, redact = StandInStep(TAG_STEP, error=ValueError("no such layer"), held=True), StandInStep(REDACT_STEP)
    analyzer = analyzer_of(tag, redact)
    answers = Answers()

    with analyzer.asker(store, ReadRank.VIEWER) as viewer:
        viewer.ask(key(1), analyzer.steps.on_read(enabled=True, redaction=False, redo_outdated=False), answers)
        assert tag.begun.wait(WAIT_SECONDS)
        viewer.ask(key(1), on_read(analyzer), answers)
        if scan_too:
            viewer.ask(key(1), analyzer.steps.for_scan(redaction=True), answers)
        tag.release()
        told = [answers.next().failures for _ in range(3 if scan_too else 2)]

    assert all(set(failures) == {TAG_STEP} for failures in told)
    assert (len(tag.seen), len(redact.seen)) == (runs, 1)


def test_a_scan_retries_a_step_a_viewers_running_request_passed_over(store: PreviewStore) -> None:
    """A scan that asks while a viewer's request is in work, which left out a step that had failed, has it tried.

    **Test steps:**

    * have a step fail for a viewer, whose next request, for both steps, is held at the other one
    * have a scan ask for both meanwhile, the step working by then
    * let it go on, and verify the scan was told of no failure
    """
    tag, redact = StandInStep(TAG_STEP, held=True), StandInStep(REDACT_STEP, held=True)
    failing = [ValueError("no such layer")]

    def flaky(pixels: Image.Image) -> StepFindings:
        tag.step.run(pixels)
        if failing:
            raise failing.pop()
        return StepFindings()

    analyzer = ImageAnalyzer(AnalysisSteps((AnalysisStep(TAG_STEP, 1, flaky), redact.step)), workers=1)
    viewed, told_scan = Answers(), Answers()

    with analyzer.asker(store, ReadRank.VIEWER) as viewer, analyzer.asker(store, ReadRank.JOB) as job:
        viewer.ask(key(1), analyzer.steps.on_read(enabled=True, redaction=False, redo_outdated=False), viewed)
        assert tag.begun.wait(WAIT_SECONDS)
        viewer.ask(key(1), on_read(analyzer), viewed)
        tag.release()
        assert redact.begun.wait(WAIT_SECONDS)
        job.ask(key(1), analyzer.steps.for_scan(redaction=True), told_scan)
        redact.release()
        assert not told_scan.next().failures

    assert (len(tag.seen), len(redact.seen)) == (2, 1)


def test_a_step_that_ran_for_someone_else_meanwhile_is_not_run_again(store: PreviewStore) -> None:
    """Two requests for different steps of one image run each step once.

    **Test steps:**

    * with the thread busy, ask for an image's tags alone, and then for both its steps
    * verify each step ran on it once, though both requests wanted the tags
    """
    tag, redact = StandInStep(TAG_STEP, held=True), StandInStep(REDACT_STEP)
    analyzer = analyzer_of(tag, redact)
    answers = Answers()
    tags_only = analyzer.steps.on_read(enabled=True, redaction=False, redo_outdated=False)

    with busy(analyzer, store, tag), analyzer.asker(store, ReadRank.JOB) as job:
        job.ask(key(1), tags_only, answers)
        job.ask(key(1), on_read(analyzer), answers)
        job.ask(key(2), tags_only, answers)
        # stamped while it waits, by whoever else
        store.stamp(key(2), {TAG_STEP: StepRecord(1)})
        tag.release()
        assert [answers.next().failures for _ in range(3)] == [{}] * 3

    assert [width for width, _ in tag.seen] == [4, 1]
    assert [width for width, _ in redact.seen] == [4, 1]


# endregion
