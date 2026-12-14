"""Domestika course pages (#749).

The site answers a plain fetch with ``403`` while the persona browser is served the whole page (both seen
2026-12-09), so :attr:`Domestika.needs_browser` is true.

The page's ``application/ld+json`` is read first: its ``Course`` holds the title, the one-line summary used as the
subtitle, the instructors, the workload and the cover, and its ``FAQPage`` the questions. That ``FAQPage`` is
preferred to the page's own accordion, which adds a question selling the Plus trial, priced in the visitor's
currency. The DOM supplies the rest, found by ``id``, link path, the ``markdown`` class and element structure,
never by a heading's wording: a course page is served in the language its address names. The level is read off its
badge's ``text-<level>`` class, the same in every language; the tags are the category, area and software chips.

The description follows the page's main column, in page order: the subtitle in italics, the introduction, how many
lessons and downloads the course has (its video list at the top shows only the first lessons, so it is skipped),
every titled text block as a ``##`` (*What's included*, the course's project, who it is for, the requirements), the
teacher's biography under their name, ``## Content`` with a ``###`` per unit and all its lessons, and ``## FAQ``
with a ``###`` per question. Students' projects, reviews and *What to expect from a Domestika course* are left out,
as is every picture inside the text: the only image downloaded is the cover.

A specialization shares the address shape but not the layout: its ``Course`` names only its first teacher, so the
others are read from the cards of its teacher section; its fields and titled text blocks are read, its
modules are not.
"""

import json
import re
from typing import Final
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
from bs4.element import Tag

from ..html_markdown import HtmlMarkdown
from ..results import Page, ScrapedImage, ScrapeResult

HOSTS: Final = frozenset({"www.domestika.org", "domestika.org"})
"""The hosts a course is served from."""

COURSE_PATH: Final = re.compile(r"^(?:/[a-z]{2}(?:-[a-z]{2})?)?/courses/(\d+)-[^/]+/?$")
"""A course page's path, ``/<lang>/courses/<id>-<slug>``, capturing the id, or the same without a language, which
the site redirects to one (seen 2026-12-09): the listings (``/en/courses/area/...``) and a course's own sub-pages
are not one."""

