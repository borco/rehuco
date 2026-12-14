"""The username a fresh install files its own edits under ([[field-schema#per-user-shared]], #412)."""

import getpass
from typing import Final

from .plugins import DEFAULT_CURRENT_USERNAME

IDENTITY_GROUP: Final = "identity"
"""The agent's settings group holding the usernames (`rehuco_agent.settings.identity_settings`), read without Qt by
`rehuco_core.scraping.profile_settings` (#762)."""
CURRENT_USERNAME_KEY: Final = "username"
"""Who this install's own edits are filed under."""
UNKNOWN_USERNAME_KEY: Final = "unknown_username"
"""Who imported per-user state is filed under."""


def default_username() -> str:
    """The default **current** username: the OS login name, or :data:`~rehuco_core.DEFAULT_CURRENT_USERNAME`
    (``admin``) when the platform can't produce one.

    :returns: the current username an install with nothing persisted yet starts with.
    """
    try:
        return getpass.getuser()
    except OSError:
        return DEFAULT_CURRENT_USERNAME
