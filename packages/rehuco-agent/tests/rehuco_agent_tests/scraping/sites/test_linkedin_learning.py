"""Tests for the built-in LinkedIn Learning scraper (#752)."""

import json
from typing import Final

from pytest import mark, param
from rehuco_agent.scraping.registry import BUILTIN_SCRAPERS
from rehuco_agent.scraping.results import Page, ScrapeResult
from rehuco_agent.scraping.sites.linkedin_learning import LinkedInLearning

COURSE_URL: Final = "https://www.linkedin.com/learning/made-up-course-123456"

NO_ID_URL: Final = "https://www.linkedin.com/learning/made-up-course"

COURSE_LD_JSON: Final = {
    "@type": "Course",
    "name": "Made-Up  Course",
    "description": "A made-up one-line summary.",
    "image": "https://img.example.test/covers/123.jpg?v=1",
    "datePublished": "2023-01-25",
    "timeRequired": "PT4H23M9S",
    "educationalLevel": "Beginner",
    "about": [{"@type": "Thing", "name": "Made-Up Topic"}, {"name": "Other Topic"}, {"name": "made-up topic"}, {}],
    "hasCourseInstance": {
        "@type": "CourseInstance",
        "instructor": [
            {"@type": "Person", "name": "Ann  Author", "url": "https://www.linkedin.com/in/annauthor"},
            {"@type": "Person", "name": "Bob Builder", "url": "javascript:alert(1)"},
            {"@type": "Person", "name": "Ann Author"},
            {"@type": "Person"},
        ],
    },
}

COURSE_BODY: Final = """
<h2>
  <div><span class="top-card__headline-row-item">With Ann Author</span>
    <span class="top-card__headline-row-item">Liked by 12 users</span></div>
  <div><span class="top-card__headline-row-item">Duration: 4h 23m</span>
    <span class="top-card__headline-row-item">Skill level: Beginner +  Intermediate</span>
    <span class="top-card__headline-row-item">Released: 1/25/2023</span></div>
</h2>
<section class="course-details">
  <h2>Course details</h2>
  <section class="show-more-less-html course-details__description">
    <div class="show-more-less-html__markup">
      <p>The text, with <a href="/learning/paths/p">a path</a> and <a href="javascript:alert(1)">a script</a>.</p>
      <p><img src="picture.jpg">Second paragraph.</p>
    </div>
    <button>Show more</button>
  </section>
</section>
<section class="table-of-contents">
  <h2>Contents</h2>
  <ul>
    <li class="toc-section">
      <div><button>Introduction</button><button>Introduction</button>
      <ul>
        <li class="toc-item"><a><div><div class="table-of-contents__item-title">About  me</div>
          <div class="table-of-contents__item-duration">50s</div></div></a></li>
        <li class="toc-item"><a><div><div class="table-of-contents__item-title">No length</div></div></a></li>
        <li class="toc-item"><a><div><div class="table-of-contents__item-title"> </div></div></a></li>
      </ul></div>
    </li>
    <li class="toc-section">
      <div><button>1. Getting <b>started</b></button>
      <ul>
        <li class="toc-item"><a><div><div class="table-of-contents__item-title">2. Installing &lt;it&gt;</div>
          <div class="table-of-contents__item-duration">6m 53s</div></div></a></li>
        <li class="toc-item"><a><div><div class="table-of-contents__item-title">- Dashed</div></div></a></li>
      </ul></div>
    </li>
    <li class="toc-section"><div><button>Empty section</button><ul></ul></div></li>
  </ul>
</section>
"""

COURSE_DESCRIPTION: Final = """The text, with [a path](https://www.linkedin.com/learning/paths/p) and a script.

Second paragraph.

## Content

### Introduction

* About me (50s)
* No length

### 1\\. Getting started

* 2\\. Installing <it> (6m 53s)
* \\- Dashed"""


def ld_script(data: object) -> str:
    """An ``application/ld+json`` script holding ``data``.

    :param data: the object to embed.
    :returns: the script element.
    """
    return f'<script type="application/ld+json">{json.dumps(data)}</script>'


COURSE_HTML: Final = f"""
{ld_script({"@type": "BreadcrumbList"})}
{ld_script(COURSE_LD_JSON)}
{COURSE_BODY}
"""


def scrape(html: str, url: str = COURSE_URL) -> ScrapeResult:
    """Run the scraper over ``html`` as the page fetched from ``url``.

    :param html: the page's source.
    :param url: the page's address.
    :returns: the scraper's result.
    """
    return LinkedInLearning().scrape_page(Page(url=url, final_url=url, html=html, status=200))


# region LinkedInLearning tests


