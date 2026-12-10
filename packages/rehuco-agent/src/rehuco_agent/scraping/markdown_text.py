"""A name read off a page, written into a scraped description as Markdown ([[acquisition-tooling#scraper-protocols]]).

A course's title, a chapter's or a video's name is plain text, and page text is hostile Markdown (#753): converted
as it stands, a ``*`` would start emphasis and a name opening with ``1.`` or ``-`` a list. The text is HTML-escaped and
run through `~.html_markdown.HtmlMarkdown`, which escapes inline markup, and the block mark the converter leaves alone
is escaped here. Shared by every scraper that writes names into its description (Wingfox, LinkedIn Learning,
Pluralsight, Learn Squared).
"""

import html
import re
from typing import Final

from .html_markdown import HtmlMarkdown

BLOCK_MARKER: Final = re.compile(r"^(?:[#>+=\-`~<\[]|\d+(?=[.)](?:\s|$)))")
"""What would open a block when a text starts with it, which the converter leaves unescaped: a heading, a quote, a list
item or a numbered one (a section's own ``1. `` mark), a code fence, an HTML block or a link's definition. A ``\\``
goes before the mark, or before a number's ``.`` or ``)``."""

HEADING_END: Final = re.compile(r"(\s)(#+)$")
"""The closing run of ``#`` CommonMark strips from a heading: a name ending in one has its first escaped."""


class MarkdownText:
    """Writes a name as Markdown that reads back as the same text."""

    @staticmethod
    def name(text: str) -> str:
        """A name as Markdown, what Markdown would read as markup escaped.

        :param text: the name, its spaces already folded.
        :returns: the Markdown, empty when the name is.
        """
        markdown = HtmlMarkdown.convert(html.escape(text)) if text else ""
        match = BLOCK_MARKER.match(markdown)
        if match is None:
            return markdown
        if match[0][0].isdigit():
            return f"{match[0]}\\{markdown[match.end() :]}"
        return f"\\{markdown}"

    @classmethod
    def heading(cls, text: str) -> str:
        """A name as the text of a heading: :meth:`name`, a closing run of ``#`` kept by escaping its first.

        :param text: the name, its spaces already folded.
        :returns: the Markdown, empty when the name is.
        """
        return HEADING_END.sub(r"\1\\\2", cls.name(text))
