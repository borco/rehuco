"""The names detectors give the regions, and which of the three blur classes each one is
([[reference-images#model-contracts]], #324).

A name that is not here is not a region to blur, a face or a belly say, and its boxes are dropped.
"""

from collections.abc import Mapping
from typing import Final, NamedTuple

from rehuco_core import BlurClass


class RegionClass(NamedTuple):
    """What a detector's class is here.

    :param blur_class: which of the three.
    :param exposed: whether it is bare, or covered.
    """

    blur_class: BlurClass
    exposed: bool


MALE_GENITALS: Final = RegionClass(BlurClass.MALE_GENITALS, True)
FEMALE_GENITALS: Final = RegionClass(BlurClass.FEMALE_GENITALS, True)
FEMALE_NIPPLES: Final = RegionClass(BlurClass.FEMALE_NIPPLES, True)

REGION_CLASSES: Final[Mapping[str, RegionClass]] = {
    # NudeNet's. It has no covered male class, and a breast stands for its nipple
    "male_genitalia_exposed": MALE_GENITALS,
    "female_genitalia_exposed": FEMALE_GENITALS,
    "female_genitalia_covered": FEMALE_GENITALS._replace(exposed=False),
    "female_breast_exposed": FEMALE_NIPPLES,
    "female_breast_covered": FEMALE_NIPPLES._replace(exposed=False),
    # the plain names other detectors use
    "male_genitals": MALE_GENITALS,
    "male_genitalia": MALE_GENITALS,
    "male_genitalia_covered": MALE_GENITALS._replace(exposed=False),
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


def region_class_of(name: str) -> RegionClass | None:
    """Which class a detector means by a name.

    :param name: the name, in any case, its words apart by underscores, hyphens or spaces.
    :returns: the class, or ``None`` when it is none to blur.
    """
    return REGION_CLASSES.get("_".join(name.lower().replace("-", " ").replace("_", " ").split()))
