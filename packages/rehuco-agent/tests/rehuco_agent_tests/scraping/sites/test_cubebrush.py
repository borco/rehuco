"""Tests for the built-in Cubebrush scraper (#751)."""

import json
from html import escape
from typing import Final

from pytest import mark, param
from pytest_mock import MockerFixture
from rehuco_agent.scraping.registry import BUILTIN_SCRAPERS
from rehuco_agent.scraping.results import Page, ScrapeResult
from rehuco_agent.scraping.sites.cubebrush import Cubebrush

PRODUCT_URL: Final = "https://cubebrush.co/made-up/products/abc12/made-up-kit"

CDN: Final = "https://cdn.example.test"


def graph(**changes: object) -> str:
    """The page's ``application/ld+json``: a ``Product`` and the breadcrumb, the first step the seller."""
    product = {
        "@type": "Product",
        "name": "Made-Up  Kit ",
        "description": "A summary cut short...",
        "url": PRODUCT_URL,
        "image": {"@type": "ImageObject", "contentUrl": f"{CDN}/crop.png", "url": f"{CDN}/crop.png"},
    } | changes
    breadcrumb = {
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Ann  Author ", "item": "https://cubebrush.co/made-up"},
            {"@type": "ListItem", "position": 2, "name": "Made-Up Kit", "item": PRODUCT_URL},
        ],
    }
    data = {"@context": "https://schema.org", "@graph": [product, breadcrumb]}
    return f'<script type="application/ld+json">{json.dumps(data)}</script>'


def slide(number: int, source: str | None = None, poster: str | None = None, video: str | None = None) -> str:
    """One gallery slide: an image by its lightbox source, or a video by its poster, which may play an address."""
    if poster is not None:
        plays = "" if video is None else f' data-v3--product--video-cover-video-url-value="{video}"'
        return (
            f'<div class="pp-gallery-slide" id="pp-slide-{number}">'
            f'<div class="pp-gallery-video"{plays}><video controls="" poster="{poster}"></video></div></div>'
        )
    return f'<div class="pp-gallery-slide" id="pp-slide-{number}" role="button" data-cb-lightbox-src="{source}"></div>'


GALLERY: Final = (
    '<section class="pp-gallery">'
    + slide(1, f"{CDN}/cover.webp")
    + slide(2, poster=f"{CDN}/poster.webp")
    + slide(3, f"{CDN}/two.webp")
    + slide(4, f"{CDN}/cover.webp")
    + slide(5, f"{CDN}/three.webp")
    + "</section>"
)

SELLER: Final = (
    '<section class="pp-seller"><div class="dpp-seller-by">by <a href="/made-up">Ann  Author</a></div>'
    '<div class="dpp-seller-by">in <a href="/marketplace?resource=3D+assets">Props</a></div></section>'
)

BODY: Final = (
    '<section class="pp-desc"><h2 class="cb-sr">Description</h2><div class="pp-desc-body">'
    "<p>First <strong>paragraph</strong>.</p><h3>Features</h3><ul><li>One</li><li>Two</li></ul></div></section>"
    '<section class="pp-files"><h2 class="pp-files-head">You will get 2 files</h2></section>'
)

DETAILS: Final = (
    '<section class="dpt-mod is-strip"><div class="dpt-stats">'
    '<div class="dpt-stat"><div class="dpt-stat-k">Polygons</div>'
    '<div class="dpt-stat-v">1,200 <small>total</small></div></div>'
    '<div class="dpt-stat"><div class="dpt-stat-k">Rigged</div><div class="dpt-stat-v"><svg></svg>Included</div></div>'
    '<div class="dpt-stat"><div class="dpt-stat-k">Level</div><div class="dpt-stat-v">Beginner</div></div>'
    "</div></section>"
    '<section class="dpt-mod is-deep"><div class="dpt-sub">Formats</div><div class="dpt-chips">'
    '<span class="dpt-chip"><span class="ext">BLEND</span></span>'
    '<span class="dpt-chip"><span class="ext">FBX</span></span>'
    '<span class="dpt-chip"><span class="ext">BLEND</span></span></div></section>'
)


def hide(address: str, key: int = 0x2A) -> str:
    """The address as Cloudflare hides it in a link: the key, then each byte xor-ed with it, in hex."""
    return f"{key:02x}" + "".join(f"{byte ^ key:02x}" for byte in address.encode())


