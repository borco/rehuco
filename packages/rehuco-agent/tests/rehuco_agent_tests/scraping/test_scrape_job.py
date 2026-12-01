"""Tests for `ScrapeJob` (#269, #278)."""

from collections.abc import Sequence
from dataclasses import dataclass, field

from PySide6.QtCore import QCoreApplication, QEvent
from pytest import LogCaptureFixture, mark, param, raises
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.pool_relay import PoolRelay
from rehuco_agent.scraping.protocols import (
    FetchError,
    LoginRequiredError,
    RefetchRequestedError,
)
from rehuco_agent.scraping.results import Page, ScrapeResult
from rehuco_agent.scraping.scrape_job import (
    DEFAULT_REFETCH_DELAY,
    LoginRequiredScrapeError,
    NoScraperError,
    ScrapeError,
    ScrapeJob,
    refetch_delay,
)
from rehuco_agent.settings.scrapers_settings import ScrapersSettings, scraper_key
from requests import RequestException

from rehuco_agent_tests.delete_at_teardown import DeleteAtTeardown

URL = "https://example.com/page"
REDIRECTED_URL = "https://redirected.example.com/page"


@dataclass
# duplicate-code: deliberately the same shape `test_scrape_actions.py`'s FakeScraper uses
class FakeScraper:  # pylint: disable=missing-function-docstring,duplicate-code
    """A minimal `SiteScraper`, built directly rather than from a registered class."""

    label: str = "Fake"
    publisher: str = "Fake Co"
    site_name: str = "Fake"
    site_url: str = "https://fake.example.com"
    needs_browser: bool = False
    result: object = field(default_factory=lambda: ScrapeResult(fields={}, description=None, images=()))

    def matches(self, url: str) -> bool:
        del url
        return True

    def scrape_page(self, page: Page) -> object:
        del page
        return self.result


class FakeRegistry:  # pylint: disable=missing-function-docstring,too-few-public-methods
    """A minimal registry: `find` answers from a fixed mapping, by URL."""

    def __init__(self, by_url: dict[str, FakeScraper | None]) -> None:
        self.__by_url = by_url
        self.calls: list[str] = []

    def find(self, url: str) -> FakeScraper | None:
        self.calls.append(url)
        return self.__by_url.get(url)


class FakeFetcher:  # pylint: disable=missing-function-docstring,too-few-public-methods
    """A `PageFetcher` stand-in: returns a fixed page, the next of a sequence of pages, or raises a fixed
    error."""

    def __init__(self, page: Page | None = None, error: Exception | None = None, pages: Sequence[Page] = ()) -> None:
        self.__page = page
        self.__error = error
        self.__pages = list(pages)
        self.calls: list[str] = []

    def fetch(self, url: str) -> Page:
        self.calls.append(url)
        if self.__error is not None:
            raise self.__error
        if self.__pages:
            return self.__pages.pop(0)
        assert self.__page is not None
        return self.__page


def test_fragment_page_never_calls_the_fetcher(qtbot: QtBot, delete_at_teardown: DeleteAtTeardown) -> None:
    """A dropped fragment supplies its own `Page`; the fetcher is never asked (#269).

    **Test steps:**

    * build a job with a pre-supplied page and a scraper that matches
    * run the job
    * verify the fetcher was never called, and the result reached `result_ready`
    """
    scraper = FakeScraper(result=ScrapeResult(fields={"title": "T"}, description=None, images=()))
    registry = FakeRegistry({URL: scraper})
    fetcher = FakeFetcher()
    page = Page(url=URL, final_url=URL, html="<html></html>")
    relay = delete_at_teardown(ScrapeJob.Relay())
    job = ScrapeJob(URL, registry, page=page, fetcher=fetcher, relay=relay)  # type: ignore[arg-type]

    with qtbot.waitSignal(relay.result_ready, timeout=1000) as blocker:
        job.run()

    assert not fetcher.calls
    assert blocker.args == [job, scraper.result]


def test_result_ready_fires_once_on_success(qtbot: QtBot, delete_at_teardown: DeleteAtTeardown) -> None:
    """A successful scrape emits `result_ready` exactly once, with the scraper's own result (#269).

    **Test steps:**

    * build a job whose fetcher and scraper both succeed
    * run the job
    * verify the emitted result is the scraper's
    """
    result = ScrapeResult(fields={"title": "T"}, description="d", images=())
    scraper = FakeScraper(result=result)
    registry = FakeRegistry({URL: scraper})
    page = Page(url=URL, final_url=URL, html="<html></html>")
    fetcher = FakeFetcher(page=page)
    relay = delete_at_teardown(ScrapeJob.Relay())
    job = ScrapeJob(URL, registry, fetcher=fetcher, relay=relay)  # type: ignore[arg-type]

    with qtbot.waitSignal(relay.result_ready, timeout=1000) as blocker:
        job.run()

    assert blocker.args == [job, result]


