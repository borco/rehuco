"""The main toolbar's local node and web server toggles ([[nodes#node-actions]])."""

from typing import Final

from borco_pyside.theming import ActionIconThemeHandler
from PySide6.QtCore import QObject
from PySide6.QtGui import QAction

from .settings.node_settings import NodeSettings
from .settings.persistent_settings import persistent_settings

NODE_ICON_RESOURCE: Final = ":/icons/node.svg"
WEB_ICON_RESOURCE: Final = ":/icons/node_web.svg"


class NodeToggle(QObject):
    """Turns the local node, and its web server, on and off with no trip to the settings (#795).

    The actions are `NodeSettings.enabled` and `NodeSettings.serve_web` in another place: each follows its setting,
    and triggering it sets and saves it, which `NodeHost` follows. A node that is off serves nothing, so the web
    server's action is disabled then, keeping its setting.

    :param node_action: the toolbar's checkable action for the node.
    :param web_action: the toolbar's checkable action for the web server.
    :param settings: the shared node settings.
    :param parent: the owner.
    """

    def __init__(
        self, node_action: QAction, web_action: QAction, settings: NodeSettings, parent: QObject | None = None
    ) -> None:
        super().__init__(parent)
        self.__settings: Final = settings
        ActionIconThemeHandler(node_action, NODE_ICON_RESOURCE)
        ActionIconThemeHandler(web_action, WEB_ICON_RESOURCE)
        node_action.setChecked(settings.enabled)
        web_action.setChecked(settings.serve_web)
        web_action.setEnabled(settings.enabled)
        settings.enabled_changed.connect(node_action.setChecked)  # type: ignore[attr-defined]
        settings.enabled_changed.connect(web_action.setEnabled)  # type: ignore[attr-defined]
        settings.serve_web_changed.connect(web_action.setChecked)  # type: ignore[attr-defined]
        node_action.toggled.connect(self.__on_node_toggled)
        web_action.toggled.connect(self.__on_web_toggled)

    def __on_node_toggled(self, checked: bool) -> None:
        """Set and save the node's setting, when the toggle is not the setting's own change coming back.

        :param checked: the action's new state.
        """
        if checked != self.__settings.enabled:
            self.__settings.enabled = checked
            self.__settings.save(persistent_settings())

    def __on_web_toggled(self, checked: bool) -> None:
        """Set and save the web server's setting, as :meth:`__on_node_toggled` does the node's.

        :param checked: the action's new state.
        """
        if checked != self.__settings.serve_web:
            self.__settings.serve_web = checked
            self.__settings.save(persistent_settings())