def product_html(*, ld: str | None = None, body: str = BODY, details: str = DETAILS, gallery: str = GALLERY) -> str:
    """A product page: its linked data, then the main element with the gallery, the seller, the title and the tabs."""
    return (
        (graph() if ld is None else ld) + '<main><div class="dpp-wrap">' + gallery + '<aside class="dpp-side">'
        f'{SELLER}<h1 class="pp-title">Made-Up  Kit</h1></aside>'
        f'<div class="dpp-main">{body}{details}</div></div></main>'
    )


def page(html: str, final_url: str = PRODUCT_URL, url: str = PRODUCT_URL) -> Page:
    """A page fetched from the product URL."""
    return Page(url=url, final_url=final_url, html=html, status=200)


# region matches
@mark.parametrize(
    ("url", "expected"),
    [
        param(PRODUCT_URL, True, id="product"),
        param(PRODUCT_URL + "/", True, id="trailing-slash"),
        param(PRODUCT_URL + "?section=comments", True, id="query"),
        param("https://cubebrush.co/made-up/products/abc12", True, id="no-slug"),
        param("https://www.cubebrush.co/made-up/products/abc12/made-up-kit", True, id="www-host"),
        param("https://cubebrush.co/made-up", False, id="seller"),
        param("https://cubebrush.co/made-up/products", False, id="no-id"),
        param("https://cubebrush.co/made-up/products/abc12/made-up-kit/extra", False, id="extra-level"),
        param("https://cubebrush.co/marketplace?resource=3D+assets", False, id="listing"),
        param("https://notcubebrush.co/made-up/products/abc12/made-up-kit", False, id="lookalike-host"),
        param("https://www.udemy.com/made-up/products/abc12/made-up-kit", False, id="other-site"),
    ],
)
def test_matches(url: str, expected: bool) -> None:
    """Only a ``/<seller>/products/<id>`` page on Cubebrush is claimed, with or without its slug.

    **Test steps:**

    * ask whether the scraper claims each URL
    * verify only a product page is
    """
    assert Cubebrush().matches(url) is expected


def test_needs_no_browser_and_is_built_in() -> None:
    """A plain fetch is served the page, and the registry ships the scraper.

    **Test steps:**

    * build the scraper and look for it among the built-in ones
    * verify it asks for no browser and is there
    """
    assert Cubebrush().needs_browser is False
    assert Cubebrush in BUILTIN_SCRAPERS


# endregion


# region fields
def test_scrape_page_reads_the_fields() -> None:
    """The title and seller with their stray spaces folded, the id, the formats once and the level are filled.

    **Test steps:**

    * scrape a page with linked data, a seller, details and formats
    * verify the fields, with no release date among them
    """
    result = Cubebrush().scrape_page(page(product_html()))
    assert result.fields == {
        "url": PRODUCT_URL,
        "title": "Made-Up Kit",
        "site_id": "abc12",
        "authors": [{"name": "Ann Author", "url": "https://cubebrush.co/made-up"}],
        "formats": ["blend", "fbx"],
        "level": ["beginner"],
    }


def test_scrape_page_passes_the_result_through_coerce() -> None:
    """The whole result is valid against the scrape-result schema.

    **Test steps:**

    * scrape a page and coerce the result
    * verify it is accepted whole, with its images and description
    """
    result = Cubebrush().scrape_page(page(product_html()))
    coerced = ScrapeResult.coerce(result)
    assert coerced.fields == result.fields
    assert coerced.images == result.images
    assert coerced.description == result.description


def test_scrape_page_takes_the_site_id_and_address_from_where_it_landed() -> None:
    """A page asked for without its slug lands on the full address, and an address the page states is its own.

    **Test steps:**

    * scrape a page whose request named no slug, with linked data that states no address
    * verify the id and the address are the landing's, its query dropped
    """
    html = product_html(ld=graph(url=None))
    result = Cubebrush().scrape_page(
        page(html, final_url=PRODUCT_URL + "?section=comments", url="https://cubebrush.co/made-up/products/abc12")
    )
    assert result.fields["url"] == PRODUCT_URL
    assert result.fields["site_id"] == "abc12"


def test_scrape_page_takes_the_site_id_from_the_request_when_the_landing_is_not_a_product() -> None:
    """An id comes from the asked address when the landing is another page; a page that names none has no id.

    **Test steps:**

    * scrape a page that landed on the seller's page, asked for by a product address
    * scrape one with neither address a product's
    * verify the first has the id and the second none
    """
    seller_page = "https://cubebrush.co/made-up"
    asked = Cubebrush().scrape_page(page(product_html(), final_url=seller_page))
    assert asked.fields["site_id"] == "abc12"
    neither = Cubebrush().scrape_page(page(product_html(), final_url=seller_page, url=seller_page))
    assert "site_id" not in neither.fields


