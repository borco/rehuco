"""Tests for the built-in Domestika scraper (#749)."""

import json
from typing import Final

from pytest import mark, param
from rehuco_agent.scraping.registry import BUILTIN_SCRAPERS
from rehuco_agent.scraping.results import Page, ScrapeResult
from rehuco_agent.scraping.sites.domestika import Domestika

COURSE_URL: Final = "https://www.domestika.org/en/courses/123-made-up-course"

COURSE_LD_JSON: Final = {
    "@type": "Course",
    "name": "Made-Up Course",
    "description": "A made-up one-line summary.",
    "image": "https://img.example.test/covers/123.jpg?1",
    "hasCourseInstance": {
        "@type": "CourseInstance",
        "instructor": [{"@type": "Person", "name": "Ann  Author"}, {"@type": "Person"}],
        "courseWorkload": "PT2H32M5S",
    },
}

FAQ_LD_JSON: Final = {
    "@type": "FAQPage",
    "mainEntity": [
        {"@type": "Question", "name": "First question?", "acceptedAnswer": {"text": "First answer."}},
        {"@type": "Question", "name": "Second question?", "acceptedAnswer": {"text": "Second answer."}},
    ],
}


def ld_script(data: object) -> str:
    """An ``application/ld+json`` script holding ``data``.

    :param data: the object to embed.
    :returns: the script element.
    """
    return f'<script type="application/ld+json">{json.dumps(data)}</script>'


PROFILE_ICON: Final = '<ul><li><a href="/en/teachers/annauthor"><svg><title>Domestika</title></svg></a></li></ul>'
"""The teacher's profile linked a second time, under an icon whose title is the link's only text."""

COURSE_HTML: Final = f"""
{ld_script({"@type": "Organization", "name": "Domestika"})}
{ld_script(COURSE_LD_JSON)}
{ld_script(FAQ_LD_JSON)}
<header><ul><li><a href="/en/courses/category/1-menu">Menu category</a></li></ul></header>
<h1>Made-Up Course</h1>
<h2>A course by <a href="/en/teachers/annauthor">Ann Author</a></h2>
<div><p>Level:</p><span><span class="text-intermediate">Intermediate</span></span></div>
<div class="column">
  <h2>A made-up one-line summary.</h2>
  <section><div><div class="markdown"><p>The introduction.</p></div></div><button>Read more</button></section>
  <section>
    <h2>What will you learn in this online course?</h2>
    <p>3 lessons<!-- --> &amp; 2 downloads</p>
    <ul><li><a href="/en/courses/123/units/1/lessons/2"><img src="thumb.jpg"><h4>Preview lesson</h4></a></li></ul>
    <p><a href="#contents">View all lessons</a></p>
    <div>
      <h2>What's included in this course?</h2>
      <div class="markdown">
        <p>Included, see <a href="/en/courses/9-other">the other course</a>.</p>
        <p><a href="/big.jpg"><img src="big.jpg"></a></p>
      </div>
    </div>
  </section>
  <section>
    <h6>Recommended software</h6>
    <ul><li><a href="/en/courses/software/2-photoshop">Adobe Photoshop</a></li></ul>
  </section>
  <section>
    <h3>What is this course's project?</h3>
    <div class="markdown"><p>The project.</p></div>
    <div><picture><img src="project.jpg"></picture></div>
  </section>
  <template></template>
  <section><h3>Projects by course students</h3><ul><li>A student's project</li></ul></section>
  <section id="reviews"><h2>Reviews</h2><div class="markdown"><p>A review.</p></div></section>
  <section id="course-teacher">
    <div><div><h2><a href="/en/teachers/annauthor">Ann Author</a></h2><p>Illustrator</p></div>{PROFILE_ICON}</div>
    <div>Her first paragraph.<br><br>Her second.</div>
  </section>
  <section id="contents">
    <h2>Content</h2>
    <ul>
      <li>
        <div><span>U1</span><p>Introduction</p></div>
        <ul><li><svg></svg><span>About me</span></li><li><span>Influences</span></li><li><span> </span></li></ul>
      </li>
      <li>
        <div><span>FP</span><p>Final project</p></div>
        <ul><li><span>Make it</span></li></ul>
      </li>
    </ul>
  </section>
  <section><h2>What to expect from a Domestika course</h2><ul><li><h3>Learn at your own pace</h3></li></ul></section>
  <section>
    <h2>FAQs</h2>
    <div><div><h3>How does buying a course work?</h3><div><p>A sales pitch.</p></div></div></div>
    <p><button>Information about the course</button></p>
  </section>
</div>
<section>
  <div><h6>Category</h6><ul><li><a href="/en/courses/category/11-illustration">Illustration</a></li></ul></div>
  <div><h6>Areas</h6><ul>
    <li><a href="/en/courses/area/1-drawing">Digital  Drawing</a></li>
    <li><a href="/en/courses/area/2-illustration">illustration</a></li>
    <li><a href="/en/courses/area/4-icon"><svg></svg></a></li>
  </ul></div>
</section>
<div class="card"><span><span>Level:</span></span><span class="text-advanced">Advanced</span></div>
<footer>
  <ul><li><a href="/en/courses/area/3-footer">Footer area</a></li></ul>
  <a href="/en/teachers/footer">Ann Author</a>
</footer>
"""

