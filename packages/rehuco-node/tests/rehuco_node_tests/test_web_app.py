"""Tests for the node's web app: what answers anyone and what needs the token (#515)."""

import asyncio
import json
from collections.abc import MutableMapping
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import FastAPI
from pytest import mark
from pytest_mock import MockerFixture
from rehuco_node import __version__
from rehuco_node.client_presence import ClientPresence
from rehuco_node.served_catalog import CatalogState, ServedRoot
from rehuco_node.web_app import authorized, create_app


def get(app: FastAPI, path: str, authorization: str | None = None) -> tuple[int, Any]:
    """Ask the app for ``path`` without a server.

    :param app: the app.
    :param path: the path.
    :param authorization: the ``Authorization`` header, if any.
    :returns: the status code and the parsed body.
    """
    headers = [] if authorization is None else [(b"authorization", authorization.encode())]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "https",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": headers,
        "client": ("127.0.0.1", 1),
        "server": ("127.0.0.1", 8348),
    }
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: MutableMapping[str, Any]) -> None:
        sent.append(dict(message))

    asyncio.run(app(scope, receive, send))
    body = b"".join(message.get("body", b"") for message in sent[1:])
    return sent[0]["status"], json.loads(body)


def test_status_answers_anyone(mocker: MockerFixture) -> None:
    """``/status`` needs no token, and says the version, the roots by label and the client count, no path.

    **Test steps:**

    * build the app over a catalog with two roots and one device seen
    * ask for the status with no header
    """
    roots = (ServedRoot("Tutorials", True, uuid4(), Path("x")), ServedRoot("Art", False, uuid4(), Path("y")))
    catalog = mocker.Mock(state=CatalogState(True, roots))
    clients = ClientPresence()
    clients.seen("ipad")

    code, body = get(create_app(catalog, clients, mocker.Mock(), "secret", 8348), "/status")

    assert code == 200
    assert body["version"] == __version__
    assert body["uptime_seconds"] >= 0
    assert body["catalog_open"] is True
    assert body["roots"] == [{"label": "Tutorials", "reachable": True}, {"label": "Art", "reachable": False}]
    assert body["clients"] == 1


@mark.parametrize("authorization", [None, "Bearer wrong", "secret", "Basic secret"])
def test_everything_else_is_refused_without_the_token(mocker: MockerFixture, authorization: str | None) -> None:
    """Any other path answers 401 without the right token, whether it exists or not.

    **Test steps:**

    * ask for an unknown path with no or a wrong header
    """
    app = create_app(mocker.Mock(state=CatalogState()), ClientPresence(), mocker.Mock(), "secret", 8348)

    assert get(app, "/anything", authorization)[0] == 401
    assert get(app, "/docs", authorization)[0] == 401


def test_the_token_lets_a_request_through(mocker: MockerFixture) -> None:
    """With the token an unknown path is simply not found: the app serves no docs pages.

    **Test steps:**

    * ask for ``/docs`` with the token
    """
    app = create_app(mocker.Mock(state=CatalogState()), ClientPresence(), mocker.Mock(), "secret", 8348)

    assert get(app, "/docs", "Bearer secret")[0] == 404


@mark.parametrize("token", [None, ""])
def test_no_token_lets_nothing_in(token: str | None) -> None:
    """A node started without a token accepts no header, an empty bearer included.

    **Test steps:**

    * ask whether an empty bearer is authorized
    """
    assert not authorized("Bearer ", token)


def test_a_device_is_counted_for_a_minute() -> None:
    """A device counts from its last request until a minute has passed.

    **Test steps:**

    * see two devices, one again later
    * count at moments before and after their minute ends
    """
    clients = ClientPresence()
    clients.seen("a", 0.0)
    clients.seen("b", 0.0)
    clients.seen("a", 30.0)

    assert clients.count(59.0) == 2
    assert clients.count(60.0) == 1
    assert clients.count(90.0) == 0


def test_a_forgotten_device_is_not_counted() -> None:
    """A device can stop being counted before its minute is over.

    **Test steps:**

    * see a device, forget it, and forget one never seen
    """
    clients = ClientPresence()
    clients.seen("a", 0.0)

    clients.forget("a")
    clients.forget("b")

    assert clients.count(0.0) == 0
