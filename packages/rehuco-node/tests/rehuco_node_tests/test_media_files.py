"""Tests for a record's files over HTTP with Range (#433)."""

import asyncio
import os
import sys
from collections.abc import MutableMapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from fastapi import FastAPI
from pytest import LogCaptureFixture, fixture, mark
from pytest_mock import MockerFixture
from rehuco_node import media_files
from rehuco_node.client_presence import ClientPresence
from rehuco_node.logins import DeviceSession
from rehuco_node.media_files import content_file, media_type
from rehuco_node.served_catalog import CatalogState, ServedRoot
from rehuco_node.web_app import create_app

PORT = 8348
AGENT = {"authorization": "Bearer secret"}
VIDEO = bytes(range(256)) * 4


@dataclass(frozen=True)
class Answer:
    """What the app answered.

    :param status: the HTTP status.
    :param headers: the headers, their names in lower case.
    :param body: the body.
    """

    status: int
    headers: dict[str, str]
    body: bytes


def ask(app: FastAPI, path: str, headers: dict[str, str] | None = None, *, method: str = "GET") -> Answer:
    """Make one request of the app, without a server.

    :param app: the app.
    :param path: the path, already decoded, as a server hands it on.
    :param headers: the request's headers; the agent's token when not given.
    :param method: the HTTP method.
    :returns: the answer.
    """
    sent: list[dict[str, Any]] = []
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method,
        "scheme": "https",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(name.encode(), value.encode()) for name, value in (AGENT if headers is None else headers).items()],
        "client": ("127.0.0.1", 1),
        "server": ("127.0.0.1", PORT),
    }

    async def talk() -> None:
        asked = False

        async def receive() -> dict[str, Any]:
            nonlocal asked
            if asked:
                # a client that stays: the file's answer listens for one that leaves
                await asyncio.Event().wait()
            asked = True
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message: MutableMapping[str, Any]) -> None:
            sent.append(dict(message))

        await app(scope, receive, send)

    asyncio.run(talk())
    return Answer(
        sent[0]["status"],
        {name.decode(): value.decode() for name, value in sent[0]["headers"]},
        b"".join(message.get("body", b"") for message in sent[1:]),
    )


