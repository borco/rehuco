"""Tests for a tutorial's page: its details, its tree of files, and the files it shows (#797, [[nodes#web-pages]])."""

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from pytest import LogCaptureFixture, fixture, mark
from pytest_mock import MockerFixture
from rehuco_core import CatalogRecord, CatalogRow, RecordKind, RehuDocument, enumerate_content_files
from rehuco_node import tutorial_page
from rehuco_node.served_catalog import ServedRoot
from rehuco_node.tutorial_page import LONGEST_MARKDOWN, TutorialPage

from .test_web_login import Answer, ask
from .test_web_pages import (  # noqa: F401  # pylint: disable=unused-import
    BRUSHES,
    INKING,
    ONLINE,
    Site,
    fixture_site,
    lines,
)

MEDIA: Final = f"/media/{ONLINE}/Krita%20Brushes%20%231"

LENGTHS: Final = {"01 Basics/lesson 9.mp4": 3600.0, "01 Basics/lesson 10.mp4": 1800.0, "02 Inking/one.mp4": 1800.0}


@dataclass
class Tutorial:
    """The online tutorial, on disk.

    :param site: the app.
    :param folder: its folder.
    """

    site: Site
    folder: Path

    def write(self, lengths: dict[str, float] | None = None, **user: Any) -> None:
        """Write its record.

        :param lengths: the videos' lengths; every one's when not given.
        :param user: what the record keeps for the user.
        """
        data = {
            "core": {
                "type": "tutorial",
                "authors": [
                    "Jane <Doe>",
                    {"name": "John", "url": "https://example.com/john"},
                    {"name": "Eve", "url": "x:"},
                ],
                "description": "# About\n\n![cover](info00.jpg) and [notes](01%20Basics/notes.md)",
                "sources": [{"url": "https://example.com/krita", "primary": True}],
            },
            "tutorial": {
                "level": ["beginner", "intermediate"],
                "videos": {key: {"duration": at} for key, at in (LENGTHS if lengths is None else lengths).items()},
                "users": {"ioan": user},
            },
        }
        RehuDocument(data, username="ioan").save(self.folder / "info.rehu")

    def open(self, file: str = "") -> Answer:
        """Open its page.

        :param file: the file to show, percent-encoded; empty for the details.
        """
        path = BRUSHES.replace("%20", " ").replace("%23", "#")
        return ask(self.site.app, path, self.site.device, query=f"file={file}" if file else "")


@fixture
def tutorial(site: Site) -> Tutorial:  # noqa: F811
    """A tutorial with files of every kind."""
    folder = site.folder / "Krita Brushes #1"
    for name, content in {
        "01 Basics/lesson 9.mp4": "",
        "01 Basics/lesson 10.mp4": "",
        "01 Basics/lesson 9.srt": "",
        "01 Basics/notes.md": "\ufeff# Notes\n\n![shot](shot.png)<script>alert(1)</script>",
        "01 Basics/shot.png": "",
        "02 Inking/one.mp4": "",
        "subtitles/en/lesson 9.vtt": "",
        "brushes.zip": "",
        "photo.heic": "",
        "info00.jpg": "",
        "nested/info.rehu": "{}",
        "nested/other.md": "secret",
    }.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(content, encoding="utf-8")
    (site.folder / "outside.md").write_text("secret", encoding="utf-8")
    made = Tutorial(site, folder)
    made.write()
    return made


