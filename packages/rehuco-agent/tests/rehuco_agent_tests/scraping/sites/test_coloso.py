"""Tests for the built-in Coloso scraper (#750)."""

import json
from typing import Final

from pytest import mark, param
from pytest_mock import MockerFixture
from rehuco_agent.scraping.registry import BUILTIN_SCRAPERS
from rehuco_agent.scraping.results import Page, ScrapeResult
from rehuco_agent.scraping.sites.coloso import Coloso

CLASS_URL: Final = "https://coloso.global/en/products/animator-annauthor-us"

COURSE_ID: Final = 42

COURSE: Final = {
    "id": COURSE_ID,
    "publicTitle": "Made-Up Class",
    "publicDescription": "Animator, Ann Author",
    "qualification": "Basic,Advanced",
    "runningTime": "95",
    "creators": [{"publicName": "Ann  Author", "job": "Animator"}, {"publicName": "Bo Builder"}],
    "extras": {"audio": "Ko", "captions": "Ko,En,ZhTw"},
}

SLIM_COURSE: Final = {"id": COURSE_ID, "publicTitle": "A slimmer copy"}

SHARE_CARD: Final = "https://img.example.test/cards/42.jpg"


def flight(*rows: object) -> str:
    """The scripts handing a browser the page's flight data, a row per value, split over two pushes.

    :param rows: the rows' values; a string is written as it is, as a row of text.
    :returns: the scripts.
    """
    lines = [f"{index:x}:{row if isinstance(row, str) else json.dumps(row)}" for index, row in enumerate(rows)]
    data = "\n".join(lines) + "\n"
    half = len(data) // 2
    return "".join(
        f"<script>self.__next_f.push([1,{json.dumps(piece)}])</script>" for piece in (data[:half], data[half:])
    )


def block(code: str, inner: str) -> str:
    """A composer block.

    :param code: its layout code.
    :param inner: its markup.
    :returns: the block.
    """
    return f'<section class="fc-block fc-layout-{code}"><div class="container">{inner}</div></section>'


def title(label: str | None, *texts: str, size: str = "fc-h2-text") -> str:
    """A title block's texts: its label, and its headline and any text after it.

    :param label: the label, set in the small heading size, or `None` for none.
    :param texts: the headline, in ``size``, then texts in body size.
    :param size: the headline's style.
    :returns: the markup.
    """
    parts = [f'<p class="container__text-sub-content fc-h5-text">{label}</p>'] if label is not None else []
    styles = [size] + ["fc-content-text"] * (len(texts) - 1)
    parts += [f'<p class="container__text-content {style}">{text}</p>' for style, text in zip(styles, texts)]
    return "".join(parts)


def cards(*inner: str) -> str:
    """A grid of cards.

    :param inner: each card's markup.
    :returns: the grid.
    """
    return "".join(f'<div class="fc-card">{card}</div>' for card in inner)


