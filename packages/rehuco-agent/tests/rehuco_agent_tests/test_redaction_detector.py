"""Tests for the detector behind redaction (#324): which one a choice names, how it is tried, and that the redaction
step runs it.

The models are never loaded: the detectors' own answers are stand-ins.
"""

import sys
from collections.abc import Iterator
from importlib.util import find_spec, module_from_spec
from pathlib import Path
from typing import Final

from pytest import LogCaptureFixture, fixture, mark, param, raises
from pytest_mock import MockerFixture
from rehuco_agent import redaction_detector
from rehuco_agent.redaction_detector import (
    detector_of,
    download,
    downloadable_models,
    finds_text,
    follow_detector_setting,
    hash_of,
    models_folder,
    problem_with,
    try_detector,
)
from rehuco_agent.settings.detector_choice import DetectorChoice, DetectorKind
from rehuco_agent.settings.reference_images_settings import shared_reference_images_settings
from rehuco_core import (
    DEFAULT_ANALYSIS_STEPS,
    REDACT_STEP,
    AnalysisStep,
    BlurClass,
    ModelIdentity,
    StepUnavailableError,
    redact_step,
)
from rehuco_vision import ModelDownloadError, OnnxDetector, ServerDetector

ADDRESS: Final = "http://localhost:8080/infer"
SERVER: Final = DetectorChoice(DetectorKind.SERVER, ADDRESS)
MODEL: Final = DetectorChoice(DetectorKind.MODEL, "nudenet_320n")


@fixture(autouse=True)
def fixture_restore_the_step() -> Iterator[None]:
    """Leave the process-wide redaction step with nothing to run, as it was."""
    yield
    DEFAULT_ANALYSIS_STEPS.register(redact_step(None))


def step() -> AnalysisStep:
    """The redaction step there is now."""
    return DEFAULT_ANALYSIS_STEPS.for_scan(redaction=True).steps[-1]


# region Which detector


def test_each_kind_of_choice_names_its_detector(tmp_path: Path) -> None:
    """A model by its key, a file by its hash, a server by its address, and nothing for none.

    **Test steps:**

    * make the detector of each kind of choice
    * verify what it is and which model the stamps will name
    """
    path = tmp_path / "mine.onnx"
    small = downloadable_models()[0]

    model, file, server = map(detector_of, (MODEL, DetectorChoice(DetectorKind.FILE, str(path), "aa"), SERVER))

    assert isinstance(model, OnnxDetector) and isinstance(file, OnnxDetector) and isinstance(server, ServerDetector)
    assert model.blur_region_model == ModelIdentity(small.name, small.sha256)
    assert file.blur_region_model == ModelIdentity("mine.onnx", "aa")
    assert server.blur_region_model == ModelIdentity(ADDRESS)
    assert detector_of(DetectorChoice()) is None


@mark.parametrize(
    ("choice", "reason"),
    [
        param(
            DetectorChoice(DetectorKind.MODEL, "nudenet_9000"), "knows no model called nudenet_9000", id="unknown model"
        ),
        param(DetectorChoice(DetectorKind.FILE, "mine.onnx"), "has not been read yet", id="file with no hash"),
        param(DetectorChoice(DetectorKind.SERVER, "http://example.com"), "never to example.com", id="server elsewhere"),
    ],
)
def test_a_choice_that_names_none_says_why(choice: DetectorChoice, reason: str) -> None:
    """Nothing is loaded or asked to find that out.

    **Test steps:**

    * ask what is wrong with a choice
    * verify the reason
    """
    assert reason in problem_with(choice)


def test_without_the_package_there_is_nothing_to_choose(mocker: MockerFixture) -> None:
    """The package is optional: every choice but none says it is missing.

    **Test steps:**

    * take the package away
    * verify no model is offered, none still works, and anything else says what is missing
    * verify a download says so too
    """
    small = downloadable_models()[0]
    mocker.patch.object(redaction_detector, "vision", None)

    assert not redaction_detector.has_vision()
    assert not downloadable_models()
    assert not problem_with(DetectorChoice())
    for choice in (MODEL, SERVER, DetectorChoice(DetectorKind.FILE, "mine.onnx", "aa")):
        assert problem_with(choice) == redaction_detector.NO_PACKAGE_TEXT
    with raises(ValueError, match="not installed"):
        hash_of(Path("mine.onnx"))
    with raises(ValueError, match="not installed"):
        download(small, print)