def test_scrape_page_reads_a_page_without_linked_data() -> None:
    """The title is the page's heading and the seller its *by* link, the address where the fetch landed.

    **Test steps:**

    * scrape a page with no linked data
    * verify the title, the seller and the address
    """
    result = Cubebrush().scrape_page(page(product_html(ld=""), final_url=PRODUCT_URL + "?x=1"))
    assert result.fields["url"] == PRODUCT_URL
    assert result.fields["title"] == "Made-Up Kit"
    assert result.fields["authors"] == [{"name": "Ann Author", "url": "https://cubebrush.co/made-up"}]


def test_scrape_page_has_no_title_when_neither_the_linked_data_nor_the_page_gives_one() -> None:
    """A product with no name and no heading is still a product: its other fields are filled.

    **Test steps:**

    * scrape a page whose linked data has no name and which has no heading
    * verify there is no title but the id is
    """
    html = graph(name=None) + "<main></main>"
    result = Cubebrush().scrape_page(page(html))
    assert "title" not in result.fields
    assert result.fields["site_id"] == "abc12"


@mark.parametrize(
    "steps",
    [
        param("not a list", id="not-a-list"),
        param([], id="no-steps"),
        param(["not a step"], id="not-a-step"),
        param([{"name": "", "item": "https://cubebrush.co/made-up"}], id="no-name"),
        param([{"name": "Ann Author"}], id="no-address"),
    ],
)
def test_scrape_page_falls_back_to_the_by_link_when_the_breadcrumb_names_no_seller(steps: object) -> None:
    """A breadcrumb with no usable first step leaves the seller to the page's *by* link.

    **Test steps:**

    * scrape a page whose breadcrumb is unusable, in each way
    * verify the seller is the *by* link's
    """
    data = {"@graph": [{"@type": "BreadcrumbList", "itemListElement": steps}]}
    ld = f'<script type="application/ld+json">{json.dumps(data)}</script>'
    result = Cubebrush().scrape_page(page(product_html(ld=ld)))
    assert result.fields["authors"] == [{"name": "Ann Author", "url": "https://cubebrush.co/made-up"}]


@mark.parametrize(
    "seller",
    [
        param("", id="no-link"),
        param('<div class="dpp-seller-by">by <a href="/made-up"> </a></div>', id="no-name"),
    ],
)
def test_scrape_page_has_no_author_when_the_page_names_no_seller(seller: str) -> None:
    """A page with no breadcrumb and no readable *by* link has no author.

    **Test steps:**

    * scrape a page with no linked data and a seller block that names no one
    * verify there are no authors
    """
    html = product_html(ld="").replace('<div class="dpp-seller-by">by <a href="/made-up">Ann  Author</a></div>', seller)
    html = html.replace('<div class="dpp-seller-by">in <a href="/marketplace?resource=3D+assets">Props</a></div>', "")
    assert "authors" not in Cubebrush().scrape_page(page(html)).fields


@mark.parametrize(
    ("stated", "expected"),
    [
        param("2026-03-04T10:00:00Z", "2026-03-04", id="stated"),
        param("", None, id="empty"),
        param(None, None, id="absent"),
    ],
)
def test_scrape_page_reads_a_release_date_only_when_the_page_states_one(
    stated: str | None, expected: str | None
) -> None:
    """The ``Product``'s ``datePublished`` is the release date, as a day; the page states none otherwise.

    **Test steps:**

    * scrape a page whose product states a date, an empty one and none
    * verify the day, and no ``released`` for the others
    """
    result = Cubebrush().scrape_page(page(product_html(ld=graph(datePublished=stated))))
    assert result.fields.get("released") == expected


def test_scrape_page_reads_the_linked_data_whatever_its_shape() -> None:
    """A script that is not JSON, one that is not an object and an object that is not a product are passed over.

    **Test steps:**

    * scrape a page whose scripts are broken, a list and a bare object, then the real one
    * verify the product is found
    """
    scripts = (
        '<script type="application/ld+json">{not json</script><script type="application/ld+json"></script>'
        '<script type="application/ld+json">[1, 2]</script>'
        '<script type="application/ld+json">{"@type": "Organization"}</script>'
    )
    result = Cubebrush().scrape_page(page(product_html(ld=scripts + graph())))
    assert result.fields["title"] == "Made-Up Kit"