def test_the_page_opens_on_the_details_and_the_description(tutorial: Tutorial) -> None:
    """**Test steps:**

    * open the page of a tutorial partly watched
    * verify each detail, the description's image and link, and that only web addresses are links
    """
    tutorial.write(progress={"01 Basics/lesson 9.mp4": {"position": 1800.0}}, last_video="01 Basics/lesson 9.mp4")

    answer = tutorial.open()
    page = lines(answer)

    assert answer.status == 200
    assert '<button type="button" disabled>Continue</button>' in page
    assert "Jane &lt;Doe&gt;, " in page
    assert '<a href="https://example.com/john" rel="noopener noreferrer">John</a>, Eve</td>' in page
    assert '<a href="https://example.com/krita" rel="noopener noreferrer">https://example.com/krita</a>' in page
    assert "<td>beginner, intermediate</td>" in page
    assert "<td>2:00:00</td>" in page
    assert "<td>30:00 (25%), 1:30:00 left</td>" in page
    assert "<td>Tutorials</td>" in page
    assert "<td>Krita Brushes #1</td>" in page
    assert "<h1>About</h1>" in page
    assert f'src="{MEDIA}/info00.jpg"' in page
    assert f'<a href="{BRUSHES}?file=01%20Basics/notes.md#content" rel' in page
    assert str(tutorial.site.folder) not in answer.body


def test_the_files_are_a_tree(tutorial: Tutorial) -> None:
    """In natural order, with the videos gray and their progress beside them; subtitles, folders of nothing else, the
    record's own files and a nested record's are left out.

    **Test steps:**

    * open the page and verify the names in order, and each kind's markup
    """
    tutorial.write(progress={"01 Basics/lesson 9.mp4": {"position": 5.0, "viewed": True}})

    page = lines(tutorial.open())
    tree = page[page.index('class="tree"') : page.index('id="content"')]

    assert re.findall(r">([^<>]+)</(?:summary|a|span)>|muted\">([^<]+?) <small>", tree) == [
        ("About", ""),
        ("01 Basics", ""),
        ("", "lesson 9.mp4"),
        ("lesson 10.mp4", ""),
        ("notes.md", ""),
        ("shot.png", ""),
        ("02 Inking", ""),
        ("one.mp4", ""),
        ("brushes.zip", ""),
        ("photo.heic", ""),
    ]
    assert '<span class="muted">lesson 9.mp4 <small>100%</small></span>' in tree
    assert f'<a href="{BRUSHES}?file=01%20Basics/shot.png#content">' in tree
    assert f'<a href="{MEDIA}/brushes.zip">' in tree
    assert f'<a href="{MEDIA}/photo.heic">' in tree


@mark.parametrize(
    ("last_video", "file", "opened"),
    [
        (None, "", []),
        ("02 Inking/one.mp4", "", ["02 Inking"]),
        ("02 Inking/one.mp4", "01%20Basics/notes.md", ["01 Basics"]),
    ],
)
def test_only_the_folders_of_the_file_that_matters_are_open(
    tutorial: Tutorial, last_video: str | None, file: str, opened: list[str]
) -> None:
    """**Test steps:**

    * open the details with and without a video watched last, and a file
    """
    user = {"last_video": last_video} if last_video else {}
    tutorial.write(None, **user)

    assert re.findall(r"<details open><summary>([^<]+)", tutorial.open(file).body) == opened


def test_the_screenshots_are_shown_on_the_details_alone(tutorial: Tutorial) -> None:
    """The first is large, over a thumbnail of each; one hidden in the app is left out.

    **Test steps:**

    * open a tutorial with three screenshots, one of them hidden, then one of its files
    """
    for name in ("info01.png", "info02.png"):
        (tutorial.folder / name).write_text("", encoding="utf-8")
    record = json.loads((tutorial.folder / "info.rehu").read_text(encoding="utf-8"))
    record["core"]["hidden_images"] = ["info01.png"]
    (tutorial.folder / "info.rehu").write_text(json.dumps(record), encoding="utf-8")

    page = lines(tutorial.open())
    gallery = page[page.index('id="gallery"') : page.index('class="details"')]

    assert re.findall(r'<img src="([^"]+)"', gallery) == [
        f"{MEDIA}/info00.jpg",
        f"{MEDIA}/info00.jpg",
        f"{MEDIA}/info02.png",
    ]
    assert '<script src="/static/gallery.js" defer>' in page
    assert 'id="gallery"' not in tutorial.open("01%20Basics/notes.md").body


