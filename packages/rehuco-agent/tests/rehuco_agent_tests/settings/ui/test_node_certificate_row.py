"""Tests for NodeCertificateRow and its two dialogs: the node's certificate shown, recreated and deleted (#515)."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QDialog, QMessageBox
from pytest import fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.dialogs.node_certificate_dialog import NodeCertificateDialog
from rehuco_agent.dialogs.recreate_certificate_dialog import RecreateCertificateDialog
from rehuco_agent.node_host import NodeState
from rehuco_agent.settings.ui.node_certificate_row import NO_CERTIFICATE_TEXT, NodeCertificateRow, time_left
from rehuco_node import certificate
from rehuco_node.certificate import CertificateInfo

NOW: Final = datetime(2026, 12, 25, 12, tzinfo=UTC)
PATH: Final = Path("/fake/node/certificate.pem")

INFO: Final = CertificateInfo(
    subject="box",
    created=datetime(2026, 1, 1, tzinfo=UTC),
    expires=datetime(2099, 1, 1, tzinfo=UTC),
    names=("localhost", "box"),
    addresses=("127.0.0.1",),
    fingerprint="AB:CD",
)


class FakeHost(QObject):
    """A host whose state a test sets."""

    state_changed = Signal(object)
    status_changed = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.state = NodeState.STOPPED


@fixture
def read(mocker: MockerFixture):
    """The certificate the row finds; a test sets its ``return_value``."""
    return mocker.patch.object(certificate, "read_certificate", return_value=INFO)


@fixture
def host() -> FakeHost:
    """A stopped node."""
    return FakeHost()


@fixture
def row(qtbot: QtBot, host: FakeHost) -> NodeCertificateRow:
    """The row, bound and shown."""
    certificate_row = NodeCertificateRow()
    qtbot.addWidget(certificate_row)
    certificate_row.bind(PATH, host, lambda: ("192.168.1.103",))  # type: ignore[arg-type]
    return certificate_row


def ui_of(certificate_row: NodeCertificateRow):
    """The row's widgets."""
    return certificate_row._NodeCertificateRow__ui  # type: ignore[attr-defined]  # pylint: disable=protected-access


@mark.parametrize(
    ("ahead", "expected"),
    [
        (timedelta(0), "expired"),
        (timedelta(hours=3), "today"),
        (timedelta(days=1), "in 1 day"),
        (timedelta(days=12), "in 12 days"),
        (timedelta(days=90), "in 3 months"),
        (timedelta(days=365), "in 12 months"),
        (timedelta(days=729), "in 2 years"),
    ],
)
def test_the_time_left_is_said_as_a_person_would(ahead: timedelta, expected: str) -> None:
    """``time_left`` words what is left of a certificate.

    **Test steps:**

    * measure to a moment that far ahead
    """
    assert time_left(NOW + ahead, NOW) == expected


def test_showing_the_row_says_when_the_certificate_was_made_and_ends(read, row: NodeCertificateRow) -> None:
    """The row carries both dates and the time left, and offers all three actions while the node is stopped.

    **Test steps:**

    * show the row
    """
    row.show()

    text = ui_of(row).summary_label.text()
    assert "created 2026-01-01" in text
    assert "expires 2099-01-01 (in " in text
    assert ui_of(row).inspect_button.isEnabled()
    assert ui_of(row).delete_button.isEnabled()
    read.assert_called_with(PATH)


def test_without_a_certificate_only_recreate_is_offered(read, row: NodeCertificateRow) -> None:
    """With none yet the row says so.

    **Test steps:**

    * find no certificate and refresh
    """
    read.return_value = None

    row.refresh()

    assert ui_of(row).summary_label.text() == NO_CERTIFICATE_TEXT
    assert not ui_of(row).inspect_button.isEnabled()
    assert not ui_of(row).delete_button.isEnabled()
    assert ui_of(row).recreate_button.isEnabled()


def test_a_running_node_keeps_its_certificate(read, row: NodeCertificateRow, host: FakeHost) -> None:
    """*Delete* is disabled while the node runs, following the host while shown.

    **Test steps:**

    * show the row, then start the node
    """
    row.show()

    host.state = NodeState.RUNNING
    host.state_changed.emit(host.state)

    assert not ui_of(row).delete_button.isEnabled()
    assert read.call_count >= 2


@mark.parametrize("accepted", [True, False])
def test_recreating_asks_how_long(mocker: MockerFixture, read, row: NodeCertificateRow, accepted: bool) -> None:
    """*Recreate* writes a new certificate with the chosen lifetime and the saved choice's addresses, or nothing when
    canceled.

    **Test steps:**

    * answer the dialog, then press the button
    """
    code = QDialog.DialogCode.Accepted if accepted else QDialog.DialogCode.Rejected
    mocker.patch.object(RecreateCertificateDialog, "exec", return_value=code)
    create = mocker.patch.object(certificate, "create_certificate")

    ui_of(row).recreate_button.click()

    if accepted:
        create.assert_called_once_with(PATH, ("192.168.1.103",), 730)
        read.assert_called()
    else:
        create.assert_not_called()


