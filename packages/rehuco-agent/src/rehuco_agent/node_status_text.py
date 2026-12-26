"""What is said about the local node: whether it runs, where its web pages are, and what keeps them from being there
(#506, #515). The Local Node page and the status bar say the same."""

from typing import Final

from rehuco_node.listening import LOCALHOST_ADDRESS
from rehuco_node.local_node import WebState

from .node_firewall_windows import RuleState
from .node_host import NodeState

STATE_TEXTS: Final = {
    NodeState.DISABLED: "The local node is off.",
    NodeState.STOPPED: "The local node is not running.",
    NodeState.STARTING: "The local node is starting…",
    NodeState.RUNNING: "The local node is running (pid {pid}).",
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


def urls(web: WebState) -> str:
    """The addresses of the web pages: the network ones when there are any, else this computer's.

    :param web: the node's web state.
    :returns: them, separated by commas; ``""`` when it listens nowhere.
    """
    network = [entry for entry in web.addresses if entry.address != LOCALHOST_ADDRESS]
    return ", ".join(f"https://{entry.address}:{web.port}" for entry in network or web.addresses)


def status_text(state: NodeState, pid: int, web: WebState | None, refusal: RuleState | None) -> str:
    """The status line.

    :param state: the host's state.
    :param pid: the node's process id.
    :param web: what the node says of its web server; ``None`` until it has.
    :param refusal: what keeps the firewall from letting the network in, when it was asked for.
    :returns: the line, with a second sentence for what stands in the way.
    """
    text = STATE_TEXTS[state].format(pid=pid)
    if state != NodeState.RUNNING or web is None:
        return text
    problems = [web.problem] if web.problem else []
    if web.port is None:
        text = f"{text[:-1]}; it serves no web pages."
    elif web.addresses:
        text = f"{text[:-1]}, at {urls(web)}"
    if refusal is not None:
        problems.append(f"Reachable from this computer only. {RULE_TEXTS[refusal]}")
    return "\n".join([text, *problems])
