"""Tests for loading the ONNX detector (#324): when, how often, and only the file that was chosen.

The files are real ones under ``tmp_path``; the model read from them is a stand-in.
"""

import hashlib
import subprocess
import sys
from pathlib import Path
from typing import Final
from unittest.mock import MagicMock

from PIL import Image
from pytest import fixture, raises
from pytest_mock import MockerFixture
from rehuco_core import BlurBox, BlurClass, ModelIdentity, StepUnavailableError
from rehuco_vision import OnnxDetector, file_sha256
from rehuco_vision.onnx_detector import LoadedModels

CONTENTS: Final = b"a model"
SHA256: Final = hashlib.sha256(CONTENTS).hexdigest()
OTHER_CONTENTS: Final = b"a larger model"
OTHER_SHA256: Final = hashlib.sha256(OTHER_CONTENTS).hexdigest()
IMAGE: Final = Image.new("RGB", (10, 10))
BOX: Final = BlurBox(BlurClass.MALE_GENITALS, True, 0.9, 0, 0, 1, 1)


@fixture(autouse=True)
def fixture_nothing_loaded(mocker: MockerFixture) -> None:
    """Begin with no model kept loaded, and nothing known of any file.

    :param mocker: pytest-mock fixture.
    """
    mocker.patch("rehuco_vision.onnx_detector.LOADED_MODELS", LoadedModels())


@fixture(name="other_path")
def fixture_other_path(tmp_path: Path) -> Path:
    """Another model's file.

    :param tmp_path: the test's folder.
    :returns: it.
    """
    path = tmp_path / "larger.onnx"
    path.write_bytes(OTHER_CONTENTS)
    return path


@fixture(name="model")
def fixture_model(mocker: MockerFixture) -> MagicMock:
    """Stand in for the class that loads a file; what it makes finds one box.

    :param mocker: pytest-mock fixture.
    :returns: it.
    """
    model = mocker.patch("rehuco_vision.onnx_model.OnnxModel")
    model.return_value.blur_regions.return_value = (BOX,)
    return model


@fixture(name="path")
def fixture_path(tmp_path: Path) -> Path:
    """The model's file.

    :param tmp_path: the test's folder.
    :returns: it.
    """
    path = tmp_path / "detector.onnx"
    path.write_bytes(CONTENTS)
    return path


def test_a_model_is_loaded_with_the_first_image(model: MagicMock, path: Path) -> None:
    """Its identity needs no loading, and one load serves every image.

    **Test steps:**

    * make a detector, and verify it is named and nothing was loaded
    * look at two images, and verify the boxes and the one load
    """
    detector = OnnxDetector(path, SHA256, "mine")
    assert detector.blur_region_model == ModelIdentity("mine", SHA256)
    model.assert_not_called()

    assert [detector.blur_regions(IMAGE) for _ in range(2)] == [(BOX,), (BOX,)]
    model.assert_called_once_with(CONTENTS)
    assert detector.finds() is model.return_value.finds


def test_choosing_another_model_loads_and_unloads_nothing(model: MagicMock, path: Path, other_path: Path) -> None:
    """One model is kept loaded; another detector is only a name until an image needs its model.

    **Test steps:**

    * look at an image with one model, make a detector of another, and verify nothing more was loaded
    * make a detector of the first file again, look at an image, and verify its model was still there
    * look at an image with the other, and verify it was loaded then; go back to the first, and verify that one was
      loaded again, only one being kept
    """
    OnnxDetector(path, SHA256, "small").blur_regions(IMAGE)
    other = OnnxDetector(other_path, OTHER_SHA256, "large")
    assert model.call_count == 1

    OnnxDetector(path, SHA256, "small").blur_regions(IMAGE)
    assert model.call_count == 1

    other.blur_regions(IMAGE)
    other.blur_regions(IMAGE)
    assert model.call_count == 2
    model.assert_called_with(OTHER_CONTENTS)
    OnnxDetector(path, SHA256, "small").blur_regions(IMAGE)
    assert model.call_count == 3


def test_asking_what_a_model_finds_keeps_the_one_in_use(model: MagicMock, path: Path, other_path: Path) -> None:
    """The settings ask what each choice finds, again and again, while images are looked at with another.

    **Test steps:**

    * look at an image with one model, ask twice what another finds, and verify that one was loaded once
    * look at an image with the first again, and verify it was not loaded again
    * ask what a model finds while none is kept, look at an image with it, and verify the one load served both
    """
    OnnxDetector(path, SHA256, "small").blur_regions(IMAGE)
    for _ in range(2):
        assert OnnxDetector(other_path, OTHER_SHA256, "large").finds() is model.return_value.finds
    assert model.call_count == 2

    OnnxDetector(path, SHA256, "small").blur_regions(IMAGE)
    assert model.call_count == 2

    models = LoadedModels()
    assert models.finds(other_path, OTHER_SHA256) is model.return_value.finds
    models.model(other_path, OTHER_SHA256)
    assert model.call_count == 3


