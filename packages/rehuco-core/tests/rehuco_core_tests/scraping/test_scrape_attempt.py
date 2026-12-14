"""Tests for `ScrapeAttempt`: one scrape, run in place (#269, #278, #368, #761)."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from pytest import mark, param, raises
from rehuco_core.scraping.protocols import FetchError, LoginRequiredError, RefetchRequestedError
from rehuco_core.scraping.results import Page, ScrapeResult
from rehuco_core.scraping.scrape_attempt import (
    DEFAULT_REFETCH_DELAY,
    LoginRequiredScrapeError,
    ScrapeAttempt,
    ScrapeError,
    refetch_delay,
)
from rehuco_core.scraping.scrapers_settings import ScrapersSettings
from requests import RequestException

URL = "https://example.com/page"
REDIRECTED_URL = "https://redirected.example.com/page"
SETTINGS: Final = ScrapersSettings(data_folder=Path(Path.cwd().anchor) / "data")
"""Settings ticking nothing; nothing is read in their data folder."""


# duplicate-code: deliberately the same fakes as the agent's test_scrape_job.py, which runs this attempt as a job
# pylint: disable=duplicate-code
@dataclass
class FakeScraper:  # pylint: disable=missing-function-docstring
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


# pylint: enable=duplicate-code


class RefetchingScraper(FakeScraper):
    """Asks for a re-fetch of every page answered with a 503, and scrapes every other page normally."""

    def __init__(self, request: RefetchRequestedError) -> None:
        super().__init__(result=ScrapeResult(fields={"title": "T"}, description=None, images=()))
        self.request = request

    def scrape_page(self, page: Page) -> object:
        if page.status == 503:
            raise self.request
        return self.result


def test_scrape_raises_for_no_matching_scraper() -> None:
    """`scrape()` raises `ScrapeError` (what the agent's job and the CLI run) rather than returning
    `None`.

    **Test steps:**

    * build a job over a registry no scraper matches
    * verify `scrape()` raises `ScrapeError` naming the host
    """
    job = ScrapeAttempt(URL, FakeRegistry({}), fetcher=FakeFetcher(), settings=SETTINGS)  # type: ignore[arg-type]

    with raises(ScrapeError, match="No scraper matches example.com"):
        job.scrape()


def test_a_login_required_error_from_scrape_page_becomes_a_login_message() -> None:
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
    job = ScrapeAttempt(URL, registry, page=page, settings=SETTINGS)  # type: ignore[arg-type]

    with raises(LoginRequiredScrapeError, match="Gated needs a login.*example.com"):
        job.scrape()


def test_a_login_required_error_from_the_fetcher_becomes_a_login_message() -> None:
    """A fetcher detecting a login wall (`HttpPageFetcher`'s 401/403 case) becomes the same
    `LoginRequiredScrapeError` a scraper's own parsing would raise (#278).

    **Test steps:**

    * build a job whose fetcher raises `LoginRequiredError`
    * verify `scrape()` raises `LoginRequiredScrapeError` naming the scraper and the host
    """
    registry = FakeRegistry({URL: FakeScraper(label="Gated")})
    fetcher = FakeFetcher(error=LoginRequiredError("401"))
    job = ScrapeAttempt(URL, registry, fetcher=fetcher, settings=SETTINGS)  # type: ignore[arg-type]

    with raises(LoginRequiredScrapeError, match="Gated needs a login.*example.com"):
        job.scrape()


def test_scrape_raises_when_the_fetcher_raises_fetcherror() -> None:
    """`scrape()` wraps a `FetchError` (the browser fetcher's own failure mode) as a `ScrapeError`, the
    same as a `requests.RequestException` (#278).

    **Test steps:**

    * build a job whose fetcher raises `FetchError`
    * verify `scrape()` raises `ScrapeError` saying it could not fetch
    """
    registry = FakeRegistry({URL: FakeScraper()})
    fetcher = FakeFetcher(error=FetchError("could not start the browser"))
    job = ScrapeAttempt(URL, registry, fetcher=fetcher, settings=SETTINGS)  # type: ignore[arg-type]

    with raises(ScrapeError, match="Could not fetch"):
        job.scrape()


def test_scrape_raises_when_the_fetch_fails() -> None:
    """`scrape()` raises `ScrapeError` when the fetcher raises, rather than returning `None`.

    **Test steps:**

    * build a job whose fetcher raises `requests.RequestException`
    * verify `scrape()` raises `ScrapeError` saying it could not fetch
    """
    registry = FakeRegistry({URL: FakeScraper()})
    job = ScrapeAttempt(
        URL,
        registry,  # type: ignore[arg-type]
        fetcher=FakeFetcher(error=RequestException("boom")),
        settings=SETTINGS,
    )

    with raises(ScrapeError, match="Could not fetch"):
        job.scrape()


def test_a_bare_refetch_request_is_filled_with_the_same_url_and_the_default_delay() -> None:
    """A request naming neither a URL nor a range is a plain retry of the same URL after the job-wide
    default pause (#368).

    **Test steps:**

    * build a job whose fetch answers 503 and whose scraper asks for a re-fetch naming only a message
    * verify `scrape()` raises `RefetchRequestedError` carrying the job's URL, the default delay and the message
    """
    registry = FakeRegistry({URL: RefetchingScraper(RefetchRequestedError("busy"))})
    fetcher = FakeFetcher(page=Page(url=URL, final_url=URL, html="", status=503))
    job = ScrapeAttempt(URL, registry, fetcher=fetcher, settings=SETTINGS)  # type: ignore[arg-type]

    with raises(RefetchRequestedError) as caught:
        job.scrape()

    assert (caught.value.url, caught.value.delay, caught.value.message) == (URL, DEFAULT_REFETCH_DELAY, "busy")


def test_a_scraper_ignoring_an_error_status_fails_as_the_fetch_used_to() -> None:
    """A scraper that parses a 503 page instead of asking again fails with the same "Could not fetch"
    the fetcher itself used to raise, so a scraper unaware of statuses behaves exactly as before (#368).

    **Test steps:**

    * build a job whose fetch answers 503 and whose scraper does not ask for a re-fetch
    * verify `scrape()` raises `ScrapeError` saying it could not fetch the URL, with HTTP 503
    """
    registry = FakeRegistry({URL: FakeScraper()})
    fetcher = FakeFetcher(page=Page(url=URL, final_url=URL, html="", status=503))
    job = ScrapeAttempt(URL, registry, fetcher=fetcher, settings=SETTINGS)  # type: ignore[arg-type]

    with raises(ScrapeError, match=f"Could not fetch {URL}: HTTP 503"):
        job.scrape()


def test_a_page_after_a_503_is_scraped_normally() -> None:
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
    registry = FakeRegistry({URL: scraper})

    with raises(RefetchRequestedError):
        ScrapeAttempt(URL, registry, fetcher=fetcher, settings=SETTINGS).scrape()  # type: ignore[arg-type]
    result = ScrapeAttempt(URL, registry, fetcher=fetcher, settings=SETTINGS).scrape()  # type: ignore[arg-type]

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
