"""Tests for the detector in a server on this computer (#324): where images may go, and what an answer has to be.

The server is a stand-in for ``requests``' session; one test talks to a real one on localhost.
"""

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, Final
from unittest.mock import MagicMock

import requests
from PIL import Image
from pytest import fixture, mark, param, raises
from pytest_mock import MockerFixture
from rehuco_core import BlurBox, BlurClass, ModelIdentity, StepUnavailableError
from rehuco_vision import ServerDetector, server_address
from rehuco_vision.server_detector import RETRY_SECONDS

ADDRESS: Final = "http://localhost:8080/infer"
IMAGE: Final = Image.new("RGB", (200, 100))


def said(*regions: dict[str, Any]) -> bytes:
    """An answer.

    :param regions: the regions in it.
    :returns: it, encoded.
    """
    return json.dumps({"prediction": [list(regions)], "success": True}).encode()


@fixture(name="session")
def fixture_session(mocker: MockerFixture) -> MagicMock:
    """The stand-in session, answering that there is nothing.

    :param mocker: pytest-mock fixture.
    :returns: it.
    """
    session = mocker.patch("rehuco_vision.server_detector.requests.Session").return_value.__enter__.return_value
    answer_with(session, said())
    return session


def answer_with(session: MagicMock, answer: bytes, status: int = 200) -> None:
    """Have the session answer.

    :param session: the session.
    :param answer: the answer's body.
    :param status: its status.
    """
    response = session.post.return_value.__enter__.return_value
    response.status_code = status
    response.iter_content.side_effect = lambda size: (answer[at : at + size] for at in range(0, len(answer), size))


# region Where images may go


@mark.parametrize(
    "address", [ADDRESS, "http://127.0.0.1:8080", "https://[::1]/infer", "http://127.8.8.8", f" {ADDRESS} "]
)
def test_an_address_on_this_computer_is_taken(address: str) -> None:
    """Loopback addresses are this computer, by any of their names.

    **Test steps:**

    * check an address
    * verify it comes back without the spaces around it
    """
    assert server_address(address) == address.strip()


@mark.parametrize(
    ("address", "reason"),
    [
        param("http://192.168.1.9:8080/infer", "never to 192.168.1.9", id="another computer"),
        param("http://localhost.example.com/", "never to localhost.example.com", id="a name that begins like it"),
        param("http://localhost@example.com/", "never to example.com", id="a user called localhost"),
        param(r"http://example.com\@localhost/", "never to example.com", id="a host before a backslash"),
        param("http://example.com\t\\@localhost/", "never to example.com", id="a host before a tab and a backslash"),
        param("http://\u24dbocalhost/", "is not an address", id="a name no host can have"),
        param("http://0.0.0.0/", "never to 0.0.0.0", id="every address"),
        param("localhost:8080", "must begin with http", id="no scheme"),
        param("file:///etc/passwd", "must begin with http", id="a file"),
        param("http://", "must begin with http", id="no host"),
        param("http://localhost:port", "is not an address", id="no port number"),
        param("http://[::1", "is not an address", id="half an address"),
        param("", "must begin with http", id="empty"),
    ],
)
def test_no_other_address_is(address: str, reason: str) -> None:
    """The images are never sent to another computer.

    **Test steps:**

    * check an address, and make a detector of it
    * verify both refuse it with the reason
    """
    with raises(ValueError, match=reason):
        server_address(address)
    with raises(ValueError, match=reason):
        ServerDetector(address)


def test_no_proxy_and_no_redirect_takes_them_elsewhere(session: MagicMock) -> None:
    """A proxy of the environment's is not asked, and a server that points elsewhere is not followed.

    **Test steps:**

    * look at an image, and verify how it was posted
    * have the server answer with a redirect, and verify the refusal
    """
    detector = ServerDetector(ADDRESS)
    assert not detector.blur_regions(IMAGE)
    assert session.trust_env is False
    assert session.post.call_args.args == (ADDRESS,)
    assert session.post.call_args.kwargs["allow_redirects"] is False
    assert list(session.post.call_args.kwargs["files"]) == ["f1"]

    answer_with(session, b"", 302)
    with raises(StepUnavailableError, match="answered with status 302"):
        detector.blur_regions(IMAGE)


# endregion

# region What is answered


