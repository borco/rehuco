"""Reading and writing what is made by hand for a record's images ([[reference-images#layers]], #326).

The one place the two ``images`` maps of a ``reference_images`` record are touched: the block's own, the same for every
user (:class:`~rehuco_core.image_marks.ImageMarks`), and each user's, holding their favorites. A write changes the
entries it is given and leaves every other as stored; of an entry it changes, it keeps the keys it does not know.
"""

from collections.abc import Mapping
from typing import Any

from .image_keys import ScanKey, image_key_text, parse_image_key
from .image_marks import FAVORITE_KEY, MARKS_KEYS, XXH3_KEY, ImageMarks, stored_favorite
from .plugins import IMAGES_KEY, REFERENCE_IMAGES_PLUGIN
from .rehu_document import RehuDocument


def read_image_marks(document: RehuDocument) -> dict[ScanKey, ImageMarks]:
    """Read the marks of every image that has any.

    :param document: the record.
    :returns: them by image; none for a record of another type. A malformed entry is skipped, and locks the record.
    """
    if document.active_block_key != REFERENCE_IMAGES_PLUGIN.key:
        return {}
    marks: dict[ScanKey, ImageMarks] = {}
    for text, entry in stored_map(document.active_field(IMAGES_KEY)).items():
        try:
            marks[parse_image_key(text)] = ImageMarks.from_stored(entry)
        except ValueError:
            continue
    return marks


def set_image_marks(document: RehuDocument, changes: Mapping[ScanKey, ImageMarks]) -> None:
    """Replace the marks of some images. An image left with none loses its entry, and the last entry takes the map with
    it.

    :param document: the record.
    :param changes: the new marks by image; a whole selection at once costs one rewrite of the map.
    :raises ValueError: the record is not a reference-images one.
    """
    require_reference_images(document)
    entries = dict(stored_map(document.active_field(IMAGES_KEY)))
    for key, marks in changes.items():
        text = image_key_text(key)
        kept = {name: value for name, value in stored_map(entries.get(text)).items() if name not in MARKS_KEYS}
        if marks.is_blank and not kept:
            entries.pop(text, None)
        else:
            entries[text] = marks.to_stored() | kept
    if entries:
        document.set_active_field(IMAGES_KEY, {text: entries[text] for text in sorted(entries)})
    else:
        document.remove_active_field(IMAGES_KEY)


def read_image_favorites(document: RehuDocument, username: str) -> set[ScanKey]:
    """Read the images ``username`` starred.

    :param document: the record.
    :param username: whose.
    :returns: them; none for a record of another type. A malformed entry is skipped.
    """
    if document.active_block_key != REFERENCE_IMAGES_PLUGIN.key:
        return set()
    favorites: set[ScanKey] = set()
    for text, entry in stored_map(document.user_field(username, IMAGES_KEY)).items():
        try:
            key = parse_image_key(text)
            if stored_favorite(entry):
                favorites.add(key)
        except ValueError:
            continue
    return favorites


def set_image_favorite(
    document: RehuDocument, username: str, key: ScanKey, favorite: bool, *, xxh3: str | None = None
) -> None:
    """Star or unstar one image for ``username``, and for nobody else.

    :param document: the record.
    :param username: whose favorite: the current user's, whoever's are shown.
    :param key: the image.
    :param favorite: whether it is one.
    :param xxh3: the XXH3 of its bytes, if known.
    :raises ValueError: the record is not a reference-images one.
    """
    require_reference_images(document)
    entries = dict(stored_map(document.user_field(username, IMAGES_KEY)))
    text = image_key_text(key)
    entry = {name: value for name, value in stored_map(entries.get(text)).items() if name != FAVORITE_KEY}
    if xxh3 is not None:
        entry[XXH3_KEY] = xxh3
    if favorite:
        entry[FAVORITE_KEY] = True
    if entry.keys() - {XXH3_KEY}:
        entries[text] = entry
    else:
        entries.pop(text, None)
    document.set_user_field(username, IMAGES_KEY, {name: entries[name] for name in sorted(entries)} or None)


def require_reference_images(document: RehuDocument) -> None:
    """Refuse a record that has no images of its own to mark.

    :param document: the record.
    :raises ValueError: it is not a reference-images one.
    """
    if document.active_block_key != REFERENCE_IMAGES_PLUGIN.key:
        raise ValueError("Only a reference-images record keeps anything about its images.")


def stored_map(raw: Any) -> dict[str, Any]:
    """A stored map, or an empty one in place of anything else.

    :param raw: the stored value.
    :returns: the map.
    """
    return raw if isinstance(raw, dict) else {}
