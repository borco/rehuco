"""Tests for the home page and a tutorial's page (#440, [[nodes#web-pages]]).

The cache is a real one, in the test's folder; the records and the bookmarks are files beside it.
"""

import json
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from html import unescape
from pathlib import Path
from typing import Any, Final
from uuid import UUID

from fastapi import FastAPI
from pytest import LogCaptureFixture, fixture, mark
from pytest_mock import MockerFixture
from rehuco_core import (
    CatalogCache,
    CatalogRecord,
    LastWatched,
    MappedRoot,
    RecordKind,
    RehuDocument,
)
from rehuco_node.client_presence import ClientPresence
from rehuco_node.logins import DeviceSession
from rehuco_node.served_catalog import CatalogFiles, CatalogState, ServedRoot
from rehuco_node.web_app import create_app

from .test_web_login import AGENT, PORT, Answer, ask, with_cookie

ONLINE: Final = UUID(int=1)
OFFLINE: Final = UUID(int=2)
DROPPED: Final = UUID(int=3)
"""A root whose rows the cache still holds, and the catalog no longer lists."""

BRUSHES: Final = f"/tutorial/{ONLINE}/Krita%20Brushes%20%231/info.rehu"
INKING: Final = f"/tutorial/{OFFLINE}/Inking/info.rehu"


def record(path: str, title: str, uuid: str, resource_type: str = "tutorial") -> CatalogRecord:
    """A record as a scan reads it.

    :param path: its path under its root.
    :param title: its title.
    :param uuid: its id.
    :param resource_type: its type.
    """
    return CatalogRecord(path, RecordKind.REHU, uuid=uuid, title=title, type=resource_type, content_hash="0")


def bookmark(uid: str, name: str) -> dict[str, Any]:
    """A bookmark as the file holds it.

    :param uid: its record's id.
    :param name: its name.
    """
    return {"type": "bookmark", "uid": uid, "name": name, "path": ""}


@dataclass
class Site:
    """The app over a catalog a test changes.

    :param app: the app.
    :param catalog: what holds the state served.
    :param files: where the catalog's files are.
    :param folder: the online root's folder.
    :param logins: what tells the device's session.
    """

    app: FastAPI
    catalog: Any
    files: CatalogFiles
    folder: Path
    logins: Any
    device: dict[str, str] = field(default_factory=lambda: with_cookie("token"))

    def ask(self, path: str = "/") -> Answer:
        """Open a page as the logged-in device.

        :param path: the path, percent-encoded as in a link.
        """
        # a server hands the path on decoded
        return ask(self.app, path.replace("%20", " ").replace("%23", "#"), self.device)

    def write_bookmarks(self, *items: dict[str, Any]) -> None:
        """Write the user's bookmarks.

        :param items: the top level.
        """
        path = self.files.bookmarks_path("ioan")
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({"version": 1, "recent_folders": [], "items": list(items)}), encoding="utf-8")

    def write_progress(self, videos: dict[str, float], positions: dict[str, float]) -> None:
        """Write the online tutorial's record, and what the user watched of it.

        :param videos: each video's length.
        :param positions: how far the user is in each.
        """
        block = {
            "videos": {key: {"duration": length} for key, length in videos.items()},
            "users": {"ioan": {"progress": {key: {"position": at} for key, at in positions.items()}}},
        }
        path = self.folder / "Krita Brushes #1" / "info.rehu"
        path.parent.mkdir(parents=True, exist_ok=True)
        RehuDocument({"core": {"type": "tutorial"}, "tutorial": block}, username="ioan").save(path)


@fixture(name="site")
def fixture_site(tmp_path: Path, mocker: MockerFixture) -> Iterator[Site]:
    """The app with a device logged in as ioan, over a root that answers and one that is offline."""
    folder = tmp_path / "root"
    files = CatalogFiles(UUID(int=9), tmp_path / "cache.rehudb", tmp_path / "catalogs")
    with CatalogCache.open(files.cache_path) as cache:
        cache.reconcile_roots(
            [MappedRoot(root_id, str(root_id), "", tmp_path / str(root_id)) for root_id in (ONLINE, OFFLINE, DROPPED)]
        )
        cache.apply_root_scan(
            ONLINE,
            [
                record("Krita Brushes #1/info.rehu", "Krita <Brushes>", "brushes"),
                record("untitled.rehu", "", "untitled"),
                record("pack.rehu", "Pack", "pack", "reference_images"),
            ],
        )
        cache.apply_root_scan(
            OFFLINE, [record("Inking/info.rehu", "Inking", "inking"), record("copy.rehu", "Copy", "brushes")]
        )
        cache.apply_root_scan(DROPPED, [record("dropped.rehu", "Dropped", "dropped")])
        for root_id, path, when in (
            (ONLINE, "Krita Brushes #1/info.rehu", "2026-12-24T18:30:00Z"),
            (OFFLINE, "Inking/info.rehu", "2026-12-25T08:00:00Z"),
            (DROPPED, "dropped.rehu", "2026-12-26T08:00:00Z"),
        ):
            assert cache.write_last_watched(root_id, path, LastWatched("s", (("ioan", when),)))
    roots = (ServedRoot("Tutorials", True, ONLINE, folder), ServedRoot("NAS", False, OFFLINE, tmp_path / "off"))
    catalog = mocker.Mock(state=CatalogState(True, roots, files))
    logins = mocker.Mock()
    logins.session.return_value = mocker.Mock(spec=DeviceSession, id=1, username="ioan", admin=False)
    yield Site(create_app(catalog, ClientPresence(), logins, "secret", PORT), catalog, files, folder, logins)


