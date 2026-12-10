"""Tests for the built-in Learn Squared scraper (#755)."""

import json
from typing import Final

from pytest import MonkeyPatch, mark, param
from rehuco_agent.scraping.html_markdown import HtmlMarkdown
from rehuco_agent.scraping.registry import BUILTIN_SCRAPERS
from rehuco_agent.scraping.results import Page, ScrapeResult
from rehuco_agent.scraping.sites.learn_squared import LearnSquared

COURSE_URL: Final = "https://www.learnsquared.com/courses/made-up-course"

COURSE_LD_JSON: Final = {
    "@type": ["Product", "Course"],
    "name": "Made-Up  Course",
    "description": "A made-up one-line summary.",
    "image": "https://img.example.test/covers/123.jpg?v=1",
    "url": "/courses/made-up-course",
    "timeRequired": "PT39H21M",
    "educationalLevel": {"@type": "DefinedTerm", "name": "Intermediate"},
    "author": {"@type": "Person", "name": "Ann  Author", "url": "/u/annauthor"},
    "teaches": [{"name": "Concept Art"}, {"name": "3D Art"}, {"name": "concept art"}, {}],
    "keywords": [{"name": "Blender"}, {"name": "3D art"}],
}

COURSE_STATE: Final = {
    "ROOT_QUERY": {"__typename": "Query", 'courseBySlug({"slug":"made-up-course"})': [{"__ref": "Course:1"}]},
    "Course:1": {
        "__typename": "Course",
        "title": "Made-Up Course",
        "duration": 141689,
        "instructorName": "Ann Author",
        "instructorUrl": "https://ann.example.test/",
        "description": {"__ref": "Description:1"},
        "skillLevel": {"__ref": "Skill:1"},
        "disciplines": [{"__ref": "Taxonomy:1"}],
        "softwares": [{"__ref": "Taxonomy:2"}, {"__ref": "Taxonomy:1"}],
        "lessons": [{"__ref": "Lesson:1"}, {"__ref": "Lesson:2"}, {"__ref": "Lesson:3"}],
    },
    "Description:1": {
        "content": (
            '<p>The text, with <a href="/courses/all">a link</a> and <a href="javascript:alert(1)">a script</a>.</p>'
            '<h2>A heading</h2><p><img src="p.jpg">Second&nbsp;paragraph.</p>'
        )
    },
    "Skill:1": {"name": "Beginner"},
    "Taxonomy:1": {"name": "Made-Up Thing"},
    "Taxonomy:2": {"name": "Other Thing"},
    "Lesson:1": {
        "title": "1.  Made-Up Lesson",
        "body": {"__ref": "Description:2"},
        "guidance": [{"__ref": "Chapter:1"}, {"__ref": "Chapter:2"}, {"__ref": "Chapter:3"}, {"__ref": "Chapter:9"}],
        "bonus": [{"__ref": "Chapter:4"}],
    },
    "Lesson:2": {"title": "Empty lesson", "body": None, "guidance": [], "bonus": []},
    "Lesson:3": {"title": " ", "body": None, "guidance": [], "bonus": []},
    "Description:2": {"content": "<p>Lesson text.</p><h2>Lesson heading</h2>"},
    "Chapter:1": {
        "title": "Introduction",
        "topics": [{"__ref": "Topic:1"}, {"__ref": "Topic:2"}, {"__ref": "Topic:3"}, {"__ref": "Topic:4"}],
    },
    "Chapter:2": {"title": " ", "topics": [{"__ref": "Topic:5"}]},
    "Chapter:3": {"title": "Empty chapter", "topics": []},
    "Chapter:4": {"title": "- Extra", "topics": [{"__ref": "Topic:6"}]},
    "Topic:1": {"title": "About  me", "video": {"__ref": "Video:1"}},
    "Topic:2": {"title": "No length", "video": None},
    "Topic:3": {"title": " ", "video": {"__ref": "Video:1"}},
    "Topic:4": {"title": "2. Installing <it>", "video": {"__ref": "Video:3"}},
    "Topic:5": {"title": "Loose", "video": {"__ref": "Video:2"}},
    "Topic:6": {"title": "- Dashed", "video": {"__ref": "Video:1"}},
    "Video:1": {"duration": 52},
    "Video:2": {"duration": 3725},
    "Video:3": {"duration": 0},
}