def test_no_screenshots_leave_no_viewer_and_one_no_thumbnails(tutorial: Tutorial) -> None:
    """**Test steps:**

    * open a tutorial with one screenshot, then with none
    """
    one = tutorial.open().body
    (tutorial.folder / "info00.jpg").unlink()

    assert 'id="gallery"' in one
    assert 'class="thumbnails"' not in one
    assert 'id="gallery"' not in tutorial.open().body


def test_the_title_and_the_authors_are_ready_for_a_scrolled_page(tutorial: Tutorial) -> None:
    """**Test steps:**

    * open a page and verify the small title is there, hidden until the script shows it
    """
    page = lines(tutorial.open())
    bar = page[page.index('id="title-bar"') : page.index('class="tutorial"')]

    assert 'id="title-bar" aria-hidden="true" hidden' in bar
    assert '<small class="muted">Jane &lt;Doe&gt;, John, Eve</small>' in bar


def test_an_image_is_shown_in_the_page(tutorial: Tutorial) -> None:
    """**Test steps:**

    * open an image and verify it stands in place of the details, marked in the tree
    """
    page = lines(tutorial.open("01%20Basics/shot.png"))

    assert f'<img src="{MEDIA}/01%20Basics/shot.png" alt="shot.png">' in page
    assert f'<a href="{BRUSHES}?file=01%20Basics/shot.png#content" aria-current="page">' in page
    assert page.count("aria-current") == 1
    assert "<h1>About</h1>" not in page


def test_a_markdown_file_is_rendered_against_its_own_folder(tutorial: Tutorial) -> None:
    """**Test steps:**

    * open a Markdown file with an image beside it and a script
    """
    page = tutorial.open("01%20Basics/notes.md").body

    assert "<h1>Notes</h1>" in page
    assert f'src="{MEDIA}/01%20Basics/shot.png"' in page
    assert "alert" not in page


@mark.parametrize(
    "file",
    [
        "01%20Basics/lesson%209.mp4",
        "brushes.zip",
        "none.md",
        "../outside.md",
        "nested/other.md",
        "info00.jpg",
        "info.rehu",
        "01%20Basics",
    ],
)
def test_what_the_page_does_not_show_is_not_found(tutorial: Tutorial, file: str) -> None:
    """**Test steps:**

    * ask for a video, an archive, a file that is not there, one outside the record, a nested record's, the record's own
      files and a folder
    """
    answer = tutorial.open(file)

    assert answer.status == 404
    assert "The tutorial has no such file to show." in answer.body
    assert "secret" not in answer.body


def test_a_file_gone_since_it_was_listed_is_not_found(tutorial: Tutorial, mocker: MockerFixture) -> None:
    """**Test steps:**

    * open a file that the served files' rule refuses
    """
    mocker.patch.object(tutorial_page, "content_file", return_value=None)

    assert tutorial.open("01%20Basics/notes.md").status == 404


def test_a_markdown_file_too_long_or_unreadable_is_a_link(tutorial: Tutorial, mocker: MockerFixture) -> None:
    """**Test steps:**

    * open one a byte too long, then one that another program holds
    """
    (tutorial.folder / "long.md").write_bytes(b"x" * (LONGEST_MARKDOWN + 1))
    long = lines(tutorial.open("long.md"))
    mocker.patch.object(tutorial_page, "shared_read_open", side_effect=PermissionError("held"))
    held = lines(tutorial.open("long.md"))

    link = f'<a href="{MEDIA}/long.md">Open the file itself</a>'
    assert f"The file is too long to be shown here. {link}" in long
    assert f"The file cannot be read now. {link}" in held


