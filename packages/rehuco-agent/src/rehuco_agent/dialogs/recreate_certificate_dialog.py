"""The question *Recreate* asks: how long the new certificate is to last (#515)."""

from typing import Final

from PySide6.QtWidgets import QDialog, QWidget
from rehuco_node.certificate import DEFAULT_LIFETIME_DAYS, LIFETIME_DAYS

from .recreate_certificate_dialog_ui import Ui_RecreateCertificateDialog

LIFETIME_TEXTS: Final = {90: "90 days", 365: "1 year", 730: "2 years", 825: "825 days (the most Apple accepts)"}


class RecreateCertificateDialog(QDialog):
    """Warns that devices will warn again, and offers the lifetimes.

    :param parent: optional Qt parent.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.__ui: Final = Ui_RecreateCertificateDialog()
        self.__ui.setupUi(self)
        for days in LIFETIME_DAYS:
            self.__ui.lifetime_combo_box.addItem(LIFETIME_TEXTS[days], days)
        self.__ui.lifetime_combo_box.setCurrentIndex(LIFETIME_DAYS.index(DEFAULT_LIFETIME_DAYS))

    @property
    def lifetime_days(self) -> int:
        """The lifetime picked."""
        return int(self.__ui.lifetime_combo_box.currentData())
