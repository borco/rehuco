"""Tests for Connect a Device: the action, the popup's life and the password behind it (#796).

The requests are a stand-in's: what they send is ``test_node_login_links``' subject. The popup's timer is not waited
for: a test emits its tick.
"""

import threading
from collections.abc import Callable
from typing import Final
from unittest.mock import Mock

from borco_pyside.widgets import MessageBannerSeverity
from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QDialogButtonBox, QLabel, QWidget
from pytest import LogCaptureFixture, fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent import connect_device
from rehuco_agent.connect_device import ConnectDevice
from rehuco_agent.dialogs.connect_device_dialog import ConnectDeviceDialog
from rehuco_agent.node_host import NodeState, certificate_path
from rehuco_agent.node_login_links import LoginLinkError, LoginPassword, NodeLoginLinks
from rehuco_agent.qr_code_widget import QrCodeWidget
from rehuco_agent.settings.identity_settings import shared_identity_settings
from rehuco_agent.settings.node_settings import NodeSettings
from rehuco_node.local_node import ListenedAddress, WebState
from rehuco_node.logins import PasswordState

LOCAL: Final = ListenedAddress("localhost", "127.0.0.1")
LAN: Final = ListenedAddress("Ethernet", "192.168.1.103")
WIFI: Final = ListenedAddress("Wi-Fi", "10.0.0.12")


# region stand-ins


class FakeHost(QObject):
    """A node's host whose state a test sets."""

    state_changed = Signal(object)
    status_changed = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.state = NodeState.RUNNING
        self.token = "secret"
        self.web_state: WebState | None = WebState(8348, (LOCAL, LAN))

    def listen(self, *addresses: ListenedAddress) -> None:
        """Say the node listens on these.

        :param addresses: them.
        """
        self.web_state = WebState(8348, addresses)
        self.status_changed.emit(self.web_state)

    def stop(self) -> None:
        """Say the node stopped, as the real host does: the web state first."""
        self.state = NodeState.STOPPED
        self.web_state = None
        self.status_changed.emit(None)
        self.state_changed.emit(self.state)


class Rig:
    """The action, what it acts on and the stand-ins around it.

    :param qtbot: pytest-qt fixture.
    :param links: the requests' stand-in.
    """

    def __init__(self, qtbot: QtBot, links: Mock) -> None:
        self.links: Final = links
        self.qtbot: Final = qtbot
        self.window: Final = QWidget()
        qtbot.addWidget(self.window)
        self.action: Final = QAction(self.window)
        self.host: Final = FakeHost()
        self.settings: Final = NodeSettings()
        self.connect: Final = ConnectDevice(
            self.action,
            self.host,  # type: ignore[arg-type]
            self.settings,
            self.window,
            self.window,
        )

    def open(self) -> ConnectDeviceDialog:
        """Trigger the action and wait for the popup.

        :returns: it.
        """
        self.action.trigger()
        self.qtbot.waitUntil(lambda: self.connect.dialog is not None)
        dialog = self.connect.dialog
        assert dialog is not None and dialog.isVisible()
        return dialog

    def tick(self) -> None:
        """Let a second of the popup's go by."""
        timer = self.connect.findChild(QTimer)
        assert timer is not None
        timer.timeout.emit()

    def tick_until(self, done: Callable[[], bool]) -> None:
        """Let seconds of the popup's go by until something holds.

        :param done: what is to hold.
        """

        def ticked() -> bool:
            self.tick()
            return done()

        self.qtbot.waitUntil(ticked)


@fixture
def links(mocker: MockerFixture) -> Mock:
    """The requests' stand-in: a password is issued and stays pending."""
    stand_in = Mock(spec=NodeLoginLinks)
    stand_in.issue.return_value = LoginPassword(7, "K7QF-3M9T")
    stand_in.state.return_value = PasswordState.PENDING
    stand_in.withdraw.return_value = PasswordState.WITHDRAWN
    stand_in.made = mocker.patch.object(connect_device, "NodeLoginLinks", return_value=stand_in)
    return stand_in


@fixture
def rig(qtbot: QtBot, links: Mock) -> Rig:
    """The action over a node reached at one network address."""
    return Rig(qtbot, links)


