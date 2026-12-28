"""The certificate row of the local node's block: what it is, and inspecting, recreating and deleting it (#515).

``cryptography`` is imported only once the row is shown, so the agent's start pays nothing for it.
"""

# the imports of what reads and writes a certificate wait for the row to be used
# pylint: disable=import-outside-toplevel

import logging
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Final, override

from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import QDialog, QMessageBox, QWidget

from ...node_host import NodeHost, NodeState
from .node_certificate_row_ui import Ui_NodeCertificateRow

if TYPE_CHECKING:
    from rehuco_node.certificate import CertificateInfo

LOG: Final = logging.getLogger(__name__)

NO_CERTIFICATE_TEXT: Final = "Certificate: none yet; the node makes one when it next starts."

DATE_FORMAT: Final = "%Y-%m-%d"
MOMENT_FORMAT: Final = "%Y-%m-%d %H:%M"


def time_left(expires: datetime, now: datetime) -> str:
    """How long until ``expires``, roughly, as a person would say it.

    :param expires: the moment.
    :param now: the moment to measure from.
    :returns: ``expired``, ``today``, ``in 12 days``, ``in 3 months`` or ``in 2 years``.
    """
    if expires <= now:
        return "expired"
    days = (expires - now).days
    if days >= 548:
        return f"in {round(days / 365)} years"
    if days >= 60:
        return f"in {round(days * 12 / 365)} months"
    if days == 0:
        return "today"
    return "in 1 day" if days == 1 else f"in {days} days"


class NodeCertificateRow(QWidget):
    """When the node's certificate was made and when it ends, with *Inspect…*, *Recreate…* and *Delete*. They act at
    once: nothing of theirs is staged.

    Hidden until :meth:`bind` gives it a certificate file to show.

    :param parent: optional Qt parent.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.__ui: Final = Ui_NodeCertificateRow()
        self.__ui.setupUi(self)
        self.__path: Path | None = None
        self.__host: NodeHost | None = None
        self.__addresses: Callable[[], Sequence[str]] = tuple
        self.__ui.inspect_button.clicked.connect(self.__on_inspect_clicked)
        self.__ui.recreate_button.clicked.connect(self.__on_recreate_clicked)
        self.__ui.delete_button.clicked.connect(self.__on_delete_clicked)
        self.hide()

    def bind(self, path: Path, host: NodeHost, addresses: Callable[[], Sequence[str]]) -> None:
        """Show the certificate in ``path``.

        :param path: the node's certificate file.
        :param host: the node's host: a certificate is deleted only while its node is not running.
        :param addresses: the addresses a new certificate is to name, beside localhost's.
        """
        self.__path = path
        self.__host = host
        self.__addresses = addresses
        host.state_changed.connect(self.__refresh_if_shown)
        # a node that has said what it serves has made its certificate by then
        host.status_changed.connect(self.__refresh_if_shown)
        self.show()

    def refresh(self) -> None:
        """Read the certificate and say what it is."""
        info = self.__read()
        running = self.__host is not None and self.__host.state in (NodeState.RUNNING, NodeState.STARTING)
        self.__ui.inspect_button.setEnabled(info is not None)
        self.__ui.delete_button.setEnabled(info is not None and not running)
        if info is None:
            self.__ui.summary_label.setText(NO_CERTIFICATE_TEXT)
            return
        created, expires = self.__describe(info)
        self.__ui.summary_label.setText(f"Certificate: created {created}\nexpires {expires}")

    @override
    def showEvent(self, event: QShowEvent) -> None:
        """Read the certificate again.

        :param event: the event.
        """
        self.refresh()
        super().showEvent(event)

    def __refresh_if_shown(self) -> None:
        """Read the certificate again, if anyone is looking."""
        if self.isVisible():
            self.refresh()

    def __read(self) -> CertificateInfo | None:
        """What the certificate says, or ``None``."""
        if self.__path is None:
            return None
        from rehuco_node.certificate import read_certificate

        return read_certificate(self.__path)

    @staticmethod
    def __describe(info: CertificateInfo) -> tuple[str, str]:
        """When it was made, and when it ends with the time left, in this machine's time.

        :param info: what the certificate says.
        """
        expires = info.expires.astimezone().strftime(DATE_FORMAT)
        left = time_left(info.expires, datetime.now(UTC))
        return info.created.astimezone().strftime(MOMENT_FORMAT), f"{expires} ({left})"

    def __on_inspect_clicked(self) -> None:
        """Show all the certificate says."""
        info = self.__read()
        if info is None or self.__path is None:
            self.refresh()
            return
        from ...dialogs.node_certificate_dialog import NodeCertificateDialog

        NodeCertificateDialog(info, self.__path, *self.__describe(info), self).exec()

    def __on_recreate_clicked(self) -> None:
        """Ask how long, then make a new certificate; a running node takes it up at its next heartbeat."""
        if self.__path is None:
            return
        from rehuco_node.certificate import create_certificate

        from ...dialogs.recreate_certificate_dialog import RecreateCertificateDialog

        dialog = RecreateCertificateDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            create_certificate(self.__path, self.__addresses(), dialog.lifetime_days)
        except OSError as error:
            LOG.exception("could not write the certificate")
            QMessageBox.warning(self, "Recreate the Certificate", f"Could not write the certificate: {error}")
        self.refresh()

    def __on_delete_clicked(self) -> None:
        """Ask, then remove the certificate and its key."""
        if self.__path is None:
            return
        answer = QMessageBox.question(
            self,
            "Delete the Certificate",
            "Delete the certificate and its key? The node makes a new one when it next starts, and every device that "
            "has opened the pages will warn about it and has to accept it again.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.__path.unlink(missing_ok=True)
        except OSError as error:
            LOG.exception("could not delete the certificate")
            QMessageBox.warning(self, "Delete the Certificate", f"Could not delete the certificate: {error}")
        self.refresh()
