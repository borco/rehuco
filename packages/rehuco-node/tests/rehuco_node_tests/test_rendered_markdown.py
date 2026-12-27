"""Tests for a tutorial's Markdown as HTML (#797, [[nodes#web-pages]])."""

from typing import Final

from pytest import LogCaptureFixture, fixture, mark
from pytest_mock import MockerFixture
from rehuco_node.rendered_markdown import ContentAddresses, MarkdownRenderer, is_web_address

MEDIA: Final = "/media/root/Krita"
PAGES: Final = {"docs/notes.md": "/tutorial/root/Krita/info.rehu?file=docs/notes.md#content"}


@fixture
def renderer() -> MarkdownRenderer:
    """A renderer for a record in the folder ``Krita``, whose page shows ``docs/notes.md``."""
    return MarkdownRenderer(ContentAddresses(MEDIA, PAGES))


@mark.parametrize(
    ("source", "folder", "address"),
    [
        ("a.png", "", f"{MEDIA}/a.png"),
        ("a.png", "docs", f"{MEDIA}/docs/a.png"),
        ("./img/a.png", "docs", f"{MEDIA}/docs/img/a.png"),
        ("../a.png", "docs", f"{MEDIA}/a.png"),
        ("my%20art%20%231.png", "", f"{MEDIA}/my%20art%20%231.png"),
    ],
)
def test_a_relative_image_is_its_media_address(
    renderer: MarkdownRenderer, source: str, folder: str, address: str
) -> None:
    """**Test steps:**

    * render an image beside the text, in a folder under it and in the one above, and one with an escaped name
    """
    assert f'src="{address}"' in renderer.render(f"![art]({source})", folder)


def test_an_image_spelled_with_backslashes_is_found(renderer: MarkdownRenderer) -> None:
    """**Test steps:**

    * render an image tag as a Windows tool writes it
    """
    assert f'src="{MEDIA}/img/a.png"' in renderer.render('<img src="img\\a.png">')


@mark.parametrize("source", ["../a.png", "docs/../../a.png", "%2e%2e/a.png", "/etc/a.png", "file:///a.png", "..", ""])
def test_an_image_outside_the_record_is_its_name_alone(renderer: MarkdownRenderer, source: str) -> None:
    """**Test steps:**

    * render an image whose address leaves the record's folder
    """
    rendered = renderer.render(f'<img src="{source}" alt="art">')

    assert "<img" not in rendered
    assert "href" not in rendered
    assert "art" in rendered


@mark.parametrize(
    ("source", "address"),
    [("https://example.com/a.png", "https://example.com/a.png"), ("//example.com/a.png", "https://example.com/a.png")],
)
def test_an_image_from_the_internet_is_a_link(renderer: MarkdownRenderer, source: str, address: str) -> None:
    """**Test steps:**

    * render one with a name and one without
    * verify nothing is loaded
    """
    named = renderer.render(f"![art]({source})")
    unnamed = renderer.render(f"![]({source})")

    assert f'<a href="{address}" rel="noopener noreferrer">art</a>' in named
    assert f">{source}</a>" in unnamed
    assert "<img" not in named + unnamed


def test_an_image_from_the_internet_in_a_link_leaves_the_link(renderer: MarkdownRenderer) -> None:
    """**Test steps:**

    * render a picture that is itself a link
    """
    rendered = renderer.render("[![art](https://example.com/a.png)](https://example.com)")

    assert '<a href="https://example.com" rel="noopener noreferrer">art</a>' in rendered


@mark.parametrize(
    ("reference", "address"),
    [
        ("notes.md", PAGES["docs/notes.md"]),
        ("notes.md#part", PAGES["docs/notes.md"]),
        ("brushes.zip", f"{MEDIA}/docs/brushes.zip"),
        ("https://example.com", "https://example.com"),
        ("mailto:a@example.com", "mailto:a@example.com"),
    ],
)
def test_a_link_opens_the_page_or_the_file(renderer: MarkdownRenderer, reference: str, address: str) -> None:
    """A file the tutorial's page shows opens there; any other is left to the browser.

    **Test steps:**

    * render a link of each kind from a text in ``docs``
    """
    assert f'href="{address}"' in renderer.render(f"[x]({reference})", "docs")