@fixture
def clock(mocker: MockerFixture) -> Mock:
    """The monotonic clock, standing at 1000 until a test moves it."""
    return mocker.patch("rehuco_agent.connect_device.time.monotonic", return_value=1000.0)


# endregion
# region the action


def test_the_action_is_enabled_only_while_the_node_is_reached_from_the_network(rig: Rig) -> None:
    """A node that is stopped, silent, serving nothing or on localhost alone has nowhere to send a device.

    **Test steps:**

    * verify the action over a node on the network, with its icon
    * move the node through each state that has no network address, and back
    """
    assert rig.action.isEnabled()
    assert not rig.action.icon().isNull()

    rig.host.listen(LOCAL)
    assert not rig.action.isEnabled()
    rig.host.listen(LOCAL, LAN)
    assert rig.action.isEnabled()

    rig.host.stop()
    assert not rig.action.isEnabled()

    rig.host.state = NodeState.RUNNING
    rig.host.state_changed.emit(rig.host.state)
    assert not rig.action.isEnabled()
    rig.host.web_state = WebState()
    rig.host.status_changed.emit(rig.host.web_state)
    assert not rig.action.isEnabled()


@mark.parametrize(("minutes", "seconds"), [(0, 0), (2, 120), (10, 600)])
def test_the_password_is_asked_for_the_current_user_and_the_saved_time(
    rig: Rig, links: Mock, mocker: MockerFixture, minutes: int, seconds: int
) -> None:
    """The request carries the username and the *QR expiration* in seconds, over the running node's port and token.

    **Test steps:**

    * set the user and the parameter's expiration, and open the popup
    * verify the request and what it was made with
    """
    mocker.patch.object(type(shared_identity_settings()), "current_username", "ana")
    rig.settings.qr_expiration_minutes = minutes

    rig.open()

    links.issue.assert_called_once_with("ana", seconds)
    links.made.assert_called_once_with(8348, "secret", certificate_path())


def test_one_press_asks_once(rig: Rig, links: Mock) -> None:
    """The action is off while the password is asked for, and a trigger behind an open popup does nothing.

    **Test steps:**

    * hold the request, trigger twice, and verify the action is off
    * let it through, trigger again with the popup open
    * verify one request
    """
    release = threading.Event()

    def issue(*_: object) -> LoginPassword:
        release.wait(5)
        return LoginPassword(7, "K7QF-3M9T")

    links.issue.side_effect = issue
    rig.action.trigger()
    rig.action.trigger()
    assert not rig.action.isEnabled()

    release.set()
    rig.qtbot.waitUntil(lambda: rig.connect.dialog is not None)
    assert rig.action.isEnabled()
    rig.action.trigger()

    links.issue.assert_called_once()


@mark.parametrize(
    ("error", "words"),
    [(LoginLinkError("the local node did not answer"), "did not answer"), (RuntimeError("a bug"), "the Log has")],
)
def test_a_password_that_cannot_be_had_is_an_error_until_dismissed_or_tried_again(
    rig: Rig, links: Mock, error: Exception, words: str
) -> None:
    """The failure is one error notice and no popup, and the action comes back.

    **Test steps:**

    * make the request fail, trigger, and verify the notice and the action
    * dismiss it; fail again, then let it work, and verify the notice is gone
    """
    links.issue.side_effect = error
    with rig.qtbot.waitSignal(rig.connect.changed):
        rig.action.trigger()

    (notice,) = rig.connect.notices
    assert notice.severity == MessageBannerSeverity.ERROR
    assert notice.text.startswith("Connect a Device: ") and words in notice.text
    assert rig.connect.dialog is None
    assert rig.action.isEnabled()
    assert notice.dismiss is not None
    notice.dismiss()
    assert not rig.connect.notices

    with rig.qtbot.waitSignal(rig.connect.changed):
        rig.action.trigger()
    links.issue.side_effect = None
    rig.open()
    assert not rig.connect.notices


# endregion
# region the popup


