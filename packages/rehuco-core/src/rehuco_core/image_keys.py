"""How one of a record's content images is named, in the scan sidecar and in the record
([[reference-images#image-identity]], #323, #326)."""

type ScanKey = tuple[str, int, str, int]
"""An image's identity as the sidecar stores it: ``(name, size, hash_value, modified)``.

The hash value is what the image's container records for it, as text, and is only ever compared with what the container
says now; a loose image has none, and has its modification time in nanoseconds instead, which a member has as zero."""


def image_key_text(key: ScanKey) -> str:
    """An image's key as the record spells it, where it names an entry of a map: ``name:size:hash:modified``.

    :param key: the image. Its hash value holds no ``:``, being digits; its name may.
    :returns: the text.
    """
    name, size, hash_value, modified = key
    return f"{name}:{size}:{hash_value}:{modified}"


def parse_image_key(text: str) -> ScanKey:
    """Read a key back: :func:`image_key_text`'s inverse.

    :param text: the text.
    :returns: the image's key.
    :raises ValueError: it is no such text.
    """
    parts = text.rsplit(":", 3)
    if len(parts) != 4 or not parts[0]:
        raise ValueError(f"not an image's key: {text!r}")
    name, size, hash_value, modified = parts
    key = (name, int(size), hash_value, int(modified))
    if image_key_text(key) != text:
        # int() takes more spellings than one, and two texts must not name one image
        raise ValueError(f"not an image's key: {text!r}")
    return key
