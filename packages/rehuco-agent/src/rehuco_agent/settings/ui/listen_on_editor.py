"""The *Listen on* entries: localhost, one per network this machine is on, all of them, or typed ones, as one settings
value (#515, [[discovery-trust-access#remote-admin]])."""

from collections.abc import Callable, Sequence
from typing import Final, override

from PySide6.QtCore import Signal
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import QButtonGroup, QRadioButton, QWidget
from rehuco_node.listening import ListenChoice, ListenKind, NetworkAddress, machine_addresses, typed_entries

from .listen_on_editor_ui import Ui_ListenOnEditor


class ListenOnEditor(QWidget):
    """One radio per place to listen, and a last one with a line for addresses and subnets.

    The editor is one settings value for the frame snapshot ([[appendices.settings-pages#dirty-state-ui]]), the text
    :class:`~rehuco_node.listening.ListenChoice` writes; its radios and its edit are inside it and so are not values of
    their own. The network entries are read again each time the editor is shown, since a laptop changes networks. A
    network that is chosen but not there stays listed, saying so.

    :param parent: optional Qt parent.
    :param addresses: reads this machine's network addresses.
    """

    choice_changed = Signal()
    """The staged choice or the typed text changed."""

    def __init__(
        self, parent: QWidget | None = None, addresses: Callable[[], Sequence[NetworkAddress]] = machine_addresses
    ) -> None:
        super().__init__(parent)
        self.__ui: Final = Ui_ListenOnEditor()
        self.__ui.setupUi(self)
        self.__addresses: Final = addresses
        self.__networks: dict[str, QRadioButton] = {}
        self.__group: Final = QButtonGroup(self)
        for button in (self.__ui.localhost_radio_button, self.__ui.all_radio_button, self.__ui.typed_radio_button):
            self.__group.addButton(button)
        self.__ui.typed_problem_label.hide()
        self.__group.buttonToggled.connect(self.__on_changed)
        self.__ui.typed_edit.textChanged.connect(self.__on_changed)
        self.__ui.typed_edit.textEdited.connect(self.__select_typed)
        self.__list_networks("")

    @property
    def problem(self) -> str:
        """Why the typed entry, when it is the one picked, cannot be used; ``""`` when the choice can be."""
        if not self.__ui.typed_radio_button.isChecked():
            return ""
        try:
            typed_entries(self.__ui.typed_edit.text())
        except ValueError as error:
            return str(error)
        return ""

    def settings_value(self) -> str:
        """The staged choice, as :class:`~rehuco_node.listening.ListenChoice` writes it."""
        if self.__ui.typed_radio_button.isChecked():
            return f"{ListenKind.TYPED}:{self.__ui.typed_edit.text().strip()}"
        if self.__ui.all_radio_button.isChecked():
            return ListenChoice(ListenKind.ALL).text
        for network, button in self.__networks.items():
            if button.isChecked():
                return ListenChoice(ListenKind.NETWORK, network).text
        return ListenChoice().text

    def set_settings_value(self, value: object) -> None:
        """Show ``value``.

        :param value: what :meth:`settings_value` returned.
        """
        head, _, rest = str(value).partition(":")
        if head == ListenKind.TYPED:
            self.__ui.typed_edit.setText(rest)
            self.__ui.typed_radio_button.setChecked(True)
        elif head == ListenKind.ALL:
            self.__ui.all_radio_button.setChecked(True)
        elif head == ListenKind.NETWORK:
            if rest not in self.__networks:
                self.__list_networks(rest)
            self.__networks[rest].setChecked(True)
        else:
            self.__ui.localhost_radio_button.setChecked(True)

    @override
    def showEvent(self, event: QShowEvent) -> None:
        """Read the networks again, keeping the choice.

        :param event: the event.
        """
        value = self.settings_value()
        head, _, rest = value.partition(":")
        self.__list_networks(rest if head == ListenKind.NETWORK else "")
        self.set_settings_value(value)
        super().showEvent(event)

    def __list_networks(self, chosen: str) -> None:
        """Put one radio per network this machine is on between localhost and All.

        :param chosen: a network to list even when the machine is not on it; ``""`` for none.
        """
        for button in self.__networks.values():
            self.__group.removeButton(button)
            button.hide()
            button.deleteLater()
        networks: dict[str, QRadioButton] = {}
        labels: dict[str, str] = {}
        for address in self.__addresses():
            labels.setdefault(address.network, f"{address.interface} ({address.address})")
        if chosen and chosen not in labels:
            labels[chosen] = f"{chosen} (this computer is not on it now)"
        for network, label in labels.items():
            button = QRadioButton(label, self)
            self.__ui.networks_layout.addWidget(button)
            self.__group.addButton(button)
            networks[network] = button
            # a child added while the editor is being shown stays hidden unless told otherwise
            button.show()
        self.__networks = networks

    def __select_typed(self) -> None:
        """Typing picks the typed entry."""
        self.__ui.typed_radio_button.setChecked(True)

    def __on_changed(self) -> None:
        """Say what is wrong with the typed text, if anything, and announce the change."""
        problem = self.problem
        self.__ui.typed_problem_label.setText(problem)
        self.__ui.typed_problem_label.setVisible(bool(problem))
        self.choice_changed.emit()
