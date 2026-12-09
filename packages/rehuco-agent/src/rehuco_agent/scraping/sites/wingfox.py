"""Wingfox course pages (#753).

A course page is served whole by a plain fetch with a browser User-Agent, so :attr:`Wingfox.needs_browser` is false
(checked 2026-12-09 through `~.http_fetcher.HttpPageFetcher`). The page has no ``application/ld+json``: its data is the
Vue store the server renders it from, assigned as ``window.__INITIAL_STATE__`` in a script of its own and plain JSON.
Its ``albumPage.album_info`` holds the name, the lecturer, the cover as uploaded, the keywords, the tools, the total
playtime in whole hours (the page shows ``20 hours video``) and the levels as codes (``1,2`` is shown as *Beginner /
Intermediate*); its ``albumPage.album_detail`` holds the introduction and the video list. The lecturer has no page of
their own on the site, so the author is a plain name. ``album_profile`` is not read: it may be cut off mid-word.

The introduction is a JSON string holding one HTML layout for wide screens (``pc``) and one for phones (``phone``): the
``pc`` one is read. It is largely pictures, and they belong in the description: every picture is downloaded, after the
cover, and named by its slot, a run of them one a line; a video, a short muted loop, is its poster linked to the video.
An address already met takes the slot it was first given, so a poster that is the cover is the cover's. A poster's
address may end with a stray ``=``, which the site answers with ``404`` (seen 2026-12-09): it is trimmed from any web
address without a query. Only a web address is downloaded or linked: a ``data:`` picture is left out, and a video with
no web address is its poster alone. The pictures' ALT texts lead the description, escaped, when they say more than the
course's title. The site's update policy, which most introductions open with, is the course's text as the site wrote
it and is kept. ``## Content`` closes the description, from the video list; an introduction with a top-level heading
has its headings moved down a level, so its sections sit beside ``## Content`` rather than over it. The page is read
by structure only: courses in other languages are served from the same host.
"""

import html
import json
import re
from typing import Final
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
from bs4.element import Tag

from ..html_markdown import HtmlMarkdown
from ..markdown_images import PLACEHOLDER_TEMPLATE
from ..results import Page, ScrapedImage, ScrapeResult

HOSTS: Final = frozenset({"www.wingfox.com", "wingfox.com"})
"""The hosts a course is served from."""

COURSE_PATH: Final = re.compile(r"^/c/(\d+)/?$")
"""A course page's path, ``/c/<id>``, capturing the id: the listings (``/tutorials/...``) and the player are not one."""

STATE_PREFIX: Final = "window.__INITIAL_STATE__="
"""What the script holding the page's data begins with; the JSON follows it."""

LEVELS: Final = {"1": "beginner", "2": "intermediate", "3": "advanced"}
"""The level codes ``album_level_sort`` lists, as the scrape-result schema spells them."""

LIST_SEPARATORS: Final = re.compile(r"[,，]")
"""What a list of keywords or tools is separated by: a comma, or the full-width one a Chinese course is typed with."""

SECONDS_PER_HOUR: Final = 3600
"""The seconds in each of the whole hours the course states."""

WHOLE_HOURS: Final = re.compile(r"[0-9]{1,5}")
"""The whole hours a course states, as it types them: a number past five digits is no course's length."""

HEADING_END: Final = re.compile(r"(\s)(#+)$")
"""The closing run of ``#`` CommonMark strips from a heading: a name ending in one has its first escaped."""

WEB_SCHEMES: Final = frozenset({"http", "https"})
"""The schemes of an address a picture can be downloaded from: a ``data:`` picture is left out."""

HEADINGS: Final = ("h1", "h2", "h3", "h4", "h5", "h6")
"""The heading elements, outermost first."""

MAX_IMAGE_SLOT: Final = 99
"""The last screenshot slot, ``<stem>99``, the two digits allow."""

IMAGE_RUN: Final = re.compile(r"(\(#image-\d+\)(?:\]\([^)\s]*\))?)[ \t]*(?=\[?!\[)")
"""A placeholder image, or a poster linked to its video, followed on the same line by another image: where a line
break goes, so each image is on a line of its own."""

KEPT_LINK_RUN: Final = re.compile(r"(!\[\]\([^)\s]+\)(?:\]\([^)\s]*\))?)[ \t]*(?=\[?!\[)")
"""As :data:`IMAGE_RUN`, for an introduction with more pictures than slots, whose images keep their addresses."""

