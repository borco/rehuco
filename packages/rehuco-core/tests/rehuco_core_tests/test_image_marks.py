"""Tests for what is made by hand for one image (#326, [[reference-images#layers]])."""

from dataclasses import replace
from typing import Any, Final

from pytest import mark, param, raises
from rehuco_core import (
    BlurBox,
    BlurClass,
    ImageMarks,
    ImageRegion,
    Outline,
    PartRule,
    RedactionLayer,
    RedactionLayers,
    RedactionMode,
    ScanKey,
    follow_pack_tags,
    match_images,
)
from rehuco_core.image_marks import is_readable_favorites_map, is_readable_marks_map
from rehuco_core.image_redaction import box_outline

NIPPLES: Final = BlurBox(BlurClass.FEMALE_NIPPLES, 0.9, 0.1, 0.1, 0.3, 0.3)
OVERLAPPING: Final = BlurBox(BlurClass.FEMALE_NIPPLES, 0.4, 0.2, 0.2, 0.4, 0.4)
GENITALS: Final = BlurBox(BlurClass.MALE_GENITALS, 0.15, 0.5, 0.5, 0.7, 0.7)

ALL_PARTS: Final = {one: PartRule(True, 25) for one in BlurClass}

AREA: Final[Outline] = ((0.1, 0.1), (0.9, 0.1), (0.9, 0.9), (0.1, 0.9))
HOLE: Final[Outline] = ((0.4, 0.4), (0.4, 0.6), (0.6, 0.6), (0.6, 0.4))

FULL: Final = ImageMarks(
    xxh3="0123456789abcdef",
    hidden=True,
    skip=True,
    mode=RedactionMode.MANUAL,
    layers=RedactionLayers(male_genitals=RedactionLayer(True, (AREA, HOLE))),
    tags=("male", "standing"),
    regions=(
        ImageRegion("b", 0.1, 0.1, 0.5, 0.5, ("hand",), enabled=False),
        ImageRegion("a", 0.0, 0.25, 1.0, 0.75),
    ),
)
"""Every value other than an untouched image's."""


def key(name: str, size: int = 1) -> ScanKey:
    """An archive member's key.

    :param name: its name.
    :param size: its size.
    :returns: the key.
    """
    return (name, size, "ff", 0)


# region modes
def test_the_first_manual_fills_the_layers() -> None:
    """Set to Manual for the first time, an image starts from every find of the scanner.

    **Test steps:**

    * set an untouched image to Manual, with one sure find and one unsure
    * verify both are in the layers, and the classes with no find are not shown
    """
    marks = ImageMarks().with_mode(RedactionMode.MANUAL, [NIPPLES, GENITALS])

    assert marks.mode is RedactionMode.MANUAL
    assert marks.layers is not None
    assert marks.layers.female_nipples == RedactionLayer(True, (box_outline(NIPPLES),))
    assert marks.layers.male_genitals == RedactionLayer(True, (box_outline(GENITALS),))
    assert marks.layers.female_genitals == RedactionLayer(False, ())


def test_an_image_never_scanned_starts_empty() -> None:
    """With nothing known about an image, Manual starts from empty layers.

    **Test steps:**

    * set an image nobody has looked at to Manual
    * verify its layers are there, empty and not shown
    """
    assert ImageMarks().with_mode(RedactionMode.MANUAL, None).layers == RedactionLayers()


def test_auto_keeps_the_layers_and_manual_does_not_fill_them_again() -> None:
    """What was drawn stays when the image is set to Auto, and is there on the next Manual.

    **Test steps:**

    * set an image with its layers emptied by hand to Auto, then to Manual, with a find at hand
    * verify the layers are still the emptied ones
    """
    emptied = ImageMarks(mode=RedactionMode.MANUAL, layers=RedactionLayers())

    auto = emptied.with_mode(RedactionMode.AUTO, [NIPPLES])

    assert auto == replace(emptied, mode=RedactionMode.AUTO)
    assert auto.with_mode(RedactionMode.MANUAL, [NIPPLES]) == emptied


@mark.parametrize("mode", RedactionMode)
def test_reset_fills_the_layers_again_in_either_mode(mode: RedactionMode) -> None:
    """Reset puts the finds back in the layers, and changes nothing else.

    **Test steps:**

    * reset an image with a drawing, in the mode given
    * verify the layers are the finds', and the rest is as it was
    """
    marks = replace(FULL, mode=mode)

    assert marks.with_reset_layers([NIPPLES]) == replace(marks, layers=RedactionLayers.of_finds([NIPPLES]))
    assert marks.with_reset_layers(None).layers == RedactionLayers()


