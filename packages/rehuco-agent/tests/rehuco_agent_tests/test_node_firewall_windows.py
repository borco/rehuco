"""Tests for node_firewall_windows: the node's firewall rule, read, added and removed (#515). No test reaches
PowerShell or the real firewall."""

import json
import os
import subprocess
from typing import Any, Final

from PySide6.QtCore import QCoreApplication
from pytest import LogCaptureFixture, mark, raises
from pytest_mock import MockerFixture
from rehuco_agent import node_firewall_windows as firewall
from rehuco_agent.elevated_powershell_windows import CREATE_NO_WINDOW
from rehuco_agent.node_firewall_windows import FirewallRule, RuleState

PROGRAM: Final = r"C:\Apps\Rehuco\Rehuco.exe"


def rule(**changes: Any) -> FirewallRule:
    """Our rule as it is when it matches port 8348, with ``changes`` made to it."""
    values: dict[str, Any] = {
        "group": "Rehuco",
        "action": "Allow",
        "enabled": True,
        "direction": "Inbound",
        "profile": "Private",
        "protocol": "TCP",
        "ports": ("8348",),
        "addresses": ("LocalSubnet",),
        "program": PROGRAM,
    }
    return FirewallRule(**(values | changes))


@mark.parametrize(
    ("rules", "state"),
    [
        ((), RuleState.MISSING),
        ((rule(),), RuleState.MATCHES),
        ((rule(program=PROGRAM.upper()),), RuleState.MATCHES),
        ((rule(enabled=False),), RuleState.DISABLED),
        ((rule(ports=("9000",)),), RuleState.DIFFERENT),
        ((rule(addresses=("Any",)),), RuleState.DIFFERENT),
        ((rule(profile="Private, Public"),), RuleState.DIFFERENT),
        ((rule(program=r"C:\other.exe"),), RuleState.MISSING),
        ((rule(), rule(group="", action="Block", ports=("Any",), profile="Private, Public")), RuleState.BLOCKED),
        ((rule(group="", action="Block", protocol="Any", ports=("Any",), profile="Any"),), RuleState.BLOCKED),
        ((rule(), rule(group="", action="Block", protocol="UDP", ports=("Any",))), RuleState.MATCHES),
        ((rule(), rule(group="", action="Block", profile="Public", ports=("Any",))), RuleState.MATCHES),
        ((rule(), rule(group="", action="Block", enabled=False, ports=("Any",))), RuleState.MATCHES),
        ((rule(group=""),), RuleState.MISSING),
    ],
)
def test_the_rules_are_judged_as_windows_applies_them(rules: tuple[FirewallRule, ...], state: RuleState) -> None:
    """Each set of rules amounts to one state; a rule that blocks wins, and another program's says nothing.

    **Test steps:**

    * judge the rules for the program and port
    * verify the state
    """
    assert firewall.judge_rules(rules, PROGRAM, 8348) == state


def test_the_read_script_names_the_program_and_the_group() -> None:
    """The script asks for the program's rules and ours, with a quote in the path kept literal.

    **Test steps:**

    * build the script for a path with a quote in it
    * verify the doubled quote and the group
    """
    script = firewall.read_script(r"C:\Ann's\Rehuco.exe")

    assert r"-Program 'C:\Ann''s\Rehuco.exe'" in script
    assert "-Group 'Rehuco'" in script
    assert "ConvertTo-Json -InputObject @($found)" in script


def printed(*entries: FirewallRule) -> bytes:
    """What the read script prints for ``entries``, byte-order mark included."""
    data = [
        {
            "group": entry.group,
            "action": entry.action,
            "enabled": str(entry.enabled),
            "direction": entry.direction,
            "profile": entry.profile,
            "protocol": entry.protocol,
            "ports": list(entry.ports),
            "addresses": list(entry.addresses),
            "program": entry.program,
        }
        for entry in entries
    ]
    return json.dumps(data).encode("utf-8-sig")


def test_reading_runs_one_hidden_powershell_without_elevation(mocker: MockerFixture) -> None:
    """``read_rules`` parses what PowerShell prints, with no window and a time limit.

    **Test steps:**

    * mock ``subprocess.run`` to print one rule
    * read; verify the rule, and that nothing asked for elevation
    """
    run = mocker.patch(f"{firewall.__name__}.subprocess.run")
    run.return_value.stdout = printed(rule())

    assert firewall.read_rules(PROGRAM) == (rule(),)

    argv = run.call_args[0][0]
    assert argv[-2:] == ["-Command", firewall.read_script(PROGRAM)]
    assert "RunAs" not in " ".join(argv)
    assert run.call_args[1]["timeout"] == firewall.READ_TIMEOUT_SECONDS
    assert run.call_args[1]["creationflags"] == CREATE_NO_WINDOW