def test_a_model_is_asked_for_before_any_image(model: MagicMock, path: Path) -> None:
    """Whether the model can be used is known without an image, so none is decoded for a file that is gone.

    **Test steps:**

    * remove the file, and verify the check refuses and names it
    * put it back, and verify the check loads the model, which then looks at an image
    """
    detector = OnnxDetector(path, SHA256, "mine")
    path.unlink()
    with raises(StepUnavailableError, match="detector.onnx cannot be read"):
        detector.check_blur_regions()

    path.write_bytes(CONTENTS)
    detector.check_blur_regions()
    detector.check_blur_regions()
    assert detector.blur_regions(IMAGE) == (BOX,)
    model.assert_called_once_with(CONTENTS)


def test_a_file_changed_since_it_was_chosen_is_refused(model: MagicMock, path: Path, mocker: MockerFixture) -> None:
    """The stamps say which file looked, so another one under its name does not get to.

    **Test steps:**

    * change the file, look at two images, and verify both are refused and the file was read once
    * put the chosen file back, and verify it is used
    """
    detector = OnnxDetector(path, SHA256, "mine")
    path.write_bytes(b"another model")
    read = mocker.spy(Path, "read_bytes")

    for _ in range(2):
        with raises(StepUnavailableError, match="has changed since"):
            detector.blur_regions(IMAGE)
    assert read.call_count == 1
    model.assert_not_called()

    path.write_bytes(CONTENTS)
    assert detector.blur_regions(IMAGE) == (BOX,)


def test_a_missing_file_is_looked_for_again(model: MagicMock, path: Path) -> None:
    """A file on a drive that is away for a moment is used once it is back.

    **Test steps:**

    * remove the file, and verify the refusal names it
    * put it back, and verify the detector works
    """
    detector = OnnxDetector(path, SHA256, "mine")
    path.unlink()
    with raises(StepUnavailableError, match="detector.onnx cannot be read"):
        detector.blur_regions(IMAGE)

    path.write_bytes(CONTENTS)
    assert detector.blur_regions(IMAGE) == (BOX,)
    model.assert_called_once()


def test_a_file_that_is_there_and_cannot_be_read_is_tried_again(
    model: MagicMock, path: Path, mocker: MockerFixture
) -> None:
    """A share that goes away between finding the file and reading it is not held against the file.

    **Test steps:**

    * have the read fail, and verify the refusal names the file
    * have it work, and verify the detector does
    """
    read = mocker.patch.object(Path, "read_bytes", side_effect=PermissionError(13, "Permission denied"))
    detector = OnnxDetector(path, SHA256, "mine")
    with raises(StepUnavailableError, match="detector.onnx cannot be read: Permission denied"):
        detector.blur_regions(IMAGE)

    read.side_effect = None
    read.return_value = CONTENTS
    assert detector.blur_regions(IMAGE) == (BOX,)
    model.assert_called_once()


def test_a_file_that_is_no_detector_is_named(model: MagicMock, path: Path) -> None:
    """The reason says which file it is about.

    **Test steps:**

    * have the model refuse the file
    * verify the reason names both
    """
    model.side_effect = StepUnavailableError("it is no detector")

    with raises(StepUnavailableError, match="detector.onnx cannot be used: it is no detector"):
        OnnxDetector(path, SHA256, "mine").finds()


def test_a_computer_onnx_runtime_does_not_load_on_is_said_so(path: Path, mocker: MockerFixture) -> None:
    """An older system than its libraries need is a detector that cannot be used, not a failure of the image.

    **Test steps:**

    * have the import of the module that needs ONNX Runtime fail
    * verify the reason
    """
    mocker.patch.dict(sys.modules, {"rehuco_vision.onnx_model": None})

    with raises(StepUnavailableError, match="ONNX Runtime cannot be loaded on this computer"):
        OnnxDetector(path, SHA256, "mine").finds()


def test_a_files_hash_is_the_one_it_is_checked_against(path: Path) -> None:
    """What is kept as a file is chosen is what loading compares.

    **Test steps:**

    * hash the file
    * verify the hash
    """
    assert file_sha256(path) == SHA256


def test_importing_the_package_loads_no_runtime() -> None:
    """The app imports the package as it starts, and most of the time there is no image to look at yet.

    **Test steps:**

    * import the package in a process of its own
    * verify neither ONNX Runtime nor NumPy came with it
    """
    program = "import sys, rehuco_vision; print([name for name in ('onnxruntime', 'numpy') if name in sys.modules])"

    ran = subprocess.run([sys.executable, "-c", program], capture_output=True, text=True, check=True, timeout=60)

    assert ran.stdout.strip() == "[]"
