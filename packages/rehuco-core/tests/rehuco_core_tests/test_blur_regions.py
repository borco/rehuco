"""Tests for the blur regions a detector finds (#324): the step made of a backend, and its boxes on their way through
the analyzer, the store and the sidecar.

The detector is a stand-in. The fixtures of :mod:`test_preview_store` are imported by name.
"""

import sqlite3
from pathlib import Path
from typing import Final

from PIL import Image
from pytest import LogCaptureFixture, fixture, raises
from pytest_mock import MockerFixture
from rehuco_core import (
    BLUR_REGIONS_CONTRACT,
    REDACT_STEP,
    SCAN_APPLICATION_ID,
    TAG_STEP,
    AnalysisStep,
    AnalysisSteps,
    AnalysisWish,
    BlurBox,
    BlurClass,
    ImageAnalyzer,
    ModelIdentity,
    PreviewStore,
    ReadRank,
    RenameCoordinator,
    ScanKey,
    ScannedImage,
    ScanSidecar,
    StepFindings,
    StepRecord,
    StepUnavailableError,
    read_sidecar,
    redact_step,
    scan_sidecar_path,
)
from rehuco_core.image_scanning import scan_image
from rehuco_core.migrations import rehuimg
from rehuco_core.record_file_lock import lock_path_for, locked_record

from rehuco_core_tests.scan_images_helpers import encoded
from rehuco_core_tests.test_image_analysis import Answers
from rehuco_core_tests.test_preview_store import (  # noqa: F401  # pylint: disable=unused-import
    MODULE,
    fixture_coordinator,
    fixture_record,
    fixture_store,
    fixture_timer,
    key,
    result,
)

SMALL: Final = ModelIdentity("small", "aa")
LARGE: Final = ModelIdentity("large", "bb")

FIRST_BOX: Final = BlurBox(BlurClass.FEMALE_NIPPLES, True, 0.75, 0.25, 0.125, 0.5, 0.375)
SECOND_BOX: Final = BlurBox(BlurClass.FEMALE_GENITALS, False, 0.1, 0.0, 0.5, 1.0, 1.0)


class StandInBackend:
    """A backend that finds the same boxes in every image.

    :param boxes: them.
    :param model: the model it says it runs.
    :param unavailable: why the model cannot be used, or ``None`` when it can.
    """

    def __init__(self, *boxes: BlurBox, model: ModelIdentity = SMALL, unavailable: str | None = None) -> None:
        self.boxes: Final = boxes
        self.unavailable = unavailable
        self.says_early = True
        """Whether a model that cannot be used says so when asked, or only once it is given an image."""
        self.seen: Final[list[tuple[int, int]]] = []
        self.__model: Final = model

    @property
    def blur_region_model(self) -> ModelIdentity:
        """The model."""
        return self.__model

    def check_blur_regions(self) -> None:
        """Say whether the model can be used.

        :raises StepUnavailableError: it cannot, and says so early.
        """
        if self.unavailable is not None and self.says_early:
            raise StepUnavailableError(self.unavailable)

    def blur_regions(self, pixels: Image.Image) -> tuple[BlurBox, ...]:
        """Find the boxes.

        :param pixels: the image; only its size is kept.
        :returns: the boxes.
        """
        self.seen.append(pixels.size)
        if self.unavailable is not None:
            raise StepUnavailableError(self.unavailable)
        return self.boxes


def found(*boxes: BlurBox, model: ModelIdentity = SMALL, version: int = 1) -> dict[str, StepRecord]:
    """A stamp of the redact step.

    :param boxes: what it found.
    :param model: with which model.
    :param version: at which version.
    :returns: the stamp, by the step's name.
    """
    return {REDACT_STEP: StepRecord(version, model, StepFindings(blur_boxes=boxes))}


def stamps(record: Path) -> dict[ScanKey, dict[str, StepRecord]]:
    """The stamps in a record's sidecar.

    :param record: the record.
    :returns: them, by the images' keys.
    """
    return read_sidecar(record, ScanSidecar.stamps, {})


