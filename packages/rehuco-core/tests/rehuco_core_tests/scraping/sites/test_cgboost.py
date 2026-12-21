"""Tests for the built-in CG Boost scraper (#776)."""

from typing import Final

from pytest import MonkeyPatch, mark, param
from rehuco_core.scraping.html_markdown import HtmlMarkdown
from rehuco_core.scraping.registry import BUILTIN_SCRAPERS
from rehuco_core.scraping.results import Page, ScrapeResult
from rehuco_core.scraping.sites.cgboost import CgBoost

COURSE_URL: Final = "https://www.cgboost.com/courses/made-up-course"

HERO: Final = '<div id="Hero-Stage"><h1>Made-Up  Course<sup>New!</sup></h1><h1>Second</h1></div>'

OVERVIEW: Final = """<div id="Overview"><div>Overview</div>
<div class="w-richtext"><h2>Tired of <em>tests</em>?</h2><p>First text.</p><p>\u200d</p>
<p>See <a href="/courses/other">a course</a> and <a href="javascript:alert(1)">a script</a>.</p></div>
<div class="w-condition-invisible"><div class="loom-video-embed" data-thumbnail="https://img.example.test/no.jpg"></div>
</div><div class="w-embed"><div class="loom-video-embed" data-thumbnail="https://img.example.test/intro.jpg"></div></div>
</div>"""

CURRICULUM: Final = """<div id="Whats-Inside"><h2>Get an overview.</h2>
<div class="curriculum-part">
<div class="rich-text-curriculum-headline w-richtext"><h3>Part 1</h3><ul><li>2 Chapters</li><li></li></ul></div>
<div class="rich-text-curriculum-preview w-richtext"><h4>Chapter 1 <em>\u2013 Start \u200d</em></h4>
<div class="w-embed"><div class="loom-video-embed" data-thumbnail="https://img.example.test/one.jpg"></div></div>
<p>Text one.</p><p><em>3 videos</em></p></div>
<div class="rich-text-curriculum-expand w-richtext"><h4>Chapter 2</h4>
<div class="w-embed"><div class="loom-video-embed" data-thumbnail="https://img.example.test/two.jpg"></div></div>
<p>Text two.</p><h4>Chapter 3</h4>
<div class="w-embed"><div class="loom-video-embed" data-embed="1"></div></div><p>Text three.</p>
<h4>Chapter 4</h4><div><img src="https://img.example.test/one.jpg"></div><p>Text four.</p></div>
<a class="button-expand">Show more</a></div>
<div class="curriculum-part w-condition-invisible"><div class="w-richtext"><h4>Hidden chapter</h4></div></div>
<div class="history-updates"><h3>Course History &amp; Updates</h3><div class="w-richtext"><ul>
<li><strong>Early Access Release in January 2021</strong><em> first</em></li>
<li><strong>Official Release in July 2021</strong><em> with 4 chapters</em></li></ul></div></div></div>"""

SKIPPED: Final = """<div id="Reviews"><h2>Our students</h2><div class="w-richtext"><p>Great!</p></div>
<h3 id="Results">Student results</h3><img src="https://img.example.test/student.jpg"></div>"""

AUDIENCE: Final = """<div id="Who-Is-This-For"><h2>Right for you?</h2><div class="w-richtext"><p>Beginners.</p></div>
<a class="big-teaser">A bundle</a></div>"""

INSTRUCTORS: Final = """<div id="Instructors">
<div class="instructor"><h3>Ann Artist</h3><div>Instructor</div><p>Ann's story.</p><div class="social-media">
<a href="https://twitter.com/ann">t</a><a href="https://www.artstation.com/ann">a</a></div></div>
<div class="instructor"><h3>Bob Builder</h3><p>Bob's story.</p><div class="social-media">
<a href="https://www.artstation.com/bob">a</a></div><a class="link-external" href="https://bob.example.test/">Visit</a></div>
<div class="instructor"><h3>Cat</h3><p></p><div class="social-media"><a href="https://twitter.com/cat">t</a>
<a class="w-condition-invisible" href="https://www.artstation.com/no">a</a></div></div>
<div class="instructor"><h3></h3><p>Nobody's story.</p></div>
<div class="instructor w-condition-invisible"><h3>Hidden Person</h3></div></div>"""

SUMMARY: Final = """<div id="Summary"><h2>Made-Up Course</h2><div class="w-richtext"><p>You get:</p><ul>
<li>16 lessons (~2:26 hrs running time)</li><li>All files</li></ul></div><div>$69</div></div>"""

