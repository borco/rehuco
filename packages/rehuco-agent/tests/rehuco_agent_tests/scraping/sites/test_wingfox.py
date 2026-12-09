"""Tests for the built-in Wingfox scraper (#753)."""

import json
from typing import Final

from pytest import mark, param
from pytest_mock import MockerFixture
from rehuco_agent.scraping.registry import BUILTIN_SCRAPERS
from rehuco_agent.scraping.results import Page, ScrapeResult
from rehuco_agent.scraping.sites.wingfox import Wingfox

COURSE_URL: Final = "https://www.wingfox.com/c/4242"

COVER_URL: Final = "https://img.example.test/covers/4242.jpg"

INTRODUCTION_HTML: Final = """
<div style="padding: 3rem;"><p><span style="font-weight: bold;">What is our update policy?</span><br />Weekly.</p></div>
<h1>The project</h1>
<p><img class="wscnph" title="t" src="//img.example.test/intro/1.jpg" alt="" /><img src="/intro/2.png"
alt="Made-up course" /> <img src="https://img.example.test/intro/3.jpg" alt="[Sale] Made-Up Course" /></p>
<h3>Point 01</h3>
<p><video src="/v/loop.mp4" poster="https://img.example.test/covers/4242.jpg=" muted="muted"></video><img
src="https://img.example.test/intro/1.jpg" alt="A useful caption" /></p>
<p><img src="https://img.example.test/intro/4.jpg" alt="A  USEFUL caption" /><img alt="Missing source" /><video
src="https://cdn.example.test/v/2.mp4" poster="https://img.example.test/intro/5.jpg"></video></p>
<p><img src="data:image/png;base64,AAA=" alt="# A *marked* caption" /><video poster="https://img.example.test/intro/6.jpg"
><source src="/v/3.mp4" /></video></p>
"""

ALBUM_INFO: Final = {
    "album_id": 4242,
    "album_name": "Made-Up  Course",
    "album_lecturer": "Ann  Author",
    "album_picpath": COVER_URL,
    "album_keyword": "Sketching, Lighting，Blender",
    "album_tool_sort_primary_msg": "Blender,Photoshop",
    "video_playtime_total": "12",
    "album_level_sort": "2，3",
    "album_profile": "A summary cut off mid-wo",
}

VIDEO_LIST: Final = [
    {"num": 0, "name": "", "videos": [{"video_name": "Welcome", "video_playtime": "1m 2s"}]},
    {
        "num": 1,
        "name": "Chapter_01  Basics",
        "videos": [
            {"video_name": "1.Lines *and* shapes", "video_playtime": "30m"},
            {"video_name": "2.Values", "video_playtime": ""},
            {"video_name": " ", "video_playtime": "1m"},
            "not a video",
        ],
    },
    {"num": 2, "name": "Nothing yet", "videos": []},
    "not a chapter",
]

ALBUM_DETAIL: Final = {
    "album_content": json.dumps({"pc": INTRODUCTION_HTML, "phone": "<p>The phone layout.</p>"}),
    "video_list": VIDEO_LIST,
    "album_teacher_info": {"teacher_name": "Someone Else"},
}

HARD_BREAK: Final = "  \n"
"""A line break inside a paragraph, as the converter writes one."""

COURSE_DESCRIPTION: Final = f"""A useful caption

Missing source

\\# A \\*marked\\* caption

What is our update policy?{HARD_BREAK}Weekly.

## The project

![](#image-01)
![](#image-02)
![](#image-03)

#### Point 01

[![](#image-00)](https://www.wingfox.com/v/loop.mp4)
![](#image-01)

![](#image-04)
[![](#image-05)](https://cdn.example.test/v/2.mp4)

[![](#image-06)](https://www.wingfox.com/v/3.mp4)

## Content

* Welcome (1m 2s)

### Chapter\\_01 Basics

* 1.Lines \\*and\\* shapes (30m)
* 2.Values"""


def state_script(state: object) -> str:
    """The script the page assigns its state in, holding ``state``.

    :param state: the state to embed.
    :returns: the script element, with the code that follows the assignment on a live page.
    """
    return f"<script>window.__INITIAL_STATE__={json.dumps(state, ensure_ascii=False)};(function(){{}}());</script>"


