"""The Content Images dock's content: its toolbar, the grid and the status line under it (#221)."""

from typing import Final

from borco_pyside.theming import ActionIconThemeHandler
from borco_pyside.widgets.elided_label import ElidedLabel
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction, QPalette
from PySide6.QtWidgets import QToolBar, QVBoxLayout, QWidget

from ...commands import REFRESH_CONTENT_IMAGES, shared_command_registry
from ..files_view import REFRESH_ICON_RESOURCE
from .content_images_view import BANNER_INSET, ContentImagesView

STATUS_LABEL_NAME: Final = "content_images_status"
"""The status line's object name."""


class ContentImagesPanel(QWidget):
    """The dock's content: a toolbar over the grid over a one-line status bar that names the selected
    image, or the hovered one while nothing is selected (#221).

    :param view: the grid.
    :param parent: optional Qt parent.
    """

    refresh_requested: Signal = Signal()
    """Fires when the toolbar's Refresh action (``F5``) is triggered.

    **Always enabled** (#359): a pack changed from outside the app -- zips added, a folder repacked --
    has no other way to reach a dock that already opened it, since neither switching tabs back to it nor
    a document's first save fires anything this dock listens to. The document owns the actual re-read,
    so this only reports the ask, the same owner-routed shape as :attr:`~ContentImagesView.image_activated`.
    """

    def __init__(self, view: ContentImagesView, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.__view: Final = view
        self.__refresh_action: Final = QAction("&Refresh", self)
        ActionIconThemeHandler(self.__refresh_action, REFRESH_ICON_RESOURCE)
        # scoped to this widget's own subtree: every open reference pack has a grid of its own
        # (`REFRESH_CONTENT_IMAGES`)
        shared_command_registry().bind(
            self.__refresh_action, REFRESH_CONTENT_IMAGES.id, tooltip="Read this resource's content images again."
        )
        self.addAction(self.__refresh_action)
        self.__refresh_action.triggered.connect(self.refresh_requested)
        toolbar = QToolBar(self)
        toolbar.addAction(self.__refresh_action)
        # the grid's own: its Ctrl+C is armed only while the grid has focus, never from a sibling of it
        toolbar.addAction(view.copy_action)
        if view.scan_action is not None:
            toolbar.addAction(view.scan_action)
        # elided to the dock's width -- a member path inside a deep archive can be far longer than
        # the dock is wide; the inset is the strip's, not the label's, so it elides to its real width
        self.__status: Final = ElidedLabel(self)
        self.__status.setObjectName(STATUS_LABEL_NAME)
        self.__status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        strip = QWidget(self)
        strip.setBackgroundRole(QPalette.ColorRole.Window)
        strip.setAutoFillBackground(True)
        strip_layout = QVBoxLayout(strip)
        strip_layout.setContentsMargins(BANNER_INSET, 2, BANNER_INSET, 2)
        strip_layout.addWidget(self.__status)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(toolbar)
        layout.addWidget(view, 1)
        layout.addWidget(strip)
        view.status_changed.connect(self.__status.set_text)

    @property
    def view(self) -> ContentImagesView:
        """The grid."""
        return self.__view

    @property
    def refresh_action(self) -> QAction:
        """Reads this resource's content images again; always enabled, also bound to ``F5``."""
        return self.__refresh_action

    @property
    def status(self) -> ElidedLabel:
        """The status line."""
        return self.__status