def test_the_popup_counts_down_and_closes_at_the_end(rig: Rig, links: Mock, clock: Mock) -> None:
    """The time left follows the clock; at its end the popup closes, with nothing left to withdraw.

    **Test steps:**

    * open the popup for two minutes, and verify the time
    * move the clock 18 s and tick, then to the end and tick
    * verify the time, then no popup and no withdrawal
    """
    dialog = rig.open()
    label = dialog.findChild(QLabel, "expiry_label")
    assert label is not None and label.text() == "Expires in 2:00"

    clock.return_value += 18
    rig.tick()
    assert label.text() == "Expires in 1:42"

    clock.return_value += 102
    rig.tick()
    assert rig.connect.dialog is None
    assert not dialog.isVisible()
    links.withdraw.assert_not_called()


def test_a_password_with_no_end_stays(rig: Rig, clock: Mock) -> None:
    """At 0 minutes the popup says so and outlasts any wait.

    **Test steps:**

    * open the popup with no end, move the clock a day and tick
    """
    rig.settings.qr_expiration_minutes = 0
    dialog = rig.open()

    clock.return_value += 86400
    rig.tick()

    label = dialog.findChild(QLabel, "expiry_label")
    assert label is not None and label.text() == "Does not expire"
    assert rig.connect.dialog is dialog


@mark.parametrize("state", [PasswordState.USED, PasswordState.EXPIRED, PasswordState.WITHDRAWN])
def test_the_popup_closes_once_the_password_is_of_no_more_use(rig: Rig, links: Mock, state: PasswordState) -> None:
    """A device that logged in, or a password ended behind the popup's back, closes it.

    **Test steps:**

    * open the popup, tick while pending, and verify it stays
    * answer the parameter, tick, and wait for it to close
    * verify nothing was withdrawn
    """
    dialog = rig.open()
    rig.tick()
    rig.qtbot.waitUntil(lambda: links.state.call_count == 1)
    rig.qtbot.wait(10)
    assert dialog.isVisible()

    links.state.return_value = state
    rig.tick_until(lambda: rig.connect.dialog is None)

    links.state.assert_called_with(7)
    links.withdraw.assert_not_called()


def press_cancel(rig: Rig, dialog: ConnectDeviceDialog) -> None:
    """Click *Cancel*.

    :param rig: the rig.
    :param dialog: the popup.
    """
    box = dialog.findChild(QDialogButtonBox)
    assert box is not None
    rig.qtbot.mouseClick(box.button(QDialogButtonBox.StandardButton.Cancel), Qt.MouseButton.LeftButton)


@mark.parametrize(
    "close",
    [
        press_cancel,
        lambda rig, dialog: rig.qtbot.keyClick(dialog, Qt.Key.Key_Escape),
        lambda _rig, dialog: dialog.close(),
    ],
    ids=["cancel", "escape", "window"],
)
def test_closing_the_popup_withdraws_the_password(
    rig: Rig, links: Mock, close: Callable[[Rig, ConnectDeviceDialog], None]
) -> None:
    """*Cancel*, Esc and the window's own close all end the password, once.

    **Test steps:**

    * open the popup and close it the parameter's way
    * verify the withdrawal, no notice, and that the action opens another
    """
    dialog = rig.open()

    close(rig, dialog)

    assert rig.connect.dialog is None
    rig.qtbot.waitUntil(lambda: links.withdraw.call_count == 1)
    rig.qtbot.wait(10)
    links.withdraw.assert_called_once_with(7)
    assert not rig.connect.notices
    rig.open()


def test_a_password_that_could_not_be_withdrawn_is_said(rig: Rig, links: Mock) -> None:
    """The user closed the popup believing its code dead, so a failure is an error; not once the node has stopped,
    which ends its codes.

    **Test steps:**

    * make the withdrawal fail, cancel, and verify the notice
    * open again, hold the withdrawal, stop the node meanwhile, and verify no notice
    """
    links.withdraw.side_effect = LoginLinkError("the local node did not answer")
    with rig.qtbot.waitSignal(rig.connect.changed):
        press_cancel(rig, rig.open())
    (notice,) = rig.connect.notices
    assert "could not be withdrawn" in notice.text

    dialog = rig.open()
    release = threading.Event()

    def withdraw(_: int) -> None:
        release.wait(5)
        raise LoginLinkError("the local node did not answer")

    links.withdraw.side_effect = withdraw
    press_cancel(rig, dialog)
    rig.host.stop()
    release.set()
    rig.qtbot.waitUntil(lambda: links.withdraw.call_count == 2)
    rig.qtbot.wait(50)
    assert not rig.connect.notices


