"""Reads the text of a license off the GUI thread: for a preset picked in the License dock, and for a comparison of a
saved text with the store's ([[assets#licenses]], #705, #722)."""

import logging
import threading
from typing import Final

from PySide6.QtCore import QObject, Signal
from rehuco_core.scraping.library_site import StoreLicenseText, StoreOfflineError
from rehuco_core.scraping.protocols import FetchError
from rehuco_core.scraping.sites.fab_license_texts import FabLicenseTexts, fetch_public_json

from ..pool_relay import PoolRelay

LOG: Final = logging.getLogger(__name__)


class LicenseTextReader(QObject):
    """Reads a license's text from the address its preset states, over plain HTTP as *Refresh License* does, each read
    on a daemon thread of its own so a store that does not answer never holds up the window or quitting.

    **A text that cannot be read is logged** and announced by :attr:`read_failed`, which the License dock's list
    leaves unheard -- the license keeps no text, which a later *Refresh License* fills in -- and a comparison shows
    (#722). A text read after the reader is gone -- its document or its comparison closed meanwhile -- is dropped: it
    reaches the GUI thread through :class:`~rehuco_agent.pool_relay.PoolRelay`, never emitted on the reader, which may
    be deleted meanwhile (#733).

    :param parent: optional Qt parent.
    """

    text_read = Signal(str, str, object)
    """A text was read: the license's id, the address it was read from, and its
    :class:`~rehuco_core.scraping.library_site.StoreLicenseText`, the hash of the store's text with it. Emitted on the
    GUI thread."""

    read_failed = Signal(str, str, str)
    """No text could be read: the license's id, the address asked, and why, as a sentence. Emitted on the GUI
    thread."""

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
            read = FabLicenseTexts(fetch_public_json).read_url(url)
        except (StoreOfflineError, FetchError) as error:
            LOG.warning("The text of the license %s could not be read from %s: %s", license_id, url, error)
            relay.post(self, self.__fail, license_id, url, str(error))
            return
        # any other error is a bug, logged with its stack; still answered, or a comparison waits for it forever
        except Exception as error:  # pylint: disable=broad-exception-caught
            LOG.exception("The text of the license %s could not be read from %s.", license_id, url)
            relay.post(self, self.__fail, license_id, url, f"The text could not be read from {url}: {error}")
            return
        if read is None:
            LOG.info("No text is known for the license %s at %s.", license_id, url)
            relay.post(self, self.__fail, license_id, url, f"No text is known at {url}.")
            return
        relay.post(self, self.__deliver, license_id, url, read)

    def __deliver(self, license_id: str, url: str, read: StoreLicenseText) -> None:
        """Emit :attr:`text_read` with a text read (GUI thread).

        :param license_id: the license's id.
        :param url: where it was read from.
        :param read: the text and its hash.
        """
        self.text_read.emit(license_id, url, read)

    def __fail(self, license_id: str, url: str, reason: str) -> None:
        """Emit :attr:`read_failed` for a text that could not be read (GUI thread).

        :param license_id: the license's id.
        :param url: the address asked.
        :param reason: why.
        """
        self.read_failed.emit(license_id, url, reason)
