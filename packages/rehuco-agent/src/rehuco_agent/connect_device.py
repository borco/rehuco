"""**Connect a Device…**: a QR code that logs a tablet or a phone in to the local node's web pages (#796,
[[nodes#node-actions]], [[discovery-trust-access#user-auth]])."""

import logging
import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Final

from borco_pyside.theming import ActionIconThemeHandler
from borco_pyside.widgets import MessageBannerSeverity
from PySide6.QtCore import QObject, QThreadPool, QTimer, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QWidget
from rehuco_node.local_node import ListenedAddress, WebState
from rehuco_node.logins import PasswordState

from .dialogs.connect_device_dialog import ConnectDeviceDialog
from .logged_banner import Notice
from .node_host import NodeHost, NodeState, certificate_path
from .node_login_links import LoginLinkError, LoginPassword, NodeLoginLinks
from .node_status_text import network_addresses
from .pool_relay import PoolRelay
from .settings.identity_settings import shared_identity_settings
from .settings.node_settings import NodeSettings

LOG: Final = logging.getLogger(__name__)

ICON_RESOURCE: Final = ":/icons/node_web_qr.svg"

TICK_MS: Final = 1000
"""How often the open popup counts down and asks what became of its password."""


@dataclass(eq=False)
class ShownPassword:
    """The password a popup is open for.

    :param password: the password.
    :param links: what asks the node that issued it.
    :param dialog: the popup.
    :param expires: when it expires, on the monotonic clock; ``None`` for no end.
    :param asking: whether the node is being asked about it.
    :param unanswered: whether the last time it was, it did not answer.
    """

    password: LoginPassword
    links: NodeLoginLinks
    dialog: ConnectDeviceDialog
    expires: float | None
    asking: bool = field(default=False)
    unanswered: bool = field(default=False)

    @property
    def seconds_left(self) -> int | None:
        """How many seconds it is still good for; ``None`` for no end."""
        return None if self.expires is None else max(math.ceil(self.expires - time.monotonic()), 0)


