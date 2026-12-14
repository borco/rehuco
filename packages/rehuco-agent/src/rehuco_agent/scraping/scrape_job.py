"""The scrape as the app runs it: one `~rehuco_core.scraping.scrape_attempt.ScrapeAttempt` on a pool thread, its
outcome handed to the GUI thread ([[acquisition-tooling#scrape-job]]).
"""

import logging
from collections.abc import Callable
from typing import Final

from PySide6.QtCore import QObject, Signal, SignalInstance
from rehuco_core.scraping.protocols import PageFetcher, RefetchRequestedError
from rehuco_core.scraping.registry import ScraperRegistry
from rehuco_core.scraping.results import Page
from rehuco_core.scraping.scrape_attempt import ScrapeAttempt, ScrapeError
from rehuco_core.scraping.scrapers_settings import ScrapersSettings

from ..pool_relay import PoolRelay
from ..settings.scrapers_settings import shared_scrapers_settings

LOG: Final = logging.getLogger(__name__)


class ScrapeJob(ScrapeAttempt):
    """A `~rehuco_core.scraping.scrape_attempt.ScrapeAttempt` that :meth:`run` runs on a pool thread, handing its
    outcome to the GUI thread.

    **Not a `TaskJob`, and never enqueued on the app-wide `rehuco_core.TaskQueue`**
    ([[acquisition-tooling#scrape-job]]): that queue is a single worker running one job at a time,
    right for a checksum sweep or a catalog import measured in hours, wrong for an interactive fetch
    that must not wait behind one -- a `ScrapeJob` instead runs on `ScraperExecutor`'s dedicated pool,
    where several run concurrently. It carries none of `TaskJob`'s label/progress/pause/cancel/resume
    machinery, and is not something the Tasks dock ever lists -- its only visible trace is its log
    lines.

    :param url: the URL to scrape.
    :param registry: where to look up a matching scraper.
    :param page: an already-fetched page (the dropped-fragment path, [[acquisition-tooling#drag-drop-aids]]).
    :param fetcher: what fetches ``url`` when no ``page`` is given, overriding the dispatch; `None` (every caller but a
        test) dispatches on ``settings``.
    :param settings: where the browser choice and the per-scraper **Use browser** picks come from;
        `None` reads the shared, process-wide settings, the shape every caller but a test wants.
    :param relay: where the outcome goes, on the GUI thread -- the caller's one :class:`Relay`; ``None`` for a job
        that is only ever :meth:`scrape`-d, which then reports nothing.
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
        super().__init__(
            url,
            registry,
            settings=settings if settings is not None else shared_scrapers_settings(),
            page=page,
            fetcher=fetcher,
        )
        self.__relay: Final = relay
        # taken here, on the GUI thread, where every caller that has a relay builds its jobs
        self.__pool_relay: Final = PoolRelay.instance() if relay is not None else None

    class Relay(QObject):
        """Carries finished scrapes' outcomes across the thread boundary, for every job one caller runs (#529).

        **One per caller, for the caller's lifetime**, built once and parented to it -- never one per job. A
        `QObject` per job would either stay on its caller until the document closed, one per scrape -- a leak
        in an app that runs for days -- or be deleted once it had relayed, which corrupts the heap under
        PySide 6.11. A plain Python job owning no `QObject` is freed wherever its last reference goes.

        Its signals fire on the GUI thread, whatever kind of object connects to them: the job posts its outcome
        through :class:`~rehuco_agent.pool_relay.PoolRelay`, which emits it there only while this relay still stands
        -- the job never emits on it from the worker thread, where its document may be deleting it meanwhile (#733).
        Every signal carries the job first, so a caller with several in flight tells their outcomes apart.

        :param parent: the caller.
        """

        result_ready = Signal(object, object)
        """Fires on the GUI thread with the job and its scraped `ScrapeResult`, exactly once per job, only on
        success; the job's ``publisher`` and ``page_url`` are set before it is emitted.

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
        (`~rehuco_core.scraping.protocols.RefetchRequestedError`) -- carrying the request with its ``url`` and
        ``delay`` already filled in. Scheduling the next attempt, and capping how many there are
        (`~rehuco_core.scraping.scrape_attempt.MAX_REFETCHES`), is the caller's job: a job is one attempt and never
        waits."""

    def run(self) -> None:
        """Do the work: resolve, fetch, parse, validate, emit.

        Runs on whatever thread `ScraperExecutor` hands it to. Touches no widget directly -- the outcome
        crosses back to the GUI thread through :class:`~rehuco_agent.pool_relay.PoolRelay`.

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
            self.__deliver(lambda relay: relay.result_ready, self.scrape())
        except RefetchRequestedError as request:
            LOG.info("%s; a re-fetch of %s was requested.", request.message, request.url)
            self.__deliver(lambda relay: relay.refetch_requested, request)
        except ScrapeError as error:
            # no record here: the failure is the document's banner, whose strip writes it in the same words, and
            # `ScrapeActions` writes it itself when no banner will show it (#709); nobody will show it when its
            # document closed meanwhile, so it is written then, about that document
            message = str(error)
            self.__deliver(lambda relay: relay.failed, error, orphaned=lambda: LOG.warning("%s", message))
        except Exception as error:  # pylint: disable=broad-exception-caught
            LOG.exception("Scraping %s failed.", self.url)
            self.__deliver(lambda relay: relay.failed, ScrapeError(f"Scraping {self.url} failed: {error}"))

    def __deliver(
        self,
        pick: Callable[[ScrapeJob.Relay], SignalInstance],
        payload: object,
        orphaned: Callable[[], None] | None = None,
    ) -> None:
        """Post ``payload`` to the GUI thread, for one of the relay's signals with this job -- nothing for a job whose
        relay went with its document while the job ran (a document closed mid-scrape lets the attempt finish,
        `ScrapeActions.detach`), and nothing for a job given no relay: their outcome is nobody's.

        :param pick: which of the relay's signals to emit.
        :param payload: what the signal carries after the job.
        :param orphaned: what to do instead when nobody is there, if anything.
        """
        if self.__relay is None or self.__pool_relay is None:
            if orphaned is not None:
                orphaned()
            return
        self.__pool_relay.post(self.__relay, self.__emit, self.__relay, pick, payload, orphaned=orphaned)

    def __emit(
        self, relay: ScrapeJob.Relay, pick: Callable[[ScrapeJob.Relay], SignalInstance], payload: object
    ) -> None:
        """Emit one of the relay's signals with this job and ``payload`` (GUI thread, the relay still there).

        :param relay: the relay.
        :param pick: which of its signals.
        :param payload: what it carries after the job.
        """
        pick(relay).emit(self, payload)
