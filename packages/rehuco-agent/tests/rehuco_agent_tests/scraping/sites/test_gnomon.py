"""Tests for the built-in Gnomon Workshop scraper (#726)."""

import json
from typing import Final

from pytest import mark, param, raises
from rehuco_agent.scraping.protocols import RefetchRequestedError
from rehuco_agent.scraping.registry import BUILTIN_SCRAPERS
from rehuco_agent.scraping.results import Page, ScrapeResult
from rehuco_agent.scraping.sites.gnomon import Gnomon

WORKSHOP_URL: Final = "https://www.thegnomonworkshop.com/workshops/made-up-workshop"

VIDEO_LD_JSON: Final = {
    "@context": "https://schema.org",
    "@type": "VideoObject",
    "name": "Made-Up Workshop",
    "description": "One run-on text.",
    "thumbnailUrl": "//cdn.example.test/tutorials/cover.jpg?1",
    "uploadDate": "2026-05-06T16:04:47Z",
    "author": {
        "@type": "Person",
        "name": "Ann Author",
        "url": "https://www.thegnomonworkshop.com/instructors/ann-author",
    },
}

WORKSHOP_HTML: Final = f"""
<script type="application/ld+json">{json.dumps(VIDEO_LD_JSON)}</script>
<header class="tutorials-page-header">
  <h1 class="tutorials-page-header-title">Made-Up Workshop</h1>
  <p class="tutorials-page-header-subtitle">A made-up subtitle with Ann Author</p>
  <div class="tutorials-page-header-basic">
    <div class="tutorials-page-header-basic-item capitalize"><i class="icon-new-levels"></i>intermediate</div>
    <div class="tutorials-page-header-basic-item"><i class="icon-new-time"></i>5h 25m</div>
    <div class="tutorials-page-header-basic-item"><i class="icon-new-layers"></i>2 Lessons</div>
  </div>
</header>
<div class="tutorials-page-content">
<div class="tutorials-page-sidebar-block"><a class="btn btn-lg btn-cta" href="/subscription">Subscribe</a></div>
<div class="tutorials-page-description tutorials-page-section">
  <p>First paragraph, after <a href="/tutorials/made-up-volume-1">volume 1</a>. </p><br/>
  <p>Second <strong>paragraph</strong>.</p>
</div>
<div class="tutorials-page-section">
  <div class="tutorials-page-lessons">
    <div class="tutorials-page-lessons-header">
      <h4 class="tutorials-page-heading">2&nbsp;Lessons</h4>
      <button class="btn btn-ghost btn-xs accordion-toggle-all" type="button">Close all lessons</button>
    </div>
    <div class="tutorials-page-lessons-accordion">
      <div class="tutorials-page-lessons-accordion-item">
        <span class="lesson-count">01</span><span class="lesson-name">Setup</span>
        <img src="//cdn.example.test/videos/previews/1/large/1920">
        <p class="tutorials-page-lessons-accordion-item-description">Set things <strong>up</strong>.</p>
        <p class="tutorials-page-lessons-accordion-item-description">Duration: 20m 47s</p>
      </div>
      <div class="tutorials-page-lessons-accordion-item">
        <span class="lesson-count">02</span><span class="lesson-name">Finish</span>
        <p class="tutorials-page-lessons-accordion-item-description">Wrap up.</p>
      </div>
    </div>
  </div>
</div>
<h4 class="tutorials-page-heading">Primary tools</h4>
<div class="tutorials-page-section">
  <p class="tutorials-page-common-text">For this workshop you'll need:</p>
  <div class="tutorials-page-tools">
    <a class="tutorials-page-tools-item" href="/tags/maya">
      <div class="tutorials-page-tools-item-image"><img src="//cdn.example.test/icons/maya.png"/></div>
      <span class="tutorials-page-tools-item-label">Maya</span>
    </a>
    <a class="tutorials-page-tools-item" href="/tags/blender">
      <div class="tutorials-page-tools-item-image"><img src="//cdn.example.test/icons/blender.png"/></div>
      <span class="tutorials-page-tools-item-label">Blender</span>
    </a>
    <p class="tutorials-page-common-text">* Note that these programs will not be supplied.</p>
  </div>
</div>
<h4 class="tutorials-page-heading">Project Files</h4>
<div class="tutorials-page-section">
  <div class="tutorials-page-raw-text">
    <p>Inside, from <a href="https://files.example.test/scene">elsewhere</a>, you'll find:</p><br/>
    <ul><li><strong>Scene file</strong> - the made-up scene<br/>- Brushes - made-up brushes</li></ul>
    <p>Also:<br/>• A made-up texture<br/>• A made-up script</p>
    <p>- A made-up note</p>
    <p>- Another made-up note</p>
    <p>* A starred made-up note</p>
  </div>
  <div class="tutorials-page-project-file">
    <div class="tutorials-page-project-file-info">
      <div class="tutorials-page-project-file-icon">zip</div>
      <div>
        <div class="tutorials-page-project-file-name">MADE01_ProjectFiles.zip</div>
        <div class="tutorials-page-project-file-size">0.44&nbsp;MB</div>
      </div>
    </div>
    <a class="btn btn-sm btn-solid" href="/subscription">Subscribe for Project Files</a>
  </div>
</div>
<h4 class="tutorials-page-heading">Skills Covered</h4>
<div class="tutorials-page-section">
  <div class="tutorials-page-tags">
    <a class="tutorials-page-tags-item" href="/tags/sculpting">Sculpting</a>
    <a class="tutorials-page-tags-item" href="/tags/maya">maya</a>
  </div>
</div>
<h4 class="tutorials-page-heading">Who’s this Workshop&nbsp;for?</h4>
<div class="tutorials-page-section">
  <div class="tutorials-page-raw-text"><p>Made-up intermediate artists.</p></div>
</div>
<h4 class="tutorials-page-heading">Empty</h4>
<div class="tutorials-page-section"> </div>
<h4 class="tutorials-page-heading">Not followed by a section</h4>
<p>Stray text.</p>
<h4 class="tutorials-page-heading">Learning Outcomes</h4>
<div class="tutorials-page-section">
  <div class="tutorials-page-raw-text">
    <p>Key skills include:</p><ul><li>Sculpt a made-up mesh</li><li>Light it</li></ul>
  </div>
</div>
</div>
"""
"""A minimal, hand-written stand-in for a workshop page's markup (#726): only what `Gnomon.scrape_page` reads."""

