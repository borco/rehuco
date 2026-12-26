"""Tests for firewall_uninstall_windows: the uninstaller's question about the node's firewall rule (#515). No test
reads or changes the real firewall."""

import pytest
from PySide6.QtWidgets import QMessageBox
from pytest import mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot

pytest.importorskip("winreg")

from rehuco_agent import firewall_uninstall_windows as uninstall  # noqa: E402  # pylint: disable=wrong-import-position
from rehuco_agent.__main__ import main  # noqa: E402  # pylint: disable=wrong-import-position


@mark.windows
def test_with_no_rule_nothing_is_asked(mocker: MockerFixture, qtbot: QtBot) -> None:
    """An installation that never had a rule uninstalls without a question.

    **Test steps:**

    * report no rule and ask
    """
    del qtbot
    mocker.patch.object(uninstall, "node_program", return_value="C:/Rehuco.exe")
    mocker.patch.object(uninstall, "has_rule", return_value=False)
    shown = mocker.patch.object(QMessageBox, "exec")

    assert uninstall.ask_remove_firewall_rule() == 0

    shown.assert_not_called()


@mark.windows
@mark.parametrize("answer", [QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No])
def test_the_rule_is_removed_only_on_yes(
    mocker: MockerFixture, qtbot: QtBot, answer: QMessageBox.StandardButton
) -> None:
    """*Yes* removes the rule; *No* keeps it.

    **Test steps:**

    * report a rule, answer, and verify the removal
    """
    del qtbot
    mocker.patch.object(uninstall, "node_program", return_value="C:/Rehuco.exe")
    mocker.patch.object(uninstall, "has_rule", return_value=True)
    mocker.patch.object(QMessageBox, "exec", return_value=answer)
    detailed = mocker.patch.object(QMessageBox, "setDetailedText")
    remove = mocker.patch.object(uninstall, "remove_rule")

    assert uninstall.ask_remove_firewall_rule() == 0

    assert remove.called == (answer == QMessageBox.StandardButton.Yes)
    assert "Remove-NetFirewallRule" in detailed.call_args[0][0]


@mark.windows
def test_the_flag_asks_the_question_and_starts_nothing(mocker: MockerFixture) -> None:
    """``--ask-remove-firewall-rule`` asks and returns, without launching the window.

    **Test steps:**

    * run ``main`` with the flag
    """
    mocker.patch("sys.argv", ["C:\\apps\\Rehuco.exe", "--ask-remove-firewall-rule"])
    ask = mocker.patch.object(uninstall, "ask_remove_firewall_rule", return_value=0)
    run = mocker.patch("rehuco_agent.app.run")

    assert main() == 0

    ask.assert_called_once()
    run.assert_not_called()
