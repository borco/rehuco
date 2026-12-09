"""Tests for the built-in Gumroad scraper (#727)."""

import json
from html import escape
from typing import Final

import requests
from pytest import mark, param
from pytest_mock import MockerFixture
from rehuco_agent.scraping.registry import BUILTIN_SCRAPERS
from rehuco_agent.scraping.results import Page, ScrapeResult
from rehuco_agent.scraping.sites.gumroad import Gumroad

PRODUCT_URL: Final = "https://made-up.gumroad.com/l/made-up-course"

PRODUCT: Final = {
    "id": "abc==",
    "permalink": "xyzab",
    "name": "Made-Up  Course ",
    "long_url": PRODUCT_URL,
    "seller": {"name": "Ann Author ", "profile_url": "https://made-up.gumroad.com/"},
    "main_cover_id": "c2",
    "covers": [
        {"id": "c1", "type": "image", "url": "https://cdn.example.test/one-small.jpg", "original_url": None},
        {
            "id": "c2",
            "type": "image",
            "url": "https://cdn.example.test/two-small.jpg",
            "original_url": "https://cdn.example.test/two.jpg",
        },
        {
            "id": "c3",
            "type": "oembed",
            "url": "https://video.example.test/embed",
            "original_url": "https://video.example.test/embed",
            "thumbnail": "//cdn.example.test/3.jpg",
        },
        {"id": "c4", "type": "video", "url": "https://cdn.example.test/v.mp4", "thumbnail": None},
        {"id": "c5", "type": "image", "original_url": "https://cdn.example.test/two.jpg"},
        "not a cover",
    ],
    "description_html": (
        "<h3>What you learn</h3><p>First <strong>paragraph</strong>.</p>"
        '<figure><img src="https://cdn.example.test/inline.png"></figure><p>Last.</p>'
    ),
}


def props_html(product: object, component: str = "Products/Show") -> str:
    """A page whose ``#app`` carries the Inertia props, escaped as an attribute."""
    data = json.dumps({"component": component, "props": {"product": product}})
    return f'<div id="app" data-page="{escape(data)}"></div>'


def ld_html(**changes: object) -> str:
    """A page with only the ``schema.org`` ``Product``."""
    product = {
        "@type": "Product",
        "name": "Made-Up Course",
        "description": "A summary.",
        "url": PRODUCT_URL,
        "image": "https://cdn.example.test/ld.jpg",
        "sku": "xyzab",
        "brand": {"@type": "Brand", "name": "Ann Author"},
    } | changes
    return f'<script type="application/ld+json">{json.dumps(product)}</script>'


def page(html: str, final_url: str = PRODUCT_URL) -> Page:
    """A page fetched from the product URL."""
    return Page(url=PRODUCT_URL, final_url=final_url, html=html, status=200)


# region matches
@mark.parametrize(
    ("url", "expected"),
    [
        param(PRODUCT_URL, True, id="creator-subdomain"),
        param(PRODUCT_URL + "/", True, id="trailing-slash"),
        param(PRODUCT_URL + "?layout=profile", True, id="query"),
        param("https://gumroad.com/l/made-up-course", True, id="bare-host"),
        param("https://www.gumroad.com/l/made-up-course", True, id="www-host"),
        param("https://gum.co/xyzab", True, id="short-link"),
        param("https://gum.co/l/xyzab", True, id="short-link-with-l"),
        param("https://gum.co/", False, id="short-host-alone"),
        param("https://made-up.gumroad.com/", False, id="profile"),
        param("https://made-up.gumroad.com/l/", False, id="no-permalink"),
        param("https://gumroad.com/discover", False, id="discover"),
        param("https://notgumroad.com/l/made-up-course", False, id="lookalike-host"),
        param("https://www.udemy.com/l/made-up-course", False, id="other-site"),
    ],
)
def test_matches(url: str, expected: bool) -> None:
    """Only a ``/l/<permalink>`` page on Gumroad or a creator's subdomain, or a short link, is matched.

    **Test steps:**

    * ask whether the scraper claims each URL
    * verify only a product page or a short link is
    """
    assert Gumroad().matches(url) is expected


def test_needs_no_browser_and_is_built_in() -> None:
    """A plain fetch is served the page, and the registry ships the scraper.

    **Test steps:**

    * build the scraper and look for it among the built-in ones
    * verify it asks for no browser and is there
    """
    assert Gumroad().needs_browser is False
    assert Gumroad in BUILTIN_SCRAPERS


# endregion


