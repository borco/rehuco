"""Tests for the node's HTTPS servers (#515). Every socket here is on loopback: listening on any other address can make
Windows ask the user about the test process."""

import errno
import socket
import ssl
import threading
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import uvicorn
from pytest import fixture, raises
from pytest_mock import MockerFixture
from rehuco_node import web_server
from rehuco_node.certificate import create_certificate, read_certificate
from rehuco_node.client_presence import ClientPresence
from rehuco_node.served_catalog import CatalogState
from rehuco_node.web_app import create_app
from rehuco_node.web_server import WebServer, bind_problem, open_socket


def free_port() -> int:
    """A port nothing listens on now."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def trusting(certificate: Path) -> ssl.SSLContext:
    """A client context that trusts exactly this certificate.

    :param certificate: the file.
    """
    return ssl.create_default_context(cafile=str(certificate))


def status_code(port: int, certificate: Path) -> int:
    """Ask the server on loopback for its status.

    :param port: the port.
    :param certificate: the certificate to trust.
    :returns: the HTTP status.
    """
    url = f"https://localhost:{port}/status"
    with urllib.request.urlopen(url, context=trusting(certificate), timeout=10) as answer:  # nosec B310
        return answer.status


@fixture
def certificate(tmp_path: Path) -> Path:
    """A certificate file."""
    path = tmp_path / "certificate.pem"
    create_certificate(path, [])
    return path


@fixture
def server(certificate: Path, mocker: MockerFixture) -> Iterator[tuple[WebServer, int]]:
    """A server over the app, on a free port; stopped after the test."""
    port = free_port()
    app = create_app(mocker.Mock(state=CatalogState()), ClientPresence(), mocker.Mock(), None, port)
    web = WebServer(app, certificate, port)
    yield web, port
    web.stop()


def test_it_serves_https_on_the_address_and_stops(server: tuple[WebServer, int], certificate: Path) -> None:
    """A request over TLS is answered while the address is served, and refused once it is not.

    **Test steps:**

    * serve loopback and ask for the status
    * serve nothing and verify a connection is refused
    """
    web, port = server

    assert web.serve(["127.0.0.1"]) == ""
    assert web.addresses == ("127.0.0.1",)
    assert status_code(port, certificate) == 200

    assert web.serve([]) == ""
    assert web.addresses == ()
    with raises(OSError):
        socket.create_connection(("127.0.0.1", port), timeout=2).close()


def test_serving_the_same_addresses_again_changes_nothing(server: tuple[WebServer, int], certificate: Path) -> None:
    """A second call with the same address keeps the server.

    **Test steps:**

    * serve loopback twice and ask for the status
    """
    web, port = server

    web.serve(["127.0.0.1"])
    assert web.serve(["127.0.0.1"]) == ""

    assert status_code(port, certificate) == 200


def test_a_port_in_use_is_said_and_taken_once_free(server: tuple[WebServer, int], certificate: Path) -> None:
    """Another program's port is reported, never traded for another; a later call takes it.

    **Test steps:**

    * hold the port with another socket and serve
    * verify the problem and that nothing is listened on
    * release the port and serve again
    """
    web, port = server
    holder = open_socket("127.0.0.1", port)

    assert web.serve(["127.0.0.1"]) == f"Port {port} is in use by another program."
    assert web.addresses == ()

    holder.close()
    assert web.serve(["127.0.0.1"]) == ""
    assert status_code(port, certificate) == 200


def test_a_reloaded_certificate_is_served_to_the_next_connection(
    server: tuple[WebServer, int], certificate: Path
) -> None:
    """A file replaced under a running server is served once reloaded.

    **Test steps:**

    * serve, note the served certificate
    * write a new one over the file and reload
    * verify the next connection gets the new one
    """
    web, port = server
    web.serve(["127.0.0.1"])
    old = read_certificate(certificate)
    create_certificate(certificate, [])

    web.reload_certificate()

    assert read_certificate(certificate) != old
    assert status_code(port, certificate) == 200


def test_an_address_this_machine_does_not_have_is_reported(server: tuple[WebServer, int]) -> None:
    """A bind the system refuses is said with its address, and the rest is still served.

    **Test steps:**

    * serve loopback and an address reserved for documentation
    """
    web, port = server

    problem = web.serve(["127.0.0.1", "192.0.2.1"])

    assert problem.startswith(f"Could not listen on 192.0.2.1:{port}: ")
    assert web.addresses == ("127.0.0.1",)


def test_a_bind_problem_reads_windows_port_error_too() -> None:
    """Windows' own error number for a taken port reads the same as POSIX's.

    **Test steps:**

    * word both numbers
    """
    posix = OSError(errno.EADDRINUSE, "in use")
    windows = OSError(13, "refused")
    windows.winerror = 10048  # type: ignore[attr-defined]

    assert bind_problem("127.0.0.1", 1, posix) == bind_problem("127.0.0.1", 1, windows)
    assert bind_problem("127.0.0.1", 1, posix) == "Port 1 is in use by another program."


def test_off_windows_a_restarted_node_may_take_the_port_again(mocker: MockerFixture) -> None:
    """Elsewhere the socket allows reuse, so the old node's closed connections do not hold the port.

    **Test steps:**

    * pretend to be on Linux and open a socket
    """
    mocker.patch(f"{web_server.__name__}.sys.platform", "linux")

    with open_socket("127.0.0.1", free_port()) as sock:
        assert sock.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR)


def test_a_certificate_that_cannot_be_loaded_leaves_the_port_free(
    server: tuple[WebServer, int], certificate: Path
) -> None:
    """A broken file is an error, and no socket is left listening behind it.

    **Test steps:**

    * spoil the file and serve
    * verify the error, nothing served and the port free
    """
    web, port = server
    certificate.write_text("not a certificate", encoding="ascii")

    with raises(OSError):
        web.serve(["127.0.0.1"])

    assert web.addresses == ()
    open_socket("127.0.0.1", port).close()


def test_a_server_that_ended_badly_is_logged_and_let_go(
    server: tuple[WebServer, int], mocker: MockerFixture, caplog
) -> None:
    """A server that failed while running does not keep the others from being managed.

    **Test steps:**

    * make the server fail, serve, then serve nothing
    """

    async def fail(_server: uvicorn.Server, sockets: list[socket.socket]) -> None:
        sockets[0].close()
        raise RuntimeError("broken")

    mocker.patch.object(uvicorn.Server, "serve", fail)
    web, _ = server
    web.serve(["127.0.0.1"])

    web.serve([])

    assert web.addresses == ()
    assert "ended badly" in caplog.text


def test_a_thread_that_will_not_end_keeps_its_loop(certificate: Path, mocker: MockerFixture) -> None:
    """A loop is not closed under a thread still running it.

    **Test steps:**

    * make the thread read as alive after the join and stop
    """
    port = free_port()
    app = create_app(mocker.Mock(state=CatalogState()), ClientPresence(), mocker.Mock(), None, port)
    web = WebServer(app, certificate, port)
    loop = web._WebServer__loop  # type: ignore[attr-defined]  # pylint: disable=protected-access
    alive = mocker.patch.object(threading.Thread, "is_alive", return_value=True)

    web.stop()

    assert not loop.is_closed()
    mocker.stop(alive)
    loop.close()
