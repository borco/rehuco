"""Tests for where a user stopped in a video, as the page's player reads and writes it (#441,
[[discovery-trust-access#user-auth]])."""

import json
from dataclasses import replace
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlencode
from uuid import UUID

from pytest import LogCaptureFixture, fixture, mark
from pytest_mock import MockerFixture
from rehuco_core import RecordLockedError, RehuDocument, WatchRules, read_last_video, read_progress, user_sidecar_path
from rehuco_node import video_progress
from rehuco_node.web_app import create_app

from .test_web_login import AGENT, PORT, Answer, ask
from .test_web_pages import OFFLINE, ONLINE, Site, fixture_site  # noqa: F401  # pylint: disable=unused-import

BRUSHES: Final = f"/progress/{ONLINE}/Krita Brushes #1/info.rehu"
VIDEO: Final = "01 Basics/lesson 9.mp4"
OTHER: Final = "02 Inking/one.mp4"
UPDATED: Final = "2026-01-01T00:00:00Z"


@fixture
def record(site: Site) -> Path:  # noqa: F811
    """The online tutorial's record, with two videos of 100 and 200 seconds, and what ana watched of it."""
    folder = site.folder / "Krita Brushes #1"
    for key in (VIDEO, OTHER):
        (folder / key).parent.mkdir(parents=True)
        (folder / key).write_bytes(b"video")
    data = {
        "core": {"type": "tutorial", "updated": UPDATED},
        "tutorial": {
            "videos": {VIDEO: {"duration": 100.0}, OTHER: {"duration": 200.0}},
            "users": {"ana": {"progress": {VIDEO: {"position": 7.0}}}},
        },
    }
    path = folder / "info.rehu"
    RehuDocument(data, username="ioan").save(path, touch_updated=False)
    return path


def post(site: Site, path: str = BRUSHES, headers: dict[str, str] | None = None, **form: Any) -> Answer:  # noqa: F811
    """Write a position as the page's player does.

    :param site: the app.
    :param path: the address, decoded.
    :param headers: who asks; the logged-in device when not given.
    :param form: what differs from ten seconds into the first video.
    """
    sent = {"file": VIDEO, "position": 10.0, "duration": 100.0} | form
    fields = urlencode({name: value for name, value in sent.items() if value is not None})
    return ask(site.app, path, site.device if headers is None else headers, method="POST", form=fields)


def get(site: Site, path: str = BRUSHES, file: str = VIDEO) -> Answer:  # noqa: F811
    """Ask for a position.

    :param site: the app.
    :param path: the address, decoded.
    :param file: the video's content key.
    """
    return ask(site.app, path, site.device, query=urlencode({"file": file}))


def test_a_position_lands_in_the_sessions_users_sidecar(site: Site, record: Path) -> None:  # noqa: F811
    """**Test steps:**

    * write 25 of 100 seconds, with another user's name in the form
    * verify the answer, the user's entry and last video, that the other user's file is as it was, and that the record
      is not stamped
    """
    others = user_sidecar_path(record, "ana").read_bytes()

    answer = post(site, position=25.0, username="ana")

    assert answer.status == 200
    assert answer.headers["cache-control"] == "no-store"
    assert json.loads(answer.body) == {"position": 25.0, "percent": 25}
    document = RehuDocument.load(record, username="ioan")
    entry = read_progress(document, "ioan")[VIDEO]
    assert (entry.position, entry.duration, entry.viewed, entry.size) == (25.0, 100.0, False, 5)
    assert read_last_video(document, "ioan") == VIDEO
    assert document.updated == UPDATED
    assert user_sidecar_path(record, "ana").read_bytes() == others


def test_the_position_stored_is_answered_whoever_wrote_it(site: Site, record: Path) -> None:  # noqa: F811
    """**Test steps:**

    * ask before anything was watched, then after another program wrote a position
    """
    before = json.loads(get(site).body)
    document = RehuDocument.load(record, username="ioan")
    document.set_user_field("ioan", "progress", {VIDEO: {"position": 70.0}})
    document.save(record)

    assert before == {"position": 0.0, "percent": None}
    assert json.loads(get(site).body) == {"position": 70.0, "percent": 70}


@mark.parametrize(("marks", "percent"), [(True, 100), (False, 99)])
def test_the_end_makes_a_video_viewed_when_the_agents_setting_says_so(
    site: Site,  # noqa: F811
    record: Path,
    marks: bool,
    percent: int,
) -> None:
    """**Test steps:**

    * write a position at a video's end with the setting on, then off
    """
    site.catalog.state = replace(site.catalog.state, watch_rules=WatchRules(marks, True))

    answer = post(site, position=99.5)

    assert json.loads(answer.body)["percent"] == percent
    assert read_progress(RehuDocument.load(record, username="ioan"), "ioan")[VIDEO].viewed is marks


def test_the_record_is_opened_as_the_agents_user(site: Site, record: Path, mocker: MockerFixture) -> None:  # noqa: F811
    """A record of an older format files its owner's flags under who opens it, who is not the device's user.

    **Test steps:**

    * write as a device of ioan's while the agent's user is ana
    """
    site.catalog.state = replace(site.catalog.state, agent_username="ana")
    write = mocker.patch.object(video_progress, "record_progress")

    post(site)

    write.assert_called_once_with(
        record, "ioan", VIDEO, 10.0, 100.0, rules=site.catalog.state.watch_rules, current_username="ana"
    )


