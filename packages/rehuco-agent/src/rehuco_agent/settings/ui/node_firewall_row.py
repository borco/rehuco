"""The firewall row of the local node's block: add, remove and verify the rule, with what was found (#515)."""

import sys
from collections.abc import Callable
from typing import Final

from PySide6.QtWidgets import QWidget

from ...node_network_access import NodeNetworkAccess
from ...node_status_text import RULE_TEXTS
from .node_firewall_row_ui import Ui_NodeFirewallRow

ASKING_TEXT: Final = "Asking Windows…"


class NodeFirewallRow(QWidget):
    """The three buttons and the result line. They act at once, on the port now shown: nothing of theirs is staged.

    Hidden until :meth:`bind` gives it something to act on, and off Windows altogether.

    :param parent: optional Qt parent.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.__ui: Final = Ui_NodeFirewallRow()
        self.__ui.setupUi(self)
        self.__access: NodeNetworkAccess | None = None
        self.__port: Callable[[], int] = lambda: 0
        self.__ui.add_button.clicked.connect(self.__on_add_clicked)
        self.__ui.remove_button.clicked.connect(self.__on_remove_clicked)
        self.__ui.verify_button.clicked.connect(self.__on_verify_clicked)
        self.hide()

    def bind(self, access: NodeNetworkAccess | None, port: Callable[[], int]) -> None:
        """Act through ``access``.

        :param access: what asks the firewall; ``None`` leaves the row hidden.
        :param port: reads the port now shown.
        """
        if access is None or sys.platform != "win32":
            return
        self.__access = access
        self.__port = port
        access.rule_state_changed.connect(self.__show_result)
        self.__show_result()
        self.show()

    def __on_add_clicked(self) -> None:
        """Add the rule for the port shown."""
        if self.__access is not None:
            self.__access.add_rule(self.__port())

    def __on_remove_clicked(self) -> None:
        """Remove the rule."""
        if self.__access is not None:
            self.__access.remove_rule(self.__port())

    def __on_verify_clicked(self) -> None:
        """Say what the firewall holds for the port shown."""
        if self.__access is not None:
            self.__access.verify_rule(self.__port())

    def __show_result(self) -> None:
        """Say what was found, and hold the buttons while Windows is asked."""
        if self.__access is None:
            return
        busy = self.__access.busy
        state = self.__access.state
        for button in (self.__ui.add_button, self.__ui.remove_button, self.__ui.verify_button):
            button.setEnabled(not busy)
        text = ASKING_TEXT if busy else "" if state is None else RULE_TEXTS[state]
        self.__ui.result_label.setText(text)
        self.__ui.result_label.setVisible(bool(text))