def test_no_matching_scraper_fails_with_no_fetch_and_no_record(
    qtbot: QtBot, caplog: LogCaptureFixture, delete_at_teardown: DeleteAtTeardown
) -> None:
    """No scraper for the host is a failure, never a crash and never a fetch (#269); the job writes no warning of
    its own, since the failure is the document's banner, whose strip writes it (#709).

    **Test steps:**

    * build a job whose registry matches nothing
    * run the job and wait for `failed`
    * verify the fetcher was never called, `result_ready` never fired, `failed` named the host, and no warning was
      written
    """
    registry = FakeRegistry({})
    fetcher = FakeFetcher()
    relay = delete_at_teardown(ScrapeJob.Relay())
    job = ScrapeJob(URL, registry, fetcher=fetcher, relay=relay)  # type: ignore[arg-type]
    received: list[object] = []
    relay.result_ready.connect(lambda _job, payload: received.append(payload))

    with caplog.at_level("WARNING"), qtbot.waitSignal(relay.failed, timeout=1000) as blocker:
        job.run()

    assert not fetcher.calls
    assert not received
    assert blocker.args is not None
    assert str(blocker.args[1]) == f"No scraper matches example.com ({URL})."
    assert not caplog.records


@mark.usefixtures("qapp")
def test_a_failure_whose_relay_went_with_its_document_is_written_by_the_job(caplog: LogCaptureFixture) -> None:
    """A failure nobody will show -- the relay went with its document while the job ran -- is written by the job
    itself, so it is never left unrecorded (#709): on the GUI thread, where the relay is seen gone (#733).

    **Test steps:**

    * build a job whose registry matches nothing, over a relay then deleted
    * run the job, and let the GUI thread receive what it posted
    * verify it wrote the failure as one warning
    """
    relay = ScrapeJob.Relay()
    job = ScrapeJob(URL, FakeRegistry({}), fetcher=FakeFetcher(), relay=relay)  # type: ignore[arg-type]
    relay.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)

    with caplog.at_level("WARNING"):
        job.run()
        QCoreApplication.sendPostedEvents()

    assert [(record.levelname, record.getMessage()) for record in caplog.records] == [
        ("WARNING", f"No scraper matches example.com ({URL}).")
    ]


def test_an_unticked_scraper_is_fetched_over_http(
    qtbot: QtBot, mocker: MockerFixture, delete_at_teardown: DeleteAtTeardown
) -> None:
    """With no `fetcher` override, a scraper the user never ticked **Use browser** for is fetched over
    plain HTTP (#278).

    **Test steps:**

    * build a job with no injected fetcher, against settings ticking nothing
    * run the job
    * verify the HTTP fetcher, not the browser one, was built and called
    """
    scraper = FakeScraper()
    registry = FakeRegistry({URL: scraper})
    page = Page(url=URL, final_url=URL, html="<html></html>")
    http_fetcher = mocker.Mock(fetch=mocker.Mock(return_value=page))
    http_cls = mocker.patch("rehuco_agent.scraping.scrape_job.HttpPageFetcher", return_value=http_fetcher)
    browser_cls = mocker.patch("rehuco_agent.scraping.scrape_job.BrowserPageFetcher")
    relay = delete_at_teardown(ScrapeJob.Relay())
    job = ScrapeJob(URL, registry, settings=ScrapersSettings(), relay=relay)  # type: ignore[arg-type]

    with qtbot.waitSignal(relay.result_ready, timeout=1000):
        job.run()

    http_cls.assert_called_once_with()
    http_fetcher.fetch.assert_called_once_with(URL)
    browser_cls.assert_not_called()


def test_a_ticked_scraper_is_fetched_through_the_browser(
    qtbot: QtBot, mocker: MockerFixture, delete_at_teardown: DeleteAtTeardown
) -> None:
    """A scraper the user ticked **Use browser** for is fetched through the persona browser, not HTTP
    (#278).

    **Test steps:**

    * build a job against settings ticking this scraper's key
    * run the job
    * verify the browser fetcher, not the HTTP one, was built and called
    """
    scraper = FakeScraper()
    settings = ScrapersSettings(browser_scrapers=frozenset({scraper_key(scraper)}))
    registry = FakeRegistry({URL: scraper})
    page = Page(url=URL, final_url=URL, html="<html></html>")
    browser_fetcher = mocker.Mock(fetch=mocker.Mock(return_value=page))
    browser_cls = mocker.patch("rehuco_agent.scraping.scrape_job.BrowserPageFetcher", return_value=browser_fetcher)
    http_cls = mocker.patch("rehuco_agent.scraping.scrape_job.HttpPageFetcher")
    relay = delete_at_teardown(ScrapeJob.Relay())
    job = ScrapeJob(URL, registry, settings=settings, relay=relay)  # type: ignore[arg-type]

    with qtbot.waitSignal(relay.result_ready, timeout=1000):
        job.run()

    browser_cls.assert_called_once_with(settings)
    browser_fetcher.fetch.assert_called_once_with(URL)
    http_cls.assert_not_called()


