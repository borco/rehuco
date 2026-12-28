"""Tests for the popup of Connect a Device (#796)."""

from typing import Final

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QWidget
from pytest import fixture, mark
from pytestqt.qtbot import QtBot
from rehuco_agent.dialogs.connect_device_dialog import CODES_PER_ROW, ConnectDeviceDialog, expiry_text
from rehuco_agent.qr_code_widget import QrCodeWidget
from rehuco_node.local_node import ListenedAddress

LAN: Final = ListenedAddress("Ethernet", "192.168.1.103")
WIFI: Final = ListenedAddress("Wi-Fi", "10.0.0.12")


@fixture
def dialog(qtbot: QtBot) -> ConnectDeviceDialog:
    """The popup for one password."""
    popup = ConnectDeviceDialog("ioan", "K7QF-3M9T")
    qtbot.addWidget(popup)
    return popup


def cell_of(code: QrCodeWidget) -> QWidget:
    """What holds a code with its labels.

    :param code: the code.
    """
    cell = code.parentWidget()
    assert cell is not None
    return cell


def shown_links(dialog: ConnectDeviceDialog) -> list[str]:
    """What the codes now shown say.

    :param dialog: the popup.
    """
    return [code.text for code in dialog.findChildren(QrCodeWidget) if not cell_of(code).isHidden()]


def label_texts(dialog: ConnectDeviceDialog) -> list[str]:
    """Every label's text.

    :param dialog: the popup.
    """
    return [label.text() for label in dialog.findChildren(QLabel)]


@mark.parametrize(
    ("seconds", "text"),
    [(None, "Does not expire"), (102, "Expires in 1:42"), (600, "Expires in 10:00"), (5, "Expires in 0:05")],
)
def test_the_time_left_is_said_in_minutes_and_seconds(
    dialog: ConnectDeviceDialog, seconds: int | None, text: str
) -> None:
    """The time left reads as minutes and seconds, or as none.

    **Test steps:**

    * word the parameter's seconds, and show them
    """
    assert expiry_text(seconds) == text

    dialog.show_time_left(seconds)

    assert text in label_texts(dialog)


def test_one_code_for_each_address_and_the_password_to_type(dialog: ConnectDeviceDialog) -> None:
    """Every address has a code with its link, its interface and address under it; the password is there once more as
    text, and the popup blocks the whole application.

    **Test steps:**

    * show two addresses
    * verify the links, the labels, the user and the password, and the modality
    """
    dialog.show_addresses(8348, (LAN, WIFI))

    assert shown_links(dialog) == [
        "https://192.168.1.103:8348/login?otp=K7QF-3M9T",
        "https://10.0.0.12:8348/login?otp=K7QF-3M9T",
    ]
    texts = label_texts(dialog)
    for text in ("Ethernet", "192.168.1.103:8348", "Wi-Fi", "10.0.0.12:8348", "Connect a Device: ioan", "K7QF-3M9T"):
        assert text in texts
    assert dialog.windowModality() == Qt.WindowModality.ApplicationModal


def test_changed_addresses_redraw_the_codes_and_the_same_ones_do_not(dialog: ConnectDeviceDialog) -> None:
    """The codes follow the addresses; showing the same ones again keeps the widgets.

    **Test steps:**

    * show one address twice, verify the same widget
    * show another, verify its code alone is left
    """
    dialog.show_addresses(8348, (LAN,))
    first = dialog.findChild(QrCodeWidget)
    dialog.show_addresses(8348, (LAN,))
    assert dialog.findChildren(QrCodeWidget) == [first]

    dialog.show_addresses(8348, (WIFI,))

    assert shown_links(dialog) == ["https://10.0.0.12:8348/login?otp=K7QF-3M9T"]


def test_many_codes_wrap_onto_another_row(qtbot: QtBot, dialog: ConnectDeviceDialog) -> None:
    """The fourth code starts a second row, under the first.

    **Test steps:**

    * show one address more than a row holds
    * verify where the last code is
    """
    addresses = [ListenedAddress(f"Network {index}", f"10.0.0.{index}") for index in range(CODES_PER_ROW + 1)]
    dialog.show_addresses(8348, addresses)
    with qtbot.waitExposed(dialog):
        dialog.show()

    cells = [cell_of(code) for code in dialog.findChildren(QrCodeWidget)]

    assert cells[-1].x() == cells[0].x()
    assert cells[-1].y() > cells[0].y()
    assert len({cell.y() for cell in cells[:-1]}) == 1