# endregion


# region redacted areas
def test_auto_redacts_the_finds_the_rules_take() -> None:
    """On Auto each find sure enough is an area of its own, whatever is in the layers.

    **Test steps:**

    * ask an image on Auto, with layers, two overlapping finds and one too unsure
    * verify the two are answered apart, and the third is not
    """
    marks = ImageMarks(layers=RedactionLayers(male_genitals=RedactionLayer(True, (AREA,))))

    areas = marks.redacted_areas([NIPPLES, OVERLAPPING, GENITALS], ALL_PARTS)

    assert areas == ((box_outline(NIPPLES),), (box_outline(OVERLAPPING),))


def test_auto_redacts_nothing_switched_off_or_unknown() -> None:
    """On Auto a class switched off is left bare, and so is an image nobody has looked at.

    **Test steps:**

    * ask with the find's class switched off, and with no finds known
    * verify there is no area in either
    """
    rules = {**ALL_PARTS, BlurClass.FEMALE_NIPPLES: PartRule(False, 25)}

    assert not ImageMarks().redacted_areas([NIPPLES], rules)
    assert not ImageMarks().redacted_areas(None, ALL_PARTS)


def test_manual_redacts_the_shown_layers_of_the_parts_switched_on() -> None:
    """On Manual a layer is redacted when it is shown and its class is switched on; finds and thresholds play no part.

    **Test steps:**

    * ask an image with a shown layer, one shown and switched off, and one not shown, each threshold at its highest
    * verify the first alone is answered, its hole with it, and none of the find
    """
    marks = ImageMarks(
        mode=RedactionMode.MANUAL,
        layers=RedactionLayers(
            female_nipples=RedactionLayer(True, (AREA, HOLE)),
            female_genitals=RedactionLayer(True, (AREA,)),
            male_genitals=RedactionLayer(False, (AREA,)),
        ),
    )
    rules = {one: PartRule(one is not BlurClass.FEMALE_GENITALS, 100) for one in BlurClass}

    assert marks.redacted_areas([GENITALS], rules) == ((AREA, HOLE),)


def test_a_hole_in_one_layer_is_answered_apart_from_another_layer() -> None:
    """Each layer is an area of its own, so a hole in one cannot open what another covers.

    **Test steps:**

    * ask an image with a hole in one layer and the same place covered in another
    * verify there are two areas, the hole in the first alone
    """
    marks = ImageMarks(
        mode=RedactionMode.MANUAL,
        layers=RedactionLayers(
            female_nipples=RedactionLayer(True, (AREA, HOLE)), male_genitals=RedactionLayer(True, (AREA,))
        ),
    )

    assert sorted(marks.redacted_areas(None, ALL_PARTS), key=len) == [(AREA,), (AREA, HOLE)]


@mark.parametrize("mode", RedactionMode)
def test_a_skipped_image_is_not_redacted(mode: RedactionMode) -> None:
    """Skip wins over both modes, and keeps what the image was.

    **Test steps:**

    * ask a skipped image with finds and a drawing, then the same one no longer skipped
    * verify there is no area while it is skipped, and there is after
    """
    marks = replace(FULL, mode=mode)

    assert not marks.redacted_areas([NIPPLES], ALL_PARTS)
    assert replace(marks, skip=False).redacted_areas([NIPPLES], ALL_PARTS)


# endregion


# region stored entries
def test_marks_read_back_from_their_entry() -> None:
    """Every mark is stored and reads back: the drawing with its hole, the tags, and the regions in their order.

    **Test steps:**

    * store an image with every value set
    * verify the entry's keys and regions, and that it reads back
    """
    stored = FULL.to_stored()

    assert list(stored) == ["xxh3", "hidden", "skip", "mode", "layers", "tags", "regions"]
    assert stored["mode"] == "manual"
    assert stored["regions"] == [
        {"id": "b", "rect": [0.1, 0.1, 0.5, 0.5], "tags": ["hand"], "enabled": False},
        {"id": "a", "rect": [0.0, 0.25, 1.0, 0.75], "tags": [], "enabled": True},
    ]
    assert ImageMarks.from_stored(stored) == FULL