def test_a_needs_browser_scraper_is_always_fetched_through_the_browser(
    qtbot: QtBot, mocker: MockerFixture, delete_at_teardown: DeleteAtTeardown
) -> None:
    """A scraper declaring `needs_browser` goes through the persona browser even with nothing ticked
    (#269, #278).

    **Test steps:**

    * build a job for a `needs_browser` scraper, against settings ticking nothing
    * run the job
    * verify the browser fetcher was built and called
    """
    scraper = FakeScraper(needs_browser=True)
    registry = FakeRegistry({URL: scraper})
    page = Page(url=URL, final_url=URL, html="<html></html>")
    browser_fetcher = mocker.Mock(fetch=mocker.Mock(return_value=page))
    mocker.patch("rehuco_agent.scraping.scrape_job.BrowserPageFetcher", return_value=browser_fetcher)
    relay = delete_at_teardown(ScrapeJob.Relay())
    job = ScrapeJob(URL, registry, settings=ScrapersSettings(), relay=relay)  # type: ignore[arg-type]

    with qtbot.waitSignal(relay.result_ready, timeout=1000):
        job.run()

    browser_fetcher.fetch.assert_called_once_with(URL)


def test_a_forced_fetcher_overrides_dispatch(
    qtbot: QtBot, mocker: MockerFixture, delete_at_teardown: DeleteAtTeardown
) -> None:
    """An explicitly injected `fetcher` is used regardless of settings -- the shape every test but
    these three dispatch tests wants (#278).

    **Test steps:**

    * build a job for a `needs_browser` scraper with an injected fetcher
    * run the job
    * verify neither the HTTP nor the browser fetcher classes were touched
    """
    scraper = FakeScraper(needs_browser=True)
    registry = FakeRegistry({URL: scraper})
    page = Page(url=URL, final_url=URL, html="<html></html>")
    fetcher = FakeFetcher(page=page)
    http_cls = mocker.patch("rehuco_agent.scraping.scrape_job.HttpPageFetcher")
    browser_cls = mocker.patch("rehuco_agent.scraping.scrape_job.BrowserPageFetcher")
    relay = delete_at_teardown(ScrapeJob.Relay())
    job = ScrapeJob(URL, registry, fetcher=fetcher, relay=relay)  # type: ignore[arg-type]

    with qtbot.waitSignal(relay.result_ready, timeout=1000):
        job.run()

    assert fetcher.calls == [URL]
    http_cls.assert_not_called()
    browser_cls.assert_not_called()


def test_a_failed_fetch_is_caught_and_left_to_the_banner(
    qtbot: QtBot, caplog: LogCaptureFixture, delete_at_teardown: DeleteAtTeardown
) -> None:
    """A fetch that raises is caught, not left to crash the pool thread it would run on (#269), and written by
    nobody here: the failure is the document's banner, whose strip writes it (#709).

    **Test steps:**

    * build a job whose fetcher raises
    * run the job and wait for `failed`
    * verify `result_ready` never fired and no warning was written
    """
    scraper = FakeScraper()
    registry = FakeRegistry({URL: scraper})
    fetcher = FakeFetcher(error=RequestException("boom"))
    relay = delete_at_teardown(ScrapeJob.Relay())
    job = ScrapeJob(URL, registry, fetcher=fetcher, relay=relay)  # type: ignore[arg-type]
    received: list[object] = []
    relay.result_ready.connect(lambda _job, payload: received.append(payload))

    with caplog.at_level("WARNING"), qtbot.waitSignal(relay.failed, timeout=1000):
        job.run()

    assert not received
    assert not caplog.records


def test_a_raising_scraper_is_caught_and_logged(
    qtbot: QtBot, caplog: LogCaptureFixture, delete_at_teardown: DeleteAtTeardown
) -> None:
    """A user-written scraper that raises is logged with its traceback, never left to escape the pool
    thread -- where it would be printed and reach no log dock (#269).

    **Test steps:**

    * build a job whose scraper raises from `scrape_page`
    * run the job
    * verify `result_ready` never fired and the failure was logged with the URL
    """

    class RaisingScraper(FakeScraper):  # pylint: disable=missing-class-docstring
        def scrape_page(self, page: Page) -> ScrapeResult:
            del page
            raise RuntimeError("boom in user code")

    registry = FakeRegistry({URL: RaisingScraper()})
    page = Page(url=URL, final_url=URL, html="<html></html>")
    relay = delete_at_teardown(ScrapeJob.Relay())
    job = ScrapeJob(URL, registry, fetcher=FakeFetcher(page=page), relay=relay)  # type: ignore[arg-type]
    received: list[object] = []
    relay.result_ready.connect(lambda _job, payload: received.append(payload))

    with caplog.at_level("ERROR"):
        job.run()
    qtbot.wait(50)

    assert not received
    assert f"Scraping {URL} failed." in caplog.text
    assert "boom in user code" in caplog.text


