"""HTTPS on the addresses it is told, one uvicorn server per address, on an event loop of its own thread (#515).

Each address is bound by itself, never ``0.0.0.0``: an address on a public network is left out, and Windows has no
listen it was not told about to ask the user about ([[discovery-trust-access#node-port-firewall]]). The set of
addresses changes while the server runs; only the difference is started and stopped.
"""

import asyncio
import errno
import logging
import socket
import sys
import threading
from collections.abc import Coroutine, Iterable
from pathlib import Path
from typing import Any, Final

import uvicorn
from fastapi import FastAPI

LOG: Final = logging.getLogger(__name__)

CALL_TIMEOUT_SECONDS: Final = 10.0
"""How long a change to the servers is waited for."""

SHUTDOWN_SECONDS: Final = 1
"""How long a stopping server waits for the requests it is answering."""

PORT_IN_USE_ERRORS: Final = (errno.EADDRINUSE, 10048)
"""The error numbers, POSIX and Windows, of a port another program holds."""


def open_socket(address: str, port: int) -> socket.socket:
    """A socket listening on ``address``, its port held against every other program.

    :param address: the IPv4 address.
    :param port: the port.
    :returns: the socket, already listening, so a client that connects before the server takes it waits.
    :raises OSError: when the address cannot be bound.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if sys.platform == "win32":
            # without it Windows lets another program bind the same port beside this one
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            # lets a restarted node bind while the old one's closed connections linger; a live listener still refuses
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((address, port))
        sock.listen()
    except OSError:
        sock.close()
        raise
    return sock


def bind_problem(address: str, port: int, error: OSError) -> str:
    """Why an address could not be listened on, as the user reads it.

    :param address: the address.
    :param port: the port.
    :param error: what binding raised.
    """
    if error.errno in PORT_IN_USE_ERRORS or getattr(error, "winerror", None) in PORT_IN_USE_ERRORS:
        return f"Port {port} is in use by another program."
    return f"Could not listen on {address}:{port}: {error.strerror or error}."


class WebServer:
    """Serves an app over HTTPS on a changing set of addresses.

    :param app: the app.
    :param certificate: the file holding the certificate and its key.
    :param port: the port, the same on every address.
    """

    def __init__(self, app: FastAPI, certificate: Path, port: int) -> None:
        self.__app: Final = app
        self.__certificate: Final = certificate
        self.__port: Final = port
        self.__servers: Final[dict[str, tuple[uvicorn.Server, asyncio.Task[None]]]] = {}
        self.__loop: Final = asyncio.new_event_loop()
        self.__thread: Final = threading.Thread(target=self.__loop.run_forever, name="web-server", daemon=True)
        self.__thread.start()

    @property
    def addresses(self) -> tuple[str, ...]:
        """The addresses being listened on."""
        return tuple(self.__servers)

    def serve(self, addresses: Iterable[str]) -> str:
        """Listen on these addresses and no others; one that fails is tried again by the next call.

        :param addresses: the IPv4 addresses.
        :returns: why one could not be listened on, or ``""``.
        """
        return self.__run(self.__apply(tuple(addresses)))

    def reload_certificate(self) -> None:
        """Read the certificate file again, for the connections made from now on."""
        self.__run(self.__reload())

    def stop(self) -> None:
        """Stop every server and the thread."""
        self.__run(self.__apply(()))
        self.__loop.call_soon_threadsafe(self.__loop.stop)
        self.__thread.join(CALL_TIMEOUT_SECONDS)
        if not self.__thread.is_alive():
            self.__loop.close()

    def __run[T](self, work: Coroutine[Any, Any, T]) -> T:
        """Run a coroutine on the servers' loop and wait for its answer.

        :param work: the coroutine.
        :returns: what it returns.
        """
        return asyncio.run_coroutine_threadsafe(work, self.__loop).result(CALL_TIMEOUT_SECONDS)

    async def __apply(self, wanted: tuple[str, ...]) -> str:
        """Stop what is not wanted or has ended, start what is missing.

        :param wanted: the addresses.
        :returns: the first failure, or ``""``.
        """
        for address, (_, task) in list(self.__servers.items()):
            if address not in wanted or task.done():
                await self.__stop_server(address)
        problem = ""
        for address in wanted:
            if address in self.__servers:
                continue
            try:
                sock = open_socket(address, self.__port)
            except OSError as error:
                problem = problem or bind_problem(address, self.__port, error)
                continue
            config = uvicorn.Config(
                self.__app,
                log_config=None,
                access_log=False,
                lifespan="off",
                ssl_certfile=self.__certificate,
                timeout_graceful_shutdown=SHUTDOWN_SECONDS,
            )
            try:
                config.load()
            except OSError, ValueError:
                sock.close()
                raise
            server = uvicorn.Server(config)
            self.__servers[address] = (server, asyncio.create_task(server.serve(sockets=[sock])))
            LOG.info("listening on https://%s:%d", address, self.__port)
        return problem

    async def __stop_server(self, address: str) -> None:
        """Stop one address's server and wait for it.

        :param address: the address.
        """
        server, task = self.__servers.pop(address)
        server.should_exit = True
        try:
            await task
        except Exception:  # pylint: disable=broad-exception-caught
            LOG.warning("the server on %s ended badly", address, exc_info=True)
        LOG.info("no longer listening on %s:%d", address, self.__port)

    async def __reload(self) -> None:
        """Load the certificate file into every server's TLS context."""
        for server, _ in self.__servers.values():
            assert server.config.ssl is not None  # nosec B101  # loaded with a certificate before the server started
            server.config.ssl.load_cert_chain(self.__certificate)
