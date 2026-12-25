"""The persona browser's actions run off the GUI thread, for the Scrapers settings page, the library wizard and the
main toolbar ([[acquisition-tooling#browser-persona]])."""

from collections.abc import Callable

from PySide6.QtCore import QObject, QThreadPool, Signal
from rehuco_core.scraping.browser_fetcher import shared_persona_browser
from rehuco_core.scraping.protocols import FetchError
from rehuco_core.scraping.scrapers_settings import Browser

from ..pool_relay import PoolRelay
from ..settings.scrapers_settings import shared_scrapers_settings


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

    def open_for_login(self, browser: Browser, url: str | None = None) -> None:
        """Open ``browser``'s persona for the user to log in by hand, off the calling thread -- what every **Open the
        browser** of the app does.

        :param browser: which browser's persona to open.
        :param url: a page to open in it, or `None` for none in particular.
        """
        folder = shared_scrapers_settings().persona_folder(browser)
        persona = shared_persona_browser()
        self.start(lambda: persona.open_for_login(browser, folder, url))

    def reset(self, browser: Browser) -> None:
        """Delete ``browser``'s persona, logging it out of every site, off the calling thread.

        :param browser: which browser's persona to delete.
        """
        folder = shared_scrapers_settings().persona_folder(browser)
        persona = shared_persona_browser()
        self.start(lambda: persona.reset(browser, folder))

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
