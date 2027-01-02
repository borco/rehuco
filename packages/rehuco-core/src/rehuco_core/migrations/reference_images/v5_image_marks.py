"""**reference_images block v4 -> v5**: room for what is made by hand for an image ([[reference-images#layers]], #326).

The block gets an ``images`` map, and so does each user's entry under ``users``. No earlier build wrote either, so there
is nothing to move and both start absent: this step is here for its number. A build that knows v4 alone would take the
map for an unknown field and offer to drop it; the newer stamp makes it open the record read-only instead.
"""

from typing import Any

VERSION = 5
"""The version this step brings a ``reference_images`` block up to."""


def upgrade(_block: dict[str, Any], _username: str) -> None:
    """Change nothing: the runner moves the stamp.

    :param _block: one v4 ``reference_images`` block's own fields; left as it is.
    :param _username: unused.
    """
