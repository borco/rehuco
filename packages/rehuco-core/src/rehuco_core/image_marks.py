"""What is made by hand for one image of a pack ([[reference-images#layers]], #326): its redaction, its tags, its
regions and whether it is hidden.

Kept in the ``reference_images`` block's ``images`` map, an entry per image someone touched, and the same for every
user; a user's own per-image state, a favorite, is in a map of the same name and keys under ``users``. Both are keyed by
:func:`~rehuco_core.image_keys.image_key_text`, with the image's XXH3 beside it once that is known, which finds the
image again after a re-pack (:func:`match_images`).

What the scanner found stays in the scan sidecar: nothing here changes it, and it changes nothing here.

Pure functions and values. :mod:`rehuco_core.record_image_marks` reads and writes them on a record.
"""

import math
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Final, Self
from uuid import uuid4

from .blur_regions import BlurBox, BlurClass
from .image_keys import ScanKey, parse_image_key
from .image_redaction import COORDINATE_DECIMALS, Outline, PartRule, RedactionLayers, RedactionMode, box_outline

XXH3_KEY: Final = "xxh3"
HIDDEN_KEY: Final = "hidden"
SKIP_KEY: Final = "skip"
MODE_KEY: Final = "mode"
LAYERS_KEY: Final = "layers"
TAGS_KEY: Final = "tags"
REGIONS_KEY: Final = "regions"
"""The keys of an image's entry."""

MARKS_KEYS: Final = frozenset({XXH3_KEY, HIDDEN_KEY, SKIP_KEY, MODE_KEY, LAYERS_KEY, TAGS_KEY, REGIONS_KEY})

REGION_ID_KEY: Final = "id"
REGION_RECT_KEY: Final = "rect"
REGION_TAGS_KEY: Final = "tags"
REGION_ENABLED_KEY: Final = "enabled"
"""The keys of a region."""

REGION_KEYS: Final = frozenset({REGION_ID_KEY, REGION_RECT_KEY, REGION_TAGS_KEY, REGION_ENABLED_KEY})

FAVORITE_KEY: Final = "favorite"
"""The key of a user's entry for an image that says they starred it."""

type RedactedArea = tuple[Outline, ...]
"""Outlines filled together, by the non-zero winding rule. Each area is filled apart from the others, so a hole in one
opens none in another."""


@dataclass(frozen=True, slots=True)
class ImageRegion:
    """A rectangle on an image, with tags of its own ([[reference-images#region-editor]]). Its edges are fractions of
    the image, upright as the app shows it.

    :param region_id: what names it, for a search result or a bookmark (:meth:`create`).
    :param left: its left edge.
    :param top: its top edge.
    :param right: its right edge.
    :param bottom: its bottom edge.
    :param tags: every name on it, its own and the inherited ones alike.
    :param enabled: whether it is searched.
    """

    region_id: str
    left: float
    top: float
    right: float
    bottom: float
    tags: tuple[str, ...] = ()
    enabled: bool = True

    @classmethod
    def create(cls, rect: tuple[float, float, float, float], tags: Iterable[str] = ()) -> Self:
        """A new region. Its id is random, so that of a deleted one is never used again.

        :param rect: its left, top, right and bottom edges.
        :param tags: the names on it.
        :returns: the region.
        """
        return cls(uuid4().hex, *rect, tags=tuple(tags))

    @classmethod
    def from_stored(cls, raw: Any) -> Self:
        """Read a region.

        :param raw: the stored region.
        :returns: it.
        :raises ValueError: it is malformed, or holds something this build does not know.
        """
        if not isinstance(raw, dict) or raw.keys() != REGION_KEYS:
            raise ValueError("not a region")
        region_id, rect = raw[REGION_ID_KEY], raw[REGION_RECT_KEY]
        if not isinstance(region_id, str) or not region_id or not isinstance(rect, list) or len(rect) != 4:
            raise ValueError("not a region")
        # the type itself, since a bool is an int
        if not all(type(edge) in (int, float) and -math.inf < edge < math.inf for edge in rect):
            raise ValueError("a region's edge is not a number")
        return cls(
            region_id, *rect, tags=stored_tags(raw[REGION_TAGS_KEY]), enabled=stored_flag(raw[REGION_ENABLED_KEY])
        )

    def to_stored(self) -> dict[str, Any]:
        """Shape the region for the file.

        :returns: the stored region.
        """
        return {
            REGION_ID_KEY: self.region_id,
            REGION_RECT_KEY: [
                round(edge, COORDINATE_DECIMALS) for edge in (self.left, self.top, self.right, self.bottom)
            ],
            REGION_TAGS_KEY: list(self.tags),
            REGION_ENABLED_KEY: self.enabled,
        }


