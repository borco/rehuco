"""Tests for logging in to the node's web pages: the link, the cookie, who may ask what (#422)."""

import asyncio
import json
import logging
from collections.abc import MutableMapping
from dataclasses import dataclass
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from pytest import LogCaptureFixture, fixture, mark
from pytest_mock import MockerFixture
from rehuco_core import AppFolders
from rehuco_node import web_templates
from rehuco_node.client_presence import ClientPresence
from rehuco_node.logins import LoginStore, LoginStoreError, PasswordState
from rehuco_node.served_catalog import CatalogState
from rehuco_node.web_app import NOT_LOGGED_IN_TEXT, REFUSED_TEXT, UNUSABLE_TEXT, create_app

PORT = 8348
COOKIE = "rehuco_session_8348"
AGENT = {"authorization": "Bearer secret"}


@dataclass(frozen=True)
class Answer:
    """What the app answered.

    :param status: the HTTP status.
    :param headers: the headers, their names in lower case.
    :param body: the body.
    """

    status: int
    headers: dict[str, str]
    body: str

    @property
    def data(self) -> Any:
        """The body as JSON."""
        return json.loads(self.body)

    @property
    def token(self) -> str:
        """The session's token, from the cookie set."""
        return SimpleCookie(self.headers["set-cookie"])[COOKIE].value


def ask(  # pylint: disable=too-many-arguments
    app: FastAPI,
    path: str,
    headers: dict[str, str] | None = None,
    *,
    method: str = "GET",
    query: str = "",
    body: object = None,
    form: str | None = None,
) -> Answer:
    """Make one request of the app, without a server.

    :param app: the app.
    :param path: the path.
    :param headers: the request's headers.
    :param method: the HTTP method.
    :param query: the query string.
    :param body: what is sent, as JSON.
    :param form: what is sent instead, as a page's form encodes it.
    :returns: the answer.
    """
    sent: list[dict[str, Any]] = []
    content_type = "application/json" if form is None else "application/x-www-form-urlencoded"
    content = json.dumps(body) if form is None else form
    given = {"content-type": content_type} | (headers or {})
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "https",
        "path": path,
        "raw_path": path.encode(),
        "query_string": query.encode(),
        "root_path": "",
        "headers": [(name.encode(), value.encode()) for name, value in given.items()],
        "client": ("127.0.0.1", 1),
        "server": ("127.0.0.1", PORT),
    }

    unread = [content.encode()]

    async def receive() -> dict[str, Any]:
        if not unread:
            # a client that stays: a file's answer listens for one that leaves
            await asyncio.Event().wait()
        return {"type": "http.request", "body": unread.pop(), "more_body": False}

    async def send(message: MutableMapping[str, Any]) -> None:
        sent.append(dict(message))

    asyncio.run(app(scope, receive, send))
    return Answer(
        sent[0]["status"],
        {name.decode(): value.decode() for name, value in sent[0]["headers"]},
        b"".join(message.get("body", b"") for message in sent[1:]).decode(),
    )


def with_cookie(token: str) -> dict[str, str]:
    """A device's headers.

    :param token: its session's token.
    """
    return {"cookie": f"{COOKIE}={token}"}


@fixture
def logins(tmp_path: Path) -> LoginStore:
    """The passwords and sessions, in an empty folder."""
    return LoginStore(AppFolders.single(tmp_path))


@fixture
def app(logins: LoginStore, mocker: MockerFixture) -> FastAPI:
    """The app over them, with no catalog open."""
    return create_app(mocker.Mock(state=CatalogState()), ClientPresence(), logins, "secret", PORT)


def log_in(app: FastAPI, logins: LoginStore, username: str = "ioan", *, admin: bool = False) -> str:
    """Log a device in through the login page.

    :param app: the app.
    :param logins: the store behind it.
    :param username: the user.
    :param admin: whether as an admin.
    :returns: the session's token.
    """
    return ask(app, "/login", query=f"otp={logins.issue_typed(username, 1, admin=admin)}").token


@mark.parametrize("username", ["ioan", "ana"])
def test_a_browser_logging_in_again_counts_once(logins: LoginStore, mocker: MockerFixture, username: str) -> None:
    """A login from a browser that already has a session ends that session, whoever it logs in as.

    **Test steps:**

    * log a browser in, then again with a new password and the first session's cookie
    * verify the first session is refused and the second works, then that only the second is counted
    """
    clients = ClientPresence()
    app = create_app(mocker.Mock(state=CatalogState()), clients, logins, "secret", PORT)
    first = with_cookie(log_in(app, logins))
    ask(app, "/", first)

    second = ask(app, "/login", first, query=f"otp={logins.issue_typed(username, 1)}").token

    assert clients.count() == 0
    assert ask(app, "/", first).status == 401
    assert ask(app, "/", with_cookie(second)).status == 200
    assert clients.count() == 1


