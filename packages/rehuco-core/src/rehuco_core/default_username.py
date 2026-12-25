"""The username a fresh install files its own edits under, and what makes a username usable
([[field-schema#per-user-shared]], #412)."""

import getpass
from typing import Final

from .plugins import DEFAULT_CURRENT_USERNAME
from .user_sidecars import slug_or_none

IDENTITY_GROUP: Final = "identity"
"""The agent's settings group holding the usernames (`rehuco_agent.settings.identity_settings`), read without Qt by
`rehuco_core.scraping.profile_settings` (#762)."""
CURRENT_USERNAME_KEY: Final = "username"
"""Who this install's own edits are filed under."""
UNKNOWN_USERNAME_KEY: Final = "unknown_username"
"""Who imported per-user state is filed under."""


def clean_username(name: str) -> str:
    """A username with its white space cleaned (#793).

    :param name: the name, as typed or as stored.
    :returns: it, each run of white space made one space and none kept at the ends.
    """
    return " ".join(name.split())


def usable_username(name: str) -> str:
    """A username the app can file state under: cleaned, and able to name a user's files (#793).

    :param name: the name, as typed or as stored.
    :returns: it, cleaned; empty when it is blank, or nothing of it can be part of a file's name.
    """
    cleaned = clean_username(name)
    return cleaned if slug_or_none(cleaned) is not None else ""


def default_username() -> str:
    """The default **current** username: the OS login name, or :data:`~rehuco_core.DEFAULT_CURRENT_USERNAME`
    (``admin``) when the platform can't produce one, or one that is usable (:func:`usable_username`).

    :returns: the current username an install with nothing persisted yet starts with.
    """
    try:
        return usable_username(getpass.getuser()) or DEFAULT_CURRENT_USERNAME
    except OSError:
        return DEFAULT_CURRENT_USERNAME