COURSE_DESCRIPTION: Final = """*A made-up one-line summary.*

The introduction.

## What will you learn in this online course?

3 lessons & 2 downloads

## What's included in this course?

Included, see [the other course](https://www.domestika.org/en/courses/9-other).

## What is this course's project?

The project.

## Ann Author

Her first paragraph.

Her second.

## Content

### U1: Introduction

* About me
* Influences

### FP: Final project

* Make it

## FAQ

### First question?

First answer.

### Second question?

Second answer."""


def scrape(html: str, url: str = COURSE_URL) -> ScrapeResult:
    """Run the scraper over ``html`` as the page fetched from ``url``.

    :param html: the page's source.
    :param url: the page's address.
    :returns: the scraper's result.
    """
    return Domestika().scrape_page(Page(url=url, final_url=url, html=html, status=200))


# region Domestika tests


@mark.parametrize(
    "url, expected",
    [
        param(COURSE_URL, True, id="course"),
        param("https://www.domestika.org/es/courses/123-curso-inventado", True, id="another language"),
        param("https://domestika.org/pt-br/courses/123-curso/?utm=x", True, id="no www, regional language"),
        param("https://www.domestika.org/courses/123-made-up-course", True, id="no language, redirected"),
        param("https://www.domestika.org/courses/area/102-digital-illustration", False, id="no language, listing"),
        param("https://www.domestika.org/en/courses", False, id="listing"),
        param("https://www.domestika.org/en/courses/area/102-digital-illustration", False, id="area listing"),
        param("https://www.domestika.org/en/courses/123-made-up-course/projects", False, id="sub-page"),
        param("https://www.udemy.com/en/courses/123-made-up-course", False, id="another site"),
    ],
)
def test_matches_course_pages_only(url: str, expected: bool) -> None:
    """
    Test that only a course page's address is matched.

    **Test steps:**

    * ask the scraper about the address
    * verify the answer
    """
    assert Domestika().matches(url) is expected


def test_is_built_in_and_needs_the_browser() -> None:
    """
    Test that the scraper ships with the app and is fetched through the persona browser.

    **Test steps:**

    * look the scraper up among the built-ins
    * verify it asks for a browser and names its site
    """
    assert Domestika in BUILTIN_SCRAPERS
    assert Domestika.needs_browser is True
    assert Domestika.publisher == Domestika.site_name == "Domestika"


def test_reads_the_fields() -> None:
    """
    Test that the fields come from the course object, the level badge and the course's own chips.

    **Test steps:**

    * scrape a page with a course object, a level badge, chips, another course's card and site furniture
    * verify every field, with neither the other card's level, the furniture's links nor the teacher's profile icon
      as a second author
    """
    assert scrape(COURSE_HTML).fields == {
        "title": "Made-Up Course",
        "site_id": "123",
        "authors": [{"name": "Ann Author", "url": "https://www.domestika.org/en/teachers/annauthor"}],
        "level": ["intermediate"],
        "advertised_duration": 9125,
        "advertised_tags": ["adobe photoshop", "illustration", "digital drawing"],
    }


def test_downloads_the_cover_only() -> None:
    """
    Test that the course object's image is the one image downloaded.

    **Test steps:**

    * scrape a page with pictures in its text and its lesson list
    * verify the only image is the cover, at slot 0
    """
    images = scrape(COURSE_HTML).images

    assert [(image.slot, image.url) for image in images] == [(0, "https://img.example.test/covers/123.jpg?1")]