# region scrape_page
@mark.parametrize("component", ["Products/Show", "Products/Profile/Show"])
def test_scrape_page_reads_the_props(component: str) -> None:
    """The address, the title and seller with their stray spaces folded, and the permalink come from the props.

    **Test steps:**

    * scrape a page carrying the props under each product component
    * verify the fields, the names' stray spaces folded
    """
    result = Gumroad().scrape_page(page(props_html(PRODUCT, component)))
    assert result.fields == {
        "url": PRODUCT_URL,
        "title": "Made-Up Course",
        "authors": [{"name": "Ann Author", "url": "https://made-up.gumroad.com/"}],
        "site_id": "xyzab",
    }


def test_scrape_page_converts_the_description_and_names_its_image_by_slot() -> None:
    """The description's HTML becomes Markdown, its embedded image a placeholder for the slot after the covers.

    **Test steps:**

    * scrape the props, whose description embeds one image
    * verify the Markdown, and that the image's link is the placeholder of the slot after the covers
    """
    description = Gumroad().scrape_page(page(props_html(PRODUCT))).description
    assert description is not None
    assert description.startswith("### What you learn")
    assert "First **paragraph**." in description
    assert "![](#image-03)" in description
    assert "inline.png" not in description


def test_scrape_page_takes_the_covers_as_uploaded_then_the_embedded_images() -> None:
    """The main cover leads, as uploaded; an image without an upload gives its rendition, an embed its poster, a
    video without one nothing; a repeat is dropped; the description's image follows.

    **Test steps:**

    * scrape the props: five covers, one of them main, one repeated, an embed and a video without a poster
    * verify the images' slots, addresses and referrers
    """
    result = Gumroad().scrape_page(page(props_html(PRODUCT)))
    assert [(image.slot, image.url, image.referrer) for image in result.images] == [
        (0, "https://cdn.example.test/two.jpg", None),
        (1, "https://cdn.example.test/one-small.jpg", None),
        (2, "https://cdn.example.test/3.jpg", None),
        (3, "https://cdn.example.test/inline.png", None),
    ]


@mark.parametrize(
    ("answers", "expected", "asked"),
    [
        param([True], "maxresdefault", 1, id="hd"),
        param([False, True], "sddefault", 2, id="no-hd"),
        param([False, False], "hqdefault", 2, id="neither"),
        param([requests.ConnectionError()], "hqdefault", 1, id="unreachable"),
    ],
)
def test_scrape_page_asks_youtube_for_a_larger_poster(
    mocker: MockerFixture, answers: list[object], expected: str, asked: int
) -> None:
    """A YouTube embed's poster is the largest YouTube has, asked largest first; the stated one when it has none
    larger or cannot be asked, and then it is not asked again.

    **Test steps:**

    * patch the request YouTube is asked with, answering per case
    * scrape a product whose one cover is a YouTube embed
    * verify the poster chosen, and which posters were asked for, in order
    """
    head = mocker.patch(
        "rehuco_agent.scraping.youtube_posters.requests.head",
        side_effect=[answer if isinstance(answer, Exception) else mocker.Mock(ok=answer) for answer in answers],
    )
    cover = {"id": "c1", "type": "oembed", "thumbnail": "https://i.ytimg.com/vi/made-UP_1/hqdefault.jpg"}
    result = Gumroad().scrape_page(page(props_html({"covers": [cover]})))
    assert [image.url for image in result.images] == [f"https://i.ytimg.com/vi/made-UP_1/{expected}.jpg"]
    assert [call.args[0] for call in head.call_args_list] == [
        f"https://i.ytimg.com/vi/made-UP_1/{name}.jpg" for name in ("maxresdefault", "sddefault")[:asked]
    ]


def test_scrape_page_keeps_the_links_of_more_images_than_the_slots_hold() -> None:
    """Covers and embedded images past slot 99: the covers are fetched, the description keeps its own links.

    **Test steps:**

    * scrape a product with a hundred covers and an image in its description
    * verify the hundred slots, and the description's link left as it was
    """
    covers = [{"id": str(n), "type": "image", "original_url": f"https://cdn.example.test/{n}.jpg"} for n in range(100)]
    product = {"covers": covers, "description_html": '<img src="https://cdn.example.test/inline.png">'}
    result = Gumroad().scrape_page(page(props_html(product)))
    assert [image.slot for image in result.images] == list(range(100))
    assert result.description == "![](https://cdn.example.test/inline.png)"


