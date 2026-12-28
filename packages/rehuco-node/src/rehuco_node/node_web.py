"""The web half of the node: which addresses to serve now, with what certificate, over which catalog (#515).

Called at each heartbeat, so a changed address, a network that became public or a port another program let go of is
followed with no timer of its own. Only the node process imports this module: it brings FastAPI with it.
"""

import logging
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from rehuco_core import AppFolders

from .certificate import CERTIFICATE_FILE_NAME, ensure_certificate
from .client_presence import ClientPresence
from .listening import LOCALHOST_ADDRESS, ListenChoice, ListenKind, NetworkAddress, machine_addresses
from .local_node import ListenedAddress, WebState, node_folder
from .logins import LoginStore, LoginStoreError
from .served_catalog import ServedCatalog
from .web_app import create_app
from .web_server import WebServer

LOG: Final = logging.getLogger(__name__)

LOCALHOST_NAME: Final = "localhost"

FAILED_PROBLEM: Final = "The web server failed; the node's log has the reason."
NO_CATEGORIES_PROBLEM: Final = "Not reachable from the network: Windows did not say which networks are private."


def private_only(chosen: Sequence[NetworkAddress]) -> tuple[tuple[NetworkAddress, ...], str]:
    """Leave out the addresses on networks Windows does not call private; elsewhere everything is kept.

    :param chosen: the addresses the choice stands for, at least one.
    :returns: the ones to listen on, and why none is, or ``""``.
    """
    if sys.platform != "win32":
        return tuple(chosen), ""
    # pylint: disable-next=import-outside-toplevel
    from .network_category_windows import private_adapters

    private = private_adapters()
    if private is None:
        return (), NO_CATEGORIES_PROBLEM
    kept = tuple(address for address in chosen if address.adapter.upper() in private)
    if kept:
        return kept, ""
    names = ", ".join(dict.fromkeys(f"'{address.interface}'" for address in chosen))
    return (), f"Not reachable from the network: {names} is not a private network."


class NodeWeb:  # pylint: disable=too-many-instance-attributes
    """Serves the web pages as long as the node runs, as :class:`~rehuco_node.local_node.WebPart`.

    :param folders: the app folders the agent and the node share.
    :param port: the port.
    :param choice: where to listen.
    :param token: the agent's token, or ``None``.
    """

    def __init__(self, folders: AppFolders, port: int, choice: ListenChoice, token: str | None) -> None:
        self.__port: Final = port
        self.__choice: Final = choice
        self.__certificate: Final = node_folder(folders) / CERTIFICATE_FILE_NAME
        self.__catalog: Final = ServedCatalog(folders)
        self.__clients: Final = ClientPresence()
        self.__logins: Final = LoginStore(folders)
        app = create_app(self.__catalog, self.__clients, self.__logins, token, port)
        self.__server: Final = WebServer(app, self.__certificate, port)
        self.__loaded: tuple[int, int] | None = None
        # a node that was killed withdrew nothing
        self.__withdraw_links()

    def tick(self) -> WebState:
        """Bring the servers to what is wanted now.

        :returns: what is listened on, and what is wrong.
        """
        try:
            return self.__apply()
        except Exception:  # pylint: disable=broad-exception-caught
            # the heartbeat goes on whatever the web half raises, and the next beat tries again
            LOG.warning("the web server failed", exc_info=True)
            return WebState(self.__port, self.__listened({}), FAILED_PROBLEM, self.__clients.count())

    def stop(self) -> None:
        """Stop serving, and withdraw the login links nobody used."""
        self.__server.stop()
        self.__withdraw_links()

    def __withdraw_links(self) -> None:
        """Withdraw the login links' passwords: one ends with the run of the node that issued it."""
        try:
            self.__logins.withdraw_links()
        except LoginStoreError:
            LOG.warning("could not withdraw the unused login links", exc_info=True)

    def __apply(self) -> WebState:
        """Work out the addresses, ready the certificate and serve them.

        :returns: the state.
        """
        self.__catalog.refresh_later()
        chosen = self.__choice.chosen(machine_addresses())
        problem = ""
        if chosen:
            chosen, problem = private_only(chosen)
        elif self.__choice.network_access:
            wanted = "any network" if self.__choice.kind == ListenKind.ALL else self.__choice.value
            problem = f"Not reachable from the network: this machine has no address for {wanted} now."
        ensure_certificate(self.__certificate, [address.address for address in chosen])
        self.__follow_certificate()
        names = {LOCALHOST_ADDRESS: LOCALHOST_NAME} | {address.address: address.interface for address in chosen}
        problem = self.__server.serve(names) or problem
        return WebState(self.__port, self.__listened(names), problem, self.__clients.count())

    def __listened(self, names: dict[str, str]) -> tuple[ListenedAddress, ...]:
        """The addresses the server holds, each with its interface's name.

        :param names: interface names by address.
        """
        return tuple(ListenedAddress(names.get(address, ""), address) for address in self.__server.addresses)

    def __follow_certificate(self) -> None:
        """Load the certificate again when its file changed: remade here, or recreated by the agent."""
        stamp = self.__stamp(self.__certificate)
        if self.__loaded is not None and stamp != self.__loaded:
            LOG.info("the certificate changed; loading it")
            self.__server.reload_certificate()
        self.__loaded = stamp

    @staticmethod
    def __stamp(path: Path) -> tuple[int, int]:
        """What tells one written file from the next.

        :param path: the file.
        """
        found = path.stat()
        return found.st_mtime_ns, found.st_size