COMPOSER: Final = "".join(
    [
        block("101", title("Class Preview", "See it first")),
        block("307", '<video src="preview.mp4"></video><p>Chapter 1. The preview</p>'),
        block("206", "<p>More of the preview.</p>"),
        block("899", '<a id="intro"></a>'),
        block("101", title("Intro", "Meet <b>the</b> class", "It teaches <a href='/en/tools'>posing</a>.")),
        block("101", '<p class="container__text-sub-content fc-content-text">Thai subtitles come later.</p>'),
        block("101", title(None, "Part 1. Blocking", size="fc-h5-text")),
        block(
            "206",
            '<h3>Shapes<br>first</h3><p>Block the shapes.</p><p><a href="/big.jpg"><img src="blocking.jpg"></a></p>'
            '<a class="btn" href="/buy">Buy</a>',
        ),
        block("101", '<p class="container__text-sub-content fc-h5-text">Part 2. Posing</p>'),
        block("206", "<p>Pose it.</p>"),
        block("101", ""),
        block("101", title(None, "*These pictures are examples.", size="fc-content-text")),
        block("211", cards('<p class="card__title">Rigging</p><img src="a.jpg">', '<p class="card__title">Posing</p>')),
        block("003", ""),
        block("211", cards('<p class="card__title">Timing</p>')),
        block("104", title("Class Perks", "A Gift from Ann", "Why take this class.")),
        block(
            "204",
            cards(
                '<div class="fc-card__text"><h3>Brushes</h3><p>A brush pack.</p></div>',
                '<div class="fc-card__text"><p>A card with no title.</p></div>',
                '<div class="fc-card__text"><h3></h3></div>',
            ),
        ),
        block("101", title("Portfolio", "Ann's Work")),
        block("302", '<iframe src="https://video.example.test/0"></iframe>'),
        block("211", cards('<video src="show.mp4"></video><p class="card__title">A live show</p>')),
        block("101", title("Gallery", "Ann's Pictures")),
        block("201", '<a href="/big.jpg"><img src="big.jpg"></a>'),
        block("211", cards('<img src="work.jpg">')),
        block("302", '<iframe src="https://video.example.test/1"></iframe>'),
        block("101", title(None, "Curriculum<br><span>What you'll make</span>")),
        block("002", "<p>SECTION 01</p>"),
        block(
            "214",
            cards(
                '<p class="card__title">Lesson 1</p><p>Intro line<br> More line<br>- A point<br>1) First step</p>',
                '<p class="card__title">Lesson 2</p>'
                '<ul><li class="list__item--bullet">Bulleted</li><li class="list__item"> </li>'
                '<li class="list__item">Plain item</li></ul>',
            ),
        ),
        block("101", title(None, "Part 03. Motion<br>Plan the motion.", size="fc-content-text")),
        block("211", cards('<img src="motion.jpg">')),
        block("102", title("Good to Know", "Bring a tablet.", size="fc-content-text")),
        block("103", title("Interview", "Meet Ann")),
        block("102", title(None, "Question.01<br>How did you start?<br>As a child?", size="fc-content-text")),
        block("206", "<p>I drew a lot.</p>"),
        block("101", title("Reviews", "What Students Say")),
        block("206", "<p>A student's praise.</p>"),
        block("403", "<p>4.9 out of 5</p>"),
        block("206", "<p>More praise.</p>"),
        block("211", cards('<p class="card__title">Five stars</p>')),
        block("909", "<p>Sale ends soon!</p>"),
        block("101", title(None, "Recommended Classes<br>Picked for you", size="fc-content-text")),
    ]
)

PAGE_SECTIONS: Final = """
<section>
  <p class="typo-subtitle1">Instructor</p>
  <h2 class="typo-headline2">Meet the Teacher</h2>
  <p class="typo-body1">Ann teaches animation.</p>
  <h4>Ann  Author<br>Animator</h4>
  <p class="typo-title3">Career</p>
  <p class="typo-body1">Studio A
Studio B</p>
  <p class="typo-body1 invisible">Studio A Studio B</p>
  <span class="typo-caption1">A lone label</span>
</section>
<section class="catalog-curriculum">
  <p class="typo-subtitle1">Curriculum</p>
  <h2 class="typo-headline2">The Lessons</h2>
  <p class="typo-body2 catalog-curriculum__notice">Dates may change.</p>
  <ul class="catalog-curriculum__list">
    <li>
      <div class="curriculum__title"><span>Section 02</span><h6>Polish</h6></div>
      <div class="curriculum__info-desc"><span class="typo-body1">Lesson A</span>
- First point
- Second point</div>
      <div class="curriculum__info-desc"><span>Lesson B</span></div>
      <div class="curriculum__info-desc"> </div>
    </li>
    <li><div class="curriculum__info-desc">Untitled lesson text</div></li>
  </ul>
</section>
<section>
  <p class="typo-title2">Required Tools</p>
  <p class="typo-caption1">Software</p>
  <p class="typo-body1">Blender</p>
  <p class="typo-caption1"> </p>
  <p class="typo-caption1">Hardware</p>
  <p class="typo-caption1">Notes</p>
  <p class="typo-title2">Tablet</p>
</section>
<section data-testid="intl.product.review.section"><p class="typo-body1">A review.</p></section>
<section><div class="catalog-curation"><p class="typo-headline2">Recommended</p></div></section>
"""

