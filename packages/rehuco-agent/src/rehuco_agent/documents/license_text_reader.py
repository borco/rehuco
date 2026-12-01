"""Reads the text of a license picked from the License dock's presets, off the GUI thread ([[assets#licenses]],
#705)."""

import logging
import threading
from typing import Final

from PySide6.QtCore import QObject, Signal
from rehuco_core import LicenseTerms

from ..pool_relay import PoolRelay
from ..scraping.library_site import StoreOfflineError
from ..scraping.protocols import FetchError
from ..scraping.sites.fab_license_texts import FabLicenseTexts, fetch_public_json

LOG: Final = logging.getLogger(__name__)


class LicenseTextReader(QObject):
    """Reads a license's text from the address its preset states, over plain HTTP as *Refresh License* does, each read
    on a daemon thread of its own so a store that does not answer never holds up the window or quitting.

    **A text that cannot be read is logged, never shown**: the license keeps no text, which a later *Refresh License*
    fills in. A text read after the reader is gone -- its document closed meanwhile -- is dropped: it reaches the GUI
    thread through :class:`~rehuco_agent.pool_relay.PoolRelay`, never emitted on the reader, which may be deleted
    meanwhile (#733).

    :param parent: optional Qt parent.
    """

    text_read = Signal(str, str, object)
    """A text was read: the license's id, the address it was read from, and its
    :class:`~rehuco_core.LicenseTerms`. Emitted on the GUI thread."""

    def read(self, license_id: str, url: str) -> None:
        """Start reading a license's text.

        :param license_id: the license's id, handed back with the text.
        :param url: where its terms are stated.
        """
        threading.Thread(
            target=self.__read, args=(PoolRelay.instance(), license_id, url), name="license-text-reader", daemon=True
        ).start()

    def __read(self, relay: PoolRelay, license_id: str, url: str) -> None:
        """Read one text and hand it over; on the reading thread.

        :param relay: what carries the text to the GUI thread.
        :param license_id: the license's id.
        :param url: where its terms are stated.
        """
        try:
            terms = FabLicenseTexts(fetch_public_json).read_url(url)
        except (StoreOfflineError, FetchError) as error:
            LOG.warning("The text of the license %s could not be read from %s: %s", license_id, url, error)
            return
        if terms is None:
            LOG.info("No text is known for the license %s at %s.", license_id, url)
            return
        relay.post(self, self.__deliver, license_id, url, terms)

    def __deliver(self, license_id: str, url: str, terms: LicenseTerms) -> None:
        """Emit :attr:`text_read` with a text read (GUI thread).

        :param license_id: the license's id.
        :param url: where it was read from.
        :param terms: the text.
        """
        self.text_read.emit(license_id, url, terms)
