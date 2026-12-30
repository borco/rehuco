"""A detector in an ONNX file, run by ONNX Runtime ([[reference-images#model-contracts]], #324).

Only what the file says of itself is relied on. It is a YOLOv8-like export: one square RGB image in, and out of it one
column for each place a region could be, the box's center and size over one score for each class. The classes' names and
the image's size are in the metadata that export writes.

This module loads ONNX Runtime and NumPy, so it is imported once there is an image to look at.
"""

import ast
from typing import Any, Final

import numpy as np
import onnxruntime
from PIL import Image
from rehuco_core import BlurBox, StepUnavailableError

from .region_classes import RegionClass, region_class_of

MINIMUM_PROBABILITY: Final = 0.1
"""The least sure box kept. Low, since how sure one has to be for a region to be blurred is chosen as the image is
drawn, and a box that was not kept cannot be chosen."""

SAME_REGION_OVERLAP: Final = 0.5
"""How much of two boxes of one class is common, as a part of what both cover, for the less sure one to be the same
region found again."""

PADDING_COLOR: Final = (114, 114, 114)
"""What fills the square beside an image that is not one: the gray such models are trained with."""

INPUT_RANK: Final = 4
"""A batch, the color channels, the height and the width."""

OUTPUT_RANK: Final = 3
"""A batch, the box with the scores, and the places."""

BOX_ROWS: Final = 4
"""The rows of the answer before the scores: a box's center across and down, its width and its height."""

# it would send usage statistics of the process on Windows
onnxruntime.disable_telemetry_events()