def test_a_redirect_is_re_resolved_on_the_final_url(qtbot: QtBot, delete_at_teardown: DeleteAtTeardown) -> None:
    """A fetch that redirects to another host is dispatched to *that* host's scraper (#269).

    **Test steps:**

    * build a job whose fetch redirects to a different URL, matched by a different scraper
    * run the job
    * verify the redirected scraper's result was emitted, and both lookups happened
    """
    original_scraper = FakeScraper(label="Original")
    redirected_result = ScrapeResult(fields={"title": "Redirected"}, description=None, images=())
    redirected_scraper = FakeScraper(label="Redirected", result=redirected_result)
    registry = FakeRegistry({URL: original_scraper, REDIRECTED_URL: redirected_scraper})
    page = Page(url=URL, final_url=REDIRECTED_URL, html="<html></html>")
    fetcher = FakeFetcher(page=page)
    relay = delete_at_teardown(ScrapeJob.Relay())
    job = ScrapeJob(URL, registry, fetcher=fetcher, relay=relay)  # type: ignore[arg-type]

    with qtbot.waitSignal(relay.result_ready, timeout=1000) as blocker:
        job.run()

    assert registry.calls == [URL, REDIRECTED_URL]
    assert blocker.args == [job, redirected_result]


def test_a_redirect_onto_a_browser_scraper_re_fetches_through_it(
    qtbot: QtBot, mocker: MockerFixture, delete_at_teardown: DeleteAtTeardown
) -> None:
    """A redirect landing on a host whose scraper needs the browser is re-fetched through it, rather
    than handing over the page the HTTP fetch already brought back (#269, #278).

    **Test steps:**

    * build a job with no injected fetcher, whose HTTP fetch redirects to a `needs_browser` scraper
    * run the job
    * verify both fetchers were called, the HTTP one on the original URL and the browser one on the
      redirected URL, which is closed, and the redirected scraper's own result was emitted
    """
    original = FakeScraper(label="Original")
    redirected_result = ScrapeResult(fields={"title": "Redirected"}, description=None, images=())
    redirected = FakeScraper(label="Redirected", needs_browser=True, result=redirected_result)
    registry = FakeRegistry({URL: original, REDIRECTED_URL: redirected})
    http_page = Page(url=URL, final_url=REDIRECTED_URL, html="<html>http</html>")
    browser_page = Page(url=REDIRECTED_URL, final_url=REDIRECTED_URL, html="<html>browser</html>")
    http_fetcher = mocker.Mock(fetch=mocker.Mock(return_value=http_page))
    browser_fetcher = mocker.Mock(fetch=mocker.Mock(return_value=browser_page))
    mocker.patch("rehuco_agent.scraping.scrape_job.HttpPageFetcher", return_value=http_fetcher)
    mocker.patch("rehuco_agent.scraping.scrape_job.BrowserPageFetcher", return_value=browser_fetcher)
    relay = delete_at_teardown(ScrapeJob.Relay())
    job = ScrapeJob(URL, registry, settings=ScrapersSettings(), relay=relay)  # type: ignore[arg-type]

    with qtbot.waitSignal(relay.result_ready, timeout=1000) as blocker:
        job.run()

    http_fetcher.fetch.assert_called_once_with(URL)
    browser_fetcher.fetch.assert_called_once_with(REDIRECTED_URL)
    browser_fetcher.close.assert_called_once_with()
    assert blocker.args == [job, redirected_result]


def test_a_scraper_returning_a_mapping_yields_the_same_result_as_the_dataclass(
    qtbot: QtBot, delete_at_teardown: DeleteAtTeardown
) -> None:
    """A script returning a JSON-shaped mapping directly is normalized the same as one returning the
    dataclass (#340).

    **Test steps:**

    * build a job whose scraper returns a plain mapping instead of a `ScrapeResult`
    * run the job and wait for `result_ready`
    * verify the emitted result equals the `ScrapeResult` with the same fields, description and images
    """
    dataclass_result = ScrapeResult(fields={"title": "T"}, description="d", images=())
    mapping_result = {"fields": {"title": "T"}, "description": "d", "images": []}
    scraper = FakeScraper(result=mapping_result)
    registry = FakeRegistry({URL: scraper})
    page = Page(url=URL, final_url=URL, html="<html></html>")
    relay = delete_at_teardown(ScrapeJob.Relay())
    job = ScrapeJob(URL, registry, page=page, fetcher=FakeFetcher(), relay=relay)  # type: ignore[arg-type]

    with qtbot.waitSignal(relay.result_ready, timeout=1000) as blocker:
        job.run()

    assert blocker.args == [job, dataclass_result]


def test_an_invalid_result_fails_only_that_scrape(
    qtbot: QtBot, caplog: LogCaptureFixture, delete_at_teardown: DeleteAtTeardown
) -> None:
    """A scraper's result failing the scrape-result schema fails with the scraper's label and the URL, and never
    reaches `result_ready` (#340) -- non-fatal, per-script, the same as an import error. The job writes no warning
    of its own: the failure is the document's banner, whose strip writes it (#709).

    **Test steps:**

    * build a job whose scraper returns a result the schema refuses
    * run the job and wait for `failed`
    * verify `result_ready` never fired, `failed` named the scraper and the URL, and no warning was written
    """
    bad_result = ScrapeResult(fields={"current_size": 5}, description=None, images=())
    scraper = FakeScraper(label="Bad", result=bad_result)
    registry = FakeRegistry({URL: scraper})
    page = Page(url=URL, final_url=URL, html="<html></html>")
    relay = delete_at_teardown(ScrapeJob.Relay())
    job = ScrapeJob(URL, registry, page=page, fetcher=FakeFetcher(), relay=relay)  # type: ignore[arg-type]
    received: list[object] = []
    relay.result_ready.connect(lambda _job, payload: received.append(payload))

    with caplog.at_level("WARNING"), qtbot.waitSignal(relay.failed, timeout=1000) as blocker:
        job.run()

    assert not received
    assert blocker.args is not None
    assert "Bad returned an invalid result" in str(blocker.args[1])
    assert URL in str(blocker.args[1])
    assert not caplog.records