def test_only_what_differs_from_an_untouched_image_is_stored() -> None:
    """An untouched image stores nothing, and its XXH3 alone makes it no less blank.

    **Test steps:**

    * store an untouched image, a skipped one, and one with an XXH3 alone
    * verify what is stored, and which are blank
    """
    assert not ImageMarks().to_stored()
    assert ImageMarks(skip=True).to_stored() == {"skip": True}
    assert ImageMarks().is_blank
    assert ImageMarks(xxh3="ff").is_blank
    assert not ImageMarks(skip=True).is_blank


def test_no_tags_left_is_not_the_packs_tags() -> None:
    """An image with every tag taken off is told from one that has its pack's.

    **Test steps:**

    * store and read back an image with an empty list, and one with none
    * verify each is what it was, and the first is not blank
    """
    untagged = ImageMarks(tags=())

    assert untagged.to_stored() == {"tags": []}
    assert ImageMarks.from_stored({"tags": []}) == untagged
    assert ImageMarks.from_stored({}).tags is None
    assert not untagged.is_blank


def test_an_unknown_key_of_an_entry_is_passed_over() -> None:
    """A key this build does not know does not make an entry unreadable.

    **Test steps:**

    * read an entry with a known and an unknown key
    * verify the known one is read
    """
    assert ImageMarks.from_stored({"skip": True, "later": 1}) == ImageMarks(skip=True)


REGION: Final = {"id": "a", "rect": [0, 0, 1, 1], "tags": [], "enabled": True}


@mark.parametrize(
    "raw",
    [
        param("skip", id="text"),
        param({"skip": 1}, id="a flag that is a number"),
        param({"hidden": None}, id="a flag that is null"),
        param({"mode": "sometimes"}, id="an unknown mode"),
        param({"mode": []}, id="a mode that is a list"),
        param({"xxh3": 5}, id="an XXH3 that is a number"),
        param({"xxh3": None}, id="an XXH3 that is null"),
        param({"layers": None}, id="layers that are null"),
        param({"tags": None}, id="tags that are null"),
        param({"tags": ["a", 1]}, id="a tag that is a number"),
        param({"regions": {}}, id="regions that are a map"),
        param({"regions": ["a"]}, id="a region that is text"),
        param({"regions": [{"id": "a"}]}, id="a region with no rectangle"),
        param({"regions": [REGION | {"note": ""}]}, id="a region with an unknown key"),
        param({"regions": [REGION | {"id": ""}]}, id="a region with no id"),
        param({"regions": [REGION | {"rect": [0, 0, 1]}]}, id="three edges"),
        param({"regions": [REGION | {"rect": [0, 0, 1, True]}]}, id="an edge that is a flag"),
        param({"regions": [REGION | {"rect": [0, 0, 1, float("nan")]}]}, id="an edge that is not a number"),
        param({"regions": [REGION, REGION]}, id="two regions with one id"),
    ],
)
def test_a_malformed_entry_is_refused(raw: Any) -> None:
    """An entry that does not read in full is refused, and so is the map it is in.

    **Test steps:**

    * read the entry, and ask whether a map with it reads in full
    * verify both say no
    """
    with raises(ValueError):
        ImageMarks.from_stored(raw)
    assert not is_readable_marks_map({"a.jpg:1:ff:0": raw})


def test_a_map_reads_in_full_when_every_key_and_entry_does() -> None:
    """Both maps are judged by their keys and entries, and anything else is no map.

    **Test steps:**

    * ask about good maps, one with a bad key, one with a bad favorite, and a list
    * verify the good ones alone pass
    """
    assert is_readable_marks_map({"a.jpg:1:ff:0": FULL.to_stored()})
    assert is_readable_favorites_map({"a.jpg:1:ff:0": {"xxh3": "ff", "favorite": True}})
    assert not is_readable_marks_map({"a.jpg": {}})
    assert not is_readable_favorites_map({"a.jpg": {}})
    assert not is_readable_favorites_map({"a.jpg:1:ff:0": {"favorite": "yes"}})
    assert not is_readable_favorites_map({"a.jpg:1:ff:0": True})
    assert not is_readable_marks_map([])
    assert not is_readable_favorites_map([])


