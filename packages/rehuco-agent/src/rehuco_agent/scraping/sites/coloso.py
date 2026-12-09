"""Coloso class pages (#750).

A plain fetch is served the whole page (seen 2026-12-09), so :attr:`Coloso.needs_browser` is false.

The page is a Next.js one, streamed: the server sends its sections as they are ready, each in a hidden ``S:<n>``
block at the end of the document, with a ``B:<n>`` or ``P:<n>`` template marking where a browser's script moves it.
:meth:`Coloso.scrape_page` makes those moves first, so the description is read in the order a visitor sees.

The class's own data is read from the page's flight data, the ``self.__next_f.push`` strings a browser hydrates from,
whose rows hold the class object that the page's ``data-course-id`` names. Its level, running time, instructors and
languages are language-neutral there, where the page's own words are translated (the zh-TW page even names the level
differently). The page supplies the title, the category and keyword chips and the share card, by ``data-testid`` and
BEM class, never a hashed one.

The class object grades a class in four tiers, ``Beginner``, ``Basic``, ``Advanced`` and ``Pro``, which the zh-TW
page names 入門, 基礎, 中級 and 高級: so ``Advanced`` is an intermediate level. A class taught in a language other than
English is tagged with that language, and with ``english subtitles`` when it has any, machine-made ones included.

Three pictures are downloaded, in this order, each when the page has it: the poster of the first YouTube video the
page embeds (the class preview, on most pages), at the largest size YouTube has
(:class:`~.youtube_posters.YoutubePosters`); the wide banner the page opens with; and the share card.

The description is :class:`~.coloso_description.ColosoDescription`'s.
"""

import json
import re
from typing import Final
from urllib.parse import urlparse

from bs4 import BeautifulSoup, Comment
from bs4.element import Tag

from ..results import Page, ScrapedImage, ScrapeResult
from ..youtube_posters import YoutubePosters
from .coloso_description import ColosoDescription

HOSTS: Final = frozenset({"coloso.global", "www.coloso.global"})
"""The hosts a class is served from; ``coloso.co.kr`` and ``coloso.jp`` are other sites."""

PRODUCT_PATH: Final = re.compile(r"^(?:/[a-z]{2}(?:-[A-Za-z]{2})?)?/products/([^/]+)/?$")
"""A class page's path, ``/<lang>/products/<slug>``, capturing the slug, or the same without a language, which the
site redirects to ``/en`` (seen 2026-12-09)."""

FLIGHT_PUSH: Final = re.compile(r"self\.__next_f\.push\(\[1,(\".*\")\]\)", re.DOTALL)
"""A script handing the browser a piece of the page's flight data, as a JSON string."""

FLIGHT_ROW: Final = re.compile(r"([0-9a-f]+):([\[{].*)", re.DOTALL)
"""A row of the flight data that holds a JSON value, after its hexadecimal id."""

STREAMED: Final = re.compile(r"^S:")
"""The id of a hidden block holding a streamed section."""

LEVELS: Final = {"Beginner": "beginner", "Basic": "beginner", "Advanced": "intermediate", "Pro": "advanced"}
"""The class object's tiers, as the scrape-result schema spells the level each is."""

SCHEMA_LEVELS: Final = ("beginner", "intermediate", "advanced")
"""The levels in the order a range lists them."""

ENGLISH: Final = "En"
"""The class object's code for English, as its audio and its subtitles."""

AUDIO_LANGUAGES: Final = {
    "Ko": "korean",
    "Ja": "japanese",
    "ZhCmn": "chinese",
    "ZhTw": "chinese",
    "Es": "spanish",
    "Th": "thai",
}
"""The tag of each language a class may be taught in other than English, by the class object's code for it."""

ENGLISH_SUBTITLES: Final = "english subtitles"
"""The tag of a class taught in another language that has English subtitles."""

LANGUAGE_CHIP: Final = re.compile(r"^(?:Audio|Sub)[A-Z]{3}$")
"""A keyword chip naming the audio or subtitle language (``AudioKOR``, ``SubENG``), which the language tags say."""

SITE_ASSETS: Final = "cdn.coloso.global"
"""The host of the site's own files, its default share card among them; a class's pictures are uploads elsewhere."""

COVER_TITLE: Final = '[data-testid="intl.product.cover.title"]'
"""The class's title at the top of the page."""

TAG_CHIPS: Final = 'nav.catalog-category a, [data-testid="intl.product.cover.keyword-list"] a'
"""The class's category links and keyword chips, in page order."""

CONTENT_BODY: Final = '[data-testid="intl.product.content.body"]'
"""The page's main column, under the class's header."""