WORKSHOP_DESCRIPTION: Final = """*A made-up subtitle with Ann Author*

First paragraph, after [volume 1](https://www.thegnomonworkshop.com/tutorials/made-up-volume-1).

Second **paragraph**.

## 2 Lessons

### 01. Setup

Set things **up**.

### 02. Finish

Wrap up.

## Primary tools

For this workshop you'll need:

* Maya
* Blender

*Note that these programs will not be supplied.*

## Project Files

Inside, from [elsewhere](https://files.example.test/scene), you'll find:

* **Scene file** - the made-up scene
* Brushes - made-up brushes

Also:

* A made-up texture
* A made-up script
* A made-up note
* Another made-up note
* A starred made-up note

MADE01_ProjectFiles.zip (0.44 MB)

## Skills Covered

* Sculpting
* maya

## Who’s this Workshop for?

Made-up intermediate artists.

## Learning Outcomes

Key skills include:

* Sculpt a made-up mesh
* Light it"""
"""What :data:`WORKSHOP_HTML` reads as: the workshop's own text, then every headed section, each massaged."""

CHALLENGE_HTML: Final = "<script>AwsWafIntegration.getToken().then(() => window.location.reload(true));</script>"


def page(html: str, status: int | None = 200) -> Page:
    """A page fetched from the workshop URL."""
    return Page(url=WORKSHOP_URL, final_url=WORKSHOP_URL, html=html, status=status)


# region matches
@mark.parametrize(
    ("url", "expected"),
    [
        param(WORKSHOP_URL, True, id="workshop"),
        param(WORKSHOP_URL + "/", True, id="workshop-trailing-slash"),
        param("https://thegnomonworkshop.com/workshops/made-up-workshop", True, id="bare-host"),
        param("https://www.thegnomonworkshop.com/tutorials/made-up-workshop", True, id="old-tutorials-path"),
        param("https://www.thegnomonworkshop.com/workshops", False, id="listing"),
        param("https://www.thegnomonworkshop.com/instructors/ann-author", False, id="instructor"),
        param("https://www.udemy.com/workshops/made-up-workshop", False, id="other-site"),
    ],
)
def test_matches(url: str, expected: bool) -> None:
    """Only a ``/workshops/<slug>`` page on the Gnomon host is matched.

    **Test steps:**

    * ask whether the scraper claims each URL
    * verify only a workshop page on the site's hosts is
    """
    assert Gnomon().matches(url) is expected


def test_needs_the_browser_and_is_built_in() -> None:
    """The WAF refuses a plain fetch, and the registry ships the scraper.

    **Test steps:**

    * build the scraper and look for it among the built-in ones
    * verify it asks for the browser and is there
    """
    assert Gnomon().needs_browser is True
    assert Gnomon in BUILTIN_SCRAPERS


# endregion


# region scrape_page
def test_scrape_page_reads_the_fields() -> None:
    """Title, instructor with profile, date, level, duration and tags come from the page.

    **Test steps:**

    * scrape the hand-written workshop page
    * verify the fields, the tags in page order
    """
    result = Gnomon().scrape_page(page(WORKSHOP_HTML))
    assert result.fields == {
        "title": "Made-Up Workshop",
        "authors": [{"name": "Ann Author", "url": "https://www.thegnomonworkshop.com/instructors/ann-author"}],
        "released": "2026-05-06",
        "level": ["intermediate"],
        "advertised_duration": 5 * 3600 + 25 * 60,
        "advertised_tags": ["maya", "blender", "sculpting"],
    }