def analyzed(store: PreviewStore, backend: StandInBackend, number: int = 1) -> dict[str, str]:
    """Have a scan's steps run on an image, if it lacks any.

    :param store: the record's store.
    :param backend: who runs the model.
    :param number: which image.
    :returns: why each step that failed did.
    """
    analyzer = ImageAnalyzer(AnalysisSteps((redact_step(backend),)), workers=1)
    return asked(analyzer, store, number)


def asked(analyzer: ImageAnalyzer, store: PreviewStore, number: int = 1) -> dict[str, str]:
    """Ask an analyzer for an image as a scan does, and wait for the answer.

    :param analyzer: the analyzer.
    :param store: the record's store.
    :param number: which image.
    :returns: why each step that failed did.
    """
    answers = Answers()
    with analyzer.asker(store, ReadRank.JOB) as job:
        if not job.ask(key(number), analyzer.steps.for_scan(redaction=True), answers):
            return {}
        return dict(answers.next().failures)


@fixture(name="images")
def fixture_images(store: PreviewStore) -> PreviewStore:
    """The record's store, holding two images with real working images, written.

    :param store: the store.
    :returns: it.
    """
    store.write([scan_image(key(number), encoded(40, 20), 512) for number in (1, 2)])
    return store


# region The step


def test_no_backend_leaves_the_step_with_nothing_to_run() -> None:
    """Without the package, or a model chosen, redaction stays at version 0.

    **Test steps:**

    * make the step of no backend
    * verify it is the one there is to begin with
    """
    assert redact_step(None) == AnalysisStep(REDACT_STEP)


def test_what_a_backend_finds_is_kept_with_its_model(record: Path, images: PreviewStore) -> None:
    """The boxes come back as they were found, beside the version and the model; an image where nothing was found is
    told from one nobody looked at.

    **Test steps:**

    * analyze one image with a backend that finds two boxes, and verify the other image's boxes are not known
    * analyze that one with a backend of the same model that finds nothing
    * write, and verify the file and a store that reads it say the same
    """
    assert images.blur_boxes(key(1)) is None

    assert not analyzed(images, StandInBackend(FIRST_BOX, SECOND_BOX))
    assert images.blur_boxes(key(2)) is None
    assert not analyzed(images, StandInBackend(), 2)
    images.write()

    assert stamps(record) == {key(1): found(FIRST_BOX, SECOND_BOX, version=BLUR_REGIONS_CONTRACT), key(2): found()}
    other = PreviewStore.of(record, RenameCoordinator())
    other.load()
    assert (other.blur_boxes(key(1)), other.blur_boxes(key(2))) == ((FIRST_BOX, SECOND_BOX), ())


def test_another_model_is_run_when_outdated_results_are_redone(images: PreviewStore) -> None:
    """A scan looks again with another model, and its boxes replace the first one's; a viewer does when asked to redo.

    **Test steps:**

    * analyze an image with one model, and verify a viewer with another lacks the step only when it redoes
    * have a scan run the other, and verify the boxes are the other's and a second scan runs nothing
    """
    analyzed(images, StandInBackend(FIRST_BOX))
    other = StandInBackend(SECOND_BOX, model=LARGE)
    step = redact_step(other)
    assert images.missing_steps(key(1), AnalysisWish((step,))) == ()
    assert images.missing_steps(key(1), AnalysisWish((step,), redo_outdated=True)) == (step,)

    analyzed(images, other)
    analyzed(images, other)

    assert images.blur_boxes(key(1)) == (SECOND_BOX,)
    assert other.seen == [(40, 20)]


