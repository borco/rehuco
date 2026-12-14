"""Cubebrush product pages (#751).

A product page is served whole to a plain fetch with a browser User-Agent (checked 2026-12-09 through
`~.http_fetcher.HttpPageFetcher`), so :attr:`Cubebrush.needs_browser` is false. Its ``application/ld+json`` ``@graph``
is read first: the ``Product`` holds the title and the page's own address, and the ``BreadcrumbList`` the seller's name
and store address. The ``Product``'s description is cut to 500 characters and its image is a 304-pixel crop, so the
description is the page's own ``.pp-desc-body`` and the images are the gallery's. The page's classes are Cubebrush's own
names (``pp-``, ``dpp-``, ``dpt-``), never hashes, and the page is English only.

A product is ``cubebrush.co/<seller>/products/<id>/<slug>``; the ``<id>`` is the item's alphanumeric id (``v0bwcg``),
and a page is served for it whatever slug, or none, follows. An address that names no product is answered with the
seller's page (``200``), which carries no ``Product``: it yields an empty result. An item with a page of its own (a
course sold on a custom landing page) has the ``Product`` and no gallery or description, so the page's ``og:image`` is
its one image and nothing else is filled.

The gallery (*Preview N of M*) is every image the page shows, the first the cover: an image slide is downloaded as the
lightbox opens it (``data-cb-lightbox-src``), a video slide by its poster, which is the cover. A slide that plays a
YouTube video names it (``data-v3--product--video-cover-video-url-value``), and that video's poster follows the
slide's own, at the largest size YouTube has (:class:`~.youtube_posters.YoutubePosters`). A course's page opens with
a banner (``.op-screen``) that shows the cover again, and it is downloaded too when the gallery has not given it. A
poster and the banner name the cover's 960-pixel rendition (``webp_big_``); the one the lightbox opens for a cover
(``webp_retina_big_``, up to 1920 pixels, checked 2026-12-09) is downloaded in its place. The *Previews* sheet of
some products only repeats the gallery's images.

Beside the description, the page's *At a glance* statistics and its chips (*Formats*) are kept under
``## Product details``. The file list (*You will get N files*), the price, the sales and comments, and the
*Course content* tab (the file names again) are left out. ``formats`` are the chips that name a file extension and
``level`` a *Level* statistic that is one of the schema's; the page has no software or version to fill
``compatibility`` from, and no release date, so ``released`` is the ``Product``'s ``datePublished`` when it ever has
one and absent otherwise.
"""

import json
import re
from typing import Final
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
from bs4.element import Tag

from ..html_markdown import HtmlMarkdown
from ..results import Page, ScrapedImage, ScrapeResult
from ..youtube_posters import YoutubePosters

HOSTS: Final = frozenset({"cubebrush.co", "www.cubebrush.co"})
"""The hosts a product is served from."""

PRODUCT_PATH: Final = re.compile(r"^/[^/]+/products/([^/]+)(?:/[^/]+)?/?$")
"""A product page's path, ``/<seller>/products/<id>/<slug>``, capturing the id; the slug is optional, and the seller's
page, its other tabs and the listings are not a product."""

LEVELS: Final = ("beginner", "intermediate", "advanced")
"""The levels the page's *Level* statistic may state, as the scrape-result schema spells them."""

MAX_IMAGE_SLOT: Final = 99
"""The last screenshot slot, ``<stem>99``, the two digits allow."""

EMAIL_PROTECTION_MARK: Final = "/cdn-cgi/l/email-protection#"
"""Where, in the address of a link, the hex of an address Cloudflare hides begins."""

VIDEO_URL_ATTRIBUTE: Final = "data-v3--product--video-cover-video-url-value"
"""The attribute of a video slide's player that holds the address of the video it plays."""

BANNER_IMAGE: Final = re.compile(r"""url\(\s*["']?([^"')\s]+)""")
"""The image in the style of a course page's banner, ``background: #0e1320 url("<address>") ...``."""

COVER_RENDITION: Final = re.compile(r"(/cover/image/\d+/)webp_big_")
"""The cover's rendition a poster and the banner name, its directory captured."""

FULL_COVER_RENDITION: Final = r"\1webp_retina_big_"
"""What :data:`COVER_RENDITION` is replaced by: the rendition the lightbox opens for a cover."""

DETAILS_HEADING: Final = "## Product details"
"""The heading of the page's statistics and chips, in the description."""