def test_two_browsers_count_as_two(logins: LoginStore, mocker: MockerFixture) -> None:
    """Each browser keeps its own session, the same user's too.

    **Test steps:**

    * log the same user in from two browsers
    * verify both sessions work and both are counted
    """
    clients = ClientPresence()
    app = create_app(mocker.Mock(state=CatalogState()), clients, logins, "secret", PORT)

    for token in (log_in(app, logins), log_in(app, logins)):
        assert ask(app, "/", with_cookie(token)).status == 200

    assert clients.count() == 2


def test_a_session_that_cannot_be_ended_still_logs_in(app: FastAPI, logins: LoginStore, mocker: MockerFixture) -> None:
    """The password is spent by then, so the browser gets its new session all the same.

    **Test steps:**

    * log a browser in, make ending a session fail, and log it in again
    * verify it is redirected home with a session that works
    """
    first = with_cookie(log_in(app, logins))
    mocker.patch.object(logins, "revoke", side_effect=LoginStoreError("locked"))

    answer = ask(app, "/login", first, query=f"otp={logins.issue_typed('ioan', 1)}")

    assert answer.status == 303
    assert ask(app, "/", with_cookie(answer.token)).status == 200


def test_each_login_is_logged_with_its_spent_password(
    app: FastAPI, logins: LoginStore, caplog: LogCaptureFixture
) -> None:
    """A login names the user, the password it used up and the session; a refused password is not logged.

    **Test steps:**

    * log in with a password typed in lower case without its dash, then open the same link again
    * verify one record, naming the password as it was shown, and none for the refusal
    """
    caplog.set_level(logging.INFO, logger="rehuco_node")
    code = logins.issue_typed("ioan", 1)

    ask(app, "/login", query=f"otp={code.replace('-', '').lower()}")
    ask(app, "/login", query=f"otp={code}")

    assert caplog.messages == [f"a device logged in as ioan with password {code}, session 1"]


def test_the_link_logs_a_device_in_once(app: FastAPI, logins: LoginStore) -> None:
    """The link sets the cookie and leaves for the home page, which knows the user; opened again elsewhere it is
    refused.

    **Test steps:**

    * ask for a password as the agent and open its link with no cookie
    * verify the redirect and every attribute of the cookie, then the home page with it
    * open the link again with no cookie
    """
    issued = ask(app, "/otp", AGENT, method="POST", body={"username": "ioan", "lifetime_seconds": 60}).data
    link = f"otp={issued['otp']}"

    answer = ask(app, "/login", query=link)

    assert (answer.status, answer.headers["location"]) == (303, "/")
    assert answer.headers["cache-control"] == "no-store"
    cookie = SimpleCookie(answer.headers["set-cookie"])[COOKIE]
    assert cookie["httponly"] and cookie["secure"]
    assert (cookie["samesite"], cookie["path"], cookie["max-age"]) == ("lax", "/", str(30 * 24 * 60 * 60))
    home = ask(app, "/", with_cookie(answer.token))
    assert home.status == 200
    assert "<li>ioan</li>" in home.body
    assert not logins.sessions()[0].admin

    again = ask(app, "/login", query=link)
    assert again.status == 403
    assert REFUSED_TEXT in again.body
    assert "set-cookie" not in again.headers


def test_the_login_page_without_a_password(app: FastAPI, logins: LoginStore) -> None:
    """A device not logged in is told so and offered the form; one that is goes home, also when it opens a spent link.

    **Test steps:**

    * open the page with no password, then as a logged-in device, with none and with a bad one
    """
    answer = ask(app, "/login")
    assert answer.status == 200
    assert answer.headers["cache-control"] == "no-store"
    assert NOT_LOGGED_IN_TEXT in answer.body
    assert 'name="otp"' in answer.body

    device = with_cookie(log_in(app, logins))
    for query in ("", "otp=spent"):
        answer = ask(app, "/login", device, query=query)
        assert (answer.status, answer.headers["location"]) == (303, "/")
        assert "set-cookie" not in answer.headers