def test_a_model_that_cannot_be_used_says_nothing_about_the_image(
    images: PreviewStore, caplog: LogCaptureFixture
) -> None:
    """A missing model or a server that is off is logged once, not for every image, and the images are tried again.

    **Test steps:**

    * ask for two images while the model cannot be used, and verify both fail and one warning is logged
    * verify a viewer still lacks the step
    * have it work, ask again, and verify the boxes; have it stop again, and verify that is logged again
    """
    backend = StandInBackend(FIRST_BOX, unavailable="the server does not answer")
    analyzer = ImageAnalyzer(AnalysisSteps((redact_step(backend),)), workers=1)

    assert [asked(analyzer, images, number) for number in (1, 2)] == [{REDACT_STEP: "the server does not answer"}] * 2
    assert [one.getMessage() for one in caplog.records] == [
        "The step 'redact' cannot run now: the server does not answer"
    ]
    wish = analyzer.steps.on_read(enabled=True, redaction=True, redo_outdated=False)
    assert images.missing_steps(key(1), wish) == wish.steps

    backend.unavailable = None
    assert not asked(analyzer, images)
    assert images.blur_boxes(key(1)) == (FIRST_BOX,)
    backend.unavailable = "the server does not answer"
    asked(analyzer, images, 2)
    assert len(caplog.records) == 2


def test_no_image_is_read_for_a_model_that_cannot_be_used(images: PreviewStore, mocker: MockerFixture) -> None:
    """A model that is not there says so before the working image is read and decoded, which would be for nothing.

    **Test steps:**

    * ask for an image while the model cannot be used
    * verify the reason, and that the working image was neither read nor given to the model
    """
    backend = StandInBackend(FIRST_BOX, unavailable="its file is gone")
    read = mocker.spy(images, "working_image")

    assert analyzed(images, backend) == {REDACT_STEP: "its file is gone"}

    read.assert_not_called()
    assert not backend.seen


def test_a_model_that_stops_at_an_image_says_nothing_about_it_either(images: PreviewStore) -> None:
    """A server that is found off by the image sent to it is no failure of that image.

    **Test steps:**

    * have the model be usable when asked, and not once it is given the image
    * verify the reason, that the image was given to it, and that the image still lacks the step
    """
    backend = StandInBackend(FIRST_BOX, unavailable="the server does not answer")
    backend.says_early = False
    step = redact_step(backend)

    assert analyzed(images, backend) == {REDACT_STEP: "the server does not answer"}

    assert backend.seen == [(40, 20)]
    assert images.missing_steps(key(1), AnalysisWish((step,))) == (step,)


def test_a_failure_with_one_model_does_not_hide_another(images: PreviewStore) -> None:
    """A step that failed on an image is tried on it again once another model is chosen.

    **Test steps:**

    * have the step fail with one model
    * verify a viewer lacks it with another one only
    """
    small, large = redact_step(StandInBackend()), redact_step(StandInBackend(model=LARGE))
    images.fail(key(1), [small])

    assert images.missing_steps(key(1), AnalysisWish((small,))) == ()
    assert images.missing_steps(key(1), AnalysisWish((large,))) == (large,)


# endregion

# region The store


def test_boxes_are_kept_while_they_cannot_be_written(record: Path, store: PreviewStore, mocker: MockerFixture) -> None:
    """Boxes behind someone else's lock are known meanwhile, also once the file is loaded again, and written later.

    **Test steps:**

    * flush an image's boxes while a lock is beside the record, load, and verify the store has them and the file has not
    * remove the lock and flush, and verify the file has them
    """
    store.write([result(1)])
    store.stamp(key(1), found(FIRST_BOX))
    mocker.patch(f"{MODULE}.locked_record", side_effect=lambda path, *, user: locked_record(path, user=user, timeout=0))
    lock_path_for(record).write_text("someone", encoding="utf-8")

    store.flush()
    store.load()
    assert store.blur_boxes(key(1)) == (FIRST_BOX,)
    assert not stamps(record)

    lock_path_for(record).unlink()
    store.flush()
    assert stamps(record) == {key(1): found(FIRST_BOX)}


