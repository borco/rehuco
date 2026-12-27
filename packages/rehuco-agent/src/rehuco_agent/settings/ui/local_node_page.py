"""The Local Node settings page: the tray block (#205) and the local node block (#506), the two things about rehuco
running on after its window is out of sight."""

from typing import Final

from PySide6.QtCore import Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QWidget

from ...node_host import NodeHost
from ...node_network_access import NodeNetworkAccess
from ..node_settings import shared_node_settings
from .local_node_page_ui import Ui_LocalNodePage
from .node_block import NodeBlock
from .tray_block import TrayBlock


class LocalNodePage(QWidget):
    """The tray block, which decides what the window's close button does, and the local node block, on every platform.

    The firewall and certificate rows act at once, so nothing of theirs is ever staged. **The node and its web server
    can also be turned on and off behind the page's back**, from the main toolbar (#795): the page says so
    (:attr:`saved_changed`) and the dialog rebases it.

    :param node_host: the main window's node host, for the node block's status line; ``None`` leaves it static.
    :param network_access: the main window's firewall side, for the node block; ``None`` leaves its row out.
    :param connect_action: the main window's *Connect a Device…*, for the node block; ``None`` leaves its button out.
    :param parent: optional Qt parent.
    """

    saved_changed = Signal()
    """Emitted whenever the saved *Run the local node* or *Serve web pages* changes -- by this page's Apply or the
    toolbar."""

    def __init__(
        self,
        node_host: NodeHost | None = None,
        network_access: NodeNetworkAccess | None = None,
        connect_action: QAction | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.__ui: Final = Ui_LocalNodePage()
        self.__ui.setupUi(self)
        self.__tray: Final = TrayBlock(self.__ui.enabled_check_box, self.__ui.unavailable_label)
        self.__node: Final = NodeBlock(self.__ui, node_host, network_access, connect_action)
        node_settings = shared_node_settings()
        node_settings.enabled_changed.connect(lambda _value: self.saved_changed.emit())  # type: ignore[attr-defined]
        node_settings.serve_web_changed.connect(lambda _value: self.saved_changed.emit())  # type: ignore[attr-defined]

    def is_dirty(self) -> bool:
        """Whether a staged control differs from what's saved."""
        return self.__tray.is_dirty() or self.__node.is_dirty()

    def can_save(self) -> bool:
        """Whether the node block's staged choice can be used."""
        return self.__node.can_save()

    def save_changes(self) -> None:
        """Persist the staged tray and node choices."""
        self.__tray.save_changes()
        self.__node.save_changes()

    def drop_changes(self) -> None:
        """Discard the staged tray and node edits."""
        self.__tray.drop_changes()
        self.__node.drop_changes()

    def seed_defaults(self) -> None:
        """Stage both blocks' factory values (#342)."""
        self.__tray.seed_defaults()
        self.__node.seed_defaults()
