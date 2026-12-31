"""Tests for what a detector's class names mean here (#324)."""

from pytest import mark, param
from rehuco_core import BlurClass
from rehuco_vision import region_class_of


@mark.parametrize(
    ("name", "expected"),
    [
        param("MALE_GENITALIA_EXPOSED", BlurClass.MALE_GENITALS, id="NudeNet, male"),
        param("FEMALE_GENITALIA_COVERED", None, id="NudeNet, covered"),
        param("FEMALE_BREAST_EXPOSED", BlurClass.FEMALE_NIPPLES, id="NudeNet, a breast"),
        param("penis", BlurClass.MALE_GENITALS, id="a plain name"),
        param(" Female-Nipple ", BlurClass.FEMALE_NIPPLES, id="spelled another way"),
        param("FACE_FEMALE", None, id="not one to blur"),
        param("MALE_BREAST_EXPOSED", None, id="a male breast"),
        param("", None, id="empty"),
    ],
)
def test_a_name_is_one_of_the_three_classes_or_none(name: str, expected: BlurClass | None) -> None:
    """The names detectors use are mapped onto the three classes; a covered part, and any other, is none of them.

    **Test steps:**

    * ask for a name's class
    * verify it
    """
    assert region_class_of(name) == expected
