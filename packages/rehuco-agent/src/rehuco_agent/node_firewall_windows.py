"""The Windows firewall rule that lets the local network reach the node (#515, [[discovery-trust-access#remote-admin]]).

One rule per installation: group ``Rehuco``, inbound, TCP on the node's port, private networks only, from the local
subnet only, for the program that listens. Adding and removing it needs elevation; reading it back does not, and what
was done is always read back rather than judged by an exit code, so a canceled UAC prompt cannot pass for success.

Windows-only. Every call here waits on PowerShell, for seconds, so none belongs on the GUI thread.
"""

import json
import logging
import ntpath
import os
import subprocess  # nosec B404  # only ever runs PowerShell with a script built here
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from PySide6.QtCore import QCoreApplication

from .elevated_powershell_windows import CREATE_NO_WINDOW, quoted, run_elevated

LOG: Final = logging.getLogger(__name__)

RULE_GROUP: Final = "Rehuco"
RULE_NAME: Final = "Rehuco local node"

READ_TIMEOUT_SECONDS: Final = 60
"""How long reading the rules may take before the firewall counts as not answering."""


class RuleState(StrEnum):
    """What the firewall holds for a program and a port."""

    MATCHES = "matches"
    MISSING = "missing"
    DISABLED = "disabled"
    DIFFERENT = "different"
    BLOCKED = "blocked"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class FirewallRule:  # pylint: disable=too-many-instance-attributes
    """One firewall rule, as far as it matters here.

    :param group: the rule's group.
    :param action: ``Allow`` or ``Block``.
    :param enabled: whether it is in force.
    :param direction: ``Inbound`` or ``Outbound``.
    :param profile: the network profiles it applies to, ``Private, Public``, or ``Any``.
    :param protocol: ``TCP``, ``UDP`` or ``Any``.
    :param ports: the local ports, or ``("Any",)``.
    :param addresses: the remote addresses.
    :param program: the program it is for.
    """

    group: str
    action: str
    enabled: bool
    direction: str
    profile: str
    protocol: str
    ports: tuple[str, ...]
    addresses: tuple[str, ...]
    program: str

    def is_for(self, program: str) -> bool:
        """Whether this rule is for ``program``; Windows paths differ in case only by accident.

        :param program: the program's path.
        """
        return ntpath.normcase(self.program) == ntpath.normcase(program)

    def covers(self, port: int) -> bool:
        """Whether this rule applies to what comes in to ``port`` over TCP on a private network.

        :param port: the port.
        """
        return (
            self.enabled
            and self.direction == "Inbound"
            and self.protocol in ("TCP", "Any")
            and (str(port) in self.ports or "Any" in self.ports)
            and ("Private" in self.profile or self.profile == "Any")
        )


def node_program() -> str:
    """The program the node listens as, which is this one: its real path, as the firewall knows it."""
    return os.path.normpath(os.path.realpath(QCoreApplication.applicationFilePath()))


def read_script(program: str) -> str:
    """The script that prints, as JSON, the rules for ``program`` and the rules of :data:`RULE_GROUP`.

    :param program: the program's path.
    """
    return (
        "$ProgressPreference = 'SilentlyContinue'; "
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "Get-Command Get-NetFirewallRule -ErrorAction Stop | Out-Null; "
        f"$rules = @(Get-NetFirewallApplicationFilter -Program {quoted(program)} -ErrorAction SilentlyContinue "
        "| Get-NetFirewallRule) "
        f"+ @(Get-NetFirewallRule -Group {quoted(RULE_GROUP)} -ErrorAction SilentlyContinue); "
        "$found = foreach ($rule in $rules) { "
        "$port = $rule | Get-NetFirewallPortFilter; "
        "$address = $rule | Get-NetFirewallAddressFilter; "
        "$application = $rule | Get-NetFirewallApplicationFilter; "
        '[pscustomobject]@{ group = "$($rule.Group)"; action = "$($rule.Action)"; '
        'enabled = "$($rule.Enabled)"; direction = "$($rule.Direction)"; profile = "$($rule.Profile)"; '
        'protocol = "$($port.Protocol)"; ports = @($port.LocalPort); addresses = @($address.RemoteAddress); '
        'program = "$($application.Program)" } }; '
        "ConvertTo-Json -InputObject @($found) -Depth 3"
    )


def parse_rules(text: str) -> tuple[FirewallRule, ...]:
    """Read what :func:`read_script` printed.

    :param text: the output.
    :returns: the rules.
    :raises ValueError: when the text is not that output.
    """
    try:
        return tuple(
            FirewallRule(
                group=str(entry["group"]),
                action=str(entry["action"]),
                enabled=entry["enabled"] == "True",
                direction=str(entry["direction"]),
                profile=str(entry["profile"]),
                protocol=str(entry["protocol"]),
                ports=tuple(str(port) for port in entry["ports"]),
                addresses=tuple(str(address) for address in entry["addresses"]),
                program=str(entry["program"]),
            )
            for entry in json.loads(text)
        )
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        raise ValueError(f"not a list of firewall rules: {error}") from error