class ConnectDevice(QObject):  # pylint: disable=too-many-instance-attributes
    """Asks the node for a one-time password for the current user and shows it, as QR codes and as text, until a device
    has used it.

    The action is enabled while the node is reached from the network, and not while a password is being asked for. The
    popup closes when the password is used or expires, when the node stops, or when the user closes it, which withdraws
    the password. A failure is kept in :attr:`notices`, for the window's banner, until it is dismissed or the action is
    triggered again.

    :param action: the action, on the toolbar and the Local Node page.
    :param host: the node's host.
    :param settings: the shared node settings.
    :param window: the window the popup is shown over.
    :param parent: the owner.
    """

    changed = Signal()
    """Fires when :attr:`notices` changes."""

    def __init__(
        self, action: QAction, host: NodeHost, settings: NodeSettings, window: QWidget, parent: QObject | None = None
    ) -> None:
        super().__init__(parent)
        self.__action: Final = action
        self.__host: Final = host
        self.__settings: Final = settings
        self.__window: Final = window
        self.__failure: str | None = None
        self.__issuing = False
        self.__shown: ShownPassword | None = None
        self.__timer: Final = QTimer(self)
        self.__timer.setInterval(TICK_MS)
        self.__timer.timeout.connect(self.__on_tick)
        ActionIconThemeHandler(action, ICON_RESOURCE)
        action.triggered.connect(self.__issue)
        host.state_changed.connect(self.__follow_node)
        host.status_changed.connect(self.__follow_node)
        self.__follow_node()

    @property
    def notices(self) -> list[Notice]:
        """What went wrong the last time, or nothing."""
        if self.__failure is None:
            return []
        return [Notice(MessageBannerSeverity.ERROR, f"Connect a Device: {self.__failure}", dismiss=self.__dismiss)]

    @property
    def dialog(self) -> ConnectDeviceDialog | None:
        """The popup now shown, or ``None``."""
        return None if self.__shown is None else self.__shown.dialog

    def __reached_at(self) -> tuple[int, tuple[ListenedAddress, ...]] | None:
        """The port and addresses another device reaches the node at; ``None`` when none can."""
        web: WebState | None = self.__host.web_state
        if self.__host.state != NodeState.RUNNING or web is None or web.port is None:
            return None
        addresses = network_addresses(web)
        return (web.port, addresses) if addresses else None

    def __follow_node(self) -> None:
        """Bring the action, and the popup when there is one, in line with where the node is reached now."""
        reached = self.__reached_at()
        self.__action.setEnabled(reached is not None and not self.__issuing)
        if self.__shown is None:
            return
        if reached is not None:
            self.__shown.dialog.show_addresses(*reached)
        elif self.__host.state == NodeState.RUNNING:
            # still there, but off the network: nobody can use the password now
            self.__withdraw(self.__shown)
        else:
            # a node withdraws its links' passwords as it stops
            self.__close(self.__shown)

    def __issue(self) -> None:
        """Ask the node for a password, taking back the last try's failure."""
        reached = self.__reached_at()
        if reached is None or self.__issuing or self.__shown is not None:
            return
        self.__set_failure(None)
        self.__issuing = True
        self.__action.setEnabled(False)
        username = shared_identity_settings().current_username
        lifetime = self.__settings.qr_expiration_minutes * 60
        links = NodeLoginLinks(reached[0], self.__host.token, certificate_path())
        self.__ask(
            lambda: links.issue(username, lifetime),
            lambda password, failure: self.__on_issued(links, username, lifetime, password, failure),
        )

    def __on_issued(
        self, links: NodeLoginLinks, username: str, lifetime: int, password: LoginPassword | None, failure: str
    ) -> None:
        """Show the password, or say why there is none.

        :param links: what asked for it.
        :param username: whom it logs in.
        :param lifetime: how many seconds it is good for; 0 for no end.
        :param password: the password, or ``None``.
        :param failure: why there is none.
        """
        self.__issuing = False
        if password is None:
            self.__set_failure(failure)
        else:
            dialog = ConnectDeviceDialog(username, password.code, self.__window)
            expires = time.monotonic() + lifetime if lifetime else None
            shown = self.__shown = ShownPassword(password, links, dialog, expires)
            dialog.rejected.connect(lambda: self.__withdraw(shown))
            dialog.show_time_left(shown.seconds_left)
        # the node may have stopped or left the network meanwhile, which closes the popup before it is seen
        self.__follow_node()
        if self.__shown is not None:
            self.__shown.dialog.show()
            self.__timer.start()

    def __on_tick(self) -> None:
        """Count down, and ask what became of the password unless the last question is still out."""
        shown = self.__shown
        if shown is None:
            return
        left = shown.seconds_left
        if left == 0:
            self.__close(shown)
            return
        shown.dialog.show_time_left(left)
        if not shown.asking:
            shown.asking = True
            self.__ask(
                lambda: shown.links.state(shown.password.id),
                lambda state, failure: self.__on_state(shown, state, failure),
            )

    def __on_state(self, shown: ShownPassword, state: PasswordState | None, failure: str) -> None:
        """Close the popup once its password is of no more use. A node that did not answer is asked again at the next
        tick.

        :param shown: the password asked about.
        :param state: what became of it, or ``None``.
        :param failure: why that is not known.
        """
        shown.asking = False
        if shown is not self.__shown:
            return
        if state is None and not shown.unanswered:
            LOG.warning("could not ask whether the login link was used: %s", failure)
        shown.unanswered = state is None
        if state not in (None, PasswordState.PENDING):
            self.__close(shown)

    def __withdraw(self, shown: ShownPassword) -> None:
        """Close the popup and withdraw its password; one that could not be is said, since it may still log in.

        :param shown: the password.
        """
        self.__close(shown)
        self.__ask(lambda: shown.links.withdraw(shown.password.id), self.__on_withdrawn)

    def __on_withdrawn(self, state: PasswordState | None, failure: str) -> None:
        """Say when the password could not be withdrawn.

        :param state: what it is now, or ``None``.
        :param failure: why that is not known.
        """
        # a node that stopped meanwhile has withdrawn it
        if state is None and self.__host.state == NodeState.RUNNING:
            self.__set_failure(f"The code could not be withdrawn, and may still log a device in: {failure}")

    def __close(self, shown: ShownPassword) -> None:
        """Close the popup.

        :param shown: the password it shows.
        """
        self.__shown = None
        self.__timer.stop()
        # not a rejection: the password is not the user's to withdraw any more
        shown.dialog.accept()
        shown.dialog.deleteLater()

    def __ask[T](self, question: Callable[[], T], deliver: Callable[[T | None, str], None]) -> None:
        """Ask the node on a pooled thread, and take the answer on this one.

        :param question: the request.
        :param deliver: given the answer, or ``None`` and why there is none.
        """
        relay = PoolRelay.instance()
        QThreadPool.globalInstance().start(lambda: self.__run(relay, question, deliver))

    def __run[T](self, relay: PoolRelay, question: Callable[[], T], deliver: Callable[[T | None, str], None]) -> None:
        """Make the request (a pool thread) and answer through ``relay``.

        :param relay: the application's relay.
        :param question: the request.
        :param deliver: what takes the answer.
        """
        try:
            answer = question()
        except LoginLinkError as error:
            relay.post(self, deliver, None, str(error))
        except Exception:  # pylint: disable=broad-exception-caught
            # the pool would swallow it, and the action would stay disabled for good
            LOG.exception("asking the local node failed")
            relay.post(self, deliver, None, "the request failed; the Log has the reason")
        else:
            relay.post(self, deliver, answer, "")

    def __dismiss(self) -> None:
        """Take the failure off the banner."""
        self.__set_failure(None)

    def __set_failure(self, failure: str | None) -> None:
        """Keep ``failure`` and tell of a change.

        :param failure: the message, or ``None``.
        """
        if failure != self.__failure:
            self.__failure = failure
            self.changed.emit()
