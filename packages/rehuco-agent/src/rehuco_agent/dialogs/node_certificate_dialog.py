"""What the node's certificate says, shown (#515)."""

from pathlib import Path
from typing import Final

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QDialog, QWidget
from rehuco_node.certificate import CertificateInfo

from .node_certificate_dialog_ui import Ui_NodeCertificateDialog


class NodeCertificateDialog(QDialog):
    """Whom the certificate is issued to, how long it lasts, what it is good for, its fingerprint and its file.

    :param info: what the certificate says.
    :param path: its file.
    :param created: when it was made, as shown.
    :param expires: when it expires and the time left, as shown.
    :param parent: optional Qt parent.
    """

    def __init__(
        self, info: CertificateInfo, path: Path, created: str, expires: str, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.__ui: Final = Ui_NodeCertificateDialog()
        self.__ui.setupUi(self)
        self.__ui.subject_label.setText(info.subject)
        self.__ui.created_label.setText(created)
        self.__ui.expires_label.setText(expires)
        self.__ui.names_label.setText(", ".join((*info.names, *info.addresses)))
        pairs = info.fingerprint.split(":")
        half = (len(pairs) + 1) // 2
        self.__ui.fingerprint_label.setText(f"{' '.join(pairs[:half])}\n{' '.join(pairs[half:])}".strip())
        self.__ui.file_edit.setText(str(path))
        self.__ui.file_edit.setCursorPosition(0)
        self.__ui.copy_button.clicked.connect(lambda: QGuiApplication.clipboard().setText(info.fingerprint))
