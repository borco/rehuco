"""GameDev.tv course pages (#775).

A course page is served whole to a plain fetch, so :attr:`GameDevTv.needs_browser` is false (checked 2026-12-21 through
`~.http_fetcher.HttpPageFetcher`, every course of the sitemap). Two structured sources are read, never
a hashed class name:

* the page's flight data (:class:`~.next_flight.NextFlight`) holds the course's own record, with its title, level,
  exact length and categories, and the curriculum. The record is repeated, some copies with a value left as a path into
  another, so each value is taken from the first copy that states it. The markup shows the curriculum's section titles
  only; the lessons are in the flight data alone;
* the ``application/ld+json`` ``Product`` (there is no ``Course``) holds the course's text as HTML and its pictures, the
  cover first, then the preview video's address and the sales pictures, which are left out. Its title stands in for the
  record's.

The teachers are the ``author`` metas, one each; the site has no page of a teacher's own. *What you'll learn* is read
from the markup, by the component name the site leaves on its blocks (``data-sentry-component``).

The record's ``launchDate`` is not read as the release date: the free *Get Started with Unreal* says 2025-12-31 and an
asset pack 2016, so what it dates was not established.

A course address is ``/courses/<slug>``, and the slug is the ``site_id``. The live training programs are under
``/courses/`` too: they list no curriculum, so their description has no *Content*. Page text is hostile Markdown (#753):
a name is escaped where it opens a block, an address is held to ``http(s)``, and a text the converter cannot read costs
only that part.
"""

import json
import re
from typing import Final
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from ..html_markdown import HtmlMarkdown
from ..markdown_text import MarkdownText
from ..next_flight import NextFlight
from ..results import Page, ScrapedImage, ScrapeResult

HOSTS: Final = frozenset({"gamedev.tv", "www.gamedev.tv"})
"""The hosts a course is served from; ``www`` redirects to the bare one."""

COURSE_PATH: Final = re.compile(r"^/courses/([A-Za-z0-9][A-Za-z0-9_-]*)/?$")
"""A course page's path, capturing the slug: a course's ``/curriculum``, which asks for a login, has a segment more."""

LEVELS: Final = {"beginner": "beginner", "intermediate": "intermediate", "advanced": "advanced"}
"""The levels' names the record gives, lowercased, and how the scrape-result schema spells each."""

LENGTH: Final = re.compile(r"(?:(\d{1,5}):)?(\d{1,2}):(\d{2})")
"""A length as the site writes it, ``h:mm:ss`` or ``mm:ss``."""

CURRICULUM_KEY: Final = "curriculum"
"""The key of the flight data's element holding the sections."""

LEARNING_OUTCOMES: Final = '[data-sentry-component="LearningOutcomes"] li'
"""The lines of *What you'll learn*."""

LESSON_NUMBER_END: Final = "."
"""The text between a lesson's number and its name."""

NUMBERED_PARTS: Final = 3
"""How many parts a numbered lesson's line has at least: the number, the ``.`` and the name."""

WEB_SCHEMES: Final = frozenset({"http", "https"})
"""The schemes of an address a link or the cover can use: a ``javascript:`` link is dropped."""

NOT_TEXT: Final = "img, picture, svg, button, script, style, iframe"
"""What a text of the site's holds that is not its text."""

HEADING_TAG: Final = re.compile(r"^h([1-6])$")
"""A heading element's name, capturing its level."""

SECONDS_PER_HOUR: Final = 3600
"""Seconds in an hour."""

SECONDS_PER_MINUTE: Final = 60
"""Seconds in a minute."""


