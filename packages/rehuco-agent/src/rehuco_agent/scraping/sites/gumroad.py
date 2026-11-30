"""Gumroad product pages (#727).

A product page is served whole by a plain fetch with a browser User-Agent, so :attr:`Gumroad.needs_browser` is false
(checked 2026-11-30 through `~.http_fetcher.HttpPageFetcher`). tutcatalogpy2's selectors (``h3.author-byline``,
``blockquote.product-description``) are not reused: the page is an Inertia app, and its data is one JSON object in the
``data-page`` attribute of ``#app``, read first. For a product page its ``component`` is ``Products/Show``
(``Products/Profile/Show`` under ``?layout=profile``) and ``props.product`` holds the name, the seller, the
description's HTML, the ``covers``, the ids and the page's own address (``long_url``). The ``schema.org`` ``Product``
in ``application/ld+json`` is the fallback, for a page whose props are gone or renamed: it has the name, the brand
(the seller, without a profile link), a summary, the cover, the address and the ``sku`` (the permalink).

A product's page is ``gumroad.com/l/<permalink>`` or ``<creator>.gumroad.com/l/<permalink>``, the first redirecting to
the second, as the short ``gum.co/<permalink>`` an older link may name does. A cover is downloaded as uploaded
(``original_url``), not as the 670-pixel rendition the page shows (``url``). The images a description embeds are
downloaded too, after the covers, and the description names them by their slots. A YouTube embed's poster is
stated at 480x360 (``hqdefault``): the scraper asks YouTube for the larger ones itself, in
:data:`YOUTUBE_POSTER_NAMES`' order, and keeps the stated one when the video has neither. The image the player
shows is set by its script, so neither the embed page nor YouTube's oEmbed answer names a larger one (checked
2026-11-30). Price, ratings, sales counts and the product's files are left alone.
"""

import json
import re
from typing import Final
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from bs4.element import Tag

from ..html_markdown import HtmlMarkdown
from ..http_fetcher import USER_AGENT
from ..markdown_images import rewrite_markdown_images
from ..results import Page, ScrapedImage, ScrapeResult

HOST: Final = "gumroad.com"
"""The bare host; a creator's page is served from a subdomain of it."""

PRODUCT_PATH: Final = re.compile(r"^/l/[^/]+/?$")
"""A product page's path, ``/l/<permalink>``: a creator's profile, the discover pages and the rest are not one."""

SHORT_HOST: Final = "gum.co"
"""The short-link host, which redirects to the product's page."""

SHORT_PATH: Final = re.compile(r"^/(?:l/)?[^/]+/?$")
"""A short link's path, ``/<permalink>`` or ``/l/<permalink>``."""

PRODUCT_COMPONENTS: Final = frozenset({"Products/Show", "Products/Profile/Show"})
"""The Inertia components a product page is rendered by: the plain page, and the one inside the creator's profile
(``?layout=profile``). Both carry the same ``props.product``."""

YOUTUBE_POSTER: Final = re.compile(r"^https://i\.ytimg\.com/vi/([\w-]+)/\w+\.jpg$")
"""A YouTube video's poster as an embed cover states it, capturing the video's id."""

YOUTUBE_POSTER_URL: Final = "https://i.ytimg.com/vi/{video}/{name}.jpg"
"""Where YouTube serves one of a video's posters."""

YOUTUBE_POSTER_NAMES: Final = ("maxresdefault", "sddefault")
"""The posters larger than the stated ``hqdefault`` (480x360), largest first: 1280x720, which only a video
uploaded in HD has, then 640x480. The names carry no size; these are YouTube's own."""

POSTER_PROBE_TIMEOUT_SECONDS: Final = 10
"""How long one question to YouTube about a poster waits before the stated one is kept."""

MAX_IMAGE_SLOT: Final = 99
"""The last screenshot slot, ``<stem>99``, the two digits allow."""


