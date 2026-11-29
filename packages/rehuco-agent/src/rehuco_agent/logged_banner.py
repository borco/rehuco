"""A strip of notice banners whose every banner is a log record (#709): written when the banner appears, kept in the
log while it stands, and opened there by a double-click on the banner."""

import logging
from collections.abc import Callable, Hashable, Sequence
from dataclasses import dataclass
from typing import Final

from borco_core.logging import LogPin, LogScope
from borco_pyside.logging import LogWidget
from borco_pyside.widgets import MessageBanner, MessageBannerRow, MessageBannerSeverity
from PySide6.QtCore import QObject
from PySide6.QtGui import QAction

from .app_logging import shared_window_log
from .settings.logs_settings import shared_logs_settings

LOG: Final = logging.getLogger(__name__)

ACTIVATE_HINT: Final = "Double-click to read this in the log"
"""Every banner's tooltip: what a double-click on it does, since nothing else on it says so. Never the banner's text,
which for a long one would cover half the screen."""

SEVERITY_LEVELS: Final = {
    MessageBannerSeverity.ERROR: logging.ERROR,
    MessageBannerSeverity.WARNING: logging.WARNING,
    MessageBannerSeverity.INFO: logging.INFO,
}
"""The level a banner's record is written at, by the banner's severity
([[appendices.logging#what-is-logged]]: a lock reason is a warning, the upgrade offer an info, a failed rename an
error)."""

type Identity = tuple[MessageBannerSeverity, str, int]
"""What makes a banner the same banner from one :meth:`LoggedBanner.show` to the next: its severity, its text, and
which of the banners saying the same it is."""


@dataclass(frozen=True)
class Notice:
    """One banner as its owner states it: what it says, and what the reader may do about it.

    :param severity: the banner's severity.
    :param text: its message -- also its record's message, word for word.
    :param action: a remedy, shown as a button (:attr:`~borco_pyside.widgets.MessageBannerRow.action`).
    :param live: a part re-said in place and never logged -- the seconds a retry still waits.
    :param dismiss: clears what the banner was built from, for an outcome the reader may send away; the banner then
        has an ``[x]`` that calls it. ``None`` for a condition that clears itself when its cause goes.
    """

    severity: MessageBannerSeverity
    text: str
    action: QAction | None = None
    live: str = ""
    dismiss: Callable[[], None] | None = None