def test_a_code_typed_on_the_page_logs_a_device_in(app: FastAPI, logins: LoginStore) -> None:
    """The form does what the link does: a session and the home page, or the form again when the code is refused.

    **Test steps:**

    * post a password in lower case with no dash, then the same one again from another browser, then nothing
    * verify the first gets a session that works, and the others the form
    """
    code = logins.issue_typed("ioan", 1).replace("-", "").lower()

    answer = ask(app, "/login", method="POST", form=f"otp={code}")
    assert (answer.status, answer.headers["location"]) == (303, "/")
    assert ask(app, "/", with_cookie(answer.token)).status == 200

    again = ask(app, "/login", method="POST", form=f"otp={code}")
    assert again.status == 403
    assert REFUSED_TEXT in again.body
    assert 'name="otp"' in again.body
    assert "set-cookie" not in again.headers

    empty = ask(app, "/login", method="POST", form="otp=")
    assert empty.status == 200
    assert NOT_LOGGED_IN_TEXT in empty.body


def test_the_pages_own_files_answer_anyone(app: FastAPI, mocker: MockerFixture) -> None:
    """The login page needs them before there is a session; nothing beside them is reached that way. Their types are
    right on a machine whose registry has them wrong.

    **Test steps:**

    * have the machine call every file a plain text
    * ask for each with no cookie, then for a file above their folder and for one that is not there
    """
    mocker.patch("starlette.responses.guess_type", return_value=("text/plain", None))
    for name, kind in (
        ("pico.min.css", "text/css"),
        ("site.css", "text/css"),
        ("theme.js", "text/javascript"),
        ("text_size.js", "text/javascript"),
    ):
        answer = ask(app, f"/static/{name}")
        assert answer.status == 200
        assert answer.headers["content-type"].startswith(kind)
        assert f"/static/{name}" in ask(app, "/login").body

    assert ask(app, "/static/theme_dark.svg").headers["content-type"].startswith("image/svg+xml")
    assert ask(app, "/static/../web_app.py").status == 404
    assert ask(app, "/static/none.css").status == 404
    assert ask(app, "/static").status == 401


@mark.parametrize("name", ["theme_auto.svg", "theme_light.svg", "theme_dark.svg"])
def test_the_pages_icons_are_the_apps(name: str) -> None:
    """The package ships copies, since it cannot reach the originals once installed.

    **Test steps:**

    * compare a copy with the exported icon
    """
    copy = Path(web_templates.__file__).parent / "static" / name
    original = Path(__file__).parents[4] / "design" / "icons" / name

    assert copy.read_text(encoding="utf-8") == original.read_text(encoding="utf-8")


@mark.parametrize("headers", [{}, with_cookie("wrong"), {"cookie": "rehuco_session_9000=x"}])
@mark.parametrize(("method", "path"), [("GET", "/"), ("POST", "/otp"), ("GET", "/otp/1"), ("DELETE", "/otp/1")])
def test_a_device_not_logged_in_gets_nothing(app: FastAPI, headers: dict[str, str], method: str, path: str) -> None:
    """Every path but the status and the login page is 401 without a session.

    **Test steps:**

    * ask for each with no cookie, a wrong one, and another node's
    """
    assert ask(app, path, headers, method=method).status == 401


def test_a_browser_not_logged_in_lands_on_the_login_page(app: FastAPI, logins: LoginStore) -> None:
    """A page a browser opens without a session, or with one that ended, leads to the login page; anything that is
    not a page it opens stays 401.

    **Test steps:**

    * open the home page as a browser with no cookie, and with an ended session's
    * post as a browser, and open the status
    """
    browser = {"accept": "text/html,application/xhtml+xml,*/*;q=0.8"}
    ended = browser | with_cookie(log_in(app, logins))
    logins.revoke_all()

    for headers in (browser, ended):
        answer = ask(app, "/", headers)
        assert (answer.status, answer.headers["location"]) == (303, "/login")
        assert answer.headers["cache-control"] == "no-store"
    assert NOT_LOGGED_IN_TEXT in ask(app, "/login", browser).body
    assert ask(app, "/otp", browser, method="POST").status == 401
    assert ask(app, "/status", browser).status == 200


def test_a_session_issues_no_password(app: FastAPI, logins: LoginStore) -> None:
    """The one-time passwords are the agent's alone: an admin's session can neither issue, read nor withdraw one.

    **Test steps:**

    * log in as an admin and make each request about passwords
    """
    device = with_cookie(log_in(app, logins, admin=True))
    password_id, _ = logins.issue_link("ana", 0)
    body = {"username": "ioan", "lifetime_seconds": 0}

    assert ask(app, "/otp", device, method="POST", body=body).status == 403
    assert ask(app, f"/otp/{password_id}", device).status == 403
    assert ask(app, f"/otp/{password_id}", device, method="DELETE").status == 403
    assert logins.password_state(password_id) == PasswordState.PENDING