def test_the_boxes_are_said_in_parts_of_the_image(session: MagicMock) -> None:
    """Pixels become parts of the image, cut at its edges; a class that is none to blur, a covered part and a box of no
    size are left out.

    **Test steps:**

    * answer with a box partly outside a 200 by 100 image, a face, a covered breast, and a box with no width
    * verify the one box
    """
    answer_with(
        session,
        said(
            {"class": "FEMALE_BREAST_EXPOSED", "score": 0.5, "box": [150, 20, 100, 40]},
            {"class": "FACE_FEMALE", "score": 0.9, "box": [0, 0, 50, 50]},
            {"class": "FEMALE_BREAST_COVERED", "score": 0.9, "box": [0, 0, 50, 50]},
            {"class": "FEMALE_BREAST_EXPOSED", "score": 0.9, "box": [10, 10, 0, 40]},
        ),
    )

    detector = ServerDetector(ADDRESS)

    assert detector.blur_regions(IMAGE) == (BlurBox(BlurClass.FEMALE_NIPPLES, 0.5, 0.75, 0.2, 1.0, 0.6),)
    assert detector.blur_region_model == ModelIdentity(ADDRESS)


@mark.parametrize(
    "answer",
    [
        param(b"<html>", id="a page"),
        param(b"[]", id="a list"),
        param(b"null", id="nothing"),
        param(b'{"prediction": []}', id="no image"),
        param(said({"class": "penis", "score": 0.9}), id="no box"),
        param(said({"class": "penis", "score": 0.9, "box": [1, 2, 3]}), id="three edges"),
        param(said({"class": "penis", "score": 90, "box": [1, 2, 3, 4]}), id="a score in percent"),
        param(said({"class": "penis", "score": float("nan"), "box": [1, 2, 3, 4]}), id="a score that is no number"),
        param(said({"class": "penis", "score": 0.9, "box": [10**400, 2, 3, 4]}), id="a number too large"),
        param(b"[" * 100_000, id="nested without end"),
        param(b" " * (5 * 1024 * 1024) + said(), id="longer than any answer"),
    ],
)
def test_an_answer_in_another_format_is_refused(session: MagicMock, answer: bytes) -> None:
    """Something else on that port is not taken for a detector that finds nothing.

    **Test steps:**

    * answer with something else
    * verify the refusal
    """
    answer_with(session, answer)

    with raises(StepUnavailableError, match="answers in another format"):
        ServerDetector(ADDRESS).blur_regions(IMAGE)


@mark.parametrize("error", [requests.ConnectionError("refused"), requests.ReadTimeout("slow")])
def test_a_server_that_is_off_is_not_asked_for_every_image(
    session: MagicMock, mocker: MockerFixture, error: Exception
) -> None:
    """Each try takes seconds and a scan has thousands of images, so for a while the images fail at once.

    **Test steps:**

    * verify a server not asked yet is not refused, have it not answer, look at two images, and verify it was asked once
    * verify it is refused meanwhile without an image
    * let the while pass and have it answer, and verify it is asked again, for each image
    """
    clock = mocker.patch("rehuco_vision.server_detector.time.monotonic", return_value=1000.0)
    detector = ServerDetector(ADDRESS)
    detector.check_blur_regions()
    session.post.side_effect = error

    for _ in range(2):
        with raises(StepUnavailableError, match="does not answer"):
            detector.blur_regions(IMAGE)
    assert session.post.call_count == 1
    with raises(StepUnavailableError, match="does not answer"):
        detector.check_blur_regions()

    clock.return_value += RETRY_SECONDS
    session.post.side_effect = None
    detector.check_blur_regions()
    assert [detector.blur_regions(IMAGE) for _ in range(2)] == [(), ()]
    assert session.post.call_count == 3


# endregion

# region A real server


class Handler(BaseHTTPRequestHandler):
    """Answers any image with one box over its left half."""

    def do_POST(self) -> None:  # pylint: disable=invalid-name
        """Take an image."""
        body = self.rfile.read(int(self.headers["Content-Length"]))
        found = said({"class": "MALE_GENITALIA_EXPOSED", "score": 0.75, "box": [0, 0, 100, 100]})
        self.send_response(200 if b'name="f1"' in body and b"\xff\xd8\xff" in body else 400)
        self.end_headers()
        self.wfile.write(found)

    def log_message(self, format: str, *args: Any) -> None:  # pylint: disable=redefined-builtin
        """Say nothing.

        :param format: what would be said.
        :param args: what about.
        """


@fixture(name="server")
def fixture_server() -> Iterator[HTTPServer]:
    """A server on a free port of localhost, stopped as the test ends.

    :returns: it.
    """
    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    yield server
    server.shutdown()
    thread.join()
    server.server_close()


def test_an_image_goes_to_a_real_server_and_back(server: HTTPServer) -> None:
    """The form's file is a JPEG under the name NudeNet's server reads.

    **Test steps:**

    * post an image to a server on localhost
    * verify the box it answers with
    """
    detector = ServerDetector(f"http://127.0.0.1:{server.server_port}/infer")

    found = detector.blur_regions(IMAGE)

    assert found == (BlurBox(BlurClass.MALE_GENITALS, 0.75, 0.0, 0.0, 0.5, 1.0),)


# endregion