def test_scrape_page_lays_the_description_out() -> None:
    """The subtitle and opening text, the lessons under their own heading, then every headed section in page order:
    the tools and skills as lists without their icons, the note in italics, a list written as text made a list, the
    project files' archive kept and its button dropped, an empty section and a stray heading left out.

    **Test steps:**

    * scrape the hand-written workshop page, built on the real page's markup
    * verify the whole description, character for character
    """
    assert Gnomon().scrape_page(page(WORKSHOP_HTML)).description == WORKSHOP_DESCRIPTION


def archive_box(name: str, size: str | None = None) -> str:
    """A project-file download box naming ``name``, with ``size`` when given, and its subscribe button."""
    size_div = f'<div class="tutorials-page-project-file-size">{size}</div>' if size else ""
    return (
        '<div class="tutorials-page-project-file">'
        f'<div class="tutorials-page-project-file-name">{name}</div>{size_div}'
        '<a class="btn btn-sm btn-solid" href="/subscription">Subscribe for Project Files</a></div>'
    )


@mark.parametrize(
    ("boxes", "expected"),
    [
        param([], "Made-up text.", id="none"),
        param([archive_box("Project Files")], "Made-up text.", id="generic-name"),
        param([archive_box("MADE.zip")], "Made-up text.\n\nMADE.zip", id="no-size"),
        param(
            [archive_box("MADE01.zip", "1.5&nbsp;MB"), archive_box("Project Files"), archive_box("tool.py", "0.01 MB")],
            "Made-up text.\n\nMADE01.zip (1.5 MB)  \ntool.py (0.01 MB)",
            id="several",
        ),
    ],
)
def test_scrape_page_names_each_project_archive_on_its_own_line(boxes: list[str], expected: str) -> None:
    """Each download box naming an archive is one line, its size after it; none gives no line, a box naming no
    archive is left out, and every box's button goes.

    **Test steps:**

    * scrape a Project Files section with no box, a box naming no archive, one without a size, and several
    * verify the archive lines under the section's text
    """
    html = (
        '<div class="tutorials-page-content"><h4 class="tutorials-page-heading">Project Files</h4>'
        f'<div class="tutorials-page-section"><p>Made-up text.</p>{"".join(boxes)}</div></div>'
    )
    assert Gnomon().scrape_page(page(html)).description == f"## Project Files\n\n{expected}"


def test_scrape_page_takes_only_the_cover() -> None:
    """The lessons' preview images are not downloaded: one image, the cover, at slot 0.

    **Test steps:**

    * scrape the hand-written workshop page, whose first lesson has a preview image
    * verify the one image is the cover, at slot 0
    """
    result = Gnomon().scrape_page(page(WORKSHOP_HTML))
    assert [(image.slot, image.url) for image in result.images] == [
        (0, "https://cdn.example.test/tutorials/cover.jpg?1")
    ]


def test_scrape_page_falls_back_to_the_dom_without_the_video_object() -> None:
    """With no ``ld+json``: the title and instructor come from the header, the cover from ``og:image``.

    **Test steps:**

    * scrape a page with the header and ``og:image`` only
    * verify the title, the instructor with a resolved profile link, and the cover
    """
    html = (
        '<meta property="og:image" content="https://cdn.example.test/og.jpg">'
        '<h1 class="tutorials-page-header-title">Made-Up Workshop</h1>'
        '<div class="tutorials-page-header-instructor-workshop">'
        'by <a href="/instructors/ann-author">Ann Author</a></div>'
    )
    result = Gnomon().scrape_page(page(html))
    assert result.fields == {
        "title": "Made-Up Workshop",
        "authors": [{"name": "Ann Author", "url": "https://www.thegnomonworkshop.com/instructors/ann-author"}],
    }
    assert [image.url for image in result.images] == ["https://cdn.example.test/og.jpg"]


def test_scrape_page_reads_every_instructor() -> None:
    """Several instructors are all kept, in the page's order: one with a profile as a record, one without as a name.

    **Test steps:**

    * scrape a page whose video object lists two instructors and a stray string
    * verify both are kept in order, the second as a plain name
    """
    video = VIDEO_LD_JSON | {"author": [VIDEO_LD_JSON["author"], {"@type": "Person", "name": "Bea Trainer"}, "x"]}
    html = f'<script type="application/ld+json">{json.dumps(video)}</script>'
    assert Gnomon().scrape_page(page(html)).fields["authors"] == [
        {"name": "Ann Author", "url": "https://www.thegnomonworkshop.com/instructors/ann-author"},
        "Bea Trainer",
    ]


