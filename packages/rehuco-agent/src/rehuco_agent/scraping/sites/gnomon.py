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

The description is the opening paragraphs, then the page's headed sections (#728): each ``h4.tutorials-page-heading``
is followed by its ``.tutorials-page-section`` (*Who's this Workshop for?*, *Learning Outcomes*, *Project Files*),
written as a ``###`` heading and its text. The two sections whose items are read as tags (*Primary tools*, *Skills
Covered*) are left out, found by the item lists they hold rather than by their headings' words. The site writes
its own links relative (``/subscription``, ``/tutorials/<slug>``): each is made absolute, since a record's
description has no page to resolve it against.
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

TAG_LISTS: Final = ".tutorials-page-tools, .tutorials-page-tags"
"""What a section read as tags holds (*Primary tools*, *Skills Covered*): such a section is not written into the
description."""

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
        name = video.get("name") if video is not None else None
        if isinstance(name, str) and name:
            return name
        heading = soup.select_one(".tutorials-page-header-title")
        return heading.get_text(strip=True) or None if isinstance(heading, Tag) else None

    @staticmethod
    def __scrape_authors(soup: BeautifulSoup, video: dict[str, object] | None, referrer: str) -> list[object]:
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
        item = soup.select_one(".tutorials-page-header-basic-item:has(.icon-new-levels)")
        text = item.get_text(strip=True).lower() if isinstance(item, Tag) else ""
        return text if text in LEVELS else None

    @staticmethod
    def __scrape_duration(soup: BeautifulSoup) -> int | None:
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
        labels = soup.select(".tutorials-page-tools-item-label, .tutorials-page-tags-item")
        tags: list[str] = []
        for label in labels:
            tag = label.get_text(strip=True).lower()
            if tag and tag not in tags:
                tags.append(tag)
        return tags

    @staticmethod
    def __markdown(block: Tag, referrer: str) -> str:
        # the block's text as Markdown, its site-relative links made absolute first
        for link in block.select("a[href]"):
            link["href"] = urljoin(referrer, str(link["href"]))
        return HtmlMarkdown.convert(block.decode_contents())

    @classmethod
    def __scrape_description(cls, soup: BeautifulSoup, referrer: str) -> str | None:
        parts: list[str] = []
        subtitle = soup.select_one(".tutorials-page-header-subtitle")
        if isinstance(subtitle, Tag) and subtitle.get_text(strip=True):
            parts.append(f"*{subtitle.get_text(strip=True)}*")
        description = soup.select_one(".tutorials-page-description")
        if isinstance(description, Tag):
            parts.append(cls.__markdown(description, referrer))
        for heading in soup.select(HEADED_SECTION):
            section = heading.find_next_sibling()
            title = heading.get_text(strip=True)
            if not isinstance(section, Tag) or "tutorials-page-section" not in (section.get("class") or []):
                continue
            if not title or section.select_one(TAG_LISTS) is not None:
                continue
            text = cls.__markdown(section, referrer)
            if text:
                parts.append(f"### {title}\n\n{text}")
        lessons: list[str] = []
        for item in soup.select(".tutorials-page-lessons-accordion-item"):
            name = item.select_one(".lesson-name")
            if not isinstance(name, Tag) or not name.get_text(strip=True):
                continue
            text = " ".join(
                paragraph.get_text(strip=True)
                for paragraph in item.select(".tutorials-page-lessons-accordion-item-description")
                if not LESSON_DURATION_LINE.match(paragraph.get_text(strip=True))
            )
            line = f"{len(lessons) + 1}. **{name.get_text(strip=True)}**"
            lessons.append(f"{line}: {text}" if text else line)
        if lessons:
            parts.append("\n".join(lessons))
        return "\n\n".join(part for part in parts if part) or None

    @staticmethod
    def __scrape_cover(soup: BeautifulSoup, video: dict[str, object] | None, referrer: str) -> tuple[ScrapedImage, ...]:
        cover = video.get("thumbnailUrl") if video is not None else None
        if not isinstance(cover, str):
            meta = soup.select_one('meta[property="og:image"]')
            cover = meta.get("content") if isinstance(meta, Tag) else None
        if not isinstance(cover, str) or not cover:
            return ()
        return (ScrapedImage(slot=0, url=urljoin(referrer, cover), referrer=None),)