def test_scrape_page_leaves_a_level_the_schema_has_no_word_for() -> None:
    """A *Level* statistic outside the schema's levels fills nothing, and stays in the description.

    **Test steps:**

    * scrape a page whose level is *Master*
    * verify there is no level field and the statistic is in the description
    """
    result = Cubebrush().scrape_page(page(product_html(details=DETAILS.replace("Beginner", "Master"))))
    assert "level" not in result.fields
    assert result.description is not None
    assert "- **Level:** Master" in result.description


def test_scrape_page_returns_nothing_for_a_page_that_is_no_product() -> None:
    """An id that names no product is answered with the seller's page, which yields an empty result.

    **Test steps:**

    * scrape a page with no product and no heading
    * verify the result is empty
    """
    result = Cubebrush().scrape_page(page("<main><h1>Ann Author</h1><p>Store</p></main>"))
    assert result == ScrapeResult(fields={}, description=None, images=())


# endregion


# region description
def test_scrape_page_converts_the_description_and_lists_the_details() -> None:
    """The page's own text becomes Markdown, then the statistics and chips follow as a headed list.

    **Test steps:**

    * scrape a page with a description, a statistics strip and a formats group
    * verify the text, the details list, and that the file count and the linked data's summary are absent
    """
    result = Cubebrush().scrape_page(page(product_html()))
    assert result.description == (
        "First **paragraph**.\n\n### Features\n\n* One\n* Two\n\n"
        "## Product details\n\n"
        "- **Polygons:** 1,200 total\n"
        "- **Rigged:** Included\n"
        "- **Level:** Beginner\n"
        "- **Formats:** BLEND, FBX, BLEND"
    )


def test_scrape_page_has_no_details_heading_without_details() -> None:
    """A page with no statistics and no chips keeps only its text.

    **Test steps:**

    * scrape a page with a description and no details
    * verify the description is the text alone
    """
    result = Cubebrush().scrape_page(page(product_html(details="")))
    assert result.description == "First **paragraph**.\n\n### Features\n\n* One\n* Two"


def test_scrape_page_has_only_the_details_without_a_description_text() -> None:
    """A page with no description body still lists its details, and one with neither has no description.

    **Test steps:**

    * scrape a page with details and no body, then one with neither
    * verify the first has the list alone and the second none
    """
    only_details = Cubebrush().scrape_page(page(product_html(body="")))
    assert only_details.description is not None
    assert only_details.description.startswith("## Product details")
    neither = Cubebrush().scrape_page(page(product_html(body="", details="")))
    assert neither.description is None


def test_scrape_page_puts_back_the_addresses_the_site_hides() -> None:
    """A link Cloudflare made of an address is the address again; a link whose hex is not one is left as it is.

    **Test steps:**

    * scrape a description with a hidden address, a hex that is odd, one that is empty and one that is not UTF-8
    * verify the address is in the text, and the odd and the undecodable keep their link
    """
    body = (
        '<div class="pp-desc-body"><p>Write to '
        f'<a href="/cdn-cgi/l/email-protection#{hide("ann@made-up.test")}">[email&#160;protected]</a></p>'
        '<p><a href="/cdn-cgi/l/email-protection#zz">odd</a><a href="/cdn-cgi/l/email-protection#">none</a> '
        f'<a href="/cdn-cgi/l/email-protection#00ff">bad</a></p></div>'
    )
    result = Cubebrush().scrape_page(page(product_html(body=body, details="")))
    assert result.description is not None
    assert "Write to ann@made-up.test" in result.description
    assert "[odd](/cdn-cgi/l/email-protection#zz)" in result.description
    assert "[bad](/cdn-cgi/l/email-protection#00ff)" in result.description


