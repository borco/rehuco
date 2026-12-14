"""What a scraper is, structurally ([[acquisition-tooling#scraper-protocols]]).

Two roles, both plain `Protocol`: something that turns a URL into a :class:`~.results.Page` over HTTP,
and something that turns a fetched `Page` into a :class:`~.results.ScrapeResult` for one site. Neither
needs a base class or an import from this package to be satisfied -- a user's own script in the scripts
folder ([[acquisition-tooling#scraper-registry]]) can define a class that never heard of this module and
still be picked up, as long as its shape matches.
"""

from collections.abc import Mapping
from typing import Final, Protocol, runtime_checkable

from .results import Page, ScrapeResult


class FetchError(Exception):
    """A `PageFetcher` could not produce a page -- a browser session failed to start, or the driver
    itself raised ([[acquisition-tooling#browser-persona]]). `~.http_fetcher.HttpPageFetcher` raises
    `requests.RequestException` instead, which `~.scrape_attempt.ScrapeAttempt` catches alongside this one."""


class LoginRequiredError(Exception):
    """Raised by :meth:`SiteScraper.scrape_page` when a fetched page is a login wall rather than the
    page it asked for ([[acquisition-tooling#browser-persona]]).

    Only the scraper itself knows what its site's login wall looks like, so detecting one is the
    scraper's job, not the fetcher's -- `~.http_fetcher.HttpPageFetcher` raises it too, but only for the
    one generic signal a plain HTTP fetch has: a ``401``/``403`` status.
    """


class PageGoneError(Exception):
    """Raised by a scraper that finds the item no longer public -- Fab's listing answering 404, a delisted product --
    with the sentence to show ([[acquisition-tooling#scraper-protocols]], #701).

    Not a re-fetch, which asks the same site again: the item is gone, and a drop fails with this message as it is. It
    is the scraper's to raise, since only the scraper knows a 404 of its own API from a 404 of anything else.
    """


class RefetchRequestedError(Exception):
    """Raised by :meth:`SiteScraper.scrape_page` to ask for the page again after a pause, optionally from
    another URL ([[acquisition-tooling#scrape-job]]) -- the answer to a transient refusal, such as a
    ``503`` (:attr:`~.results.Page.status`), that only the site's own scraper knows how to read.

    Not a failure: `~.scrape_attempt.ScrapeAttempt` turns it into a re-fetch request, and whoever runs the scrape
    schedules the next attempt, up to `~.scrape_attempt.MAX_REFETCHES` of them.

    :param message: a short, user-facing reason, e.g. ``"ArtStation answered 503"``.
    :param url: the URL to fetch next; `None` fetches the same one again.
    :param delay: the ``(min, max)`` range in seconds the *first* re-fetch's pause is drawn from -- the
        n-th waits n times a draw (`~.scrape_attempt.refetch_delay`); `None` uses
        `~.scrape_attempt.DEFAULT_REFETCH_DELAY`.
    """

    def __init__(self, message: str, *, url: str | None = None, delay: tuple[float, float] | None = None) -> None:
        super().__init__(message)
        self.message: Final = message
        self.url: Final = url
        self.delay: Final = delay


@runtime_checkable
# one method is the design, not an omission -- see the docstring above
# pylint: disable-next=too-few-public-methods
class PageFetcher(Protocol):
    """Turns a URL into a fetched page. The default (:class:`~.http_fetcher.HttpPageFetcher`) does this
    over plain HTTP; a scraper whose :attr:`SiteScraper.needs_browser` is `True`, or that the user
    ticked **Use browser** for, is fetched through the persona browser instead
    (:class:`~.browser_fetcher.BrowserPageFetcher`, [[acquisition-tooling#browser-persona]]).
    """

    def fetch(self, url: str) -> Page:  # pyright: ignore[reportReturnType]
        """Fetch ``url`` and report where it actually landed.

        :param url: the address to fetch.
        :returns: the fetched page.
        :raises FetchError: the fetch failed.
        :raises LoginRequiredError: the fetch landed on a login wall.
        """