def course_html(info: object = None, detail: object = None) -> str:
    """A course page whose album holds ``info`` and ``detail``.

    :param info: the album's ``album_info``, or `None` for :data:`ALBUM_INFO`.
    :param detail: the album's ``album_detail``, or `None` for :data:`ALBUM_DETAIL`.
    :returns: the page.
    """
    album = {
        "loading": False,
        "album_info": ALBUM_INFO if info is None else info,
        "album_detail": ALBUM_DETAIL if detail is None else detail,
    }
    return f"<html><head><script>var other = 1;</script></head><body>{state_script({'albumPage': album})}</body></html>"


def scrape(html: str, url: str = COURSE_URL) -> ScrapeResult:
    """Scrape ``html`` as if fetched from ``url``.

    :param html: the page's markup.
    :param url: where the fetch landed.
    :returns: the result.
    """
    return Wingfox().scrape_page(Page(url=url, final_url=url, html=html))


@mark.parametrize(
    "url, expected",
    [
        param(COURSE_URL, True, id="course"),
        param("https://wingfox.com/c/4242/", True, id="no www, trailing slash"),
        param("https://www.wingfox.com/c/4242?utm_source=x", True, id="query"),
        param("https://WWW.WINGFOX.COM/c/4242", True, id="host in capitals"),
        param("https://www.wingfox.com/c/", False, id="no id"),
        param("https://www.wingfox.com/c/made-up", False, id="not a number"),
        param("https://www.wingfox.com/c/4242/play", False, id="sub-page"),
        param("https://www.wingfox.com/tutorials/soft/?sw=75", False, id="listing"),
        param("https://www.example.test/c/4242", False, id="another site"),
    ],
)
def test_matches_course_pages_only(url: str, expected: bool) -> None:
    """
    Test that only a course page's address is matched.

    **Test steps:**

    * ask the scraper about the address
    * verify the answer
    """
    assert Wingfox().matches(url) is expected


def test_is_built_in_and_needs_no_browser() -> None:
    """
    Test that the scraper ships with the app and is fetched without the persona browser.

    **Test steps:**

    * look the scraper up among the built-ins
    * verify it asks for no browser and names its site
    """
    assert Wingfox in BUILTIN_SCRAPERS
    assert Wingfox.needs_browser is False
    assert Wingfox.publisher == Wingfox.site_name == "Wingfox"


def test_reads_the_fields() -> None:
    """
    Test that the fields come from the album's data, its levels and hours converted and its lists made tags.

    **Test steps:**

    * scrape a course page
    * verify every field: the folded title and lecturer, the levels the codes name (split on a full-width comma too),
      the hours in seconds, the keywords then the tools each once
    """
    assert scrape(course_html()).fields == {
        "title": "Made-Up Course",
        "site_id": "4242",
        "authors": ["Ann Author"],
        "level": ["intermediate", "advanced"],
        "advertised_duration": 43200,
        "advertised_tags": ["sketching", "lighting", "blender", "photoshop"],
    }


def test_falls_back_to_the_teacher() -> None:
    """
    Test that a course whose album names no lecturer takes its author from the teacher's card.

    **Test steps:**

    * scrape a page whose album lacks the lecturer
    * verify the author is the teacher's
    """
    info = {key: value for key, value in ALBUM_INFO.items() if key != "album_lecturer"}

    assert scrape(course_html(info)).fields["authors"] == ["Someone Else"]


@mark.parametrize(
    "url, album_id, expected",
    [
        param(COURSE_URL, 777, "4242", id="the address's"),
        param("https://www.wingfox.com/course", 777, "777", id="the album's, the address naming none"),
        param("https://www.wingfox.com/course", " 777 ", "777", id="the album's as text"),
        param("https://www.wingfox.com/course", True, None, id="not an id"),
    ],
)
def test_takes_the_id_from_the_address_first(url: str, album_id: object, expected: str | None) -> None:
    """
    Test that the course's id is the one its address names, the album's only when the page landed elsewhere.

    **Test steps:**

    * scrape a page landed at the address, its album holding the id
    * verify the id
    """
    fields = scrape(course_html({**ALBUM_INFO, "album_id": album_id}), url).fields

    assert fields.get("site_id") == expected