def test_the_module_loads_where_the_package_is_not_installed(mocker: MockerFixture) -> None:
    """The import of the package may fail: the module then has none, and says so.

    **Test steps:**

    * have the package's import fail, and run the module's code as a module of its own
    * verify it has no package
    """
    mocker.patch.dict(sys.modules, {"rehuco_vision": None})
    spec = find_spec(redaction_detector.__name__)
    assert spec is not None and spec.loader is not None
    without = module_from_spec(spec)

    spec.loader.exec_module(without)

    assert not without.has_vision()
    assert redaction_detector.has_vision()


# endregion

# region Trying one


def test_a_model_that_was_tried_says_what_it_finds(mocker: MockerFixture) -> None:
    """The classes it lacks matter as much as those it has, so they are listed; one not downloaded says that alone.

    **Test steps:**

    * try a model that is not downloaded, and verify the reason
    * have it be there, and verify the sentence
    """
    mocker.patch.object(OnnxDetector, "finds", return_value=frozenset({BlurClass.MALE_GENITALS}))
    with raises(ValueError, match="NudeNet 320n is not downloaded"):
        try_detector(MODEL)

    mocker.patch("rehuco_vision.ModelDescriptor.is_downloaded", return_value=True)
    assert try_detector(MODEL) == "Finds male genitals."


def test_what_is_found_is_said_class_by_class() -> None:
    """In the order of the settings page, whatever order the model has them in.

    **Test steps:**

    * describe a model with two of the three classes
    * verify the sentence
    """
    finds = frozenset({BlurClass.FEMALE_NIPPLES, BlurClass.FEMALE_GENITALS})

    assert finds_text(finds) == "Finds female genitals, female nipples."


def test_a_server_is_tried_with_a_blank_image(mocker: MockerFixture) -> None:
    """Whether it answers is all there is to know of a server.

    **Test steps:**

    * try a server that answers, one that does not, and no detector
    * verify what is said of each
    """
    ask = mocker.patch.object(ServerDetector, "blur_regions", return_value=())
    assert try_detector(SERVER) == "The server answers."
    ask.assert_called_once()

    ask.side_effect = StepUnavailableError("the server is off")
    with raises(ValueError, match=r"^The server is off\.$"):
        try_detector(SERVER)

    assert "nothing is found" in try_detector(DetectorChoice())


def test_a_download_goes_into_the_cache_folder(mocker: MockerFixture) -> None:
    """The models can all be downloaded again, so they are kept with what can be rebuilt; a failure names the model.

    **Test steps:**

    * download a model, and verify where to
    * have it fail, and verify the reason
    """
    fetch = mocker.patch("rehuco_vision.download_model")
    small = downloadable_models()[0]
    download(small, print)
    fetch.assert_called_once_with(small, models_folder(), print)

    fetch.side_effect = ModelDownloadError("no network")
    with raises(ValueError, match="NudeNet 320n was not downloaded: no network"):
        download(small, print)


def test_a_file_that_cannot_be_read_has_no_hash(tmp_path: Path) -> None:
    """The reason names the file.

    **Test steps:**

    * hash a file that is not there
    * verify the reason
    """
    with raises(ValueError, match="gone.onnx cannot be read"):
        hash_of(tmp_path / "gone.onnx")


# endregion

# region The step


def test_the_step_follows_the_setting(caplog: LogCaptureFixture) -> None:
    """The detector saved is in place as the app starts, and a change replaces it; one that cannot be used leaves the
    step with nothing to run, and the log says why.

    **Test steps:**

    * follow the setting with a server chosen, and verify the step runs it
    * choose a model, one that is unknown, and none, and verify the step after each
    """
    analysis = shared_reference_images_settings().analysis
    analysis.detector = SERVER.text

    follow_detector_setting()
    assert (step().name, step().version, step().model) == (REDACT_STEP, 1, ModelIdentity(ADDRESS))

    analysis.detector = MODEL.text
    assert step().model == ModelIdentity(downloadable_models()[0].name, downloadable_models()[0].sha256)

    analysis.detector = "model:nudenet_9000"
    assert step() == AnalysisStep(REDACT_STEP)
    assert "knows no model called nudenet_9000" in caplog.text

    analysis.detector = SERVER.text
    analysis.detector = ""
    assert step() == AnalysisStep(REDACT_STEP)


# endregion
