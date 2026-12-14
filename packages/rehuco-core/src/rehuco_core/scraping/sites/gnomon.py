"""The Gnomon Workshop's workshop pages (#726).

The site answers a plain fetch with an AWS WAF challenge (``202``, an empty body), so :attr:`Gnomon.needs_browser` is
true and its pages come through the persona. A fresh session may land on the challenge page itself, which reloads into
the real page after a few seconds and leaves a token in the profile: :meth:`Gnomon.scrape_page` asks for a re-fetch
when it is handed that page (`~.protocols.RefetchRequestedError`), and the next session passes at once.

What the page carries was read through the persona on 2026-11-30. tutcatalog v1's ids (``product-title``,
``tutorial_description``, ``gallerySlider``) are gone. A workshop lives at ``/workshops/<slug>`` (the old
``/tutorials/<slug>`` redirects to it), and its page has a ``schema.org`` ``VideoObject`` in ``application/ld+json``,
read first, as Udemy's ``Course`` is: the title, the instructor with a profile URL, the upload date and the cover.
The DOM supplies the rest, by its readable ``tutorials-page-*`` class names (none hashed): the subtitle, level and
duration, the description, the lessons, the software and the tags. The ``ld+json`` description is one run-on text with
its paragraphs joined, so the DOM's is used. The only image is the cover: the lessons' preview images are left alone.

The description is laid out as an article, not copied (#728). The workshop's own text comes first: the subtitle
in italics, the opening paragraphs, then the lessons under the page's own ``## 18 Lessons`` heading, each lesson
a ``###`` led by the page's number (``### 01. The Brief & Moodboard``) with its text. Every headed section follows
as a ``##``, in page order (*Primary tools*, *Project Files*, *Skills Covered*, *Who's this Workshop for?*,
*Learning Outcomes*): each ``h4.tutorials-page-heading`` is followed by its ``.tutorials-page-section``. The tools
and the skills become lists (they are also read as tags), the tools' note an italic line rather than the literal
``* `` Markdown would make a list item of. The project files' download box is kept as a line, the archive's name
and its size, ``AMO01_ProjectFiles.zip (0.44 MB)``, one line per box when there are several (56 workshops read on
2026-11-30 had none or one), and none for a box naming no archive; its *Subscribe for Project Files* button goes:
a sales prompt, not the workshop's text. Where the site writes a list as text, ``- ``, ``• `` or a literal ``* ``
at the start of a line, each such line becomes a list item, and an empty layout table left in the text is
dropped rather than converted to rows of bare pipes. The site writes its own links relative
(``/tutorials/<slug>``): each is made absolute, since a record's description has no page to resolve it against.
"""

import json
import re
from typing import Final
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
from bs4.element import Tag

from ..html_markdown import HtmlMarkdown
from ..protocols import RefetchRequestedError
from ..results import Page, ScrapedImage, ScrapeResult

HOSTS: Final = frozenset({"www.thegnomonworkshop.com", "thegnomonworkshop.com"})
"""The hosts a workshop is served from."""

WORKSHOP_PATH: Final = re.compile(r"^/(?:workshops|tutorials)/[^/]+/?$")
"""A workshop page's path, ``/workshops/<slug>``, or the old ``/tutorials/<slug>`` a kept link may still name, which
the site redirects to it: the listing (``/workshops``) and the other sections are not one."""

CHALLENGE_MARKER: Final = "AwsWafIntegration.getToken"
"""What the AWS WAF challenge page's script calls, and a workshop page never does."""

CHALLENGE_STATUS: Final = 202
"""The status the challenge page is served with."""

DURATION_TOKEN: Final = re.compile(r"(?:(\d+)\s*h)?\s*(?:(\d+)\s*m)?", re.IGNORECASE)
"""A duration as the page states it, ``5h 25m`` (either part may be absent)."""

LEVELS: Final = frozenset({"beginner", "intermediate", "advanced"})
"""The levels the page names that the scrape-result schema accepts; any other word is left out, not guessed."""

HEADED_SECTION: Final = ".tutorials-page-content > h4.tutorials-page-heading"
"""A headed section's heading; its body is the ``.tutorials-page-section`` right after it."""

LESSONS_HEADING: Final = ".tutorials-page-lessons-header .tutorials-page-heading"
"""The lessons' own heading, ``18 Lessons``."""

DEFAULT_LESSONS_HEADING: Final = "Lessons"
"""The lessons' heading when the page states none."""

PROJECT_FILE_BOX: Final = ".tutorials-page-project-file"
"""The project files' download box: an icon, the archive's name and size, and a *Subscribe for Project Files*
button; the name and size are kept, the box taken out."""

GENERIC_PROJECT_FILE_NAME: Final = "Project Files"
"""What the download box names when it names no archive: left out, since the section's heading says it."""

