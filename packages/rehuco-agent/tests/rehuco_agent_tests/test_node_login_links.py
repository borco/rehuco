"""Tests for the agent's requests about login links (#796). None leaves: ``requests.Session.request`` is patched."""

from pathlib import Path
from typing import Any, Final
from unittest.mock import Mock

import requests
from pytest import fixture, mark, raises
from pytest_mock import MockerFixture
from rehuco_agent import node_login_links
from rehuco_agent.node_login_links import LoginLinkError, LoginPassword, NodeLoginLinks, login_link
from rehuco_node import web_app
from rehuco_node.logins import PasswordState

CERTIFICATE: Final = Path("node") / "certificate.pem"


def answer(data: Any, status: int = 200) -> Mock:
    """What the node answers.

    :param data: the JSON; an exception to raise when it is read as JSON.
    :param status: the HTTP status.
    """
    response = Mock(spec=requests.Response, status_code=status)
    if isinstance(data, Exception):
        response.json.side_effect = data
    else:
        response.json.return_value = data
    return response


@fixture
def request_mock(mocker: MockerFixture) -> Mock:
    """The patched request, given the session it is made on."""
    return mocker.patch.object(requests.Session, "request", autospec=True)


@fixture
def links() -> NodeLoginLinks:
    """The requests, to a node on port 9000."""
    return NodeLoginLinks(9000, "secret", CERTIFICATE)


def test_issuing_asks_with_the_token_and_trusts_the_nodes_certificate_alone(
    request_mock: Mock, links: NodeLoginLinks
) -> None:
    """A password is asked for on localhost, with nothing taken from the environment.

    **Test steps:**

    * issue one
    * verify the password, the address, the body, the token, the certificate and the untrusted environment
    """
    request_mock.return_value = answer({"id": 7, "otp": "K7QF-3M9T"})

    assert links.issue("ioan", 120) == LoginPassword(7, "K7QF-3M9T")

    (session, method, url), named = request_mock.call_args
    assert (method, url) == ("POST", "https://127.0.0.1:9000/otp")
    assert named["json"] == {"username": "ioan", "lifetime_seconds": 120}
    assert named["headers"] == {"Authorization": "Bearer secret"}
    assert named["verify"] == str(CERTIFICATE)
    assert named["allow_redirects"] is False
    assert session.trust_env is False


def test_a_passwords_state_is_asked_and_it_is_withdrawn(request_mock: Mock, links: NodeLoginLinks) -> None:
    """Following and withdrawing name the password by its id.

    **Test steps:**

    * ask for a state, then withdraw
    * verify each request and answer
    """
    request_mock.return_value = answer({"state": "pending"})
    assert links.state(7) == PasswordState.PENDING
    assert request_mock.call_args.args[1:] == ("GET", "https://127.0.0.1:9000/otp/7")

    request_mock.return_value = answer({"state": "withdrawn"})
    assert links.withdraw(7) == PasswordState.WITHDRAWN
    assert request_mock.call_args.args[1:] == ("DELETE", "https://127.0.0.1:9000/otp/7")


@mark.parametrize("error", [requests.ConnectionError("refused"), requests.Timeout("late"), OSError("no certificate")])
def test_a_node_that_does_not_answer_is_said(request_mock: Mock, links: NodeLoginLinks, error: OSError) -> None:
    """No connection, no answer in time and no certificate file read the same to the user.

    **Test steps:**

    * make the request raise the parameter, and ask for a password
    """
    request_mock.side_effect = error

    with raises(LoginLinkError, match="did not answer"):
        links.issue("ioan", 0)


@mark.parametrize(
    ("response", "words"),
    [
        (answer({"detail": "'public' is reserved"}, 422), r"\(422\): 'public' is reserved"),
        (answer({"detail": [{"loc": []}]}, 422), r"\(422\): its log"),
        (answer(ValueError("a page"), 503), r"\(503\): its log"),
        (answer([], 200), r"\(200\): its log"),
    ],
)
def test_a_refusal_carries_the_nodes_reason(
    request_mock: Mock, links: NodeLoginLinks, response: Mock, words: str
) -> None:
    """A reason in words is passed on; an answer without one points at the log.

    **Test steps:**

    * answer with the parameter, and ask for a password
    """
    request_mock.return_value = response

    with raises(LoginLinkError, match=words):
        links.issue("ioan", 0)


@mark.parametrize("data", [{}, {"id": "seven", "otp": "x"}, {"id": None, "otp": "x"}, {"state": "lost"}])
def test_an_answer_of_another_shape_is_said(request_mock: Mock, links: NodeLoginLinks, data: dict[str, Any]) -> None:
    """An answer with no password, or no state there is, is not used.

    **Test steps:**

    * answer with the parameter, and issue, then ask for a state
    """
    request_mock.return_value = answer(data)

    with raises(LoginLinkError, match="could not be read"):
        links.issue("ioan", 0)
    with raises(LoginLinkError, match="could not be read"):
        links.state(7)


def test_the_link_is_the_nodes_login_page_with_the_password() -> None:
    """The paths kept here are the node's own.

    **Test steps:**

    * make a link, and compare the paths with the node's
    """
    assert login_link("10.0.0.12", 9000, "K7QF-3M9T") == "https://10.0.0.12:9000/login?otp=K7QF-3M9T"
    assert (node_login_links.LOGIN_PATH, node_login_links.PASSWORDS_PATH) == (
        web_app.LOGIN_PATH,
        web_app.PASSWORDS_PATH,
    )