class OnnxModel:
    """The model, loaded. Any number of threads may use it at once.

    :param contents: the file's bytes.
    :raises StepUnavailableError: it is no such model, or knows none of the classes that can be blurred.
    """

    def __init__(self, contents: bytes) -> None:
        options = onnxruntime.SessionOptions()
        # the threads would go on spinning after each image, for one that comes seconds later
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        try:
            self.__session: Final = onnxruntime.InferenceSession(contents, options, providers=["CPUExecutionProvider"])
        # its exceptions have no base of their own
        except Exception as error:
            raise StepUnavailableError(f"it cannot be loaded as an ONNX model: {error}") from error
        metadata = self.__session.get_modelmeta().custom_metadata_map
        names = self.__class_names(metadata)
        self.__classes: Final = len(names)
        self.__check_shapes(self.__classes)
        self.__input_name: Final[str] = self.__session.get_inputs()[0].name
        self.__side: Final = self.__input_side(metadata)
        self.__rows: Final[dict[RegionClass, list[int]]] = {}
        for index, name in names.items():
            if (region := region_class_of(name)) is not None:
                self.__rows.setdefault(region, []).append(BOX_ROWS + index)
        if not self.__rows:
            raise StepUnavailableError(f"it finds nothing that can be blurred, only {', '.join(names.values())}")

    @property
    def finds(self) -> frozenset[RegionClass]:
        """The classes it knows."""
        return frozenset(self.__rows)

    def blur_regions(self, pixels: Image.Image) -> tuple[BlurBox, ...]:
        """Find an image's regions.

        :param pixels: the image.
        :returns: the regions, the surest of each class first.
        :raises StepUnavailableError: it is no such model after all, its shapes being left open in the file.
        """
        scale = self.__side / max(pixels.size)
        width, height = (max(1, round(edge * scale)) for edge in pixels.size)
        place = ((self.__side - width) // 2, (self.__side - height) // 2)
        square = Image.new("RGB", (self.__side, self.__side), PADDING_COLOR)
        square.paste(pixels.convert("RGB").resize((width, height), Image.Resampling.BILINEAR), place)
        values = np.asarray(square, np.float32).transpose(2, 0, 1)[None] / 255
        answer = np.asarray(self.__session.run(None, {self.__input_name: values})[0])[0]
        if len(answer) != BOX_ROWS + self.__classes:
            raise StepUnavailableError("it answers with something else than boxes and their scores")
        # from the square's pixels to parts of the image
        centers, sizes = answer[:2].T, answer[2:BOX_ROWS].T
        edges = np.hstack([centers - sizes / 2, centers + sizes / 2])
        return self.__regions(((edges - place * 2) / ((width, height) * 2)).clip(0, 1), answer)

    def __regions(self, edges: np.ndarray, answer: np.ndarray) -> tuple[BlurBox, ...]:
        """The regions in the model's answer.

        :param edges: the edges of each box, a row each, as parts of the image.
        :param answer: the answer.
        :returns: the regions, the surest of each class first.
        """
        has_area = (edges[:, 2] > edges[:, 0]) & (edges[:, 3] > edges[:, 1])
        found: list[BlurBox] = []
        for region, rows in self.__rows.items():
            scores = answer[rows].max(axis=0)
            kept = has_area & (scores >= MINIMUM_PROBABILITY)
            for box, score in distinct_boxes(edges[kept], scores[kept]):
                found.append(BlurBox(*region, min(score, 1.0), *box))
        return tuple(found)

    @staticmethod
    def __class_names(metadata: dict[str, str]) -> dict[int, str]:
        """The classes' names, as the export writes them: a Python dictionary in text.

        :param metadata: the model's metadata.
        :returns: the names by the classes' numbers.
        :raises StepUnavailableError: they are not there.
        """
        try:
            names = ast.literal_eval(metadata["names"])
            by_number = {int(number): str(name) for number, name in names.items()}
        except KeyError, ValueError, SyntaxError, TypeError, AttributeError, MemoryError, RecursionError:
            by_number = {}
        if not by_number or sorted(by_number) != list(range(len(by_number))):
            raise StepUnavailableError("it does not say what its classes are")
        return by_number

    def __check_shapes(self, classes: int) -> None:
        """Refuse a model that takes or answers something else.

        :param classes: how many classes it has.
        :raises StepUnavailableError: it does.
        """
        inputs, outputs = self.__session.get_inputs(), self.__session.get_outputs()
        fits = (
            len(inputs) == 1
            and inputs[0].type == "tensor(float)"
            and len(inputs[0].shape) == INPUT_RANK
            and self.__may_be(inputs[0].shape[0], 1)
            and self.__may_be(inputs[0].shape[1], 3)
            and outputs[0].type == "tensor(float)"
            and len(outputs[0].shape) == OUTPUT_RANK
            and self.__may_be(outputs[0].shape[1], BOX_ROWS + classes)
        )
        if not fits:
            raise StepUnavailableError("it is not a detector of the YOLOv8 kind")

    @staticmethod
    def __may_be(size: Any, wanted: int) -> bool:
        """Whether a tensor's dimension can be a size: one that is not fixed has a name, or nothing.

        :param size: the dimension, as the model declares it.
        :param wanted: the size.
        :returns: whether it can.
        """
        return not isinstance(size, int) or size == wanted

    def __input_side(self, metadata: dict[str, str]) -> int:
        """The side of the square image the model takes: the one its input is fixed to, or the one it was trained at.

        :param metadata: the model's metadata.
        :returns: the side, in pixels.
        :raises StepUnavailableError: it does not say, or takes no square.
        """
        sides: Any = self.__session.get_inputs()[0].shape[2:]
        if not all(isinstance(side, int) for side in sides):
            try:
                sides = ast.literal_eval(metadata["imgsz"])
            except KeyError, ValueError, SyntaxError:
                sides = None
        match sides:
            case [int() as height, int() as width] if height == width and height > 0:
                return height
        raise StepUnavailableError("it does not say which size of square image it takes")


def distinct_boxes(edges: np.ndarray, scores: np.ndarray) -> list[tuple[list[float], float]]:
    """The regions found, once each: a model answers with several boxes for one, and the surest stands for it.

    :param edges: the boxes of one class, a row each: left, top, right, bottom.
    :param scores: how sure each one is.
    :returns: the boxes left, each with its score, the surest first.
    """
    areas = (edges[:, 2] - edges[:, 0]) * (edges[:, 3] - edges[:, 1])
    waiting = scores.argsort(kind="stable")[::-1]
    distinct: list[tuple[list[float], float]] = []
    while waiting.size:
        first, others = waiting[0], waiting[1:]
        distinct.append((edges[first].tolist(), float(scores[first])))
        common = np.minimum(edges[first, 2:], edges[others, 2:]) - np.maximum(edges[first, :2], edges[others, :2])
        shared = common.clip(0).prod(axis=1)
        waiting = others[shared < SAME_REGION_OVERLAP * (areas[first] + areas[others] - shared)]
    return distinct
