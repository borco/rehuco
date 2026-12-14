"""Learn Squared course pages (#755).

A course page is served whole to a plain fetch with a browser User-Agent, so :attr:`LearnSquared.needs_browser` is
false (checked 2026-12-10 through `~.http_fetcher.HttpPageFetcher`, fourteen courses, the shorter *sessions* among
them). Two structured sources are read, never a hashed class name or a heading's wording:

* the ``application/ld+json`` ``Course`` (its ``@type`` is the list ``["Product", "Course"]``) holds the title, the
  teacher with a profile address (relative for some, ``/u/<name>``), the length (``timeRequired``, whole minutes), the
  level (``educationalLevel``), the disciplines (``teaches``) and the software (``keywords``) as tags, and the cover,
  the only image;
* ``__NEXT_DATA__``'s Apollo cache holds what the object lacks: the course's own text, its lessons, each lesson's
  text, its chapters (``guidance``, and the ``bonus`` ones) and their topics with the length of each video. It is
  a normalized store, its records pointing at one another by ``{"__ref": "<key>"}``; the course is the one the
  ``courseBySlug`` query names. Where the object is missing, the cache stands in for the fields too.

The level is one of the site's skill levels: ``Intermediate``, ``Advanced`` and ``Supports All Skill Levels``, which
is ``any``, were seen; ``Beginner`` is read too, though no course seen states it (``/courses/skill/beginner`` answered
``404``). A name this scraper does not know is left out, not guessed.

The description is the course's text, then ``## Content``: a ``###`` per lesson with its own text, then its chapters as
a list, each with its topics nested under it and their lengths as the page writes them, ``mm:ss`` (``h:mm:ss`` from an
hour), and the lesson's bonus chapters the same under a ``####`` of their own: the page states only how many hours of
bonus content a course has, and the cache names its chapters. The hero's one-line summary (the object's
``description``) is used only when the cache has no text. The cache's ``availableAt`` is not read: the page shows no
date, and whether it is the course's release was not established. Page text is hostile Markdown (#753): a name is
escaped where it opens a block, an address is held to ``http(s)``, and a text the converter cannot read costs only that
part.

A course address is ``/courses/<slug>``, and the slug is the ``site_id``. The ``/courses/all`` and ``/courses/bundles``
listings are the site's own pages, not a course; a course's lessons, the discipline and skill listings have a segment
more.
"""

import json
import re
from dataclasses import dataclass
from typing import Final
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
from bs4.element import Tag

from ..html_markdown import HtmlMarkdown
from ..markdown_text import MarkdownText
from ..results import Page, ScrapedImage, ScrapeResult

HOSTS: Final = frozenset({"www.learnsquared.com", "learnsquared.com"})
"""The hosts a course is served from."""

COURSE_PATH: Final = re.compile(r"^/courses/([a-z0-9][a-z0-9-]*)/?$")
"""A course page's path, capturing the slug: a course's lessons and the discipline and skill listings have a segment
more."""

RESERVED_SLUGS: Final = frozenset({"all", "bundles"})
"""The single-segment addresses under ``/courses/`` that are the site's own listings, not a course."""

LEVELS: Final = {
    "beginner": "beginner",
    "intermediate": "intermediate",
    "advanced": "advanced",
    "supports all skill levels": "any",
}
"""The skill levels' names the page gives, lowercased, and how the scrape-result schema spells each."""

DURATION_TOKEN: Final = re.compile(r"PT(?:(\d{1,5})H)?(?:(\d{1,5})M)?(?:(\d{1,5})S)?")
"""An ISO 8601 duration as ``timeRequired`` carries it, e.g. ``PT39H21M``; a number past five digits is not a length
(and one past Python's limit for reading an integer would fail the scrape)."""

WEB_SCHEMES: Final = frozenset({"http", "https"})
"""The schemes of an address a link, a teacher's profile or the cover can use: a ``javascript:`` link is dropped."""

NOT_TEXT: Final = "img, picture, svg, button, script, style, iframe"
"""What a text of the site's holds that is not its text."""

HEADING_TAG: Final = re.compile(r"^h([1-6])$")
"""A heading element's name, capturing its level."""

