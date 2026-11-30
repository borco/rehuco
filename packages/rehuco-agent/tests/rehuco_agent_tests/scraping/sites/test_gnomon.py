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
<div class="tutorials-page-description tutorials-page-section">
  <p>First paragraph, after <a href="/tutorials/made-up-volume-1">volume 1</a>.</p>
  <p>Second paragraph.</p>
</div>
<h4 class="tutorials-page-heading">Primary tools</h4>
<div class="tutorials-page-section">
  <p>For this workshop you'll need:</p>
  <div class="tutorials-page-tools">
    <a class="tutorials-page-tools-item" href="/tags/maya"><span class="tutorials-page-tools-item-label">Maya</span></a>
    <a class="tutorials-page-tools-item" href="/tags/blender">
      <span class="tutorials-page-tools-item-label">Blender</span>
    </a>
  </div>
</div>
<h4 class="tutorials-page-heading">Project Files</h4>
<div class="tutorials-page-section"><p>A made-up scene file, with a <a href="/subscription">subscription</a> or from <a href="https://files.example.test/scene">elsewhere</a>.</p></div>
<h4 class="tutorials-page-heading">Skills Covered</h4>
<div class="tutorials-page-section">
  <div class="tutorials-page-tags">
    <a class="tutorials-page-tags-item" href="/tags/sculpting">Sculpting</a>
    <a class="tutorials-page-tags-item" href="/tags/maya">maya</a>
  </div>
</div>
<h4 class="tutorials-page-heading">Who’s this Workshop for?</h4>
<div class="tutorials-page-section"><p>Made-up intermediate artists.</p></div>
<h4 class="tutorials-page-heading">Empty</h4>
<div class="tutorials-page-section"> </div>
<h4 class="tutorials-page-heading">Not followed by a section</h4>
<p>Stray text.</p>
<h4 class="tutorials-page-heading">Learning Outcomes</h4>
<div class="tutorials-page-section"><ul><li>Sculpt a made-up mesh</li><li>Light it</li></ul></div>
</div>
<div class="tutorials-page-lessons-accordion">
  <div class="tutorials-page-lessons-accordion-item">
    <span class="lesson-name">Setup</span>
    <img src="//cdn.example.test/videos/previews/1/large/1920">
    <p class="tutorials-page-lessons-accordion-item-description">Set things up.</p>
    <p class="tutorials-page-lessons-accordion-item-description">Duration: 20m 47s</p>
  </div>
  <div class="tutorials-page-lessons-accordion-item">
    <span class="lesson-name">Finish</span>
    <p class="tutorials-page-lessons-accordion-item-description">Wrap up.</p>
  </div>
</div>
"""
"""A minimal, hand-written stand-in for a workshop page's markup (#726): only what `Gnomon.scrape_page` reads."""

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
    """Only a ``/workshops/<slug>`` page on the Gnomon host is matched."""
    assert Gnomon().matches(url) is expected


def test_needs_the_browser_and_is_built_in() -> None:
    """The WAF refuses a plain fetch, and the registry ships the scraper."""
    assert Gnomon().needs_browser is True
    assert Gnomon in BUILTIN_SCRAPERS


# endregion


# region scrape_page
def test_scrape_page_reads_the_fields() -> None:
    """Title, instructor with profile, date, level, duration and tags come from the page."""
    result = Gnomon().scrape_page(page(WORKSHOP_HTML))
    assert result.fields == {
        "title": "Made-Up Workshop",
        "authors": [{"name": "Ann Author", "url": "https://www.thegnomonworkshop.com/instructors/ann-author"}],
        "released": "2026-05-06",
        "level": ["intermediate"],
        "advertised_duration": 5 * 3600 + 25 * 60,
        "advertised_tags": ["maya", "blender", "sculpting"],
    }


