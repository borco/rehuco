"""The Local node block's wiring, for the Local Node page (#506, #515)."""

from typing import TYPE_CHECKING, Final, cast

from borco_pyside.theming import ApplicationPaletteChangeNotifier
from PySide6.QtGui import QAction, QPalette
from PySide6.QtWidgets import QApplication
from rehuco_node.listening import ListenChoice, machine_addresses
from rehuco_node.logins import FIRST_REAUTHENTICATE_DAYS, LAST_REAUTHENTICATE_DAYS

from ...node_host import NodeHost, certificate_path
from ...node_network_access import NodeNetworkAccess
from ...node_status_text import status_html
from ..node_settings import LAST_QR_EXPIRATION_MINUTES, NodeSettings, shared_node_settings
from ..persistent_settings import persistent_settings

if TYPE_CHECKING:
    from .local_node_page_ui import Ui_LocalNodePage

NO_HOST_STATUS: Final = "The local node is managed by the main window."
"""Shown when the page was built without a `NodeHost` to ask -- a test, or a page shown on its own."""


def certificate_addresses() -> list[str]:
    """The addresses a new certificate is to name, beside localhost's: those the saved choice stands for."""
    choice = ListenChoice.parse(shared_node_settings().listen_on)
    return [entry.address for entry in choice.chosen(machine_addresses())]