def test_a_certificate_that_cannot_be_written_is_said(mocker: MockerFixture, read, row: NodeCertificateRow) -> None:
    """A write failure shows a warning.

    **Test steps:**

    * make the write fail and recreate
    """
    mocker.patch.object(RecreateCertificateDialog, "exec", return_value=QDialog.DialogCode.Accepted)
    mocker.patch.object(certificate, "create_certificate", side_effect=OSError("denied"))
    warning = mocker.patch.object(QMessageBox, "warning")

    ui_of(row).recreate_button.click()

    assert "denied" in warning.call_args[0][2]
    read.assert_called()


@mark.parametrize("answer", [QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No])
def test_deleting_asks_first(
    mocker: MockerFixture, read, row: NodeCertificateRow, answer: QMessageBox.StandardButton
) -> None:
    """*Delete* removes the file only on Yes, after saying that devices will warn again.

    **Test steps:**

    * answer the question and press the button
    """
    question = mocker.patch.object(QMessageBox, "question", return_value=answer)
    unlink = mocker.patch.object(Path, "unlink")

    ui_of(row).delete_button.setEnabled(True)
    ui_of(row).delete_button.click()

    assert "warn" in question.call_args[0][2]
    assert unlink.called == (answer == QMessageBox.StandardButton.Yes)
    assert read is not None


def test_a_certificate_that_cannot_be_deleted_is_said(mocker: MockerFixture, read, row: NodeCertificateRow) -> None:
    """A delete failure shows a warning.

    **Test steps:**

    * make the delete fail and delete
    """
    mocker.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes)
    mocker.patch.object(Path, "unlink", side_effect=OSError("in use"))
    warning = mocker.patch.object(QMessageBox, "warning")

    ui_of(row).delete_button.setEnabled(True)
    ui_of(row).delete_button.click()

    assert "in use" in warning.call_args[0][2]
    assert read is not None


def test_inspecting_shows_the_certificate(mocker: MockerFixture, read, row: NodeCertificateRow) -> None:
    """*Inspect* opens the dialog; with the certificate gone since, the row just says so.

    **Test steps:**

    * press with a certificate, then with none
    """
    shown = mocker.patch.object(NodeCertificateDialog, "exec")

    row.refresh()
    ui_of(row).inspect_button.click()
    read.return_value = None
    ui_of(row).inspect_button.click()

    shown.assert_called_once()
    assert ui_of(row).summary_label.text() == NO_CERTIFICATE_TEXT


def test_the_inspect_dialog_shows_every_fact_and_copies_the_fingerprint(qtbot: QtBot) -> None:
    """The dialog lists what the certificate says; *Copy* puts the fingerprint on the clipboard.

    **Test steps:**

    * build the dialog and press Copy
    """
    dialog = NodeCertificateDialog(INFO, PATH, "then", "later")
    qtbot.addWidget(dialog)
    ui = dialog._NodeCertificateDialog__ui  # type: ignore[attr-defined]  # pylint: disable=protected-access

    ui.copy_button.click()

    assert ui.subject_label.text() == "box"
    assert ui.names_label.text() == "localhost, box, 127.0.0.1"
    assert ui.expires_label.text() == "later"
    assert ui.fingerprint_label.text() == "AB\nCD"
    assert ui.file_edit.text() == str(PATH)
    assert QGuiApplication.clipboard().text() == "AB:CD"


def test_two_years_is_the_offered_lifetime(qtbot: QtBot) -> None:
    """The recreate dialog opens on two years.

    **Test steps:**

    * build it and read the pick
    """
    dialog = RecreateCertificateDialog()
    qtbot.addWidget(dialog)

    assert dialog.lifetime_days == 730


def test_a_row_given_no_file_does_nothing(qtbot: QtBot, mocker: MockerFixture) -> None:
    """Before it is bound there is no certificate to show or change.

    **Test steps:**

    * refresh an unbound row and press its buttons
    """
    recreate = mocker.patch.object(RecreateCertificateDialog, "exec")
    inspect = mocker.patch.object(NodeCertificateDialog, "exec")
    question = mocker.patch.object(QMessageBox, "question")
    unbound = NodeCertificateRow()
    qtbot.addWidget(unbound)

    unbound.refresh()
    ui = ui_of(unbound)
    for entry in (ui.inspect_button, ui.recreate_button, ui.delete_button):
        entry.setEnabled(True)
        entry.click()

    assert ui.summary_label.text() == NO_CERTIFICATE_TEXT
    recreate.assert_not_called()
    inspect.assert_not_called()
    question.assert_not_called()