class GameDevTv:
    """The built-in GameDev.tv scraper: proves itself to :class:`~.registry.ScraperRegistry` by shape, never by
    importing :class:`~.protocols.SiteScraper`.
    """

    label = "GameDev.tv"
    publisher = "GameDev.tv"
    site_name = "GameDev.tv"
    site_url = "https://gamedev.tv"
    needs_browser = False

    def matches(self, url: str) -> bool:
        """Whether ``url`` is a GameDev.tv course page.

        :param url: the URL a scrape was asked to run against.
        :returns: whether this scraper should run for it.
        """
        parsed = urlparse(url)
        return parsed.netloc.lower() in HOSTS and COURSE_PATH.match(parsed.path) is not None

    def scrape_page(self, page: Page) -> ScrapeResult:
        """Parse a course page.

        :param page: the page :meth:`matches` accepted.
        :returns: whatever fields, description and cover the page has; a page with neither the course's record nor a
            ``Product`` object yields an empty result.
        """
        soup = BeautifulSoup(page.html, "html.parser")
        flight = NextFlight.read(soup)
        path = COURSE_PATH.match(urlparse(page.final_url).path)
        slug = path[1] if path is not None else ""
        record = self.__find_record(flight, slug)
        product = self.__find_product(soup)
        if not record and not product:
            return ScrapeResult(fields={}, description=None, images=())
        pictures = product.get("image")
        cover = self.__web_address(pictures[0] if isinstance(pictures, list) and pictures else pictures, page.final_url)
        found: dict[str, object] = {
            "title": self.__fold(record.get("title")) or self.__fold(product.get("name")),
            "site_id": slug,
            "authors": self.__scrape_authors(soup),
            "level": self.__scrape_level(record.get("level")),
            "advertised_duration": self.__scrape_duration(record.get("duration")),
            "advertised_tags": self.__scrape_tags(record.get("categories")),
        }
        parts = [
            self.__outcomes(soup, page.final_url),
            self.__markdown(product.get("description"), page.final_url),
            self.__content(flight),
        ]
        return ScrapeResult(
            fields={name: value for name, value in found.items() if value},
            description="\n\n".join(part for part in parts if part) or None,
            images=(ScrapedImage(slot=0, url=cover, referrer=None),) if cover else (),
        )

    @staticmethod
    def __find_record(flight: NextFlight, slug: str) -> dict[str, object]:
        """The course's record in the flight data, put together from its copies.

        :param flight: the page's flight data.
        :param slug: the course's slug, which tells its record from another product's.
        :returns: each value from the first copy that states it, not a reference; empty when there is no record.
        """
        record: dict[str, object] = {}
        for node in flight.nodes():
            if isinstance(node, dict) and slug and node.get("slug") == slug and "title" in node:
                for name, value in node.items():
                    if not (isinstance(value, str) and value.startswith("$")):
                        record.setdefault(name, value)
        return record

    @staticmethod
    def __find_product(soup: BeautifulSoup) -> dict[str, object]:
        """The page's ``Product`` object, from its ``application/ld+json`` scripts.

        :param soup: the parsed page.
        :returns: the first ``Product``, empty when no script holds one.
        """
        for script in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(script.string or "")
            except ValueError, RecursionError:
                continue
            if isinstance(data, dict) and data.get("@type") == "Product":
                return data
        return {}

    @staticmethod
    def __fold(value: object) -> str:
        """A text with its runs of spaces, non-breaking ones included, folded to one.

        :param value: what the page gives, normally a string.
        :returns: the text, empty for anything else.
        """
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
    def __scrape_authors(cls, soup: BeautifulSoup) -> list[str]:
        """The teachers, as plain names.

        :param soup: the parsed page.
        :returns: the names in page order, each once.
        """
        names = [cls.__fold(meta.get("content")) for meta in soup.select('meta[name="author"]')]
        return list(dict.fromkeys(name for name in names if name))

    @classmethod
    def __scrape_level(cls, level: object) -> list[str]:
        """The course's level.

        :param level: the record's.
        :returns: the level as the scrape-result schema spells it; empty when the name is not one this knows.
        """
        name = cls.__fold(level).casefold()
        return [LEVELS[name]] if name in LEVELS else []

    @staticmethod
    def __scrape_duration(length: object) -> int | None:
        """The course's length.

        :param length: the record's ``duration``, ``h:mm:ss``.
        :returns: the length in seconds, or `None` when the record states none, or ``0:00:00``.
        """
        match = LENGTH.fullmatch(length.strip()) if isinstance(length, str) else None
        if match is None:
            return None
        hours, minutes, seconds = (int(group) if group else 0 for group in match.groups())
        return hours * SECONDS_PER_HOUR + minutes * SECONDS_PER_MINUTE + seconds or None

    @classmethod
    def __scrape_tags(cls, categories: object) -> list[str]:
        """The categories (the engine or program, the subject) as tags, lowercased.

        :param categories: the record's list of ``{"name": ...}``.
        :returns: the tags, each once.
        """
        terms = categories if isinstance(categories, list) else []
        names = [cls.__fold(term.get("name")).lower() for term in terms if isinstance(term, dict)]
        return list(dict.fromkeys(name for name in names if name))

    @classmethod
    def __markdown(cls, content: object, referrer: str) -> str:
        """A text of the site's, an HTML fragment, as Markdown: pictures dropped, links kept when web ones, headings
        moved below the description's own.

        :param content: the fragment.
        :param referrer: the page's URL, which a relative link is resolved against.
        :returns: the Markdown, empty when there is no text or the converter cannot read it (nested too deep, a
            number it rejects).
        """
        text = content if isinstance(content, str) else ""
        block = BeautifulSoup(text, "html.parser")
        for heading in block.find_all(HEADING_TAG):
            heading.name = f"h{min(int(heading.name[1]) + 2, 6)}"
        for node in block.select(NOT_TEXT):
            node.decompose()
        cls.__hold_links(block, referrer)
        try:
            return HtmlMarkdown.convert(str(block)) if text.strip() else ""
        except RecursionError, ValueError:
            return ""

    @classmethod
    def __hold_links(cls, block: BeautifulSoup, referrer: str) -> None:
        """Make a text's web links absolute, and leave of any other link only its words.

        :param block: the parsed text; it is rewritten in place.
        :param referrer: the page's URL, which a relative link is resolved against.
        """
        for link in block.select("a[href]"):
            address = cls.__web_address(link["href"], referrer)
            if address:
                link["href"] = address
            else:
                link.unwrap()

    @classmethod
    def __outcomes(cls, soup: BeautifulSoup, referrer: str) -> str:
        """*What you'll learn*, as a list.

        :param soup: the parsed page.
        :param referrer: the page's URL, which a relative link is resolved against.
        :returns: the Markdown, empty when the page has no such block.
        """
        lines = [
            cls.__fold(cls.__markdown(line.decode_contents(), referrer)) for line in soup.select(LEARNING_OUTCOMES)
        ]
        items = [f"* {line}" for line in lines if line]
        return "\n\n".join(["## What you'll learn", "\n".join(items)]) if items else ""

    @classmethod
    def __content(cls, flight: NextFlight) -> str:
        """Every section of the curriculum as a ``###`` with its lessons as a list.

        :param flight: the page's flight data.
        :returns: the Markdown, empty when the page lists no lesson.
        """
        curriculum = next((node for node in flight.nodes() if flight.key(node) == CURRICULUM_KEY), None)
        blocks: list[str] = []
        for section in flight.elements(curriculum):
            props = flight.props(section)
            if "index" not in props or not isinstance(props.get("title"), str):
                continue
            title = MarkdownText.heading(cls.__fold(props["title"]))
            lessons = [
                cls.__lesson(flight, element)
                for element in flight.elements(props.get("children"))
                if (flight.key(element) or "").isdigit()
            ]
            parts = [f"### {title}" if title else "", "\n".join(f"* {lesson}" for lesson in lessons if lesson)]
            block = "\n\n".join(part for part in parts if part)
            if block:
                blocks.append(block)
        return "\n\n".join(["## Content", *blocks]) if blocks else ""

    @staticmethod
    def __lesson(flight: NextFlight, lesson: list[object]) -> str:
        """A lesson's name with its length.

        The page writes a lesson as its number, a ``.``, its name in an element of its own, then its length if it has
        one: the name is read from that element, so a lesson without a name is never named by its length.

        :param flight: the page's flight data.
        :param lesson: the lesson's element.
        :returns: the Markdown, empty when there is no name.
        """
        for element in flight.elements(lesson):
            parts = flight.props(element).get("children")
            if not isinstance(parts, list) or len(parts) < NUMBERED_PARTS:
                continue
            if not isinstance(parts[1], str) or parts[1].strip() != LESSON_NUMBER_END:
                continue
            named = flight.texts(parts[2:])
            texts = flight.texts(lesson)
            rest = texts[texts.index(LESSON_NUMBER_END) + 1 + len(named) :]
            length = next((text for text in rest if LENGTH.fullmatch(text)), "")
            name = MarkdownText.name(" ".join(named))
            return f"{name} ({length})" if name and length else name
        return ""