def lines(answer: Answer) -> str:
    """A page's markup with its white space collapsed.

    :param answer: the answer.
    """
    return " ".join(answer.body.split())


def test_with_no_catalog_open_the_pages_say_so(site: Site) -> None:
    """**Test steps:**

    * close the catalog and open the home page and a tutorial's
    """
    site.catalog.state = CatalogState()

    for path in ("/", BRUSHES):
        answer = site.ask(path)
        assert answer.status == 200
        assert "No catalog is open in rehuco." in answer.body


def test_the_agent_is_no_user(site: Site) -> None:
    """**Test steps:**

    * open the home page and a tutorial's with the agent's token
    """
    for path in ("/", INKING):
        assert "No device is logged in." in ask(site.app, path, AGENT).body


def test_the_tutorials_viewed_last_are_listed(site: Site) -> None:
    """The most recent first, in this machine's time, with the share watched; an offline one is marked, shows no share
    and still opens. A root the catalog dropped shows nothing.

    **Test steps:**

    * watch 45 of a tutorial's 60 seconds and open the home page
    * verify each row, their order, and that the page is not kept
    """
    site.write_progress({"a.mp4": 20.0, "b.mp4": 40.0}, {"a.mp4": 20.0, "b.mp4": 25.0})

    answer = site.ask()
    page = lines(answer)

    assert answer.headers["cache-control"] == "no-store"
    assert f'<a href="{BRUSHES}">Krita &lt;Brushes&gt;</a></td>' in page
    assert 'value="75" max="100"></progress>75%' in page
    when = datetime(2026, 12, 24, 18, 30, tzinfo=UTC).astimezone().strftime("%Y-%m-%d %H:%M")
    assert f">{when}</td>" in page
    assert f'<a href="{INKING}">Inking</a> <small class="muted">(root offline)</small></td>' in page
    assert page.count("</progress>") == 1
    assert page.index(INKING) < page.index(BRUSHES)
    assert "Dropped" not in page


def test_no_more_than_the_last_ten_viewed_are_listed(site: Site) -> None:
    """**Test steps:**

    * watch eleven more tutorials, each later than the one before, and open the home page
    * verify the ten latest are listed, the most recent first, and nothing older
    """
    with CatalogCache.open(site.files.cache_path) as cache:
        cache.apply_root_scan(OFFLINE, [record(f"{at:02}.rehu", f"Lesson {at:02}", f"lesson-{at}") for at in range(11)])
        for at in range(11):
            assert cache.write_last_watched(
                OFFLINE, f"{at:02}.rehu", LastWatched("s", (("ioan", f"2027-01-{at + 1:02}T08:00:00Z"),))
            )

    page = site.ask().body

    assert [f"Lesson {at:02}" in page for at in range(11)] == [False] + [True] * 10
    assert page.index("Lesson 10") < page.index("Lesson 09") < page.index("Lesson 01")
    assert BRUSHES not in page
    assert "Dropped" not in page


def test_a_user_is_the_same_however_their_name_is_spelled(site: Site) -> None:
    """The bookmarks, what was viewed and the share watched are kept under the name's slug.

    **Test steps:**

    * keep all three as ``ioan``, and open the home page logged in as ``Ioan``
    * verify each is shown, under the name as the session spells it
    """
    site.logins.session.return_value.username = "Ioan"
    site.write_progress({"a.mp4": 40.0}, {"a.mp4": 30.0})
    site.write_bookmarks(bookmark("brushes", "Mine"))

    page = lines(site.ask())

    assert "<li>Ioan</li>" in page
    assert f'<a href="{BRUSHES}">Mine</a>' in page
    assert 'value="75" max="100"></progress>75%' in page
    assert "Inking" in page


