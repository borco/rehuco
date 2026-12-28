"""The persisted identities per-user state is filed under ([[field-schema#per-user-shared]], #109).

Two distinct usernames, so per-user state carries honest provenance:

- The **current** user -- who *this install's* own UI edits are filed under. Defaults to the OS login name,
  falling back to core's :data:`~rehuco_core.DEFAULT_CURRENT_USERNAME` (``admin``) when the platform can't
  produce one.
- The **unknown** user -- who **imported** per-user state is filed under, because a favorite/rating carried
  in from a ``.tc`` file was **not** set by this identity here; its real owner is unknown. Defaults to core's
  :data:`~rehuco_core.DEFAULT_UNKNOWN_USERNAME` (``unknown``).

Read by the document-open and ``.tc``-conversion call sites (`DocumentsDock`), which thread the **current**
name into core's ``username=`` where UI edits land and the **unknown** name where imports land -- a document
keeps the username it was **opened** with for its whole life (`RehuDocument`'s ``username`` is fixed at
construction). So another **current** user closes the open documents and opens that user's
([[plugins#session-restore]], #798), as the open catalog's bookmarks change with it ([[plugins#bookmarks]], #793); a
change of the **unknown** one affects only documents opened or converted afterward. Setting both to the same value is a
supported configuration -- there is no uniqueness constraint.
"""

from functools import lru_cache
from typing import cast

from borco_pyside.core import SimpleProperty
from PySide6.QtCore import QObject, QSettings, Signal
from rehuco_core import DEFAULT_UNKNOWN_USERNAME, default_username, usable_username
from rehuco_core.default_username import CURRENT_USERNAME_KEY, IDENTITY_GROUP, UNKNOWN_USERNAME_KEY

from .persistent_settings import persistent_settings


class IdentitySettings(QObject):
    """The two persisted identities. Each is always clean and usable, so it can name a user's files
    (:func:`~rehuco_core.usable_username`): the settings page refuses any other, and :meth:`load` reads it as unset.

    :param parent: optional Qt parent.
    """

    current_username_changed = Signal(object)
    unknown_username_changed = Signal(object)

    current_username = SimpleProperty[str](default_factory=default_username)
    """Who this install's own edits are filed under, and whose bookmarks and open documents are shown."""

    unknown_username = SimpleProperty(DEFAULT_UNKNOWN_USERNAME)
    """Who per-user state imported from a ``.tc`` is filed under."""

    def load(self, settings: QSettings) -> None:
        """Replace both usernames with what's in persistent storage.

        A value that was never saved, saved blank (nothing but whitespace), or that can name no file falls back
        to its own default rather than leaving the identity empty -- per-user state must always be filed under
        *some* name ([[field-schema#per-user-shared]]). The current username falls back to
        :func:`default_username` (the OS login), the unknown one to
        :data:`~rehuco_core.DEFAULT_UNKNOWN_USERNAME`.

        :param settings: the ``QSettings`` to read from.
        """
        settings.beginGroup(IDENTITY_GROUP)
        current = cast(str, settings.value(CURRENT_USERNAME_KEY, "", type=str))
        unknown = cast(str, settings.value(UNKNOWN_USERNAME_KEY, "", type=str))
        settings.endGroup()
        self.current_username = usable_username(current) or default_username()
        self.unknown_username = usable_username(unknown) or DEFAULT_UNKNOWN_USERNAME

    def save(self, settings: QSettings) -> None:
        """Save both usernames to persistent storage.

        :param settings: the ``QSettings`` to write to.
        """
        settings.beginGroup(IDENTITY_GROUP)
        settings.setValue(CURRENT_USERNAME_KEY, self.current_username)
        settings.setValue(UNKNOWN_USERNAME_KEY, self.unknown_username)
        settings.endGroup()


@lru_cache(maxsize=1)
def shared_identity_settings() -> IdentitySettings:
    """The single, process-wide `IdentitySettings` instance, loaded from persistent storage on
    first call -- the same shape as
    :func:`~rehuco_agent.settings.markdown_rendering_settings.shared_markdown_rendering_settings`,
    and shared for the same reason: the settings page's Save must be what the next document open
    reads, not a disconnected per-reader copy.

    :returns: the shared instance.
    """
    settings = IdentitySettings()
    settings.load(persistent_settings())
    return settings
