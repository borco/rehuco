"""Tests for the built-in Pluralsight scraper (#754)."""

from typing import Final

from pytest import mark, param, raises
from rehuco_agent.scraping.protocols import RefetchRequestedError
from rehuco_agent.scraping.registry import BUILTIN_SCRAPERS
from rehuco_agent.scraping.results import Page, ScrapeResult
from rehuco_agent.scraping.sites.pluralsight import Pluralsight

COURSE_URL: Final = "https://www.pluralsight.com/courses/made-up-course"

HERO: Final = """
<div class="cmp-learnhero">
  <div class="cmp-learnhero__type">Course</div>
  <div class="cmp-learnhero__title">  Made-Up   Course </div>
  <div class="cmp-learnhero__description">A made-up one-line summary.</div>
  <div class="cmp-learnhero__course-details">
    <div class="cmp-learnhero__level"><span class="cmp-learnhero__level-text">Intermediate</span></div>
    <div class="cmp-learnhero__time"><span class="cmp-learnhero__time-text">1h 30m</span></div>
  </div>
  <div class="cmp-learnhero__authors-list">
    <p>Created by <a href="#ann-author">Ann  Author</a> <a href="#bob-builder">Bob Builder</a>
      <a href="#ann-author">Ann Author</a> <a href="#nobody"> </a></p>
  </div>
  <div class="cmp-learnhero__updated-date">Last
        Updated Sep 4, 2026</div>
  <div class="cmp-learnhero__sticky-title">Made-Up Course</div>
</div>
"""

LEARN: Final = """
<div class="cmp-whatyoulllearn">
  <h2 class="cmp-whatyoulllearn__title">What you'll learn</h2>
  The first made-up paragraph, with <b>no</b> markup kept &amp; a * star.
First, a second one.

- Dashed &lt;it&gt;
</div>
"""

CONTENTS: Final = """
<div class="cmp-coursetableofcontents__modules">
  <div class="cmp-coursetableofcontents__module-item">
    <h3 class="cmp-coursetableofcontents__module-title"><div><div>
      <div class="cmp-coursetableofcontents__title-text"><span>1.</span><span>Getting started</span></div>
      <div class="cmp-coursetableofcontents__title-duration">9m</div></div></div></h3>
    <div class="cmp-coursetableofcontents__module-panel"><ul class="cmp-coursetableofcontents__module-clips">
      <li class="cmp-coursetableofcontents__module-clip"><div class="cmp-coursetableofcontents__clip-details">
        <span class="cmp-coursetableofcontents__clip-title">1. Meet  the course</span>
        <span class="cmp-coursetableofcontents__clip-duration">4m</span></div></li>
      <li class="cmp-coursetableofcontents__module-clip"><div class="cmp-coursetableofcontents__clip-details">
        <span class="cmp-coursetableofcontents__clip-title">No length</span></div></li>
      <li class="cmp-coursetableofcontents__module-clip"><div class="cmp-coursetableofcontents__clip-details">
        <span class="cmp-coursetableofcontents__clip-title"> </span>
        <span class="cmp-coursetableofcontents__clip-duration">1m</span></div></li>
    </ul></div>
  </div>
  <div class="cmp-coursetableofcontents__module-item">
    <h3 class="cmp-coursetableofcontents__module-title">
      <div class="cmp-coursetableofcontents__title-text"><span>2.</span><span>An empty module</span></div></h3>
    <div class="cmp-coursetableofcontents__module-panel"><ul class="cmp-coursetableofcontents__module-clips"></ul></div>
  </div>
  <div class="cmp-coursetableofcontents__module-item">
    <h3 class="cmp-coursetableofcontents__module-title">
      <div class="cmp-coursetableofcontents__title-text"><span>3.</span><span>Sharp C #</span></div></h3>
    <div class="cmp-coursetableofcontents__module-panel"><ul class="cmp-coursetableofcontents__module-clips">
      <li class="cmp-coursetableofcontents__module-clip"><div class="cmp-coursetableofcontents__clip-details">
        <span class="cmp-coursetableofcontents__clip-title">- Dashed &lt;one&gt;</span>
        <span class="cmp-coursetableofcontents__clip-duration">2m</span></div></li>
    </ul></div>
  </div>
</div>
"""