@mark.parametrize(
    ("lengths", "duration", "watched"),
    [({"01 Basics/lesson 9.mp4": 3600.0}, "1:00:00+", "10:00"), ({}, None, None)],
)
def test_lengths_not_known_leave_out_the_share(
    tutorial: Tutorial, lengths: dict[str, float], duration: str | None, watched: str | None
) -> None:
    """**Test steps:**

    * open a tutorial with one length known, and one with none
    """
    tutorial.write(lengths, progress={"01 Basics/lesson 9.mp4": {"position": 600.0}})

    page = lines(tutorial.open())

    for name, value in (("Duration", duration), ("Watched", watched)):
        row = f'<tr><th scope="row">{name}</th><td>{value}</td></tr>'
        assert row in page if value else f">{name}<" not in page
    assert " left" not in page


def test_a_folder_that_cannot_be_read_is_said(tutorial: Tutorial, mocker: MockerFixture) -> None:
    """**Test steps:**

    * make one folder unreadable and open the page
    * verify the rest is listed, and the duration is said to be a part
    """
    listed = enumerate_content_files(tutorial.folder / "info.rehu")
    partial = type(listed)(listed.directory, listed.files, (tutorial.folder / "03",))
    mocker.patch.object(tutorial_page, "enumerate_content_files", return_value=partial)

    page = lines(tutorial.open())

    assert "Some of the tutorial&#39;s folders cannot be read now" in page
    assert "<td>2:00:00+</td>" in page
    assert "brushes.zip" in page


def test_a_record_that_cannot_be_read_is_said(tutorial: Tutorial, caplog: LogCaptureFixture) -> None:
    """**Test steps:**

    * damage the record and open the page
    """
    (tutorial.folder / "info.rehu").write_text("{", encoding="utf-8")

    page = lines(tutorial.open())

    assert "The tutorial&#39;s record cannot be read now." in page
    assert "<td>Krita Brushes #1</td>" in page
    assert "brushes.zip" not in page
    assert "<button type" not in page
    assert "could not read" in caplog.text


def test_an_offline_root_is_told_without_a_read(site: Site, mocker: MockerFixture) -> None:  # noqa: F811
    """**Test steps:**

    * open a tutorial of an offline root, with every read of its page made to fail
    """
    load = mocker.patch.object(RehuDocument, "load")
    walk = mocker.patch.object(tutorial_page, "enumerate_content_files")

    page = lines(site.ask(INKING))

    assert "<p>The root NAS is offline.</p>" in page
    assert "<td>NAS</td>" in page
    assert "<td>Inking</td>" in page
    assert "Duration" not in page
    load.assert_not_called()
    walk.assert_not_called()


def test_a_root_that_is_itself_a_tutorial_shows_its_record_as_the_path(tmp_path: Path) -> None:
    """**Test steps:**

    * read the page of an ``info.rehu`` at the top of its root
    """
    record = CatalogRecord("info.rehu", RecordKind.REHU, title="All", type="tutorial")
    row = CatalogRow(1, ONLINE, "Tutorials", record, 0.0)
    root = ServedRoot("Tutorials", False, ONLINE, tmp_path)

    assert TutorialPage(row, root, "ioan").view().path == "info.rehu"


def test_a_standalone_records_file_is_shown_by_its_name(site: Site) -> None:  # noqa: F811
    """Its content key is the extension alone; one with no files has no player, and starts at the root's top.

    **Test steps:**

    * open a standalone record with a video, a Markdown file and a neighbor's file beside it, then that Markdown file
    * remove the video and verify the player's button goes
    """
    site.folder.mkdir(exist_ok=True)
    RehuDocument({"core": {"type": "tutorial"}, "tutorial": {}}).save(site.folder / "untitled.rehu")
    for name in ("untitled.mp4", "untitled.md", "other.md"):
        (site.folder / name).write_text("# Text", encoding="utf-8")
    address = f"/tutorial/{ONLINE}/untitled.rehu"

    page = lines(site.ask(address))
    text = lines(ask(site.app, address, site.device, query="file=.md"))
    (site.folder / "untitled.mp4").unlink()
    without = lines(site.ask(address))

    assert '<span class="muted">untitled.mp4</span>' in page
    assert f'<a href="{address}?file=.md#content">untitled.md</a>' in page
    assert "other.md" not in page
    assert "<td>untitled.rehu</td>" in page
    assert ">Start</button>" in page
    assert "<h2>untitled.md</h2>" in text
    assert "<h1>Text</h1>" in text
    assert "Start</button>" not in without


