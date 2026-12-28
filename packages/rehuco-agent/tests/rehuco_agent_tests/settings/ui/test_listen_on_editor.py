"""Tests for ListenOnEditor: the *Listen on* entries as one settings value (#515)."""

from typing import Final

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QRadioButton
from pytest import mark
from pytestqt.qtbot import QtBot
from rehuco_agent.settings.ui.listen_on_editor import ListenOnEditor
from rehuco_node.listening import NetworkAddress

ETHERNET: Final = NetworkAddress("Ethernet", "{A}", "192.168.1.103", "192.168.1.0/24")
SECOND: Final = NetworkAddress("Ethernet", "{A}", "192.168.1.104", "192.168.1.0/24")
WIFI: Final = NetworkAddress("Wi-Fi", "{B}", "10.0.0.12", "10.0.0.0/24")


def make_editor(qtbot: QtBot, *addresses: NetworkAddress) -> ListenOnEditor:
    """An editor on a machine with ``addresses``."""
    editor = ListenOnEditor(addresses=lambda: addresses)
    qtbot.addWidget(editor)
    return editor


def labels(editor: ListenOnEditor) -> list[str]:
    """The radios' texts, those on their way out left aside."""
    return [button.text() for button in editor.findChildren(QRadioButton) if not button.isHidden() and button.text()]


def test_one_entry_per_network_beside_localhost_and_all(qtbot: QtBot) -> None:
    """Each network is listed once, with its interface and first address; localhost is picked at first.

    **Test steps:**

    * build the editor over three addresses on two networks
    """
    editor = make_editor(qtbot, ETHERNET, SECOND, WIFI)

    assert sorted(labels(editor)) == sorted(
        [
            "Localhost (127.0.0.1)",
            "Ethernet (192.168.1.103)",
            "Wi-Fi (10.0.0.12)",
            "All (every address of this machine)",
        ]
    )
    assert editor.settings_value() == "localhost"
    assert not editor.problem


@mark.parametrize("value", ["localhost", "all", "network:192.168.1.0/24", "typed:192.168.1.103, 10.0.0.0/24"])
def test_each_choice_reads_back_as_written(qtbot: QtBot, value: str) -> None:
    """What is shown is what is read.

    **Test steps:**

    * set the value and read it
    """
    editor = make_editor(qtbot, ETHERNET)

    editor.set_settings_value(value)

    assert editor.settings_value() == value


def test_a_chosen_network_the_computer_left_stays_listed(qtbot: QtBot) -> None:
    """The saved network is kept, and says it is not there, across a reread on show.

    **Test steps:**

    * choose a network the machine is not on, then show the editor
    """
    editor = make_editor(qtbot, ETHERNET)
    editor.set_settings_value("network:10.0.0.0/24")

    editor.show()

    assert "10.0.0.0/24 (this computer is not on it now)" in labels(editor)
    assert editor.settings_value() == "network:10.0.0.0/24"


def test_typing_picks_the_typed_entry_and_says_what_is_wrong(qtbot: QtBot) -> None:
    """Typing selects the line's radio; unreadable text shows its reason until it is right.

    **Test steps:**

    * type a wrong entry, then a right one
    """
    editor = make_editor(qtbot)
    changes: list[None] = []
    editor.choice_changed.connect(lambda: changes.append(None))
    edit = editor._ListenOnEditor__ui.typed_edit  # type: ignore[attr-defined]  # pylint: disable=protected-access

    qtbot.keyClicks(edit, "nas")
    assert editor.problem == "'nas' is neither an address nor a subnet"
    edit.selectAll()
    qtbot.keyClick(edit, Qt.Key.Key_Delete)
    qtbot.keyClicks(edit, "10.0.0.0/24")

    assert editor.settings_value() == "typed:10.0.0.0/24"
    assert not editor.problem
    assert changes