SECONDS_PER_HOUR: Final = 3600
"""Seconds in an hour."""

SECONDS_PER_MINUTE: Final = 60
"""Seconds in a minute."""


@dataclass(frozen=True)
class CourseState:
    """The course's record in the page's Apollo cache, with the cache to follow its references through.

    :param records: the cache, a record per key.
    :param course: the course's own record.
    """

    records: dict[str, object]
    course: dict[str, object]

    def get(self, value: object) -> dict[str, object]:
        """The record a reference names, or the record itself when it is one.

        :param value: a ``{"__ref": key}`` reference, or a record.
        :returns: the record, empty when the value names none.
        """
        if isinstance(value, dict) and isinstance(value.get("__ref"), str):
            value = self.records.get(value["__ref"])
        return value if isinstance(value, dict) else {}

    def all(self, values: object) -> list[dict[str, object]]:
        """The records a list of references names, in order, the empty ones left out.

        :param values: a list of references.
        :returns: the records.
        """
        return (
            [record for record in (self.get(value) for value in values) if record] if isinstance(values, list) else []
        )


class LearnSquared:
    """The built-in Learn Squared scraper: proves itself to :class:`~.registry.ScraperRegistry` by shape, never by
    importing :class:`~.protocols.SiteScraper`.
    """

    label = "Learn Squared"
    publisher = "Learn Squared"
    site_name = "Learn Squared"
    site_url = "https://www.learnsquared.com"
    needs_browser = False

    def matches(self, url: str) -> bool:
        """Whether ``url`` is a Learn Squared course page.

        :param url: the URL a scrape was asked to run against.
        :returns: whether this scraper should run for it.
        """
        parsed = urlparse(url)
        found = COURSE_PATH.match(parsed.path)
        return parsed.netloc.lower() in HOSTS and found is not None and found[1] not in RESERVED_SLUGS

    def scrape_page(self, page: Page) -> ScrapeResult:
        """Parse a course page.

        :param page: the page :meth:`matches` accepted.
        :returns: whatever fields, description and cover the page has; a page with neither a ``Course`` object nor a
            course in its cache yields an empty result.
        """
        soup = BeautifulSoup(page.html, "html.parser")
        course = self.__find_course(soup)
        state = self.__find_state(soup)
        if course is None and state is None:
            return ScrapeResult(fields={}, description=None, images=())
        course = course or {}
        cover = self.__web_address(course.get("image"), page.final_url)
        return ScrapeResult(
            fields=self.__scrape_fields(course, state, page.final_url),
            description=self.__scrape_description(course, state, page.final_url),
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
                kind = candidate.get("@type") if isinstance(candidate, dict) else None
                if kind == "Course" or (isinstance(kind, list) and "Course" in kind):
                    return candidate
        return None

    @staticmethod
    def __find_state(soup: BeautifulSoup) -> CourseState | None:
        """The course's record in ``__NEXT_DATA__``'s Apollo cache.

        :param soup: the parsed page.
        :returns: the record with its cache, or `None` when the page has no cache or the cache names no course.
        """
        script = soup.find("script", id="__NEXT_DATA__")
        try:
            data = json.loads(script.string or "") if isinstance(script, Tag) else {}
            records = data["props"]["pageProps"]["__APOLLO_STATE__"]
            query = next(value for key, value in records["ROOT_QUERY"].items() if key.startswith("courseBySlug"))
            course = records[query[0]["__ref"]]
        except TypeError, ValueError, RecursionError, KeyError, IndexError, StopIteration, AttributeError:
            return None
        return CourseState(records=records, course=course) if isinstance(course, dict) else None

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
    def __names(cls, terms: object) -> list[str]:
        """The names of a list of terms, lowercased.

        :param terms: a list of ``{"name": ...}`` records, the object's or the cache's.
        :returns: the names, each once, the empty ones left out.
        """
        names = (
            [cls.__fold(term.get("name")).lower() for term in terms if isinstance(term, dict)]
            if isinstance(terms, list)
            else []
        )
        return list(dict.fromkeys(name for name in names if name))

    @classmethod
    def __scrape_fields(cls, course: dict[str, object], state: CourseState | None, referrer: str) -> dict[str, object]:
        """The fields the course object states, the cache standing in for what it lacks.

        :param course: the page's course object, empty when it has none.
        :param state: the course's record in the cache, if the page has one.
        :param referrer: the page's URL, whose path ends with the slug.
        :returns: the fields; what neither source states is left out.
        """
        path = COURSE_PATH.match(urlparse(referrer).path)
        record = state.course if state is not None else {}
        level = course.get("educationalLevel") or (state.get(record.get("skillLevel")) if state is not None else None)
        found: dict[str, object] = {
            "title": cls.__fold(course.get("name") or record.get("title")),
            "site_id": path[1] if path is not None else None,
            "authors": cls.__scrape_authors(course, record, referrer),
            "level": cls.__scrape_level(level),
            "advertised_duration": cls.__scrape_duration(course.get("timeRequired"), record.get("duration")),
            "advertised_tags": cls.__scrape_tags(course, state),
        }
        return {name: value for name, value in found.items() if value}

    @classmethod
    def __scrape_level(cls, level: object) -> list[str]:
        """The level a ``DefinedTerm``, a cache record or a plain name states.

        :param level: the record, whose ``name`` is one of the site's skill levels, or the name itself, which
            ``educationalLevel`` may also be.
        :returns: the level as the scrape-result schema spells it; empty when the name is not one this knows.
        """
        name = cls.__fold(level.get("name") if isinstance(level, dict) else level).casefold()
        return [LEVELS[name]] if name in LEVELS else []

    @classmethod
    def __scrape_authors(cls, course: dict[str, object], record: dict[str, object], referrer: str) -> list[object]:
        """The teachers, each with the profile address the page gives.

        :param course: the page's course object.
        :param record: the course's record in the cache, whose ``instructorName`` stands in for an object without one.
        :param referrer: the page's URL, which a relative profile address is resolved against.
        :returns: the teachers in page order, a ``{name, url}`` record or a plain name each, each once.
        """
        raw = course.get("author") or {"name": record.get("instructorName"), "url": record.get("instructorUrl")}
        authors: list[object] = []
        seen: set[str] = set()
        for person in raw if isinstance(raw, list) else [raw]:
            if not isinstance(person, dict):
                person = {"name": person}  # ``author`` may be a plain name
            name = cls.__fold(person.get("name"))
            if not name or name in seen:
                continue
            seen.add(name)
            profile = cls.__web_address(person.get("url"), referrer)
            authors.append({"name": name, "url": profile} if profile else name)
        return authors

    @staticmethod
    def __scrape_duration(required: object, seconds: object) -> int | None:
        """The course's length: ``timeRequired``, else the cache's seconds.

        :param required: the object's ISO 8601 duration.
        :param seconds: the cache's ``duration``, in seconds.
        :returns: the length in seconds, or `None` when neither states one.
        """
        match = DURATION_TOKEN.fullmatch(required.strip()) if isinstance(required, str) else None
        if match is not None:
            hours, minutes, secs = (int(group) if group else 0 for group in match.groups())
            stated = hours * SECONDS_PER_HOUR + minutes * SECONDS_PER_MINUTE + secs
            if stated > 0:
                return stated
        return seconds if isinstance(seconds, int) and not isinstance(seconds, bool) and seconds > 0 else None

    @classmethod
    def __scrape_tags(cls, course: dict[str, object], state: CourseState | None) -> list[str]:
        """The disciplines and the software as tags, lowercased, each once.

        :param course: the page's course object.
        :param state: the course's record in the cache, read only when the object names none.
        :returns: the tags.
        """
        tags = [*cls.__names(course.get("teaches")), *cls.__names(course.get("keywords"))]
        if not tags and state is not None:
            tags = [
                *cls.__names(state.all(state.course.get("disciplines"))),
                *cls.__names(state.all(state.course.get("softwares"))),
            ]
        return list(dict.fromkeys(tags))

    @classmethod
    def __scrape_description(cls, course: dict[str, object], state: CourseState | None, referrer: str) -> str | None:
        """The course's text, then its lessons.

        :param course: the page's course object, whose one-line description stands in for a text the cache lacks.
        :param state: the course's record in the cache, if the page has one.
        :param referrer: the page's URL, which a relative link is resolved against.
        :returns: the Markdown, or `None` when the page has none of it.
        """
        written = state.get(state.course.get("description")).get("content") if state is not None else None
        text = cls.__markdown(written, referrer, 2)
        text = text or MarkdownText.name(cls.__fold(course.get("description")))
        parts = [text, cls.__content(state, referrer) if state is not None else ""]
        return "\n\n".join(part for part in parts if part) or None

    @classmethod
    def __markdown(cls, content: object, referrer: str, shift: int) -> str:
        """A text of the site's, an HTML fragment, as Markdown: pictures dropped, links kept when web ones.

        :param content: the fragment.
        :param referrer: the page's URL, which a relative link is resolved against.
        :param shift: how many levels its headings move down, so they sit below the heading they are written under.
        :returns: the Markdown, empty when there is no text or the converter cannot read it (nested too deep, a
            number it rejects).
        """
        if not isinstance(content, str) or not content.strip():
            return ""
        block = BeautifulSoup(content, "html.parser")
        for node in block.select(NOT_TEXT):
            node.decompose()
        for link in block.select("a[href]"):
            address = cls.__web_address(link["href"], referrer)
            if address:
                link["href"] = address
            else:
                link.unwrap()
        for heading in block.find_all(HEADING_TAG):
            heading.name = f"h{min(int(heading.name[1]) + shift, 6)}"
        try:
            return HtmlMarkdown.convert(str(block))
        except RecursionError, ValueError:
            return ""

    @classmethod
    def __content(cls, state: CourseState, referrer: str) -> str:
        """Every lesson as a ``###`` with its text, its chapters and its bonus chapters.

        :param state: the course's record with its cache.
        :param referrer: the page's URL, which a relative link is resolved against.
        :returns: the Markdown, empty when the course lists no lesson.
        """
        blocks: list[str] = []
        for lesson in state.all(state.course.get("lessons")):
            title = MarkdownText.heading(cls.__fold(lesson.get("title")))
            text = cls.__markdown(state.get(lesson.get("body")).get("content"), referrer, 3)
            chapters = cls.__chapters(state, lesson.get("guidance"))
            bonus = cls.__chapters(state, lesson.get("bonus"))
            parts = [f"### {title}" if title else "", text, chapters, f"#### Bonus\n\n{bonus}" if bonus else ""]
            block = "\n\n".join(part for part in parts if part)
            if block:
                blocks.append(block)
        return "\n\n".join(["## Content", *blocks]) if blocks else ""

    @classmethod
    def __chapters(cls, state: CourseState, references: object) -> str:
        """Chapters as a list, each with its topics nested under it and their lengths.

        :param state: the course's record with its cache.
        :param references: a lesson's list of chapter references.
        :returns: the list, empty when no chapter has a named topic.
        """
        lines: list[str] = []
        for chapter in state.all(references):
            topics: list[str] = []
            for topic in state.all(chapter.get("topics")):
                name = MarkdownText.name(cls.__fold(topic.get("title")))
                length = cls.__length(state.get(topic.get("video")).get("duration"))
                if name:
                    topics.append(f"{name} ({length})" if length else name)
            heading = MarkdownText.name(cls.__fold(chapter.get("title")))
            if topics and heading:
                lines.extend([f"* {heading}", *(f"  * {topic}" for topic in topics)])
            else:
                lines.extend(f"* {topic}" for topic in topics)
        return "\n".join(lines)

    @staticmethod
    def __length(seconds: object) -> str:
        """A video's length as the page writes it, ``mm:ss`` (``00:48``), and ``h:mm:ss`` from an hour.

        :param seconds: the cache's ``duration``.
        :returns: the length, empty when none is stated.
        """
        if not isinstance(seconds, int) or isinstance(seconds, bool) or seconds <= 0:
            return ""
        hours, rest = divmod(seconds, SECONDS_PER_HOUR)
        minutes, secs = divmod(rest, SECONDS_PER_MINUTE)
        return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"
