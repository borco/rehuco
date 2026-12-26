"""The System Integration settings page: the platform's frames."""

from collections.abc import Sequence
from typing import Final

from PySide6.QtWidgets import QFrame, QWidget

from .system_integration_page_ui import Ui_SystemIntegrationPage


class SystemIntegrationPage(QWidget):
    """The one System Integration page, on every platform that has something to register (#508).

    It declares no block of its own and takes the platform's blocks as frames: `RegistrationFrameWindows` and
    `CrashDumpsFrameWindows` on Windows, `RegistrationFrameLinux` on Linux. macOS has none, since the ``.rehu``
    association comes from the app bundle itself ([[packaging-deployment#app-identity]]), and so has no such page.
    A platform block is one more frame, not a section squeezed into another.

    The frames must be in the page by the time the settings dialog registers it, because
    `SettingsFrameFilter` takes its blocks from the page's direct ``QFrame`` children then; inserting them here
    makes them the page's own children, so the filter and the per-frame header treat them like any page's blocks.

    Their controls act immediately when clicked, so nothing is ever staged here.

    :param platform_frames: the platform's blocks, in this order.
    :param parent: optional Qt parent.
    """

    def __init__(self, platform_frames: Sequence[QFrame] = (), parent: QWidget | None = None) -> None:
        super().__init__(parent)
        # children first: `SettingsFrameFilter.blocks()` lists the page's frames in child order
        for frame in platform_frames:
            frame.setParent(self)
        self.__ui: Final = Ui_SystemIntegrationPage()
        self.__ui.setupUi(self)
        for index, frame in enumerate(platform_frames):
            self.__ui.main_layout.insertWidget(index, frame)

    def is_dirty(self) -> bool:
        """Never: nothing here is staged."""
        return False

    def save_changes(self) -> None:
        """Nothing to save."""

    def drop_changes(self) -> None:
        """Nothing to drop."""

    def seed_defaults(self) -> None:
        """Nothing to seed."""