def test_a_length_the_player_does_not_know_is_left_out(site: Site, record: Path) -> None:  # noqa: F811
    """**Test steps:**

    * write a position with no length
    """
    assert post(site, duration=None).status == 200
    assert read_progress(RehuDocument.load(record, username="ioan"), "ioan")[VIDEO].duration is None


def test_the_agents_token_is_refused(site: Site, record: Path) -> None:  # noqa: F811
    """It names no user.

    **Test steps:**

    * write and ask with the token
    """
    assert post(site, headers=AGENT).status == 403
    assert ask(site.app, BRUSHES, AGENT, query=urlencode({"file": VIDEO})).status == 403
    assert not user_sidecar_path(record, "ioan").exists()


@mark.parametrize(
    "path",
    [
        f"/progress/{UUID(int=8)}/Krita Brushes #1/info.rehu",
        "/progress/none/Krita Brushes #1/info.rehu",
        f"/progress/{ONLINE}/none.rehu",
        f"/progress/{ONLINE}/pack.rehu",
    ],
)
def test_what_is_no_tutorial_of_the_catalog_is_not_found(site: Site, path: str) -> None:  # noqa: F811
    """**Test steps:**

    * write under an unknown root, a root that is no id, an unknown record, and a record that is no tutorial
    """
    assert (post(site, path).status, get(site, path).status) == (404, 404)


def test_with_no_catalog_open_nothing_is_found(site: Site) -> None:  # noqa: F811
    """**Test steps:**

    * close the catalog and write
    """
    site.catalog.state = replace(site.catalog.state, files=None)

    assert post(site).status == 404


@mark.parametrize(
    "form",
    [
        {"file": "../lesson.mp4"},
        {"file": "notes.md"},
        {"file": ""},
        {"position": -1.0},
        {"position": "nan"},
        {"position": "soon"},
        {"duration": 0.0},
        {"duration": "inf"},
    ],
)
def test_what_a_player_never_sends_is_refused(site: Site, record: Path, form: dict[str, Any]) -> None:  # noqa: F811
    """**Test steps:**

    * write a key outside the record, one of no video, none, and positions and lengths that are none
    """
    assert post(site, **form).status == 422
    assert not user_sidecar_path(record, "ioan").exists()


def test_an_offline_root_is_told_at_once(site: Site, mocker: MockerFixture) -> None:  # noqa: F811
    """**Test steps:**

    * write under it and verify no record is read
    """
    write = mocker.patch.object(video_progress, "record_progress")

    assert post(site, f"/progress/{OFFLINE}/Inking/info.rehu").status == 503
    write.assert_not_called()


def test_a_catalog_that_cannot_be_read_is_said(site: Site, record: Path) -> None:  # noqa: F811
    """**Test steps:**

    * break the cache and write
    """
    site.files.cache_path.write_bytes(b"not a database, not a database")

    assert post(site).status == 503
    assert not user_sidecar_path(record, "ioan").exists()


@mark.parametrize(
    ("error", "status"),
    [(RecordLockedError(Path("info.rehu"), None), 503), (OSError("gone"), 503), (ValueError("newer"), 409)],
)
def test_a_record_that_cannot_be_written_is_said(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    site: Site,  # noqa: F811
    record: Path,
    mocker: MockerFixture,
    caplog: LogCaptureFixture,
    error: Exception,
    status: int,
) -> None:
    """**Test steps:**

    * fail the write by a held lock, a share gone and a newer format
    * verify the answer, with no folder of this machine in it, and the log
    """
    mocker.patch.object(video_progress, "record_progress", side_effect=error)

    answer = post(site)

    assert answer.status == status
    assert str(record.parent) not in answer.body
    assert str(error) in caplog.text


def test_a_record_that_cannot_be_read_is_said(site: Site, record: Path) -> None:  # noqa: F811
    """**Test steps:**

    * break the record and ask, then remove it and ask
    """
    record.write_text("no record", encoding="utf-8")
    broken = get(site).status
    record.unlink()

    assert (broken, get(site).status) == (409, 503)


def test_a_legacy_record_keeps_no_position(site: Site, record: Path, mocker: MockerFixture) -> None:  # noqa: F811
    """**Test steps:**

    * write one whose record is a ``.tc`` and verify nothing is written
    """
    mocker.patch.object(video_progress, "is_legacy_record_name", return_value=True)

    assert post(site).status == 409
    assert not user_sidecar_path(record, "ioan").exists()


def test_the_app_answers_under_the_pages_address(site: Site) -> None:  # noqa: F811
    """A device not logged in gets nothing.

    **Test steps:**

    * write with no session
    """
    site.logins.session.return_value = None
    app = create_app(site.catalog, site.logins, site.logins, "secret", PORT)

    assert ask(app, BRUSHES, {}, method="POST", form="file=a.mp4&position=1").status == 401