COURSE_DESCRIPTION: Final = """The text, with [a link](https://www.learnsquared.com/courses/all) and a script.

#### A heading

Second paragraph.

## Content

### 1\\. Made-Up Lesson

Lesson text.

##### Lesson heading

* Introduction
  * About me (00:52)
  * No length
  * 2\\. Installing <it>
* Loose (1:02:05)

#### Bonus

* \\- Extra
  * \\- Dashed (00:52)

### Empty lesson"""


def ld_script(data: object) -> str:
    """An ``application/ld+json`` script holding ``data``.

    :param data: the object to embed.
    :returns: the script element.
    """
    return f'<script type="application/ld+json">{json.dumps(data)}</script>'


def next_data(records: object) -> str:
    """The ``__NEXT_DATA__`` script holding ``records`` as the Apollo cache.

    :param records: the cache.
    :returns: the script element.
    """
    data = {"props": {"pageProps": {"__APOLLO_STATE__": records}}}
    return f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script>'


COURSE_HTML: Final = f"""
{ld_script({"@type": "BreadcrumbList"})}
{ld_script(COURSE_LD_JSON)}
{next_data(COURSE_STATE)}
"""


def scrape(html: str, url: str = COURSE_URL) -> ScrapeResult:
    """Run the scraper over ``html`` as the page fetched from ``url``.

    :param html: the page's source.
    :param url: the page's address.
    :returns: the scraper's result.
    """
    return LearnSquared().scrape_page(Page(url=url, final_url=url, html=html, status=200))


# region LearnSquared tests


@mark.parametrize(
    "url, expected",
    [
        param(COURSE_URL, True, id="course"),
        param("https://learnsquared.com/courses/made-up-course/", True, id="no www, trailing slash"),
        param("https://www.learnsquared.com/courses/made-up-course?x=1#top", True, id="query and fragment"),
        param("https://www.learnsquared.com/courses/all", False, id="all courses listing"),
        param("https://www.learnsquared.com/courses/bundles", False, id="bundles listing"),
        param("https://www.learnsquared.com/courses/discipline/concept-art", False, id="discipline listing"),
        param("https://www.learnsquared.com/courses/skill/advanced", False, id="skill listing"),
        param("https://www.learnsquared.com/courses/made-up-course/01-a-lesson", False, id="lesson"),
        param("https://www.learnsquared.com/courses", False, id="courses root"),
        param("https://www.learnsquared.com/", False, id="home"),
        param("https://evil-learnsquared.com/courses/made-up-course", False, id="a look-alike host"),
        param("https://www.learnsquared.com.example.test/courses/made-up-course", False, id="host that only starts so"),
        param("https://www.example.test/courses/made-up-course", False, id="another site"),
    ],
)
def test_matches_course_pages_only(url: str, expected: bool) -> None:
    """
    Test that only a course page's address is matched.

    **Test steps:**

    * ask the scraper about the address
    * verify the answer
    """
    assert LearnSquared().matches(url) is expected


def test_is_built_in_and_needs_no_browser() -> None:
    """
    Test that the scraper ships with the app and is fetched plainly.

    **Test steps:**

    * look the scraper up among the built-ins
    * verify it asks for no browser and names its site
    """
    assert LearnSquared in BUILTIN_SCRAPERS
    assert LearnSquared.needs_browser is False
    assert LearnSquared.publisher == LearnSquared.site_name == "Learn Squared"