@mark.parametrize(
    "failure",
    [OSError("no powershell"), subprocess.TimeoutExpired("powershell", 60), subprocess.CalledProcessError(1, "p")],
)
def test_a_firewall_that_cannot_be_asked_reads_as_unknown(
    mocker: MockerFixture, caplog: LogCaptureFixture, failure: Exception
) -> None:
    """A PowerShell that fails is not taken for a firewall without rules.

    **Test steps:**

    * make ``subprocess.run`` fail
    * verify the unknown state, no rule of ours, and the warning
    """
    mocker.patch(f"{firewall.__name__}.subprocess.run", side_effect=failure)

    assert firewall.rule_state(PROGRAM, 8348) == RuleState.UNKNOWN
    assert not firewall.has_rule(PROGRAM)
    assert "Could not read the firewall rules" in caplog.text


@mark.parametrize("text", ["not json", '[{"group": "Rehuco"}]', "[1]"])
def test_output_that_is_no_list_of_rules_is_refused(text: str) -> None:
    """``parse_rules`` refuses anything else.

    **Test steps:**

    * parse the text
    * verify it raises
    """
    with raises(ValueError, match="not a list of firewall rules"):
        firewall.parse_rules(text)


def test_has_rule_finds_ours_whatever_its_port(mocker: MockerFixture) -> None:
    """A rule of our group for this program counts, on any port.

    **Test steps:**

    * let the read find our rule for another port
    * verify there is a rule
    """
    mocker.patch.object(firewall, "read_rules", return_value=(rule(ports=("9000",)),))

    assert firewall.has_rule(PROGRAM)
    assert firewall.rule_state(PROGRAM, 8348) == RuleState.DIFFERENT


def test_several_ports_are_judged_from_one_reading(mocker: MockerFixture) -> None:
    """``rule_states`` reads the firewall once, however many ports are asked about.

    **Test steps:**

    * let the read find our rule for one of two ports
    * verify each port's state and the single read
    """
    read = mocker.patch.object(firewall, "read_rules", return_value=(rule(ports=("9000",)),))

    assert firewall.rule_states(PROGRAM, (9000, 8348)) == (RuleState.MATCHES, RuleState.DIFFERENT)
    read.assert_called_once_with(PROGRAM)


def test_adding_removes_blocks_and_the_old_rule_in_one_elevated_step(mocker: MockerFixture) -> None:
    """``add_rule`` asks UAC once: the program's blocking rules and our old one go, and the new rule is made.

    **Test steps:**

    * mock the elevated run
    * add the rule; verify the single script
    """
    run = mocker.patch.object(firewall, "run_elevated")

    firewall.add_rule(PROGRAM, 8348)

    run.assert_called_once()
    script = run.call_args[0][0]
    assert "$_.Action -eq 'Block' -or $_.Group -eq 'Rehuco'" in script
    assert "Remove-NetFirewallRule" in script
    assert "-Action Allow -Protocol TCP -LocalPort 8348 -Profile Private -RemoteAddress LocalSubnet" in script
    assert f"-Program '{PROGRAM}'" in script


def test_removing_takes_only_our_rule(mocker: MockerFixture) -> None:
    """``remove_rule`` leaves every rule that is not of our group.

    **Test steps:**

    * mock the elevated run
    * remove the rule; verify the condition
    """
    run = mocker.patch.object(firewall, "run_elevated")

    firewall.remove_rule(PROGRAM)

    script = run.call_args[0][0]
    assert "($_.Group -eq 'Rehuco')" in script
    assert "Block" not in script


def test_the_program_is_named_by_its_real_path(mocker: MockerFixture) -> None:
    """``node_program`` resolves links, since the firewall knows the program by its real path.

    **Test steps:**

    * mock the application's path and its resolution
    * verify the resolved path
    """
    mocker.patch.object(QCoreApplication, "applicationFilePath", return_value="C:/link/python.exe")
    mocker.patch.object(os.path, "realpath", return_value="C:/real/python.exe")

    assert firewall.node_program() == os.path.normpath("C:/real/python.exe")