@mark.parametrize(
    "name, expected",
    [
        param("# Intro", "\\# Intro", id="heading"),
        param("> Quote", "\\> Quote", id="quote"),
        param("- Dash", "\\- Dash", id="dash"),
        param("+ Plus", "\\+ Plus", id="plus"),
        param("1. First", "1\\. First", id="numbered"),
        param("12) Twelfth", "12\\) Twelfth", id="numbered with a parenthesis"),
        param("``` Fenced", "\\``` Fenced", id="code fence"),
        param("~~~ Fenced", "\\~~~ Fenced", id="tilde fence"),
        param("<!-- Hidden", "\\<!-- Hidden", id="html block"),
        param("[ref]: https://example.test", "\\[ref]: https://example.test", id="link definition"),
        param("1.First", "1.First", id="number run into its name"),
        param("Part 1. First", "Part 1. First", id="mark inside"),
    ],
)
def test_escapes_a_name_that_would_open_a_block(name: str, expected: str) -> None:
    """
    Test that a video's name starting with what Markdown reads as a block's mark is escaped, and one that only holds
    such a mark is not.

    **Test steps:**

    * scrape a page whose one video has the name
    * verify the list item
    """
    detail = {"video_list": [{"name": "", "videos": [{"video_name": name}]}]}

    assert scrape(course_html(detail=detail)).description == f"## Content\n\n* {expected}"


def test_downloads_the_cover_then_the_introductions_pictures() -> None:
    """
    Test that the cover takes slot 0 and the introduction's pictures and posters follow in page order, each address
    once.

    **Test steps:**

    * scrape a page whose introduction repeats a picture, names one relative to the site, one without a scheme and
      one as ``data:``, and plays a video whose poster is the cover with a stray ``=``
    * verify the images, each with its slot, none twice, the ``data:`` picture left out
    """
    images = scrape(course_html()).images

    assert [(image.slot, image.url, image.referrer) for image in images] == [
        (0, COVER_URL, None),
        (1, "https://img.example.test/intro/1.jpg", None),
        (2, "https://www.wingfox.com/intro/2.png", None),
        (3, "https://img.example.test/intro/3.jpg", None),
        (4, "https://img.example.test/intro/4.jpg", None),
        (5, "https://img.example.test/intro/5.jpg", None),
        (6, "https://img.example.test/intro/6.jpg", None),
    ]


def test_lays_the_description_out() -> None:
    """
    Test the whole description: the useful ALT texts, the introduction with each picture on its own line, then the
    video list.

    **Test steps:**

    * scrape a page with empty, title-like, marked-up and repeated ALT texts (one in another case), a top-level
      heading in its introduction, videos with posters (one naming its file in a ``<source>``), a phone layout and a
      video list with a nameless chapter, an empty one and broken entries
    * verify the description exactly: the ALT texts escaped, no phone layout, no picture's ALT text inside its link,
      no empty chapter
    """
    assert scrape(course_html()).description == COURSE_DESCRIPTION


def test_result_passes_the_schema() -> None:
    """
    Test that the whole result is accepted by the scrape-result schema.

    **Test steps:**

    * scrape a full course page
    * pass the result through the validation every scrape goes through
    * verify nothing is rejected or changed
    """
    result = scrape(course_html())

    assert ScrapeResult.coerce(result) == result


@mark.parametrize(
    "html",
    [
        param("<html><body><p>Not a course.</p></body></html>", id="no state"),
        param("<script>window.__INITIAL_STATE__={broken;</script>", id="unreadable state"),
        param(state_script(["not", "a", "state"]), id="not an object"),
        param(state_script({"homePage": {}}), id="no album"),
        param(state_script({"albumPage": {"album_info": "none"}}), id="no album info"),
        param(course_html({"album_id": 4242, "album_name": " "}), id="no title"),
    ],
)
def test_page_without_a_course_yields_nothing(html: str) -> None:
    """
    Test that a page without a course's data yields an empty result.

    **Test steps:**

    * scrape the page
    * verify the result is empty
    """
    assert scrape(html) == ScrapeResult(fields={}, description=None, images=())


@mark.parametrize(
    "content, expected",
    [
        param("<p>Plain <b>HTML</b>.</p>", "Plain **HTML**.", id="not JSON"),
        param(json.dumps({"phone": "<p>Phone only.</p>"}), None, id="no pc layout"),
        param(json.dumps(["not", "layouts"]), None, id="not layouts"),
        param(None, None, id="none"),
    ],
)
def test_reads_an_introduction_in_any_shape(content: object, expected: str | None) -> None:
    """
    Test that an introduction that is not a pair of layouts is read as HTML when it is a string, and left out when it
    has no wide-screen layout.

    **Test steps:**

    * scrape a page whose introduction has the shape, and no video list
    * verify the description
    """
    result = scrape(course_html(detail={"album_content": content}))

    assert (result.description, len(result.images)) == (expected, 1)


