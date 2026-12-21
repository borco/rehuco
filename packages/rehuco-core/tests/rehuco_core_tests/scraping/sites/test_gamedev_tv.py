"""Tests for the built-in GameDev.tv scraper (#775)."""

import json
from typing import Final

from pytest import MonkeyPatch, mark, param
from rehuco_core.scraping.html_markdown import HtmlMarkdown
from rehuco_core.scraping.registry import BUILTIN_SCRAPERS
from rehuco_core.scraping.results import Page, ScrapeResult
from rehuco_core.scraping.sites.gamedev_tv import GameDevTv

COURSE_URL: Final = "https://gamedev.tv/courses/made-up-course"

PRODUCT: Final = {
    "@type": "Product",
    "name": "Made-Up Course (object)",
    "description": (
        '<p>The <strong>text</strong>, with <a href="/courses">a link</a> and <a href="javascript:alert(1)">a script'
        '</a>.</p><h2>A heading</h2><p><img src="p.jpg">Second&nbsp;paragraph.</p>'
    ),
    "image": [
        "https://img.example.test/cover.jpg",
        "https://video.example.test/embed/1",
        "https://img.example.test/2.jpg",
    ],
}

RECORD: Final = {
    "id": 1,
    "title": "Made-Up  Course",
    "slug": "made-up-course",
    "launchDate": "2025-12-31T23:59:58.000Z",
    "level": "Beginner",
    "duration": "26:13:17",
    "categories": [{"name": "Unreal"}, {"name": "Visual  Scripting"}, {"name": "unreal"}, {}, 7],
}


def lesson(key: str, number: int, name: str, length: str) -> list[object]:
    """A lesson's element, as the page's flight data holds it.

    :param key: its key, the lesson's id.
    :param number: its number.
    :param name: its name.
    :param length: its length, ``$undefined`` for none.
    :returns: the element.
    """
    title = ["$", "span", None, {"children": [number, ". ", ["$", "span", None, {"children": name}]]}]
    side = ["$", "div", "2", {"children": [["$", "span", None, {"children": length}], ["$", "svg", None, {}]]}]
    return ["$", "$1", key, {"children": [False, ["$", "div", None, {"children": [title, side]}]]}]


def section(key: str, index: int, title: str, lessons: list[object]) -> list[object]:
    """A section's element.

    :param key: its key, the section's id.
    :param index: its place.
    :param title: its title.
    :param lessons: its lessons, or references to them.
    :returns: the element.
    """
    return ["$", "$L8d", key, {"index": index, "title": title, "children": lessons}]


TEXT_ROW: Final = "Caf\u00e9 \u2013 text"

SECOND_LESSONS: Final = [lesson("12", 1, "- Dashed *name*", "$undefined"), "$Lb", lesson("14", 3, " ", "00:10"), "$Lc"]

ROWS: Final = {
    "1": {"productSaleData": {**RECORD, "categories": "$2:props:categories"}},
    "2": {"productSaleData": RECORD},
    "3": {"title": "Another Course", "slug": "another", "level": "Advanced"},
    "4": ["$", "$1", "curriculum", {"children": ["$", "div", None, {"children": ["$L5", "$L6", "$L7"]}]}],
    "5": section("50", 0, "1. Setup #", [lesson("10", 1, "Welcome", "01:16"), "$La"]),
    "6": section("60", 1, "Second", SECOND_LESSONS),
    "7": section("70", 2, " ", []),
    "c": ["$", "$1", "15", {"children": [4, 5, "six"]}],
    "b": ["$", "$1", "13", {"children": ["no", "number", "here"]}],
}

FLIGHT: Final = "".join(
    [
        *(f"{row}:{json.dumps(value)}\n" for row, value in ROWS.items()),
        f"9:T{len(TEXT_ROW.encode()):x},{TEXT_ROW}",
        f"a:{json.dumps(lesson('11', 2, '2048', '1:02:05'))}\n",
    ]
)

OUTCOMES: Final = """<div data-sentry-component="LearningOutcomes"><h2>What you\u2019ll learn</h2><ul>
<li><div><svg></svg></div><p><strong>Build</strong> - a game.</p></li><li><div></div><p>Learn a thing.</p></li>
<li><div></div></li></ul></div>"""

COURSE_DESCRIPTION: Final = """## What you'll learn

* **Build** - a game.
* Learn a thing.

The **text**, with [a link](https://gamedev.tv/courses) and a script.

#### A heading

Second paragraph.

## Content

### 1\\. Setup \\#

* Welcome (01:16)
* 2048 (1:02:05)

### Second

* \\- Dashed \\*name\\*"""