@runtime_checkable
class SiteScraper(Protocol):
    """What every scraper is: something that claims a host and turns one of its pages into a result.

    Scoped to a **site** -- :attr:`label`, :attr:`publisher` and :meth:`matches` are all facts about the
    site, not about any one page -- even though its one method, :meth:`scrape_page`, is called once per
    page. A concrete class satisfies this by having the right shape, never by inheriting from it or
    importing it: :class:`~.registry.ScraperRegistry` checks with `isinstance`, which is what lets a
    user's own script in the scripts folder work with no import of this package at all.

    **One method, not one per resource type** ([[acquisition-tooling#scraper-protocols]]): a
    :class:`~.results.ScrapeResult`'s fields are an unvalidated mapping, so there is nothing left for a
    per-type dispatch to decide that :meth:`scrape_page` doesn't already answer by itself.
    """

    @property
    def label(self) -> str:  # pyright: ignore[reportReturnType]
        """How this scraper names itself, e.g. ``"ArtStation"``."""

    @property
    def publisher(self) -> str:  # pyright: ignore[reportReturnType]
        """The publisher this scraper fills into a scraped result's ``publisher`` field."""

    @property
    def site_name(self) -> str:  # pyright: ignore[reportReturnType]
        """What to display for a link to this scraper's site, on the Scrapers settings page's table
        row -- what to show, as opposed to :attr:`site_url`, where clicking it takes the user
        ([[acquisition-tooling#browser-persona]])."""

    @property
    def site_url(self) -> str:  # pyright: ignore[reportReturnType]
        """Where a click on :attr:`site_name` takes the user -- opened in the persona browser through
        `~.browser_fetcher.PersonaBrowser.open_for_login`, never through Selenium, so it is exactly as
        eligible to sign in as **Open the browser** itself is ([[acquisition-tooling#browser-persona]]).
        A new tab if the persona browser is already open, a fresh window otherwise."""

    @property
    def needs_browser(self) -> bool:  # pyright: ignore[reportReturnType]
        """Whether this scraper is always fetched through the persona browser
        ([[acquisition-tooling#browser-persona]]) rather than plain HTTP.

        `True` for a scraper that cannot read its site without a real browser session (a paywalled or
        members-only page); every other scraper answers `False` and may still be routed through the
        browser by the user's own **Use browser** choice on the Scrapers settings page.
        """

    def matches(self, url: str) -> bool:  # pyright: ignore[reportReturnType]
        """Whether this scraper handles ``url``, ordinarily a host test.

        :param url: the URL a scrape was asked to run against.
        :returns: whether this scraper should run for it.
        """

    def scrape_page(self, page: Page) -> ScrapeResult | Mapping[str, object]:  # pyright: ignore[reportReturnType]
        """Parse a fetched page into a result.

        :param page: the page :meth:`matches` accepted.
        :returns: whatever fields, description and images this scraper found, either as a `ScrapeResult`
            or as its JSON-shaped mapping ([[acquisition-tooling#scraper-protocols]]) -- a plain script
            can return the mapping directly, with no import of this package at all.
            `~.results.ScrapeResult.coerce` normalizes either form, and validates it, before it is used.
        :raises LoginRequiredError: the page is a login wall.
        :raises RefetchRequestedError: the page is a transient refusal worth asking for again.
        :raises PageGoneError: the page says its item is no longer public.
        """


@runtime_checkable
class FetchingScraper(SiteScraper, Protocol):
    """A scraper that does its own downloads: the one page the app would fetch for it holds too little, so it is handed
    the fetcher instead and asks for what it needs ([[acquisition-tooling#scraper-protocols]], #701).

    Fab's listing page is a shell; its data is JSON at another address, and a format's size and engine versions are at
    one more address each. An optional second protocol: a scraper that has :meth:`scrape_url` is called through it,
    *instead of* :meth:`~SiteScraper.scrape_page` and with no page fetched for it first; every other scraper, a user's
    script included, is unchanged.
    """

    def scrape_url(
        self,
        url: str,
        fetcher: PageFetcher,
    ) -> ScrapeResult | Mapping[str, object]:  # pyright: ignore[reportReturnType]
        """Read the item at ``url``, fetching what it needs.

        :param url: the URL a scrape was asked to run against, as dropped.
        :param fetcher: what to fetch with: plain HTTP, or the persona browser where the scraper needs it or the user
            ticked **Use browser** (`~.scrape_attempt.ScrapeAttempt`), so a scraper never picks one itself.
        :returns: what :meth:`~SiteScraper.scrape_page` returns.
        :raises FetchError: a fetch failed; so may `requests.RequestException`, both reported as "Could not fetch".
        :raises LoginRequiredError: a fetch landed on a login wall.
        :raises RefetchRequestedError: the whole scrape is worth asking for again.
        :raises PageGoneError: the item is no longer public.
        """