@mark.parametrize(("videos", "text"), [({}, ""), ({"a.mp4": 0.0}, ""), (None, "how much of Krita Brushes #1")])
def test_a_share_that_cannot_be_told_is_left_out(
    site: Site, caplog: LogCaptureFixture, videos: dict[str, float] | None, text: str
) -> None:
    """**Test steps:**

    * open the home page over a record with no length known, one with a length of 0, and one that is not there
    * verify the tutorial is listed with no share, and that only the last is logged
    """
    if videos is not None:
        site.write_progress(videos, {})

    page = site.ask().body

    assert BRUSHES in page
    assert "</progress>" not in page
    assert text in caplog.text
    assert bool(text) == bool(caplog.text)


def test_the_bookmarks_are_a_tree(site: Site) -> None:
    """Folders hold their items in order; a bookmark opens its tutorial, an offline one too, and one that is no
    tutorial says so. A record the catalog no longer holds is left out, and its folder stays.

    **Test steps:**

    * write a tree with every kind of item, names with markup among them, and open the home page
    * verify the markup of each
    """
    site.write_bookmarks(
        {
            "type": "folder",
            "id": "f",
            "name": "<i>Draw",
            "children": [bookmark("brushes", "My <b>brushes"), {"type": "separator"}, bookmark("inking", "Inks")],
        },
        {"type": "folder", "id": "g", "name": "Old", "children": [bookmark("gone", "Gone")]},
        bookmark("pack", "Poses"),
        bookmark("dropped", "Dropped"),
    )

    page = lines(site.ask())

    assert "<details><summary>&lt;i&gt;Draw</summary> <ul>" in page
    assert f'<li><a href="{BRUSHES}">My &lt;b&gt;brushes</a></li> <li><hr></li> <li><a href="{INKING}">Inks</a>' in page
    assert '<small class="muted">(root offline)</small></li> </ul> </details>' in page
    assert "<summary>Old</summary> <ul> </ul>" in page
    assert '<span class="muted">Poses</span> <small class="muted">(not a tutorial)</small>' in page
    assert "Gone" not in page
    assert "Dropped" not in page


def test_nothing_viewed_and_no_bookmarks_are_said(site: Site, mocker: MockerFixture) -> None:
    """**Test steps:**

    * open the home page as a user with neither
    """
    mocker.patch.object(CatalogCache, "last_watched", return_value=[])

    page = site.ask().body

    assert "Nothing viewed yet." in page
    assert "No bookmarks yet." in page


def test_a_bookmarks_file_that_cannot_be_read_is_said(site: Site) -> None:
    """**Test steps:**

    * damage the file and open the home page
    * verify the tutorials viewed last are still listed
    """
    site.write_bookmarks()
    site.files.bookmarks_path("ioan").write_text("{", encoding="utf-8")

    page = site.ask().body

    assert "The bookmarks cannot be read now." in page
    assert BRUSHES in page


def test_a_catalog_that_cannot_be_read_is_said(site: Site, tmp_path: Path) -> None:
    """The bookmarks are all listed and none opens; the missing cache is not created.

    **Test steps:**

    * point the catalog at a cache that is not there, and open the home page and a tutorial's
    """
    missing = tmp_path / "missing.rehudb"
    site.write_bookmarks(bookmark("brushes", "Brushes"), bookmark("gone", "Gone"))
    site.catalog.state = replace(site.catalog.state, files=replace(site.files, cache_path=missing))

    page = lines(site.ask())
    tutorial = site.ask(BRUSHES)

    assert "The catalog cannot be read now." in page
    assert '<span class="muted">Brushes</span></li>' in page
    assert '<span class="muted">Gone</span></li>' in page
    assert tutorial.status == 503
    assert "The catalog cannot be read now." in tutorial.body
    assert not missing.exists()


def test_a_tutorials_page_names_it(site: Site) -> None:
    """**Test steps:**

    * open a tutorial, one with no title, and one whose root is offline
    * verify each heading, and that only the last says its root is offline
    """
    titled = site.ask(BRUSHES)
    untitled = site.ask(f"/tutorial/{ONLINE}/untitled.rehu")
    offline = site.ask(INKING)

    assert titled.status == 200
    assert "<h1>Krita <Brushes></h1>" in unescape(titled.body)
    assert "<Brushes>" not in titled.body
    assert "offline" not in titled.body
    assert "<h1>untitled.rehu</h1>" in untitled.body
    assert "The root NAS is offline." in offline.body


@mark.parametrize(
    "path",
    [
        f"/tutorial/{ONLINE}/none.rehu",
        f"/tutorial/{ONLINE}/pack.rehu",
        f"/tutorial/{ONLINE}/../root/untitled.rehu",
        f"/tutorial/{DROPPED}/dropped.rehu",
        "/tutorial/x/untitled.rehu",
    ],
)
def test_what_is_no_tutorial_of_the_catalog_has_no_page(site: Site, path: str) -> None:
    """**Test steps:**

    * open a record that is not there, one of another type, a path that climbs, a dropped root's and a bad id's
    """
    answer = site.ask(path)

    assert answer.status == 404
    assert "The open catalog has no such tutorial." in answer.body