def test_lays_the_description_out_in_page_order() -> None:
    """
    Test the whole description: what is kept, in which order and shape, and what is left out.

    **Test steps:**

    * scrape a page with every section of a course page
    * verify the description exactly: no lesson previews, students' projects, reviews, *What to expect*, pictures,
      selling question or rules between the questions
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


def test_unrelated_page_yields_nothing() -> None:
    """
    Test that a page with no course object gives an empty result.

    **Test steps:**

    * scrape a page with an unreadable script and another object
    * verify no field, description or image
    """
    broken = '<script type="application/ld+json">{broken</script>'
    html = f"{broken}{ld_script([1])}{ld_script({'name': 'no type'})}<h1>Something else</h1>"

    assert scrape(html) == ScrapeResult(fields={}, description=None, images=())


def test_bare_course_object() -> None:
    """
    Test that what a page does not state is left out, not guessed.

    **Test steps:**

    * scrape a page holding a course object with only an author, redirected to an address without an id
    * verify the author's plain name is the only field, with no description or image
    """
    html = ld_script({"@graph": [{"@type": "Course", "author": {"name": "Ann Author"}}]})

    result = scrape(html, "https://www.domestika.org/en")

    assert result == ScrapeResult(fields={"authors": ["Ann Author"]}, description=None, images=())


@mark.parametrize("workload", [param("PT", id="empty"), param("2 hours", id="not ISO 8601")])
def test_unreadable_duration_is_left_out(workload: str) -> None:
    """
    Test that a workload that states no length gives no duration.

    **Test steps:**

    * scrape a course whose workload cannot be read
    * verify no duration field
    """
    html = ld_script({"@type": "Course", "hasCourseInstance": {"courseWorkload": workload}})

    assert "advertised_duration" not in scrape(html).fields


def test_specialization_layout() -> None:
    """
    Test the layout a specialization shares only in part: its teachers are a carousel and it has no content list.

    **Test steps:**

    * scrape a page with a module block, a titled block and a teacher carousel
    * verify only the summary and the titled block make the description
    """
    html = f"""
    {ld_script({"@type": "Course", "description": "Summary."})}
    <div>
      <section><h2>What will you learn?</h2><div><h3>Module 1</h3></div></section>
      <section><h3>Requirements</h3><div class="markdown"><p>Paper.</p></div></section>
      <section id="course-teacher"><h2>Your teachers</h2><div>Ann Author</div></section>
      <section id="contents"><ul><li><div></div></li></ul></section>
    </div>
    """

    assert scrape(html).description == "*Summary.*\n\n## Requirements\n\nPaper."


def test_specialization_reads_every_teacher() -> None:
    """
    Test that the teachers the course object leaves out are read from the cards of the teacher section.

    **Test steps:**

    * scrape a page whose course object names one teacher and whose teacher section has a text-less card for each of two
    * verify both teachers, the first once, each with their profile link
    """
    course = {"@type": "Course", "hasCourseInstance": {"instructor": [{"name": "Ann  Author"}]}}
    cards = "".join(
        f'<div><a aria-label="{name}" href="/en/teachers/{slug}"></a><p>{name}</p></div>'
        for name, slug in (("Ann  Author", "annauthor"), ("Bob  Builder", "bobbuilder"))
    )
    html = f'{ld_script(course)}<div><section id="course-teacher"><h2>Your teachers</h2>{cards}</section></div>'

    assert scrape(html).fields["authors"] == [
        {"name": "Ann Author", "url": "https://www.domestika.org/en/teachers/annauthor"},
        {"name": "Bob Builder", "url": "https://www.domestika.org/en/teachers/bobbuilder"},
    ]


def test_skips_empty_blocks_and_broken_questions() -> None:
    """
    Test that a heading is never written over nothing.

    **Test steps:**

    * scrape a page with an empty titled block, an empty biography, a unit with no lessons and broken questions
    * verify only the unit and the whole question are written
    """
    faq = {
        "@type": "FAQPage",
        "mainEntity": [
            "not a question",
            {"name": "No answer?"},
            {"name": "Answered?", "acceptedAnswer": {"text": "<p>Yes.</p>"}},
        ],
    }
    html = f"""
    {ld_script({"@type": "Course"})}{ld_script(faq)}
    <div>
      <section><h3>Requirements</h3><div class="markdown"><p></p></div></section>
      <section id="course-teacher"><div><h2>Ann Author</h2></div><div></div></section>
      <section id="contents"><ul><li><div><span>U1</span><p>Empty unit</p></div></li></ul></section>
    </div>
    """

    assert scrape(html).description == "## Content\n\n### U1: Empty unit\n\n## FAQ\n\n### Answered?\n\nYes."


# endregion