HARD_BREAK: Final = "  \n"
"""Markdown's line break inside a paragraph: the archives, one per line, not a list."""

TEXT_BULLET: Final = re.compile(r"^[ \t]*(?:[-\u2022]|\\\*)[ \t]+(.*?)[ \t]*$")
"""A line of converted Markdown that a list written as text left: ``- item``, ``\u2022 item``, or
``\\* item``, the literal ``* `` the converter escapes, indented or not."""

LIST_ITEM: Final = re.compile(r"^\* ")
"""A Markdown list item as `~.html_markdown.HtmlMarkdown` writes it."""

NOTE_MARK: Final = "*"
"""What the tools' note starts with on the page (``* Note that these programs ...``)."""

LESSON_DURATION_LINE: Final = re.compile(r"Duration:\s*\d")
"""The line a lesson's text ends with, ``Duration: 20m 47s``: the lesson's own length, not its description."""


class Gnomon:
    """The built-in Gnomon Workshop scraper: proves itself to :class:`~.registry.ScraperRegistry` by shape, never by
    importing :class:`~.protocols.SiteScraper`.
    """

    label = "Gnomon"
    publisher = "Gnomon"
    site_name = "Gnomon"
    site_url = "https://www.thegnomonworkshop.com"
    needs_browser = True

    def matches(self, url: str) -> bool:
        """Whether ``url`` is a Gnomon Workshop workshop page.

        :param url: the URL a scrape was asked to run against.
        :returns: whether this scraper should run for it.
        """
        parsed = urlparse(url)
        return parsed.netloc in HOSTS and WORKSHOP_PATH.match(parsed.path) is not None

    def scrape_page(self, page: Page) -> ScrapeResult:
        """Parse a workshop page.

        :param page: the page :meth:`matches` accepted.
        :returns: whatever fields, description and cover the page has; an unrelated page yields an empty result.
        :raises RefetchRequestedError: the page is the WAF challenge, not the workshop.
        """
        if page.status == CHALLENGE_STATUS or CHALLENGE_MARKER in page.html:
            raise RefetchRequestedError("The Gnomon Workshop asked for a browser check")
        soup = BeautifulSoup(page.html, "html.parser")
        video = self.__find_video(soup)
        fields: dict[str, object] = {}

        title = self.__scrape_title(soup, video)
        if title is not None:
            fields["title"] = title
        authors = self.__scrape_authors(soup, video, page.final_url)
        if authors:
            fields["authors"] = authors
        released = video.get("uploadDate") if video is not None else None
        if isinstance(released, str) and released[:10]:
            fields["released"] = released[:10]
        level = self.__scrape_level(soup)
        if level is not None:
            fields["level"] = [level]
        duration = self.__scrape_duration(soup)
        if duration is not None:
            fields["advertised_duration"] = duration
        tags = self.__scrape_tags(soup)
        if tags:
            fields["advertised_tags"] = tags

        return ScrapeResult(
            fields=fields,
            description=self.__scrape_description(soup, page.final_url),
            images=self.__scrape_cover(soup, video, page.final_url),
        )

    @staticmethod
    def __find_video(soup: BeautifulSoup) -> dict[str, object] | None:
        """The page's ``schema.org`` ``VideoObject``, from its ``application/ld+json`` scripts.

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
                if isinstance(candidate, dict) and candidate.get("@type") == "VideoObject":
                    return candidate
        return None

    @staticmethod
    def __scrape_title(soup: BeautifulSoup, video: dict[str, object] | None) -> str | None:
        """The workshop's title: the video object's name, else the header's.

        :param soup: the parsed page.
        :param video: the page's video object, if it has one.
        :returns: the title, or `None` when the page states none.
        """
        name = video.get("name") if video is not None else None
        if isinstance(name, str) and name:
            return name
        heading = soup.select_one(".tutorials-page-header-title")
        return heading.get_text(strip=True) or None if isinstance(heading, Tag) else None

    @staticmethod
    def __scrape_authors(soup: BeautifulSoup, video: dict[str, object] | None, referrer: str) -> list[object]:
        """The instructors, each with a profile URL where the page gives one: the video object's, else the header's.

        :param soup: the parsed page.
        :param video: the page's video object, if it has one.
        :param referrer: the page's URL, which a relative profile link is resolved against.
        :returns: the instructors in page order, a ``{name, url}`` record or a plain name each.
        """
        raw = video.get("author") if video is not None else None
        authors: list[object] = []
        for author in raw if isinstance(raw, list) else [raw]:
            if isinstance(author, dict) and isinstance(author.get("name"), str):
                url = author.get("url")
                authors.append(
                    {"name": author["name"], "url": urljoin(referrer, url)} if isinstance(url, str) else author["name"]
                )
        if authors:
            return authors
        return [
            {"name": link.get_text(strip=True), "url": urljoin(referrer, str(link["href"]))}
            for link in soup.select(".tutorials-page-header-instructor-workshop a[href]")
            if link.get_text(strip=True)
        ]

    @staticmethod
    def __scrape_level(soup: BeautifulSoup) -> str | None:
        """The level the header names, when it is one the scrape-result schema accepts.

        :param soup: the parsed page.
        :returns: the level, or `None`.
        """
        item = soup.select_one(".tutorials-page-header-basic-item:has(.icon-new-levels)")
        text = item.get_text(strip=True).lower() if isinstance(item, Tag) else ""
        return text if text in LEVELS else None

    @staticmethod
    def __scrape_duration(soup: BeautifulSoup) -> int | None:
        """The workshop's length, from the header's ``5h 25m``.

        :param soup: the parsed page.
        :returns: the length in seconds, or `None` when the header states none.
        """
        item = soup.select_one(".tutorials-page-header-basic-item:has(.icon-new-time)")
        if not isinstance(item, Tag):
            return None
        match = DURATION_TOKEN.fullmatch(item.get_text(strip=True))
        if match is None or not any(match.groups()):
            return None
        hours, minutes = (int(group) if group else 0 for group in match.groups())
        return hours * 3600 + minutes * 60

    @staticmethod
    def __scrape_tags(soup: BeautifulSoup) -> list[str]:
        """The tools' and the skills' names as tags, lowercased, in page order, each once.

        :param soup: the parsed page.
        :returns: the tags.
        """
        labels = soup.select(".tutorials-page-tools-item-label, .tutorials-page-tags-item")
        tags: list[str] = []
        for label in labels:
            tag = label.get_text(strip=True).lower()
            if tag and tag not in tags:
                tags.append(tag)
        return tags

    @staticmethod
    def __text(node: Tag) -> str:
        """A node's text with its runs of spaces, non-breaking ones included, folded to one.

        :param node: the node to read.
        :returns: its text.
        """
        return " ".join(node.get_text(" ").split())

    @staticmethod
    def __tidy_lists(markdown: str) -> str:
        """Make a Markdown list of one the site wrote as text (:data:`TEXT_BULLET`), kept tight.

        :param markdown: a block's converted Markdown.
        :returns: the Markdown with each such line a list item.
        """
        lines: list[str] = []
        for line in markdown.split("\n"):
            match = TEXT_BULLET.match(line)
            if match is None or not match[1]:
                lines.append(line)
                continue
            if len(lines) > 1 and not lines[-1] and LIST_ITEM.match(lines[-2]) is not None:
                lines.pop()  # one item per paragraph: the list kept tight
            if lines:
                lines[-1] = lines[-1].rstrip()
                if lines[-1] and LIST_ITEM.match(lines[-1]) is None:
                    lines.append("")
            lines.append(f"* {match[1]}")
        return "\n".join(lines)

    @classmethod
    def __markdown(cls, block: Tag, referrer: str) -> str:
        """A block's text as Markdown: empty tables dropped, site-relative links made absolute, text lists made lists.

        :param block: the block to convert; its links are rewritten in place.
        :param referrer: the page's URL, which a relative link is resolved against.
        :returns: the block's Markdown.
        """
        for table in block.select("table"):
            if not cls.__text(table):
                table.decompose()  # an empty layout table would convert to rows of bare pipes
        for link in block.select("a[href]"):
            link["href"] = urljoin(referrer, str(link["href"]))
        return cls.__tidy_lists(HtmlMarkdown.convert(block.decode_contents()))

    @classmethod
    def __scrape_description(cls, soup: BeautifulSoup, referrer: str) -> str | None:
        """The description, laid out: the subtitle, the opening text, the lessons, then every headed section.

        :param soup: the parsed page.
        :param referrer: the page's URL, which a relative link is resolved against.
        :returns: the Markdown, or `None` when the page has none of it.
        """
        parts: list[str] = []
        subtitle = soup.select_one(".tutorials-page-header-subtitle")
        if isinstance(subtitle, Tag) and cls.__text(subtitle):
            parts.append(f"*{cls.__text(subtitle)}*")
        description = soup.select_one(".tutorials-page-description")
        if isinstance(description, Tag):
            parts.append(cls.__markdown(description, referrer))
        parts.append(cls.__lessons(soup, referrer))
        for heading in soup.select(HEADED_SECTION):
            section = heading.find_next_sibling()
            title = cls.__text(heading)
            if (
                not title
                or not isinstance(section, Tag)
                or "tutorials-page-section" not in (section.get("class") or [])
            ):
                continue
            body = cls.__section(section, referrer)
            if body:
                parts.append(f"## {title}\n\n{body}")
        return "\n\n".join(part for part in parts if part) or None

    @classmethod
    def __lessons(cls, soup: BeautifulSoup, referrer: str) -> str:
        """The lessons under the page's own heading, each a numbered ``###`` with its text, less its length line.

        :param soup: the parsed page.
        :param referrer: the page's URL, which a relative link is resolved against.
        :returns: the Markdown, empty when the page lists no named lesson.
        """
        lessons: list[str] = []
        for item in soup.select(".tutorials-page-lessons-accordion-item"):
            name = item.select_one(".lesson-name")
            if not isinstance(name, Tag) or not cls.__text(name):
                continue
            texts = [
                cls.__markdown(paragraph, referrer)
                for paragraph in item.select(".tutorials-page-lessons-accordion-item-description")
                if not LESSON_DURATION_LINE.match(cls.__text(paragraph))
            ]
            count = item.select_one(".lesson-count")
            number = cls.__text(count) if isinstance(count, Tag) else ""
            title = f"{number}. {cls.__text(name)}" if number else cls.__text(name)
            lessons.append("\n\n".join([f"### {title}", *(text for text in texts if text)]))
        if not lessons:
            return ""
        heading = soup.select_one(LESSONS_HEADING)
        title = cls.__text(heading) if isinstance(heading, Tag) else ""
        return "\n\n".join([f"## {title or DEFAULT_LESSONS_HEADING}", *lessons])

    @classmethod
    def __section(cls, section: Tag, referrer: str) -> str:
        """One headed section's body: the tools or the skills as a list, any other as its text and its archives.

        :param section: the section after a heading.
        :param referrer: the page's URL, which a relative link is resolved against.
        :returns: the body's Markdown, empty for an empty section.
        """
        tools = section.select_one(".tutorials-page-tools")
        if isinstance(tools, Tag):
            return cls.__tools(section, tools)
        tags = section.select_one(".tutorials-page-tags")
        if isinstance(tags, Tag):
            return cls.__list([cls.__text(tag) for tag in tags.select(".tutorials-page-tags-item")])
        files = cls.__project_files(section)
        return "\n\n".join(part for part in (cls.__markdown(section, referrer), files) if part)

    @classmethod
    def __tools(cls, section: Tag, tools: Tag) -> str:
        """The tools section: its opening line, the tools' names as a list without their icons, its note in italics.

        :param section: the tools' section.
        :param tools: the tools' item list inside it.
        :returns: the body's Markdown.
        """
        texts = [cls.__text(paragraph) for paragraph in section.select("p.tutorials-page-common-text")]
        intro = [text for text in texts if text and not text.startswith(NOTE_MARK)]
        notes = [f"*{text.removeprefix(NOTE_MARK).strip()}*" for text in texts if text.startswith(NOTE_MARK)]
        names = cls.__list([cls.__text(label) for label in tools.select(".tutorials-page-tools-item-label")])
        return "\n\n".join(part for part in (*intro, names, *notes) if part)

    @staticmethod
    def __list(items: list[str]) -> str:
        """A Markdown list of the items that are not empty.

        :param items: the items' texts.
        :returns: the list, one ``* `` line each.
        """
        return "\n".join(f"* {item}" for item in items if item)

    @classmethod
    def __project_files(cls, section: Tag) -> str:
        """Each download box's archive as ``name (size)``, one line apiece; the boxes are taken out of the section.

        :param section: a section, read and stripped of its boxes.
        :returns: the lines, empty when no box names an archive.
        """
        lines: list[str] = []
        for box in section.select(PROJECT_FILE_BOX):
            name = box.select_one(".tutorials-page-project-file-name")
            size = box.select_one(".tutorials-page-project-file-size")
            name_text = cls.__text(name) if isinstance(name, Tag) else ""
            size_text = cls.__text(size) if isinstance(size, Tag) else ""
            box.decompose()
            if name_text and name_text != GENERIC_PROJECT_FILE_NAME:
                lines.append(f"{name_text} ({size_text})" if size_text else name_text)
        return HARD_BREAK.join(lines)

    @staticmethod
    def __scrape_cover(soup: BeautifulSoup, video: dict[str, object] | None, referrer: str) -> tuple[ScrapedImage, ...]:
        """The cover: the video object's thumbnail, else the page's ``og:image``.

        :param soup: the parsed page.
        :param video: the page's video object, if it has one.
        :param referrer: the page's URL, which a relative image address is resolved against.
        :returns: the cover at slot 0, or nothing.
        """
        cover = video.get("thumbnailUrl") if video is not None else None
        if not isinstance(cover, str):
            meta = soup.select_one('meta[property="og:image"]')
            cover = meta.get("content") if isinstance(meta, Tag) else None
        if not isinstance(cover, str) or not cover:
            return ()
        return (ScrapedImage(slot=0, url=urljoin(referrer, cover), referrer=None),)