def test_a_node_that_does_not_answer_is_asked_again(rig: Rig, links: Mock, caplog: LogCaptureFixture) -> None:
    """A question with no answer leaves the popup open and is logged once; one still out is not doubled.

    **Test steps:**

    * hold the question, tick twice, and verify one was asked
    * let it fail, ask until it failed again, and verify one warning and the popup
    * answer that it was used, and verify the popup closes
    """
    release = threading.Event()

    def state(_: int) -> None:
        release.wait(5)
        raise LoginLinkError("the local node did not answer")

    links.state.side_effect = state
    dialog = rig.open()
    rig.tick()
    rig.tick()
    rig.qtbot.wait(20)
    assert links.state.call_count == 1

    release.set()
    rig.tick_until(lambda: links.state.call_count >= 3)
    assert dialog.isVisible()
    assert sum("could not ask" in record.message for record in caplog.records) == 1

    links.state.side_effect = None
    links.state.return_value = PasswordState.USED
    rig.tick_until(lambda: rig.connect.dialog is None)


def test_the_popup_follows_the_node(rig: Rig, links: Mock) -> None:
    """Changed addresses redraw the codes; a node off the network has its password withdrawn; one that stopped has
    withdrawn it itself.

    **Test steps:**

    * open the popup, give the node another address, and verify the codes
    * take the network away, and verify the popup is gone and the password withdrawn
    * open again, stop the node, and verify the popup is gone with no request
    """
    dialog = rig.open()
    assert [code.text for code in dialog.findChildren(QrCodeWidget)] == [
        "https://192.168.1.103:8348/login?otp=K7QF-3M9T"
    ]
    rig.host.listen(LOCAL, WIFI)
    assert "https://10.0.0.12:8348/login?otp=K7QF-3M9T" in [code.text for code in dialog.findChildren(QrCodeWidget)]

    rig.host.listen(LOCAL)
    assert rig.connect.dialog is None
    rig.qtbot.waitUntil(lambda: links.withdraw.call_count == 1)

    rig.host.listen(LOCAL, LAN)
    rig.open()
    rig.host.stop()
    assert rig.connect.dialog is None
    rig.qtbot.wait(20)
    links.withdraw.assert_called_once()


def test_a_password_issued_as_the_node_left_the_network_is_withdrawn_unseen(rig: Rig, links: Mock) -> None:
    """An answer arriving with nowhere left to log in opens nothing and leaves no live password.

    **Test steps:**

    * hold the request, take the network away, and let it through
    * verify the withdrawal and no popup
    """
    release = threading.Event()

    def issue(*_: object) -> LoginPassword:
        release.wait(5)
        return LoginPassword(7, "K7QF-3M9T")

    links.issue.side_effect = issue
    rig.action.trigger()
    rig.host.listen(LOCAL)
    release.set()

    rig.qtbot.waitUntil(lambda: links.withdraw.call_count == 1)
    assert rig.connect.dialog is None


def test_an_answer_about_an_earlier_popup_leaves_the_next_alone(rig: Rig, links: Mock) -> None:
    """A slow answer about a closed popup's password does not close the one opened since.

    **Test steps:**

    * hold a question, close the popup, and open another
    * let the answer through as withdrawn, and verify the second popup stays
    """
    release = threading.Event()
    answered = threading.Event()

    def state(_: int) -> PasswordState:
        release.wait(5)
        answered.set()
        return PasswordState.WITHDRAWN

    links.state.side_effect = state
    first = rig.open()
    rig.tick()
    press_cancel(rig, first)
    second = rig.open()

    release.set()
    rig.qtbot.waitUntil(answered.is_set)
    rig.qtbot.wait(20)

    assert rig.connect.dialog is second


def test_a_tick_with_no_popup_does_nothing(rig: Rig, links: Mock) -> None:
    """A tick already on its way as the popup closed asks nothing.

    **Test steps:**

    * tick with no popup
    """
    rig.tick()

    links.state.assert_not_called()


# endregion
