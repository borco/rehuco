"""Tests for the local node's status text (#506, #515)."""

from typing import Final

from pytest import mark
from rehuco_agent.node_firewall_windows import RuleState
from rehuco_agent.node_host import NodeState
from rehuco_agent.node_status_text import clients_text, status_html, status_text, urls
from rehuco_node.local_node import ListenedAddress, WebState

LOCAL: Final = ListenedAddress("localhost", "127.0.0.1")
LAN: Final = ListenedAddress("Ethernet", "192.168.1.103")


@mark.parametrize(
    ("web", "expected"),
    [
        (None, "Local Node: Running (pid 7)."),
        (WebState(), "Local Node: Running, 0 web clients (pid 7). Web server disabled."),
        (WebState(8348, (LOCAL,)), "Local Node: Running, 0 web clients (pid 7), at https://127.0.0.1:8348"),
        (WebState(8348, (LOCAL, LAN)), "Local Node: Running, 0 web clients (pid 7), at https://192.168.1.103:8348"),
        (
            WebState(8348, (), "Port 8348 is in use by another program."),
            "Local Node: Running, 0 web clients (pid 7).\nPort 8348 is in use by another program.",
        ),
    ],
)
def test_the_line_says_where_the_pages_are_or_why_not(web: WebState | None, expected: str) -> None:
    """The running line carries the address, the network's before this computer's, or the node's problem.

    **Test steps:**

    * word the line for the web state
    """
    assert status_text(NodeState.RUNNING, 7, web, None) == expected


@mark.parametrize(("count", "expected"), [(0, "0 web clients"), (1, "1 web client"), (2, "2 web clients")])
def test_the_clients_are_counted_in_words(count: int, expected: str) -> None:
    """One client is singular, any other number plural.

    **Test steps:**

    * word each count
    """
    assert clients_text(count) == expected


def test_a_refusing_firewall_is_said() -> None:
    """With the network asked for and refused, a second sentence says so.

    **Test steps:**

    * word the line with a missing rule
    """
    text = status_text(NodeState.RUNNING, 7, WebState(8348, (LOCAL,)), RuleState.MISSING)

    assert text.endswith("\nReachable from this computer only. There is no rule.")


def test_a_node_that_is_not_running_says_only_that() -> None:
    """Nothing is added to a node that is not running.

    **Test steps:**

    * word the stopped line with a web state left over
    """
    assert status_text(NodeState.STOPPED, 0, WebState(8348, (LOCAL,)), None) == "The local node is not running."


def test_each_address_is_a_link_to_the_status_page() -> None:
    """The rich line links every address it shows, and keeps a second sentence on its own line.

    **Test steps:**

    * word two network addresses with a problem of the node's that holds markup characters
    * verify both links in the given color, the line break and the escaping
    """
    web = WebState(9000, (LOCAL, LAN, ListenedAddress("Wi-Fi", "10.0.0.12")), "a < b")

    markup = status_html(NodeState.RUNNING, 7, web, None, "#123456")

    for url in ("https://192.168.1.103:9000", "https://10.0.0.12:9000"):
        assert f'<a href="{url}/status" style="color:#123456;">{url}</a>' in markup
    assert markup.endswith("<br>a &lt; b")


@mark.parametrize(
    ("state", "web"),
    [(NodeState.STOPPED, WebState(8348, (LOCAL,))), (NodeState.RUNNING, WebState()), (NodeState.RUNNING, None)],
)
def test_a_node_serving_nothing_shows_no_address(state: NodeState, web: WebState | None) -> None:
    """A node that is stopped, or serves no web pages, gives no address.

    **Test steps:**

    * word the line and verify it has none
    """
    assert "https://" not in status_html(state, 7, web, None, "#123456")


def test_several_network_addresses_are_all_listed() -> None:
    """Each address on a network is given.

    **Test steps:**

    * list two of them beside localhost
    """
    web = WebState(9000, (LOCAL, LAN, ListenedAddress("Wi-Fi", "10.0.0.12")))

    assert urls(web) == "https://192.168.1.103:9000, https://10.0.0.12:9000"