AUTHORS: Final = """
<div class="cmp-learnauthor__author">
  <div class="cmp-learnauthor__author-name">Ann Author</div>
  <div class="cmp-learnauthor__description">A biography that is left out.</div>
  <a class="cmp-learnauthor__link" href="/authors/ann-author">View Ann's page</a>
</div>
<div class="cmp-learnauthor__author">
  <div class="cmp-learnauthor__author-name">Bob Builder</div>
  <a class="cmp-learnauthor__link" href="javascript:alert(1)">View Bob's page</a>
</div>
"""

COVER: Final = '<meta name="search:image" content="/content/pluralsight/us/en/courses/made-up/cover.jpeg"/>'

SALE: Final = """
<div class="cmp-getstarted"><div class="cmp-getstarted__details-title">Get started today</div></div>
<div class="cmp-teaser"><h3 class="cmp-teaser__title">A report</h3><img src="report.jpg"></div>
"""

COURSE_HTML: Final = f"<html><head>{COVER}</head><body>{HERO}{SALE}{LEARN}{CONTENTS}{AUTHORS}</body></html>"

COURSE_DESCRIPTION: Final = """*A made-up one-line summary.*

## What you'll learn

The first made-up paragraph, with no markup kept & a \\* star.

First, a second one.

\\- Dashed <it>

## Content

### 1\\. Getting started

* 1\\. Meet the course (4m)
* No length

### 3\\. Sharp C \\#

* \\- Dashed <one> (2m)"""


def scrape(html: str, url: str = COURSE_URL, status: int | None = 200) -> ScrapeResult:
    """Run the scraper over ``html`` as the page fetched from ``url``.

    :param html: the page's source.
    :param url: the page's address.
    :param status: the status the page was served with.
    :returns: the scraper's result.
    """
    return Pluralsight().scrape_page(Page(url=url, final_url=url, html=html, status=status))


# region Pluralsight tests