def test_reads_the_fields() -> None:
    """
    Test that the fields come from the course object, and the slug is the id.

    **Test steps:**

    * scrape a page whose object has a teacher with a relative profile, a level, a length and repeated topics
    * verify every field: the slug as id, the profile made absolute, the level and the length, the disciplines then
      the software as tags, each once, lowercased
    """
    assert scrape(COURSE_HTML).fields == {
        "title": "Made-Up Course",
        "site_id": "made-up-course",
        "authors": [{"name": "Ann Author", "url": "https://www.learnsquared.com/u/annauthor"}],
        "level": ["intermediate"],
        "advertised_duration": 141660,
        "advertised_tags": ["concept art", "3d art", "blender"],
    }


def test_downloads_the_cover_only() -> None:
    """
    Test that the object's image is the one image downloaded.

    **Test steps:**

    * scrape a page with pictures in its text
    * verify the only image is the cover, at slot 0
    """
    images = scrape(COURSE_HTML).images

    assert [(image.slot, image.url, image.referrer) for image in images] == [
        (0, "https://img.example.test/covers/123.jpg?v=1", None)
    ]


def test_lays_the_description_out() -> None:
    """
    Test the whole description: the course's text, then each lesson with its chapters and topics.

    **Test steps:**

    * scrape a page with a text holding links, a picture and a heading, and lessons with a numbered title, a text, a
      chapter without a title, one without topics, a topic without a video, one without a name or a length, a bonus
      chapter, an empty lesson and an unnamed one
    * verify the description exactly: only web links kept, no picture, the headings moved down, the lengths as
      the page writes them, ``mm:ss``, or ``h:mm:ss``, the marks of a name escaped, nothing for an empty chapter or an
      unnamed lesson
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
    "name, expected",
    [
        param("Beginner", ["beginner"], id="beginner"),
        param("Intermediate", ["intermediate"], id="intermediate"),
        param("Advanced", ["advanced"], id="advanced"),
        param("Supports All Skill Levels", ["any"], id="all levels"),
        param("  supports  all skill levels ", ["any"], id="spaces and case"),
        param("Wizard", [], id="a name this does not know"),
        param(7, [], id="not a name"),
    ],
)
def test_level_is_the_sites_skill_level(name: object, expected: list[str]) -> None:
    """
    Test that a skill level's name becomes the schema's level, and an unknown one is left out.

    **Test steps:**

    * scrape a page whose object names the level, as a term and as a plain name
    * verify the level, or none for a name the scraper does not know
    """
    for level in ({"name": name}, name):
        course = {**COURSE_LD_JSON, "educationalLevel": level}

        assert scrape(ld_script(course)).fields.get("level", []) == expected


def test_cache_stands_in_for_a_missing_object() -> None:
    """
    Test that a page without a course object is read from its cache.

    **Test steps:**

    * scrape a page with the cache alone
    * verify the fields (the length in seconds, the level, the teacher and the tags from the cache) and the
      description, and that there is no cover
    """
    result = scrape(next_data(COURSE_STATE))

    assert result.fields == {
        "title": "Made-Up Course",
        "site_id": "made-up-course",
        "authors": [{"name": "Ann Author", "url": "https://ann.example.test/"}],
        "level": ["beginner"],
        "advertised_duration": 141689,
        "advertised_tags": ["made-up thing", "other thing"],
    }
    assert result.description == COURSE_DESCRIPTION
    assert not result.images


def test_object_stands_alone_without_a_cache() -> None:
    """
    Test that a page without a cache gives the object's fields and its one-line description.

    **Test steps:**

    * scrape a page with the object alone, and one whose cache names no course
    * verify the one-line description, and that no lesson is listed
    """
    for html in (ld_script(COURSE_LD_JSON), ld_script(COURSE_LD_JSON) + next_data({"ROOT_QUERY": {}})):
        result = scrape(html)

        assert result.description == "A made-up one-line summary."
        assert result.fields["advertised_duration"] == 141660


@mark.parametrize(
    "required, expected",
    [
        param("PT8H19M", 29940, id="hours and minutes"),
        param("PT45M10S", 2710, id="minutes and seconds"),
        param("PT0S", 141689, id="none, the cache's"),
        param("soon", 141689, id="unreadable, the cache's"),
        param(None, 141689, id="absent, the cache's"),
        param("PT" + "9" * 5000 + "H", 141689, id="a number too long to read, the cache's"),
    ],
)
def test_duration_falls_back_to_the_cache(required: object, expected: int) -> None:
    """
    Test that the length is the object's, else the cache's seconds.

    **Test steps:**

    * scrape a page whose object states, or does not, a readable length
    * verify the length in seconds
    """
    course = {**COURSE_LD_JSON, "timeRequired": required}

    assert scrape(ld_script(course) + next_data(COURSE_STATE)).fields["advertised_duration"] == expected


def test_authors_keep_only_web_profiles() -> None:
    """
    Test that a teacher's profile is kept only when it is a web address, each teacher once.

    **Test steps:**

    * scrape a page whose object lists teachers with a script address, a repeated name, no name, a plain name and
      a value that is no name
    * verify the plain name for the script address and for the plain one, each teacher once
    """
    course = {
        "@type": "Course",
        "author": [
            {"name": "Ann Author", "url": "https://ann.example.test/"},
            {"name": "Bob Builder", "url": "javascript:alert(1)"},
            {"name": "Ann Author"},
            {"url": "https://nobody.example.test/"},
            "Cy  Plain",
            7,
        ],
    }

    assert scrape(ld_script(course)).fields["authors"] == [
        {"name": "Ann Author", "url": "https://ann.example.test/"},
        "Bob Builder",
        "Cy Plain",
    ]
    assert scrape(ld_script({"@type": "Course", "author": "Ann Author"})).fields["authors"] == ["Ann Author"]


def test_unrelated_page_yields_nothing() -> None:
    """
    Test that a page with no course object and no cache gives an empty result.

    **Test steps:**

    * scrape a page with unreadable scripts, other objects, a graph without a course and a cache of another shape
    * verify no field, description or image
    """
    broken = '<script type="application/ld+json">{broken</script>'
    graph = ld_script({"@graph": [{"@type": "Organization"}]})
    cache = next_data([1])
    html = f"{broken}{ld_script([1])}{ld_script({'@graph': 1})}{graph}{cache}<h1>Something else</h1>"

    assert scrape(html) == ScrapeResult(fields={}, description=None, images=())


def test_course_object_in_a_graph() -> None:
    """
    Test that a course object inside a ``@graph`` is found.

    **Test steps:**

    * scrape a page whose course is in a graph, with a relative cover and an unsafe one
    * verify the resolved cover, and that no unsafe or malformed cover is downloaded
    """
    course = {"@type": "Course", "image": "/cover.jpg"}

    result = scrape(ld_script({"@graph": [course]}))

    assert [image.url for image in result.images] == ["https://www.learnsquared.com/cover.jpg"]
    assert not scrape(ld_script({"@type": "Course", "image": "data:image/png;base64,AA=="})).images
    assert not scrape(ld_script({"@type": "Course", "image": "http://[unclosed/cover.jpg"})).images


def test_unreadable_text_costs_only_the_text(monkeypatch: MonkeyPatch) -> None:
    """
    Test that a text the converter cannot read is left out and the rest of the scrape stays.

    **Test steps:**

    * make the converter fail for a text, as nesting past the stack's depth or a number it rejects would
    * scrape a full page
    * verify the fields and the lessons' lists are still read, and the texts are not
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
    assert result.description.startswith("A made-up one-line summary.")
    assert "Lesson text." not in result.description
    assert "* Loose (1:02:05)" in result.description


# endregion
