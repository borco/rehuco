"""The regions of an image that can be blurred, as a detector finds them ([[reference-images#modes]], #324)."""

from dataclasses import dataclass
from enum import StrEnum


class BlurClass(StrEnum):
    """What a region shows. The values are the sidecar's: never casually renamed, and a new one comes with a new version
    of its schema, so an older build refuses the file rather than meeting a class it does not know."""

    MALE_GENITALS = "male_genitals"
    FEMALE_GENITALS = "female_genitals"
    FEMALE_NIPPLES = "female_nipples"


@dataclass(frozen=True, slots=True)
class BlurBox:
    """One region found: one box, one class, one probability. Boxes are never merged, and never dropped for a low
    probability: what is blurred is decided as the image is drawn.

    The edges are fractions of the image's width and height, upright as the app shows it, so one box fits the working
    image and the original alike.

    :param blur_class: what it shows.
    :param exposed: whether that is bare; a covered region is kept for filtering, and never blurred.
    :param probability: how sure the detector is, 0 to 1.
    :param left: its left edge.
    :param top: its top edge.
    :param right: its right edge.
    :param bottom: its bottom edge.
    """

    blur_class: BlurClass
    exposed: bool
    probability: float
    left: float
    top: float
    right: float
    bottom: float