@fixture
def root(tmp_path: Path) -> Path:
    """A root's folder holding one tutorial, with a file outside it."""
    folder = tmp_path / "root"
    tutorial = folder / "Blender Basics"
    tutorial.mkdir(parents=True)
    (tutorial / "01 intro.mp4").write_bytes(VIDEO)
    (tutorial / "info.rehu").write_text("{}", encoding="utf-8")
    (tutorial / "info00.jpg").write_bytes(b"jpg")
    (tutorial / "page.html").write_text("<script></script>", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("secret", encoding="utf-8")
    return folder


@fixture
def root_id() -> UUID:
    """The root's id."""
    return uuid4()


@fixture
def logins(mocker: MockerFixture) -> Any:
    """The logins, knowing one device's session, ``good``."""
    session = DeviceSession(7, "ioan", False, 0.0)
    return mocker.Mock(session=lambda token: session if token == "good" else None)


@fixture
def app(root: Path, root_id: UUID, logins: Any, mocker: MockerFixture) -> FastAPI:
    """The app over a catalog of that root and one that is offline."""
    roots = (ServedRoot("Tutorials", True, root_id, root), ServedRoot("Art", False, UUID(int=1), root))
    return create_app(mocker.Mock(state=CatalogState(True, roots)), ClientPresence(), logins, "secret", PORT)


# region requests


def test_a_file_is_served_whole_under_its_own_type(app: FastAPI, root_id: UUID) -> None:
    """A video comes with its type and length, and says it can be asked for in ranges.

    **Test steps:**

    * ask for a video with no range, then for its headers alone
    """
    path = f"/media/{root_id}/Blender Basics/01 intro.mp4"

    whole = ask(app, path)
    head = ask(app, path, method="HEAD")

    assert (whole.status, whole.body) == (200, VIDEO)
    assert whole.headers["content-type"] == "video/mp4"
    assert whole.headers["accept-ranges"] == "bytes"
    assert whole.headers["x-content-type-options"] == "nosniff"
    assert "content-security-policy" not in whole.headers
    assert (head.status, head.body) == (200, b"")
    assert head.headers["content-length"] == str(len(VIDEO))


@mark.parametrize(
    ("asked", "start", "end"),
    [("bytes=0-1", 0, 2), ("bytes=1000-", 1000, 1024), ("bytes=-10", 1014, 1024), ("bytes=5-9", 5, 10)],
)
def test_a_range_is_served_alone(app: FastAPI, root_id: UUID, asked: str, start: int, end: int) -> None:
    """A player's probe, a seek and a range from the end get those bytes and no others.

    **Test steps:**

    * ask for each range
    """
    answer = ask(app, f"/media/{root_id}/Blender Basics/01 intro.mp4", AGENT | {"range": asked})

    assert answer.status == 206
    assert answer.headers["content-range"] == f"bytes {start}-{end - 1}/1024"
    assert answer.body == VIDEO[start:end]


def test_a_range_past_the_end_is_refused(app: FastAPI, root_id: UUID) -> None:
    """A range the file does not have is said to be one.

    **Test steps:**

    * ask for bytes past the end
    """
    assert ask(app, f"/media/{root_id}/Blender Basics/01 intro.mp4", AGENT | {"range": "bytes=2000-"}).status == 416


def test_a_logged_in_device_is_served_and_no_one_else(app: FastAPI, root_id: UUID) -> None:
    """The session's cookie is enough, as a page's video sends it; with none the file is refused.

    **Test steps:**

    * ask with a good cookie, a wrong one and none
    """
    path = f"/media/{root_id}/Blender Basics/info00.jpg"

    assert ask(app, path, {"cookie": "rehuco_session_8348=good"}).body == b"jpg"
    assert ask(app, path, {"cookie": "rehuco_session_8348=wrong"}).status == 401
    assert ask(app, path, {}).status == 401


def test_a_page_cannot_run_scripts(app: FastAPI, root_id: UUID) -> None:
    """A tutorial's HTML file is shown sandboxed: its scripts would act as the logged-in user.

    **Test steps:**

    * ask for a page
    """
    answer = ask(app, f"/media/{root_id}/Blender Basics/page.html")

    assert answer.status == 200
    assert answer.headers["content-security-policy"] == "sandbox"


@mark.parametrize(
    "relative",
    [
        "Blender Basics/info.rehu",
        "Blender Basics/missing.mp4",
        "Blender Basics",
        "",
        "../secret.txt",
        "Blender Basics/../../secret.txt",
        "nul\0byte.mp4",
    ],
)
def test_what_is_not_a_content_file_is_not_found(app: FastAPI, root_id: UUID, relative: str) -> None:
    """A record, a folder, a file that is not there and one outside the root all read the same.

    **Test steps:**

    * ask for each
    """
    assert ask(app, f"/media/{root_id}/{relative}").status == 404


def test_a_root_must_be_the_catalogs_and_online(app: FastAPI, mocker: MockerFixture) -> None:
    """A root the open catalog does not have is not found; one offline is said to be, with no look at its disk.

    **Test steps:**

    * ask under an unknown id, a malformed one and the offline root's
    """
    looked = mocker.spy(media_files, "content_file")

    assert ask(app, f"/media/{uuid4()}/a.mp4").status == 404
    assert ask(app, "/media/tutorials/a.mp4").status == 404
    assert ask(app, f"/media/{UUID(int=1)}/Blender Basics/01 intro.mp4").status == 503
    looked.assert_not_called()


def test_a_file_that_cannot_be_opened_is_said_so(
    app: FastAPI, root_id: UUID, mocker: MockerFixture, caplog: LogCaptureFixture
) -> None:
    """A file another program holds answers 503 and one line in the log.

    **Test steps:**

    * make opening the file fail, and ask for it
    """
    mocker.patch("starlette.responses._open_regular_file", side_effect=PermissionError("held"))

    answer = ask(app, f"/media/{root_id}/Blender Basics/01 intro.mp4")

    assert answer.status == 503
    assert "could not serve" in caplog.text


# endregion

# region content_file


def test_an_absolute_path_is_refused_before_the_disk_is_touched(root: Path, mocker: MockerFixture) -> None:
    """A path that leaves the root reaches no other folder or server.

    **Test steps:**

    * ask for paths elsewhere while watching the disk's lookup
    """
    looked = mocker.spy(os.path, "realpath")

    assert content_file(root, "/etc/passwd") is None
    assert content_file(root, "//server/share/a.mp4") is None
    assert content_file(root, "../root2/a.mp4") is None
    looked.assert_not_called()


@mark.windows
@mark.parametrize("relative", ["info.rehu.", "info.rehu ", "info.rehu::$DATA", "INFO.REHU"])
def test_another_spelling_of_a_record_is_still_a_record(root: Path, relative: str) -> None:
    """Windows opens a record by names that do not end in ``.rehu``; none of them is served.

    **Test steps:**

    * check that each spelling opens the record, then ask for it
    """
    folder = root / "Blender Basics"
    assert os.path.isfile(f"{folder}{os.sep}{relative}")

    assert content_file(root, f"Blender Basics/{relative}") is None


def test_a_named_stream_is_refused_on_windows(root: Path, mocker: MockerFixture) -> None:
    """Windows opens ``info.rehu:name`` as a stream of the record, so a path with a colon is not looked up there.

    **Test steps:**

    * as Windows, ask for a stream of a video while watching the disk's lookup
    """
    mocker.patch.object(sys, "platform", "win32")
    looked = mocker.spy(os.path, "realpath")

    assert content_file(root, "Blender Basics/01 intro.mp4:extra") is None
    looked.assert_not_called()


def test_a_link_out_of_the_root_is_not_followed(root: Path, mocker: MockerFixture) -> None:
    """A file reached by a link counts by where it really is.

    **Test steps:**

    * make the lookup answer a file outside the root for a name inside it
    """
    outside = str(root.parent / "secret.txt")
    mocker.patch.object(os.path, "realpath", side_effect=lambda path, strict: outside if path != root else str(root))

    assert content_file(root, "Blender Basics/link.txt") is None


# endregion

# region media_type


@mark.parametrize(
    ("filename", "expected"),
    [
        ("a.MP4", "video/mp4"),
        ("a.m4v", "video/mp4"),
        ("a.ts", "video/mp2t"),
        ("a.pdf", "application/pdf"),
        ("a.zip", "application/zip"),
        ("a.webp", "image/webp"),
        ("a.tar.gz", "application/octet-stream"),
        ("a.blend", "application/octet-stream"),
        ("README", "application/octet-stream"),
    ],
)
def test_a_files_type_is_the_same_on_every_machine(filename: str, expected: str) -> None:
    """The type comes from the name, never from what the machine's registry says of it.

    **Test steps:**

    * ask for each name's type
    """
    assert media_type(filename) == expected


# endregion