def test_a_standalone_records_file_with_no_extension_is_left_out(site: Site) -> None:  # noqa: F811
    """Such a file has no content key.

    **Test steps:**

    * open a standalone record with a file of its bare name beside it
    """
    site.folder.mkdir(exist_ok=True)
    RehuDocument({"core": {"type": "tutorial"}, "tutorial": {}}).save(site.folder / "untitled.rehu")
    for name in ("untitled", "untitled.md"):
        (site.folder / name).write_text("", encoding="utf-8")

    page = lines(site.ask(f"/tutorial/{ONLINE}/untitled.rehu"))

    assert ">untitled.md</a>" in page
    assert ">untitled</a>" not in page


def test_a_file_whose_name_is_no_text_is_left_out(tutorial: Tutorial, mocker: MockerFixture) -> None:
    """A Linux disk may hold a name that is not UTF-8, which no address can spell.

    **Test steps:**

    * list one beside the others and open the page
    """
    listed = enumerate_content_files(tutorial.folder / "info.rehu")
    files = [*listed.files, tutorial.folder / "bad\udc80.zip"]
    mocker.patch.object(
        tutorial_page, "enumerate_content_files", return_value=type(listed)(listed.directory, files, ())
    )

    answer = tutorial.open()

    assert answer.status == 200
    assert "brushes.zip" in answer.body
    assert "bad" not in answer.body


def test_half_a_surrogate_pair_in_a_record_is_a_question_mark(tutorial: Tutorial) -> None:
    """**Test steps:**

    * write one in each text of the record, as JSON allows, and open the page
    """
    core = {
        "type": "tutorial",
        "authors": ["Jane\ud800", {"name": "Eve", "url": "https://example.com/eve\ud800"}],
        "description": "**Text\ud800**",
        "sources": [{"url": "https://example.com/krita\ud800", "primary": True}],
    }
    record = json.dumps({"core": core, "tutorial": {"level": ["any\ud800"]}})
    (tutorial.folder / "info.rehu").write_text(record, encoding="utf-8")

    answer = tutorial.open()

    assert answer.status == 200
    for text in ("Jane?", "/eve?", "<strong>Text?</strong>", "/krita?", "any?"):
        assert text in answer.body


def test_a_video_that_is_gone_is_not_in_the_sums(tutorial: Tutorial) -> None:
    """**Test steps:**

    * open a tutorial with progress on two videos no longer there, one of an unknown length, and half of another watched
    """
    tutorial.write(
        progress={
            "01 Basics/lesson 9.mp4": {"position": 1800.0},
            "01 Basics/gone.mp4": {"position": 50.0, "duration": 100.0},
            "01 Basics/gone too.mp4": {"position": 50.0},
        }
    )

    page = lines(tutorial.open())

    assert "<td>2:00:00</td>" in page
    assert "<td>30:00 (25%), 1:30:00 left</td>" in page


def test_a_legacy_record_is_read_as_one(tutorial: Tutorial, mocker: MockerFixture) -> None:
    """**Test steps:**

    * open a page whose record is a ``.tc``, with a screenshot named the old way
    * verify it is read as one, not as a ``.rehu``, and the screenshot is shown after the numbered one
    """
    (tutorial.folder / "cover.jpg").write_text("", encoding="utf-8")
    mocker.patch.object(tutorial_page, "is_legacy_record_name", return_value=True)
    load = mocker.patch.object(
        tutorial_page, "load_tc", return_value=RehuDocument({"core": {"type": "tutorial", "description": "Old"}})
    )

    page = tutorial.open().body

    assert "Old" in page
    assert re.findall(r'alt="([^"]+)" loading', page) == ["info00.jpg", "cover.jpg"]
    load.assert_called_once_with(tutorial.folder / "info.rehu")