class Coloso:
    """The built-in Coloso scraper: proves itself to :class:`~.registry.ScraperRegistry` by shape, never by
    importing :class:`~.protocols.SiteScraper`.
    """

    label = "Coloso"
    publisher = "Coloso"
    site_name = "Coloso"
    site_url = "https://coloso.global"
    needs_browser = False

    def matches(self, url: str) -> bool:
        """Whether ``url`` is a Coloso class page.

        :param url: the URL a scrape was asked to run against.
        :returns: whether this scraper should run for it.
        """
        parsed = urlparse(url)
        return parsed.netloc in HOSTS and PRODUCT_PATH.match(parsed.path) is not None

    def scrape_page(self, page: Page) -> ScrapeResult:
        """Parse a class page.

        :param page: the page :meth:`matches` accepted.
        :returns: whatever fields, description and pictures the page has; a page whose flight data holds no class
            object yields an empty result.
        """
        soup = BeautifulSoup(page.html, "html.parser")
        course = self.__find_course(soup)
        if course is None:
            return ScrapeResult(fields={}, description=None, images=())
        self.__resolve_stream(soup)
        images = self.__scrape_images(soup)
        body = soup.select_one(CONTENT_BODY)
        description = ColosoDescription(page.final_url).read(body) if body is not None else None
        return ScrapeResult(
            fields=self.__scrape_fields(soup, course, page.final_url), description=description, images=images
        )

    @classmethod
    def __find_course(cls, soup: BeautifulSoup) -> dict[str, object] | None:
        """The class object of the page's flight data: the one whose ``id`` is the page's ``data-course-id``.

        :param soup: the parsed page.
        :returns: the object, or `None` when the page names no class or its data holds none.
        """
        root = soup.select_one("section.catalog[data-course-id]")
        course_id = str(root.get("data-course-id")) if root is not None else ""
        if not course_id.isdigit():
            return None
        found: dict[str, object] | None = None
        pending: list[object] = cls.__flight_rows(soup)
        while pending:
            node = pending.pop()
            if isinstance(node, dict):
                if node.get("id") == int(course_id) and "publicTitle" in node and len(node) > len(found or {}):
                    found = node
                pending.extend(node.values())
            elif isinstance(node, list):
                pending.extend(node)
        return found

    @staticmethod
    def __scrape_images(soup: BeautifulSoup) -> tuple[ScrapedImage, ...]:
        """The poster of the first YouTube video the page embeds, the page's banner, then the class's share card.

        A page lacking the class's card (the Spanish one of a class seen 2026-12-09) shares the site's default card,
        served from the site's own host, where a class's pictures are uploads on another one: that card is left out.

        :param soup: the parsed page, its streamed sections in their places.
        :returns: the pictures the page has, from slot 0, each once.
        """
        videos = (YoutubePosters.video_id(str(frame["src"])) for frame in soup.select("iframe[src]"))
        video = next((video for video in videos if video is not None), None)
        banner = soup.select_one(".catalog-cover__image img[src]")
        card = soup.find("meta", attrs={"property": "og:image"})
        shared = card.get("content") if card is not None else None
        found = (
            YoutubePosters.largest(video) if video is not None else None,
            banner.get("src") if banner is not None else None,
            shared if isinstance(shared, str) and urlparse(shared).netloc != SITE_ASSETS else None,
        )
        urls = dict.fromkeys(url for url in found if isinstance(url, str) and url)
        return tuple(ScrapedImage(slot=slot, url=url, referrer=None) for slot, url in enumerate(urls))

    @staticmethod
    def __flight_rows(soup: BeautifulSoup) -> list[object]:
        """The JSON rows of the page's flight data; a row holding text or a module reference is passed over.

        :param soup: the parsed page.
        :returns: the rows' values.
        """
        pieces: list[str] = []
        for script in soup.find_all("script"):
            push = FLIGHT_PUSH.fullmatch((script.string or "").strip())
            if push is None:
                continue
            try:
                pieces.append(str(json.loads(push[1])))
            except ValueError:
                continue
        rows: list[object] = []
        for line in "".join(pieces).split("\n"):
            row = FLIGHT_ROW.fullmatch(line)
            if row is None:
                continue
            try:
                rows.append(json.loads(row[2]))
            except ValueError:
                continue
        return rows

    @staticmethod
    def __resolve_stream(soup: BeautifulSoup) -> None:
        """Move each streamed section to the place its template marks, as the page's own script does in a browser,
        until none is left to move; a section whose place is missing stays where it is.

        A ``B:<n>`` template is followed by a placeholder up to the ``/$`` comment closing its boundary, which goes;
        a ``P:<n>`` one marks the place alone.

        :param soup: the parsed page; it is rewritten in place.
        """
        moved = True
        while moved:
            moved = False
            for block in soup.find_all("div", id=STREAMED, hidden=True):
                key = str(block["id"])[2:]
                place = soup.find("template", id=f"B:{key}") or soup.find("template", id=f"P:{key}")
                if not isinstance(place, Tag):
                    continue
                if str(place["id"]).startswith("B:"):
                    node = place.next_sibling
                    while node is not None and not (isinstance(node, Comment) and node.strip() == "/$"):
                        following = node.next_sibling
                        node.extract()
                        node = following
                for child in list(block.contents):
                    place.insert_before(child.extract())
                place.decompose()
                block.decompose()
                moved = True

    @classmethod
    def __scrape_fields(cls, soup: BeautifulSoup, course: dict[str, object], final_url: str) -> dict[str, object]:
        """The fields the class object and the page state; what neither does is left out.

        :param soup: the parsed page.
        :param course: the page's class object.
        :param final_url: where the fetch landed, whose path holds the class's slug.
        :returns: the fields.
        """
        path = PRODUCT_PATH.match(urlparse(final_url).path)
        found: dict[str, object] = {
            "title": cls.__fold(soup.select_one(COVER_TITLE)) or cls.__fold(course.get("publicTitle")),
            "site_id": path[1] if path is not None else None,
            "authors": cls.__scrape_authors(course),
            "level": cls.__scrape_level(course),
            "advertised_duration": cls.__scrape_duration(course),
            "advertised_tags": list(dict.fromkeys(cls.__scrape_tags(soup) + cls.__language_tags(course))),
        }
        return {name: value for name, value in found.items() if value}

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
    def __scrape_authors(cls, course: dict[str, object]) -> list[object]:
        """The instructors as plain names, since Coloso has no page of an instructor's own.

        An older class lists no ``creators``: its ``instructor`` names one, or else its ``publicDescription``, the
        line under the title, does after its last comma (``Illustrator, Shiba``).

        :param course: the page's class object.
        :returns: the names in the object's order, each once.
        """
        creators = course.get("creators")
        names = [
            cls.__fold(creator.get("publicName"))
            for creator in (creators if isinstance(creators, list) else [])
            if isinstance(creator, dict)
        ]
        if not any(names):
            names = [cls.__fold(course.get("instructor"))]
        if not any(names):
            line = cls.__fold(course.get("publicDescription"))
            names = [line.rpartition(",")[2].strip()] if "," in line else []
        return list(dict.fromkeys(name for name in names if name))

    @staticmethod
    def __scrape_level(course: dict[str, object]) -> list[str]:
        """The levels the class object's tiers are, from its ``qualification``, a comma-separated range.

        :param course: the page's class object.
        :returns: the levels from lowest to highest, each once; a tier with no known name adds none.
        """
        qualification = course.get("qualification")
        tiers = qualification.split(",") if isinstance(qualification, str) else []
        levels = {LEVELS[tier.strip()] for tier in tiers if tier.strip() in LEVELS}
        return [level for level in SCHEMA_LEVELS if level in levels]

    @staticmethod
    def __scrape_duration(course: dict[str, object]) -> int | None:
        """The class's advertised length, from the class object's ``runningTime``, in minutes.

        :param course: the page's class object.
        :returns: the length in seconds, or `None` when the object states none.
        """
        minutes = course.get("runningTime")
        if isinstance(minutes, int) and not isinstance(minutes, bool):
            minutes = str(minutes)
        return int(minutes) * 60 if isinstance(minutes, str) and minutes.isdigit() and int(minutes) else None

    @classmethod
    def __scrape_tags(cls, soup: BeautifulSoup) -> list[str]:
        """The category links and keyword chips as tags: lowercased, underscores read as spaces, each once; the chips
        naming a language are left to :meth:`__language_tags`.

        :param soup: the parsed page.
        :returns: the tags in page order.
        """
        tags: list[str] = []
        for link in soup.select(TAG_CHIPS):
            text = cls.__fold(link)
            tag = " ".join(text.replace("_", " ").split()).lower()
            if tag and tag not in tags and LANGUAGE_CHIP.match(text) is None:
                tags.append(tag)
        return tags

    @staticmethod
    def __language_tags(course: dict[str, object]) -> list[str]:
        """The language of a class not taught in English, and whether it has English subtitles.

        :param course: the page's class object, whose ``extras`` name its audio and subtitle languages.
        :returns: the tags; none for a class taught in English or one whose object states no language.
        """
        extras = course.get("extras")
        audio = extras.get("audio") if isinstance(extras, dict) else None
        captions = extras.get("captions") if isinstance(extras, dict) else None
        if not isinstance(audio, str) or not audio or audio == ENGLISH:
            return []
        tags = [AUDIO_LANGUAGES[audio]] if audio in AUDIO_LANGUAGES else []
        subtitles = captions.split(",") if isinstance(captions, str) else []
        if ENGLISH in (code.strip() for code in subtitles):
            tags.append(ENGLISH_SUBTITLES)
        return tags