def test_scrape_page_skips_what_is_not_the_video_object() -> None:
    """A broken ``ld+json``, a list of other objects and a graph's other nodes are passed over to find the video.

    **Test steps:**

    * scrape a page with a broken script, a list, and a graph holding the video among other nodes
    * verify the title comes from the video
    """
    graph = {"@graph": [{"@type": "BreadcrumbList"}, "text", VIDEO_LD_JSON]}
    html = (
        '<script type="application/ld+json">{broken</script>'
        '<script type="application/ld+json">[1]</script>'
        f'<script type="application/ld+json">{json.dumps(graph)}</script>'
    )
    assert Gnomon().scrape_page(page(html)).fields["title"] == "Made-Up Workshop"


@mark.parametrize(
    "item",
    [param("<i class='icon-new-time'></i>soon", id="not-a-duration"), param("", id="no-duration-item")],
)
def test_scrape_page_leaves_an_unreadable_duration_absent(item: str) -> None:
    """A time item that states no duration, or none at all, leaves ``advertised_duration`` out.

    **Test steps:**

    * scrape a header whose time item states no duration, and one with no time item
    * verify no duration is reported
    """
    html = f'<div class="tutorials-page-header-basic-item">{item}</div>'
    assert "advertised_duration" not in Gnomon().scrape_page(page(html)).fields


def test_scrape_page_drops_an_empty_table_and_keeps_one_with_text() -> None:
    """An empty layout table left in a section adds nothing; a table with text is converted.

    **Test steps:**

    * scrape a section holding an empty layout table and one with two cells of text
    * verify only the second is in the description
    """
    html = (
        '<div class="tutorials-page-content"><h4 class="tutorials-page-heading">Made-Up</h4>'
        '<div class="tutorials-page-section"><p>Made-up text.</p>'
        "<table><tr><td><br/></td><td> </td></tr></table>"
        "<table><tr><th>One</th><th>Two</th></tr><tr><td>A</td><td>B</td></tr></table></div></div>"
    )
    assert Gnomon().scrape_page(page(html)).description == (
        "## Made-Up\n\nMade-up text.\n\n| One | Two |\n| --- | --- |\n| A | B |"
    )


def test_scrape_page_makes_a_list_of_a_section_that_opens_with_one_written_as_text() -> None:
    """A section whose first line is already a ``- `` item is a list from its first line.

    **Test steps:**

    * scrape a section whose only paragraph is two ``- `` lines
    * verify the body is a two-item list
    """
    html = (
        '<div class="tutorials-page-content"><h4 class="tutorials-page-heading">Made-Up</h4>'
        '<div class="tutorials-page-section"><p>- One<br/>- Two</p></div></div>'
    )
    assert Gnomon().scrape_page(page(html)).description == "## Made-Up\n\n* One\n* Two"


def test_scrape_page_skips_a_lesson_without_a_name() -> None:
    """A lesson with no name is left out, one with no number is headed by its name alone; with no heading of
    their own, the lessons are headed *Lessons*.

    **Test steps:**

    * scrape two lesson items with no lessons heading, the first without a name, the second without a number
    * verify one lesson, headed by its name, under *Lessons*
    """
    html = (
        '<div class="tutorials-page-lessons-accordion-item"><p>no name</p></div>'
        '<div class="tutorials-page-lessons-accordion-item"><span class="lesson-name">Only</span></div>'
    )
    assert Gnomon().scrape_page(page(html)).description == "## Lessons\n\n### Only"


def test_scrape_page_of_an_unrelated_page_is_empty() -> None:
    """A page with none of it yields an empty result, not an exception.

    **Test steps:**

    * scrape a page with none of a workshop's markup
    * verify no fields, no description and no images
    """
    result = Gnomon().scrape_page(page("<p>nothing</p>"))
    assert (result.fields, result.description, result.images) == ({}, None, ())


def test_scrape_page_result_passes_the_schema() -> None:
    """The result is accepted by the scrape-result schema.

    **Test steps:**

    * scrape the hand-written workshop page
    * verify the result coerces against the scrape-result schema
    """
    assert ScrapeResult.coerce(Gnomon().scrape_page(page(WORKSHOP_HTML)))


@mark.parametrize(
    ("html", "status"),
    [param("", 202, id="status"), param(CHALLENGE_HTML, 200, id="script")],
)
def test_scrape_page_asks_again_for_the_challenge_page(html: str, status: int) -> None:
    """The WAF challenge page, by its status or its script, is a re-fetch, not an empty result.

    **Test steps:**

    * scrape a page served with the challenge's status, and one holding its script
    * verify each raises the re-fetch request
    """
    with raises(RefetchRequestedError):
        Gnomon().scrape_page(page(html, status))


# endregion