@mark.parametrize(
    "details",
    [
        param(
            '<section class="dpt-mod"><div class="dpt-stat"><div class="dpt-stat-k">Lonely</div></div>'
            '<div class="dpt-stat"><div class="dpt-stat-v">value only</div></div>'
            '<div class="dpt-stat"><div class="dpt-stat-k"> </div><div class="dpt-stat-v">No key</div></div></section>',
            id="stat-missing-a-half",
        ),
        param(
            '<section class="dpt-mod"><div class="dpt-sub">Previews · 2 images</div>'
            '<div class="dpt-sheet"><button></button></div></section>',
            id="sub-without-chips",
        ),
        param(
            '<section class="dpt-mod"><div class="dpt-sub">Formats</div><div class="dpt-chips">'
            '<span class="dpt-chip"> </span></div></section>',
            id="empty-chips",
        ),
    ],
)
def test_scrape_page_skips_details_with_nothing_to_say(details: str) -> None:
    """A statistic with half of itself missing, a sub-heading over no chips and chips with no text add no list.

    **Test steps:**

    * scrape a page whose details are each of those
    * verify the description has no details heading and no formats are filled
    """
    result = Cubebrush().scrape_page(page(product_html(details=details)))
    assert result.description is not None
    assert "Product details" not in result.description
    assert "formats" not in result.fields


def test_scrape_page_keeps_chips_that_name_no_extension_out_of_the_formats() -> None:
    """A chip group is listed whatever it holds, but only the chips that name a file extension are formats.

    **Test steps:**

    * scrape a page with a *Software* group of plain chips and a formats group with an empty extension chip
    * verify both groups are listed and only the named extension is a format
    """
    details = (
        '<section class="dpt-mod"><div class="dpt-sub">Software</div><div class="dpt-chips">'
        '<span class="dpt-chip">Blender</span><span class="dpt-chip">Maya</span></div>'
        '<div class="dpt-sub">Formats</div><div class="dpt-chips"><span class="dpt-chip"><span class="ext"> </span>'
        'Plain</span><span class="dpt-chip"><span class="ext">OBJ</span></span></div></section>'
    )
    result = Cubebrush().scrape_page(page(product_html(details=details)))
    assert result.fields["formats"] == ["obj"]
    assert result.description is not None
    assert result.description.endswith("- **Software:** Blender, Maya\n- **Formats:** Plain, OBJ")


# endregion


# region images
def test_scrape_page_downloads_every_gallery_image_in_page_order() -> None:
    """The gallery's images, a video by its poster, each once and the first the cover, are downloaded as given.

    **Test steps:**

    * scrape a page whose gallery repeats an image and has a video slide
    * verify the slots follow the page and the repeat is dropped
    """
    result = Cubebrush().scrape_page(page(product_html()))
    assert [(image.slot, image.url, image.referrer) for image in result.images] == [
        (0, f"{CDN}/cover.webp", None),
        (1, f"{CDN}/poster.webp", None),
        (2, f"{CDN}/two.webp", None),
        (3, f"{CDN}/three.webp", None),
    ]


def test_scrape_page_resolves_a_relative_image_and_stops_at_the_last_slot() -> None:
    """A relative address is made absolute, and a gallery of more than the hundred slots keeps the first hundred.

    **Test steps:**

    * scrape a page whose gallery has a relative address, and one with 120 images
    * verify the first is absolute and the second has 100 images
    """
    relative = "<section>" + slide(1, "/cover/one.webp") + "</section>"
    one = Cubebrush().scrape_page(page(product_html(gallery=relative)))
    assert [image.url for image in one.images] == ["https://cubebrush.co/cover/one.webp"]
    many = "<section>" + "".join(slide(number, f"{CDN}/{number}.webp") for number in range(120)) + "</section>"
    assert len(Cubebrush().scrape_page(page(product_html(gallery=many))).images) == 100


@mark.parametrize(
    ("head", "expected"),
    [
        param(f'<meta property="og:image" content="{escape(CDN)}/share.png">', f"{CDN}/share.png", id="share-image"),
        param("", f"{CDN}/crop.png", id="linked-data-image-object"),
        param("", f"{CDN}/plain.png", id="linked-data-image-address"),
        param("", None, id="none"),
    ],
)
def test_scrape_page_falls_back_to_a_single_image_without_a_gallery(head: str, expected: str | None) -> None:
    """A page with no gallery has its share image, else its linked data's, and none when it has neither.

    **Test steps:**

    * scrape a page with no gallery, with each of those
    * verify the one image, or none
    """
    ld = graph(image=f"{CDN}/plain.png") if expected == f"{CDN}/plain.png" else graph()
    ld = graph(image=None) if expected is None else ld
    result = Cubebrush().scrape_page(page(head + product_html(ld=ld, gallery="")))
    assert [image.url for image in result.images] == ([expected] if expected else [])


