"""Tests for writing a page's name as Markdown, shared by the scrapers."""

from pytest import mark, param
from rehuco_agent.scraping.markdown_text import MarkdownText

# region MarkdownText tests


@mark.parametrize(
    "text, expected",
    [
        param("", "", id="empty"),
        param("Plain name", "Plain name", id="plain"),
        param("A * star & <tag>", "A \\* star & <tag>", id="inline markup"),
        param("1. Getting started", "1\\. Getting started", id="numbered"),
        param("2) Second", "2\\) Second", id="numbered with a parenthesis"),
        param("2019 in review", "2019 in review", id="a number that opens no list"),
        param("- Dashed", "\\- Dashed", id="dash"),
        param("# Hash", "\\# Hash", id="heading mark"),
        param("> Quoted", "\\> Quoted", id="quote"),
        param("Sharp C #", "Sharp C #", id="closing hash left alone"),
    ],
)
def test_name_escapes_what_markdown_would_read_as_markup(text: str, expected: str) -> None:
    """
    Test that a name reads back as the same text.

    **Test steps:**

    * write the name as Markdown
    * verify the inline marks and the block mark it opens with are escaped, and nothing else
    """
    assert MarkdownText.name(text) == expected


@mark.parametrize(
    "text, expected",
    [
        param("", "", id="empty"),
        param("Getting started", "Getting started", id="plain"),
        param("Sharp C #", "Sharp C \\#", id="closing hash"),
        param("Sharp C ##", "Sharp C \\##", id="closing hashes"),
        param("C#", "C#", id="hash inside a word"),
        param("1. Intro #", "1\\. Intro \\#", id="numbered, closing hash"),
    ],
)
def test_heading_keeps_a_closing_run_of_hashes(text: str, expected: str) -> None:
    """
    Test that a heading's closing ``#`` survives CommonMark's stripping of it.

    **Test steps:**

    * write the name as a heading's text
    * verify the first ``#`` of a closing run is escaped, besides what :meth:`MarkdownText.name` escapes
    """
    assert MarkdownText.heading(text) == expected


# endregion
