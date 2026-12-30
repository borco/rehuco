"""Tests for reading an ONNX detector's answers (#324): which files are refused, and where the boxes end up.

ONNX Runtime's session is a stand-in with a synthetic answer: no model comes with the package.
"""

from collections.abc import Callable
from types import SimpleNamespace
from typing import Final
from unittest.mock import MagicMock

import numpy as np
from PIL import Image
from pytest import approx, fixture, mark, param, raises
from pytest_mock import MockerFixture
from rehuco_core import BlurClass, StepUnavailableError
from rehuco_vision import RegionClass
from rehuco_vision.onnx_model import PADDING_COLOR, OnnxModel

SIDE: Final = 100
"""The side of the model's square image."""

NAMES: Final = {0: "FACE_FEMALE", 1: "FEMALE_BREAST_EXPOSED", 2: "MALE_GENITALIA_EXPOSED", 3: "penis"}
"""The model's classes: one not to blur, and two that are the same."""

NIPPLES: Final = RegionClass(BlurClass.FEMALE_NIPPLES, True)
MALE: Final = RegionClass(BlurClass.MALE_GENITALS, True)

type Shape = list[int | str | None]
type Answer = list[tuple[float, ...]]
"""One place a row: the box's center across and down, its width and height, and a score for each class."""

type ModelMaker = Callable[..., OnnxModel]


@fixture(name="session")
def fixture_session(mocker: MockerFixture) -> MagicMock:
    """The stand-in session every model gets.

    :param mocker: pytest-mock fixture.
    :returns: it.
    """
    session = MagicMock()
    mocker.patch("rehuco_vision.onnx_model.onnxruntime.InferenceSession", return_value=session)
    return session


@fixture(name="make")
def fixture_make(session: MagicMock) -> ModelMaker:
    """Makes a model of what its file would say of itself.

    :param session: the session.
    :returns: the maker.
    """

    def make(
        answer: Answer | None = None,
        *,
        taken: Shape | None = None,
        answered: Shape | None = None,
        kind: str = "tensor(float)",
        metadata: dict[str, str] | None = None,
    ) -> OnnxModel:
        rows = [(0.0,) * 8] if answer is None else answer
        shape = [1, 3, SIDE, SIDE] if taken is None else taken
        session.get_inputs.return_value = [SimpleNamespace(name="images", shape=shape, type=kind)]
        session.get_outputs.return_value = [
            SimpleNamespace(shape=["batch", 8, "places"] if answered is None else answered, type="tensor(float)")
        ]
        session.get_modelmeta.return_value.custom_metadata_map = {"names": str(NAMES)} if metadata is None else metadata
        session.run.return_value = [np.array(rows, np.float32).T[None]]
        return OnnxModel(b"a model")

    return make


# region What is refused


@mark.parametrize(
    ("given", "reason"),
    [
        param({"metadata": {}}, "does not say what its classes are", id="no names"),
        param({"metadata": {"names": "print('hello')"}}, "does not say what its classes are", id="names that are code"),
        param({"metadata": {"names": "{0: 'a', 2: 'b'}"}}, "does not say what its classes are", id="a number left out"),
        param({"answered": [1, 9, 2100]}, "not a detector of the YOLOv8 kind", id="more rows than classes"),
        param({"answered": [1, 300, 6]}, "not a detector of the YOLOv8 kind", id="boxes already picked"),
        param({"answered": [1, 4]}, "not a detector of the YOLOv8 kind", id="a classifier"),
        param({"kind": "tensor(float16)"}, "not a detector of the YOLOv8 kind", id="half precision"),
        param({"taken": [1, 1, SIDE, SIDE]}, "not a detector of the YOLOv8 kind", id="gray images"),
        param({"taken": [1, 3, 100, 200]}, "which size of square image", id="not a square"),
        param({"taken": [1, 3, "height", "width"]}, "which size of square image", id="no size"),
    ],
)
def test_a_model_of_another_kind_is_refused(make: ModelMaker, given: dict[str, object], reason: str) -> None:
    """A file whose answers would be misread is refused with its reason.

    **Test steps:**

    * load a model that says something else of itself
    * verify it is refused, and why
    """
    with raises(StepUnavailableError, match=reason):
        make(**given)


def test_a_model_with_none_of_the_classes_is_refused(make: ModelMaker) -> None:
    """A detector of faces would find nothing in every image, and look as if it worked.

    **Test steps:**

    * load a model with other classes only
    * verify it is refused, its classes named
    """
    with raises(StepUnavailableError, match="nothing that can be blurred, only FACE_MALE, BELLY"):
        make(metadata={"names": "{0: 'FACE_MALE', 1: 'BELLY'}"}, answered=[1, 6, 10])


