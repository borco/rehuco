"""LinkedIn Learning course pages (#752).

A course page is served whole to a plain fetch with a browser User-Agent, so :attr:`LinkedInLearning.needs_browser` is
false (checked 2026-12-09 through `~.http_fetcher.HttpPageFetcher`). The page's ``application/ld+json`` ``Course`` is
read first: it holds the title, the instructors with their profile addresses, the length (``timeRequired``), the
topics (``about``), the release date and the cover (``image``). The DOM is read only for what the object lacks or
misstates, by the page's own semantic class names (``course-details__description``, ``table-of-contents``,
``top-card__headline-row-item``) and element structure, never by a heading's wording or a hashed class: the course's
text and its table of contents, whose sections the object does not name (its ``hasPart`` is the videos in unnamed
groups), and the level.

The object's ``educationalLevel`` is not the page's level: it said ``Beginner`` for courses the page showed as
*General* and as *Beginner + Intermediate* (seen 2026-12-09). The level is read from the page's headline, whose items
are ``<label>: <value>``: the one whose value is made of level names alone, joined by ``+``, is the level, *General*
being ``any``. ``educationalLevel`` is the fallback for a page without such an item.

The description is the course's text (the one the page clamps to four lines, read whole), then ``## Content``, a ``###``
per section with its videos as a list under it, each with its length as the page shows it. The cover is the only
image downloaded.

A course address is ``/learning/<slug>-<id>``, or the older ``/learning/<slug>`` with no id, which the site serves
whole or redirects to the course's current address: the id, the number the address ends with, is the ``site_id`` and a
course whose final address has none has no ``site_id``. A slug may itself end with a year (``learning-excel-2019``, a
course with no id), so only a number of five digits or more is an id (the ids seen have eight). A country's host
(``de.linkedin.com``) redirects to the same page and is matched too.
"""

import html
import json
import re
from typing import Final, cast
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
from bs4.element import Tag

from ..html_markdown import HtmlMarkdown
from ..results import Page, ScrapedImage, ScrapeResult

HOST: Final = re.compile(r"(?:(?:www|[a-z]{2})\.)?linkedin\.com")
"""The hosts a course is served from: the site's own, with or without ``www``, or a country's (``de.linkedin.com``)."""

COURSE_PATH: Final = re.compile(r"^/learning/([a-z0-9][a-z0-9-]*?)(?:-(\d{5,}))?/?$")
"""A course page's path, ``/learning/<slug>`` with its ``-<id>``, capturing the slug and the id (`None` without one;
a shorter number, a year, is the slug's own):
a course's own sub-pages (``/learning/<slug>/<video>``, a video) and the topics, paths and instructors listings, which
have a segment more, are not one."""

RESERVED_SLUGS: Final = frozenset({"browse", "topics", "paths", "search", "instructors", "me", "my-library"})
"""The single-segment addresses under ``/learning/`` that are the site's own pages, not a course."""

LEVELS: Final = {"beginner": "beginner", "intermediate": "intermediate", "advanced": "advanced", "general": "any"}
"""The level names the page shows, lowercased, and how the scrape-result schema spells each."""

HEADLINE_ITEMS: Final = ".top-card__headline-row-item"
"""The items of the course's headline: the instructor, the likes, the duration, the level and the release date."""