@dataclass(frozen=True, slots=True)
class ImageMarks:
    """One image's marks. The default is that of an image nobody touched, which has no entry.

    :param xxh3: the XXH3 of its bytes, or ``None`` while unknown.
    :param hidden: whether it is left out of what is shown and searched.
    :param skip: whether it is neither redacted nor looked at for it. A flag beside the mode, so an image no longer
        skipped is what it was before.
    :param mode: who decides what is redacted in it.
    :param layers: what was drawn by hand, or ``None`` while nobody has set it to Manual; kept on Auto too.
    :param tags: every name on the whole image, its own and the pack's alike, or ``None`` for an image that has its
        pack's tags. Empty says every one was taken off.
    :param regions: its regions, the topmost first.
    """

    xxh3: str | None = None
    hidden: bool = False
    skip: bool = False
    mode: RedactionMode = RedactionMode.AUTO
    layers: RedactionLayers | None = None
    tags: tuple[str, ...] | None = None
    regions: tuple[ImageRegion, ...] = ()

    @property
    def is_blank(self) -> bool:
        """Whether nothing was made by hand for the image: its XXH3 alone is no reason for an entry."""
        return replace(self, xxh3=None) == ImageMarks()

    def with_mode(self, mode: RedactionMode, finds: Iterable[BlurBox] | None) -> Self:
        """The image in a mode. Set to Manual for the first time, its layers are filled with the scanner's finds; they
        are kept when it is set back, and not filled again.

        :param mode: the mode.
        :param finds: what the scanner found in it, or ``None`` when nobody has looked.
        :returns: the marks.
        """
        if mode is RedactionMode.MANUAL and self.layers is None:
            return replace(self, mode=mode, layers=RedactionLayers.of_finds(finds or ()))
        return replace(self, mode=mode)

    def with_reset_layers(self, finds: Iterable[BlurBox] | None) -> Self:
        """The image with its layers as the scanner's finds give them, in the mode it is in.

        :param finds: what the scanner found in it, or ``None`` when nobody has looked.
        :returns: the marks.
        """
        return replace(self, layers=RedactionLayers.of_finds(finds or ()))

    def redacted_areas(
        self, finds: Iterable[BlurBox] | None, rules: Mapping[BlurClass, PartRule]
    ) -> tuple[RedactedArea, ...]:
        """What is to be redacted in the image while redaction is on: nothing when it is skipped, the finds its rules
        take on Auto, and on Manual the shown layers of the classes redacted, whatever the finds and the thresholds.

        :param finds: what the scanner found in it, or ``None`` when nobody has looked.
        :param rules: the rule of every class.
        :returns: the areas.
        """
        if self.skip:
            return ()
        if self.mode is RedactionMode.AUTO:
            return tuple((box_outline(box),) for box in finds or () if rules[box.blur_class].redacts(box))
        layers = self.layers or RedactionLayers()
        drawn = (layers.layer(one) for one in BlurClass if rules[one].redacted)
        return tuple(layer.outlines for layer in drawn if layer.shown and layer.outlines)

    @classmethod
    def from_stored(cls, raw: Any) -> Self:
        """Read an image's entry. A key it does not know is passed over: a write keeps it.

        :param raw: the stored entry.
        :returns: the marks.
        :raises ValueError: it is malformed, and reading past that would lose something made by hand.
        """
        if not isinstance(raw, dict):
            raise ValueError("not an image's entry")
        regions = raw.get(REGIONS_KEY, [])
        if not isinstance(regions, list):
            raise ValueError("not a list of regions")
        marks = cls(
            xxh3=stored_xxh3(raw),
            hidden=stored_flag(raw.get(HIDDEN_KEY, False)),
            skip=stored_flag(raw.get(SKIP_KEY, False)),
            mode=RedactionMode(raw.get(MODE_KEY, RedactionMode.AUTO)),
            layers=RedactionLayers.from_stored(raw[LAYERS_KEY]) if LAYERS_KEY in raw else None,
            tags=stored_tags(raw[TAGS_KEY]) if TAGS_KEY in raw else None,
            regions=tuple(ImageRegion.from_stored(region) for region in regions),
        )
        if len({region.region_id for region in marks.regions}) != len(marks.regions):
            raise ValueError("two regions with one id")
        return marks

    def to_stored(self) -> dict[str, Any]:
        """Shape the marks for the file, leaving out what is as on an image nobody touched.

        :returns: the stored entry.
        """
        stored: dict[str, Any] = {}
        if self.xxh3 is not None:
            stored[XXH3_KEY] = self.xxh3
        if self.hidden:
            stored[HIDDEN_KEY] = True
        if self.skip:
            stored[SKIP_KEY] = True
        if self.mode is not RedactionMode.AUTO:
            stored[MODE_KEY] = self.mode.value
        if self.layers is not None:
            stored[LAYERS_KEY] = self.layers.to_stored()
        if self.tags is not None:
            stored[TAGS_KEY] = list(self.tags)
        if self.regions:
            stored[REGIONS_KEY] = [region.to_stored() for region in self.regions]
        return stored