CLASS_HTML: Final = f"""
<html><head><meta property="og:image" content="{SHARE_CARD}"></head><body>
<section class="catalog" data-course-id="{COURSE_ID}">
  <nav class="catalog-category">
    <a href="/en/categories/1">3D</a><a href="/en/categories/2">Character_Animation</a>
  </nav>
  <h1 data-testid="intl.product.cover.title">Made-Up  Class</h1>
  <div class="catalog-cover__image"><img src="https://img.example.test/banners/42.jpg"></div>
  <div data-testid="intl.product.cover.keyword-list">
    <a>Blender</a><a>AudioKOR</a><a>SubENG</a><a>3d</a><a> </a>
  </div>
  <div data-testid="intl.product.content.body">
    <div><template id="B:1"></template><p>Loading the class...</p><!--/$--></div>
    <template id="B:2"></template><!--/$-->
  </div>
</section>
<div hidden id="S:2">{PAGE_SECTIONS}</div>
<div hidden id="S:1"><div><template id="P:3"></template></div></div>
<div hidden id="S:3">{COMPOSER}</div>
<div hidden id="S:9"><p>A section with no place.</p></div>
<script>window.other = 1;</script>
<script>self.__next_f.push([1,"broken \\x"])</script>
{flight(["$", "main", None, {"course": SLIM_COURSE}], "T1a,some text", "{broken", {"courses": [COURSE]})}
</body></html>
"""

HARD_BREAK: Final = "  "
"""The two spaces ending a line before a hard break, kept out of the text below where an editor would strip them."""

CLASS_DESCRIPTION: Final = f"""## Intro: Meet the class

It teaches [posing](https://coloso.global/en/tools).

Thai subtitles come later.

### Part 1. Blocking

**Shapes first**

Block the shapes.

### Part 2. Posing

Pose it.

* Rigging
* Posing
* Timing

## Class Perks: A Gift from Ann

Why take this class.

### Brushes

A brush pack.

A card with no title.

## Curriculum: What you'll make

### SECTION 01

* **Lesson 1**

  Intro line{HARD_BREAK}
  More line
  * A point
  1) First step

* **Lesson 2**

  * Bulleted
  Plain item

## Part 03. Motion

Plan the motion.

## Good to Know

Bring a tablet.

## Interview: Meet Ann

### Question.01: How did you start?

As a child?

I drew a lot.

## Instructor: Meet the Teacher

Ann teaches animation.

## Ann Author Animator

### Career

Studio A{HARD_BREAK}
Studio B

A lone label

## Curriculum: The Lessons

### Section 02: Polish

* **Lesson A**

  * First point
  * Second point

* **Lesson B**

Untitled lesson text

## Required Tools

Software

Blender

Hardware"""


def scrape(html: str, url: str = CLASS_URL) -> ScrapeResult:
    """Run the scraper over ``html`` as the page fetched from ``url``.

    :param html: the page's source.
    :param url: the page's address.
    :returns: the scraper's result.
    """
    return Coloso().scrape_page(Page(url=url, final_url=url, html=html, status=200))


def bare_page(course: dict[str, object], head: str = "", body: str = "") -> str:
    """A page holding only a class object and what is given.

    :param course: the class object, whose ``id`` the page names.
    :param head: markup for the page's head.
    :param body: markup for the page's class section.
    :returns: the page.
    """
    return (
        f'<html><head>{head}</head><body><section class="catalog" data-course-id="{course["id"]}">{body}</section>'
        f"{flight(course)}</body></html>"
    )


def bare_fields(**course: object) -> dict[str, object]:
    """The fields scraped from a page holding only a class object.

    :param course: the class object's keys other than its id and title.
    :returns: the fields.
    """
    return dict(scrape(bare_page({"id": COURSE_ID, "publicTitle": "Made-Up Class"} | course)).fields)


# region Coloso tests


