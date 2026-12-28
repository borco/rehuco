"""The popup of **Connect a Device…** (#796, [[discovery-trust-access#user-auth]])."""

from collections.abc import Sequence
from typing import Final

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QDialog, QLabel, QVBoxLayout, QWidget
from rehuco_node.local_node import ListenedAddress

from ..node_login_links import login_link
from ..qr_code_widget import QrCodeWidget
from .connect_device_dialog_ui import Ui_ConnectDeviceDialog

CODES_PER_ROW: Final = 3

CODE_SCALE: Final = 1.5
"""How much larger than the rest the typed code is written."""


def expiry_text(seconds: int | None) -> str:
    """The time left, in words.

    :param seconds: how many are left; ``None`` for no end.
    """
    if seconds is None:
        return "Does not expire"
    return f"Expires in {seconds // 60}:{seconds % 60:02}"


class ConnectDeviceDialog(QDialog):
    """One QR code for each address the node is reached at, the one password they all carry, whom it logs in and the
    time left.

    It shows what it is given and asks the node nothing. *Cancel*, Esc and the window's own close all reject it.

    :param username: whom the password logs in.
    :param code: the password.
    :param parent: optional Qt parent.
    """

    def __init__(self, username: str, code: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.__ui: Final = Ui_ConnectDeviceDialog()
        self.__ui.setupUi(self)
        # QDialog.open() would block this window only
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.__code: Final = code
        self.__shown: tuple[int, tuple[ListenedAddress, ...]] | None = None
        self.__cells: list[QWidget] = []
        self.__ui.username_label.setText(f"Connect a Device: {username}")
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        font.setPointSizeF(self.font().pointSizeF() * CODE_SCALE)
        font.setBold(True)
        self.__ui.code_label.setFont(font)
        self.__ui.code_label.setText(code)

    def show_addresses(self, port: int, addresses: Sequence[ListenedAddress]) -> None:
        """Show a code for each address, in place of those shown before; nothing is redrawn when they are the same.

        :param port: the node's port.
        :param addresses: where the node is reached from the network.
        """
        wanted = (port, tuple(addresses))
        if wanted == self.__shown:
            return
        self.__shown = wanted
        for cell in self.__cells:
            self.__ui.codes_layout.removeWidget(cell)
            cell.hide()
            cell.deleteLater()
        self.__cells = [self.__make_cell(port, address) for address in addresses]
        for index, cell in enumerate(self.__cells):
            self.__ui.codes_layout.addWidget(cell, index // CODES_PER_ROW, index % CODES_PER_ROW)

    def show_time_left(self, seconds: int | None) -> None:
        """Show how long the password is still good for.

        :param seconds: how many seconds; ``None`` for no end.
        """
        self.__ui.expiry_label.setText(expiry_text(seconds))

    def __make_cell(self, port: int, address: ListenedAddress) -> QWidget:
        """One code with its interface and address under it.

        :param port: the node's port.
        :param address: where the node is reached.
        """
        cell = QWidget(self)
        layout = QVBoxLayout(cell)
        layout.setContentsMargins(0, 0, 0, 0)
        code = QrCodeWidget(login_link(address.address, port, self.__code), cell)
        layout.addWidget(code)
        for text in (address.interface, f"{address.address}:{port}"):
            label = QLabel(cell)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setText(text)
            label.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            label.setWordWrap(True)
            label.setFixedWidth(code.sizeHint().width())
            layout.addWidget(label)
        layout.addStretch()
        return cell