def test_state_nested_too_deep_yields_nothing(mocker: MockerFixture) -> None:
    """
    Test that a state the JSON parser cannot follow to its end yields an empty result.

    A real one is ``[`` repeated past what the stack holds, which only a small stack refuses: Python 3.14 bounds its
    recursion by the stack itself, so a CI runner with a large one parses on and refuses it as malformed instead.

    **Test steps:**

    * make the parser raise ``RecursionError``
    * scrape a full course page
    * verify the result is empty
    """
    mocker.patch.object(json.JSONDecoder, "raw_decode", side_effect=RecursionError)

    assert scrape(course_html()) == ScrapeResult(fields={}, description=None, images=())


def test_introduction_json_nested_too_deep_is_left_out(mocker: MockerFixture) -> None:
    """
    Test that an introduction whose JSON the parser cannot follow to its end is left out, not read as HTML.

    As for the state, a stack-dependent input would not reach this on every runner, so the parser is made to raise.

    **Test steps:**

    * scrape a page whose introduction is JSON, the parser raising ``RecursionError`` on it
    * verify there is no description and the cover is still the one image
    """
    content = json.dumps({"pc": "<p>Never read.</p>"})
    html = course_html(detail={"album_content": content})
    mocker.patch("rehuco_agent.scraping.sites.wingfox.json.loads", side_effect=RecursionError)

    result = scrape(html)

    assert (result.description, len(result.images)) == (None, 1)


def test_videos_without_a_file_or_a_poster() -> None:
    """
    Test that a video without a poster is named by its address, one naming no file is its poster alone, and one with
    neither is left out.

    **Test steps:**

    * scrape an introduction with a video without a poster, one without a file and one with nothing, and no cover
    * verify the poster is the only image and the description links the first video and shows the poster unlinked
    """
    introduction = '<p><video src="/v.mp4"></video><video poster="/poster.jpg"></video><video></video>Text.</p>'
    info = {key: value for key, value in ALBUM_INFO.items() if key != "album_picpath"}

    result = scrape(course_html(info, {"album_content": json.dumps({"pc": introduction})}))

    assert result.description == "<https://www.wingfox.com/v.mp4>![](#image-00)Text."
    assert [(image.slot, image.url) for image in result.images] == [(0, "https://www.wingfox.com/poster.jpg")]


@mark.parametrize(
    "name, expected",
    [
        param("Lesson #", "Lesson \\#", id="closing mark"),
        param("Lesson ##", "Lesson \\##", id="closing run"),
        param("Learn C#", "Learn C#", id="mark run into a word"),
        param("#", "\\#", id="mark alone"),
    ],
)
def test_keeps_a_chapter_heading_whole(name: str, expected: str) -> None:
    """
    Test that a chapter's name ending in what CommonMark strips from a heading keeps it, escaped.

    **Test steps:**

    * scrape a page whose one chapter has the name
    * verify the chapter's heading
    """
    detail = {"video_list": [{"name": name, "videos": [{"video_name": "Video"}]}]}

    assert scrape(course_html(detail=detail)).description == f"## Content\n\n### {expected}\n\n* Video"


def test_links_and_downloads_web_addresses_only() -> None:
    """
    Test that a malformed or non-web address is neither downloaded nor linked, and a video's file is the first
    ``<source>`` naming one.

    **Test steps:**

    * scrape an introduction with a picture on an unclosed IPv6 host, a video on one, a ``javascript:`` video, a
      video whose first ``<source>`` names nothing and whose second names no web address, and a video whose poster
      is a ``data:`` one
    * verify only the web posters are downloaded, the bad videos are their posters alone, the fourth links its third
      source, and the last is named by its address
    """
    introduction = (
        '<p><img src="http://[bad/a.jpg" /><video src="http://[bad/v.mp4" poster="/p1.jpg"></video>'
        '<video src="javascript:alert(1)" poster="/p2.jpg"></video><video poster="/p3.jpg"><source src=" " />'
        '<source src="blob:made-up" /><source src="/v3.mp4" /></video>'
        '<video src="/v4.mp4" poster="data:image/png;base64,AA=="></video></p>'
    )

    result = scrape(course_html(detail={"album_content": json.dumps({"pc": introduction})}))

    assert result.description == (
        "![](#image-01)\n![](#image-02)\n[![](#image-03)](https://www.wingfox.com/v3.mp4)"
        "<https://www.wingfox.com/v4.mp4>"
    )
    assert [image.url for image in result.images] == [
        COVER_URL,
        "https://www.wingfox.com/p1.jpg",
        "https://www.wingfox.com/p2.jpg",
        "https://www.wingfox.com/p3.jpg",
    ]


