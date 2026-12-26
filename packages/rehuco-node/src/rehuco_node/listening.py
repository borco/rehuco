"""Where the node listens: the choice the user made, and this machine's addresses it stands for
([[discovery-trust-access#remote-admin]], #515).

Qt-free, and used by the agent as well as the node, so the entries the settings page offers and the addresses the node
binds cannot disagree. IPv4 only.

A choice is kept as text: ``localhost``, ``all``, ``network:192.168.1.0/24`` or ``typed:192.168.1.103, 10.0.0.0/24``.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from ipaddress import IPv4Address, IPv4Network, ip_network
from typing import Final, Self

import ifaddr

DEFAULT_PORT: Final = 8348
"""The node's port when the user set none: outside what Windows and Linux hand out at random."""

LOCALHOST_ADDRESS: Final = "127.0.0.1"
"""Always listened on while the web server runs."""


class ListenKind(StrEnum):
    """Which of the *Listen on* entries was picked."""

    LOCALHOST = "localhost"
    NETWORK = "network"
    ALL = "all"
    TYPED = "typed"


@dataclass(frozen=True)
class NetworkAddress:
    """One address this machine has on a network.

    :param interface: the interface's name, as the system shows it.
    :param adapter: what identifies the adapter to the system: its GUID on Windows, its name elsewhere.
    :param address: the address.
    :param network: the network it is on, ``192.168.1.0/24``.
    """

    interface: str
    adapter: str
    address: str
    network: str


def machine_addresses() -> tuple[NetworkAddress, ...]:
    """This machine's IPv4 addresses on its networks: loopback and link-local ones are left out.

    :returns: one per address, in the system's order.
    """
    found: list[NetworkAddress] = []
    for adapter in ifaddr.get_adapters():
        for ip in adapter.ips:
            if not ip.is_IPv4:
                continue
            address = IPv4Address(ip.ip)
            if address.is_loopback or address.is_link_local:
                continue
            network = IPv4Network((address, ip.network_prefix), strict=False)
            found.append(NetworkAddress(ip.nice_name, str(adapter.name), str(address), str(network)))
    return tuple(found)


def typed_entries(text: str) -> tuple[IPv4Network, ...]:
    """What the typed entry's text names: a subnet as itself, an address as a subnet of one.

    :param text: addresses and subnets, separated by commas.
    :returns: the subnets, in order.
    :raises ValueError: with the reason, when the text is empty or a piece of it is neither an IPv4 address nor an IPv4
        subnet.
    """
    entries: list[IPv4Network] = []
    for piece in (piece.strip() for piece in text.split(",")):
        if not piece:
            continue
        try:
            entry = ip_network(piece, strict=False)
        except ValueError:
            raise ValueError(f"'{piece}' is neither an address nor a subnet") from None
        if not isinstance(entry, IPv4Network):
            raise ValueError(f"'{piece}' is IPv6, and only IPv4 is supported")
        entries.append(entry)
    if not entries:
        raise ValueError("Type at least one address or subnet")
    return tuple(entries)


@dataclass(frozen=True)
class ListenChoice:
    """Where the node is to listen.

    :param kind: the entry picked.
    :param value: the network of :attr:`ListenKind.NETWORK`, the text of :attr:`ListenKind.TYPED`, else empty.
    """

    kind: ListenKind = ListenKind.LOCALHOST
    value: str = ""

    @property
    def text(self) -> str:
        """The choice as it is kept and passed to the node."""
        return f"{self.kind}:{self.value}" if self.value else str(self.kind)

    @property
    def network_access(self) -> bool:
        """Whether this is anything but localhost, which is what opens the firewall."""
        return self.kind != ListenKind.LOCALHOST

    @classmethod
    def parse(cls, text: str) -> Self:
        """Read a choice's text.

        :param text: what :attr:`text` wrote.
        :returns: the choice.
        :raises ValueError: with the reason, when the text is no choice.
        """
        head, separator, value = text.partition(":")
        try:
            kind = ListenKind(head)
        except ValueError:
            raise ValueError(f"'{text}' is no listen choice") from None
        if kind in (ListenKind.LOCALHOST, ListenKind.ALL):
            if separator:
                raise ValueError(f"'{text}' is no listen choice")
            return cls(kind)
        if kind == ListenKind.TYPED:
            typed_entries(value)
            return cls(kind, value.strip())
        network = typed_entries(value)
        if len(network) != 1:
            raise ValueError(f"'{value}' is not one network")
        return cls(kind, str(network[0]))

    def chosen(self, addresses: Sequence[NetworkAddress]) -> tuple[NetworkAddress, ...]:
        """Which of this machine's network addresses the choice stands for; localhost is not among them.

        :param addresses: :func:`machine_addresses`.
        :returns: the ones to listen on beside localhost, in the order given.
        """
        match self.kind:
            case ListenKind.LOCALHOST:
                return ()
            case ListenKind.ALL:
                return tuple(addresses)
            case ListenKind.NETWORK:
                return tuple(address for address in addresses if address.network == self.value)
            case _:  # ListenKind.TYPED
                entries = typed_entries(self.value)
                return tuple(
                    address for address in addresses if any(IPv4Address(address.address) in entry for entry in entries)
                )
