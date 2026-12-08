"""Where a License dock asks for the License Update, so the window alone opens it (#724, [[assets#licenses]])."""

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QObject, Signal


@dataclass(frozen=True)
class LicenseUpdateRequest:
    """A License dock's [Update]: one license of the record it shows, whose text differs from the store's.

    :param license: the license's short id -- the only license the dialog offers.
    :param url: where the store states its terms.
    :param original_hash: the hash of the old text the record holds; ``None`` for an edited text.
    :param record: the record's ``.rehu``, offered whether or not the catalog lists it.
    """

    license: str
    url: str
    original_hash: str | None
    record: Path


class LicenseUpdateRelay(QObject):
    """Carries a License dock's request for the License Update to the window that opens it.

    One object, as :class:`~rehuco_agent.log_link_relay.LogLinkRelay` is: the docks are built deep inside the
    documents, which have no other reason to know the catalog the dialog looks the records up in.

    :param parent: optional Qt parent.
    """

    requested = Signal(object)
    """Emitted with a :class:`LicenseUpdateRequest`."""


@lru_cache(maxsize=1)
def shared_license_update_relay() -> LicenseUpdateRelay:
    """The single relay every License dock asks for the License Update through.

    :returns: the shared relay.
    """
    return LicenseUpdateRelay()