@mark.usefixtures("qapp")
def test_scrape_raises_for_no_matching_scraper(delete_at_teardown: DeleteAtTeardown) -> None:
    """`scrape()` raises `ScrapeError` (the synchronous half `run()`/the CLI use) rather than returning
    `None`.

    **Test steps:**

    * build a job over a registry no scraper matches
    * verify `scrape()` raises `ScrapeError` naming the host
    """
    relay = delete_at_teardown(ScrapeJob.Relay())
    job = ScrapeJob(URL, FakeRegistry({}), fetcher=FakeFetcher(), relay=relay)  # type: ignore[arg-type]

    with raises(ScrapeError, match="No scraper matches example.com"):
        job.scrape()


@mark.usefixtures("qapp")
def test_a_login_required_error_from_scrape_page_becomes_a_login_message(delete_at_teardown: DeleteAtTeardown) -> None:
    """A scraper's own parsing detecting a login wall becomes `LoginRequiredScrapeError`, naming the
    scraper and the host (#278).

    **Test steps:**

    * build a scraper whose `scrape_page` raises `LoginRequiredError`
    * scrape a dropped fragment (so no fetcher is involved)
    * verify `scrape()` raises `LoginRequiredScrapeError` naming the scraper and the host
    """

    class LoginGatedScraper(FakeScraper):  # pylint: disable=missing-class-docstring
        def scrape_page(self, page: Page) -> ScrapeResult:
            del page
            raise LoginRequiredError("a login form was found instead of the product page")

    registry = FakeRegistry({URL: LoginGatedScraper(label="Gated")})
    page = Page(url=URL, final_url=URL, html="<html></html>")
    relay = delete_at_teardown(ScrapeJob.Relay())
    job = ScrapeJob(URL, registry, page=page, relay=relay)  # type: ignore[arg-type]

    with raises(LoginRequiredScrapeError, match="Gated needs a login.*example.com"):
        job.scrape()


@mark.usefixtures("qapp")
def test_a_login_required_error_from_the_fetcher_becomes_a_login_message(delete_at_teardown: DeleteAtTeardown) -> None:
    """A fetcher detecting a login wall (`HttpPageFetcher`'s 401/403 case) becomes the same
    `LoginRequiredScrapeError` a scraper's own parsing would raise (#278).

    **Test steps:**

    * build a job whose fetcher raises `LoginRequiredError`
    * verify `scrape()` raises `LoginRequiredScrapeError` naming the scraper and the host
    """
    registry = FakeRegistry({URL: FakeScraper(label="Gated")})
    fetcher = FakeFetcher(error=LoginRequiredError("401"))
    relay = delete_at_teardown(ScrapeJob.Relay())
    job = ScrapeJob(URL, registry, fetcher=fetcher, relay=relay)  # type: ignore[arg-type]

    with raises(LoginRequiredScrapeError, match="Gated needs a login.*example.com"):
        job.scrape()


@mark.usefixtures("qapp")
def test_scrape_raises_when_the_fetcher_raises_fetcherror(delete_at_teardown: DeleteAtTeardown) -> None:
    """`scrape()` wraps a `FetchError` (the browser fetcher's own failure mode) as a `ScrapeError`, the
    same as a `requests.RequestException` (#278).

    **Test steps:**

    * build a job whose fetcher raises `FetchError`
    * verify `scrape()` raises `ScrapeError` saying it could not fetch
    """
    registry = FakeRegistry({URL: FakeScraper()})
    fetcher = FakeFetcher(error=FetchError("could not start the browser"))
    relay = delete_at_teardown(ScrapeJob.Relay())
    job = ScrapeJob(URL, registry, fetcher=fetcher, relay=relay)  # type: ignore[arg-type]

    with raises(ScrapeError, match="Could not fetch"):
        job.scrape()


def test_scrape_raises_when_the_fetch_fails() -> None:
    """`scrape()` raises `ScrapeError` when the fetcher raises, rather than returning `None`.

    **Test steps:**

    * build a job whose fetcher raises `requests.RequestException`
    * verify `scrape()` raises `ScrapeError` saying it could not fetch
    """
    registry = FakeRegistry({URL: FakeScraper()})
    job = ScrapeJob(URL, registry, fetcher=FakeFetcher(error=RequestException("boom")))  # type: ignore[arg-type]

    with raises(ScrapeError, match="Could not fetch"):
        job.scrape()