DURATION_TOKEN: Final = re.compile(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?")
"""An ISO 8601 duration as ``courseWorkload`` carries it, e.g. ``PT2H32M``."""

LEVELS: Final = ("beginner", "intermediate", "advanced")
"""The levels a badge's class names, as the scrape-result schema spells them."""

LEVEL_BADGE: Final = ", ".join(f"p + span > .text-{level}" for level in LEVELS)
"""The course's own level badge: the value right after its label's paragraph, which the cards of other courses
further down are not laid out as."""

TAG_LINKS: Final = ", ".join(f'ul > li > a[href*="/courses/{kind}/"]' for kind in ("category", "area", "software"))
"""The course's category, area and software chips."""

SITE_CHROME: Final = ["header", "nav", "footer"]
"""The page's own furniture, whose links are the site's, not the course's."""

LESSON_PREVIEWS: Final = 'ul a[href*="/units/"]'
"""The video list of the *What will you learn* section, by which that section is known."""

NOT_TEXT: Final = "img, picture, svg, button"
"""What a text block holds that is not its text."""


class Domestika:
    """The built-in Domestika scraper: proves itself to :class:`~.registry.ScraperRegistry` by shape, never by
    importing :class:`~.protocols.SiteScraper`.
    """

    label = "Domestika"
    publisher = "Domestika"
    site_name = "Domestika"
    site_url = "https://www.domestika.org"
    needs_browser = True

    def matches(self, url: str) -> bool:
        """Whether ``url`` is a Domestika course page.

        :param url: the URL a scrape was asked to run against.
        :returns: whether this scraper should run for it.
        """
        parsed = urlparse(url)
        return parsed.netloc in HOSTS and COURSE_PATH.match(parsed.path) is not None

    def scrape_page(self, page: Page) -> ScrapeResult:
        """Parse a course page.

        :param page: the page :meth:`matches` accepted.
        :returns: whatever fields, description and cover the page has; a page with no ``Course`` object yields an
            empty result.
        """
        soup = BeautifulSoup(page.html, "html.parser")
        objects = self.__find_objects(soup)
        course = objects.get("Course")
        if course is None:
            return ScrapeResult(fields={}, description=None, images=())
        cover = course.get("image")
        images = (
            (ScrapedImage(slot=0, url=urljoin(page.final_url, cover), referrer=None),)
            if isinstance(cover, str) and cover
            else ()
        )
        description = self.__scrape_description(soup, course, objects.get("FAQPage"), page.final_url)
        return ScrapeResult(
            fields=self.__scrape_fields(soup, course, page.final_url), description=description, images=images
        )

    @classmethod
    def __scrape_fields(cls, soup: BeautifulSoup, course: dict[str, object], final_url: str) -> dict[str, object]:
        """The fields the course object and the page state; what neither does is left out.

        :param soup: the parsed page.
        :param course: the page's course object.
        :param final_url: where the fetch landed, whose path holds the course's id.
        :returns: the fields.
        """
        path = COURSE_PATH.match(urlparse(final_url).path)
        badge = soup.select_one(LEVEL_BADGE)
        classes = badge.get("class") or [] if badge is not None else []
        found: dict[str, object] = {
            "title": cls.__fold(course.get("name")),
            "site_id": path[1] if path is not None else None,
            "authors": cls.__scrape_authors(soup, course, final_url),
            "level": [level for level in LEVELS if f"text-{level}" in classes],
            "advertised_duration": cls.__scrape_duration(course),
            "advertised_tags": cls.__scrape_tags(soup),
        }
        return {name: value for name, value in found.items() if value}

    @staticmethod
    def __find_objects(soup: BeautifulSoup) -> dict[str, dict[str, object]]:
        """The page's ``application/ld+json`` objects by their ``@type``.

        :param soup: the parsed page.
        :returns: the first object of each type.
        """
        objects: dict[str, dict[str, object]] = {}
        for script in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(script.string or "")
            except TypeError, ValueError:
                continue
            candidates = data.get("@graph", [data]) if isinstance(data, dict) else []
            for candidate in candidates:
                if isinstance(candidate, dict) and isinstance(candidate.get("@type"), str):
                    objects.setdefault(candidate["@type"], candidate)
        return objects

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
    def __scrape_authors(cls, soup: BeautifulSoup, course: dict[str, object], referrer: str) -> list[object]:
        """The instructors the ``Course`` object names, each with the profile link the page gives that name.

        :param soup: the parsed page.
        :param course: the page's course object.
        :param referrer: the page's URL, which a relative profile link is resolved against.
        :returns: the object's instructors, then the other teachers of the page's teacher section, a ``{name, url}``
            record or a plain name each.
        """
        instance = course.get("hasCourseInstance")
        raw = instance.get("instructor") if isinstance(instance, dict) else None
        raw = raw or course.get("author")
        profiles: dict[str, str] = {}
        for link in soup.select('a[href*="/teachers/"]'):
            name = cls.__fold(link) or cls.__fold(link.get("aria-label"))  # a teacher's card is a link with no text
            if link.find_parent(SITE_CHROME) is None and name:
                profiles.setdefault(name, urljoin(referrer, str(link["href"])))
        names: list[str] = []
        for person in raw if isinstance(raw, list) else [raw]:
            name = cls.__fold(person.get("name")) if isinstance(person, dict) else ""
            if name:
                names.append(name)
        # a specialization's object names only its first teacher: the others are the cards of its teacher section,
        # known by their profile, since a listed teacher's own section links to it again under an icon's title
        listed = {profiles[name] for name in names if name in profiles}
        for link in soup.select('section#course-teacher a[href*="/teachers/"]'):
            name = cls.__fold(link) or cls.__fold(link.get("aria-label"))
            if name and name not in names and profiles.get(name) not in listed:
                names.append(name)
        return [{"name": name, "url": profiles[name]} if name in profiles else name for name in names]

    @staticmethod
    def __scrape_duration(course: dict[str, object]) -> int | None:
        """The course's advertised length, from its instance's ``courseWorkload``.

        :param course: the page's course object.
        :returns: the length in seconds, or `None` when the object states none.
        """
        instance = course.get("hasCourseInstance")
        workload = instance.get("courseWorkload") if isinstance(instance, dict) else None
        match = DURATION_TOKEN.fullmatch(workload) if isinstance(workload, str) else None
        if match is None or not any(match.groups()):
            return None
        hours, minutes, seconds = (int(group) if group else 0 for group in match.groups())
        return hours * 3600 + minutes * 60 + seconds

    @classmethod
    def __scrape_tags(cls, soup: BeautifulSoup) -> list[str]:
        """The category, area and software chips as tags, lowercased, in page order, each once.

        :param soup: the parsed page.
        :returns: the tags.
        """
        tags: list[str] = []
        for link in soup.select(TAG_LINKS):
            tag = cls.__fold(link).lower()
            if tag and tag not in tags and link.find_parent(SITE_CHROME) is None:
                tags.append(tag)
        return tags

    @classmethod
    def __markdown(cls, block: Tag, referrer: str) -> str:
        """A block's text as Markdown: pictures and buttons dropped, links made absolute.

        :param block: the block to convert; it is rewritten in place.
        :param referrer: the page's URL, which a relative link is resolved against.
        :returns: the block's Markdown.
        """
        for node in block.select(NOT_TEXT):
            node.decompose()
        for link in block.select("a[href]"):
            if cls.__fold(link):
                link["href"] = urljoin(referrer, str(link["href"]))
            else:
                link.decompose()  # a link that held only a picture
        return HtmlMarkdown.convert(block.decode_contents())

    @classmethod
    def __titled(cls, block: Tag, referrer: str) -> str:
        """A block's own heading as a ``##`` over its own text block.

        :param block: a section, or a block inside one.
        :param referrer: the page's URL, which a relative link is resolved against.
        :returns: the Markdown, empty when the block lacks the heading or the text.
        """
        heading = block.find(["h2", "h3"], recursive=False)
        text = block.select_one(":scope > .markdown")
        if heading is None or text is None or not cls.__fold(heading):
            return ""
        body = cls.__markdown(text, referrer)
        return f"## {cls.__fold(heading)}\n\n{body}" if body else ""

    @classmethod
    def __scrape_description(
        cls,
        soup: BeautifulSoup,
        course: dict[str, object],
        faq: dict[str, object] | None,
        referrer: str,
    ) -> str | None:
        """The description: the subtitle, the main column's blocks in page order, then the questions.

        :param soup: the parsed page.
        :param course: the page's course object.
        :param faq: the page's ``FAQPage`` object, if it has one.
        :param referrer: the page's URL, which a relative link is resolved against.
        :returns: the Markdown, or `None` when the page has none of it.
        """
        parts: list[str] = []
        subtitle = cls.__fold(course.get("description"))
        if subtitle:
            parts.append(f"*{subtitle}*")
        # the main column is whatever holds the teacher's section, which a specialization has too
        teacher = soup.select_one("section#course-teacher")
        column = teacher.parent if teacher is not None else None
        for section in column.find_all("section", recursive=False) if column is not None else []:
            match section.get("id"):
                case "reviews":
                    continue
                case "course-teacher":
                    parts.append(cls.__biography(section, referrer))
                case "contents":
                    parts.append(cls.__content(section))
                case _:
                    parts.extend(cls.__text_section(section, referrer))
        parts.append(cls.__faq(faq, referrer))
        return "\n\n".join(part for part in parts if part) or None

    @classmethod
    def __text_section(cls, section: Tag, referrer: str) -> list[str]:
        """One of the column's plain sections: the introduction, the counts and what is included, or a titled block.

        A section that is none of these (the students' projects, the software chips, *What to expect*, the page's
        own FAQ) holds no text block and yields nothing.

        :param section: the section.
        :param referrer: the page's URL, which a relative link is resolved against.
        :returns: the section's parts, in order; an empty part is left for the caller to drop.
        """
        heading = section.find(["h2", "h3"], recursive=False)
        if heading is None:
            intro = section.select_one(":scope > div > .markdown")
            return [cls.__markdown(intro, referrer)] if intro is not None else []
        if section.select_one(LESSON_PREVIEWS) is None:
            return [cls.__titled(section, referrer)]
        counts = section.find("p", recursive=False)
        parts = [f"## {cls.__fold(heading)}\n\n{cls.__fold(counts)}"] if cls.__fold(counts) else []
        return parts + [cls.__titled(block, referrer) for block in section.find_all("div", recursive=False)]

    @classmethod
    def __biography(cls, section: Tag, referrer: str) -> str:
        """The teacher's biography under their name.

        :param section: the teacher's section; a specialization's, a carousel of teachers, has no biography.
        :param referrer: the page's URL, which a relative link is resolved against.
        :returns: the Markdown, empty when there is no biography.
        """
        header = section.select_one(":scope > div:has(h2)")
        biography = header.find_next_sibling("div") if header is not None else None
        if header is None or biography is None:
            return ""
        body = cls.__markdown(biography, referrer)
        return f"## {cls.__fold(header.find('h2'))}\n\n{body}" if body else ""

    @classmethod
    def __content(cls, section: Tag) -> str:
        """Every unit as a ``###`` led by the page's own mark (``U1``, ``FP``), its lessons a list under it.

        :param section: the ``#contents`` section.
        :returns: the Markdown, empty when it lists no unit.
        """
        units: list[str] = []
        for unit in section.select(":scope > ul > li"):
            mark = cls.__fold(unit.select_one(":scope > div > span"))
            title = cls.__fold(unit.select_one(":scope > div > p"))
            heading = ": ".join(part for part in (mark, title) if part)
            if not heading:
                continue
            lessons = [
                f"* {HtmlMarkdown.convert(name.decode_contents())}"
                for name in unit.select(":scope > ul > li > span")
                if cls.__fold(name)
            ]
            units.append("\n\n".join(part for part in (f"### {heading}", "\n".join(lessons)) if part))
        return "\n\n".join(["## Content", *units]) if units else ""

    @classmethod
    def __faq(cls, faq: dict[str, object] | None, referrer: str) -> str:
        """Every question of the ``FAQPage`` as a ``###`` followed by its answer.

        :param faq: the page's ``FAQPage`` object, if it has one.
        :param referrer: the page's URL, which a relative link in an answer is resolved against.
        :returns: the Markdown, empty when no question has an answer.
        """
        entries = faq.get("mainEntity") if faq is not None else None
        questions: list[str] = []
        for entry in entries if isinstance(entries, list) else []:
            if not isinstance(entry, dict):
                continue
            name = cls.__fold(entry.get("name"))
            accepted = entry.get("acceptedAnswer")
            text = accepted.get("text") if isinstance(accepted, dict) else None
            answer = cls.__markdown(BeautifulSoup(text, "html.parser"), referrer) if isinstance(text, str) else ""
            if name and answer:
                questions.append(f"### {name}\n\n{answer}")
        return "\n\n".join(["## FAQ", *questions]) if questions else ""