@mark.parametrize(
    "url, expected",
    [
        param(COURSE_URL, True, id="course"),
        param("https://pluralsight.com/courses/made-up-course/", True, id="no www, trailing slash"),
        param("https://WWW.Pluralsight.com/courses/made-up-course?x=1", True, id="case, query"),
        param("https://www.pluralsight.com/courses/made-up-course/table-of-contents", False, id="a sub-page"),
        param("https://www.pluralsight.com/courses", False, id="the listing"),
        param("https://www.pluralsight.com/paths/made-up-path", False, id="a path"),
        param("https://www.pluralsight.com/authors/ann-author", False, id="an author"),
        param("https://app.pluralsight.com/library/courses/made-up-course", False, id="the older application address"),
        param("https://evil-pluralsight.com/courses/made-up-course", False, id="a look-alike host"),
        param(
            "https://www.pluralsight.com.example.test/courses/made-up-course", False, id="a host that only starts so"
        ),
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
    assert Pluralsight().matches(url) is expected


def test_is_built_in_and_needs_no_browser() -> None:
    """
    Test that the scraper ships with the app and is fetched plainly.

    **Test steps:**

    * look the scraper up among the built-ins
    * verify it asks for no browser and names its site
    """
    assert Pluralsight in BUILTIN_SCRAPERS
    assert Pluralsight.needs_browser is False
    assert Pluralsight.publisher == Pluralsight.site_name == "Pluralsight"


def test_reads_the_fields() -> None:
    """
    Test that the fields come from the hero, the author blocks and the address.

    **Test steps:**

    * scrape a page whose hero names three authors, one twice, one unnamed, only one with a usable page link, with a
      level, a length and a *Last Updated* date
    * verify every field: the slug as the id, each author once with a link only when it is a web address, the date as
      the release, the length in seconds, no tags
    """
    assert scrape(COURSE_HTML).fields == {
        "title": "Made-Up Course",
        "site_id": "made-up-course",
        "authors": [{"name": "Ann Author", "url": "https://www.pluralsight.com/authors/ann-author"}, "Bob Builder"],
        "released": "2026-09-04",
        "level": ["intermediate"],
        "advertised_duration": 5400,
    }


def test_downloads_the_cover_only() -> None:
    """
    Test that the page's ``search:image`` is the one image downloaded.

    **Test steps:**

    * scrape a page with pictures in its sale blocks beside the cover meta
    * verify the only image is the cover, resolved against the page, at slot 0
    """
    images = scrape(COURSE_HTML).images

    assert [(image.slot, image.url, image.referrer) for image in images] == [
        (0, "https://www.pluralsight.com/content/pluralsight/us/en/courses/made-up/cover.jpeg", None)
    ]


@mark.parametrize(
    "meta",
    [
        param("", id="none"),
        param('<meta name="search:image" content=" "/>', id="blank"),
        param('<meta name="search:image" content="data:image/png;base64,AA=="/>', id="not a web address"),
        param('<meta name="search:image" content="http://[unclosed/cover.jpg"/>', id="malformed"),
        param(
            '<meta property="og:image" content="https://www.pluralsight.com/default.jpg"/>', id="the default picture"
        ),
    ],
)
def test_page_without_a_usable_cover_has_no_image(meta: str) -> None:
    """
    Test that only a web address in the ``search:image`` meta is downloaded.

    **Test steps:**

    * scrape a page whose cover is missing, blank, not a web address, malformed or only the site's default picture
    * verify there is no image
    """
    assert not scrape(f"{meta}{HERO}").images


def test_lays_the_description_out() -> None:
    """
    Test the whole description: the subtitle, what you'll learn, then the contents.

    **Test steps:**

    * scrape a page whose text has several lines, a blank one, markup, an ``&`` and a leading dash, and whose contents
      have a numbered module, a clip without a length, an unnamed clip, an empty module and a module named ``#``
    * verify the description exactly: the summary in italics, a paragraph a line, the marks escaped, no empty module,
      no sale block or biography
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


def test_redirect_gives_the_final_address_slug() -> None:
    """
    Test that the id is the slug of the address the fetch landed on.

    **Test steps:**

    * scrape a page asked for at one address and landed at another
    * verify the ``site_id`` is the landing address's slug
    """
    page = Page(url="https://www.pluralsight.com/courses/old-slug", final_url=COURSE_URL, html=COURSE_HTML, status=200)

    assert Pluralsight().scrape_page(page).fields["site_id"] == "made-up-course"


def test_page_without_a_hero_yields_nothing() -> None:
    """
    Test that a page that is no course gives an empty result.

    **Test steps:**

    * scrape a page with a heading, a text block and a table of contents, but no hero
    * verify no field, description or image
    """
    html = f"<h1>Something else</h1>{LEARN}{CONTENTS}"

    assert scrape(html) == ScrapeResult(fields={}, description=None, images=())


@mark.parametrize(
    "shown, expected",
    [
        param("Beginner", ["beginner"], id="beginner"),
        param("Advanced", ["advanced"], id="advanced"),
        param("Beginner + Intermediate", ["beginner", "intermediate"], id="two"),
        param("All levels", [], id="unknown"),
        param("", [], id="empty"),
    ],
)
def test_level_is_the_heros(shown: str, expected: list[str]) -> None:
    """
    Test that the level is read off the hero's level text, and left out when it names none.

    **Test steps:**

    * scrape a page whose hero shows the level text
    * verify the levels it names, or none
    """
    html = f'<div class="cmp-learnhero__title">T</div><span class="cmp-learnhero__level-text">{shown}</span>'

    assert scrape(html).fields.get("level", []) == expected


def test_course_without_a_level_has_no_level() -> None:
    """
    Test that a hero with no level text gives no ``level`` field.

    **Test steps:**

    * scrape a page whose hero has no level
    * verify the field is missing
    """
    assert "level" not in scrape('<div class="cmp-learnhero__title">T</div>').fields


@mark.parametrize(
    "shown, expected",
    [
        param("1h 30m", 5400, id="hours and minutes"),
        param("53m", 3180, id="minutes"),
        param("2h", 7200, id="hours"),
        param("45s", 45, id="seconds"),
        param("1h30m", 5400, id="no space"),
        param("0m", None, id="zero"),
        param("", None, id="empty"),
        param("soon", None, id="no length"),
    ],
)
def test_playtime_is_read_in_seconds(shown: str, expected: int | None) -> None:
    """
    Test that the hero's length is read as seconds, and left out when it is none.

    **Test steps:**

    * scrape a page whose hero shows the length
    * verify the advertised duration, or its absence
    """
    html = f'<div class="cmp-learnhero__title">T</div><span class="cmp-learnhero__time-text">{shown}</span>'

    assert scrape(html).fields.get("advertised_duration") == expected


@mark.parametrize(
    "shown, expected",
    [
        param("Last Updated Sep 4, 2026", "2026-09-04", id="short month"),
        param("Last Updated Dec 15, 2019", "2019-12-15", id="two digits"),
        param("Last Updated September 4, 2026", "2026-09-04", id="long month"),
        param("Last Updated Foo 4, 2026", None, id="unknown month"),
        param("Last Updated Feb 30, 2026", None, id="no such day"),
        param("Last Updated recently", None, id="no date"),
        param("", None, id="empty"),
    ],
)
def test_release_is_the_last_updated_date(shown: str, expected: str | None) -> None:
    """
    Test that ``released`` is the *Last Updated* date, and left out when it is none.

    **Test steps:**

    * scrape a page whose hero shows the line
    * verify the release as ``YYYY-MM-DD``, or its absence
    """
    html = f'<div class="cmp-learnhero__title">T</div><div class="cmp-learnhero__updated-date">{shown}</div>'

    assert scrape(html).fields.get("released") == expected


def test_authors_without_a_block_are_plain_names() -> None:
    """
    Test that an author with no block of their own is a plain name.

    **Test steps:**

    * scrape a page whose hero names an author and that has no author block
    * verify the author is a name, with no link
    """
    html = '<div class="cmp-learnhero__title">T</div><div class="cmp-learnhero__authors-list"><a>Ann</a></div>'

    assert scrape(html).fields["authors"] == ["Ann"]


@mark.parametrize("status", [429, 500, 503, 599])
def test_refusal_is_asked_for_again(status: int) -> None:
    """
    Test that the site's own refusal is a re-fetch, not an empty result.

    **Test steps:**

    * scrape a page served with a rate-limit or server-error status
    * verify the scrape asks for the page again, naming the status
    """
    with raises(RefetchRequestedError, match=str(status)):
        scrape("<p>Slow down</p>", status=status)


def test_page_without_a_status_is_read() -> None:
    """
    Test that a page whose fetch reported no status is read like any other.

    **Test steps:**

    * scrape a full course page with no status
    * verify its title is read
    """
    assert scrape(COURSE_HTML, status=None).fields["title"] == "Made-Up Course"


def test_description_without_a_title_has_no_heading() -> None:
    """
    Test that the text keeps no heading when its own title is missing.

    **Test steps:**

    * scrape a page whose text block has no title, beside a hero
    * verify the description is the text alone
    """
    html = '<div class="cmp-learnhero__title">T</div><div class="cmp-whatyoulllearn">Only text.</div>'

    assert scrape(html).description == "Only text."


def test_empty_text_and_contents_leave_no_description() -> None:
    """
    Test that a page with an empty text block and no clips has no description.

    **Test steps:**

    * scrape a page whose text block holds nothing but its title, and whose only module is empty
    * verify the description is missing
    """
    html = (
        '<div class="cmp-learnhero__title">T</div>'
        '<div class="cmp-whatyoulllearn"><h2 class="cmp-whatyoulllearn__title">What you\'ll learn</h2></div>'
        '<div class="cmp-coursetableofcontents__module-item"></div>'
    )

    assert scrape(html).description is None


# endregion