@mark.parametrize(
    "url, expected",
    [
        param(COURSE_URL, True, id="course"),
        param("https://www.linkedin.com/learning/made-up-course", True, id="older address, no id"),
        param("https://linkedin.com/learning/made-up-course-123456/", True, id="no www, trailing slash"),
        param("https://www.linkedin.com/learning/made-up-course-123456?trk=x", True, id="query"),
        param("https://de.linkedin.com/learning/made-up-course", True, id="a country's host"),
        param("https://evil-linkedin.com/learning/made-up-course", False, id="a look-alike host"),
        param("https://www.linkedin.com.example.test/learning/made-up-course", False, id="a host that only starts so"),
        param("https://www.linkedin.com/learning/made-up-course-123456/a-video", False, id="a video"),
        param("https://www.linkedin.com/learning/topics/blender", False, id="topic"),
        param("https://www.linkedin.com/learning/topics", False, id="topics listing"),
        param("https://www.linkedin.com/learning/browse", False, id="browse"),
        param("https://www.linkedin.com/learning/", False, id="learning home"),
        param("https://www.linkedin.com/in/someone", False, id="profile"),
        param("https://www.example.test/learning/made-up-course-123456", False, id="another site"),
    ],
)
def test_matches_course_pages_only(url: str, expected: bool) -> None:
    """
    Test that only a course page's address is matched.

    **Test steps:**

    * ask the scraper about the address
    * verify the answer
    """
    assert LinkedInLearning().matches(url) is expected


def test_is_built_in_and_needs_no_browser() -> None:
    """
    Test that the scraper ships with the app and is fetched plainly.

    **Test steps:**

    * look the scraper up among the built-ins
    * verify it asks for no browser and names its site
    """
    assert LinkedInLearning in BUILTIN_SCRAPERS
    assert LinkedInLearning.needs_browser is False
    assert LinkedInLearning.publisher == LinkedInLearning.site_name == "LinkedIn Learning"


def test_reads_the_fields() -> None:
    """
    Test that the fields come from the course object, the address and the headline's level.

    **Test steps:**

    * scrape a page whose object has instructors with and without a usable profile address, repeated and empty
      ones, repeated topics and one level, and whose headline shows two levels
    * verify every field: the id from the address, a profile kept only when it is a web address, each instructor and
      topic once, both of the headline's levels
    """
    assert scrape(COURSE_HTML).fields == {
        "title": "Made-Up Course",
        "site_id": "123456",
        "authors": [{"name": "Ann Author", "url": "https://www.linkedin.com/in/annauthor"}, "Bob Builder"],
        "released": "2023-01-25",
        "level": ["beginner", "intermediate"],
        "advertised_duration": 15789,
        "advertised_tags": ["made-up topic", "other topic"],
    }


def test_downloads_the_cover_only() -> None:
    """
    Test that the object's image is the one image downloaded.

    **Test steps:**

    * scrape a page with a picture in its text
    * verify the only image is the cover, at slot 0
    """
    images = scrape(COURSE_HTML).images

    assert [(image.slot, image.url, image.referrer) for image in images] == [
        (0, "https://img.example.test/covers/123.jpg?v=1", None)
    ]