class Cubebrush:
    """The built-in Cubebrush scraper: proves itself to :class:`~.registry.ScraperRegistry` by shape, never by
    importing :class:`~.protocols.SiteScraper`.
    """

    label = "Cubebrush"
    publisher = "Cubebrush"
    site_name = "Cubebrush"
    site_url = "https://cubebrush.co"
    needs_browser = False

    def matches(self, url: str) -> bool:
        """Whether ``url`` is a Cubebrush product page.

        :param url: the URL a scrape was asked to run against.
        :returns: whether this scraper should run for it.
        """
        parsed = urlparse(url)
        return parsed.netloc.lower() in HOSTS and PRODUCT_PATH.match(parsed.path) is not None

    def scrape_page(self, page: Page) -> ScrapeResult:
        """Parse a product page.

        :param page: the page :meth:`matches` accepted.
        :returns: whatever fields, description and images the page has, its ``url`` always among the fields; a page
            with no product (the seller's, when the id names none) yields an empty result.
        """
        soup = BeautifulSoup(page.html, "html.parser")
        graph = self.__find_graph(soup)
        product = next((node for node in graph if node.get("@type") == "Product"), None)
        heading = soup.select_one("h1.pp-title")
        if product is None and heading is None:
            return ScrapeResult(fields={}, description=None, images=())
        product = product or {}

        fields: dict[str, object] = {"url": self.__page_url(product.get("url"), page.final_url)}
        title = self.__text(product.get("name")) or (self.__text(heading.get_text()) if heading else "")
        if title:
            fields["title"] = title
        match = PRODUCT_PATH.match(urlparse(page.final_url).path) or PRODUCT_PATH.match(urlparse(page.url).path)
        if match is not None:
            fields["site_id"] = match[1]
        seller = self.__seller(graph, soup, page.final_url)
        if seller is not None:
            fields["authors"] = [seller]
        released = product.get("datePublished")
        if isinstance(released, str) and released[:10]:
            fields["released"] = released[:10]

        formats, details = self.__details(soup)
        if formats:
            fields["formats"] = formats
        level = next((value.lower() for key, value in details if key == "Level" and value.lower() in LEVELS), None)
        if level is not None:
            fields["level"] = [level]
        return ScrapeResult(
            fields=fields,
            description=self.__description(soup, details),
            images=self.__images(soup, product, page.final_url),
        )

    @staticmethod
    def __find_graph(soup: BeautifulSoup) -> list[dict[str, object]]:
        """The objects of the page's ``application/ld+json`` scripts, each ``@graph`` flattened.

        :param soup: the parsed page.
        :returns: the objects, empty when no script is readable.
        """
        nodes: list[dict[str, object]] = []
        for script in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(script.string or "")
            except TypeError, ValueError:
                continue
            candidates = data.get("@graph", [data]) if isinstance(data, dict) else []
            nodes.extend(candidate for candidate in candidates if isinstance(candidate, dict))
        return nodes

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
    def __seller(cls, graph: list[dict[str, object]], soup: BeautifulSoup, final_url: str) -> dict[str, str] | None:
        """The seller with their store's address: the breadcrumb's first step, else the page's *by* link.

        :param graph: the page's linked-data objects.
        :param soup: the parsed page.
        :param final_url: where the fetch landed, which a relative address is resolved against.
        :returns: the ``authors`` record, or `None` when the page names no seller.
        """
        for node in graph:
            steps = node.get("itemListElement") if node.get("@type") == "BreadcrumbList" else None
            first = steps[0] if isinstance(steps, list) and steps else None
            if isinstance(first, dict):
                name, store = cls.__text(first.get("name")), first.get("item")
                if name and isinstance(store, str) and store:
                    return {"name": name, "url": urljoin(final_url, store)}
        link = soup.select_one(".pp-seller .dpp-seller-by a[href]")
        name = cls.__text(link.get_text()) if link is not None else ""
        if link is None or not name:
            return None
        return {"name": name, "url": urljoin(final_url, str(link["href"]))}

    @classmethod
    def __details(cls, soup: BeautifulSoup) -> tuple[list[str], list[tuple[str, str]]]:
        """The page's *At a glance* statistics and its chips, and the file formats among the chips.

        :param soup: the parsed page.
        :returns: the formats (the chips that name a file extension, folded to lowercase), and every statistic and
            chip group as a label and its value, in page order.
        """
        formats: list[str] = []
        details: list[tuple[str, str]] = []
        for module in soup.select("section.dpt-mod"):
            for stat in module.select(".dpt-stat"):
                key, value = stat.select_one(".dpt-stat-k"), stat.select_one(".dpt-stat-v")
                if key is not None and value is not None:
                    details.append((cls.__text(key.get_text()), cls.__text(value.get_text(" "))))
            for group in module.select(".dpt-sub"):
                chips = group.find_next_sibling(class_="dpt-chips")
                if not isinstance(chips, Tag):
                    continue
                names = [cls.__text(chip.get_text()) for chip in chips.select(".dpt-chip")]
                if any(names):
                    details.append((cls.__text(group.get_text()), ", ".join(name for name in names if name)))
                    extensions = [cls.__text(ext.get_text()).lower() for ext in chips.select(".dpt-chip .ext")]
                    formats.extend(extension for extension in extensions if extension)
        return list(dict.fromkeys(formats)), [(key, value) for key, value in details if key and value]

    @staticmethod
    def __description(soup: BeautifulSoup, details: list[tuple[str, str]]) -> str | None:
        """The product's text as Markdown, then its details as a headed list.

        :param soup: the parsed page.
        :param details: what :meth:`__details` read.
        :returns: the description, or `None` when the page has neither.
        """
        body = soup.select_one(".pp-desc-body")
        if body is not None:
            Cubebrush.__reveal_emails(body)
        parts = [HtmlMarkdown.convert(str(body))] if body is not None else []
        if details:
            parts.append(DETAILS_HEADING + "\n\n" + "\n".join(f"- **{key}:** {value}" for key, value in details))
        text = "\n\n".join(part for part in parts if part)
        return text or None

    @staticmethod
    def __reveal_emails(body: Tag) -> None:
        """Replace each address the site hides from crawlers by the text a visitor sees, in place.

        Cloudflare turns an address into a link to ``/cdn-cgi/l/email-protection#<hex>`` reading *[email protected]*:
        the hex is the address, each byte xor-ed with the first. A link whose hex is not one is left as it is.

        :param body: the description's element.
        """
        for link in body.select('a[href*="/cdn-cgi/l/email-protection#"]'):
            encoded = str(link["href"]).partition(EMAIL_PROTECTION_MARK)[2]
            try:
                data = bytes.fromhex(encoded)
                address = bytes(byte ^ data[0] for byte in data[1:]).decode("utf-8")
            except ValueError, IndexError:
                continue
            link.replace_with(address)

    @staticmethod
    def __images(soup: BeautifulSoup, product: dict[str, object], final_url: str) -> tuple[ScrapedImage, ...]:
        """The gallery's images in page order, the cover first, each once, a YouTube slide's poster after the slide's
        own, then the page's banner; a page with none of them has its share image.

        :param soup: the parsed page.
        :param product: the page's ``Product``, empty when it has none.
        :param final_url: where the fetch landed, which a relative address is resolved against.
        :returns: the images, from slot 0.
        """
        found: list[object] = []
        for slide in soup.select(".pp-gallery-slide"):
            poster = slide.select_one("video[poster]")
            found.append(slide.get("data-cb-lightbox-src") or (poster.get("poster") if poster is not None else None))
            player = slide.select_one(f"[{VIDEO_URL_ATTRIBUTE}]")
            video = YoutubePosters.video_id(str(player[VIDEO_URL_ATTRIBUTE])) if player is not None else None
            if video is not None:
                found.append(YoutubePosters.largest(video))
        banner = soup.select_one(".op-screen[style]")
        image = BANNER_IMAGE.search(str(banner["style"])) if banner is not None else None
        found.append(image[1] if image is not None else None)
        urls: list[str] = []
        for url in found:
            url = COVER_RENDITION.sub(FULL_COVER_RENDITION, url) if isinstance(url, str) else ""
            if url and url not in urls:
                urls.append(url)
        if not urls:
            shared = soup.select_one('meta[property="og:image"]')
            image = product.get("image")
            fallback = (shared.get("content") if shared is not None else None) or (
                image.get("contentUrl") if isinstance(image, dict) else image
            )
            if isinstance(fallback, str) and fallback:
                urls.append(fallback)
        return tuple(
            ScrapedImage(slot=slot, url=urljoin(final_url, url), referrer=None)
            for slot, url in enumerate(urls[: MAX_IMAGE_SLOT + 1])
        )