def read_rules(program: str) -> tuple[FirewallRule, ...] | None:
    """The rules for ``program`` and of :data:`RULE_GROUP`, without elevation.

    :param program: the program's path.
    :returns: them, or ``None`` when Windows could not be asked.
    """
    try:
        answer = subprocess.run(  # nosec B603 B607  # "powershell" resolved off PATH, never a shell
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", read_script(program)],
            check=True,
            capture_output=True,
            timeout=READ_TIMEOUT_SECONDS,
            creationflags=CREATE_NO_WINDOW,
        )
        return parse_rules(answer.stdout.decode("utf-8-sig"))
    except OSError, subprocess.SubprocessError, ValueError:
        LOG.warning("Could not read the firewall rules", exc_info=True)
        return None


def judge_rules(rules: tuple[FirewallRule, ...], program: str, port: int) -> RuleState:
    """What ``rules`` amount to for ``program`` on ``port``. A rule that blocks it wins over one that allows it, as it
    does in Windows.

    :param rules: :func:`read_rules`.
    :param program: the program's path.
    :param port: the node's port.
    """
    of_program = [rule for rule in rules if rule.is_for(program)]
    if any(rule.action == "Block" and rule.covers(port) for rule in of_program):
        return RuleState.BLOCKED
    own = [rule for rule in of_program if rule.group == RULE_GROUP]
    matching = [
        rule
        for rule in own
        if rule.action == "Allow"
        and rule.direction == "Inbound"
        and rule.protocol == "TCP"
        and rule.ports == (str(port),)
        and rule.profile == "Private"
        and rule.addresses == ("LocalSubnet",)
    ]
    if any(rule.enabled for rule in matching):
        return RuleState.MATCHES
    if matching:
        return RuleState.DISABLED
    return RuleState.DIFFERENT if own else RuleState.MISSING


def rule_state(program: str, port: int) -> RuleState:
    """What the firewall holds for ``program`` on ``port``.

    :param program: the program's path.
    :param port: the node's port.
    """
    return rule_states(program, (port,))[0]


def rule_states(program: str, ports: Sequence[int]) -> tuple[RuleState, ...]:
    """What the firewall holds for ``program`` on each of ``ports``, from one reading of it.

    :param program: the program's path.
    :param ports: the ports asked about.
    :returns: one state per port, in their order.
    """
    rules = read_rules(program)
    return tuple(RuleState.UNKNOWN if rules is None else judge_rules(rules, program, port) for port in ports)


def has_rule(program: str) -> bool:
    """Whether there is a rule of ours for ``program``, whatever its port.

    :param program: the program's path.
    """
    return any(rule.group == RULE_GROUP and rule.is_for(program) for rule in read_rules(program) or ())


def removal_script(program: str, condition: str) -> str:
    """The script that removes the inbound rules for ``program`` that meet ``condition``.

    :param program: the program's path.
    :param condition: a PowerShell condition on ``$_``, the rule.
    """
    return (
        f"Get-NetFirewallApplicationFilter -Program {quoted(program)} -ErrorAction SilentlyContinue |\n"
        "  Get-NetFirewallRule |\n"
        f"  Where-Object {{ $_.Direction -eq 'Inbound' -and ({condition}) }} |\n"
        "  Remove-NetFirewallRule"
    )


def add_script(program: str, port: int) -> str:
    """What :func:`add_rule` runs elevated, as the user is shown it.

    :param program: the program's path.
    :param port: the node's port.
    """
    removal = removal_script(program, f"$_.Action -eq 'Block' -or $_.Group -eq {quoted(RULE_GROUP)}")
    return (
        f"{removal}\nNew-NetFirewallRule -DisplayName {quoted(RULE_NAME)} -Group {quoted(RULE_GROUP)} "
        f"-Direction Inbound -Action Allow -Protocol TCP -LocalPort {int(port)} -Profile Private "
        f"-RemoteAddress LocalSubnet -Program {quoted(program)} | Out-Null"
    )


def remove_script(program: str) -> str:
    """What :func:`remove_rule` runs elevated, as the user is shown it.

    :param program: the program's path.
    """
    return removal_script(program, f"$_.Group -eq {quoted(RULE_GROUP)}")


def add_rule(program: str, port: int) -> None:
    """Put our rule for ``program`` on ``port`` in place, in one elevated step, asking UAC once. It replaces an earlier
    one of ours and removes any rule that blocks the program, since that one would win.

    :param program: the program's path.
    :param port: the node's port.
    """
    run_elevated(add_script(program, port))


def remove_rule(program: str) -> None:
    """Remove our rule for ``program``, asking UAC once.

    :param program: the program's path.
    """
    run_elevated(remove_script(program))