def test_every_new_region_has_an_id_of_its_own() -> None:
    """A region's id is never one that was used before.

    **Test steps:**

    * make two regions of one rectangle
    * verify they are as asked, enabled, and their ids differ
    """
    first = ImageRegion.create((0.1, 0.2, 0.3, 0.4), ["hand"])
    second = ImageRegion.create((0.1, 0.2, 0.3, 0.4), ["hand"])

    assert first == ImageRegion(first.region_id, 0.1, 0.2, 0.3, 0.4, ("hand",), True)
    assert first.region_id != second.region_id


# endregion


# region matching
def test_a_renamed_image_is_found_by_its_bytes() -> None:
    """A marked image under another name is moved, and one still listed is not mentioned.

    **Test steps:**

    * match one image still there and one whose XXH3 is under another name
    * verify the second alone is moved, and nothing is stale
    """
    matches = match_images(
        {key("kept.jpg"): "11", key("old.jpg"): "22"},
        [key("kept.jpg"), key("new.jpg")],
        {key("kept.jpg"): "11", key("new.jpg"): "22"},
    )

    assert matches.moved == {key("old.jpg"): key("new.jpg")}
    assert not matches.stale


def test_a_changed_image_is_stale_and_names_its_successor() -> None:
    """An image with other bytes is stale, with the one image that has its name now, if there is just one.

    **Test steps:**

    * match an image whose name has other bytes, one whose name is there twice, one gone, and one of unknown XXH3
    * verify all four are stale, and the first and last alone name a successor
    """
    matches = match_images(
        {key("a.jpg"): "11", key("twice.jpg"): "22", key("gone.jpg"): "33", key("unread.jpg"): None},
        [key("a.jpg", 2), key("twice.jpg", 2), key("twice.jpg", 3), key("unread.jpg", 2)],
        {key("a.jpg", 2): "44"},
    )

    assert not matches.moved
    assert matches.stale == {
        key("a.jpg"): key("a.jpg", 2),
        key("twice.jpg"): None,
        key("gone.jpg"): None,
        key("unread.jpg"): key("unread.jpg", 2),
    }


def test_two_images_never_move_to_one() -> None:
    """Images with the same bytes each get a place of their own, in browse order, and the one left over is stale.

    **Test steps:**

    * match three marked images of the same bytes with two new ones, one of which is listed twice
    * verify two move, to different images, and the third is stale
    """
    marked = {key(name): "11" for name in ("a.jpg", "b.jpg", "c.jpg")}
    listing = [key("x.jpg"), key("x.jpg"), key("y.jpg")]

    matches = match_images(marked, listing, {key("x.jpg"): "11", key("y.jpg"): "11"})

    assert matches.moved == {key("a.jpg"): key("x.jpg"), key("b.jpg"): key("y.jpg")}
    assert matches.stale == {key("c.jpg"): None}


def test_an_image_never_moves_onto_one_with_marks() -> None:
    """A copy that has marks of its own keeps them: the image that is gone is stale.

    **Test steps:**

    * match an image that is gone, whose bytes are in another marked one
    * verify it is stale
    """
    matches = match_images({key("gone.jpg"): "11", key("copy.jpg"): "11"}, [key("copy.jpg")], {key("copy.jpg"): "11"})

    assert not matches.moved
    assert matches.stale == {key("gone.jpg"): None}


# endregion


# region the pack's tags
def test_a_change_of_the_packs_tags_reaches_every_stored_list() -> None:
    """A tag added to the record goes on each image and region with a list, once, and one removed leaves each.

    **Test steps:**

    * add one tag and remove another, with an image and a region that have lists, one that has the new tag already,
      one with no list, and one with every tag taken off
    * verify each list, and that the images with nothing to change are not answered
    """
    region = ImageRegion("r", 0, 0, 1, 1, ("old", "hand"))
    images = {
        key("both.jpg"): ImageMarks(tags=("old", "own"), regions=(region,)),
        key("has.jpg"): ImageMarks(tags=("new",)),
        key("inherits.jpg"): ImageMarks(skip=True),
        key("region.jpg"): ImageMarks(regions=(region,)),
        key("none.jpg"): ImageMarks(tags=()),
    }

    changed = follow_pack_tags(images, ["new"], ["old"])

    followed = replace(region, tags=("hand", "new"))
    assert changed == {
        key("both.jpg"): ImageMarks(tags=("own", "new"), regions=(followed,)),
        key("region.jpg"): ImageMarks(regions=(followed,)),
        key("none.jpg"): ImageMarks(tags=("new",)),
    }


# endregion