@mark.parametrize(
    "url, expected",
    [
        param(CLASS_URL, True, id="class"),
        param("https://coloso.global/es/products/animator-annauthor-us", True, id="another language"),
        param("https://coloso.global/zh-TW/products/animator-annauthor-us/?utm=x", True, id="regional, slash, query"),
        param("https://www.coloso.global/products/animator-annauthor-us", True, id="www, no language"),
        param("https://coloso.global/en/categories/3d", False, id="category"),
        param("https://coloso.global/en", False, id="home"),
        param("https://coloso.global/en/products/animator-annauthor-us/reviews", False, id="sub-page"),
        param("https://coloso.co.kr/products/animator-annauthor", False, id="Korean site"),
        param("https://coloso.jp/products/animator-annauthor", False, id="Japanese site"),
        param("https://www.udemy.com/en/products/animator-annauthor-us", False, id="another site"),
    ],
)
def test_matches_class_pages_only(url: str, expected: bool) -> None:
    """
    Test that only a class page's address on the global site is matched.

    **Test steps:**

    * ask the scraper about the address
    * verify the answer
    """
    assert Coloso().matches(url) is expected


def test_is_built_in_and_fetched_plainly() -> None:
    """
    Test that the scraper ships with the app and needs no browser.

    **Test steps:**

    * look the scraper up among the built-ins
    * verify it asks for no browser and names its site
    """
    assert Coloso in BUILTIN_SCRAPERS
    assert Coloso.needs_browser is False
    assert Coloso.publisher == Coloso.site_name == "Coloso"


def test_reads_the_fields() -> None:
    """
    Test that the fields come from the richest class object and the page's own title and chips.

    **Test steps:**

    * scrape a page whose flight data holds a slimmer copy of the class object, text rows and broken pieces
    * verify every field, the language tags after the chips and no language chip
    """
    assert scrape(CLASS_HTML).fields == {
        "title": "Made-Up Class",
        "site_id": "animator-annauthor-us",
        "authors": ["Ann Author", "Bo Builder"],
        "level": ["beginner", "intermediate"],
        "advertised_duration": 5700,
        "advertised_tags": ["3d", "character animation", "blender", "korean", "english subtitles"],
    }


def test_downloads_the_banner_then_the_share_card() -> None:
    """
    Test that a page embedding no YouTube video gives its banner, then its share card, and no other picture.

    **Test steps:**

    * scrape a page with a banner, a share card, videos from another host and pictures in its text
    * verify the banner at slot 0 and the share card at slot 1
    """
    images = scrape(CLASS_HTML).images

    assert [(image.slot, image.url, image.referrer) for image in images] == [
        (0, "https://img.example.test/banners/42.jpg", None),
        (1, SHARE_CARD, None),
    ]


def test_downloads_the_first_youtube_poster_before_the_banner(mocker: MockerFixture) -> None:
    """
    Test that the first YouTube video the page embeds gives its largest poster, ahead of the banner and the card.

    **Test steps:**

    * patch the request YouTube is asked with, to have the 1280x720 poster
    * scrape a page with a banner, a share card, a video from another host and two YouTube videos
    * verify the first video's poster at slot 0, the banner at slot 1, the share card at slot 2
    * verify YouTube was asked once
    """
    head = mocker.patch("rehuco_agent.scraping.youtube_posters.requests.head", return_value=mocker.Mock(ok=True))
    body = (
        '<div class="catalog-cover__image"><img src="https://img.example.test/banner.jpg"></div>'
        '<iframe src="https://video.example.test/0"></iframe>'
        '<iframe src="//www.youtube-nocookie.com/embed/made-UP_1"></iframe>'
        '<iframe src="https://www.youtube.com/embed/made-UP_2"></iframe>'
    )

    images = scrape(bare_page(dict(COURSE), f'<meta property="og:image" content="{SHARE_CARD}">', body)).images

    assert [(image.slot, image.url) for image in images] == [
        (0, "https://i.ytimg.com/vi/made-UP_1/maxresdefault.jpg"),
        (1, "https://img.example.test/banner.jpg"),
        (2, SHARE_CARD),
    ]
    head.assert_called_once()