@dataclass(frozen=True, slots=True)
class ImageMatches:
    """Where the marked images that are no longer in a pack went.

    :param moved: each one whose bytes are in the pack under another key, by its old key.
    :param stale: each one that is gone, with the image that has its name now when there is exactly one, else ``None``.
        Its marks are to be looked at again, and are never dropped.
    """

    moved: dict[ScanKey, ScanKey] = field(default_factory=dict)
    stale: dict[ScanKey, ScanKey | None] = field(default_factory=dict)


def match_images(
    marked: Mapping[ScanKey, str | None], listing: Collection[ScanKey], hashes: Mapping[ScanKey, str]
) -> ImageMatches:
    """Find the marked images a re-pack renamed, and those it changed or left out ([[reference-images#image-identity]]).

    Two marked images never move to one, and none to an image with marks of its own: the second is stale.

    :param marked: each marked image, with its XXH3 if known.
    :param listing: every image of the pack now, in browse order. It must be complete: an archive that cannot be read
        would make its images look gone.
    :param hashes: the XXH3 of each image a scan has read.
    :returns: the ones no longer listed.
    """
    present = set(listing)
    free: dict[str, list[ScanKey]] = {}
    named: dict[str, set[ScanKey]] = {}
    # an image may be listed twice
    for key in dict.fromkeys(listing):
        named.setdefault(key[0], set()).add(key)
        if key in hashes and key not in marked:
            free.setdefault(hashes[key], []).append(key)
    matches = ImageMatches()
    for key, xxh3 in marked.items():
        if key in present:
            continue
        candidates = free.get(xxh3, []) if xxh3 is not None else []
        if candidates:
            matches.moved[key] = candidates.pop(0)
        else:
            same_name = named.get(key[0], set())
            matches.stale[key] = next(iter(same_name)) if len(same_name) == 1 else None
    return matches


def follow_pack_tags(
    images: Mapping[ScanKey, ImageMarks], added: Collection[str], removed: Collection[str]
) -> dict[ScanKey, ImageMarks]:
    """Carry a change of the record's tags into what is stored per image: a tag added to the record is put on every
    image and region that has a list, and one removed is taken off each. An image with no list has its pack's tags
    anyway.

    :param images: the marked images.
    :param added: the tags the record got.
    :param removed: the tags it lost.
    :returns: the images that changed.
    """

    def followed(tags: tuple[str, ...]) -> tuple[str, ...]:
        """One list of names after the change."""
        kept = tuple(tag for tag in tags if tag not in removed)
        return (*kept, *(tag for tag in dict.fromkeys(added) if tag not in kept))

    changed: dict[ScanKey, ImageMarks] = {}
    for key, marks in images.items():
        after = replace(
            marks,
            tags=None if marks.tags is None else followed(marks.tags),
            regions=tuple(replace(region, tags=followed(region.tags)) for region in marks.regions),
        )
        if after != marks:
            changed[key] = after
    return changed


def stored_flag(raw: Any) -> bool:
    """Read a stored flag.

    :param raw: the value.
    :returns: it.
    :raises ValueError: it is no boolean.
    """
    if not isinstance(raw, bool):
        raise ValueError("not a flag")
    return raw


def stored_tags(raw: Any) -> tuple[str, ...]:
    """Read a stored list of names.

    :param raw: the value.
    :returns: the names.
    :raises ValueError: it is no list of strings.
    """
    if not isinstance(raw, list) or not all(isinstance(tag, str) for tag in raw):
        raise ValueError("not a list of tags")
    return tuple(raw)


def stored_xxh3(raw: dict[str, Any]) -> str | None:
    """Read the XXH3 beside an image's key.

    :param raw: the stored entry.
    :returns: it, or ``None`` when there is none.
    :raises ValueError: it is no text.
    """
    xxh3 = raw.get(XXH3_KEY)
    if XXH3_KEY in raw and not isinstance(xxh3, str):
        raise ValueError("not an XXH3")
    return xxh3


def stored_favorite(raw: Any) -> bool:
    """Read whether a user starred an image, off their entry for it.

    :param raw: the stored entry.
    :returns: whether they did.
    :raises ValueError: it is malformed.
    """
    if not isinstance(raw, dict):
        raise ValueError("not an image's entry")
    stored_xxh3(raw)
    return stored_flag(raw.get(FAVORITE_KEY, False))


def is_readable_marks_map(raw: Any) -> bool:
    """Whether a stored ``images`` map reads in full.

    :param raw: the map.
    :returns: whether it does.
    """
    try:
        for text, entry in raw.items():
            parse_image_key(text)
            ImageMarks.from_stored(entry)
    except AttributeError, ValueError:
        return False
    return True


def is_readable_favorites_map(raw: Any) -> bool:
    """Whether a user's stored ``images`` map reads in full.

    :param raw: the map.
    :returns: whether it does.
    """
    try:
        for text, entry in raw.items():
            parse_image_key(text)
            stored_favorite(entry)
    except AttributeError, ValueError:
        return False
    return True
