"""CG Boost course pages (#776).

A course page is served whole to a plain fetch, so :attr:`CgBoost.needs_browser` is false (checked 2026-12-21, all 15
courses the site lists). It has no ``application/ld+json``: the page is plain markup, its sections named by stable ids
(``Overview``, ``Whats-Inside``, ``Who-Is-This-For``, ``Instructors``, ``Summary``, ``FAQ``), and those are what is
read. A part the course does not use is left in the page, hidden by the class ``w-condition-invisible``: every hidden
block is removed before anything is read.

The hero gives the title, without its *New!* badge. An instructor has no page on the site: the author's link is their
own website when the page shows one, else their ArtStation, else none. The length is the running time the enroll box
states (``~2:26 hrs``, ``21.5+ hrs``, ``36+ hours of content``), and the release the month of the *Official Release* in
the course's history, else the first release it lists. The skill level is only on the ``/courses`` listing, and there
are no tags: both are left out.

A video on the page is a preview the site's script fills with the poster its ``data-thumbnail`` states. The posters are
downloaded after the cover (``og:image``) and shown in the description, always after the text they come with: the
overview's after its text, and a chapter's, which the page puts between the chapter's name and its text, at the
chapter's end. The chapters behind *Show more* are in the page like the others. A preview without a poster, for which
the site shows a stock picture, gets no image.

The reviews, the student results, the prices and the bundles are left out.
"""

import re
from typing import Final
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
from bs4.element import NavigableString, Tag

from ..html_markdown import HtmlMarkdown
from ..markdown_images import PLACEHOLDER_TEMPLATE
from ..markdown_text import MarkdownText
from ..results import Page, ScrapedImage, ScrapeResult

HOSTS: Final = frozenset({"www.cgboost.com", "cgboost.com"})
"""The hosts a course is served from."""

COURSE_PATH: Final = re.compile(r"^/courses/([a-z0-9][a-z0-9-]*)/?$")
"""A course page's path, capturing the slug."""

HIDDEN: Final = ".w-condition-invisible"
"""A block the site leaves in the page and does not show."""

RICH_TEXT: Final = ".w-richtext"
"""A text typed in the site's editor."""

PREVIEW: Final = ".loom-video-embed"
"""A video's preview, its poster in ``data-thumbnail``."""

NOT_TEXT: Final = "svg, button, script, style, iframe, .w-embed"
"""What a text of the site's holds that is not its text; the pictures are moved out of it first."""

HEADING_TAG: Final = re.compile(r"^h[1-6]$")
"""A heading element's name."""

EMPTIABLE_TAGS: Final = ("h1", "h2", "h3", "h4", "h5", "h6", "p", "ul", "ol", "li", "strong", "em", "a")
"""The elements dropped when they hold neither text nor a picture."""

STRAY_JOINER: Final = re.compile(r"(?<!\S)[\u200b-\u200d\u2060\ufeff]+|[\u200b-\u200d\u2060\ufeff]+(?!\S)")
"""The zero-width characters the site's editor leaves at the end of a text or alone in an element; one between two
characters, as in an emoji, is kept."""

RUNNING_TIME: Final = re.compile(
    r"(?<![\d.:])(\d{1,5})(?::([0-5]\d)|(\.\d{1,2}))?\s*\+?\s*"
    r"(h(?:ou)?rs?|min(?:ute)?s?)\s+(?:running time|of content)",
    re.IGNORECASE,
)
"""A course's length as the enroll box writes it, capturing the whole number, the minutes or the decimals, the unit."""

MONTHS: Final = (
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
)
"""The months' names, in order."""

RELEASES: Final = tuple(
    re.compile(rf"\b{event} in ({'|'.join(MONTHS)}) (\d{{4}})\b", re.IGNORECASE)
    for event in ("official release", "released?")
)
"""How the course's history words a release, the official one first, capturing the month and the year."""

SECONDS_PER_HOUR: Final = 3600
"""Seconds in an hour."""

SECONDS_PER_MINUTE: Final = 60
"""Seconds in a minute."""

WEB_SCHEMES: Final = frozenset({"http", "https"})
"""The schemes of an address a link or a picture can use: a ``javascript:`` link is dropped."""

ARTSTATION_HOSTS: Final = frozenset({"www.artstation.com", "artstation.com"})
"""The hosts of an instructor's ArtStation profile."""