DURATION_TOKEN: Final = re.compile(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?")
"""An ISO 8601 duration as ``timeRequired`` carries it, e.g. ``PT4H23M9S``."""

WEB_SCHEMES: Final = frozenset({"http", "https"})
"""The schemes of an address a link or the cover can use: a ``javascript:`` link is dropped."""

NOT_TEXT: Final = "img, picture, svg, button, script, style, icon"
"""What the course's text holds that is not its text."""

HEADING_END: Final = re.compile(r"(\s)(#+)$")
"""The closing run of ``#`` CommonMark strips from a heading: a name ending in one has its first escaped."""

BLOCK_MARKER: Final = re.compile(r"^(?:[#>+=\-`~<\[]|\d+(?=[.)](?:\s|$)))")
"""What would open a block when a text starts with it, which the converter leaves unescaped: a heading, a quote, a list
item or a numbered one (a section's own ``1. `` mark), a code fence, an HTML block or a link's definition. A ``\\``
goes before the mark, or before a number's ``.`` or ``)``."""


class LinkedInLearning:
    """The built-in LinkedIn Learning scraper: proves itself to :class:`~.registry.ScraperRegistry` by shape, never by
    importing :class:`~.protocols.SiteScraper`.
    """

    label = "LinkedIn Learning"
    publisher = "LinkedIn Learning"
    site_name = "LinkedIn Learning"
    site_url = "https://www.linkedin.com/learning/"
    needs_browser = False

    def matches(self, url: str) -> bool:
        """Whether ``url`` is a LinkedIn Learning course page.

        :param url: the URL a scrape was asked to run against.
        :returns: whether this scraper should run for it.
        """
        parsed = urlparse(url)
        found = COURSE_PATH.match(parsed.path)
        known = HOST.fullmatch(parsed.netloc.lower()) is not None
        return known and found is not None and found[1] not in RESERVED_SLUGS

    def scrape_page(self, page: Page) -> ScrapeResult:
        """Parse a course page.

        :param page: the page :meth:`matches` accepted.
        :returns: whatever fields, description and cover the page has; a page with no ``Course`` object yields an
            empty result.
        """
        soup = BeautifulSoup(page.html, "html.parser")
        course = self.__find_course(soup)
        if course is None:
            return ScrapeResult(fields={}, description=None, images=())
        cover = self.__web_address(course.get("image"), page.final_url)
        return ScrapeResult(
            fields=self.__scrape_fields(soup, course, page.final_url),
            description=self.__scrape_description(soup, course, page.final_url),
            images=(ScrapedImage(slot=0, url=cover, referrer=None),) if cover else (),
        )

    @staticmethod
    def __find_course(soup: BeautifulSoup) -> dict[str, object] | None:
        """The page's ``Course`` object, from its ``application/ld+json`` scripts.

        :param soup: the parsed page.
        :returns: the first ``Course``, or `None` when no script holds one.
        """
        for script in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(script.string or "")
            except TypeError, ValueError, RecursionError:
                continue
            candidates = data.get("@graph", [data]) if isinstance(data, dict) else []
            for candidate in candidates if isinstance(candidates, list) else []:
                if isinstance(candidate, dict) and candidate.get("@type") == "Course":
                    return candidate
        return None

    @staticmethod
    def __fold(value: object) -> str:
        """A text with its runs of spaces, non-breaking ones included, folded to one.

        :param value: what the page gives, a string or a node.
        :returns: the text, empty for anything else.
        """
        if isinstance(value, Tag):
            value = value.get_text(" ")
        return " ".join(value.split()) if isinstance(value, str) else ""

    @staticmethod
    def __web_address(value: object, referrer: str) -> str:
        """An address made absolute, when it is a web one.

        :param value: the address as the page states it.
        :param referrer: the page's URL, which a relative address is resolved against.
        :returns: the address, empty when there is none, it is malformed (an unclosed IPv6 host) or it is not a web
            address.
        """
        try:
            url = urljoin(referrer, value.strip()) if isinstance(value, str) and value.strip() else ""
            scheme = urlparse(url).scheme
        except ValueError:
            return ""
        return url if scheme in WEB_SCHEMES else ""

    @classmethod
    def __scrape_fields(cls, soup: BeautifulSoup, course: dict[str, object], final_url: str) -> dict[str, object]:
        """The fields the course object and the page state; what neither does is left out.

        :param soup: the parsed page.
        :param course: the page's course object.
        :param final_url: where the fetch landed, whose path ends with the course's id.
        :returns: the fields.
        """
        path = COURSE_PATH.match(urlparse(final_url).path)
        released = course.get("datePublished")
        found: dict[str, object] = {
            "title": cls.__fold(course.get("name")),
            "site_id": path[2] if path is not None else None,
            "authors": cls.__scrape_authors(course, final_url),
            "released": released.strip()[:10] if isinstance(released, str) else None,
            "level": cls.__scrape_level(soup, course),
            "advertised_duration": cls.__scrape_duration(course.get("timeRequired")),
            "advertised_tags": cls.__scrape_tags(course.get("about")),
        }
        return {name: value for name, value in found.items() if value}

    @classmethod
    def __scrape_level(cls, soup: BeautifulSoup, course: dict[str, object]) -> list[str]:
        """The levels the page's headline shows, or else the one the course object states.

        :param soup: the parsed page.
        :param course: the page's course object, whose ``educationalLevel`` is read only when no headline item states
            a level: it may name one level for a course the page shows two for, or *Beginner* for a general one.
        :returns: the levels as the scrape-result schema spells them, each once; empty when none is known.
        """
        stated = [cls.__fold(item).partition(":")[2] for item in soup.select(HEADLINE_ITEMS)]
        for value in [*stated, course.get("educationalLevel")]:
            names = [name.strip().casefold() for name in value.split("+")] if isinstance(value, str) else []
            if names and all(name in LEVELS for name in names):
                return list(dict.fromkeys(LEVELS[name] for name in names))
        return []

    @classmethod
    def __scrape_authors(cls, course: dict[str, object], referrer: str) -> list[object]:
        """The instructors, each with the profile address the object gives, each once.

        :param course: the page's course object.
        :param referrer: the page's URL, which a relative profile address is resolved against.
        :returns: the instructors in page order, a ``{name, url}`` record or a plain name each.
        """
        instance = course.get("hasCourseInstance")
        raw = instance.get("instructor") if isinstance(instance, dict) else None
        raw = raw or course.get("author")
        authors: list[object] = []
        seen: set[str] = set()
        for person in raw if isinstance(raw, list) else [raw]:
            name = cls.__fold(person.get("name")) if isinstance(person, dict) else ""
            if not name or name in seen:
                continue
            seen.add(name)
            profile = cls.__web_address(cast(dict[str, object], person).get("url"), referrer)
            authors.append({"name": name, "url": profile} if profile else name)
        return authors

    @staticmethod
    def __scrape_duration(value: object) -> int | None:
        """A length in seconds from an ISO 8601 duration.

        :param value: ``timeRequired`` as the object states it.
        :returns: the length in seconds, or `None` when none is stated.
        """
        match = DURATION_TOKEN.fullmatch(value.strip()) if isinstance(value, str) else None
        if match is None or not any(match.groups()):
            return None
        hours, minutes, seconds = (int(group) if group else 0 for group in match.groups())
        return hours * 3600 + minutes * 60 + seconds

    @classmethod
    def __scrape_tags(cls, about: object) -> list[str]:
        """The topics as tags, lowercased, each once.

        :param about: the object's ``about`` list.
        :returns: the tags.
        """
        tags: list[str] = []
        for topic in about if isinstance(about, list) else []:
            tag = cls.__fold(topic.get("name")).lower() if isinstance(topic, dict) else ""
            if tag and tag not in tags:
                tags.append(tag)
        return tags

    @classmethod
    def __scrape_description(cls, soup: BeautifulSoup, course: dict[str, object], referrer: str) -> str | None:
        """The course's text, then its contents.

        :param soup: the parsed page.
        :param course: the page's course object, whose one-line description stands in for a text the page lacks.
        :param referrer: the page's URL, which a relative link is resolved against.
        :returns: the Markdown, or `None` when the page has none of it.
        """
        text = cls.__markdown(soup.select_one(".course-details__description .show-more-less-html__markup"), referrer)
        text = text or cls.__text(course.get("description"))
        parts = [text, cls.__content(soup)]
        return "\n\n".join(part for part in parts if part) or None

    @classmethod
    def __markdown(cls, block: Tag | None, referrer: str) -> str:
        """A block's text as Markdown: pictures and buttons dropped, links made absolute and kept when web ones.

        :param block: the block to convert; it is rewritten in place.
        :param referrer: the page's URL, which a relative link is resolved against.
        :returns: the block's Markdown, empty when there is no block or the converter cannot read it (nested too deep,
            a number it rejects).
        """
        if block is None:
            return ""
        for node in block.select(NOT_TEXT):
            node.decompose()
        for link in block.select("a[href]"):
            address = cls.__web_address(link["href"], referrer)
            if address:
                link["href"] = address
            else:
                link.unwrap()
        try:
            return HtmlMarkdown.convert(block.decode_contents())
        except RecursionError, ValueError:
            return ""

    @classmethod
    def __content(cls, soup: BeautifulSoup) -> str:
        """Every section of the table of contents as a ``###``, its videos a list under it with their lengths.

        :param soup: the parsed page.
        :returns: the Markdown, empty when the page lists no video.
        """
        blocks: list[str] = []
        for section in soup.select("section.table-of-contents li.toc-section"):
            lines: list[str] = []
            for item in section.select("li.toc-item"):
                name = cls.__text(item.select_one(".table-of-contents__item-title"))
                length = cls.__fold(item.select_one(".table-of-contents__item-duration"))
                if name:
                    lines.append(f"* {name} ({length})" if length else f"* {name}")
            if not lines:
                continue
            title = section.select_one("button")
            heading = HEADING_END.sub(r"\1\\\2", cls.__text(title))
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