def test_scrape_page_skips_a_slide_with_no_image() -> None:
    """A slide with neither a lightbox source nor a poster adds nothing.

    **Test steps:**

    * scrape a page whose gallery has an empty slide and a video with no poster
    * verify only the image slide is downloaded
    """
    gallery = (
        '<section><div class="pp-gallery-slide"></div>'
        '<div class="pp-gallery-slide"><video controls=""></video></div>' + slide(3, f"{CDN}/one.webp") + "</section>"
    )
    result = Cubebrush().scrape_page(page(product_html(gallery=gallery)))
    assert [image.url for image in result.images] == [f"{CDN}/one.webp"]


def test_scrape_page_adds_the_poster_of_a_youtube_slide_after_the_cover(mocker: MockerFixture) -> None:
    """A slide that plays a YouTube video gives its own poster, the cover at its full rendition, then the largest
    poster YouTube has for the video.

    **Test steps:**

    * patch the request YouTube is asked with, to have no 1280x720 poster and a 640x480 one
    * scrape a page whose first slide plays a YouTube video over the cover's 960-pixel rendition
    * verify the cover's full rendition leads, the video's poster follows, then the next slide
    """
    head = mocker.patch(
        "rehuco_agent.scraping.youtube_posters.requests.head",
        side_effect=[mocker.Mock(ok=False), mocker.Mock(ok=True)],
    )
    gallery = (
        "<section>"
        + slide(1, poster=f"{CDN}/cover/image/12/webp_big_abc.webp", video="https://youtu.be/made-UP_1?si=x")
        + slide(2, f"{CDN}/product_image/image/34/webp_big_def.webp")
        + "</section>"
    )
    result = Cubebrush().scrape_page(page(product_html(gallery=gallery)))
    assert [(image.slot, image.url) for image in result.images] == [
        (0, f"{CDN}/cover/image/12/webp_retina_big_abc.webp"),
        (1, "https://i.ytimg.com/vi/made-UP_1/sddefault.jpg"),
        (2, f"{CDN}/product_image/image/34/webp_big_def.webp"),
    ]
    assert head.call_count == 2


def test_scrape_page_asks_youtube_nothing_about_a_video_from_elsewhere(mocker: MockerFixture) -> None:
    """A slide that plays a video YouTube does not host gives only its own poster.

    **Test steps:**

    * patch the request YouTube is asked with
    * scrape a page whose slide plays a video from another host
    * verify the slide's poster is the one image, and YouTube was not asked
    """
    head = mocker.patch("rehuco_agent.scraping.youtube_posters.requests.head")
    gallery = "<section>" + slide(1, poster=f"{CDN}/poster.webp", video="https://video.example.test/1") + "</section>"
    result = Cubebrush().scrape_page(page(product_html(gallery=gallery)))
    assert [image.url for image in result.images] == [f"{CDN}/poster.webp"]
    head.assert_not_called()


@mark.parametrize(
    ("style", "gallery", "expected"),
    [
        param(
            f"background:#0e1320 url(&quot;{CDN}/banner.webp&quot;) center/contain no-repeat",
            "<section>" + slide(1, f"{CDN}/one.webp") + "</section>",
            [f"{CDN}/one.webp", f"{CDN}/banner.webp"],
            id="after-the-gallery",
        ),
        param(
            f"background:#0e1320 url(&quot;{CDN}/cover/image/12/webp_big_abc.webp&quot;) center/contain no-repeat",
            "<section>" + slide(1, f"{CDN}/cover/image/12/webp_retina_big_abc.webp") + "</section>",
            [f"{CDN}/cover/image/12/webp_retina_big_abc.webp"],
            id="the-cover-again",
        ),
        param(f"background:url({CDN}/banner.webp)", "", [f"{CDN}/banner.webp"], id="no-gallery"),
        param(
            "background:#0e1320",
            "<section>" + slide(1, f"{CDN}/one.webp") + "</section>",
            [f"{CDN}/one.webp"],
            id="no-image",
        ),
    ],
)
def test_scrape_page_downloads_the_banner_a_course_page_opens_with(
    style: str, gallery: str, expected: list[str]
) -> None:
    """A course page's banner follows the gallery's images, at the cover's full rendition, unless the gallery has
    given the same image or the banner shows none.

    **Test steps:**

    * scrape a page with a banner before its gallery, per case
    * verify the images, in order
    """
    banner = f'<div class="op-stage"><div class="op-screen" style="{style}"></div></div>'
    result = Cubebrush().scrape_page(page(banner + product_html(gallery=gallery)))
    assert [image.url for image in result.images] == expected


# endregion
