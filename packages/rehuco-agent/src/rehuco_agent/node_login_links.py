"""The agent's requests to its own node about the one-time passwords of login links (#796,
[[discovery-trust-access#user-auth]]).

They block, so they are made on a worker. Qt-free.
"""

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import requests
from rehuco_node.listening import LOCALHOST_ADDRESS
from rehuco_node.logins import PasswordState

LOG: Final = logging.getLogger(__name__)

PASSWORDS_PATH: Final = "/otp"
LOGIN_PATH: Final = "/login"
"""The node's own paths, as :mod:`rehuco_node.web_app` has them: importing that module loads FastAPI."""

TIMEOUT_SECONDS: Final = (2.0, 8.0)
"""How long the node may take to accept a request, and to answer it: it waits up to 5 s for its own file."""


class LoginLinkError(Exception):
    """The node could not be asked, or refused; the message is the user's to read."""


@dataclass(frozen=True)
class LoginPassword:
    """A one-time password the node issued.

    :param id: what the node knows it by.
    :param code: the password, as a person types it.
    """

    id: int
    code: str


def login_link(address: str, port: int, code: str) -> str:
    """The link that logs in the device that opens it.

    :param address: where the device reaches the node.
    :param port: the node's port.
    :param code: the one-time password.
    """
    return f"https://{address}:{port}{LOGIN_PATH}?otp={code}"


class NodeLoginLinks:
    """Issues, follows and withdraws passwords, over HTTPS on this machine.

    The node's certificate is self-signed, so the only one accepted is the one in its file.

    :param port: the node's port.
    :param token: the agent's token for this run of the node.
    :param certificate: the node's certificate file.
    """

    def __init__(self, port: int, token: str, certificate: Path) -> None:
        self.__url: Final = f"https://{LOCALHOST_ADDRESS}:{port}{PASSWORDS_PATH}"
        self.__token: Final = token
        self.__certificate: Final = certificate

    def issue(self, username: str, lifetime_seconds: int) -> LoginPassword:
        """Issue a password.

        :param username: whom it logs in.
        :param lifetime_seconds: how long it is good for; 0 for until it is used or withdrawn.
        :returns: it.
        :raises LoginLinkError: when the node cannot be asked, or refuses.
        """
        answer = self.__ask("POST", "", {"username": username, "lifetime_seconds": lifetime_seconds})
        try:
            return LoginPassword(int(answer["id"]), str(answer["otp"]))
        except (KeyError, TypeError, ValueError) as error:
            raise LoginLinkError("the node's answer could not be read") from error

    def state(self, password_id: int) -> PasswordState:
        """What became of a password.

        :param password_id: its id.
        :returns: its state.
        :raises LoginLinkError: when the node cannot be asked, or knows no such password.
        """
        return self.__state(self.__ask("GET", f"/{password_id}"))

    def withdraw(self, password_id: int) -> PasswordState:
        """Withdraw a password.

        :param password_id: its id.
        :returns: what it is now: one used a moment earlier stays used.
        :raises LoginLinkError: when the node cannot be asked, or knows no such password.
        """
        return self.__state(self.__ask("DELETE", f"/{password_id}"))

    def __ask(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        """Make one request.

        :param method: the HTTP method.
        :param path: what follows the passwords' path.
        :param body: what is sent, as JSON.
        :returns: the answer.
        :raises LoginLinkError: when there is none, or it is a refusal.
        """
        with requests.Session() as session:
            # neither a proxy nor another set of certificates from the environment
            session.trust_env = False
            try:
                response = session.request(
                    method,
                    f"{self.__url}{path}",
                    json=body,
                    headers={"Authorization": f"Bearer {self.__token}"},
                    verify=str(self.__certificate),
                    timeout=TIMEOUT_SECONDS,
                    allow_redirects=False,
                )
            # requests' own errors are OSErrors too, as is a certificate file that is not there
            except OSError as error:
                LOG.debug("the node could not be asked", exc_info=True)
                raise LoginLinkError("the local node did not answer") from error
        try:
            answer = response.json()
        except ValueError:
            answer = None
        if response.status_code == requests.codes.ok and isinstance(answer, dict):
            return answer
        detail = answer.get("detail") if isinstance(answer, dict) else None
        reason = detail if isinstance(detail, str) else "its log may have the reason"
        raise LoginLinkError(f"the local node refused ({response.status_code}): {reason}")

    @staticmethod
    def __state(answer: dict[str, Any]) -> PasswordState:
        """The state in an answer.

        :param answer: the answer.
        :raises LoginLinkError: when there is none in it.
        """
        try:
            return PasswordState(answer["state"])
        except (KeyError, ValueError) as error:
            raise LoginLinkError("the node's answer could not be read") from error