MAX_IMAGE_SLOT: Final = 99
"""The last screenshot slot, ``<stem>99``, the two digits allow."""


class CgBoost:
    """The built-in CG Boost scraper: proves itself to :class:`~.registry.ScraperRegistry` by shape, never by
    importing :class:`~.protocols.SiteScraper`.
    """

    label = "CG Boost"
    publisher = "CG Boost"
    site_name = "CG Boost"
    site_url = "https://www.cgboost.com"
    needs_browser = False

    def matches(self, url: str) -> bool:
        """Whether ``url`` is a CG Boost course page.

        :param url: the URL a scrape was asked to run against.
        :returns: whether this scraper should run for it.
        """
        parsed = urlparse(url)
        return parsed.netloc.lower() in HOSTS and COURSE_PATH.match(parsed.path) is not None

    def scrape_page(self, page: Page) -> ScrapeResult:
        """Parse a course page.

        :param page: the page :meth:`matches` accepted.
        :returns: whatever fields, description and images the page has; a page without a course's title yields an
            empty result.
        """
        soup = BeautifulSoup(page.html, "html.parser")
        for hidden in soup.select(HIDDEN):
            hidden.decompose()
        for badge in soup.select("#Hero-Stage h1 sup"):
            badge.decompose()
        title = self.__fold(soup.select_one("#Hero-Stage h1"))
        if not title:
            return ScrapeResult(fields={}, description=None, images=())
        referrer = page.final_url
        meta = soup.find("meta", property="og:image")
        cover = self.__web_address(meta.get("content"), referrer) if isinstance(meta, Tag) else ""
        urls = [cover] if cover else []
        # read before the description, which moves and drops elements of the page
        fields = self.__scrape_fields(soup, title, referrer)
        sections = (
            ("Overview", self.__overview(soup, referrer, urls)),
            ("What's inside?", self.__curriculum(soup, referrer, urls)),
            ("Who is this for?", self.__markdown(soup.select_one(f"#Who-Is-This-For {RICH_TEXT}"), 3, referrer, urls)),
            ("Instructor(s)", self.__instructors(soup, referrer, urls)),
            ("What you'll get", self.__markdown(soup.select_one(f"#Summary {RICH_TEXT}"), 3, referrer, urls)),
            ("FAQ", self.__questions(soup, referrer, urls)),
        )
        return ScrapeResult(
            fields=fields,
            description="\n\n".join(f"## {name}\n\n{text}" for name, text in sections if text) or None,
            images=tuple(ScrapedImage(slot=slot, url=url, referrer=None) for slot, url in enumerate(urls)),
        )

    @staticmethod
    def __fold(element: Tag | None, separator: str = "") -> str:
        """An element's text with its runs of spaces folded to one.

        :param element: the element, if the page has it.
        :param separator: what goes between the texts of the elements inside it: a space keeps the words of two list
            items, or of a bold text and the one after it, apart.
        :returns: the text, empty when there is no element.
        """
        return " ".join(STRAY_JOINER.sub("", element.get_text(separator)).split()) if element is not None else ""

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
    def __scrape_fields(cls, soup: BeautifulSoup, title: str, referrer: str) -> dict[str, object]:
        """The fields the page states; what it does not is left out.

        :param soup: the page, its hidden blocks removed.
        :param title: the course's title.
        :param referrer: the page's URL, whose path ends with the slug.
        :returns: the fields.
        """
        path = COURSE_PATH.match(urlparse(referrer).path)
        found: dict[str, object] = {
            "title": title,
            "site_id": path[1] if path is not None else None,
            "authors": cls.__scrape_authors(soup, referrer),
            "advertised_duration": cls.__scrape_duration(cls.__fold(soup.select_one(f"#Summary {RICH_TEXT}"), " ")),
            "released": cls.__scrape_released(cls.__fold(soup.select_one(f".history-updates {RICH_TEXT}"), " ")),
        }
        return {name: value for name, value in found.items() if value}

    @classmethod
    def __scrape_authors(cls, soup: BeautifulSoup, referrer: str) -> list[object]:
        """The instructors, each with their website, else their ArtStation.

        :param soup: the page.
        :param referrer: the page's URL, which a relative address is resolved against.
        :returns: the instructors in page order, a ``{name, url}`` record or a plain name each, each once.
        """
        authors: dict[str, object] = {}
        for instructor in soup.select("#Instructors .instructor"):
            name = cls.__fold(instructor.find("h3"))
            if not name or name in authors:
                continue
            website = instructor.select_one("a.link-external[href]")
            addresses = [cls.__web_address(website["href"], referrer)] if website is not None else []
            links = (cls.__web_address(link["href"], referrer) for link in instructor.select(".social-media a[href]"))
            addresses.extend(link for link in links if urlparse(link).netloc.lower() in ARTSTATION_HOSTS)
            address = next((address for address in addresses if address), "")
            authors[name] = {"name": name, "url": address} if address else name
        return list(authors.values())

    @staticmethod
    def __scrape_duration(text: str) -> int | None:
        """The length the enroll box states.

        :param text: the box's text.
        :returns: the length in seconds, or `None` when it states none.
        """
        match = RUNNING_TIME.search(text)
        if match is None:
            return None
        whole, minutes, decimals, unit = match.groups()
        size = SECONDS_PER_HOUR if unit.lower().startswith("h") else SECONDS_PER_MINUTE
        stated = float(f"{whole}{decimals or ''}") * size + int(minutes or 0) * size / 60
        return round(stated) or None

    @staticmethod
    def __scrape_released(text: str) -> str | None:
        """The month of the course's release.

        :param text: the course's history.
        :returns: the month as ``YYYY-MM``, or `None` when the history dates no release.
        """
        match = next((match for match in (event.search(text) for event in RELEASES) if match is not None), None)
        return f"{match[2]}-{MONTHS.index(match[1].lower()) + 1:02d}" if match is not None else None

    @classmethod
    def __overview(cls, soup: BeautifulSoup, referrer: str, urls: list[str]) -> str:
        """The overview's text, then the preview the page shows beside it.

        :param soup: the page.
        :param referrer: the page's URL.
        :param urls: the addresses already given a slot; the preview's is added.
        :returns: the Markdown, empty when the page has no overview.
        """
        section = soup.select_one("#Overview")
        text = section.select_one(RICH_TEXT) if section is not None else None
        if section is None or text is None:
            return ""
        beside = [preview for preview in section.select(PREVIEW) if text not in preview.parents]
        parts = [cls.__markdown(text, 3, referrer, urls)]
        parts.extend(
            cls.__image(cls.__web_address(preview.get("data-thumbnail"), referrer), urls) for preview in beside
        )
        return "\n\n".join(part for part in parts if part)

    @classmethod
    def __curriculum(cls, soup: BeautifulSoup, referrer: str, urls: list[str]) -> str:
        """Every part as a ``###`` with its chapters, a ``####`` each, then the course's history.

        :param soup: the page.
        :param referrer: the page's URL.
        :param urls: the addresses already given a slot; the previews' are added.
        :returns: the Markdown, empty when the page lists nothing.
        """
        blocks: list[str] = []
        for part in soup.select("#Whats-Inside .curriculum-part, #Whats-Inside .coming-soon"):
            for text in part.select(RICH_TEXT):
                top = 3 if "rich-text-curriculum-headline" in (text.get("class") or []) else 4
                blocks.append(cls.__markdown(text, top, referrer, urls))
        history = cls.__markdown(soup.select_one(f"#Whats-Inside .history-updates {RICH_TEXT}"), 4, referrer, urls)
        blocks.append(f"### Course History & Updates\n\n{history}" if history else "")
        return "\n\n".join(block for block in blocks if block)

    @classmethod
    def __instructors(cls, soup: BeautifulSoup, referrer: str, urls: list[str]) -> str:
        """Every instructor as a ``###`` with their biography.

        :param soup: the page.
        :param referrer: the page's URL.
        :param urls: the addresses already given a slot.
        :returns: the Markdown, empty when the page names none.
        """
        blocks: list[str] = []
        for instructor in soup.select("#Instructors .instructor"):
            name = MarkdownText.heading(cls.__fold(instructor.find("h3")))
            texts = [cls.__markdown(text, 4, referrer, urls) for text in instructor.select("p")]
            if name:
                blocks.extend([f"### {name}", *(text for text in texts if text)])
        return "\n\n".join(blocks)

    @classmethod
    def __questions(cls, soup: BeautifulSoup, referrer: str, urls: list[str]) -> str:
        """Every frequently asked question as a ``###``, its answer the text.

        :param soup: the page.
        :param referrer: the page's URL.
        :param urls: the addresses already given a slot.
        :returns: the Markdown, empty when the page has none.
        """
        blocks: list[str] = []
        for item in soup.select("#FAQ .accordion-item"):
            question = MarkdownText.heading(cls.__fold(item.select_one(".accordion-headline")))
            answer = cls.__markdown(item.select_one(RICH_TEXT), 4, referrer, urls)
            if question and answer:
                blocks.extend([f"### {question}", answer])
        return "\n\n".join(blocks)

    @staticmethod
    def __image(address: str, urls: list[str]) -> str:
        """A picture as a Markdown image named by its slot.

        :param address: the picture's address, empty for none.
        :param urls: the addresses already given a slot; a new one is added.
        :returns: the Markdown, empty when there is no address or no slot is left.
        """
        if not address or (address not in urls and len(urls) > MAX_IMAGE_SLOT):
            return ""
        if address not in urls:
            urls.append(address)
        return f"![]({PLACEHOLDER_TEMPLATE.format(slot=urls.index(address))})"

    @classmethod
    def __markdown(cls, text: Tag | None, top: int, referrer: str, urls: list[str]) -> str:
        """A text of the site's as Markdown, each picture after the text it comes with.

        :param text: the element holding the text, if the page has it.
        :param top: the level its outermost heading gets, the others following.
        :param referrer: the page's URL, which a relative address is resolved against.
        :param urls: the addresses already given a slot; the text's pictures are added.
        :returns: the Markdown, empty when there is no text; a stretch the converter cannot read (nested too deep, a
            number it rejects) is left out, its pictures kept.
        """
        if text is None:
            return ""
        parts: list[str] = []
        for stretch in cls.__stretches(text):
            block = BeautifulSoup("".join(str(node) for node in stretch), "html.parser")
            pictures = [
                cls.__web_address(picture.get("data-thumbnail") or picture.get("src"), referrer)
                for picture in block.select(f"{PREVIEW}, img")
            ]
            parts.append(cls.__convert(block, top - cls.__outermost(text), referrer))
            parts.extend(cls.__image(address, urls) for address in pictures)
        return "\n\n".join(part for part in parts if part)

    @staticmethod
    def __stretches(text: Tag) -> list[list[object]]:
        """A text cut before each of its headings.

        :param text: the element holding the text.
        :returns: the stretches in page order, each a heading and what follows it.
        """
        stretches: list[list[object]] = [[]]
        for node in text.children:
            if isinstance(node, Tag) and HEADING_TAG.match(node.name):
                stretches.append([])
            stretches[-1].append(node)
        return stretches

    @staticmethod
    def __outermost(text: Tag) -> int:
        """The level of a text's outermost heading.

        :param text: the element holding the text.
        :returns: the level, ``1`` when it has no heading.
        """
        return min((int(heading.name[1]) for heading in text.find_all(HEADING_TAG)), default=1)

    @classmethod
    def __convert(cls, block: BeautifulSoup, shift: int, referrer: str) -> str:
        """A stretch of text as Markdown: pictures dropped, links kept when web ones, empty elements left out.

        :param block: the stretch, changed in place.
        :param shift: how many levels its headings move down.
        :param referrer: the page's URL, which a relative link is resolved against.
        :returns: the Markdown, empty when there is no text or the converter cannot read it.
        """
        for node in block.select(f"img, {NOT_TEXT}"):
            node.decompose()
        for string in block.find_all(string=STRAY_JOINER):
            string.replace_with(NavigableString(STRAY_JOINER.sub("", string)))
        for link in block.select("a[href]"):
            address = cls.__web_address(link["href"], referrer)
            if address:
                link["href"] = address
            else:
                link.unwrap()
        for heading in block.find_all(HEADING_TAG):
            for emphasis in heading.find_all(["em", "strong"]):
                emphasis.unwrap()
            heading.name = f"h{max(1, min(int(heading.name[1]) + shift, 6))}"
        for element in reversed(block.find_all(EMPTIABLE_TAGS)):
            if not element.get_text(strip=True):
                element.decompose()
        try:
            return HtmlMarkdown.convert(str(block))
        except RecursionError, ValueError:
            return ""
