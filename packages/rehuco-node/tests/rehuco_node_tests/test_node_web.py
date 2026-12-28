"""Tests for NodeWeb: which addresses are served, with what certificate (#515). The server is a fake: no test listens
on a network address."""

from collections.abc import Iterable
from pathlib import Path

from pytest import fixture
from pytest_mock import MockerFixture
from rehuco_core import AppFolders
from rehuco_node import node_web
from rehuco_node.certificate import create_certificate, read_certificate
from rehuco_node.listening import ListenChoice, NetworkAddress
from rehuco_node.local_node import ListenedAddress
from rehuco_node.logins import LoginStore, LoginStoreError, PasswordState
from rehuco_node.node_web import FAILED_PROBLEM, NO_CATEGORIES_PROBLEM, NodeWeb, private_only
from rehuco_node.served_catalog import ServedCatalog

ETHERNET = NetworkAddress("Ethernet", "{a}", "192.168.1.103", "192.168.1.0/24")
CAFE = NetworkAddress("Wi-Fi", "{b}", "10.0.0.12", "10.0.0.0/24")
PRIVATE = "rehuco_node.network_category_windows.private_adapters"


class FakeServer:
    """Holds the addresses it is told to serve."""

    def __init__(self) -> None:
        self.addresses: tuple[str, ...] = ()
        self.problem = ""
        self.reloads = 0
        self.stopped = False

    def serve(self, addresses: Iterable[str]) -> str:
        """Take the addresses, unless a problem is set."""
        self.addresses = () if self.problem else tuple(addresses)
        return self.problem

    def reload_certificate(self) -> None:
        """Count a reload."""
        self.reloads += 1

    def stop(self) -> None:
        """Note the stop."""
        self.stopped = True


@fixture
def server(mocker: MockerFixture) -> FakeServer:
    """The server NodeWeb builds, faked."""
    fake = FakeServer()
    mocker.patch.object(node_web, "WebServer", return_value=fake)
    mocker.patch.object(node_web, "machine_addresses", return_value=(ETHERNET, CAFE))
    mocker.patch(f"{node_web.__name__}.sys.platform", "win32")
    mocker.patch(PRIVATE, return_value=frozenset({"{A}"}))
    mocker.patch.object(ServedCatalog, "refresh_later")
    return fake


def make_web(tmp_path: Path, choice: str) -> NodeWeb:
    """A NodeWeb on ``choice``.

    :param tmp_path: the app folder.
    :param choice: the listen choice's text.
    """
    return NodeWeb(AppFolders.single(tmp_path), 8348, ListenChoice.parse(choice), "token")


def test_localhost_serves_loopback_alone_and_makes_the_certificate(tmp_path: Path, server: FakeServer) -> None:
    """The default choice listens on loopback, with a certificate made in the node's folder.

    **Test steps:**

    * tick a localhost node
    * verify what is served, the state, the certificate, and that stopping stops the server
    """
    web = make_web(tmp_path, "localhost")

    state = web.tick()
    web.stop()

    assert server.addresses == ("127.0.0.1",)
    assert state.port == 8348
    assert state.addresses == (ListenedAddress("localhost", "127.0.0.1"),)
    assert state.problem == ""
    assert read_certificate(tmp_path / "node" / "certificate.pem") is not None
    assert server.stopped


def test_an_unused_login_link_ends_with_the_node(tmp_path: Path, server: FakeServer) -> None:
    """A link's password is withdrawn as the node stops, and as the next one starts after a node that was killed; a
    typed one is kept.

    **Test steps:**

    * issue a link and a typed password under a node, and stop it
    * issue a link with no node running, and build one
    """
    logins = LoginStore(AppFolders.single(tmp_path))
    web = make_web(tmp_path, "localhost")
    stopped, _ = logins.issue_link("ioan", 0)
    typed = logins.issue_typed("ioan", 5)

    web.stop()
    assert server.stopped
    assert logins.password_state(stopped) == PasswordState.WITHDRAWN

    killed, _ = logins.issue_link("ioan", 0)
    make_web(tmp_path, "localhost")
    assert logins.password_state(killed) == PasswordState.WITHDRAWN
    assert logins.redeem(typed) is not None


