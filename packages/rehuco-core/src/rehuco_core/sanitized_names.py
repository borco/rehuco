"""How a rendered name becomes one a filesystem keeps: transliterated to ASCII, then sanitized (#322, #577).

One step shared by every place that turns a record's fields into a file or folder name -- the agent's rename
suggestions and a root's layouts (:mod:`rehuco_core.root_destination`) -- so the two never name one record
differently.
"""

from typing import Final

from anyascii import anyascii
from pathvalidate import is_valid_filename, sanitize_filename

from .path_keys import path_key


def sanitize_name(raw: str) -> str | None:
    """Transliterate ``raw`` to ASCII and sanitize it into a valid filesystem name.

    :param raw: a rendered name (may hold unicode or characters no filesystem keeps).
    :returns: the sanitized name, or ``None`` if nothing valid survives.
    """
    name = sanitize_filename(anyascii(raw)).strip()
    return name if name and is_valid_filename(name) else None


HIDDEN_NAME_PREFIX: Final = "."
"""What no location may start with (#680): a name hidden on a share and on macOS, and the first character of the names
the prefix buckets keep for themselves (:mod:`rehuco_core.prefix_buckets`)."""

LEADING_DOT_PROBLEM: Final = "A location never starts with a dot."

TEMPORARY_FOLDER_LEVEL_PROBLEM: Final = "A location is never named as its root's temporary folder."

DEFAULT_TEMPORARY_FOLDER: Final = "__TMP"
"""The name a root's temporary folder has when its ``.rehuroot`` names none and its caller gives no other (#735)."""


def location_name_problem(name: str, *, temporary_folder: str | None = None) -> str:
    """Why ``name`` may not be made a location, or ``""`` when it may (#680) -- the one spelling of the rule a root's
    layouts, the rename suggestions and a typed rename share. A name a record already has is never refused by it.

    **The root's temporary folder is refused at every level** (#735), as a dot-name is, folding case: a copying move
    stages its copy there, and no record is ever put in its place.

    :param name: a sanitized name, one level of a location.
    :param temporary_folder: the name of the temporary folder of the root the location is in, or ``None`` outside
        every root.
    :returns: :data:`LEADING_DOT_PROBLEM`, :data:`TEMPORARY_FOLDER_LEVEL_PROBLEM`, or ``""``.
    """
    if name.startswith(HIDDEN_NAME_PREFIX):
        return LEADING_DOT_PROBLEM
    if temporary_folder is not None and path_key(name) == path_key(temporary_folder):
        return TEMPORARY_FOLDER_LEVEL_PROBLEM
    return ""


def temporary_folder_problem(name: str) -> str:
    """Why ``name`` cannot name a root's temporary folder, or ``""`` when it can (#735).

    One path segment, a legal folder name on every platform (:func:`pathvalidate.is_valid_filename`'s universal
    rules: no reserved name such as ``CON``, no character any of them refuses, no trailing dot or space) that the
    sanitize step leaves as it is, never starting with a dot, and longer than one character, which a prefix bucket at
    the root's top would be named (:mod:`rehuco_core.prefix_buckets`).

    :param name: the name, as typed or as read from a ``.rehuroot``.
    :returns: the reason, or ``""``.
    """
    if not name:
        return "A temporary folder needs a name."
    if "/" in name or "\\" in name:
        return f'"{name}" is not one folder name: a temporary folder sits at its root\'s top.'
    if name.startswith(HIDDEN_NAME_PREFIX):
        return f'"{name}" starts with a dot, which no location may.'
    if len(name) == 1:
        # a root whose top is split into prefix buckets names each by one character (#680)
        return f'"{name}" is one character, which a prefix bucket at its root\'s top may be named.'
    if not is_valid_filename(name) or sanitize_name(name) != name:
        return f'"{name}" is not a folder name every platform accepts.'
    return ""


LOCATION_STEM_SEPARATOR: Final = "--"
"""What joins a location's segments in the name of its root file."""


def location_stem(location: str) -> str | None:
    """A root file name for a root's location: its segments, each sanitized as a name is, joined by ``--``.

    :param location: where the root is, as :func:`rehuco_core.root_location.location_of` spells it.
    :returns: for ``//nas/data_14t/DATA1/TUTORIALS`` ``nas--data_14t--DATA1--TUTORIALS``; ``None`` if no segment
        survives sanitizing.
    """
    names = (sanitize_name(segment) for segment in location.split("/"))
    return LOCATION_STEM_SEPARATOR.join(name for name in names if name) or None