class NodeBlock:
    """Binds the Local Node page's controls to the shared `NodeSettings`, the `NodeHost` the main
    window owns, and its `NodeNetworkAccess` (#506, #515).

    **Not a widget**, for the reason `TrayBlock` gives: the block itself is a plain ``QFrame`` declared in the
    page's ``.ui``, and what lives here is the behavior -- the half that reads and writes storage.

    The two checkboxes, *Listen on*, the port and the two sliders are staged until :meth:`save_changes` pushes them
    into the shared `NodeSettings`, which the host and the network access follow. The firewall and certificate rows
    act at once, and so does *Connect a Device…*, on the saved values.

    :param ui: the page's widgets.
    :param host: the node host to read the state from; ``None`` leaves the line static.
    :param access: what asks the firewall; ``None`` leaves its row out.
    :param connect_action: the main window's *Connect a Device…*; ``None`` leaves its button out.
    """

    def __init__(
        self,
        ui: Ui_LocalNodePage,
        host: NodeHost | None,
        access: NodeNetworkAccess | None = None,
        connect_action: QAction | None = None,
    ) -> None:
        self.__ui: Final = ui
        self.__host: Final = host
        self.__access: Final = access
        ui.node_enabled_check_box.toggled.connect(self.__sync_web_controls)
        ui.serve_web_check_box.toggled.connect(self.__sync_web_controls)
        ui.qr_expiration_slider.setRange(0, LAST_QR_EXPIRATION_MINUTES)
        ui.qr_expiration_slider.valueChanged.connect(self.__show_slider_values)
        ui.reauthenticate_slider.setRange(FIRST_REAUTHENTICATE_DAYS, LAST_REAUTHENTICATE_DAYS)
        ui.reauthenticate_slider.valueChanged.connect(self.__show_slider_values)
        ui.connect_device_button.setVisible(connect_action is not None)
        if connect_action is not None:
            ui.connect_device_button.setEnabled(connect_action.isEnabled())
            ui.connect_device_button.setToolTip(connect_action.toolTip())
            connect_action.enabledChanged.connect(ui.connect_device_button.setEnabled)
            ui.connect_device_button.clicked.connect(connect_action.trigger)
        ui.firewall_row.bind(access, ui.port_spin_box.value)
        if host is None:
            ui.node_status_label.setText(NO_HOST_STATUS)
        else:
            ui.certificate_row.bind(certificate_path(), host, certificate_addresses)
            host.state_changed.connect(self.__show_status)
            host.status_changed.connect(self.__show_status)
            if access is not None:
                access.rule_state_changed.connect(self.__show_status)
            # the links' color is written into the line, so a theme change writes it again
            app = cast(QApplication, QApplication.instance())
            ApplicationPaletteChangeNotifier.for_application(app).palette_changed.connect(self.__show_status)
            self.__show_status()
        self.drop_changes()

    def is_dirty(self) -> bool:
        """Whether a staged control differs from the shared settings' current value."""
        settings = shared_node_settings()
        return (
            self.__ui.node_enabled_check_box.isChecked() != settings.enabled
            or self.__ui.serve_web_check_box.isChecked() != settings.serve_web
            or self.__ui.port_spin_box.value() != settings.port
            or self.__ui.listen_on_editor.settings_value() != settings.listen_on
            or self.__ui.qr_expiration_slider.value() != settings.qr_expiration_minutes
            or self.__ui.reauthenticate_slider.value() != settings.reauthenticate_days
        )

    def can_save(self) -> bool:
        """Whether the staged *Listen on* choice can be used."""
        return not self.__ui.listen_on_editor.problem

    def save_changes(self) -> None:
        """Push the staged choices into the shared settings object and persist them; a *Listen on* choice that cannot
        be used is left as saved."""
        settings = shared_node_settings()
        # read before anything is set: each change may have the dialog rewrite the controls
        enabled = self.__ui.node_enabled_check_box.isChecked()
        serve_web = self.__ui.serve_web_check_box.isChecked()
        port = self.__ui.port_spin_box.value()
        listen_on = ListenChoice.parse(self.__ui.listen_on_editor.settings_value()).text if self.can_save() else None
        qr_expiration_minutes = self.__ui.qr_expiration_slider.value()
        reauthenticate_days = self.__ui.reauthenticate_slider.value()
        settings.qr_expiration_minutes = qr_expiration_minutes
        settings.reauthenticate_days = reauthenticate_days
        settings.port = port
        if listen_on is not None:
            settings.listen_on = listen_on
        settings.serve_web = serve_web
        settings.enabled = enabled
        settings.save(persistent_settings())

    def drop_changes(self) -> None:
        """Discard the staged edits, reverting the controls to the shared settings' current values."""
        self.__show(shared_node_settings())

    def seed_defaults(self) -> None:
        """Stage the factory values: what an unloaded `NodeSettings` holds (#342)."""
        self.__show(NodeSettings())

    def __show(self, settings: NodeSettings) -> None:
        """Put ``settings``' values in the controls.

        :param settings: the values to show.
        """
        self.__ui.node_enabled_check_box.setChecked(settings.enabled)
        self.__ui.serve_web_check_box.setChecked(settings.serve_web)
        self.__ui.port_spin_box.setValue(settings.port)
        self.__ui.listen_on_editor.set_settings_value(settings.listen_on)
        self.__ui.qr_expiration_slider.setValue(settings.qr_expiration_minutes)
        self.__ui.reauthenticate_slider.setValue(settings.reauthenticate_days)
        self.__show_slider_values()
        self.__sync_web_controls()

    def __show_slider_values(self) -> None:
        """Say in words what the two sliders stand at."""
        minutes = self.__ui.qr_expiration_slider.value()
        days = self.__ui.reauthenticate_slider.value()
        self.__ui.qr_expiration_value_label.setText(f"{minutes} min" if minutes else "Never")
        self.__ui.reauthenticate_value_label.setText("1 day" if days == 1 else f"{days} days")

    def __sync_web_controls(self) -> None:
        """Gray out what a node that is off, or serving no web pages, does not use."""
        node_on = self.__ui.node_enabled_check_box.isChecked()
        web_on = node_on and self.__ui.serve_web_check_box.isChecked()
        self.__ui.serve_web_check_box.setEnabled(node_on)
        self.__ui.web_widget.setEnabled(web_on)

    def __show_status(self) -> None:
        """Say where the node is."""
        assert self.__host is not None  # nosec B101  # connected only when there is a host
        refusal = None if self.__access is None else self.__access.refusal
        link_color = self.__ui.node_status_label.palette().color(QPalette.ColorRole.Link).name()
        self.__ui.node_status_label.setText(
            status_html(self.__host.state, self.__host.pid, self.__host.web_state, refusal, link_color)
        )
