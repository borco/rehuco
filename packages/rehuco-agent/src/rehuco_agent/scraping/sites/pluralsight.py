"""Pluralsight course pages (#754).

A course page is served whole by a plain fetch with a browser User-Agent, so :attr:`Pluralsight.needs_browser` is false
(checked 2026-12-09 through `~.http_fetcher.HttpPageFetcher`). The page is read from its DOM, by the stable ``cmp-``
class names of the site's components, never by the hashed ids beside them. Its ``application/ld+json`` ``Course`` is not
read: its dates are the page's own, and the DOM states more.

The hero holds the title, the one-line summary, the level (absent from some courses), the playtime as ``1h 30m`` and the
authors, each a link to an anchor lower on the page where the author's own block, with the link to their page, is found
by name. The only date it states is *Last Updated*, a month's short English name, a day and a year (the page is served
in English only); no release date is stated, so ``released`` is that date. The page lists no tags and none is invented.
The cover is the page's ``search:image`` meta, a relative address: ``og:image`` is the site's own default picture.

The description is the hero's one-line summary in italics, as the course's subtitle, then *What you'll learn*, plain
text with a line break between its paragraphs, then ``## Content``, each module a ``###`` led by its number and its
clips a bullet list with their lengths. The sale blocks, the author's biography and the ratings are left out, and so
is every picture: the only image downloaded is the cover.

A ``429`` or a ``5xx`` is the site's own refusal and is asked for again (a run over thirty courses in a row is
refused with ``429``, seen 2026-12-09). The older ``app.pluralsight.com/library/courses/<slug>`` address is served as an
application shell with no course in it, so it is not matched.
"""

import html
import re
from datetime import date
from typing import Final
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
from bs4.element import Tag

from ..html_markdown import HtmlMarkdown
from ..protocols import RefetchRequestedError
from ..results import Page, ScrapedImage, ScrapeResult

HOSTS: Final = frozenset({"www.pluralsight.com", "pluralsight.com"})
"""The hosts a course is served from."""

COURSE_PATH: Final = re.compile(r"^/courses/([^/]+)/?$")
"""A course page's path, ``/courses/<slug>``, capturing the slug: a course's own sub-pages and the listings are not
one."""

RETRYABLE_STATUSES: Final = frozenset({429}) | frozenset(range(500, 600))
"""The statuses a scrape asks to re-fetch: a server error or the rate-limit answer, each worth asking again."""

LEVELS: Final = ("beginner", "intermediate", "advanced")
"""The levels the page names, as the scrape-result schema spells them."""

PLAYTIME: Final = re.compile(r"(?:(\d{1,4})h)?\s*(?:(\d{1,2})m)?\s*(?:(\d{1,2})s)?")
"""A length as the page shows it, ``1h 30m``, ``53m`` or ``45s``."""

UPDATED: Final = re.compile(r"Updated\s+([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2}),?\s+(\d{4})")
"""The page's *Last Updated* line, capturing the month's name, the day and the year."""

MONTHS: Final = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
"""The first three letters of each month, lowercased, in order."""

HEADING_END: Final = re.compile(r"(\s)(#+)$")
"""The closing run of ``#`` CommonMark strips from a heading: a name ending in one has its first escaped."""

BLOCK_MARKER: Final = re.compile(r"^(?:[#>+=\-`~<\[]|\d+(?=[.)](?:\s|$)))")
"""What would open a block when a text starts with it, which the converter leaves unescaped: a heading, a quote, a list
item or a numbered one, a code fence, an HTML block or a link's definition. A ``\\`` goes before the mark, or before a
number's ``.`` or ``)``."""

SECONDS_PER_HOUR: Final = 3600
"""The seconds in an hour."""

SECONDS_PER_MINUTE: Final = 60
"""The seconds in a minute."""

WEB_SCHEMES: Final = frozenset({"http", "https"})
"""The schemes of an address an image can be downloaded from, or a link kept."""


