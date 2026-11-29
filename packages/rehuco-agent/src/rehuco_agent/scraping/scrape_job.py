"""The scrape itself: fetch, dispatch, parse, hand the result to the GUI thread
([[acquisition-tooling#scrape-job]]).
"""

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Final
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, Qt, Signal, SignalInstance
from requests import RequestException

from ..settings.scrapers_settings import ScrapersSettings, shared_scrapers_settings
from .browser_fetcher import BrowserPageFetcher
from .http_fetcher import HttpPageFetcher
from .protocols import (
    FetchError,
    FetchingScraper,
    LoginRequiredError,
    PageFetcher,
    PageGoneError,
    RefetchRequestedError,
    SiteScraper,
)
from .registry import ScraperRegistry
from .results import InvalidScrapeResultError, Page, ScrapeResult

LOG: Final = logging.getLogger(__name__)

MAX_REFETCHES: Final = 9
"""How many re-fetches one scrape may ask for (`~.protocols.RefetchRequestedError`), so a scrape makes at
most ``MAX_REFETCHES + 1`` attempts. Past it, the last request's reason becomes an ordinary failure
(:data:`REFETCH_GAVE_UP_MESSAGE`)."""

DEFAULT_REFETCH_DELAY: Final = (5.0, 10.0)
"""The ``(min, max)`` seconds the *first* re-fetch waits when its `~.protocols.RefetchRequestedError` names
no range of its own -- drawn at random rather than a fixed beat a rate limiter could lock onto. Each
later re-fetch waits longer (:func:`refetch_delay`)."""

REFETCH_COUNTDOWN_MESSAGE: Final = "{message} — trying {url} in {seconds} s (attempt {attempt} of {attempts})"
"""What a scrape waiting to re-fetch says on the ``--scrape`` CLI's stderr; the document's banner says it in two
parts, the seconds apart (`~rehuco_agent.documents.scrape_actions.REFETCH_WAITING_MESSAGE`, #709)."""

REFETCH_GAVE_UP_MESSAGE: Final = "{message} — gave up after {count} failed fetches"
"""The failure a scrape ends with once all ``MAX_REFETCHES + 1`` of its attempts were refused -- counted
as fetches, the first included, since that is what the user saw fail."""


def refetch_delay(delay: tuple[float, float], refetch: int, choose: Callable[[float, float], float]) -> float:
    """The pause before a scrape's ``refetch``-th re-fetch: a draw from ``delay``, times ``refetch`` -- one
    draw's worth before the first, two before the second, and so on. A site still refusing after one short
    wait is more likely to need a longer one than the same one again (#369).

    One rule for every loop that schedules attempts -- the document's `ScrapeActions` and the
    ``--scrape`` CLI alike.

    :param delay: the ``(min, max)`` range the request named, already normalized by :meth:`ScrapeJob.scrape`.
    :param refetch: which re-fetch this is, ``1`` for the first.
    :param choose: draws a value from a ``(min, max)`` range -- `random.uniform`, or a test's stand-in.
    :returns: the pause, in seconds.
    """
    low, high = delay
    return refetch * choose(low, high)


class ScrapeError(Exception):
    """A scrape could not produce a result -- no scraper matched, the fetch failed, or the scraper's
    own result failed `~.results.SCRAPE_RESULT_SCHEMA`.

    Raised by `ScrapeJob.scrape`, the synchronous half both `ScrapeJob.run` (which hands it to its relay's
    :attr:`~ScrapeJob.Relay.failed` instead of letting it escape a pool thread, the document's banner writing it to the
    log, #709) and the ``--scrape`` CLI (which prints it and exits 1) consume."""


class NoScraperError(ScrapeError):
    """No scraper matches the URL's host -- the one refusal that means a script is missing rather than
    broken, so a drop reports it by host ([[acquisition-tooling#drag-drop-aids]]) in the same words the
    ``--scrape`` CLI prints.

    :param url: the URL nothing matched.
    """

    def __init__(self, url: str) -> None:
        self.host: Final = urlsplit(url).hostname or url
        super().__init__(f"No scraper matches {self.host} ({url}).")


class LoginRequiredScrapeError(ScrapeError):
    """The fetched page was a login wall ([[acquisition-tooling#browser-persona]]) -- raised as
    `~.protocols.LoginRequiredError` by a scraper's own parsing, or by `~.http_fetcher.HttpPageFetcher`
    on a ``401``/``403``.

    :param label: the scraper that hit the login wall.
    :param host: the host that needs a login.
    """

    def __init__(self, label: str, host: str) -> None:
        super().__init__(f"{label} needs a login: open the browser from Settings ▸ Scrapers and log in to {host}.")