@mark.parametrize(
    "head, body, expected",
    [
        param(
            '<meta property="og:image" content="https://cdn.coloso.global/default.png">',
            '<div class="catalog-cover__image"><img src="https://img.example.test/banner.jpg"></div>',
            ["https://img.example.test/banner.jpg"],
            id="default card, banner",
        ),
        param(
            '<meta property="og:image" content="">',
            '<div class="catalog-cover__image"><img src=""></div>',
            [],
            id="empty card, empty banner",
        ),
        param("", "", [], id="neither"),
    ],
)
def test_leaves_out_the_default_share_card(head: str, body: str, expected: list[str]) -> None:
    """
    Test that a page sharing the site's default card gives only its banner, and one with neither no image.

    **Test steps:**

    * scrape a page with the given card and banner
    * verify the images downloaded
    """
    images = scrape(bare_page(dict(COURSE), head, body)).images

    assert [image.url for image in images] == expected


def test_lays_the_description_out_in_page_order() -> None:
    """
    Test the whole description: what is kept, in which order and shape, and what is left out.

    **Test steps:**

    * scrape a page whose sections are streamed out of order, with every kind of block seen
    * verify the description exactly: no loading text, preview, footnote, portfolio, reviews, promotion,
      recommendations, picture, button or hidden copy
    """
    assert scrape(CLASS_HTML).description == CLASS_DESCRIPTION


def test_result_passes_the_schema() -> None:
    """
    Test that the whole result is accepted by the scrape-result schema.

    **Test steps:**

    * scrape a full class page
    * pass the result through the validation every scrape goes through
    * verify nothing is rejected or changed
    """
    result = scrape(CLASS_HTML)

    assert ScrapeResult.coerce(result) == result


@mark.parametrize(
    "html",
    [
        param("<h1>Something else</h1>", id="no class section"),
        param('<section class="catalog" data-course-id="">', id="no id"),
        param(bare_page({"id": 7, "publicTitle": "Another class"}).replace('"7"', '"42"'), id="no such object"),
        param(bare_page({"id": COURSE_ID, "name": "No title"}), id="not a class object"),
    ],
)
def test_page_without_a_class_yields_nothing(html: str) -> None:
    """
    Test that a page whose flight data holds no class object it names gives an empty result.

    **Test steps:**

    * scrape the page
    * verify no field, description or image
    """
    assert scrape(html) == ScrapeResult(fields={}, description=None, images=())


def test_bare_class_object() -> None:
    """
    Test that what a page does not state is left out, not guessed.

    **Test steps:**

    * scrape a page holding a class object with only its title, redirected to an address without a slug
    * verify the object's title is the only field, with no description or image
    """
    html = bare_page({"id": COURSE_ID, "publicTitle": "Made-Up  Class"})

    assert scrape(html, "https://coloso.global/en") == ScrapeResult(
        fields={"title": "Made-Up Class"}, description=None, images=()
    )


@mark.parametrize(
    "course, expected",
    [
        param({"creators": [], "instructor": "Cy  Coder"}, ["Cy Coder"], id="instructor"),
        param({"creators": "none", "publicDescription": "Illustrator, Di Drawer"}, ["Di Drawer"], id="description"),
        param({"creators": [{"publicName": " "}], "publicDescription": "No comma"}, None, id="none"),
    ],
)
def test_authors_fall_back(course: dict[str, object], expected: list[str] | None) -> None:
    """
    Test that an older class's instructor comes from its ``instructor``, or else its description line.

    **Test steps:**

    * scrape a class object without creators
    * verify the authors
    """
    assert bare_fields(**course).get("authors") == expected


@mark.parametrize(
    "qualification, expected",
    [
        param("Beginner", ["beginner"], id="beginner"),
        param("Beginner,Basic", ["beginner"], id="both lowest"),
        param("Basic, Advanced", ["beginner", "intermediate"], id="basic to advanced"),
        param("Advanced,Pro", ["intermediate", "advanced"], id="advanced to pro"),
        param("Pro,Expert", ["advanced"], id="unknown tier"),
        param("Expert", None, id="only unknown"),
        param(None, None, id="none"),
    ],
)
def test_reads_the_level(qualification: str | None, expected: list[str] | None) -> None:
    """
    Test that the class object's tiers are read as the zh-TW page names them.

    **Test steps:**

    * scrape a class object with the qualification
    * verify the levels
    """
    assert bare_fields(qualification=qualification).get("level") == expected