# endregion

# region The file


def test_a_newer_versions_boxes_stay(tmp_path: Path) -> None:
    """A stamp and its boxes go together: an older version changes neither, the same version with another model both,
    and the other step's stamp touches no box.

    **Test steps:**

    * stamp an image at version 2 with a box, then at version 1 with another, and verify the first is there
    * stamp it at version 2 with another model and box, and tag it, and verify the second box is there alone
    * drop the image and verify no box is left
    """
    path = scan_sidecar_path(tmp_path / "info.rehu")
    with ScanSidecar.open_to_write(path) as sidecar:
        sidecar.write([ScannedImage(key(1), 40, 30)])
        sidecar.stamp({key(1): found(FIRST_BOX, version=2)})
        sidecar.stamp({key(1): found(SECOND_BOX, model=LARGE)})
        assert sidecar.stamps() == {key(1): found(FIRST_BOX, version=2)}

        replaced = found(SECOND_BOX, model=LARGE, version=2)
        sidecar.stamp({key(1): replaced})
        sidecar.stamp({key(1): {TAG_STEP: StepRecord(1)}})
        assert sidecar.stamps() == {key(1): replaced | {TAG_STEP: StepRecord(1)}}

        sidecar.drop([key(1)])

    connection = sqlite3.connect(path)
    assert connection.execute("SELECT count(*) FROM blur_boxes").fetchone() == (0,)
    connection.close()


def test_a_stamp_and_its_boxes_land_together_or_not_at_all(tmp_path: Path) -> None:
    """A write that fails between the stamp and its boxes leaves what was there.

    **Test steps:**

    * stamp an image, then again with a box the file refuses
    * verify it raises, and that the first stamp and its box are there
    """
    refused = BlurBox(BlurClass.MALE_GENITALS, True, None, 0, 0, 1, 1)  # type: ignore[arg-type]
    with ScanSidecar.open_to_write(scan_sidecar_path(tmp_path / "info.rehu")) as sidecar:
        sidecar.write([ScannedImage(key(1), 40, 30)])
        sidecar.stamp({key(1): found(FIRST_BOX)})

        with raises(sqlite3.IntegrityError):
            sidecar.stamp({key(1): found(refused, model=LARGE)})

        assert sidecar.stamps() == {key(1): found(FIRST_BOX)}


def test_a_version_2_file_keeps_every_row(tmp_path: Path) -> None:
    """The boxes are added to a file of the version before without letting anything go; its stamps name no model.

    **Test steps:**

    * write a version 2 file with an image, its working image, its listing and a stamp
    * open it for writing, and verify the version and that all of it is there
    """
    path = scan_sidecar_path(tmp_path / "info.rehu")
    connection = sqlite3.connect(path, autocommit=True)
    for _, step in rehuimg.CHAIN[:2]:
        step(connection)
    connection.execute("INSERT INTO images VALUES (1, 'a.jpg', 9, 'ff', 0, 40, 30, NULL, NULL)")
    connection.execute("INSERT INTO working_images VALUES (1, 512, 40, 30, x'00')")
    connection.execute("INSERT INTO image_stages VALUES (1, 'tag', 2)")
    connection.execute("INSERT INTO members VALUES (0, 'pack.zip', 1)")
    connection.execute(f"PRAGMA application_id = {SCAN_APPLICATION_ID}")
    connection.execute("PRAGMA user_version = 2")
    connection.close()

    image: ScanKey = ("a.jpg", 9, "ff", 0)
    with ScanSidecar.open_to_write(path) as sidecar:
        assert sidecar.version == rehuimg.CURRENT_VERSION
        assert list(sidecar.scans()) == [image]
        assert sidecar.working_image(image) == b"\x00"
        assert sidecar.stamps() == {image: {TAG_STEP: StepRecord(2)}}
        assert [(one.archive, one.key) for one in sidecar.listing()] == [("pack.zip", image)]


# endregion