def test_a_job_whose_relay_went_with_its_document_reports_into_nothing(qtbot: QtBot) -> None:
    """A document closed while a scrape runs takes the relay with it; the job then finishes into nothing, raising
    nothing on the pool thread (#529) or on the GUI thread its outcome is posted to (#733) -- in the failure path too,
    where the post sits inside an ``except``.

    **Test steps:**

    * build a job no scraper matches, over a relay, then delete the relay as a closing document would
    * run the job, and let the GUI thread receive what it posted
    * verify nothing was raised
    """
    del qtbot  # an application, so the deferred delete below destroys the relay
    relay = ScrapeJob.Relay()
    job = ScrapeJob(URL, FakeRegistry({}), fetcher=FakeFetcher(), relay=relay)  # type: ignore[arg-type]
    relay.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)

    job.run()
    QCoreApplication.sendPostedEvents()


def test_a_job_given_no_relay_runs_and_reports_nothing() -> None:
    """A job given no relay -- the ``--scrape`` CLI only scrapes -- has nowhere to report, and running it raises
    nothing for that (#529): a job owns no `QObject` of its own.

    **Test steps:**

    * run a job over a page no scraper matches, with no relay
    * verify it raised nothing
    """
    job = ScrapeJob(URL, FakeRegistry({}), fetcher=FakeFetcher())  # type: ignore[arg-type]

    job.run()


def test_a_job_given_no_relay_that_scrapes_posts_nothing(mocker: MockerFixture, caplog: LogCaptureFixture) -> None:
    """A job given no relay that scrapes fine has nobody to hand its result to: nothing is posted, nothing logged.

    **Test steps:**

    * run a job over a page a scraper matches, with no relay
    * verify nothing was posted to the GUI thread, and nothing was logged
    """
    posted = mocker.spy(PoolRelay, "post")
    page = Page(url=URL, final_url=URL, html="<html></html>")
    job = ScrapeJob(URL, FakeRegistry({URL: FakeScraper()}), page=page)  # type: ignore[arg-type]

    with caplog.at_level("WARNING"):
        job.run()

    posted.assert_not_called()
    assert not caplog.records


def test_no_matching_scraper_emits_failed_with_the_host(qtbot: QtBot, delete_at_teardown: DeleteAtTeardown) -> None:
    """`failed` fires on the GUI thread with a `NoScraperError` naming the host (#272).

    **Test steps:**

    * build a job over a registry no scraper matches
    * run the job and wait for `failed`
    * verify it carried the job and a `NoScraperError` whose host is the URL's
    """
    registry = FakeRegistry({})
    relay = delete_at_teardown(ScrapeJob.Relay())
    job = ScrapeJob(URL, registry, fetcher=FakeFetcher(), relay=relay)  # type: ignore[arg-type]

    with qtbot.waitSignal(relay.failed, timeout=1000) as blocker:
        job.run()

    assert blocker.args is not None
    assert len(blocker.args) == 2
    error = blocker.args[1]
    assert isinstance(error, NoScraperError)
    # pylint-qt reads a subscript of the blocker's args as a signal once QtCore is imported (false positive)
    assert error.host == "example.com"  # pylint: disable=no-member


def test_a_failed_fetch_emits_failed(qtbot: QtBot, delete_at_teardown: DeleteAtTeardown) -> None:
    """`failed` fires on the GUI thread with the `ScrapeError` a failed fetch raised (#272).

    **Test steps:**

    * build a job whose fetcher raises `requests.RequestException`
    * run the job and wait for `failed`
    * verify its error says it could not fetch
    """
    scraper = FakeScraper()
    registry = FakeRegistry({URL: scraper})
    fetcher = FakeFetcher(error=RequestException("boom"))
    relay = delete_at_teardown(ScrapeJob.Relay())
    job = ScrapeJob(URL, registry, fetcher=fetcher, relay=relay)  # type: ignore[arg-type]

    with qtbot.waitSignal(relay.failed, timeout=1000) as blocker:
        job.run()

    assert blocker.args is not None
    assert "Could not fetch" in str(blocker.args[1])


def test_an_invalid_result_emits_failed(qtbot: QtBot, delete_at_teardown: DeleteAtTeardown) -> None:
    """`failed` fires on the GUI thread when the scraper's result fails the schema (#272).

    **Test steps:**

    * build a job whose scraper returns a result the schema refuses
    * run the job and wait for `failed`
    * verify its error names the scraper as having returned an invalid result
    """
    bad_result = ScrapeResult(fields={"current_size": 5}, description=None, images=())
    scraper = FakeScraper(label="Bad", result=bad_result)
    registry = FakeRegistry({URL: scraper})
    page = Page(url=URL, final_url=URL, html="<html></html>")
    relay = delete_at_teardown(ScrapeJob.Relay())
    job = ScrapeJob(URL, registry, page=page, fetcher=FakeFetcher(), relay=relay)  # type: ignore[arg-type]

    with qtbot.waitSignal(relay.failed, timeout=1000) as blocker:
        job.run()

    assert blocker.args is not None
    assert "Bad returned an invalid result" in str(blocker.args[1])