QUESTIONS: Final = """<div id="FAQ"><h2>Frequently asked questions.</h2>
<div class="accordion-item"><div class="accordion-headline">When does it start?</div>
<nav><div class="w-richtext"><p>Now.</p><p>Really.</p></div></nav></div>
<div class="accordion-item"><div class="accordion-headline">1. *Why* #</div>
<nav><div class="w-richtext"><p>Because.</p></div></nav></div>
<div class="accordion-item"><div class="accordion-headline">Unanswered?</div></div></div>"""

COVER: Final = '<meta property="og:image" content="https://img.example.test/cover.jpg">'

COURSE_HTML: Final = "".join(
    [COVER, HERO, OVERVIEW, CURRICULUM, SKIPPED, AUDIENCE, INSTRUCTORS, SUMMARY, QUESTIONS],
)

COURSE_DESCRIPTION: Final = """## Overview

### Tired of tests?

First text.

See [a course](https://www.cgboost.com/courses/other) and a script.

![](#image-01)

## What's inside?

### Part 1

* 2 Chapters

#### Chapter 1 \u2013 Start

Text one.

*3 videos*

![](#image-02)

#### Chapter 2

Text two.

![](#image-03)

#### Chapter 3

Text three.

#### Chapter 4

Text four.

![](#image-02)

### Course History & Updates

* **Early Access Release in January 2021** *first*
* **Official Release in July 2021** *with 4 chapters*

## Who is this for?

Beginners.

## Instructor(s)

### Ann Artist

Ann's story.

### Bob Builder

Bob's story.

### Cat

## What you'll get

You get:

* 16 lessons (~2:26 hrs running time)
* All files

## FAQ

### When does it start?

Now.

Really.

### 1\\. \\*Why\\* \\#

Because."""


def scrape(html: str, url: str = COURSE_URL) -> ScrapeResult:
    """Run the scraper over ``html`` as the page fetched from ``url``.

    :param html: the page's source.
    :param url: the page's address.
    :returns: the scraper's result.
    """
    return CgBoost().scrape_page(Page(url=url, final_url=url, html=html, status=200))


# region CgBoost tests


@mark.parametrize(
    "url, expected",
    [
        param(COURSE_URL, True, id="course"),
        param("https://cgboost.com/courses/made-up-course/", True, id="no www, trailing slash"),
        param("https://www.cgboost.com/courses/made-up-course?x=1#FAQ", True, id="query and fragment"),
        param("https://www.cgboost.com/courses", False, id="courses listing"),
        param("https://www.cgboost.com/courses/", False, id="courses listing, trailing slash"),
        param("https://www.cgboost.com/student-results-categories/made-up-course", False, id="student results"),
        param("https://academy.cgboost.com/courses/made-up-course", False, id="the academy, behind a login"),
        param("https://evil-cgboost.com/courses/made-up-course", False, id="a look-alike host"),
    ],
)
def test_matches_course_pages_only(url: str, expected: bool) -> None:
    """
    Test that only a course page's address is matched.

    **Test steps:**

    * ask the scraper about the address
    * verify the answer
    """
    assert CgBoost().matches(url) is expected


def test_is_built_in_and_needs_no_browser() -> None:
    """
    Test that the scraper ships with the app and is fetched plainly.

    **Test steps:**

    * look the scraper up among the built-ins
    * verify it asks for no browser and names its site
    """
    assert CgBoost in BUILTIN_SCRAPERS
    assert CgBoost.needs_browser is False
    assert CgBoost.publisher == CgBoost.site_name == "CG Boost"


def test_reads_the_fields() -> None:
    """
    Test that every field the page states is read, the title without its badge and no hidden instructor.

    **Test steps:**

    * scrape a page with an instructor with an ArtStation, one with a website too, and one with neither shown
    * verify every field, the release the official one rather than the earlier early access
    """
    assert scrape(COURSE_HTML).fields == {
        "title": "Made-Up Course",
        "site_id": "made-up-course",
        "authors": [
            {"name": "Ann Artist", "url": "https://www.artstation.com/ann"},
            {"name": "Bob Builder", "url": "https://bob.example.test/"},
            "Cat",
        ],
        "advertised_duration": 8760,
        "released": "2021-07",
    }


def test_lays_the_description_out() -> None:
    """
    Test the whole description: every section in page order, each picture after its text.

    **Test steps:**

    * scrape a page with hidden blocks, reviews and student results, chapters behind *Show more*, a preview without a
      poster, a picture met twice, a script link, stray joiners, and questions with Markdown marks or no answer
    * verify the description exactly
    """
    assert scrape(COURSE_HTML).description == COURSE_DESCRIPTION


