"""What is redacted in an image, by the scanner's finds or by hand ([[reference-images#region-editor]], #326).

An **outline** is a closed polygon, its points in fractions of the image's width and height, upright as the app shows
it; one may reach past the edge. Outlines are filled by the **non-zero winding** rule, so their direction says what they
are: an area runs clockwise as seen on screen, a hole in one counterclockwise. Two areas that overlap are then both
filled, where an even-odd fill would leave their overlap bare -- and a detector does find one part twice.
"""

import math
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any, Final, Self

from .blur_regions import BlurBox, BlurClass

MIN_THRESHOLD: Final = 10
MAX_THRESHOLD: Final = 100
DEFAULT_THRESHOLD: Final = 25
"""How sure the detector has to be of a region, in percent. None is kept from an ONNX model under the lowest."""

COORDINATE_DECIMALS: Final = 5
"""How exactly a point is stored: a tenth of a pixel in an image of 10000."""

SHOWN_KEY: Final = "shown"
OUTLINES_KEY: Final = "outlines"
"""The stored layer's keys."""

type Point = tuple[float, float]
type Outline = tuple[Point, ...]


class RedactionMode(StrEnum):
    """Who decides what is redacted in an image. The values are the record's: never casually renamed."""

    AUTO = "auto"
    """The app, by the scanner's finds and its settings."""

    MANUAL = "manual"
    """The user, by the layers drawn by hand."""


@dataclass(frozen=True, slots=True)
class PartRule:
    """Whether one class of region is redacted.

    :param redacted: whether it is.
    :param threshold: how sure the detector has to be, in percent. A layer drawn by hand has no confidence, so it plays
        no part there.
    """

    redacted: bool = True
    threshold: int = DEFAULT_THRESHOLD

    def redacts(self, box: BlurBox) -> bool:
        """Whether a find of this class is redacted.

        :param box: the find.
        :returns: whether it is.
        """
        return self.redacted and box.probability >= self.threshold / 100


@dataclass(frozen=True, slots=True)
class RedactionLayer:
    """What is drawn by hand for one class.

    :param shown: whether it is redacted.
    :param outlines: its areas and the holes in them.
    """

    shown: bool = False
    outlines: tuple[Outline, ...] = ()

    @classmethod
    def from_stored(cls, raw: Any) -> Self:
        """Read a layer.

        :param raw: the stored layer.
        :returns: it.
        :raises ValueError: it is malformed, or holds something this build does not know.
        """
        if not isinstance(raw, dict) or raw.keys() != {SHOWN_KEY, OUTLINES_KEY}:
            raise ValueError("not a redaction layer")
        shown, outlines = raw[SHOWN_KEY], raw[OUTLINES_KEY]
        if not isinstance(shown, bool) or not isinstance(outlines, list):
            raise ValueError("not a redaction layer")
        return cls(shown, tuple(parse_outline(outline) for outline in outlines))

    def to_stored(self) -> dict[str, Any]:
        """Shape the layer for the file.

        :returns: the stored layer.
        """
        return {SHOWN_KEY: self.shown, OUTLINES_KEY: [outline_text(outline) for outline in self.outlines]}


@dataclass(frozen=True, slots=True)
class RedactionLayers:
    """An image's three layers, one for each class.

    :param female_nipples: the layer for them.
    :param female_genitals: the layer for them.
    :param male_genitals: the layer for them.
    """

    female_nipples: RedactionLayer = field(default_factory=RedactionLayer)
    female_genitals: RedactionLayer = field(default_factory=RedactionLayer)
    male_genitals: RedactionLayer = field(default_factory=RedactionLayer)

    def layer(self, blur_class: BlurClass) -> RedactionLayer:
        """One class's layer.

        :param blur_class: the class.
        :returns: its layer.
        """
        return {
            BlurClass.FEMALE_NIPPLES: self.female_nipples,
            BlurClass.FEMALE_GENITALS: self.female_genitals,
            BlurClass.MALE_GENITALS: self.male_genitals,
        }[blur_class]

    def with_layer(self, blur_class: BlurClass, layer: RedactionLayer) -> Self:
        """The same layers but for one class.

        :param blur_class: the class.
        :param layer: its layer.
        :returns: the layers.
        """
        return replace(self, **{blur_class.value: layer})

    @classmethod
    def of_finds(cls, finds: Iterable[BlurBox]) -> Self:
        """The layers an image starts from: every find of the scanner, however unsure, as a four-point outline. A layer
        is shown when something of its class was found.

        :param finds: the finds.
        :returns: the layers.
        """
        outlines: dict[BlurClass, list[Outline]] = {}
        for box in finds:
            outlines.setdefault(box.blur_class, []).append(box_outline(box))
        return cls(**{one.value: RedactionLayer(True, tuple(found)) for one, found in outlines.items()})

    @classmethod
    def from_stored(cls, raw: Any) -> Self:
        """Read the layers; one that is absent is empty and not shown.

        :param raw: the stored layers, by class.
        :returns: them.
        :raises ValueError: they are malformed, or name a class this build does not know.
        """
        if not isinstance(raw, dict):
            raise ValueError("not a map of redaction layers")
        return cls(**{BlurClass(name).value: RedactionLayer.from_stored(layer) for name, layer in raw.items()})

    def to_stored(self) -> dict[str, Any]:
        """Shape the layers for the file.

        :returns: the stored layers, every class named.
        """
        return {one.value: self.layer(one).to_stored() for one in sorted(BlurClass)}


def box_outline(box: BlurBox) -> Outline:
    """A find's box as an outline.

    :param box: the find.
    :returns: its four corners, clockwise on screen.
    """
    return ((box.left, box.top), (box.right, box.top), (box.right, box.bottom), (box.left, box.bottom))


def outline_text(outline: Outline) -> str:
    """An outline as the record stores it: one line, ``x,y x,y x,y``. As lists, each number would take a line of its
    own.

    :param outline: the outline.
    :returns: the text.
    """
    # adding zero turns a rounded -0.0 into 0.0
    return " ".join(f"{round(x, COORDINATE_DECIMALS) + 0.0},{round(y, COORDINATE_DECIMALS) + 0.0}" for x, y in outline)


def parse_outline(text: Any) -> Outline:
    """Read an outline back: :func:`outline_text`'s inverse.

    :param text: the stored text.
    :returns: the outline.
    :raises ValueError: it is no such text, or has fewer than three points.
    """
    if not isinstance(text, str):
        raise ValueError("not an outline")
    points: list[Point] = []
    for pair in text.split():
        x, y = (float(number) for number in pair.split(","))
        if not (math.isfinite(x) and math.isfinite(y)):
            raise ValueError("an outline's point is not a number")
        points.append((x, y))
    if len(points) < 3:
        raise ValueError("an outline has three points or more")
    return tuple(points)