def test_a_raising_scraper_emits_failed(qtbot: QtBot, delete_at_teardown: DeleteAtTeardown) -> None:
    """`failed` fires on the GUI thread when the scraper itself raises (#272).

    **Test steps:**

    * build a job whose scraper's `scrape_page` raises `RuntimeError`
    * run the job and wait for `failed`
    * verify its error says scraping the URL failed
    """

    class RaisingScraper(FakeScraper):  # pylint: disable=missing-class-docstring
        def scrape_page(self, page: Page) -> ScrapeResult:
            del page
            raise RuntimeError("boom in user code")

    registry = FakeRegistry({URL: RaisingScraper()})
    page = Page(url=URL, final_url=URL, html="<html></html>")
    relay = delete_at_teardown(ScrapeJob.Relay())
    job = ScrapeJob(URL, registry, fetcher=FakeFetcher(page=page), relay=relay)  # type: ignore[arg-type]

    with qtbot.waitSignal(relay.failed, timeout=1000) as blocker:
        job.run()

    assert blocker.args is not None
    assert f"Scraping {URL} failed" in str(blocker.args[1])


def test_publisher_and_page_url_are_set_after_a_successful_scrape(
    qtbot: QtBot, delete_at_teardown: DeleteAtTeardown
) -> None:
    """`publisher`/`page_url` name the scraper and page that actually ran, after any redirect (#272).

    **Test steps:**

    * build a job whose fetch redirects to a URL another scraper claims
    * run the job and wait for `result_ready`
    * verify `publisher` is the redirected scraper's and `page_url` is the redirected URL
    """
    original_scraper = FakeScraper(label="Original", publisher="Original Co")
    redirected_result = ScrapeResult(fields={"title": "Redirected"}, description=None, images=())
    redirected_scraper = FakeScraper(label="Redirected", publisher="Redirected Co", result=redirected_result)
    registry = FakeRegistry({URL: original_scraper, REDIRECTED_URL: redirected_scraper})
    page = Page(url=URL, final_url=REDIRECTED_URL, html="<html></html>")
    relay = delete_at_teardown(ScrapeJob.Relay())
    job = ScrapeJob(URL, registry, fetcher=FakeFetcher(page=page), relay=relay)  # type: ignore[arg-type]

    with qtbot.waitSignal(relay.result_ready, timeout=1000):
        job.run()

    assert job.publisher == "Redirected Co"
    assert job.page_url == REDIRECTED_URL


def test_a_redirect_onto_an_unclaimed_host_keeps_the_original_scraper(
    qtbot: QtBot, delete_at_teardown: DeleteAtTeardown
) -> None:
    """When nothing claims the URL a fetch landed on, the scraper that claimed the requested one still
    parses the page (#269).

    **Test steps:**

    * build a job whose fetch redirects to a host no scraper matches
    * run the job
    * verify the original scraper's result was emitted after both lookups
    """
    original_result = ScrapeResult(fields={"title": "Original"}, description=None, images=())
    registry = FakeRegistry({URL: FakeScraper(label="Original", result=original_result)})
    page = Page(url=URL, final_url=REDIRECTED_URL, html="<html></html>")
    relay = delete_at_teardown(ScrapeJob.Relay())
    job = ScrapeJob(URL, registry, fetcher=FakeFetcher(page=page), relay=relay)  # type: ignore[arg-type]

    with qtbot.waitSignal(relay.result_ready, timeout=1000) as blocker:
        job.run()

    assert registry.calls == [URL, REDIRECTED_URL]
    assert blocker.args == [job, original_result]


class RefetchingScraper(FakeScraper):
    """Asks for a re-fetch of every page answered with a 503, and scrapes every other page normally."""

    def __init__(self, request: RefetchRequestedError) -> None:
        super().__init__(result=ScrapeResult(fields={"title": "T"}, description=None, images=()))
        self.request = request

    def scrape_page(self, page: Page) -> object:
        if page.status == 503:
            raise self.request
        return self.result


def test_a_refetch_request_emits_refetch_requested_with_its_url_range_and_message(
    qtbot: QtBot, delete_at_teardown: DeleteAtTeardown
) -> None:
    """A scraper raising `RefetchRequestedError` is neither a result nor a failure: `refetch_requested`
    fires on the GUI thread, carrying the request as the scraper made it (#368).

    **Test steps:**

    * build a job whose fetch answers 503 and whose scraper asks for another URL on it
    * run the job
    * verify `refetch_requested` carried the URL, range and message, and nothing else fired
    """
    request = RefetchRequestedError("Site answered 503", url=REDIRECTED_URL, delay=(1.0, 2.0))
    registry = FakeRegistry({URL: RefetchingScraper(request)})
    fetcher = FakeFetcher(page=Page(url=URL, final_url=URL, html="", status=503))
    relay = delete_at_teardown(ScrapeJob.Relay())
    job = ScrapeJob(URL, registry, fetcher=fetcher, relay=relay)  # type: ignore[arg-type]
    others: list[object] = []
    relay.result_ready.connect(lambda _job, payload: others.append(payload))
    relay.failed.connect(lambda _job, payload: others.append(payload))

    with qtbot.waitSignal(relay.refetch_requested, timeout=1000) as blocker:
        job.run()
    qtbot.wait(20)

    assert blocker.args is not None
    emitted = blocker.args[1]
    assert isinstance(emitted, RefetchRequestedError)
    # pylint-qt reads a subscript of the blocker's args as a signal once QtCore is imported (false positive)
    assert (emitted.url, emitted.delay, emitted.message) == (  # pylint: disable=no-member
        REDIRECTED_URL,
        (1.0, 2.0),
        "Site answered 503",
    )
    assert not others


