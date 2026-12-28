"""Tests for the listen choice and this machine's addresses (#515)."""

from ipaddress import IPv4Network

from pytest import mark, raises
from pytest_mock import MockerFixture
from rehuco_node.listening import (
    ListenChoice,
    ListenKind,
    NetworkAddress,
    machine_addresses,
    typed_entries,
)

ETHERNET = NetworkAddress("Ethernet", "{A}", "192.168.1.103", "192.168.1.0/24")
WIFI = NetworkAddress("Wi-Fi", "{B}", "10.0.0.12", "10.0.0.0/24")
ADDRESSES = (ETHERNET, WIFI)


@mark.parametrize(
    "text",
    ["localhost", "all", "network:192.168.1.0/24", "typed:192.168.1.103, 10.0.0.0/24"],
)
def test_a_choice_round_trips_through_its_text(text: str) -> None:
    """Each kind of choice parses from its text and writes the same text back.

    **Test steps:**

    * parse the text
    * verify the choice writes it back
    """
    assert ListenChoice.parse(text).text == text


def test_a_network_is_kept_as_the_network_not_the_address() -> None:
    """A network written with a host address is kept as the network itself.

    **Test steps:**

    * parse a network choice naming a host
    * verify the value is the network
    """
    assert ListenChoice.parse("network:192.168.1.103/24").value == "192.168.1.0/24"


@mark.parametrize(
    "text",
    ["", "nowhere", "all:1", "localhost:", "network:a, b", "network:10.0.0.0/8, 11.0.0.0/8", "typed:"],
)
def test_text_that_is_no_choice_is_refused(text: str) -> None:
    """Text that names no entry, or an entry wrongly, raises ``ValueError``.

    **Test steps:**

    * parse the text
    * verify it raises
    """
    with raises(ValueError):
        ListenChoice.parse(text)


@mark.parametrize(
    ("text", "reason"),
    [
        ("10.0.0.0/99", "'10.0.0.0/99' is neither an address nor a subnet"),
        ("nas", "'nas' is neither an address nor a subnet"),
        ("fe80::1", "'fe80::1' is IPv6, and only IPv4 is supported"),
        (" , ", "Type at least one address or subnet"),
    ],
)
def test_typed_text_is_refused_with_its_reason(text: str, reason: str) -> None:
    """The typed entry says why it refuses its text.

    **Test steps:**

    * read the entries of bad text
    * verify the reason
    """
    with raises(ValueError) as error:
        typed_entries(text)

    assert str(error.value) == reason


def test_typed_text_reads_addresses_and_subnets() -> None:
    """An address is a subnet of one, and empty pieces between commas are passed over.

    **Test steps:**

    * read a list with an address, a subnet and a trailing comma
    * verify the two networks
    """
    assert typed_entries("192.168.1.103, 10.0.0.0/24,") == (
        IPv4Network("192.168.1.103/32"),
        IPv4Network("10.0.0.0/24"),
    )


@mark.parametrize(
    ("text", "chosen"),
    [
        ("localhost", ()),
        ("all", ADDRESSES),
        ("network:10.0.0.0/24", (WIFI,)),
        ("network:172.16.0.0/24", ()),
        ("typed:192.168.1.103", (ETHERNET,)),
        ("typed:10.0.0.0/8, 192.168.0.0/16", ADDRESSES),
        ("typed:127.0.0.1", ()),
    ],
)
def test_a_choice_stands_for_this_machines_addresses(text: str, chosen: tuple[NetworkAddress, ...]) -> None:
    """A choice picks the addresses it covers; one with no address here picks none.

    **Test steps:**

    * ask each choice which of two addresses it stands for
    * verify the answer
    """
    assert ListenChoice.parse(text).chosen(ADDRESSES) == chosen


def test_only_network_choices_are_network_access() -> None:
    """Localhost is not network access; every other choice is.

    **Test steps:**

    * ask the default choice and an ``all`` choice
    """
    assert not ListenChoice().network_access
    assert ListenChoice(ListenKind.ALL).network_access


def test_machine_addresses_leave_out_loopback_link_local_and_ipv6(mocker: MockerFixture) -> None:
    """Only IPv4 addresses on a network are listed, each with its interface, adapter and network.

    **Test steps:**

    * give ``ifaddr`` a loopback, a link-local, an IPv6 and a LAN address
    * verify only the LAN one comes back, with its network worked out
    """

    def ip(address: object, prefix: int, name: str) -> object:
        return mocker.Mock(ip=address, network_prefix=prefix, nice_name=name, is_IPv4=isinstance(address, str))

    adapter = mocker.Mock(
        ips=[
            ip("127.0.0.1", 8, "Loopback"),
            ip("169.254.1.2", 16, "Ethernet 2"),
            ip(("fe80::1", 0, 0), 64, "Ethernet"),
            ip("192.168.1.103", 24, "Ethernet"),
        ]
    )
    adapter.name = "{A}"
    mocker.patch("rehuco_node.listening.ifaddr.get_adapters", return_value=[adapter])

    assert machine_addresses() == (ETHERNET,)