def test_logins_that_cannot_be_written_do_not_stop_the_node(
    tmp_path: Path, server: FakeServer, mocker: MockerFixture, caplog
) -> None:
    """The node starts, serves and stops with its file of logins unusable, saying so in the log.

    **Test steps:**

    * make the withdrawal fail; build, tick and stop
    """
    mocker.patch.object(LoginStore, "withdraw_links", side_effect=LoginStoreError("locked"))

    web = make_web(tmp_path, "localhost")
    assert web.tick().problem == ""
    web.stop()

    assert server.stopped
    assert "could not withdraw the unused login links" in caplog.text


def test_a_public_network_is_left_out(tmp_path: Path, server: FakeServer) -> None:
    """Of all addresses only those on private networks are served, and named in the certificate.

    **Test steps:**

    * tick an ``all`` node with one private and one public network
    """
    state = make_web(tmp_path, "all").tick()

    assert server.addresses == ("127.0.0.1", "192.168.1.103")
    assert state.addresses[1] == ListenedAddress("Ethernet", "192.168.1.103")
    assert state.problem == ""
    info = read_certificate(tmp_path / "node" / "certificate.pem")
    assert info is not None
    assert "192.168.1.103" in info.addresses
    assert "10.0.0.12" not in info.addresses


def test_a_choice_on_a_public_network_only_says_so(tmp_path: Path, server: FakeServer) -> None:
    """A chosen network Windows calls public leaves the node on loopback, saying why.

    **Test steps:**

    * tick a node set to the public network
    """
    state = make_web(tmp_path, "network:10.0.0.0/24").tick()

    assert server.addresses == ("127.0.0.1",)
    assert state.problem == "Not reachable from the network: 'Wi-Fi' is not a private network."


def test_a_choice_this_machine_has_no_address_for_says_so(tmp_path: Path, server: FakeServer) -> None:
    """A network the machine is not on leaves the node on loopback, saying which.

    **Test steps:**

    * tick a node set to another network, then an ``all`` node on a machine with none
    """
    state = make_web(tmp_path, "network:172.16.0.0/24").tick()
    assert state.problem == "Not reachable from the network: this machine has no address for 172.16.0.0/24 now."

    node_web.machine_addresses.return_value = ()  # type: ignore[attr-defined]
    state = make_web(tmp_path, "all").tick()
    assert state.problem == "Not reachable from the network: this machine has no address for any network now."
    assert server.addresses == ("127.0.0.1",)


def test_unknown_categories_keep_the_node_off_the_network(tmp_path: Path, server: FakeServer, mocker) -> None:
    """When Windows cannot be asked, nothing on a network is served.

    **Test steps:**

    * make the category read fail and tick an ``all`` node
    """
    mocker.patch(PRIVATE, return_value=None)

    state = make_web(tmp_path, "all").tick()

    assert server.addresses == ("127.0.0.1",)
    assert state.problem == NO_CATEGORIES_PROBLEM


def test_elsewhere_than_windows_every_chosen_address_is_served(mocker: MockerFixture) -> None:
    """There is no category off Windows.

    **Test steps:**

    * filter two addresses on Linux
    """
    mocker.patch(f"{node_web.__name__}.sys.platform", "linux")

    assert private_only((ETHERNET, CAFE)) == ((ETHERNET, CAFE), "")


def test_the_servers_problem_is_the_states(tmp_path: Path, server: FakeServer) -> None:
    """A port in use is reported, with the port kept.

    **Test steps:**

    * make the server answer a problem and tick
    """
    server.problem = "Port 8348 is in use by another program."

    state = make_web(tmp_path, "localhost").tick()

    assert state.problem == server.problem
    assert not state.addresses
    assert state.port == 8348


def test_a_certificate_recreated_under_the_node_is_loaded(tmp_path: Path, server: FakeServer) -> None:
    """A file written over by the agent is loaded at the next tick, and an unchanged one is not.

    **Test steps:**

    * tick twice and verify no reload
    * write a longer-lived certificate over the file and tick
    """
    web = make_web(tmp_path, "localhost")
    web.tick()
    web.tick()
    assert server.reloads == 0

    create_certificate(tmp_path / "node" / "certificate.pem", ["192.0.2.1"])
    web.tick()

    assert server.reloads == 1


def test_a_failure_is_a_problem_not_the_end(tmp_path: Path, server: FakeServer, mocker: MockerFixture) -> None:
    """Whatever the web half raises is logged and said; the node goes on.

    **Test steps:**

    * make the certificate fail and tick
    """
    mocker.patch.object(node_web, "ensure_certificate", side_effect=OSError("disk full"))

    state = make_web(tmp_path, "localhost").tick()

    assert state.problem == FAILED_PROBLEM
    assert server.addresses == ()
