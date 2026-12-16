"""Tests for `ScrapedRecordWriter`: a scraped page written as a new resource folder (#762).

Real files under ``tmp_path``: what is under test is that a record lands complete, named as its pattern says, or not at
all. The screenshot fetch is patched, tested where it lives (`test_image_pipeline.py`); how a result fills a record is
`test_document_scrape_target.py`'s, and the staging rule the library scan's writer shares is held by its own tests too
(`test_library_record_writer.py`).
"""

import datetime
import errno
import re
from pathlib import Path
from typing import Final

from pytest import LogCaptureFixture, fixture, mark, param, raises
from pytest_mock import MockerFixture
from rehuco_core import (
    AssetLicense,
    LicenseTerms,
    LicenseTermsSet,
    Records,
    RehuDocument,
    ReplacementRule,
    read_license_terms,
    scan_rehu_screenshot_files,
)
from rehuco_core.replacement_rule import DEFAULT_RULES
from rehuco_core.scraping import record_staging
from rehuco_core.scraping.image_pipeline import AcquiredImage
from rehuco_core.scraping.refetching import ScrapedPage
from rehuco_core.scraping.results import ScrapedImage, ScrapedLicenseText, ScrapeResult
from rehuco_core.scraping.scraped_record_writer import STAGING_PREFIX, RecordNotWrittenError, ScrapedRecordWriter
from requests import ConnectionError as RequestsConnectionError

PAGE_URL: Final = "https://example.com/course/painting"
"""The page every result below was read from."""

EULA_URL: Final = "https://www.fab.com/eula"
"""Where the asset's license states its terms."""

TUTORIAL: Final = ScrapedPage(
    ScrapeResult(
        {"title": "Painting: The Basics", "authors": [{"name": "Ann Artist"}], "advertised_duration": 3600},
        "See ![](#image-00).",
        (ScrapedImage(0, "https://cdn.example/0.png", None),),
        license_terms={"cc-by": ScrapedLicenseText("CC BY", None, "Attribute.", "cc-hash")},
    ),
    "Example",
    PAGE_URL,
)
"""A course with one author, one screenshot, and a license text its type holds no license for."""

ASSET: Final = ScrapedPage(
    ScrapeResult(
        {"title": "Rock pack", "licenses": [{"license": "fab-standard", "url": EULA_URL}]},
        None,
        (),
        license_terms={"fab-standard": ScrapedLicenseText("Standard License", EULA_URL, "The terms.", "eula-hash")},
    ),
    "Fab",
    "https://www.fab.com/listings/1234",
)
"""An asset held under one license whose text the scrape read."""


@fixture(name="fetched")
def fixture_fetched(mocker: MockerFixture) -> object:
    """Every screenshot fetched as a PNG's bytes.

    :param mocker: pytest-mock fixture.
    :returns: the patched fetch.
    """
    return mocker.patch.object(record_staging, "acquire", return_value=AcquiredImage(b"png", ".png"))


def writer(out: Path, pattern: str = "{authors} - {title}", resource_type: str = "tutorial") -> ScrapedRecordWriter:
    """A writer under ``out``, with the shipped Location Replacements.

    :param out: where its folders are made.
    :param pattern: their names.
    :param resource_type: the records' type.
    :returns: the writer.
    """
    return ScrapedRecordWriter(out, pattern, resource_type, rules=DEFAULT_RULES, username="me")


def test_a_scraped_page_lands_whole_named_by_its_pattern(tmp_path: Path, fetched: object) -> None:
    """The record and its screenshot land together in a folder named by the pattern, the Location Replacements applied,
    made under a folder that was not there; only the fields its type declares are written, and no license text for a
    type that holds none.

    **Test steps:**

    * write a course under a folder not yet made
    * verify the folder ``Ann Artist - Painting - The Basics`` holds the record, its title, type, source, duration and
      image reference, and its screenshot
    * verify no license text was written and no staging folder is left
    """
    del fetched
    out = tmp_path / "out"

    written = writer(out).write(TUTORIAL)

    assert written == out / "Ann Artist - Painting - The Basics"
    document = RehuDocument.load(written / "info.rehu")
    assert (document.title, document.type, document.url, document.publisher) == (
        "Painting: The Basics",
        "tutorial",
        PAGE_URL,
        "Example",
    )
    assert document.active_field("advertised_duration") == 3600
    assert document.description == "See ![](info00)."
    assert [path.name for path in scan_rehu_screenshot_files(written, "info")] == ["info00.png"]
    assert read_license_terms(written / "info.rehu") is None
    assert [path.name for path in out.iterdir()] == [written.name]


def test_an_assets_license_text_lands_beside_it_as_its_original(tmp_path: Path) -> None:
    """An asset's license keeps the store's text beside the record, read today, and the hash of the store's text as
    its original's, as a drop holds it on a record with none (#724).

    **Test steps:**

    * write an asset held under a license whose text the scrape read, named by its title
    * verify the text sidecar holds the store's text, dated today, and the license the hash, unflagged
    """
    written = writer(tmp_path, "{title}", "asset").write(ASSET)

    rehu = written / "info.rehu"
    assert read_license_terms(rehu) == LicenseTermsSet(
        {"fab-standard": LicenseTerms("Standard License", EULA_URL, datetime.date.today(), "The terms.")}
    )
    assert RehuDocument.load(rehu).licenses == [AssetLicense("fab-standard", EULA_URL, "eula-hash", False)]