def test_scrape_page_description_has_subtitle_text_and_lessons() -> None:
    """The subtitle leads in italics, then the description, then the lessons without their length lines."""
    description = Gnomon().scrape_page(page(WORKSHOP_HTML)).description
    assert description is not None
    assert description.startswith("*A made-up subtitle with Ann Author*\n\n")
    assert (
        "First paragraph, after [volume 1](https://www.thegnomonworkshop.com/tutorials/made-up-volume-1)."
        in description
    )
    assert "Second paragraph." in description
    assert description.endswith("1. **Setup**: Set things up.\n2. **Finish**: Wrap up.")


def test_scrape_page_description_keeps_the_headed_sections() -> None:
    """Each headed section follows the opening paragraphs, in page order, before the lessons; the two read as tags,
    an empty one and a heading with no section after it are left out; a site-relative link is made absolute.
    """
    description = Gnomon().scrape_page(page(WORKSHOP_HTML)).description
    assert description is not None
    sections = description.split("Second paragraph.\n\n", 1)[1].split("\n\n1. **Setup**", 1)[0]
    assert sections == (
        "### Project Files\n\nA made-up scene file, with a"
        " [subscription](https://www.thegnomonworkshop.com/subscription)"
        " or from [elsewhere](https://files.example.test/scene).\n\n"
        "### Who’s this Workshop for?\n\nMade-up intermediate artists.\n\n"
        "### Learning Outcomes\n\n* Sculpt a made-up mesh\n* Light it"
    )


def test_scrape_page_takes_only_the_cover() -> None:
    """The lessons' preview images are not downloaded: one image, the cover, at slot 0."""
    result = Gnomon().scrape_page(page(WORKSHOP_HTML))
    assert [(image.slot, image.url) for image in result.images] == [
        (0, "https://cdn.example.test/tutorials/cover.jpg?1")
    ]


def test_scrape_page_falls_back_to_the_dom_without_the_video_object() -> None:
    """With no ``ld+json``: the title and instructor come from the header, the cover from ``og:image``."""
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
    """Several instructors are all kept, in the page's order: one with a profile as a record, one without as a name."""
    video = VIDEO_LD_JSON | {"author": [VIDEO_LD_JSON["author"], {"@type": "Person", "name": "Bea Trainer"}, "x"]}
    html = f'<script type="application/ld+json">{json.dumps(video)}</script>'
    assert Gnomon().scrape_page(page(html)).fields["authors"] == [
        {"name": "Ann Author", "url": "https://www.thegnomonworkshop.com/instructors/ann-author"},
        "Bea Trainer",
    ]


def test_scrape_page_skips_what_is_not_the_video_object() -> None:
    """A broken ``ld+json``, a list of other objects and a graph's other nodes are passed over to find the video."""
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
    """A time item that states no duration, or none at all, leaves ``advertised_duration`` out."""
    html = f'<div class="tutorials-page-header-basic-item">{item}</div>'
    assert "advertised_duration" not in Gnomon().scrape_page(page(html)).fields


def test_scrape_page_skips_a_lesson_without_a_name() -> None:
    """A lesson with no name is left out of the list, and the numbering stays unbroken."""
    html = (
        '<div class="tutorials-page-lessons-accordion-item"><p>no name</p></div>'
        '<div class="tutorials-page-lessons-accordion-item"><span class="lesson-name">Only</span></div>'
    )
    assert Gnomon().scrape_page(page(html)).description == "1. **Only**"


def test_scrape_page_of_an_unrelated_page_is_empty() -> None:
    """A page with none of it yields an empty result, not an exception."""
    result = Gnomon().scrape_page(page("<p>nothing</p>"))
    assert (result.fields, result.description, result.images) == ({}, None, ())


def test_scrape_page_result_passes_the_schema() -> None:
    """The result is accepted by the scrape-result schema."""
    assert ScrapeResult.coerce(Gnomon().scrape_page(page(WORKSHOP_HTML)))


@mark.parametrize(
    ("html", "status"),
    [param("", 202, id="status"), param(CHALLENGE_HTML, 200, id="script")],
)
def test_scrape_page_asks_again_for_the_challenge_page(html: str, status: int) -> None:
    """The WAF challenge page, by its status or its script, is a re-fetch, not an empty result."""
    with raises(RefetchRequestedError):
        Gnomon().scrape_page(page(html, status))


# endregion