def test_downloads_the_cover_then_the_posters() -> None:
    """
    Test that the cover is slot 0 and each shown poster follows in page order, once.

    **Test steps:**

    * scrape a page with a hidden preview, a student's picture and a picture met twice
    * verify the images
    """
    assert [(image.slot, image.url, image.referrer) for image in scrape(COURSE_HTML).images] == [
        (0, "https://img.example.test/cover.jpg", None),
        (1, "https://img.example.test/intro.jpg", None),
        (2, "https://img.example.test/one.jpg", None),
        (3, "https://img.example.test/two.jpg", None),
    ]


def test_result_passes_the_schema() -> None:
    """
    Test that the whole result is accepted by the scrape-result schema.

    **Test steps:**

    * scrape a full page
    * verify coercing the result's own mapping gives it back
    """
    result = scrape(COURSE_HTML)

    assert ScrapeResult.coerce(result.to_json()) == result


@mark.parametrize(
    "text, expected",
    [
        param("22+ hrs running time", 79200, id="whole hours and more"),
        param("21.5+ hrs running time", 77400, id="decimals"),
        param("36+ hours of content", 129600, id="hours of content"),
        param("~50 minutes running time", 3000, id="minutes"),
        param("10 languages, 24 hrs support", None, id="another number of hours"),
        param("0 hrs running time", None, id="nothing"),
        param("123456 hrs running time", None, id="no course's length"),
    ],
)
def test_reads_the_length(text: str, expected: int | None) -> None:
    """
    Test the ways the enroll box words a course's length.

    **Test steps:**

    * scrape a page whose enroll box states the length so
    * verify it in seconds, or its absence
    """
    html = f'{HERO}<div id="Summary"><div class="w-richtext"><ul><li>{text}</li></ul></div></div>'

    assert scrape(html).fields.get("advertised_duration") == expected


@mark.parametrize(
    "text, expected",
    [
        param(
            "Beta Test in May 2020, Part 1 released in June 2021, Part 2 released in July 2022", "2021-06", id="part"
        ),
        param("Early Access Release in December 2024, Final Release in August 2025", "2024-12", id="early access"),
        param("Beta Test in May 2020", None, id="no release"),
    ],
)
def test_reads_the_release_without_an_official_one(text: str, expected: str | None) -> None:
    """
    Test that a course with no *Official Release* takes the first release its history dates.

    **Test steps:**

    * scrape a page with such a history
    * verify the month, or its absence
    """
    history = f'<div class="history-updates"><div class="w-richtext"><p>{text}</p></div></div>'

    assert scrape(HERO + history).fields.get("released") == expected


def test_a_page_with_a_title_alone_gives_it() -> None:
    """
    Test that a section the page lacks is left out, with no heading of its own.

    **Test steps:**

    * scrape a page with only the title, and a cover with a malformed address
    * verify the title and the slug are all there is
    """
    result = scrape(f'<meta property="og:image" content="http://[bad">{HERO}')

    assert result == ScrapeResult(
        fields={"title": "Made-Up Course", "site_id": "made-up-course"}, description=None, images=()
    )


def test_a_page_that_is_no_course_gives_nothing() -> None:
    """
    Test that a page without a course's title, such as the site's error page, gives an empty result.

    **Test steps:**

    * scrape such a page, with a share picture
    * verify nothing is read, the picture included
    """
    assert scrape(f"{COVER}<h1>Page not found</h1>") == ScrapeResult(fields={}, description=None, images=())


def test_pictures_past_the_last_slot_are_left_out() -> None:
    """
    Test that no picture gets a slot past the two digits a screenshot's name allows.

    **Test steps:**

    * scrape a page whose overview shows more pictures than there are slots
    * verify the last slot is 99 and the description names no other
    """
    pictures = "".join(f'<p><img src="https://img.example.test/{number}.jpg"></p>' for number in range(105))

    result = scrape(f'{HERO}<div id="Overview"><div class="w-richtext">{pictures}</div></div>')

    assert [image.slot for image in result.images] == list(range(100))
    assert "#image-99" in (result.description or "")
    assert "#image-100" not in (result.description or "")


def test_a_text_the_converter_cannot_read_costs_only_itself(monkeypatch: MonkeyPatch) -> None:
    """
    Test that a text the converter fails on is left out, its picture and the rest kept.

    **Test steps:**

    * make the converter fail on the overview's text alone
    * scrape a full page
    * verify the overview is its picture alone and the next section follows
    """
    convert = HtmlMarkdown.convert

    def failing(html: str) -> str:
        if "First text" in html:
            raise RecursionError
        return convert(html)

    monkeypatch.setattr(HtmlMarkdown, "convert", staticmethod(failing))

    description = scrape(COURSE_HTML).description or ""

    assert description.startswith("## Overview\n\n![](#image-01)\n\n## What's inside?\n\n### Part 1")


# endregion
