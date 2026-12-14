"""The persona browser's actions run off the GUI thread, for the Scrapers settings page and the library wizard
([[acquisition-tooling#browser-persona]])."""

from collections.abc import Callable

from PySide6.QtCore import QObject, QThreadPool, Signal
from rehuco_core.scraping.protocols import FetchError

from ..pool_relay import PoolRelay


class PersonaAction(QObject):
    """Runs one action against the persona browser -- opening it for login, or resetting it -- on a
    pooled worker thread, so neither can freeze the Scrapers settings page (#278). Resetting can take a
    few seconds: it may have to wait out a still-open login window before it can delete the profile.

    The same shape as `rehuco_agent.fields.background_measurement.BackgroundMeasurement`: :meth:`start`
    fires the work off, and :attr:`finished` reports back, emitted on the GUI thread through the application's
    `~rehuco_agent.pool_relay.PoolRelay` -- never by the worker on this object, which the page may be deleting.

    Runs on `QThreadPool.globalInstance()`, not `~.scraper_executor.ScraperExecutor`'s dedicated pool:
    a settings-page action, not a scrape, that should neither compete with that pool's four-scrape
    budget nor be capped by it.
    """

    finished = Signal(object)
    """Fires once ``action`` returns, with `None` on success or its exception's message on failure."""

    def start(self, action: Callable[[], None]) -> None:
        """Run ``action``, off the calling thread.

        :param action: the persona call to make -- `~rehuco_core.scraping.browser_fetcher.PersonaBrowser.open_for_login`
            or `~rehuco_core.scraping.browser_fetcher.PersonaBrowser.reset`, both already bound to their arguments.
        """
        relay = PoolRelay.instance()
        QThreadPool.globalInstance().start(lambda: self.__run(relay, action))

    def __run(self, relay: PoolRelay, action: Callable[[], None]) -> None:
        """Do the work -- runs on the pool thread `start` handed it to -- and answer through ``relay``.

        :param relay: the application's relay.
        :param action: the persona call to make.
        """
        try:
            action()
        except (FetchError, OSError) as error:
            relay.post(self, self.__deliver, str(error))
        else:
            relay.post(self, self.__deliver, None)

    def __deliver(self, message: str | None) -> None:
        """Emit :attr:`finished` (GUI thread).

        :param message: ``None`` on success, the failure's message otherwise.
        """
        self.finished.emit(message)