def test_a_folder_already_there_is_never_written_over(tmp_path: Path) -> None:
    """A folder of the same name is left as it is, and the page is not written.

    **Test steps:**

    * make the folder the course would be named
    * verify writing the course is refused naming it, and the folder is still empty
    """
    taken = tmp_path / "Ann Artist - Painting - The Basics"
    taken.mkdir()

    with raises(RecordNotWrittenError, match="is already there"):
        writer(tmp_path).write(TUTORIAL)

    assert not any(taken.iterdir())
    assert [path.name for path in tmp_path.iterdir()] == [taken.name]


@mark.parametrize(
    ("pattern", "message"),
    [
        param("{year}", "with nothing", id="renders to nothing"),
        param(".{title}", "never starts with a dot", id="hidden"),
    ],
)
def test_a_name_a_location_refuses_writes_nothing(tmp_path: Path, pattern: str, message: str) -> None:
    """A pattern that names the page with nothing, or with a name no location takes, writes nothing.

    **Test steps:**

    * write the course with the pattern
    * verify it is refused saying why, and nothing was made
    """
    with raises(RecordNotWrittenError, match=message):
        writer(tmp_path, pattern).write(TUTORIAL)

    assert not any(tmp_path.iterdir())


@mark.parametrize(
    ("pattern", "fields", "missing"),
    [
        param("{title}{{ [{year}]}}", {"title": "", "site_id": "1234"}, "{title}", id="empty title"),
        param("{title} {site_id}", {"title": "  ", "site_id": "1234"}, "{title}", id="blank title"),
        param("{site_id}{{ [{year}]}}", {"title": "Painting"}, "{site_id}", id="no site id"),
    ],
)
def test_a_page_without_what_its_name_hangs_on_is_not_written(
    tmp_path: Path, pattern: str, fields: dict[str, object], missing: str
) -> None:
    """A page leaving empty the title the pattern names, else its site id, is refused, even where its other fields
    would still name a folder (#746).

    **Test steps:**

    * write a course lacking that field, released in a year the pattern may render
    * verify it is refused naming the field, and nothing was made
    """
    scraped = ScrapedPage(ScrapeResult({**fields, "released": "2026"}, None, ()), "Example", PAGE_URL)

    with raises(RecordNotWrittenError, match=re.escape(f"has no {missing}")):
        writer(tmp_path, pattern).write(scraped)

    assert not any(tmp_path.iterdir())


def test_a_site_id_names_a_page_with_no_title(tmp_path: Path) -> None:
    """A pattern naming the site id and no title writes a page that has the one and not the other (#746).

    **Test steps:**

    * write a titleless course with a site id, named by it
    * verify the folder is named by the site id and holds the record
    """
    scraped = ScrapedPage(ScrapeResult({"site_id": "1234"}, None, ()), "Example", PAGE_URL)

    written = writer(tmp_path, "{site_id}").write(scraped)

    assert written == tmp_path / "1234"
    assert (written / "info.rehu").is_file()


def test_a_failed_write_leaves_nothing_behind(tmp_path: Path, fetched: object, mocker: MockerFixture) -> None:
    """A write that fails part way, its screenshot already written, leaves no folder and no staging folder.

    **Test steps:**

    * make the record's save fail with a full disk
    * verify the error is raised and nothing is left under the folder
    """
    del fetched
    mocker.patch.object(Records, "save", side_effect=OSError(errno.ENOSPC, "No space left on device"))

    with raises(OSError, match="No space"):
        writer(tmp_path).write(TUTORIAL)

    assert not any(tmp_path.iterdir())


def test_a_staging_folder_a_crash_left_is_written_again(tmp_path: Path, fetched: object) -> None:
    """What an earlier run left half-written beside the place is the writer's own, and is written again from nothing.

    **Test steps:**

    * leave a staging folder holding a stray file where the course would be staged
    * write the course
    * verify it landed without the stray file, and the staging folder is gone
    """
    del fetched
    staging = tmp_path / f"{STAGING_PREFIX}Ann Artist - Painting - The Basics"
    staging.mkdir()
    (staging / "stray.txt").write_text("left", encoding="utf-8")

    written = writer(tmp_path).write(TUTORIAL)

    assert not (written / "stray.txt").exists()
    assert not staging.exists()


def test_a_screenshot_that_cannot_be_fetched_is_left_out(
    tmp_path: Path, mocker: MockerFixture, caplog: LogCaptureFixture
) -> None:
    """One image the site refuses costs that image, never the record; it is logged against the page.

    **Test steps:**

    * make the screenshot fetch fail
    * write the course
    * verify it landed without a screenshot, and the failure was logged naming the page
    """
    mocker.patch.object(record_staging, "acquire", side_effect=RequestsConnectionError("refused"))

    written = writer(tmp_path).write(TUTORIAL)

    assert (written / "info.rehu").is_file()
    assert not scan_rehu_screenshot_files(written, "info")
    assert f"A screenshot of {PAGE_URL} was left out" in caplog.text


def test_the_replacements_given_are_the_ones_applied(tmp_path: Path, fetched: object) -> None:
    """The rules the writer is given, not the shipped ones, shape the name.

    **Test steps:**

    * write the course with one rule turning spaces into underscores
    * verify the folder's name
    """
    del fetched
    custom = ScrapedRecordWriter(tmp_path, "{title}", "tutorial", rules=(ReplacementRule(" ", "_"),), username="me")

    assert custom.write(TUTORIAL).name == "Painting_The_Basics"