def test_a_file_that_is_no_model_is_refused(mocker: MockerFixture) -> None:
    """Whatever ONNX Runtime raises is a model that cannot be used.

    **Test steps:**

    * load bytes that are no model, with the real ONNX Runtime
    * verify the refusal
    """
    assert mocker
    with raises(StepUnavailableError, match="cannot be loaded as an ONNX model"):
        OnnxModel(b"no model")


def test_an_answer_of_another_shape_is_refused(make: ModelMaker) -> None:
    """A model may leave its answer's shape open, so the answer itself is looked at too.

    **Test steps:**

    * load a model with an open shape, whose answer has a row too many
    * verify looking at an image is refused
    """
    model = make([(0.0,) * 9], answered=["a", "b", "c"])

    with raises(StepUnavailableError, match="something else than boxes"):
        model.blur_regions(Image.new("RGB", (10, 10)))


# endregion

# region What is found


def test_a_model_says_which_classes_it_finds(make: ModelMaker) -> None:
    """Those to blur only, each once.

    **Test steps:**

    * load a model
    * verify its classes
    """
    assert make().finds == {NIPPLES, MALE}


@mark.parametrize(
    ("size", "center", "expected"),
    [
        param((200, 200), (50, 50), (0.4, 0.3, 0.6, 0.7), id="a square"),
        param((200, 100), (50, 50), (0.4, 0.1, 0.6, 0.9), id="landscape, gray above and below"),
        param((50, 100), (50, 50), (0.3, 0.3, 0.7, 0.7), id="portrait, gray at the sides"),
        param((200, 100), (50, 30), (0.4, 0.0, 0.6, 0.5), id="partly over the gray"),
    ],
)
def test_a_box_is_said_in_parts_of_the_image(
    make: ModelMaker, size: tuple[int, int], center: tuple[int, int], expected: tuple[float, ...]
) -> None:
    """A box in the square the model saw becomes one in the image, whatever the image's shape, cut at its edges.

    **Test steps:**

    * have a box of 20 by 40 found in the square made of an image
    * verify its edges in the image
    """
    model = make([(*center, 20, 40, 0, 0.9, 0, 0)])

    (box,) = model.blur_regions(Image.new("RGB", size))

    assert (box.blur_class, box.exposed) == NIPPLES
    assert box.probability == approx(0.9)
    assert (box.left, box.top, box.right, box.bottom) == approx(expected)


def test_the_image_is_given_centered_on_gray(make: ModelMaker, session: MagicMock) -> None:
    """The model gets the image at its own size, colors from 0 to 1, channels first, red before blue.

    **Test steps:**

    * look at a red landscape image
    * verify the middle of what the model got is red and the top is the gray
    """
    make().blur_regions(Image.new("RGB", (200, 100), (255, 0, 0)))

    given = session.run.call_args.args[1]["images"]
    assert (given.shape, given.dtype) == ((1, 3, SIDE, SIDE), np.float32)
    assert given[0, :, 50, 50].tolist() == [1, 0, 0]
    assert given[0, :, 10, 50].tolist() == approx([part / 255 for part in PADDING_COLOR])


def test_one_region_is_found_once(make: ModelMaker) -> None:
    """Of several boxes over one region the surest is kept, also when two of the model's classes are one here; a box
    apart, one of another class, and one not sure enough are judged on their own.

    **Test steps:**

    * answer with two boxes over one region under two names of one class, one apart, one of another class at the first
      region, one of a class not to blur, one that is not sure enough and one with no width
    * verify which are left, the surest of each class first
    """
    model = make(
        [
            (30, 30, 20, 20, 0, 0, 0.6, 0),
            (31, 30, 20, 20, 0, 0, 0, 0.8),
            (70, 70, 20, 20, 0, 0, 0.1, 0),
            (30, 30, 20, 20, 0, 0.5, 0, 0),
            (50, 50, 20, 20, 0.9, 0, 0, 0),
            (90, 10, 10, 10, 0, 0.09, 0, 0),
            (10, 90, 0, 10, 0, 0.9, 0, 0),
        ]
    )

    found = model.blur_regions(Image.new("RGB", (100, 100)))

    assert [(one.blur_class, round(one.probability, 2), round(one.left, 2)) for one in found] == [
        (BlurClass.FEMALE_NIPPLES, 0.5, 0.2),
        (BlurClass.MALE_GENITALS, 0.8, 0.21),
        (BlurClass.MALE_GENITALS, 0.1, 0.6),
    ]


def test_an_image_with_nothing_in_it_has_no_box(make: ModelMaker) -> None:
    """Nothing found is an answer.

    **Test steps:**

    * look at an image the model finds nothing in, taking its image's size from the metadata
    * verify there is no box
    """
    model = make(taken=["batch", 3, "height", "width"], metadata={"names": str(NAMES), "imgsz": f"[{SIDE}, {SIDE}]"})

    assert model.blur_regions(Image.new("L", (30, 7))) == ()


# endregion
