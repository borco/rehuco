"""What is said about the local node: whether it runs, where its web pages are, and what keeps them from being there
(#506, #515). The Local Node page and the status bar say the same."""

from html import escape
from typing import Final

from rehuco_node.listening import LOCALHOST_ADDRESS
from rehuco_node.local_node import ListenedAddress, WebState

from .node_firewall_windows import RuleState
from .node_host import NodeState

RUNNING_TEXT: Final = "Local Node: Running"

STATE_TEXTS: Final = {
    NodeState.DISABLED: "The local node is off.",
    NodeState.STOPPED: "The local node is not running.",
    NodeState.STARTING: "The local node is starting…",
    NodeState.RUNNING: "{running} (pid {pid}).",
    NodeState.FAILED: "The local node could not run; the Log has the reason.",
}
"""What is said in each `NodeState`."""

RULE_TEXTS: Final = {
    RuleState.MATCHES: "The rule is there and matches.",
    RuleState.MISSING: "There is no rule.",
    RuleState.DISABLED: "The rule is there but turned off.",
    RuleState.DIFFERENT: "The rule there is for another port or scope.",
    RuleState.BLOCKED: "A firewall rule blocks this program.",
    RuleState.UNKNOWN: "Windows could not be asked about the firewall.",
}
"""What is said of each `RuleState`."""


def network_addresses(web: WebState) -> tuple[ListenedAddress, ...]:
    """The addresses another device reaches the web pages at.

    :param web: the node's web state.
    :returns: them; none when it listens on this computer only, or nowhere.
    """
    return tuple(entry for entry in web.addresses if entry.address != LOCALHOST_ADDRESS)


def url_list(web: WebState) -> list[str]:
    """The addresses of the web pages: the network ones when there are any, else this computer's.

    :param web: the node's web state.
    :returns: them; none when it listens nowhere.
    """
    return [f"https://{entry.address}:{web.port}" for entry in network_addresses(web) or web.addresses]


def urls(web: WebState) -> str:
    """:func:`url_list` in words.

    :param web: the node's web state.
    :returns: the addresses, separated by commas.
    """
    return ", ".join(url_list(web))


def clients_text(count: int) -> str:
    """The number of clients in words; a helper of our own, since the agent sets up no Qt translation.

    :param count: how many.
    :returns: ``1 web client``, or ``N web clients``: only the browsers logged in are counted.
    """
    return f"{count} web client" if count == 1 else f"{count} web clients"


def running_text(web: WebState | None) -> str:
    """What the status bar and the Local Node page call a running node.

    :param web: what the node says of its web server; ``None`` until it has, and then no clients are counted.
    :returns: the words.
    """
    return RUNNING_TEXT if web is None else f"{RUNNING_TEXT}, {clients_text(web.clients)}"


def status_text(state: NodeState, pid: int, web: WebState | None, refusal: RuleState | None) -> str:
    """The status line.

    :param state: the host's state.
    :param pid: the node's process id.
    :param web: what the node says of its web server; ``None`` until it has.
    :param refusal: what keeps the firewall from letting the network in, when it was asked for.
    :returns: the line, with a second sentence for what stands in the way.
    """
    text = STATE_TEXTS[state].format(pid=pid, running=running_text(web))
    if state != NodeState.RUNNING or web is None:
        return text
    problems = [web.problem] if web.problem else []
    if web.port is None:
        text = f"{text} Web server disabled."
    elif web.addresses:
        text = f"{text[:-1]}, at {urls(web)}"
    if refusal is not None:
        problems.append(f"Reachable from this computer only. {RULE_TEXTS[refusal]}")
    return "\n".join([text, *problems])


def status_html(state: NodeState, pid: int, web: WebState | None, refusal: RuleState | None, link_color: str) -> str:
    """:func:`status_text` as rich text, each address of the web pages a link.

    The address is shown bare and leads to ``/status``, the one page there is. Its color is the caller's, from the
    live palette: the rich-text engine's own default is illegible on a dark theme.

    :param link_color: the color of a link, as a CSS color.
    :returns: the markup.
    """
    markup = escape(status_text(state, pid, web, refusal))
    if state == NodeState.RUNNING and web is not None and web.port is not None:
        for url in url_list(web):
            markup = markup.replace(url, f'<a href="{url}/status" style="color:{link_color};">{url}</a>')
    return markup.replace("\n", "<br>")
