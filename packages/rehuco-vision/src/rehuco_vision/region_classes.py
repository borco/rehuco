"""The names detectors give the regions, and which of the three blur classes each one is
([[reference-images#model-contracts]], #324).

A name that is not here is not a region to blur, and its boxes are dropped: a face or a belly say, and **a part that is
covered**, a detector's ``female_breast_covered``. Only what is bare is a region.
"""

from collections.abc import Mapping
from typing import Final

from rehuco_core import BlurClass

MALE_GENITALS: Final = BlurClass.MALE_GENITALS
FEMALE_GENITALS: Final = BlurClass.FEMALE_GENITALS
FEMALE_NIPPLES: Final = BlurClass.FEMALE_NIPPLES

REGION_CLASSES: Final[Mapping[str, BlurClass]] = {
    # NudeNet's, where a breast stands for its nipple
    "male_genitalia_exposed": MALE_GENITALS,
    "female_genitalia_exposed": FEMALE_GENITALS,
    "female_breast_exposed": FEMALE_NIPPLES,
    # the plain names other detectors use
    "male_genitals": MALE_GENITALS,
    "male_genitalia": MALE_GENITALS,
    "penis": MALE_GENITALS,
    "female_genitals": FEMALE_GENITALS,
    "female_genitalia": FEMALE_GENITALS,
    "vagina": FEMALE_GENITALS,
    "vulva": FEMALE_GENITALS,
    "pussy": FEMALE_GENITALS,
    "female_nipples": FEMALE_NIPPLES,
    "female_nipple": FEMALE_NIPPLES,
    "nipple_f": FEMALE_NIPPLES,
    "nipples": FEMALE_NIPPLES,
    "nipple": FEMALE_NIPPLES,
}
"""The classes by their names, in lower case with underscores."""


def region_class_of(name: str) -> BlurClass | None:
    """Which class a detector means by a name.

    :param name: the name, in any case, its words apart by underscores, hyphens or spaces.
    :returns: the class, or ``None`` when it is none to blur.
    """
    return REGION_CLASSES.get("_".join(name.lower().replace("-", " ").replace("_", " ").split()))
