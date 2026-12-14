"""A URL dropped on the Main Editor dock, queued and applied as a reviewable field edit
([[acquisition-tooling#drag-drop-aids]], #272).

**Not the app-wide task queue.** A scrape runs on `~rehuco_agent.scraping.scraper_executor.ScraperExecutor`'s
own pool, submitted under this document's log scope so its fetch and parse are readable alongside the
app-wide log ([[acquisition-tooling#scrape-job]]).

**A result is applied only on the GUI thread, and only if the document is still open at the same path**
([[acquisition-tooling#scrape-job]]): a document closed or renamed while its page was being fetched simply
discards the result, logged under the scope it was submitted in.

**Every attempt is a scheduled attempt** (#368): a drop schedules its first attempt with no delay, and a
scraper asking for the page again (`~rehuco_core.scraping.protocols.RefetchRequestedError`) schedules the
next one after a pause, on a single-shot `QTimer` here -- never a sleep on a pool worker, which would hold
one of its few slots for nothing.
"""

import logging
import math
import random
import time
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Final, cast

from borco_core.logging import LogScope
from borco_pyside.widgets import MessageBannerSeverity
from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QAction
from rehuco_core import AssetLicense, LicenseTerms
from rehuco_core.scraping.protocols import PageFetcher, RefetchRequestedError
from rehuco_core.scraping.registry import ScraperRegistry
from rehuco_core.scraping.results import Page, ScrapeResult
from rehuco_core.scraping.scrape_application import ScrapeApplication, ScrapeTarget
from rehuco_core.scraping.scrape_attempt import MAX_REFETCHES, REFETCH_GAVE_UP_MESSAGE, refetch_delay

from ..logged_banner import Notice
from ..scraping.scrape_job import ScrapeJob
from ..scraping.scraper_executor import ScraperExecutor, shared_scraper_executor
from ..scraping.shared_registry import shared_scraper_registry
from ..scraping.url_drop import UrlDrop
from .document_fields import declared_field_names
from .image_downloads import ImageDownloads
from .rehu_document_model import RehuDocumentModel

LOG: Final = logging.getLogger(__name__)

BUSY_MESSAGE: Final = "Scraping {url}…"
"""What the banner says while a drop's first attempt is in flight -- and its record, the one line saying the scrape
started, written by the banner's strip (#709)."""

BUSY_ATTEMPT_MESSAGE: Final = "Scraping {url} (attempt {attempt} of {attempts})…"
""":data:`BUSY_MESSAGE` for a later attempt, a re-fetch in flight."""

CANCEL_TEXT: Final = "Cancel"
"""The label of a waiting re-fetch's banner action."""

REFETCH_WAITING_MESSAGE: Final = "{message} — trying {url} (attempt {attempt} of {attempts})"
"""What a scrape waiting to re-fetch says on the document's banner -- and in its record, once per attempt (#709)."""

REFETCH_COUNTDOWN: Final = "in {seconds} s"
"""The banner's live part under :data:`REFETCH_WAITING_MESSAGE`: re-said every second, never logged (#709)."""

COUNTDOWN_TICK_MS: Final = 1000
"""How often a waiting re-fetch's countdown is re-said, so it reads down a second at a time."""


