"""Tests for the outlines, layers and rules an image is redacted by (#326, [[reference-images#region-editor]])."""

from typing import Any, Final

from pytest import mark, param, raises
from rehuco_core import BlurBox, BlurClass, Outline, PartRule, RedactionLayer, RedactionLayers
from rehuco_core.image_redaction import box_outline, outline_text, parse_outline

AREA: Final[Outline] = ((0.1, 0.1), (0.9, 0.1), (0.9, 0.9), (0.1, 0.9))
HOLE: Final[Outline] = ((0.4, 0.4), (0.4, 0.6), (0.6, 0.6), (0.6, 0.4))
"""Counterclockwise on screen."""

AREA_TEXT: Final = "0.1,0.1 0.9,0.1 0.9,0.9 0.1,0.9"


def signed_area(outline: Outline) -> float:
    """An outline's area, positive when it runs clockwise on screen, where y grows downward.

    :param outline: the outline.
    :returns: the area.
    """
    following = (*outline[1:], outline[0])
    return sum(x * next_y - next_x * y for (x, y), (next_x, next_y) in zip(outline, following, strict=True)) / 2


# region outlines
def test_an_outline_is_one_line_of_text() -> None:
    """An outline is stored as text and reads back as it was.

    **Test steps:**

    * spell an outline, and read it back
    * verify both
    """
    assert outline_text(AREA) == AREA_TEXT
    assert parse_outline(AREA_TEXT) == AREA


def test_a_point_is_stored_to_five_decimals() -> None:
    """Coordinates are rounded, one past the image's edge is kept, and there is no negative zero.

    **Test steps:**

    * spell an outline with a long fraction, a point outside, one just under zero and a tiny one
    * verify the text, and that it reads back
    """
    text = outline_text(((1 / 3, -0.25), (1.5, -0.0000001), (0.00001, 1)))

    assert text == "0.33333,-0.25 1.5,0.0 1e-05,1.0"
    assert parse_outline(text) == ((0.33333, -0.25), (1.5, 0.0), (0.00001, 1.0))


@mark.parametrize(
    "raw",
    [
        param([[0.1, 0.1], [0.2, 0.2], [0.3, 0.1]], id="lists"),
        param("", id="empty"),
        param("0.1,0.1 0.2,0.2", id="two points"),
        param("0.1,0.1 0.2 0.3,0.1", id="a lone number"),
        param("0.1,0.1 0.2,0.2,0.2 0.3,0.1", id="three numbers"),
        param("0.1,0.1 a,b 0.3,0.1", id="letters"),
        param("0.1,0.1 nan,0.2 0.3,0.1", id="not a number"),
        param("0.1,0.1 inf,0.2 0.3,0.1", id="infinite"),
    ],
)
def test_a_malformed_outline_is_refused(raw: Any) -> None:
    """A stored outline that is none is refused.

    **Test steps:**

    * read the value
    * verify it is refused
    """
    with raises(ValueError):
        parse_outline(raw)


def test_a_finds_outline_runs_clockwise() -> None:
    """A find is an area, so its outline runs clockwise, against a hole's.

    **Test steps:**

    * outline a find
    * verify its corners, and its direction against the hole's
    """
    outline = box_outline(BlurBox(BlurClass.MALE_GENITALS, 0.5, 0.1, 0.1, 0.9, 0.9))

    assert outline == AREA
    assert signed_area(outline) > 0 > signed_area(HOLE)


# endregion


# region rules
@mark.parametrize(
    ("rule", "redacted"),
    [
        param(PartRule(True, 50), True, id="as sure as asked"),
        param(PartRule(True, 51), False, id="not sure enough"),
        param(PartRule(False, 10), False, id="switched off"),
    ],
)
def test_a_rule_takes_a_find_by_its_switch_and_its_threshold(rule: PartRule, redacted: bool) -> None:
    """A find is redacted when its class is and the detector is as sure as asked.

    **Test steps:**

    * ask the rule about a find of probability 0.5
    * verify the answer
    """
    assert rule.redacts(BlurBox(BlurClass.MALE_GENITALS, 0.5, 0, 0, 1, 1)) is redacted


# endregion


# region layers
def test_layers_are_filled_with_every_find_and_shown_where_there_is_one() -> None:
    """Every find goes into its class's layer, the least sure one too, and only a class with a find is shown.

    **Test steps:**

    * make the layers of two finds of one class, one of them unsure
    * verify both outlines are in its layer, shown, and the other two are empty and not shown
    """
    sure = BlurBox(BlurClass.FEMALE_NIPPLES, 0.9, 0.1, 0.1, 0.2, 0.2)
    unsure = BlurBox(BlurClass.FEMALE_NIPPLES, 0.01, 0.15, 0.15, 0.3, 0.3)

    layers = RedactionLayers.of_finds([sure, unsure])

    assert layers.layer(BlurClass.FEMALE_NIPPLES) == RedactionLayer(True, (box_outline(sure), box_outline(unsure)))
    assert layers.layer(BlurClass.FEMALE_GENITALS) == RedactionLayer(False, ())
    assert layers.layer(BlurClass.MALE_GENITALS) == RedactionLayer(False, ())


@mark.parametrize("blur_class", BlurClass)
def test_one_layer_is_replaced(blur_class: BlurClass) -> None:
    """A class's layer is replaced, and no other.

    **Test steps:**

    * replace one class's layer
    * verify it is the new one, and the other two are as they were
    """
    layer = RedactionLayer(True, (AREA,))

    layers = RedactionLayers().with_layer(blur_class, layer)

    assert {one for one in BlurClass if layers.layer(one) == layer} == {blur_class}


def test_layers_read_back_with_a_hole() -> None:
    """Layers are stored by class, a hole beside its area in the order and direction it was drawn.

    **Test steps:**

    * store layers with an area and its hole in one, not shown
    * verify the stored shape, and that it reads back
    """
    layers = RedactionLayers(female_genitals=RedactionLayer(False, (AREA, HOLE)))

    stored = layers.to_stored()

    assert stored == {
        "female_genitals": {"shown": False, "outlines": [AREA_TEXT, "0.4,0.4 0.4,0.6 0.6,0.6 0.6,0.4"]},
        "female_nipples": {"shown": False, "outlines": []},
        "male_genitals": {"shown": False, "outlines": []},
    }
    assert RedactionLayers.from_stored(stored) == layers


@mark.parametrize(
    "raw",
    [
        param([], id="a list"),
        param({"elbows": {"shown": True, "outlines": []}}, id="an unknown class"),
        param({"male_genitals": [AREA_TEXT]}, id="a layer that is a list"),
        param({"male_genitals": {"outlines": []}}, id="a layer with no tick"),
        param({"male_genitals": {"shown": 1, "outlines": []}}, id="a tick that is a number"),
        param({"male_genitals": {"shown": True, "outlines": AREA_TEXT}}, id="outlines that are text"),
        param({"male_genitals": {"shown": True, "outlines": [], "color": "red"}}, id="an unknown key"),
    ],
)
def test_malformed_layers_are_refused(raw: Any) -> None:
    """Stored layers that do not read in full are refused, so that nothing drawn by hand is lost.

    **Test steps:**

    * read the value
    * verify it is refused
    """
    with raises(ValueError):
        RedactionLayers.from_stored(raw)


# endregion