BLOCK_MARKER: Final = re.compile(r"^(?:[#>+=\-`~<\[]|\d+(?=[.)](?:\s|$)))")
"""What would open a block when a text starts with it, which the converter leaves unescaped: a heading, a quote, a list
item or a numbered one, a code fence, an HTML block or a link's definition. A ``\\`` goes before the mark, or before a
number's ``.`` or ``)``."""


class Wingfox:
    """The built-in Wingfox scraper: proves itself to :class:`~.registry.ScraperRegistry` by shape, never by
    importing :class:`~.protocols.SiteScraper`.
    """

    label = "Wingfox"
    publisher = "Wingfox"
    site_name = "Wingfox"
    site_url = "https://www.wingfox.com"
    needs_browser = False

    def matches(self, url: str) -> bool:
        """Whether ``url`` is a Wingfox course page.

        :param url: the URL a scrape was asked to run against.
        :returns: whether this scraper should run for it.
        """
        parsed = urlparse(url)
        return parsed.netloc.lower() in HOSTS and COURSE_PATH.match(parsed.path) is not None

    def scrape_page(self, page: Page) -> ScrapeResult:
        """Parse a course page.

        :param page: the page :meth:`matches` accepted.
        :returns: whatever fields, description and images the page has; a page without a course's data yields an
            empty result.
        """
        album = self.__find_album(BeautifulSoup(page.html, "html.parser"))
        info = album.get("album_info")
        title = self.__fold(info.get("album_name")) if isinstance(info, dict) else ""
        if not isinstance(info, dict) or not title:
            return ScrapeResult(fields={}, description=None, images=())
        detail = album.get("album_detail")
        detail = detail if isinstance(detail, dict) else {}
        cover = self.__address(info.get("album_picpath"), page.final_url)
        urls = [cover] if cover else []
        alts, introduction = self.__introduction(detail.get("album_content"), page.final_url, urls)
        alts = [self.__text(alt) for alt in self.__useful_alts(alts, title)]
        parts = [*alts, introduction, self.__content(detail.get("video_list"))]
        return ScrapeResult(
            fields=self.__scrape_fields(info, detail, page.final_url),
            description="\n\n".join(part for part in parts if part) or None,
            images=tuple(ScrapedImage(slot=slot, url=url, referrer=None) for slot, url in enumerate(urls)),
        )

    @staticmethod
    def __find_album(soup: BeautifulSoup) -> dict[str, object]:
        """The ``albumPage`` of the state the page's script assigns.

        :param soup: the parsed page.
        :returns: the album page's data, empty when no script holds a readable one.
        """
        for script in soup.find_all("script"):
            text = (script.string or "").strip()
            if not text.startswith(STATE_PREFIX):
                continue
            try:
                state, _ = json.JSONDecoder().raw_decode(text, len(STATE_PREFIX))
            except ValueError, RecursionError:
                return {}
            album = state.get("albumPage") if isinstance(state, dict) else None
            return album if isinstance(album, dict) else {}
        return {}

    @staticmethod
    def __fold(value: object) -> str:
        """A text with its runs of spaces, non-breaking ones included, folded to one.

        :param value: what the page gives.
        :returns: the text, empty when it is not a string.
        """
        return " ".join(value.split()) if isinstance(value, str) else ""

    @classmethod
    def __scrape_fields(cls, info: dict[str, object], detail: dict[str, object], final_url: str) -> dict[str, object]:
        """The fields the course's data states; what it does not is left out.

        :param info: the album's ``album_info``.
        :param detail: the album's ``album_detail``.
        :param final_url: where the fetch landed, whose path holds the course's id, read before the album's own.
        :returns: the fields.
        """
        path = COURSE_PATH.match(urlparse(final_url).path)
        album_id = info.get("album_id")
        valid_id = isinstance(album_id, (str, int)) and not isinstance(album_id, bool)
        album_id = path[1] if path is not None else str(album_id).strip() if valid_id else ""
        teacher = detail.get("album_teacher_info")
        lecturer = cls.__fold(info.get("album_lecturer")) or (
            cls.__fold(teacher.get("teacher_name")) if isinstance(teacher, dict) else ""
        )
        codes = info.get("album_level_sort")
        stated = {code.strip() for code in LIST_SEPARATORS.split(codes)} if isinstance(codes, str) else set()
        hours = info.get("video_playtime_total")
        hours = str(hours).strip() if isinstance(hours, (str, int)) else ""
        found: dict[str, object] = {
            "title": cls.__fold(info.get("album_name")),
            "site_id": album_id,
            "authors": [lecturer] if lecturer else [],
            "level": [level for code, level in LEVELS.items() if code in stated],
            "advertised_duration": int(hours) * SECONDS_PER_HOUR if WHOLE_HOURS.fullmatch(hours) else None,
            "advertised_tags": cls.__tags(info.get("album_keyword"), info.get("album_tool_sort_primary_msg")),
        }
        return {name: value for name, value in found.items() if value}

    @classmethod
    def __tags(cls, *lists: object) -> list[str]:
        """The keywords, then the tools, lowercased, each once.

        :param lists: the lists as the page types them, one string each.
        :returns: the tags.
        """
        tags: list[str] = []
        for typed in lists:
            for item in LIST_SEPARATORS.split(typed) if isinstance(typed, str) else []:
                tag = cls.__fold(item).lower()
                if tag and tag not in tags:
                    tags.append(tag)
        return tags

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
    def __address(cls, value: object, referrer: str) -> str:
        """An image's web address, a stray ``=`` the site appends trimmed when it has no query.

        :param value: the address as the page states it.
        :param referrer: the page's URL, which a relative address is resolved against.
        :returns: the address to download, empty when there is no web address.
        """
        url = cls.__web_address(value, referrer)
        return url.rstrip("=") if url and not urlparse(url).query else url

    @classmethod
    def __introduction(cls, content: object, referrer: str, urls: list[str]) -> tuple[list[str], str]:
        """The introduction's ALT texts and its Markdown, each picture named by its slot, a run of them one a line.

        :param content: the album's ``album_content``: a JSON string with the ``pc`` layout, or the HTML itself.
        :param referrer: the page's URL, which a relative address is resolved against.
        :param urls: the addresses already given a slot, the cover's first; the introduction's are added in page
            order, each once, unless there are more than the slots hold, when only those already there stay.
        :returns: the ALT texts in page order, and the Markdown, empty when there is no introduction or it cannot be
            read (nested too deep, or a number in its markup the converter cannot read), when none of its pictures is
            added either.
        """
        given = len(urls)
        try:
            return cls.__read_introduction(cls.__pc_layout(content), referrer, urls)
        except RecursionError, ValueError:
            del urls[given:]
            return [], ""

    @classmethod
    def __read_introduction(cls, layout: str, referrer: str, urls: list[str]) -> tuple[list[str], str]:
        """Read the introduction's layout, for :meth:`__introduction`.

        :param layout: the introduction's HTML for wide screens.
        :param referrer: the page's URL, which a relative address is resolved against.
        :param urls: the addresses already given a slot; the introduction's are added.
        :returns: the ALT texts in page order, and the Markdown, empty when there is no introduction.
        :raises RecursionError: the layout is nested too deep for the parser or the converter.
        :raises ValueError: the converter met a number it cannot read (a list's ``start`` of ``²``).
        """
        if not layout:
            return [], ""
        block = BeautifulSoup(layout, "html.parser")
        for video in block.find_all("video"):
            if not video.decomposed:  # a video inside one replaced before it went with it
                cls.__replace_video(block, video, referrer)
        if block.find("h1") is not None:
            # a `#` of the introduction's would hold `## Content`: every heading goes down a level, `h6` excepted
            for heading in block.find_all(HEADINGS[:-1]):
                heading.name = HEADINGS[HEADINGS.index(heading.name) + 1]
        alts, pictures = cls.__pictures(block, referrer)
        fits = len(set(urls) | {url for _, url in pictures}) <= MAX_IMAGE_SLOT + 1
        for image, url in pictures:
            if fits and url not in urls:
                urls.append(url)
            image.attrs = {"src": PLACEHOLDER_TEMPLATE.format(slot=urls.index(url)) if fits else url}
        markdown = HtmlMarkdown.convert(block.decode_contents())
        return alts, (IMAGE_RUN if fits else KEPT_LINK_RUN).sub("\\1\n", markdown)

    @classmethod
    def __pictures(cls, block: BeautifulSoup, referrer: str) -> tuple[list[str], list[tuple[Tag, str]]]:
        """The introduction's ALT texts, and its pictures with the addresses they are downloaded from.

        :param block: the introduction; a picture with no web address is removed from it.
        :param referrer: the page's URL, which a relative address is resolved against.
        :returns: every picture's ALT text in page order, the removed ones' included, and the pictures kept, each
            with its address.
        """
        alts: list[str] = []
        pictures: list[tuple[Tag, str]] = []
        for image in block.find_all("img"):
            alts.append(cls.__fold(image.get("alt")))
            address = cls.__address(image.get("src"), referrer)
            if address:
                pictures.append((image, address))
            else:
                image.decompose()
        return alts, pictures

    @classmethod
    def __replace_video(cls, block: BeautifulSoup, video: Tag, referrer: str) -> None:
        """Put a video's poster, linked to the video, in its place.

        :param block: the introduction the video is in.
        :param video: the video, its file the first web address its own ``src`` or a ``<source>`` names; replaced in
            place by its poster linked to it, by its address when it has no poster with a web address, by its poster
            alone when it names no file with one, or removed when it has neither.
        :param referrer: the page's URL, which a relative address is resolved against.
        """
        named = [video.get("src"), *(child.get("src") for child in video.find_all("source"))]
        address = next((url for url in (cls.__web_address(value, referrer) for value in named) if url), "")
        poster = cls.__address(video.get("poster"), referrer)
        picture = block.new_tag("img", src=poster) if poster else None
        if address:
            link = block.new_tag("a", href=address)
            # a link with nothing in it converts to nothing: a video without a poster is named by its address
            link.append(picture if picture is not None else address)
            video.replace_with(link)
        elif picture is not None:
            video.replace_with(picture)
        else:
            video.decompose()

    @staticmethod
    def __pc_layout(content: object) -> str:
        """The introduction's HTML for wide screens.

        :param content: the album's ``album_content``.
        :returns: the ``pc`` layout, the string itself when it is not JSON, or empty, JSON nested too deep to read
            included.
        """
        if not isinstance(content, str):
            return ""
        try:
            layouts = json.loads(content)
        except ValueError:
            return content
        except RecursionError:
            return ""
        layout = layouts.get("pc") if isinstance(layouts, dict) else None
        return layout if isinstance(layout, str) else ""

    @staticmethod
    def __useful_alts(alts: list[str], title: str) -> list[str]:
        """The ALT texts that say more than the course's title, each once.

        :param alts: the texts in page order, empty ones included.
        :param title: the course's title.
        :returns: the texts that are not empty and neither hold the title nor are held in it, a text repeated in
            another case given once, as first met: all of it compared ignoring case.
        """
        folded = title.casefold()
        useful: dict[str, str] = {}
        for alt in alts:
            key = alt.casefold()
            if alt and key not in folded and folded not in key:
                useful.setdefault(key, alt)
        return list(useful.values())

    @classmethod
    def __content(cls, chapters: object) -> str:
        """Every chapter as a ``###``, its videos a list under it with their playtimes.

        :param chapters: the album's ``video_list``.
        :returns: the Markdown, empty when no chapter lists a video; a chapter without a name lists its videos under
            no heading.
        """
        blocks: list[str] = []
        for chapter in chapters if isinstance(chapters, list) else []:
            videos = chapter.get("videos") if isinstance(chapter, dict) else None
            lines: list[str] = []
            for video in videos if isinstance(videos, list) else []:
                name = cls.__text(video.get("video_name")) if isinstance(video, dict) else ""
                playtime = cls.__fold(video.get("video_playtime")) if isinstance(video, dict) else ""
                if name:
                    lines.append(f"* {name} ({playtime})" if playtime else f"* {name}")
            if not lines:
                continue
            heading = cls.__text(chapter.get("name")) if isinstance(chapter, dict) else ""
            heading = HEADING_END.sub(r"\1\\\2", heading)
            blocks.append("\n\n".join(part for part in (f"### {heading}" if heading else "", "\n".join(lines)) if part))
        return "\n\n".join(["## Content", *blocks]) if blocks else ""

    @classmethod
    def __text(cls, value: object) -> str:
        """A name from the course's data, or an ALT text, as Markdown, what Markdown would read as markup escaped.

        :param value: the name.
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