@mark.parametrize(
    "running_time, expected",
    [
        param("95", 5700, id="text"),
        param(95, 5700, id="number"),
        param("", None, id="empty"),
        param(None, None, id="null"),
        param("0", None, id="zero"),
        param(True, None, id="boolean"),
        param("1h", None, id="not minutes"),
    ],
)
def test_reads_the_duration(running_time: object, expected: int | None) -> None:
    """
    Test that the running time, in minutes, is the advertised duration, and anything else none.

    **Test steps:**

    * scrape a class object with the running time
    * verify the duration in seconds
    """
    assert bare_fields(runningTime=running_time).get("advertised_duration") == expected


@mark.parametrize(
    "extras, expected",
    [
        param({"audio": "Ko", "captions": "Ko,En,ZhTw"}, ["korean", "english subtitles"], id="korean"),
        param({"audio": "ZhCmn", "captions": "ZhTw, En"}, ["chinese", "english subtitles"], id="mandarin"),
        param({"audio": "Ja", "captions": "Ja,ZhTw"}, ["japanese"], id="no english subtitles"),
        param({"audio": "Ja", "captions": None}, ["japanese"], id="no subtitles"),
        param({"audio": "En", "captions": "En,Ko"}, None, id="english"),
        param({"audio": "Xx", "captions": "Ko"}, None, id="unknown language"),
        param({"audio": "Xx", "captions": "En"}, ["english subtitles"], id="unknown language, english subtitles"),
        param({"audio": "", "captions": "En"}, None, id="no audio"),
        param("Ko", None, id="no extras"),
    ],
)
def test_tags_the_language(extras: object, expected: list[str] | None) -> None:
    """
    Test that a class not taught in English is tagged with its language, and its English subtitles if any.

    **Test steps:**

    * scrape a class object with the languages
    * verify the tags
    """
    assert bare_fields(extras=extras).get("advertised_tags") == expected


def test_a_section_with_no_place_stays() -> None:
    """
    Test that a streamed section without its template is not read into the description.

    **Test steps:**

    * scrape a page whose only streamed section has no place in the column
    * verify the column's own text is the description
    """
    body = '<div data-testid="intl.product.content.body"><section><p class="typo-body1">Shown.</p></section></div>'
    html = bare_page(dict(COURSE), body=f'{body}<div hidden id="S:4"><p>Unplaced.</p></div>')

    assert scrape(html).description == "Shown."


def test_column_with_no_text() -> None:
    """
    Test that a column with nothing to read gives no description.

    **Test steps:**

    * scrape a page whose column holds only a picture and a spacer, and a page with no column
    * verify neither has a description
    """
    column = f'<div data-testid="intl.product.content.body">{block("201", "<img src=x.jpg>")}{block("001", "")}</div>'

    assert scrape(bare_page(dict(COURSE), body=column)).description is None
    assert scrape(bare_page(dict(COURSE))).description is None


def test_reviews_banner_before_any_section() -> None:
    """
    Test that a review banner before any section leaves out only what follows it, up to the next section.

    **Test steps:**

    * scrape a column opening with a review banner, a text, then a section
    * verify only the section is written
    """
    column = "".join([block("403", "<p>4.9</p>"), block("206", "<p>A review.</p>"), block("104", title(None, "Kept"))])
    column += block("206", "<p>Its text.</p>")
    html = bare_page(dict(COURSE), body=f'<div data-testid="intl.product.content.body">{column}</div>')

    assert scrape(html).description == "## Kept\n\nIts text."


def test_sub_title_before_any_section() -> None:
    """
    Test that a sub-title or a small title opening the column is a section of its own.

    **Test steps:**

    * scrape a column opening with a small label alone in a title block, then a sub-title block
    * verify the label is a paragraph and the sub-title a ``##``
    """
    column = "".join(
        [
            block("101", '<p class="container__text-sub-content fc-h5-text">Small label</p>'),
            block("002", "<p>Materials</p>"),
            block("206", "<p>Paper.</p>"),
        ]
    )
    html = bare_page(dict(COURSE), body=f'<div data-testid="intl.product.content.body">{column}</div>')

    assert scrape(html).description == "Small label\n\n## Materials\n\nPaper."


# endregion