class ScrapeActions(QObject):  # pylint: disable=too-many-instance-attributes
    """One document's scrape-on-drop: submits a `ScrapeJob` for a dropped `UrlDrop`, and applies its
    result as an ordinary dirty edit once it lands ([[acquisition-tooling#drag-drop-aids]]).

    **Applying a result never re-checks a value.** `ScrapeJob.scrape` already validated the whole result
    against the scrape-result schema before `result_ready` fired ([[acquisition-tooling#scraper-protocols]]),
    so this class only decides *which* fields this document's active type declares -- a field the result
    carries that the type does not is skipped, logged, never written.

    **Images go through `.ImageDownloads`** (#73), the same seam a URL dropped directly on the images
    sub-dock uses: this class only hands over each `~rehuco_core.scraping.results.ScrapedImage`'s URL,
    referrer and slot, and never touches a file itself.

    **A result's license texts are held, not written** (#703, [[assets#licenses]]): each license the record has no
    text for takes the one the result carries, a dirty edit like the fields, and the record's Save writes it; one
    holding a text is checked against the store's, and flagged when it changed (#724).

    **A re-fetch waits here, visibly** (#368): while one is pending, its banner row counts down to the
    next attempt and carries a **Cancel** action. At most
    `~rehuco_core.scraping.scrape_attempt.MAX_REFETCHES` are made per drop; after that, the last request's
    reason becomes the drop's failure row. A waiting re-fetch is also
    dropped when the document closes (:meth:`detach`) or its path changes.

    :param model: the document these actions are about.
    :param image_downloads: where a result's images are handed off.
    :param registry: where to look up a matching scraper; `None` uses the shared, process-wide instance.
    :param executor: what runs the scrape; `None` uses the shared, process-wide instance.
    :param fetcher: what fetches a URL drop's page when it carries no fragment; `None` uses
        `~.scrape_job.ScrapeJob`'s own default (`~rehuco_core.scraping.http_fetcher.HttpPageFetcher`) --
        a real network fetch. Overridable for tests, the same reason `ScrapeJob` itself takes one.
    :param choose_delay: draws from a re-fetch's ``(min, max)`` range, which
        `~rehuco_core.scraping.scrape_attempt.refetch_delay` scales by how many re-fetches came before; `None`
        uses `random.uniform`. Overridable so a test never really waits.
    :param clock: a monotonic clock in seconds, what a countdown is measured against; `None` uses
        `time.monotonic`. Overridable so a test can read the countdown at a moment of its choosing.
    :param parent: optional Qt parent.
    """

    changed = Signal()
    """Fires when :attr:`notice` may have changed -- what the document's banner rebuilds on."""

    class Chain:  # pylint: disable=too-many-instance-attributes,too-few-public-methods
        """One drop's attempts, from its first fetch to its outcome.

        Nested rather than module-level: nothing outside `ScrapeActions` has a reason to build one.

        :param owner: the Qt parent of the chain's timer and action.
        :param path: the document's path when the drop was submitted.
        :param url: the URL the first attempt scrapes.
        :param page: the dropped fragment, handed to the first attempt only -- a re-fetch always fetches.
        """

        def __init__(self, owner: QObject, path: Path, url: str, page: Page | None) -> None:
            self.path: Final = path
            self.url = url
            self.page = page
            self.attempt = 1
            self.message = ""
            self.job: ScrapeJob | None = None
            """The attempt in flight -- what an arriving outcome is matched by (`__chain_of`). `None` while
            the next attempt is only scheduled."""
            self.deadline: float | None = None
            """When a waiting re-fetch launches, on the owner's clock; `None` while nothing is waiting."""
            self.timer: Final = QTimer(owner)
            self.timer.setSingleShot(True)
            self.cancel_action: Final = QAction(CANCEL_TEXT, owner)

        def dispose(self) -> None:
            """Stop the timer and release the chain's Qt objects."""
            self.timer.stop()
            self.timer.deleteLater()
            self.cancel_action.deleteLater()

    def __init__(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        model: RehuDocumentModel,
        image_downloads: ImageDownloads,
        registry: ScraperRegistry | None = None,
        executor: ScraperExecutor | None = None,
        fetcher: PageFetcher | None = None,
        choose_delay: Callable[[float, float], float] | None = None,
        clock: Callable[[], float] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.__model: Final = model
        self.__image_downloads: Final = image_downloads
        self.__registry: Final = registry if registry is not None else shared_scraper_registry()
        self.__executor: Final = executor if executor is not None else shared_scraper_executor()
        self.__fetcher: Final = fetcher
        self.__choose_delay: Final = choose_delay if choose_delay is not None else random.uniform
        self.__clock: Final = clock if clock is not None else time.monotonic
        self.__chains: Final[list[ScrapeActions.Chain]] = []
        """Drops not yet resolved. Every arriving outcome is matched against them by its job: one whose job is
        no chain's any more -- canceled, detached, ended -- is dropped."""

        self.__relay: Final = ScrapeJob.Relay(self)
        """Where every job this object runs reports, built once for its lifetime rather than one `QObject` per
        job (#529)."""
        self.__relay.result_ready.connect(self.__on_result)
        self.__relay.failed.connect(self.__on_failed)
        self.__relay.refetch_requested.connect(self.__on_refetch)

        self.__last_failure = ""
        self.__tick: Final = QTimer(self)
        self.__tick.setInterval(COUNTDOWN_TICK_MS)
        self.__tick.timeout.connect(self.changed)
        model.path_changed.connect(self.__on_path_changed)  # type: ignore[attr-defined]

    # region What the document shows

    @property
    def notice(self) -> list[Notice]:
        """The document's inline strip banners: one per drop not yet resolved -- the busy banner while an
        attempt is in flight, or the attempt waiting, its countdown the live part, with a **Cancel** action while a
        re-fetch waits -- followed by the last failure as a warning, if one stands and nothing is running, replaced by
        the next drop's own outcome or sent away by the reader (:meth:`dismiss_failure`). A page no scraper matches is
        a failure like any other: the drop did not do what it was dropped for.

        Only the drops made where the document is now: one still in flight for a record a preview moved on from
        (#381) lands and is discarded, and says nothing here meanwhile."""
        notices: list[Notice] = []
        for chain in self.__chains:
            if chain.path != self.__model.path:
                continue
            if chain.deadline is None:
                notices.append(Notice(MessageBannerSeverity.INFO, ScrapeActions.__busy_text(chain)))
                continue
            text = REFETCH_WAITING_MESSAGE.format(
                message=chain.message, url=chain.url, attempt=chain.attempt, attempts=MAX_REFETCHES + 1
            )
            live = REFETCH_COUNTDOWN.format(seconds=max(0, math.ceil(chain.deadline - self.__clock())))
            notices.append(Notice(MessageBannerSeverity.WARNING, text, chain.cancel_action, live))
        if not notices and self.__last_failure:
            notices.append(Notice(MessageBannerSeverity.WARNING, self.__last_failure, dismiss=self.dismiss_failure))
        return notices

    @staticmethod
    def __busy_text(chain: Chain) -> str:
        """What the banner says of an attempt in flight: the whole URL, and which attempt once it is not the first.

        :param chain: the drop being scraped.
        :returns: the sentence, which is also the attempt's record.
        """
        if chain.attempt == 1:
            return BUSY_MESSAGE.format(url=chain.url)
        return BUSY_ATTEMPT_MESSAGE.format(url=chain.url, attempt=chain.attempt, attempts=MAX_REFETCHES + 1)

    def dismiss_failure(self) -> None:
        """Forget the last failure at the reader's word: its banner's ``[x]`` (#709). Its record stays in the log,
        unpinned."""
        if not self.__last_failure:
            return
        self.__last_failure = ""
        self.changed.emit()

    def detach(self) -> None:
        """Stop reacting to this document's own scrapes, for a document that is being closed.

        An attempt in flight keeps running -- there is nothing to cancel a fetch-and-parse for -- but its
        outcome is no longer applied once it lands, the same discard a path change already gets; a
        re-fetch still waiting is dropped outright.
        """
        for chain in self.__chains:
            chain.dispose()
        self.__chains.clear()
        self.__tick.stop()

    # endregion

    # region Submitting

    def submit(self, drop: UrlDrop) -> None:
        """Queue a scrape for a dropped URL, under this document's log scope.

        :param drop: the parsed drop (`UrlDrop.parse`).
        """
        path = self.__model.path
        if path is None:
            return
        page = Page(url=drop.url, final_url=drop.url, html=drop.fragment) if drop.fragment is not None else None
        chain = ScrapeActions.Chain(self, path, drop.url, page)
        chain.timer.timeout.connect(lambda: self.__launch(chain))
        # queued, so the banner button that triggered it is not rebuilt away inside its own click
        chain.cancel_action.triggered.connect(lambda: self.__cancel(chain), Qt.ConnectionType.QueuedConnection)
        self.__chains.append(chain)
        self.__last_failure = ""
        self.changed.emit()
        chain.timer.start(0)

    def __launch(self, chain: ScrapeActions.Chain) -> None:
        """Run a chain's next attempt: one `ScrapeJob`, submitted under the document's log scope.

        :param chain: the chain whose timer just fired -- always still pending, since ending a chain stops
            its timer first (`Chain.dispose`).
        """
        job = ScrapeJob(chain.url, self.__registry, page=chain.page, fetcher=self.__fetcher, relay=self.__relay)
        chain.page = None
        chain.job = job
        chain.deadline = None
        self.__update_tick()
        self.changed.emit()
        # the attempt starting is the busy banner's own record, written by its strip at the `changed` above (#709)
        with LogScope.open(chain.path):
            self.__executor.submit(job)

    # endregion

    # region Outcomes

    def __chain_of(self, job: object) -> ScrapeActions.Chain | None:
        """The chain still waiting on ``job`` -- `None` once its chain was canceled, detached or ended.

        :param job: the job an outcome came from.
        :returns: the chain the outcome should be acted on for, or `None` to drop it.
        """
        return next((chain for chain in self.__chains if chain.job is job), None)

    def __on_result(self, job: object, result: object) -> None:
        """Apply a finished scrape's result, or discard it, on the GUI thread.

        :param job: the job that just resolved.
        :param result: the `ScrapeResult`.
        """
        chain = self.__chain_of(job)
        if chain is None:
            return
        self.__end(chain)
        self.changed.emit()
        # the scope the scrape was submitted under, re-opened by hand: this runs on the GUI thread off a
        # queued signal, which inherits nothing from the worker the job's own records were made on, so
        # what is said about applying (or discarding) the result would otherwise reach the app-wide log
        # alone and never the document's ([[appendices.logging#scopes]])
        with LogScope.open(chain.path):
            if self.__model.path != chain.path:
                LOG.info("Discarding a scrape result: the document is no longer at %s.", chain.path)
                return
            if self.__model.locked:
                LOG.info("Discarding a scrape result: the document is locked.")
                return
            # not a runtime check: result_ready's payload is always a ScrapeResult, by ScrapeJob's own
            # contract -- Signal(object) is what PySide6 requires for a payload's exact type to survive
            # the C++ boundary at all (Qt's meta-object system has no template signals), so this cast is
            # purely for pyright, the same reason ScrapeJob.Relay.result_ready's own docstring states it.
            self.__apply(cast(ScrapeJob, job), cast(ScrapeResult, result))

    def __on_failed(self, job: object, error: object) -> None:
        """Record a scrape's refusal for the banner, on the GUI thread.

        :param job: the job that just failed.
        :param error: the `ScrapeError`.
        """
        chain = self.__chain_of(job)
        if chain is None:
            # its document detached meanwhile, so no banner will show it: written here, the one record of it
            LOG.warning("%s", error)
            return
        self.__end(chain)
        if self.__model.path == chain.path:
            # the banner's record: its strip writes it, in these words, when it shows it (#709)
            self.__last_failure = str(error)
        else:
            # no banner will show it, so it is written here, about the record it was dropped on
            with LogScope.open(chain.path):
                LOG.warning("%s", error)
        self.changed.emit()

    def __on_refetch(self, job: object, request: object) -> None:
        """Schedule a chain's next attempt, or end it once its re-fetches are spent, on the GUI thread.

        :param job: the job that asked.
        :param request: the normalized `~.protocols.RefetchRequestedError`.
        """
        chain = self.__chain_of(job)
        if chain is None:
            return
        # not a runtime check: refetch_requested's payload is always a normalized RefetchRequestedError,
        # by ScrapeJob's own contract -- the same Signal(object) reason as __on_result's cast
        refetch = cast(RefetchRequestedError, request)
        with LogScope.open(chain.path):
            if self.__model.path != chain.path:
                LOG.info("Discarding a re-fetch request: the document is no longer at %s.", chain.path)
                self.__end(chain)
                self.changed.emit()
                return
            if chain.attempt > MAX_REFETCHES:
                self.__end(chain)
                # the banner's record: its strip writes it, in these words, when it shows it (#709)
                self.__last_failure = REFETCH_GAVE_UP_MESSAGE.format(message=refetch.message, count=MAX_REFETCHES + 1)
                self.changed.emit()
                return
            # the attempt that just asked is the re-fetch count so far plus one, so it names this re-fetch
            delay = refetch_delay(cast(tuple[float, float], refetch.delay), chain.attempt, self.__choose_delay)
            chain.attempt += 1
            chain.url = cast(str, refetch.url)
            chain.message = refetch.message
            chain.job = None
            chain.deadline = self.__clock() + delay
            LOG.info(
                "%s; trying %s in %.1f s (attempt %d of %d).",
                refetch.message,
                chain.url,
                delay,
                chain.attempt,
                MAX_REFETCHES + 1,
            )
        chain.timer.start(round(delay * 1000))
        self.__update_tick()
        self.changed.emit()

    def __cancel(self, chain: ScrapeActions.Chain) -> None:
        """Drop a waiting re-fetch, from its banner row's **Cancel** action.

        :param chain: the chain to drop.
        """
        if chain not in self.__chains:
            return
        with LogScope.open(chain.path):
            LOG.info("Canceled the re-fetch of %s.", chain.url)
        self.__end(chain)
        self.changed.emit()

    def __on_path_changed(self, _path: Path | None) -> None:
        """Drop every re-fetch still waiting: the document it would land on is no longer the one that
        asked. An attempt already in flight is left to land, and be discarded by :meth:`__on_result`'s own
        path check. Another record loaded in this one's place (a preview moving on, #381) also drops the last
        failure, which was about the record before."""
        waiting = [chain for chain in self.__chains if chain.job is None]
        for chain in waiting:
            with LogScope.open(chain.path):
                LOG.info("Dropping the scrape of %s: the document is no longer at %s.", chain.url, chain.path)
            self.__end(chain)
        forgotten = self.__model.loading and bool(self.__last_failure)
        if forgotten:
            self.__last_failure = ""
        if waiting or forgotten:
            self.changed.emit()

    def __end(self, chain: ScrapeActions.Chain) -> None:
        """Forget a chain and release its Qt objects.

        :param chain: the chain that just resolved or was dropped.
        """
        self.__chains.remove(chain)
        chain.dispose()
        self.__update_tick()

    def __update_tick(self) -> None:
        """Run the countdown tick exactly while some re-fetch is waiting."""
        if any(chain.deadline is not None for chain in self.__chains):
            if not self.__tick.isActive():
                self.__tick.start()
        else:
            self.__tick.stop()

    # endregion

    def __apply(self, job: ScrapeJob, result: ScrapeResult) -> None:
        """Write a validated result's fields, description and source onto the model, as an ordinary
        dirty edit.

        :param job: the job the result came from -- its :attr:`~.scrape_job.ScrapeJob.publisher` and
            :attr:`~.scrape_job.ScrapeJob.page_url` become the added source.
        :param result: the result to apply.
        """
        model = self.__model
        # read before the result's licenses are added: a license held with no url is one a drop leaves alone (#723)
        without_url = frozenset(held.license for held in model.licenses if held.url is None)
        images = ScrapeApplication.apply(
            cast(ScrapeTarget, model),  # see ScrapeTarget: its SimpleProperty attributes are its properties
            result,
            # not a runtime check: both are set together, unconditionally, by the time scrape() returns the
            # result __apply is only ever called with -- see ScrapeJob.publisher/page_url's own docstrings
            publisher=cast(str, job.publisher),
            page_url=cast(str, job.page_url),
            # a result is applied only while the document is open at the path it was dropped on
            image_stem=cast(Path, model.path).stem,
            declared=declared_field_names(model),
            write_field=model.write_declared_field,
            held_text=self.__saved_text,
        )
        self.__settle_license_texts(result, without_url)
        for image in images:
            self.__image_downloads.submit(image.url, image.referrer, image.slot)

    def __saved_text(self, license_id: str) -> str | None:
        """The text the record holds for one license, saved or not yet.

        :param license_id: the license's id.
        :returns: its Markdown; ``None`` when the record has none.
        """
        held = self.__model.license_terms
        terms = None if held is None else held.get(license_id)
        return None if terms is None else terms.text

    def __settle_license_texts(self, result: ScrapeResult, without_url: frozenset[str]) -> None:
        """Hold the text a result read for each license the record has none for (#703, [[assets#licenses]]), as a
        preset picked in the License dock does, and check the others' against it (#724): dirty edits the next Save
        writes.

        A license with no text -- none held, or one that is only whitespace (#725) -- takes the one read as its
        original, with the hash of the store's text. One that already
        has a text -- saved, or typed and not yet saved -- keeps it, and its entry is checked against the store's
        (:meth:`~.rehu_document_model.RehuDocumentModel.check_license`): flagged when it differs from the original,
        the flag cleared when it matches again. A text typed for the item alone (no ``url``) is kept, unless it reads
        as the store's and its license states the address the store's was read at, which makes it the store's, held
        with its address and hash (#725). A
        license the record held with no ``url`` before the drop is left alone (#723): nothing says the store's text is
        the one it was written under, and a text held here would fill its ``url`` at the next drop.

        :param result: the applied result.
        :param without_url: the ids of the licenses the record held with no ``url`` before the result was applied.
        """
        model = self.__model
        for license_id, scraped in result.license_terms.items():
            if license_id in without_url:
                LOG.info("The license %s has no url; left as it is.", license_id)
                continue
            held = model.license_terms
            # a text emptied, or of whitespace alone, is no text: it takes the one read
            terms = None if held is None else held.stated(license_id)
            if terms is None:
                read = LicenseTerms(scraped.title, scraped.url, date.today(), scraped.text)
                model.hold_license_text(license_id, read, scraped.source_hash)
            elif terms.url is None:
                stated = next((entry.url for entry in model.licenses if entry.license == license_id), None)
                if (stated or "").strip() == scraped.url and AssetLicense.reads_as(terms.text, scraped.text):
                    read = LicenseTerms(scraped.title, scraped.url, date.today(), scraped.text)
                    model.hold_license_text(license_id, read, scraped.source_hash)
                else:
                    LOG.info("The license %s keeps the text written for this item.", license_id)
            else:
                model.check_license(license_id, scraped.source_hash, scraped.text)