class Gumroad:
    """The built-in Gumroad scraper: proves itself to :class:`~.registry.ScraperRegistry` by shape, never by
    importing :class:`~.protocols.SiteScraper`.
    """

    label = "Gumroad"
    publisher = "Gumroad"
    site_name = "Gumroad"
    site_url = "https://gumroad.com"
    needs_browser = False

    def matches(self, url: str) -> bool:
        """Whether ``url`` is a Gumroad product page, or a short link to one.

        :param url: the URL a scrape was asked to run against.
        :returns: whether this scraper should run for it.
        """
        parsed = urlparse(url)
        host = parsed.netloc.lower()
        if host == SHORT_HOST:
            return SHORT_PATH.match(parsed.path) is not None
        return (host == HOST or host.endswith("." + HOST)) and PRODUCT_PATH.match(parsed.path) is not None

    def scrape_page(self, page: Page) -> ScrapeResult:
        """Parse a product page.

        :param page: the page :meth:`matches` accepted.
        :returns: whatever fields, description and images the page has, its ``url`` always among the fields; an
            unrelated page yields an empty result.
        """
        soup = BeautifulSoup(page.html, "html.parser")
        product = self.__find_props_product(soup)
        if product is not None:
            return self.__scrape_props(product, page.final_url)
        ld_product = self.__find_ld_product(soup)
        if ld_product is not None:
            return self.__scrape_ld(ld_product, page.final_url)
        return ScrapeResult(fields={}, description=None, images=())

    @staticmethod
    def __find_props_product(soup: BeautifulSoup) -> dict[str, object] | None:
        """The product in the Inertia props of ``#app``'s ``data-page``, when the page is a product page.

        :param soup: the parsed page.
        :returns: ``props.product``, or `None` when the props are absent, unreadable or another page's.
        """
        app = soup.select_one("#app[data-page]")
        if not isinstance(app, Tag):
            return None
        try:
            data = json.loads(str(app["data-page"]))
        except ValueError:
            return None
        if not isinstance(data, dict) or data.get("component") not in PRODUCT_COMPONENTS:
            return None
        props = data.get("props")
        product = props.get("product") if isinstance(props, dict) else None
        return product if isinstance(product, dict) else None

    @staticmethod
    def __find_ld_product(soup: BeautifulSoup) -> dict[str, object] | None:
        """The page's ``schema.org`` ``Product``, from its ``application/ld+json`` scripts.

        :param soup: the parsed page.
        :returns: the object, or `None` when no script holds one.
        """
        for script in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(script.string or "")
            except TypeError, ValueError:
                continue
            candidates = data.get("@graph", [data]) if isinstance(data, dict) else []
            for candidate in candidates:
                if isinstance(candidate, dict) and candidate.get("@type") == "Product":
                    return candidate
        return None

    @staticmethod
    def __text(value: object) -> str:
        """A name as typed by its seller, its trailing, doubled and non-breaking spaces folded.

        :param value: what the page gives for the name.
        :returns: the name, empty when it is not a string.
        """
        return " ".join(value.split()) if isinstance(value, str) else ""

    @staticmethod
    def __page_url(stated: object, final_url: str) -> str:
        """The product's own address when the page states one, else where the fetch landed, without its query.

        :param stated: the address the page states, if any.
        :param final_url: where the fetch landed.
        :returns: the address to record.
        """
        if isinstance(stated, str) and stated.strip():
            return urljoin(final_url, stated.strip())
        return urlparse(final_url)._replace(query="", fragment="").geturl()

    @classmethod
    def __scrape_props(cls, product: dict[str, object], final_url: str) -> ScrapeResult:
        """The result read from the props: the fields, the description, the covers and the description's own images.

        :param product: the props' product.
        :param final_url: where the fetch landed.
        :returns: the result.
        """
        fields: dict[str, object] = {"url": cls.__page_url(product.get("long_url"), final_url)}
        title = cls.__text(product.get("name"))
        if title:
            fields["title"] = title
        seller = product.get("seller")
        name = cls.__text(seller.get("name")) if isinstance(seller, dict) else ""
        if isinstance(seller, dict) and name:
            profile = seller.get("profile_url")
            fields["authors"] = [
                {"name": name, "url": urljoin(final_url, profile)} if isinstance(profile, str) else name
            ]
        permalink = product.get("permalink")
        if isinstance(permalink, str) and permalink:
            fields["site_id"] = permalink

        covers = cls.__scrape_covers(product, final_url)
        html = product.get("description_html")
        description = HtmlMarkdown.convert(html) if isinstance(html, str) else ""
        rewritten, embedded = rewrite_markdown_images(description, None, first_slot=len(covers))
        if len(covers) + len(embedded) > MAX_IMAGE_SLOT + 1:
            # more than the slots hold: the description keeps its links to the site, and only the covers are fetched
            rewritten, embedded = description, ()
        embedded = tuple(ScrapedImage(image.slot, urljoin(final_url, image.url), None) for image in embedded)
        return ScrapeResult(fields=fields, description=rewritten or None, images=covers + embedded)

    @staticmethod
    def __largest_poster(url: str) -> str:
        """A YouTube poster's largest sibling that YouTube has; any other poster, or none larger, as stated.

        :param url: the poster a cover states.
        :returns: the address to download.
        """
        match = YOUTUBE_POSTER.match(url)
        if match is None:
            return url
        for name in YOUTUBE_POSTER_NAMES:
            candidate = YOUTUBE_POSTER_URL.format(video=match[1], name=name)
            try:
                response = requests.head(
                    candidate, headers={"User-Agent": USER_AGENT}, timeout=POSTER_PROBE_TIMEOUT_SECONDS
                )
            except requests.RequestException:
                return url
            if response.ok:
                return candidate
        return url

    @classmethod
    def __scrape_covers(cls, product: dict[str, object], final_url: str) -> tuple[ScrapedImage, ...]:
        """The covers, the main one first, each once: an image as uploaded, a video or an embed by its poster.

        :param product: the props' product.
        :param final_url: where the fetch landed, which a relative address is resolved against.
        :returns: the images, from slot 0.
        """
        covers = product.get("covers")
        if not isinstance(covers, list):
            return ()
        entries = [cover for cover in covers if isinstance(cover, dict)]
        entries.sort(key=lambda cover: cover.get("id") != product.get("main_cover_id"))
        urls: list[str] = []
        for cover in entries:
            if cover.get("type") == "image":
                # the file as uploaded; `url` is a 670-pixel rendition of it
                url = cover.get("original_url") or cover.get("url")
            else:
                # a video or an embed (`oembed`) only has a poster
                url = cover.get("thumbnail")
                url = cls.__largest_poster(urljoin(final_url, url)) if isinstance(url, str) and url else None
            if isinstance(url, str) and url and url not in urls:
                urls.append(url)
        return tuple(
            ScrapedImage(slot=slot, url=urljoin(final_url, url), referrer=None)
            for slot, url in enumerate(urls[: MAX_IMAGE_SLOT + 1])
        )

    @classmethod
    def __scrape_ld(cls, product: dict[str, object], final_url: str) -> ScrapeResult:
        """The result read from the ``Product`` object, the fallback: what it states and nothing guessed.

        :param product: the page's ``Product``.
        :param final_url: where the fetch landed.
        :returns: the result.
        """
        fields: dict[str, object] = {"url": cls.__page_url(product.get("url"), final_url)}
        title = cls.__text(product.get("name"))
        if title:
            fields["title"] = title
        brand = product.get("brand")
        seller = cls.__text(brand.get("name")) if isinstance(brand, dict) else ""
        if seller:
            fields["authors"] = [seller]
        sku = product.get("sku")
        if isinstance(sku, str) and sku:
            fields["site_id"] = sku
        summary = product.get("description")
        image = product.get("image")
        return ScrapeResult(
            fields=fields,
            description=summary if isinstance(summary, str) and summary else None,
            images=(ScrapedImage(slot=0, url=urljoin(final_url, image), referrer=None),)
            if isinstance(image, str) and image
            else (),
        )
