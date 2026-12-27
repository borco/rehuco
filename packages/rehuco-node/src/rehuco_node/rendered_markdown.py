"""A tutorial's Markdown as HTML for its page ([[nodes#web-pages]], #797).

The text may come from a scraped page or a downloaded pack, so it is hostile: whatever was done to it before, the
sanitizer comes last, and the page shows nothing it did not answer. The rendered text loads nothing from the internet:
an image there becomes a link to it.
"""

import html
import logging
import posixpath
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final
from urllib.parse import quote, unquote, urlsplit

import markdown
import nh3
from bs4 import BeautifulSoup, Tag
from markdown.inlinepatterns import BacktickInlineProcessor
from markupsafe import Markup

from .media_files import MEDIA_PATH

LOG: Final = logging.getLogger(__name__)

MARKDOWN_EXTENSIONS: Final = ("fenced_code", "tables", "sane_lists", "nl2br")
"""The agent's own, so a description reads the same in both."""

INLINE_CODE: Final = r"(?:(?<!\\)((?:\\{2})+)(?=`+)|(?<!\\)(?<!(?<!\\)`)(`++)(.+?)(?<!`)\2(?!`))"
"""``markdown``'s own pattern, but a run of backticks opens a code only as a whole. Its own tries every part of the run,
and a thousand backticks hold the interpreter, so the whole node, for seconds."""

WEB_SCHEMES: Final = ("http", "https")
LINK_SCHEMES: Final = {*WEB_SCHEMES, "mailto"}


def is_web_address(address: str) -> bool:
    """Whether an address is a web page's, so that a link to it may be shown.

    :param address: the address, as someone typed or a site gave it.
    """
    try:
        parts = urlsplit(address)
    except ValueError:
        return False
    return parts.scheme in WEB_SCHEMES and bool(parts.netloc)


@dataclass(frozen=True, slots=True)
class ContentAddresses:
    """Where the files beside a record are, for a text that names them by relative paths.

    :param media: the address of the record's folder under :data:`~rehuco_node.media_files.MEDIA_PATH`.
    :param pages: the pages of the files the tutorial's page shows itself, by path under the record's folder.
    """

    media: str
    pages: Mapping[str, str] = field(default_factory=dict)

    def media_of(self, path: str) -> str:
        """The address a file is served at.

        :param path: its path under the record's folder.
        """
        return f"{self.media}/{quote(path)}"

    @staticmethod
    def local_path(reference: str, folder: str) -> str | None:
        """The file a relative reference names.

        :param reference: the reference, percent-encoded or not.
        :param folder: the folder of the text it stands in, under the record's; empty for the record's own.
        :returns: its path under the record's folder; ``None`` when it is none: another site's, a place in the text
            itself, an absolute path, or one that climbs out of the record's folder.
        """
        try:
            parts = urlsplit(reference)
        except ValueError:
            return None
        # a text written on Windows may spell its folders with a backslash
        path = unquote(parts.path).replace("\\", "/")
        if parts.scheme or parts.netloc or not path or path.startswith("/"):
            return None
        joined = posixpath.normpath(posixpath.join(folder, path))
        return None if joined in (".", "..") or joined.startswith("../") else joined


class MarkdownRenderer:  # pylint: disable=too-few-public-methods
    """Renders the texts of one tutorial.

    :param addresses: where the files beside its record are.
    """

    def __init__(self, addresses: ContentAddresses) -> None:
        self.__addresses: Final = addresses

    def render(self, text: str, folder: str = "") -> Markup:
        """Render a text.

        :param text: the Markdown.
        :param folder: the folder it is in, under the record's; empty for the record's own.
        :returns: the HTML, safe in a page; the text itself, escaped, when it cannot be rendered.
        """
        try:
            converter = markdown.Markdown(extensions=list(MARKDOWN_EXTENSIONS))
            # the name and the priority of the one it replaces
            converter.inlinePatterns.register(BacktickInlineProcessor(INLINE_CODE), "backtick", 190)
            soup = BeautifulSoup(converter.convert(text), "html.parser")
            for image in soup.find_all("img"):
                self.__readdress_image(soup, image, folder)
            for link in soup.find_all("a", href=True):
                self.__readdress_link(link, folder)
            cleaned = nh3.clean(str(soup), url_schemes=set(LINK_SCHEMES), attribute_filter=self.__allowed)
        except (RecursionError, ValueError) as error:
            # a text nested deeper than the renderer goes: hostile, or broken
            LOG.warning("could not render a Markdown text: %s", error)
            cleaned = f"<pre>{html.escape(text)}</pre>"
        return Markup(cleaned)  # nosec B704 - the sanitizer's output, or escaped

    def __readdress_image(self, soup: BeautifulSoup, image: Tag, folder: str) -> None:
        """Point an image at its file, or put a link in the place of one on the internet.

        :param soup: the document it is in.
        :param image: the image.
        :param folder: the text's folder.
        """
        source = str(image.get("src", ""))
        path = self.__addresses.local_path(source, folder)
        if path is not None:
            image["src"] = self.__addresses.media_of(path)
            return
        name = str(image.get("alt", "")) or source
        address = f"https:{source}" if source.startswith("//") else source
        if is_web_address(address) and image.find_parent("a") is None:
            link = soup.new_tag("a", href=address)
            link.string = name
            image.replace_with(link)
        else:
            # inside a link already, or nowhere a browser may go
            image.replace_with(str(image.get("alt", "")))

    def __readdress_link(self, link: Tag, folder: str) -> None:
        """Point a link at the page or the file it names; one that names neither, nor another site, is no link.

        :param link: the link.
        :param folder: the text's folder.
        """
        reference = str(link["href"])
        path = self.__addresses.local_path(reference, folder)
        if path is not None:
            link["href"] = self.__addresses.pages.get(path) or self.__addresses.media_of(path)
        elif not (is_web_address(reference) or reference.lower().startswith("mailto:")):
            del link["href"]

    @staticmethod
    def __allowed(_tag: str, attribute: str, value: str) -> str | None:
        """What the sanitizer keeps of an attribute it lets through: an image loads from the node alone.

        :param _tag: the element.
        :param attribute: the attribute.
        :param value: its value.
        """
        return None if attribute == "src" and not value.startswith(f"{MEDIA_PATH}/") else value