def ld_script(data: object) -> str:
    """An ``application/ld+json`` script holding ``data``.

    :param data: the object to embed.
    :returns: the script element.
    """
    return f'<script type="application/ld+json">{json.dumps(data)}</script>'


def flight_script(stream: str) -> str:
    """The script pushing ``stream`` as the page's flight data.

    :param stream: the rows.
    :returns: the script element.
    """
    return f"<script>self.__next_f.push([1,{json.dumps(stream)}])</script>"


COURSE_HTML: Final = f"""
<meta name="author" content="Ann  Author"/><meta name="author" content="Bob Builder"/>
<meta name="author" content="Ann Author"/><meta name="author"/>
{ld_script({"@type": "Organization"})}
{ld_script(PRODUCT)}
{OUTCOMES}
{flight_script(FLIGHT)}
"""


def scrape(html: str, url: str = COURSE_URL) -> ScrapeResult:
    """Run the scraper over ``html`` as the page fetched from ``url``.

    :param html: the page's source.
    :param url: the page's address.
    :returns: the scraper's result.
    """
    return GameDevTv().scrape_page(Page(url=url, final_url=url, html=html, status=200))


def scrape_record(**values: object) -> ScrapeResult:
    """Run the scraper over a page with the course's record alone.

    :param values: what the record states differently.
    :returns: the scraper's result.
    """
    return scrape(flight_script(f"1:{json.dumps({**RECORD, **values})}\n"))


# region GameDevTv tests


@mark.parametrize(
    "url, expected",
    [
        param(COURSE_URL, True, id="course"),
        param("https://www.gamedev.tv/courses/made-up-course/", True, id="www, trailing slash"),
        param("https://gamedev.tv/courses/made-up-course?x=1#top", True, id="query and fragment"),
        param("https://gamedev.tv/courses/made-up-course/curriculum", False, id="curriculum, behind a login"),
        param("https://gamedev.tv/courses", False, id="courses listing"),
        param("https://gamedev.tv/courses/", False, id="courses listing, trailing slash"),
        param("https://gamedev.tv/bundles/made-up-bundle", False, id="bundle"),
        param("https://gamedev.tv/assets/made-up-pack", False, id="asset pack"),
        param("https://gamedev.tv/", False, id="home"),
        param("https://evil-gamedev.tv/courses/made-up-course", False, id="a look-alike host"),
        param("https://gamedev.tv.example.test/courses/made-up-course", False, id="host that only starts so"),
    ],
)
def test_matches_course_pages_only(url: str, expected: bool) -> None:
    """
    Test that only a course page's address is matched.

    **Test steps:**

    * ask the scraper about the address
    * verify the answer
    """
    assert GameDevTv().matches(url) is expected


def test_is_built_in_and_needs_no_browser() -> None:
    """
    Test that the scraper ships with the app and is fetched plainly.

    **Test steps:**

    * look the scraper up among the built-ins
    * verify it asks for no browser and names its site
    """
    assert GameDevTv in BUILTIN_SCRAPERS
    assert GameDevTv.needs_browser is False
    assert GameDevTv.publisher == GameDevTv.site_name == "GameDev.tv"


def test_reads_the_fields() -> None:
    """
    Test that the fields come from the course's own record, and the slug is the id.

    **Test steps:**

    * scrape a page whose record's first copy has a path in place of its categories, beside another course's record,
      with two teachers, one of them twice
    * verify every field, the launch date not read as the release date
    """
    assert scrape(COURSE_HTML).fields == {
        "title": "Made-Up Course",
        "site_id": "made-up-course",
        "authors": ["Ann Author", "Bob Builder"],
        "level": ["beginner"],
        "advertised_duration": 94397,
        "advertised_tags": ["unreal", "visual scripting"],
    }


def test_downloads_the_cover_only() -> None:
    """
    Test that the first picture of the object is the one image downloaded.

    **Test steps:**

    * scrape a page whose object lists a cover, a video's address and a sales picture
    * verify the only image is the cover, at slot 0
    """
    images = scrape(COURSE_HTML).images

    assert [(image.slot, image.url, image.referrer) for image in images] == [
        (0, "https://img.example.test/cover.jpg", None)
    ]


def test_lays_the_description_out() -> None:
    """
    Test the whole description: what is learned, the course's text, then each section with its lessons.

    **Test steps:**

    * scrape a page with an empty outcome, a text holding links, a picture and a heading, and lessons moved to rows of
      their own (one right behind a text), named by a number, with Markdown marks, without a length, a name or a number
    * verify the description exactly
    """
    assert scrape(COURSE_HTML).description == COURSE_DESCRIPTION