class LoggedBanner(QObject):
    """Shows an owner's notices on a strip, each one a log record kept while it stands.

    **A banner is written to the log when it appears** -- its text word for word, at its severity's level, under
    the owner's scope (``scope``) -- with a new pin (:class:`~borco_core.logging.LogPin`), so a banner's text and
    its record's can never differ. The same banner keeps its record from one :meth:`show` to the next; a banner whose
    text changed is a new one, with a new record. A live part is never written.

    **Its record is pinned in** ``log_widget`` **while the banner stands** (:meth:`~borco_pyside.logging.LogModel.pin`):
    the reader's Clear and the log's rollover leave it, so a double-click always has a record to open. When the banner
    goes -- its cause went, or it was dismissed -- the record is unpinned, an ordinary record again.

    **A double-click opens the log at the record**: the surface is shown and raised (``reveal_log``), every filter
    lifted, the tail no longer followed, and the record selected in view
    (:meth:`~borco_pyside.logging.LogWidget.show_pin`).

    **A notice with a** :attr:`~Notice.dismiss` **is an outcome**: its banner has an ``[x]``, which calls it; the
    owner clears what the banner was built from, and its next :meth:`show` leaves the banner out.

    **Every strip follows** :attr:`~rehuco_agent.settings.logs_settings.LogsSettings.banner_lines`, which reaches the
    banners shown after a change; one on screen keeps its own.

    A child of the strip, so it goes with it.

    :param banner: the strip.
    :param log_widget: gives the log surface the records are kept in: a document's own for a document's strip, the
        window's for the others ([[appendices.logging#buffers]], :meth:`for_window`); ``None`` while there is none,
        when a record is still written but pinned nowhere.
    :param reveal_log: shows and raises the dock holding ``log_widget``.
    :param scope: what a record written now is about ([[appendices.logging#scopes]]), read at each write -- a
        document's path, which a rename changes; ``None`` for a strip about nothing in particular.
    """

    def __init__(
        self,
        banner: MessageBanner,
        log_widget: Callable[[], LogWidget | None],
        reveal_log: Callable[[], None],
        scope: Callable[[], Hashable | None] | None = None,
    ) -> None:
        super().__init__(banner)
        self.__banner: Final = banner
        self.__log_widget: Final = log_widget
        self.__reveal_log: Final = reveal_log
        self.__scope: Final = scope
        self.__pins: dict[Identity, int] = {}
        """The pin of every banner standing, by what makes it the same banner."""
        self.__dismissers: dict[int | None, Callable[[], None]] = {}
        """What dismisses each standing banner, by its pin."""
        settings = shared_logs_settings()
        banner.activate_hint = ACTIVATE_HINT
        banner.max_lines = settings.banner_lines
        settings.banner_lines_changed.connect(self.__on_banner_lines_changed)  # type: ignore[attr-defined]
        banner.row_activated.connect(self.__on_row_activated)
        banner.dismissed.connect(self.__on_dismissed)

    @staticmethod
    def for_window(banner: MessageBanner, scope: Callable[[], Hashable | None] | None = None) -> LoggedBanner:
        """A strip outside any document, whose records go to the window's own log
        (:func:`~rehuco_agent.app_logging.shared_window_log`).

        :param banner: the strip.
        :param scope: what a record written now is about, if anything.
        :returns: the logged strip, a child of ``banner``.
        """
        window_log = shared_window_log()
        return LoggedBanner(banner, lambda: window_log.log_widget, window_log.reveal, scope)

    def show(self, notices: Sequence[Notice]) -> None:
        """Show ``notices`` on the strip, writing a record for each that was not standing, and letting go of the
        records of those gone.

        :param notices: the banners, in order.
        """
        pins: dict[Identity, int] = {}
        dismissers: dict[int | None, Callable[[], None]] = {}
        rows: list[MessageBannerRow] = []
        seen: dict[tuple[MessageBannerSeverity, str], int] = {}
        for notice in notices:
            occurrence = seen.get((notice.severity, notice.text), 0)
            seen[(notice.severity, notice.text)] = occurrence + 1
            identity = (notice.severity, notice.text, occurrence)
            pin = self.__pins.get(identity)
            if pin is None:
                pin = self.__write(notice)
            pins[identity] = pin
            if notice.dismiss is not None:
                dismissers[pin] = notice.dismiss
            rows.append(
                MessageBannerRow(
                    notice.severity, notice.text, notice.action, pin, notice.dismiss is not None, notice.live
                )
            )
        log_widget = self.__log_widget()
        if log_widget is not None:
            model = log_widget.model
            for pin in set(self.__pins.values()) - set(pins.values()):
                model.unpin(pin)
            for pin in set(pins.values()) - set(self.__pins.values()):
                model.pin(pin)
        self.__pins = pins
        self.__dismissers = dismissers
        self.__banner.set_rows(rows)

    def forget(self) -> None:
        """Let go of every banner standing, for a log that was just emptied for another subject -- a preview moving on
        to another record: the next :meth:`show` writes each banner again, as the new subject's, even one that reads
        the same."""
        log_widget = self.__log_widget()
        if log_widget is not None:
            for pin in self.__pins.values():
                log_widget.model.unpin(pin)
        self.__pins = {}
        self.__dismissers = {}

    def __write(self, notice: Notice) -> int:
        """Write a banner's record, under the owner's scope, with a new pin.

        :param notice: the banner.
        :returns: the pin it was written with.
        """
        pin = LogPin.new()
        with LogScope.open(self.__scope() if self.__scope is not None else None):
            LOG.log(SEVERITY_LEVELS[notice.severity], "%s", notice.text, extra=LogPin.stamp(pin))
        return pin

    def __on_row_activated(self, row: MessageBannerRow) -> None:
        """Open the log at a double-clicked banner's record.

        :param row: the banner.
        """
        self.__reveal_log()
        log_widget = self.__log_widget()
        if log_widget is not None and row.pin is not None:
            log_widget.show_pin(row.pin)

    def __on_dismissed(self, row: MessageBannerRow) -> None:
        """Hand a dismissed banner to its owner, who clears it and shows the strip again without it.

        :param row: the banner.
        """
        # a banner has its [x] exactly when its notice gave a dismiss, so every row that reaches here has one
        self.__dismissers[row.pin]()

    def __on_banner_lines_changed(self, lines: int) -> None:
        """Hand the strip a changed number of lines, for the banners it shows from now on.

        :param lines: the number.
        """
        self.__banner.max_lines = lines