class Pluralsight:
    """The built-in Pluralsight scraper: proves itself to :class:`~.registry.ScraperRegistry` by shape, never by
    importing :class:`~.protocols.SiteScraper`.
    """

    label = "Pluralsight"
    publisher = "Pluralsight"
    site_name = "Pluralsight"
    site_url = "https://www.pluralsight.com"
    needs_browser = False

    def matches(self, url: str) -> bool:
        """Whether ``url`` is a Pluralsight course page.

        :param url: the URL a scrape was asked to run against.
        :returns: whether this scraper should run for it.
        """
        parsed = urlparse(url)
        return parsed.netloc.lower() in HOSTS and COURSE_PATH.match(parsed.path) is not None

    def scrape_page(self, page: Page) -> ScrapeResult:
        """Parse a course page.

        :param page: the page :meth:`matches` accepted.
        :returns: whatever fields, description and cover the page has; a page without a course's hero yields an empty
            result.
        :raises RefetchRequestedError: the site refused the fetch for a while (:data:`RETRYABLE_STATUSES`).
        """
        if page.status in RETRYABLE_STATUSES:
            raise RefetchRequestedError(f"Pluralsight answered {page.status}")
        soup = BeautifulSoup(page.html, "html.parser")
        title = self.__fold(soup.select_one(".cmp-learnhero__title"))
        if not title:
            return ScrapeResult(fields={}, description=None, images=())
        subtitle = self.__text(soup.select_one(".cmp-learnhero__description"))
        parts = [f"*{subtitle}*" if subtitle else "", self.__learn(soup), self.__content(soup)]
        return ScrapeResult(
            fields=self.__scrape_fields(soup, title, page.final_url),
            description="\n\n".join(part for part in parts if part) or None,
            images=self.__cover(soup, page.final_url),
        )

    @staticmethod
    def __fold(value: object) -> str:
        """A text with its runs of spaces, non-breaking ones included, folded to one.

        :param value: what the page gives, a string or a node.
        :returns: the text, empty for anything else.
        """
        if isinstance(value, Tag):
            value = value.get_text(" ")
        return " ".join(value.split()) if isinstance(value, str) else ""

    @classmethod
    def __scrape_fields(cls, soup: BeautifulSoup, title: str, final_url: str) -> dict[str, object]:
        """The fields the hero states; what it does not is left out.

        :param soup: the parsed page.
        :param title: the course's title.
        :param final_url: where the fetch landed, whose path holds the course's slug.
        :returns: the fields.
        """
        path = COURSE_PATH.match(urlparse(final_url).path)
        level = cls.__fold(soup.select_one(".cmp-learnhero__level-text")).lower()
        found: dict[str, object] = {
            "title": title,
            "site_id": path[1] if path is not None else None,
            "authors": cls.__scrape_authors(soup, final_url),
            "released": cls.__scrape_updated(soup),
            "level": [name for name in LEVELS if re.search(rf"\b{name}\b", level)],
            "advertised_duration": cls.__scrape_playtime(soup),
        }
        return {name: value for name, value in found.items() if value}

    @classmethod
    def __scrape_authors(cls, soup: BeautifulSoup, referrer: str) -> list[object]:
        """The authors the hero names, each with the link to their page the author blocks give that name.

        :param soup: the parsed page.
        :param referrer: the page's URL, which a relative link is resolved against.
        :returns: the authors in page order, a ``{name, url}`` record or a plain name each, none twice.
        """
        profiles: dict[str, str] = {}
        for block in soup.select(".cmp-learnauthor__author"):
            link = block.select_one("a.cmp-learnauthor__link[href]")
            url = cls.__web_address(link.get("href") if link is not None else None, referrer)
            name = cls.__fold(block.select_one(".cmp-learnauthor__author-name"))
            if name and url:
                profiles.setdefault(name, url)
        authors: list[object] = []
        seen: set[str] = set()
        for link in soup.select(".cmp-learnhero__authors-list a"):
            name = cls.__fold(link)
            if name and name not in seen:
                seen.add(name)
                authors.append({"name": name, "url": profiles[name]} if name in profiles else name)
        return authors

    @classmethod
    def __scrape_updated(cls, soup: BeautifulSoup) -> str | None:
        """The *Last Updated* date.

        :param soup: the parsed page.
        :returns: the date as ``YYYY-MM-DD``, or `None` when the page shows none, or one that is no date.
        """
        match = UPDATED.search(cls.__fold(soup.select_one(".cmp-learnhero__updated-date")))
        if match is None or match[1].lower() not in MONTHS:
            return None
        try:
            return date(int(match[3]), MONTHS.index(match[1].lower()) + 1, int(match[2])).isoformat()
        except ValueError:
            return None

    @classmethod
    def __playtime(cls, text: str) -> int | None:
        """A length as the page shows it.

        :param text: the length, e.g. ``1h 30m``.
        :returns: the length in seconds, or `None` for a text that is no length or is zero.
        """
        match = PLAYTIME.fullmatch(text)
        if match is None or not any(match.groups()):
            return None
        hours, minutes, seconds = (int(group) if group else 0 for group in match.groups())
        return (hours * SECONDS_PER_HOUR + minutes * SECONDS_PER_MINUTE + seconds) or None

    @classmethod
    def __scrape_playtime(cls, soup: BeautifulSoup) -> int | None:
        """The course's advertised length, as the hero shows it.

        :param soup: the parsed page.
        :returns: the length in seconds, or `None` when the hero shows none.
        """
        return cls.__playtime(cls.__fold(soup.select_one(".cmp-learnhero__time-text")))

    @staticmethod
    def __web_address(value: object, referrer: str) -> str:
        """An address made absolute, when it is a web one.

        :param value: the address as the page states it.
        :param referrer: the page's URL, which a relative address is resolved against.
        :returns: the address, empty when there is none, it is malformed (an unclosed IPv6 host) or it is not a web
            address (a ``data:`` or ``javascript:`` one).
        """
        try:
            url = urljoin(referrer, value.strip()) if isinstance(value, str) and value.strip() else ""
            scheme = urlparse(url).scheme
        except ValueError:
            return ""
        return url if scheme in WEB_SCHEMES else ""

    @classmethod
    def __cover(cls, soup: BeautifulSoup, referrer: str) -> tuple[ScrapedImage, ...]:
        """The course's picture, the one image downloaded.

        :param soup: the parsed page.
        :param referrer: the page's URL, which the relative address is resolved against.
        :returns: the cover at slot 0, or nothing when the page names none.
        """
        meta = soup.select_one('meta[name="search:image"]')
        url = cls.__web_address(meta.get("content") if meta is not None else None, referrer)
        return (ScrapedImage(slot=0, url=url, referrer=None),) if url else ()

    @classmethod
    def __learn(cls, soup: BeautifulSoup) -> str:
        """*What you'll learn*, a paragraph for each line of its text.

        :param soup: the parsed page.
        :returns: the Markdown, empty when the page has no such block or it is empty.
        """
        block = soup.select_one(".cmp-whatyoulllearn")
        if block is None:
            return ""
        title = block.select_one(".cmp-whatyoulllearn__title")
        text = "".join(str(node) for node in block.strings if title is None or node.parent is not title)
        paragraphs = [cls.__text(line) for line in text.splitlines()]
        body = "\n\n".join(paragraph for paragraph in paragraphs if paragraph)
        heading = cls.__text(cls.__fold(title)) if title is not None else ""
        return f"## {heading}\n\n{body}" if heading and body else body

    @classmethod
    def __content(cls, soup: BeautifulSoup) -> str:
        """Every module as a ``###`` led by its number, its clips a list under it with their lengths.

        :param soup: the parsed page.
        :returns: the Markdown, empty when no module lists a clip.
        """
        blocks: list[str] = []
        for module in soup.select(".cmp-coursetableofcontents__module-item"):
            lines: list[str] = []
            for clip in module.select(".cmp-coursetableofcontents__module-clip"):
                name = cls.__text(clip.select_one(".cmp-coursetableofcontents__clip-title"))
                length = cls.__fold(clip.select_one(".cmp-coursetableofcontents__clip-duration"))
                if name:
                    lines.append(f"* {name} ({length})" if length else f"* {name}")
            if not lines:
                continue
            heading = HEADING_END.sub(
                r"\1\\\2", cls.__text(module.select_one(".cmp-coursetableofcontents__title-text"))
            )
            blocks.append("\n\n".join(part for part in (f"### {heading}" if heading else "", "\n".join(lines)) if part))
        return "\n\n".join(["## Content", *blocks]) if blocks else ""

    @classmethod
    def __text(cls, value: object) -> str:
        """A name from the page, as Markdown, what Markdown would read as markup escaped.

        :param value: the name, a string or a node.
        :returns: the Markdown, empty when the name is.
        """
        folded = cls.__fold(value)
        text = HtmlMarkdown.convert(html.escape(folded)) if folded else ""
        match = BLOCK_MARKER.match(text)
        if match is None:
            return text
        if match[0][0].isdigit():
            return f"{match[0]}\\{text[match.end() :]}"
        return f"\\{text}"