def test_introduction_nested_too_deep_is_left_out() -> None:
    """
    Test that an introduction nested deeper than it can be read is left out with its pictures, the rest kept.

    **Test steps:**

    * scrape a page whose introduction holds a picture inside thousands of nested blocks
    * verify the cover is the only image, and the description is the video list's
    """
    introduction = '<img src="/first.jpg" />' + "<div>" * 5000 + '<img src="/deep.jpg" />' + "</div>" * 5000
    detail = {"album_content": json.dumps({"pc": introduction}), "video_list": VIDEO_LIST}

    result = scrape(course_html(detail=detail))

    assert result.description is not None and result.description.startswith("## Content")
    assert [image.url for image in result.images] == [COVER_URL]


@mark.parametrize(
    "introduction",
    [
        param('<ol start="²"><li>An item</li></ol>', id="list start the converter cannot read"),
        param('<table><tr><td colspan="²">A cell</td></tr></table>', id="column span the converter cannot read"),
    ],
)
def test_introduction_the_converter_cannot_read_is_left_out(introduction: str) -> None:
    """
    Test that an introduction whose markup the converter fails on is left out with its pictures, the rest kept.

    **Test steps:**

    * scrape a page whose introduction holds a picture and the markup
    * verify the cover is the only image, and the description is the video list's
    """
    detail = {"album_content": json.dumps({"pc": '<img src="/first.jpg" />' + introduction}), "video_list": VIDEO_LIST}

    result = scrape(course_html(detail=detail))

    assert result.description is not None and result.description.startswith("## Content")
    assert [image.url for image in result.images] == [COVER_URL]


def test_video_inside_a_video() -> None:
    """
    Test that a video nested inside another goes with it, whether the outer one is replaced or left out.

    **Test steps:**

    * scrape an introduction with a video holding another, and one with neither a file nor a poster holding another,
      and no cover
    * verify the first outer video is the only one named
    """
    introduction = (
        '<video src="/outer.mp4"><video src="/inner.mp4"></video></video>'
        '<video><video src="/lost.mp4"></video></video>Text.'
    )
    info = {key: value for key, value in ALBUM_INFO.items() if key != "album_picpath"}

    result = scrape(course_html(info, {"album_content": json.dumps({"pc": introduction})}))

    assert result.description == "<https://www.wingfox.com/outer.mp4>Text."


def test_more_pictures_than_slots_keep_their_addresses() -> None:
    """
    Test that an introduction with more pictures than the slots hold keeps its pictures' addresses, each on its own
    line, and only the cover is downloaded.

    **Test steps:**

    * scrape an introduction of 100 pictures and a video's poster, which with the cover is two more than the slots
    * verify the cover is the only image and the description links every picture where it is
    """
    pictures = "".join(f'<img src="https://img.example.test/{index}.jpg" />' for index in range(100))
    introduction = f'<p>{pictures}<video src="/v.mp4" poster="/p.jpg"></video></p>'

    result = scrape(course_html(detail={"album_content": json.dumps({"pc": introduction})}))

    lines = [f"![](https://img.example.test/{index}.jpg)" for index in range(100)]
    lines.append("[![](https://www.wingfox.com/p.jpg)](https://www.wingfox.com/v.mp4)")
    assert result.description == "\n".join(lines)
    assert [(image.slot, image.url) for image in result.images] == [(0, COVER_URL)]


@mark.parametrize(
    "levels, hours",
    [
        param("9", "about 12", id="unknown level, hours as text"),
        param("", "", id="empty"),
        param(None, None, id="absent"),
        param(2, 12.5, id="not text"),
        param("4", "123456", id="hours past five digits"),
        param("4", "9" * 5000, id="hours past what a number is read from"),
    ],
)
def test_unreadable_level_and_duration_are_left_out(levels: object, hours: object) -> None:
    """
    Test that a level code the site has not been seen to use, and hours that are not a whole number, are left out.

    **Test steps:**

    * scrape a page with the level codes and hours
    * verify neither field is filled
    """
    info = {**ALBUM_INFO, "album_level_sort": levels, "video_playtime_total": hours}

    fields = scrape(course_html(info)).fields

    assert "level" not in fields
    assert "advertised_duration" not in fields