class ScrapeJob:  # pylint: disable=too-many-instance-attributes
    """Fetches one page (or takes an already-fetched one), dispatches it to a matching scraper, and
    hands the result to the GUI thread.

    **Not a `TaskJob`, and never enqueued on the app-wide `rehuco_core.TaskQueue`**
    ([[acquisition-tooling#scrape-job]]): that queue is a single worker running one job at a time,
    right for a checksum sweep or a catalog import measured in hours, wrong for an interactive fetch
    that must not wait behind one -- a `ScrapeJob` instead runs on `ScraperExecutor`'s dedicated pool,
    where several run concurrently. It carries none of `TaskJob`'s label/progress/pause/cancel/resume
    machinery, and is not something the Tasks dock ever lists -- its only visible trace is its log
    lines.

    Constructed for one specific `url`, not for a document: dispatch is purely host-based
    (`ScraperRegistry.find`) and picking out what a result's fields mean for a particular open
    document happens where the result is applied, not here -- so this class carries no resource-type
    argument and no document identity at all.

    :param url: the URL to scrape.
    :param registry: where to look up a matching scraper.
    :param page: an already-fetched page (the dropped-fragment path,
        [[acquisition-tooling#drag-drop-aids]]) -- when given, no fetcher is ever called.
    :param fetcher: what fetches ``url`` when no ``page`` is given, overriding the dispatch below --
        `None` (every caller but a test) resolves one from `settings` instead:
        `~.http_fetcher.HttpPageFetcher` unless the matching scraper needs the browser
        ([[acquisition-tooling#browser-persona]]), in which case `~.browser_fetcher.BrowserPageFetcher`.
    :param settings: where the browser choice and the per-scraper **Use browser** picks come from;
        `None` reads the shared, process-wide settings, the shape every caller but a test wants.
    :param relay: where the outcome goes, on the GUI thread -- the caller's one :class:`Relay`; ``None`` for a job
        that is only ever :meth:`scrape`-d (the ``--scrape`` CLI), which then reports nothing.
    """

    def __init__(  # pylint: disable=too-many-arguments
        self,
        url: str,
        registry: ScraperRegistry,
        *,
        page: Page | None = None,
        fetcher: PageFetcher | None = None,
        settings: ScrapersSettings | None = None,
        relay: ScrapeJob.Relay | None = None,
    ) -> None:
        self.__url: Final = url
        self.__registry: Final = registry
        self.__page: Final = page
        self.__forced_fetcher: Final = fetcher
        self.__settings: Final = settings if settings is not None else shared_scrapers_settings()
        self.__relay: Final = relay
        self.__publisher: str | None = None
        self.__page_url: str | None = None
        self.__browser_fetcher: BrowserPageFetcher | None = None

    class Relay(QObject):
        """Carries finished scrapes' outcomes across the thread boundary, for every job one caller runs (#529).

        **One per caller, for the caller's lifetime**, built once and parented to it -- never one per job. A
        `QObject` per job would either stay on its caller until the document closed, one per scrape -- a leak
        in an app that runs for days -- or be deleted once it had relayed, which corrupts the heap under
        PySide 6.11. A plain Python job owning no `QObject` is freed wherever its last reference goes.

        Three pairs of signals rather than three: :attr:`scraped`/:attr:`failure`/:attr:`refetch` fire on
        whichever thread the scrape ran on and are each connected, with an explicit
        `Qt.ConnectionType.QueuedConnection`, to a method of this object that re-emits
        :attr:`result_ready`/:attr:`failed`/:attr:`refetch_requested` -- so those always fire on the GUI
        thread, whatever kind of object connects to them (a plain callable included, which
        `AutoConnection` would run on the worker thread instead). Every signal carries the job first, so a
        caller with several in flight tells their outcomes apart.

        :param parent: the caller.
        """

        scraped = Signal(object, object)
        """Fires with the job and its `ScrapeResult`, on the worker thread. Not for callers outside `ScrapeJob`."""

        failure = Signal(object, object)
        """Fires with the job and its `ScrapeError`, on the worker thread. Not for callers outside `ScrapeJob`."""

        refetch = Signal(object, object)
        """Fires with the job and its normalized `~.protocols.RefetchRequestedError`, on the worker thread. Not
        for callers outside `ScrapeJob`."""

        result_ready = Signal(object, object)
        """Fires on the GUI thread with the job and its scraped `ScrapeResult`, exactly once per job, only on
        success.

        Never fires when no scraper matched, when the fetch failed or landed on a login wall, or when the
        scraper's own result failed the scrape-result schema -- each of those is :attr:`failed` instead
        (:meth:`ScrapeJob.scrape` raises `ScrapeError` for all, :meth:`ScrapeJob.run` catches it).
        Applying the result to an editor, and discarding it if the document has since closed or been renamed,
        is the caller's job."""

        failed = Signal(object, object)
        """Fires on the GUI thread with the job and its `ScrapeError`, exactly once per job, whenever neither
        :attr:`result_ready` nor :attr:`refetch_requested` does -- no scraper matched, the fetch failed or
        landed on a login wall, or the result failed the scrape-result schema. A refusal is written to the log by
        whoever shows it -- the document's banner, whose record it becomes (#709) -- and an unexpected exception is
        also logged with its traceback by :meth:`ScrapeJob.run`."""

        refetch_requested = Signal(object, object)
        """Fires on the GUI thread with the job, exactly once, when its scraper asked for the page again
        (`~.protocols.RefetchRequestedError`) -- carrying the request with its ``url`` and ``delay`` already
        filled in. Scheduling the next attempt, and capping how many there are (:data:`MAX_REFETCHES`), is
        the caller's job: a job is one attempt and never waits."""

        def __init__(self, parent: QObject | None = None) -> None:
            super().__init__(parent)
            self.scraped.connect(self.__relay_result, Qt.ConnectionType.QueuedConnection)
            self.failure.connect(self.__relay_failure, Qt.ConnectionType.QueuedConnection)
            self.refetch.connect(self.__relay_refetch, Qt.ConnectionType.QueuedConnection)

        def __relay_result(self, job: object, result: object) -> None:
            """Re-emit :attr:`result_ready`, on the GUI thread by construction of the connection above.

            :param job: the job that scraped.
            :param result: the `ScrapeResult` :attr:`scraped` carried.
            """
            self.result_ready.emit(job, result)

        def __relay_failure(self, job: object, error: object) -> None:
            """Re-emit :attr:`failed`, on the GUI thread by construction of the connection above.

            :param job: the job that failed.
            :param error: the `ScrapeError` :attr:`failure` carried.
            """
            self.failed.emit(job, error)

        def __relay_refetch(self, job: object, request: object) -> None:
            """Re-emit :attr:`refetch_requested`, on the GUI thread by construction of the connection above.

            :param job: the job that asked.
            :param request: the `~.protocols.RefetchRequestedError` :attr:`refetch` carried.
            """
            self.refetch_requested.emit(job, request)

    @property
    def publisher(self) -> str | None:
        """The publisher of the scraper that produced the result, after any redirect -- `None` until
        :meth:`scrape` has resolved one. Read after the relay's ``result_ready`` fires; both are set before
        it is emitted."""
        return self.__publisher

    @property
    def page_url(self) -> str | None:
        """The URL of the page actually read -- the dropped fragment's URL, or the fetch's
        `~.results.Page.final_url` -- `None` until :meth:`scrape` has resolved one. Read after the relay's
        ``result_ready`` fires; both are set before it is emitted."""
        return self.__page_url

    def run(self) -> None:
        """Do the work: resolve, fetch, parse, validate, emit.

        Runs on whatever thread `ScraperExecutor` hands it to. Touches no widget directly -- the outcome
        crosses back to the GUI thread through the relay's queued connections.

        The blanket catch is the point rather than a shortcut, the same one `BackgroundMeasurement`
        makes: `matches` and `scrape_page` are user-written code, an exception escaping a pool thread
        is printed by the pool and reaches no log dock, and the document's log is the one place a
        broken script can be diagnosed from. A `ScrapeError` -- an expected refusal or a bad result --
        is left to the document's banner, whose record it becomes, rather than logged with a traceback;
        anything else still gets `LOG.exception`
        and is wrapped as a `ScrapeError` before reaching the relay's ``failed``. A re-fetch request is
        neither: it is logged as information and reaches its ``refetch_requested``.
        """
        try:
            self.__deliver(lambda relay: relay.scraped, self.scrape())
        except RefetchRequestedError as request:
            LOG.info("%s; a re-fetch of %s was requested.", request.message, request.url)
            self.__deliver(lambda relay: relay.refetch, request)
        except ScrapeError as error:
            # no record here: the failure is the document's banner, whose strip writes it in the same words, and
            # `ScrapeActions` writes it itself when no banner will show it (#709)
            if not self.__deliver(lambda relay: relay.failure, error):
                # nobody will show it -- its document closed meanwhile -- so it is written here, about that document
                LOG.warning("%s", error)
        except Exception as error:  # pylint: disable=broad-exception-caught
            LOG.exception("Scraping %s failed.", self.__url)
            self.__deliver(lambda relay: relay.failure, ScrapeError(f"Scraping {self.__url} failed: {error}"))

    def __deliver(self, pick: Callable[[ScrapeJob.Relay], SignalInstance], payload: object) -> bool:
        """Send ``payload`` to the GUI thread through one of the relay's worker-side signals, with this job --
        nothing for a job given no relay, and nothing for one whose relay went with its document while the job ran:
        a document closed mid-scrape lets the attempt finish (`ScrapeActions.detach`), and its outcome is nobody's.

        :param pick: which of the relay's signals to emit.
        :param payload: what the signal carries after the job.
        :returns: whether it was sent.
        """
        if self.__relay is None:
            return False
        try:
            pick(self.__relay).emit(self, payload)
        except RuntimeError:  # the relay was deleted with its document while the scrape ran
            return False
        return True

    def scrape(self) -> ScrapeResult:
        """Resolve, refuse or fetch, re-resolve a redirect, parse, validate -- the synchronous half of
        :meth:`run`, and what the ``--scrape`` CLI calls directly.

        A `~.protocols.FetchingScraper` is not handed a page: it is called with this job's fetcher and fetches
        what it needs, and its :attr:`page_url` is the URL dropped (#701).

        Also resolves :attr:`publisher` and :attr:`page_url`, set before returning.

        :returns: the scraper's result, validated against `~.results.SCRAPE_RESULT_SCHEMA`
            (`~.results.ScrapeResult.coerce`).
        :raises ScrapeError: no scraper matches, the fetch failed, the fetch landed on a login wall, the
            page came back with an error status its scraper did not ask to re-fetch, the scraper found its
            item no longer public, or the result failed the schema.
        :raises RefetchRequestedError: the scraper asked for the page again -- normalized, so its ``url``
            (this job's own URL for a plain retry) and ``delay`` (:data:`DEFAULT_REFETCH_DELAY`) are both
            set.
        """
        try:
            return self.__scrape()
        finally:
            self.__close_browser()

    def __close_browser(self) -> None:
        """Quit the browser session this scrape fetched with, if it started one, however the scrape ended."""
        fetcher, self.__browser_fetcher = self.__browser_fetcher, None
        if fetcher is not None:
            fetcher.close()

    def __scrape(self) -> ScrapeResult:
        """What :meth:`scrape` does while its browser session, if any, is open; raises what it raises.

        :returns: the validated result.
        """
        scraper = self.__registry.find(self.__url)
        if scraper is None:
            raise NoScraperError(self.__url)
        if isinstance(scraper, FetchingScraper):
            raw_result, page_url = self.__scrape_url(scraper), self.__url
        else:
            scraper, raw_result, page_url = self.__scrape_fetched(scraper)
        try:
            result = ScrapeResult.coerce(raw_result)
        except InvalidScrapeResultError as error:
            raise ScrapeError(f"{scraper.label} returned an invalid result for {self.__url}: {error}") from error
        self.__publisher = scraper.publisher
        self.__page_url = page_url
        return result

    def __scrape_url(self, scraper: FetchingScraper) -> object:
        """Let a scraper that downloads for itself read the item, with the fetcher this scrape resolves for it.

        A dropped fragment is not used: such a scraper asks for what it needs.

        :param scraper: the scraper.
        :returns: what it returned, not yet validated.
        :raises ScrapeError: a fetch it made failed, the item is gone, or a login wall stopped it.
        :raises RefetchRequestedError: it asked for the scrape again, normalized.
        """
        fetcher = self.__fetcher_for(scraper)
        with self.__translated(scraper, self.__url):
            try:
                return scraper.scrape_url(self.__url, fetcher)
            except (RequestException, FetchError) as error:
                raise ScrapeError(f"Could not fetch {self.__url}: {error}") from error

    def __scrape_fetched(self, scraper: SiteScraper) -> tuple[SiteScraper, object, str]:
        """Fetch the page, re-resolve a redirect, and let the scraper parse it.

        :param scraper: the scraper the URL dispatched to.
        :returns: the scraper that parsed -- the redirect's, when the page landed on another one -- what it
            returned, not yet validated, and the URL actually read.
        :raises ScrapeError: the fetch failed, a login wall stopped it, or the page was an error status the
            scraper did not ask to re-fetch.
        :raises RefetchRequestedError: the scraper asked for the page again, normalized.
        """
        page = self.__page if self.__page is not None else self.__fetch(self.__url, scraper)
        if page.final_url != self.__url:
            redirected = self.__registry.find(page.final_url)
            if redirected is not None:
                needs_refetch = (
                    self.__page is None
                    and self.__forced_fetcher is None
                    and self.__settings.uses_browser(redirected)
                    and not self.__settings.uses_browser(scraper)
                )
                if needs_refetch:
                    # the redirect landed on a scraper the original one wouldn't have needed the
                    # browser for -- re-fetch through it rather than handing over an HTTP-fetched page
                    page = self.__fetch(page.final_url, redirected)
                scraper = redirected
        with self.__translated(scraper, page.final_url):
            raw_result = scraper.scrape_page(page)
        if page.status is not None and page.status >= 400:
            # the fetcher hands a transient error page over for the scraper to read; one that parsed it
            # anyway, rather than asking again, fails exactly the way the fetch used to on its own
            raise ScrapeError(f"Could not fetch {page.url}: HTTP {page.status}")
        return scraper, raw_result, page.final_url

    @contextmanager
    def __translated(self, scraper: SiteScraper, url: str) -> Iterator[None]:
        """Turn what a scraper raises on purpose into what this job reports.

        :param scraper: the scraper that runs inside.
        :param url: the address a login wall is reported for.
        :raises LoginRequiredScrapeError: the scraper found a login wall.
        :raises RefetchRequestedError: the scraper asked again -- this job's own URL for a plain retry, and
            :data:`DEFAULT_REFETCH_DELAY` when it named no pause.
        :raises ScrapeError: the scraper found its item no longer public, with the scraper's own sentence.
        """
        try:
            yield
        except LoginRequiredError as error:
            raise LoginRequiredScrapeError(scraper.label, urlsplit(url).hostname or url) from error
        except RefetchRequestedError as request:
            raise RefetchRequestedError(
                request.message,
                url=request.url if request.url is not None else self.__url,
                delay=request.delay if request.delay is not None else DEFAULT_REFETCH_DELAY,
            ) from request
        except PageGoneError as error:
            raise ScrapeError(str(error)) from error

    def __fetch(self, url: str, scraper: object) -> Page:
        """Fetch ``url`` with the fetcher ``scraper`` dispatches to, wrapping a failure as a
        `ScrapeError` rather than letting it crash the pool thread.

        :param url: the address to fetch.
        :param scraper: the scraper this fetch is for -- decides HTTP vs. the persona browser.
        :returns: the fetched page.
        :raises ScrapeError: the fetch failed, or landed on a login wall.
        """
        fetcher = self.__fetcher_for(scraper)
        try:
            return fetcher.fetch(url)
        except LoginRequiredError as error:
            raise LoginRequiredScrapeError(
                getattr(scraper, "label", "The scraper"), urlsplit(url).hostname or url
            ) from error
        except (RequestException, FetchError) as error:
            raise ScrapeError(f"Could not fetch {url}: {error}") from error

    def __fetcher_for(self, scraper: object) -> PageFetcher:
        """The fetcher this scrape uses for ``scraper``: the injected override, or dispatch on
        `~rehuco_agent.settings.scrapers_settings.ScrapersSettings.uses_browser`. A scrape asks for a browser fetcher
        once at most -- for its scraper, or for the one a redirect landed on when the first fetch was plain HTTP -- so
        every page it loads through the browser is loaded in one session, closed when the scrape ends.

        :param scraper: the scraper the fetch is for.
        :returns: the fetcher to use.
        """
        if self.__forced_fetcher is not None:
            return self.__forced_fetcher
        if self.__settings.uses_browser(scraper):
            self.__browser_fetcher = BrowserPageFetcher(self.__settings)
            return self.__browser_fetcher
        return HttpPageFetcher()
