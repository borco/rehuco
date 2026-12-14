"""Tests for `scrape_with_refetches`: one scrape run in place, re-fetching as its scraper asks (#368, #369, #761)."""

from pathlib import Path
from typing import Final

from pytest import raises
from pytest_mock import MockerFixture
from rehuco_core.scraping.protocols import RefetchRequestedError
from rehuco_core.scraping.refetching import scrape_with_refetches
from rehuco_core.scraping.registry import ScraperRegistry
from rehuco_core.scraping.results import Page, ScrapeResult
from rehuco_core.scraping.scrape_attempt import MAX_REFETCHES, ScrapeError
from rehuco_core.scraping.scrapers_settings import ScrapersSettings

from .test_scrape_attempt import FakeScraper

URL: Final = "https://example.com/page"
SETTINGS: Final = ScrapersSettings(data_folder=Path(Path.cwd().anchor) / "data")
"""Settings ticking nothing; nothing is read in their data folder."""


class RefetchingScraper(FakeScraper):
    """Asks for the next URL on every page answered with a 503."""

    def scrape_page(self, page: Page) -> object:
        """Ask again on a 503, else answer the result.

        :param page: the fetched page.
        :returns: the result.
        """
        if page.status == 503:
            raise RefetchRequestedError("Example answered 503", url=f"{URL}?retry", delay=(1.0, 2.0))
        return self.result


def registry_of(mocker: MockerFixture, scraper: FakeScraper) -> ScraperRegistry:
    """A registry whose `find` answers ``scraper`` for every URL.

    :param mocker: pytest-mock fixture.
    :param scraper: what it finds.
    :returns: the registry.
    """
    registry = mocker.Mock(spec=ScraperRegistry)
    registry.find.return_value = scraper
    return registry


def test_a_refetch_sleeps_a_draw_and_fetches_the_url_it_named(mocker: MockerFixture) -> None:
    """A re-fetch request sleeps a delay drawn from its range and fetches the URL it named; the first attempt that
    produces a result is the answer, with its scraper's publisher and the page it read (#762), and each wait is
    announced before it starts (#368).

    **Test steps:**

    * fetch a 503 then a 200, the scraper asking again on the 503
    * run the scrape with a draw of 1.5 and a recording sleep and announcer
    * verify one sleep of 1.5, both URLs fetched, the result returned with the publisher and the re-fetched page,
      and the wait announced
    """
    scraper = RefetchingScraper(result=ScrapeResult(fields={"title": "T"}, description=None, images=()))
    fetch = mocker.patch(
        "rehuco_core.scraping.http_fetcher.HttpPageFetcher.fetch",
        side_effect=[
            Page(url=URL, final_url=URL, html="", status=503),
            Page(url=f"{URL}?retry", final_url=f"{URL}?retry", html="", status=200),
        ],
    )
    sleep, lines = mocker.Mock(), []

    scraped = scrape_with_refetches(
        URL, registry_of(mocker, scraper), SETTINGS, announce=lines.append, sleep=sleep, choose=lambda _lo, _hi: 1.5
    )

    sleep.assert_called_once_with(1.5)
    assert [entry.args[0] for entry in fetch.call_args_list] == [URL, f"{URL}?retry"]
    assert scraped.result.fields == {"title": "T"}
    assert (scraped.publisher, scraped.page_url) == ("Fake Co", f"{URL}?retry")
    assert lines == [f"Example answered 503 — trying {URL}?retry in 2 s (attempt 2 of {MAX_REFETCHES + 1})"]


def test_a_scraper_still_asking_after_the_last_refetch_fails(mocker: MockerFixture) -> None:
    """A scraper still asking after `MAX_REFETCHES` re-fetches ends the scrape with the last reason (#368).

    **Test steps:**

    * fetch a 503 every time
    * run the scrape
    * verify it fails naming every fetch, after `MAX_REFETCHES` sleeps
    """
    scraper = RefetchingScraper(result=ScrapeResult(fields={}, description=None, images=()))
    fetch = mocker.patch(
        "rehuco_core.scraping.http_fetcher.HttpPageFetcher.fetch",
        return_value=Page(url=URL, final_url=URL, html="", status=503),
    )
    sleep = mocker.Mock()

    with raises(ScrapeError, match=f"Example answered 503 — gave up after {MAX_REFETCHES + 1} failed fetches"):
        scrape_with_refetches(
            URL, registry_of(mocker, scraper), SETTINGS, announce=mocker.Mock(), sleep=sleep, choose=min
        )

    assert fetch.call_count == MAX_REFETCHES + 1
    assert sleep.call_count == MAX_REFETCHES


def test_each_refetch_waits_longer_than_the_last(mocker: MockerFixture) -> None:
    """The n-th re-fetch sleeps n times a draw from the range, so a site still refusing is given more room
    each time rather than the same few seconds again (#369).

    **Test steps:**

    * fetch a 503 every time, with a draw of 5
    * run the scrape to its end
    * verify the sleeps were 5, 10, 15 ... one per re-fetch
    """
    scraper = RefetchingScraper(result=ScrapeResult(fields={}, description=None, images=()))
    mocker.patch(
        "rehuco_core.scraping.http_fetcher.HttpPageFetcher.fetch",
        return_value=Page(url=URL, final_url=URL, html="", status=503),
    )
    sleep = mocker.Mock()

    with raises(ScrapeError):
        scrape_with_refetches(
            URL,
            registry_of(mocker, scraper),
            SETTINGS,
            announce=mocker.Mock(),
            sleep=sleep,
            choose=lambda _lo, _hi: 5.0,
        )

    assert [entry.args[0] for entry in sleep.call_args_list] == [5.0 * n for n in range(1, MAX_REFETCHES + 1)]
