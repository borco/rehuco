"""Tests for what a detector's class names mean here (#324)."""

from pytest import mark, param
from rehuco_core import BlurClass
from rehuco_vision import RegionClass, region_class_of


@mark.parametrize(
    ("name", "expected"),
    [
        param("MALE_GENITALIA_EXPOSED", RegionClass(BlurClass.MALE_GENITALS, True), id="NudeNet, male"),
        param("FEMALE_GENITALIA_COVERED", RegionClass(BlurClass.FEMALE_GENITALS, False), id="NudeNet, covered"),
        param("FEMALE_BREAST_EXPOSED", RegionClass(BlurClass.FEMALE_NIPPLES, True), id="NudeNet, a breast"),
        param("penis", RegionClass(BlurClass.MALE_GENITALS, True), id="a plain name"),
        param(" Female-Nipple ", RegionClass(BlurClass.FEMALE_NIPPLES, True), id="spelled another way"),
        param("FACE_FEMALE", None, id="not one to blur"),
        param("MALE_BREAST_EXPOSED", None, id="a male breast"),
        param("", None, id="empty"),
    ],
)
def test_a_name_is_one_of_the_three_classes_or_none(name: str, expected: RegionClass | None) -> None:
    """The names detectors use are mapped onto the three classes, bare or covered; any other is none of them.

    **Test steps:**

    * ask for a name's class
    * verify it
    """
    assert region_class_of(name) == expected