def test_lays_the_description_out() -> None:
    """
    Test the whole description: the course's text, then the contents.

    **Test steps:**

    * scrape a page with a text holding links and a picture, and a table of contents with a numbered section, a
      video without a length, an unnamed video and an empty section
    * verify the description exactly: only web links kept, no picture or button, the section and video marks
      escaped, no empty section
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


def test_course_without_an_id_has_no_site_id() -> None:
    """
    Test that an older address with no id is left without a ``site_id``, not given its slug.

    **Test steps:**

    * scrape a page fetched from an address with no id
    * verify the other fields are read and there is no ``site_id``
    """
    result = scrape(COURSE_HTML, NO_ID_URL)

    assert "site_id" not in result.fields
    assert result.fields["title"] == "Made-Up Course"


def test_redirect_gives_the_final_address_id() -> None:
    """
    Test that the id is the one of the address the fetch landed on.

    **Test steps:**

    * scrape a page asked for at an address with no id and landed at one with an id
    * verify the ``site_id`` is the landing address's
    """
    page = Page(
        url="https://www.linkedin.com/learning/made-up-course", final_url=COURSE_URL, html=COURSE_HTML, status=200
    )

    assert LinkedInLearning().scrape_page(page).fields["site_id"] == "123456"


def test_unrelated_page_yields_nothing() -> None:
    """
    Test that a page with no course object gives an empty result.

    **Test steps:**

    * scrape a page with an unreadable script, other objects and a graph without a course
    * verify no field, description or image
    """
    broken = '<script type="application/ld+json">{broken</script>'
    graph = ld_script({"@graph": [{"@type": "Organization"}]})
    html = f"{broken}{ld_script([1])}{ld_script({'@graph': 1})}{graph}<h1>Something else</h1>"

    assert scrape(html) == ScrapeResult(fields={}, description=None, images=())


def test_course_object_in_a_graph() -> None:
    """
    Test that a course object inside a ``@graph`` is found.

    **Test steps:**

    * scrape a page whose course is in a graph, with only an author, a relative cover and an unsafe cover
    * verify the author's plain name and the resolved cover
    """
    course = {"@type": "Course", "author": [{"name": "Ann Author"}], "image": "/cover.jpg"}

    result = scrape(ld_script({"@graph": [course]}), NO_ID_URL)

    assert result.fields == {"authors": ["Ann Author"]}
    assert [image.url for image in result.images] == ["https://www.linkedin.com/cover.jpg"]
    assert not scrape(ld_script({"@type": "Course", "image": "data:image/png;base64,AA=="})).images
    assert not scrape(ld_script({"@type": "Course", "image": "http://[unclosed/cover.jpg"})).images


@mark.parametrize("workload", [param("PT", id="empty"), param("4 hours", id="not ISO 8601"), param(7, id="a number")])
def test_unreadable_duration_is_left_out(workload: object) -> None:
    """
    Test that a length that states nothing gives no duration.

    **Test steps:**

    * scrape a course whose length cannot be read
    * verify no duration field
    """
    html = ld_script({"@type": "Course", "timeRequired": workload})

    assert "advertised_duration" not in scrape(html).fields


def test_slug_ending_in_a_year_has_no_site_id() -> None:
    """
    Test that a year closing an older address is the slug's own, not the course's id.

    **Test steps:**

    * scrape a page fetched from an address with no id whose slug ends in a year
    * verify there is no ``site_id``
    """
    result = scrape(COURSE_HTML, "https://www.linkedin.com/learning/learning-made-up-2019")

    assert LinkedInLearning().matches("https://www.linkedin.com/learning/learning-made-up-2019")
    assert "site_id" not in result.fields


@mark.parametrize(
    "shown, expected",
    [
        param("Skill level: General", ["any"], id="general"),
        param("Skill level: Advanced", ["advanced"], id="one"),
        param(
            "Niveau: Intermediate + Advanced + intermediate", ["intermediate", "advanced"], id="other label, a repeat"
        ),
        param("Skill level: Beginner + Expert", ["beginner"], id="an unknown name, the object's instead"),
        param("Released: 1/25/2023", ["beginner"], id="no level item, the object's instead"),
    ],
)
def test_level_is_the_headlines(shown: str, expected: list[str]) -> None:
    """
    Test that the level is the one the headline shows, whatever its label, and the object's only without one.

    **Test steps:**

    * scrape a course whose object says *Beginner* under a headline showing ``shown``
    * verify the level
    """
    item = '<span class="top-card__headline-row-item">{}</span>'
    html = (
        ld_script({"@type": "Course", "educationalLevel": "Beginner"})
        + item.format("Duration: 1h")
        + item.format(shown)
    )

    assert scrape(html, NO_ID_URL).fields == {"level": expected}


@mark.parametrize("level", [param("Appropriate for all", id="unknown"), param(None, id="none"), param(3, id="number")])
def test_unknown_level_is_left_out(level: object) -> None:
    """
    Test that a level the schema has no word for is not guessed.

    **Test steps:**

    * scrape a course with a level the scraper does not know
    * verify no level field
    """
    assert "level" not in scrape(ld_script({"@type": "Course", "educationalLevel": level})).fields


def test_description_falls_back_to_the_summary() -> None:
    """
    Test that a page without the text block is described by the object's summary, with no empty contents.

    **Test steps:**

    * scrape a course object with a summary and a table of contents listing nothing
    * verify the summary alone is the description
    """
    html = (
        ld_script(COURSE_LD_JSON)
        + '<section class="table-of-contents"><ul><li class="toc-section"></li></ul></section>'
    )

    assert scrape(html).description == "A made-up one-line summary."


def test_unreadable_text_costs_only_the_text() -> None:
    """
    Test that a text the converter cannot read does not fail the scrape.

    **Test steps:**

    * scrape a page whose text nests deeper than the parser reads, beside a table of contents
    * verify the fields and the contents are kept
    """
    nested = "<div>" * 5000 + "deep" + "</div>" * 5000
    markup = f'<div class="show-more-less-html__markup">{nested}</div>'
    text = f'<section class="course-details__description">{markup}</section>'
    contents = COURSE_BODY[COURSE_BODY.index('<section class="table-of-contents">') :]
    html = ld_script({"@type": "Course", "name": "T"}) + text + contents

    result = scrape(html, NO_ID_URL)

    assert result.fields == {"title": "T"}
    assert (result.description or "").startswith("## Content\n\n### Introduction")


def test_heading_ending_in_hashes_is_escaped() -> None:
    """
    Test that a section named with closing hashes keeps them.

    **Test steps:**

    * scrape a table of contents whose section ends with ``#``
    * verify the heading's last hash is escaped
    """
    html = ld_script({"@type": "Course"}) + (
        '<section class="table-of-contents"><ul><li class="toc-section"><button>Sharp C #</button>'
        '<ul><li class="toc-item"><div class="table-of-contents__item-title">A video</div></li></ul>'
        "</li></ul></section>"
    )

    assert scrape(html).description == "## Content\n\n### Sharp C \\#\n\n* A video"


# endregion