@mark.usefixtures("qapp")
def test_a_bare_refetch_request_is_filled_with_the_same_url_and_the_default_delay(
    delete_at_teardown: DeleteAtTeardown,
) -> None:
    """A request naming neither a URL nor a range is a plain retry of the same URL after the job-wide
    default pause (#368).

    **Test steps:**

    * build a job whose fetch answers 503 and whose scraper asks for a re-fetch naming only a message
    * verify `scrape()` raises `RefetchRequestedError` carrying the job's URL, the default delay and the message
    """
    registry = FakeRegistry({URL: RefetchingScraper(RefetchRequestedError("busy"))})
    fetcher = FakeFetcher(page=Page(url=URL, final_url=URL, html="", status=503))
    relay = delete_at_teardown(ScrapeJob.Relay())
    job = ScrapeJob(URL, registry, fetcher=fetcher, relay=relay)  # type: ignore[arg-type]

    with raises(RefetchRequestedError) as caught:
        job.scrape()

    assert (caught.value.url, caught.value.delay, caught.value.message) == (URL, DEFAULT_REFETCH_DELAY, "busy")


@mark.usefixtures("qapp")
def test_a_scraper_ignoring_an_error_status_fails_as_the_fetch_used_to(delete_at_teardown: DeleteAtTeardown) -> None:
    """A scraper that parses a 503 page instead of asking again fails with the same "Could not fetch"
    the fetcher itself used to raise, so a scraper unaware of statuses behaves exactly as before (#368).

    **Test steps:**

    * build a job whose fetch answers 503 and whose scraper does not ask for a re-fetch
    * verify `scrape()` raises `ScrapeError` saying it could not fetch the URL, with HTTP 503
    """
    registry = FakeRegistry({URL: FakeScraper()})
    fetcher = FakeFetcher(page=Page(url=URL, final_url=URL, html="", status=503))
    relay = delete_at_teardown(ScrapeJob.Relay())
    job = ScrapeJob(URL, registry, fetcher=fetcher, relay=relay)  # type: ignore[arg-type]

    with raises(ScrapeError, match=f"Could not fetch {URL}: HTTP 503"):
        job.scrape()


@mark.usefixtures("qapp")
def test_a_page_after_a_503_is_scraped_normally(delete_at_teardown: DeleteAtTeardown) -> None:
    """The next attempt's fetch is independent of the last: a sequence of pages from one fetcher reaches
    the scraper in order, the 200 one producing a result (#368).

    **Test steps:**

    * build a fetcher answering a 503 page, then a 200 page, and a scraper asking again on a 503
    * verify the first job's `scrape()` raises `RefetchRequestedError`
    * verify a second job's `scrape()` returns the scraper's result, and the fetcher was asked for the URL twice
    """
    scraper = RefetchingScraper(RefetchRequestedError("busy"))
    fetcher = FakeFetcher(
        pages=[
            Page(url=URL, final_url=URL, html="", status=503),
            Page(url=URL, final_url=URL, html="", status=200),
        ]
    )
    relay = delete_at_teardown(ScrapeJob.Relay())
    registry = FakeRegistry({URL: scraper})

    with raises(RefetchRequestedError):
        ScrapeJob(URL, registry, fetcher=fetcher, relay=relay).scrape()  # type: ignore[arg-type]
    result = ScrapeJob(URL, registry, fetcher=fetcher, relay=relay).scrape()  # type: ignore[arg-type]

    assert result == scraper.result
    assert fetcher.calls == [URL, URL]


# region the pause before a re-fetch (#369)


@mark.parametrize(
    ("refetch", "expected"), [param(1, 5.0, id="first"), param(2, 10.0, id="second"), param(5, 25.0, id="fifth")]
)
def test_each_refetch_waits_its_number_times_a_draw_from_the_range(refetch: int, expected: float) -> None:
    """The n-th re-fetch waits n times a draw, so the waits run 5, 10, 15... for a draw of 5.

    **Test steps:**

    * call `refetch_delay` for the parametrized re-fetch number, with a chooser that always draws 5
    * verify the delay is that number times 5
    """
    assert refetch_delay((4.0, 6.0), refetch, lambda _low, _high: 5.0) == expected


def test_the_draw_is_taken_from_the_requested_range() -> None:
    """The range the request named is what is drawn from -- the growth multiplies the draw, not the range.

    **Test steps:**

    * call `refetch_delay` for the third re-fetch with the default range and a chooser recording its bounds
    * verify the chooser was called once, with the default range unscaled
    """
    seen: list[tuple[float, float]] = []

    def choose(low: float, high: float) -> float:
        seen.append((low, high))
        return low

    refetch_delay(DEFAULT_REFETCH_DELAY, 3, choose)

    assert seen == [DEFAULT_REFETCH_DELAY]


# endregion