def test_result_passes_the_schema() -> None:
    """
    Test that the whole result is accepted by the scrape-result schema.

    **Test steps:**

    * scrape a full course page
    * pass the result through the validation every scrape goes through
    * verify nothing is rejected or changed
    """
    result = scrape(COURSE_HTML)

    assert ScrapeResult.coerce(result) == result


@mark.parametrize(
    "level, expected",
    [
        param("Intermediate", ["intermediate"], id="intermediate"),
        param(" ADVANCED ", ["advanced"], id="spaces and case"),
        param("Wizard", None, id="a name this does not know"),
        param(7, None, id="not a name"),
    ],
)
def test_level_is_one_this_knows(level: object, expected: list[str] | None) -> None:
    """
    Test that a level's name becomes the schema's level, and an unknown one is left out.

    **Test steps:**

    * scrape a page whose record states the level
    * verify the level, or none
    """
    assert scrape_record(level=level).fields.get("level") == expected


@mark.parametrize(
    "length, expected",
    [
        param("1:49:11", 6551, id="hours"),
        param("49:11", 2951, id="minutes"),
        param("0:00:00", None, id="none"),
        param("soon", None, id="unreadable"),
        param("9" * 5000 + ":00:00", None, id="a number too long to read"),
        param(None, None, id="absent"),
    ],
)
def test_duration_is_the_records(length: object, expected: int | None) -> None:
    """
    Test that the length is read in seconds, and none is left out.

    **Test steps:**

    * scrape a page whose record states, or does not, a readable length
    * verify the length
    """
    assert scrape_record(duration=length).fields.get("advertised_duration") == expected


def test_a_program_has_no_content() -> None:
    """
    Test that a page listing no curriculum is read for the rest.

    **Test steps:**

    * scrape a page with the record alone, its categories a path only
    * verify the title, no tags, no description and no image
    """
    result = scrape_record(categories="$9:props:categories")

    assert result.fields["title"] == "Made-Up Course"
    assert "advertised_tags" not in result.fields
    assert result.description is None
    assert not result.images


def test_object_stands_alone_without_a_record() -> None:
    """
    Test that a page without the course's record gives the object's title, text and cover.

    **Test steps:**

    * scrape a page with the object alone
    * verify the title, the text and the cover
    """
    result = scrape(ld_script(PRODUCT))

    assert result.fields == {"title": "Made-Up Course (object)", "site_id": "made-up-course"}
    assert result.description is not None and result.description.startswith("The **text**")
    assert len(result.images) == 1


@mark.parametrize(
    "image, expected",
    [
        param("/cover.jpg", ["https://gamedev.tv/cover.jpg"], id="relative, not in a list"),
        param(["data:image/png;base64,AA=="], [], id="not a web address"),
        param(["http://[unclosed/cover.jpg"], [], id="malformed"),
        param([], [], id="none"),
    ],
)
def test_cover_is_a_web_address(image: object, expected: list[str]) -> None:
    """
    Test that the cover is made absolute, and an unsafe or malformed one is not downloaded.

    **Test steps:**

    * scrape a page whose object states the picture
    * verify the images
    """
    images = scrape(ld_script({"@type": "Product", "image": image})).images

    assert [found.url for found in images] == expected


def test_unrelated_page_yields_nothing() -> None:
    """
    Test that a page with neither source gives an empty result.

    **Test steps:**

    * scrape a page with an unreadable script, other objects and another course's record
    * verify no field, description or image
    """
    broken = '<script type="application/ld+json">{broken</script><script type="application/ld+json"></script>'
    other = flight_script(f"1:{json.dumps({**RECORD, 'slug': 'another'})}\n")

    assert scrape(f"{broken}{ld_script([1])}{other}<h1>Something else</h1>") == ScrapeResult(
        fields={}, description=None, images=()
    )


def test_unreadable_text_costs_only_the_text(monkeypatch: MonkeyPatch) -> None:
    """
    Test that a text the converter cannot read is left out and the rest of the scrape stays.

    **Test steps:**

    * make the converter fail for a text, as nesting past the stack's depth would
    * scrape a full page
    * verify the title and the lessons are still read, and the texts are not
    """
    convert = HtmlMarkdown.convert

    def refuse(html: str) -> str:
        if "<p>" in html:
            raise RecursionError
        return convert(html)

    monkeypatch.setattr(HtmlMarkdown, "convert", refuse)

    result = scrape(COURSE_HTML)

    assert result.fields["title"] == "Made-Up Course"
    assert result.description is not None
    assert result.description.startswith("## Content")
    assert "* Welcome (01:16)" in result.description


# endregion