def test_the_agent_follows_and_withdraws_a_password(app: FastAPI, logins: LoginStore) -> None:
    """The agent reads what became of a password, and takes one back.

    **Test steps:**

    * issue two; use one, withdraw the other; read both, and one that never was
    """
    body = {"username": "ioan", "lifetime_seconds": 0}
    used = ask(app, "/otp", AGENT, method="POST", body=body).data
    other = ask(app, "/otp", AGENT, method="POST", body=body).data
    assert ask(app, f"/otp/{used['id']}", AGENT).data == {"state": "pending"}

    logins.redeem(used["otp"])

    assert ask(app, f"/otp/{used['id']}", AGENT).data == {"state": "used"}
    assert ask(app, f"/otp/{used['id']}", AGENT, method="DELETE").data == {"state": "used"}
    assert ask(app, f"/otp/{other['id']}", AGENT, method="DELETE").data == {"state": "withdrawn"}
    assert ask(app, "/login", query=f"otp={other['otp']}").status == 403
    assert ask(app, "/otp/999", AGENT).status == 404
    assert ask(app, "/otp/999", AGENT, method="DELETE").status == 404


@mark.parametrize(
    "body",
    [
        {"username": "???", "lifetime_seconds": 0},
        {"username": "public", "lifetime_seconds": 0},
        {"username": "ioan", "lifetime_seconds": 601},
        {"username": "ioan"},
        {},
    ],
)
def test_a_password_that_cannot_be_issued_is_refused(app: FastAPI, body: dict[str, object]) -> None:
    """A bad name, a lifetime out of range or a missing value is 422.

    **Test steps:**

    * ask with the parameter's body
    """
    assert ask(app, "/otp", AGENT, method="POST", body=body).status == 422


def test_a_session_ended_is_refused_at_the_next_request(app: FastAPI, logins: LoginStore) -> None:
    """Revoking takes effect at once, with no restart.

    **Test steps:**

    * log in, end every session, ask for the home page
    """
    device = with_cookie(log_in(app, logins))
    assert ask(app, "/", device).status == 200

    logins.revoke_all()

    assert ask(app, "/", device).status == 401


def test_a_devices_requests_count_it(app: FastAPI, logins: LoginStore) -> None:
    """Each logged-in device counts once, however many requests it makes; the agent and strangers do not.

    **Test steps:**

    * make requests as the agent, a stranger and two devices, then read the status
    """
    ask(app, "/", AGENT)
    ask(app, "/")
    assert ask(app, "/status").data["clients"] == 0

    first, second = with_cookie(log_in(app, logins)), with_cookie(log_in(app, logins))
    for device in (first, first, second):
        ask(app, "/", device)

    assert ask(app, "/status").data["clients"] == 2


def test_the_name_shown_is_text(app: FastAPI, logins: LoginStore) -> None:
    """A username is escaped in the page, and the agent, no device, is told none is logged in.

    **Test steps:**

    * log in under a name with markup, and ask for the home page as it and as the agent
    """
    page = ask(app, "/", with_cookie(log_in(app, logins, "<b>ioan</b>"))).body

    assert "&lt;b&gt;ioan&lt;/b&gt;" in page
    assert "<b>" not in page
    assert "No device is logged in." in ask(app, "/", AGENT).body


def test_logins_that_cannot_be_read_let_no_device_in(
    app: FastAPI, logins: LoginStore, mocker: MockerFixture, caplog
) -> None:
    """With the file unusable the status still answers, a device is refused, and a login says so.

    **Test steps:**

    * log in, then make the store fail
    * ask for the status, the home page, the login link and a password
    """
    device = with_cookie(log_in(app, logins))
    for name in ("session", "redeem", "issue_link"):
        mocker.patch.object(LoginStore, name, side_effect=LoginStoreError("locked"))

    assert ask(app, "/status", device).status == 200
    assert ask(app, "/", device).status == 401
    answer = ask(app, "/login", query="otp=x")
    assert answer.status == 503
    assert UNUSABLE_TEXT in answer.body
    body = {"username": "ioan", "lifetime_seconds": 0}
    assert ask(app, "/otp", AGENT, method="POST", body=body).status == 503
    assert "could not check a device's session" in caplog.text


def test_the_session_token_is_never_logged(app: FastAPI, logins: LoginStore, caplog) -> None:
    """The log says who logged in, and holds nothing that still logs in.

    **Test steps:**

    * log in with the log at its most talkative
    """
    caplog.set_level("DEBUG")
    code = logins.issue_link("ioan", 0)[1]

    token = ask(app, "/login", query=f"otp={code}").token

    assert "a device logged in as ioan" in caplog.text
    assert token not in caplog.text