def test_scrape_page_leaves_out_what_the_props_lack() -> None:
    """A product with only a name has no authors, id, description or covers; its address is where the fetch landed,
    without the query.

    **Test steps:**

    * scrape a product with only a name, fetched from an address with a query and a fragment
    * verify the address without them, the title, and nothing else
    """
    html = props_html({"name": "Made-Up Course", "seller": {"name": ""}})
    result = Gumroad().scrape_page(page(html, PRODUCT_URL + "?layout=profile#top"))
    assert result.fields == {"url": PRODUCT_URL, "title": "Made-Up Course"}
    assert (result.description, result.images) == (None, ())


def test_scrape_page_keeps_a_seller_without_a_profile_as_a_name() -> None:
    """A seller with no profile address is a plain name.

    **Test steps:**

    * scrape a product whose seller has no profile address and whose covers are not a list
    * verify the seller is a plain name and there are no images
    """
    result = Gumroad().scrape_page(page(props_html({"seller": {"name": "Ann Author"}, "covers": "none"})))
    assert result.fields == {"url": PRODUCT_URL, "authors": ["Ann Author"]}
    assert not result.images


def test_scrape_page_falls_back_to_the_product_object() -> None:
    """With no props, the ``schema.org`` ``Product`` gives the address, title, brand, sku, summary and cover.

    **Test steps:**

    * scrape a page with only the ``Product`` object
    * verify its fields, summary and cover
    """
    result = Gumroad().scrape_page(page(ld_html()))
    assert result.fields == {
        "url": PRODUCT_URL,
        "title": "Made-Up Course",
        "authors": ["Ann Author"],
        "site_id": "xyzab",
    }
    assert result.description == "A summary."
    assert [(image.slot, image.url) for image in result.images] == [(0, "https://cdn.example.test/ld.jpg")]


def test_scrape_page_fallback_leaves_out_what_the_product_object_lacks() -> None:
    """A ``Product`` with only a sku: the address is where the fetch landed, and nothing else is guessed.

    **Test steps:**

    * scrape a page whose ``Product`` has only a sku
    * verify the landed address, the site id, and nothing else
    """
    html = '<script type="application/ld+json">{"@type": "Product", "sku": "xyzab"}</script>'
    result = Gumroad().scrape_page(page(html))
    assert result.fields == {"url": PRODUCT_URL, "site_id": "xyzab"}
    assert (result.description, result.images) == (None, ())


def test_scrape_page_falls_back_when_the_props_are_not_a_product_page() -> None:
    """Another component, broken JSON, props without a product or a non-object are passed over for the ``Product``.

    **Test steps:**

    * scrape a ``Product`` page whose props are another component's, broken, without a product, and not an object
    * verify each reads the ``Product`` object
    """
    other = props_html(PRODUCT, component="Discover/Index")
    broken = '<div id="app" data-page="{broken"></div>'
    no_product = '<div id="app" data-page="{&quot;component&quot;: &quot;Products/Show&quot;, &quot;props&quot;: []}">'
    not_an_object = '<div id="app" data-page="[1]"></div>'
    for html in (other, broken, no_product, not_an_object):
        assert Gumroad().scrape_page(page(html + ld_html())).fields["authors"] == ["Ann Author"]


def test_scrape_page_skips_what_is_not_the_product_object() -> None:
    """A broken ``ld+json``, a list and a graph's other nodes are passed over to find the product.

    **Test steps:**

    * scrape a page with a broken script, a list, and a graph holding the product among other nodes
    * verify the title comes from the product
    """
    graph = {"@graph": [{"@type": "BreadcrumbList"}, "text", {"@type": "Product", "name": "In Graph"}]}
    html = (
        '<script type="application/ld+json">{broken</script>'
        '<script type="application/ld+json">[1]</script>'
        f'<script type="application/ld+json">{json.dumps(graph)}</script>'
    )
    assert Gumroad().scrape_page(page(html)).fields["title"] == "In Graph"


def test_scrape_page_of_an_unrelated_page_is_empty() -> None:
    """A page with none of it yields an empty result, not an exception.

    **Test steps:**

    * scrape a page with neither props nor a ``Product``
    * verify no fields, no description and no images
    """
    result = Gumroad().scrape_page(page("<p>nothing</p>"))
    assert (result.fields, result.description, result.images) == ({}, None, ())


def test_scrape_page_result_passes_the_schema() -> None:
    """The result is accepted by the scrape-result schema.

    **Test steps:**

    * scrape the props page and the ``Product`` page
    * verify both results coerce against the scrape-result schema
    """
    assert ScrapeResult.coerce(Gumroad().scrape_page(page(props_html(PRODUCT))))
    assert ScrapeResult.coerce(Gumroad().scrape_page(page(ld_html())))


# endregion