@mark.parametrize(
    "reference",
    ["../../x.zip", "/logout", "https:/logout", "#part", "javascript:alert(1)", "rehuco-video:a.mp4", "http://["],
)
def test_a_link_to_nowhere_is_text(renderer: MarkdownRenderer, reference: str) -> None:
    """**Test steps:**

    * render a link out of the record, to the node itself, inside the text, to a script, to the app, and a broken one
    """
    rendered = renderer.render(f'<a href="{reference}">x</a>', "docs")

    assert "x" in rendered
    assert "href" not in rendered


@mark.parametrize(
    "text",
    [
        "<script>alert(1)</script>",
        '<img src="a.png" onerror="alert(1)">',
        '<p style="background:url(https://example.com/a.png)">x</p>',
        '<iframe src="https://example.com"></iframe>',
        '<video src="https://example.com/a.mp4"></video>',
        '<img srcset="https://example.com/a.png">',
        '<img src="data:image/svg+xml,x">',
        "<svg><image href='https://example.com/a.png'/></svg>",
    ],
)
def test_what_could_run_or_load_is_removed(renderer: MarkdownRenderer, text: str) -> None:
    """**Test steps:**

    * render HTML that runs a script, or loads from the internet
    """
    rendered = renderer.render(text)

    assert "alert" not in rendered
    assert "example.com" not in rendered
    assert "data:" not in rendered


def test_the_agents_extensions_are_rendered(renderer: MarkdownRenderer) -> None:
    """**Test steps:**

    * render a table, a fenced block and a line break
    """
    rendered = renderer.render("| a |\n| --- |\n| b |\n\n```\ncode\n```\n\none\ntwo")

    assert "<td>b</td>" in rendered
    assert "<code>code" in rendered
    assert "one<br>" in rendered


@mark.parametrize(
    ("text", "expected"),
    [
        ("`a`", "<code>a</code>"),
        ("``a ` b``", "<code>a ` b</code>"),
        ("\\`a`", "`a`"),
        ("\\\\`a`", "\\<code>a</code>"),
        ("\\``a`", "`<code>a</code>"),
        ("```a`", "```a`"),
    ],
)
def test_inline_code_is_rendered(renderer: MarkdownRenderer, text: str, expected: str) -> None:
    """**Test steps:**

    * render code between one and two backticks, beside escaped ones, and between runs that do not match
    """
    assert renderer.render(text) == f"<p>{expected}</p>"


def test_a_long_run_of_backticks_does_not_hold_the_node(renderer: MarkdownRenderer) -> None:
    """``markdown``'s own pattern would not finish on this one.

    **Test steps:**

    * render a long run that nothing closes
    """
    text = "`" * 20_000 + "x" * 1_000

    assert renderer.render(text) == f"<p>{text}</p>"


def test_the_sanitizer_drops_an_image_the_rewriting_missed(renderer: MarkdownRenderer, mocker: MockerFixture) -> None:
    """**Test steps:**

    * keep the renderer from rewriting images, and render one from the internet and one of the node's
    """
    mocker.patch.object(MarkdownRenderer, "_MarkdownRenderer__readdress_image")

    rendered = renderer.render(f"![a](https://example.com/a.png) ![b]({MEDIA}/b.png)")

    assert "example.com" not in rendered
    assert f'src="{MEDIA}/b.png"' in rendered


@mark.parametrize("error", [RecursionError("deep"), ValueError("bad")])
def test_a_text_that_cannot_be_rendered_is_shown_escaped(
    renderer: MarkdownRenderer, mocker: MockerFixture, caplog: LogCaptureFixture, error: Exception
) -> None:
    """**Test steps:**

    * make the renderer fail on a text holding markup
    """
    mocker.patch("rehuco_node.rendered_markdown.markdown.Markdown.convert", side_effect=error)

    assert renderer.render("<b>x") == "<pre>&lt;b&gt;x</pre>"
    assert "could not render" in caplog.text


@mark.parametrize(
    ("address", "expected"),
    [
        ("https://example.com/a", True),
        ("http://x", True),
        ("javascript:x", False),
        ("example.com", False),
        ("//[", False),
    ],
)
def test_only_a_web_page_is_a_web_address(address: str, expected: bool) -> None:
    """**Test steps:**

    * ask about each
    """
    assert is_web_address(address) is expected
