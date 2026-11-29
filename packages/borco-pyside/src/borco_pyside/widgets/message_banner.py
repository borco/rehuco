"""A themed strip of inline notices -- one banner per condition or outcome, each capped at a few lines, dismissible
when it is an outcome, and read whole wherever its owner keeps the rest (a log)."""

from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import ClassVar, Final, cast, override

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction, QIcon, QMouseEvent, QPalette
from PySide6.QtWidgets import QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget

from .line_capped_label import LineCappedLabel

DEFAULT_MAX_LINES: Final = 2
"""How many lines of its text a banner shows unless its strip is told otherwise (:attr:`MessageBanner.max_lines`)."""

MORE_LINES_TEMPLATE: Final = "… and {count} more lines"
"""The line under a banner whose text has more lines than it shows."""

ONE_MORE_LINE: Final = "… and 1 more line"
""":data:`MORE_LINES_TEMPLATE` for exactly one line."""

DISMISS_TEXT: Final = "✕"
"""The dismiss button's face."""

DISMISS_TOOLTIP: Final = "Dismiss"
"""The dismiss button's tooltip: what it does, never the banner's text."""


class MessageBannerSeverity(StrEnum):
    """A row's severity, selecting its look (see :attr:`MessageBanner.SEVERITY_STYLES`).

    None of these ship a built-in per-severity style -- a consuming app registers its own
    :class:`MessageBannerSeverityStyle` for whichever severities it actually uses; one it hasn't
    renders with :class:`MessageBanner`'s generic fallback look instead of crashing. A genuinely new
    severity (beyond these three) plugs in the same way: a new member plus a matching style, not a
    parallel notice mechanism.
    """

    WARNING = "warning"
    """A condition blocking normal use until its remedy is taken (e.g. a locked document)."""

    INFO = "info"
    """A purely informational notice -- nothing blocking, nothing wrong."""

    ERROR = "error"
    """A condition that has already gone wrong (contrast :attr:`WARNING`'s "acting would go wrong")."""


@dataclass(frozen=True)
class MessageBannerSeverityStyle:
    """How one severity's rows render: their marker and left-border accent color.

    :param margin_color: the row's left-border accent color.
    :param icon: the row's marker -- built however the caller likes (a font glyph via
        :func:`~borco_pyside.theming.glyph_icon`, an SVG resource via `QIcon`, ...); this widget has
        no opinion on which. ``None`` falls back to a plain Unicode warning glyph in ``margin_color``.
    """

    margin_color: str
    icon: QIcon | None = None


@dataclass(frozen=True)
class MessageBannerRow:
    """One banner: its severity, its message, and optionally a remedy, a dismiss and a live part.

    :param severity: the row's severity, selecting its marker and accent color
        (:attr:`MessageBanner.SEVERITY_STYLES`).
    :param text: the notice's message, shown on at most :attr:`MessageBanner.max_lines` lines; a line break in it
        is kept.
    :param action: a remedy for the condition, shown as a button after the message -- `None` for a
        message-only row. The caller owns it, and keeps passing the **same** action for as long as the row
        stands: that identity is part of what lets :meth:`MessageBanner.set_rows` update the row in place.
    :param pin: an id the owner logged the row's record with (:class:`~borco_core.logging.LogPin`), so a surface
        can keep that record while the row stands and find it when the row is double-clicked; ``None`` for a row
        with no record. This widget only carries it.
    :param dismissible: whether the row has a dismiss button, ``[x]`` after its remedy: a row that is an outcome
        (a failed rename) rather than a condition clearing itself (a lock). A click on it emits
        :attr:`MessageBanner.dismissed`; the owner clears what the row was built from, and the next
        :meth:`MessageBanner.set_rows` leaves the row out. The banner keeps no list of its own.
    :param live: a part re-said in place, never logged -- the seconds a retry still waits -- shown on its own
        line under the message, in a subdued color. A call that changes only this updates the shown row in place.
    """

    severity: MessageBannerSeverity
    text: str
    action: QAction | None = None
    pin: int | None = None
    dismissible: bool = False
    live: str = ""


class MessageBanner(QWidget):
    """A vertical strip of :class:`MessageBannerRow` banners, one per condition or outcome.

    **A banner never takes the window.** Its text shows at most :attr:`max_lines` lines, wrapped at the strip's
    width; past them a line says how many more there are, and the whole text is read wherever the owner keeps it
    (:attr:`row_activated`). There is no tooltip with the whole text, and no scroll bar.

    Rebuilt wholesale on a :meth:`set_rows` call that changes the strip -- a row's condition is recomputed by the
    caller on every relevant change, so there is nothing to diff. The one exception is a call that changes only the
    rows' :attr:`~MessageBannerRow.live` parts: those are updated in place, so a countdown re-said every second never
    rebuilds a button under a press and loses the click.

    A row clears itself the next time :meth:`set_rows` is called with its condition gone. A
    :attr:`~MessageBannerRow.dismissible` one can also be dismissed by the reader (:attr:`dismissed`), which only
    asks its owner to clear it. A row's own :attr:`~MessageBannerRow.action` is a remedy for the condition, not a
    dismiss. Shows nothing, and takes no layout space, while empty.

    :param parent: optional Qt parent.
    :param styles: per-instance severity styles, taking precedence over the class-wide
        :attr:`SEVERITY_STYLES` for whichever severities it names. A severity absent from it falls
        back to :attr:`SEVERITY_STYLES`, then to :attr:`__DEFAULT_STYLE` -- so two windows (or two
        libraries) in one process can style their banners differently without fighting over the shared
        class table, while the class table stays the default when this is ``None``.
    """

    dismissed = Signal(object)
    """Fires with the :class:`MessageBannerRow` whose dismiss button was clicked. The row stays until the owner
    clears what it was built from and calls :meth:`set_rows` again."""

    row_activated = Signal(object)
    """Fires with the :class:`MessageBannerRow` double-clicked anywhere but on its buttons -- a request to show it
    whole, wherever its owner keeps it. The banner knows nothing of where that is."""

    class RowWidget(QWidget):
        """One banner on screen: the marker, the capped message with its *more lines* and live lines, the remedy
        button and the dismiss button.

        :param row: the banner it shows.
        :param max_lines: how many lines of its text it shows, for as long as it is on screen.
        """

        activated = Signal()
        """Fires on a double-click anywhere on it but on its buttons, which take their own."""

        dismiss_clicked = Signal()
        """Fires when its dismiss button is clicked."""

        def __init__(self, row: MessageBannerRow, max_lines: int) -> None:
            super().__init__()
            self.row = row
            """The banner shown, replaced in place when only its live part changes."""
            # a QWidget subclass paints no style sheet background or border of its own without this
            self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            self.__text: Final = LineCappedLabel(self)
            self.__text.max_lines = max_lines
            self.__text.text = row.text
            self.__more: Final = QLabel(self)
            self.__live: Final = QLabel(self)
            self.__live.setForegroundRole(QPalette.ColorRole.PlaceholderText)
            self.__dismiss: QToolButton | None = None
            # queued: the count changes inside the label's resize, during the strip's own layout pass, and a line shown
            # or hidden there asks for a relayout Qt drops -- the banner kept the height of a line it no longer shows
            self.__text.hidden_lines_changed.connect(self.__show_hidden_lines, Qt.ConnectionType.QueuedConnection)
            self.__show_hidden_lines(self.__text.hidden_lines)
            self.set_live(row.live)

        @property
        def max_lines(self) -> int:
            """How many lines of its text this banner shows."""
            return self.__text.max_lines

        def build(self, marker: QLabel) -> None:
            """Lay the banner out, its marker given by the strip that knows the severity's style.

            :param marker: the severity's marker, already drawn.
            """
            layout = QHBoxLayout(self)
            marker.setParent(self)
            layout.addWidget(marker, 0, Qt.AlignmentFlag.AlignTop)
            column = QVBoxLayout()
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(0)
            column.addWidget(self.__text)
            column.addWidget(self.__more)
            column.addWidget(self.__live)
            layout.addLayout(column, 1)
            if self.row.action is not None:
                button = QToolButton(self)
                button.setDefaultAction(self.row.action)
                layout.addWidget(button, 0, Qt.AlignmentFlag.AlignTop)
            if self.row.dismissible:
                self.__dismiss = QToolButton(self)
                self.__dismiss.setText(DISMISS_TEXT)
                self.__dismiss.setToolTip(DISMISS_TOOLTIP)
                self.__dismiss.setAutoRaise(True)
                # square, as wide as it is tall: left to its glyph, it is a wide or a tall box depending on the font
                side = self.__dismiss.sizeHint().height()
                self.__dismiss.setFixedSize(side, side)
                self.__dismiss.clicked.connect(self.dismiss_clicked)
                layout.addWidget(self.__dismiss, 0, Qt.AlignmentFlag.AlignTop)

        def set_live(self, live: str) -> None:
            """Show a new live part, or hide the live line when it is empty.

            :param live: the live part.
            """
            self.__live.setText(live)
            self.__live.setHidden(not live)

        @property
        def dismiss_button(self) -> QToolButton | None:
            """The dismiss button, or ``None`` on a banner that is not dismissible."""
            return self.__dismiss

        @property
        def text_label(self) -> LineCappedLabel:
            """The label showing the capped message."""
            return self.__text

        @property
        def more_label(self) -> QLabel:
            """The line saying how many lines of the message are not shown; hidden while all of them are."""
            return self.__more

        @property
        def live_label(self) -> QLabel:
            """The live line; hidden while the live part is empty."""
            return self.__live

        @override
        def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802  (Qt API name)
            """Report a double-click on the banner; one on a button never gets here, the button takes it.

            :param event: the mouse event.
            """
            if event.button() == Qt.MouseButton.LeftButton:
                self.activated.emit()
                event.accept()
                return
            super().mouseDoubleClickEvent(event)

        def __show_hidden_lines(self, hidden: int) -> None:
            """Say how many lines of the message are not shown, or hide the line while none are hidden.

            :param hidden: how many are not shown.
            """
            self.__more.setText(ONE_MORE_LINE if hidden == 1 else MORE_LINES_TEMPLATE.format(count=hidden))
            self.__more.setHidden(hidden == 0)

    __ICON_SIZE: Final = 20
    __DEFAULT_GLYPH: Final = "⚠"
    """Fallback marker for a severity whose style carries no ``icon`` -- a plain Unicode symbol, so a
    severity that never bothered customizing its look still shows *something*, not a blank cell."""

    __DEFAULT_STYLE: Final = MessageBannerSeverityStyle(margin_color="palette(highlight)")
    """The look any severity renders with until a consuming app registers its own entry for it in
    :attr:`SEVERITY_STYLES` -- so a row never hard-crashes just because its style isn't registered."""

    SEVERITY_STYLES: ClassVar[dict[MessageBannerSeverity, MessageBannerSeverityStyle]] = {}
    """The class-wide default for each severity's look, keyed by :class:`MessageBannerSeverity`. Empty
    by default -- every severity renders with :attr:`__DEFAULT_STYLE` until a consuming app registers
    its own entry (e.g. with its own brand color and icon) for whichever severities it actually uses,
    before building any `MessageBanner` that uses them. A severity missing from this table at render
    time falls back to :attr:`__DEFAULT_STYLE` rather than crashing, so this being empty is never
    itself a problem.

    This is a shared, process-global table: convenient when one app styles every banner alike, but two
    windows or libraries in one process cannot use it to style banners differently. For that, pass a
    per-instance ``styles`` to the constructor instead -- it takes precedence over this table for
    whichever severities it names, and this stays the fallback."""

    def __init__(
        self,
        parent: QWidget | None = None,
        styles: Mapping[MessageBannerSeverity, MessageBannerSeverityStyle] | None = None,
    ) -> None:
        super().__init__(parent)
        self.__styles: Final = styles
        self.__layout: Final = QVBoxLayout(self)
        self.__layout.setContentsMargins(0, 0, 0, 0)
        self.__shown: list[MessageBanner.RowWidget] = []
        self.__max_lines = DEFAULT_MAX_LINES
        self.__activate_hint = ""
        self.setVisible(False)

    @property
    def rows(self) -> tuple[MessageBannerRow, ...]:
        """The banners shown, in order."""
        return tuple(widget.row for widget in self.__shown)

    @property
    def max_lines(self) -> int:
        """How many lines of its text a banner shows from now on; never below 1.

        A banner already on screen keeps the number it was shown with, through a rebuild too, for as long as it
        stands -- known by its :attr:`~MessageBannerRow.pin`, or its severity and text when it has none. Only a
        banner shown after a change takes the new number.
        """
        return self.__max_lines

    @max_lines.setter
    def max_lines(self, max_lines: int) -> None:
        """Set the number of lines banners shown from now on take.

        :param max_lines: the number; anything below 1 is raised to 1.
        """
        self.__max_lines = max(1, max_lines)

    @property
    def activate_hint(self) -> str:
        """The tooltip every banner carries, saying what a double-click on it does; empty for none. Never the
        banner's text."""
        return self.__activate_hint

    @activate_hint.setter
    def activate_hint(self, hint: str) -> None:
        """Set the hint, on the banners shown and on every one built after.

        :param hint: the hint.
        """
        self.__activate_hint = hint
        for widget in self.__shown:
            widget.setToolTip(hint)

    def set_rows(self, rows: Sequence[MessageBannerRow]) -> None:
        """Replace the strip's rows, hiding the whole strip when ``rows`` is empty -- updating the shown rows' live
        parts in place when nothing else changed, rebuilding them otherwise.

        :param rows: the banners to show, one each, in order.
        """
        if self.__only_live_changed(rows):
            for widget, row in zip(self.__shown, rows, strict=True):
                widget.row = row
                widget.set_live(row.live)
            return
        kept_lines = {MessageBanner.__identity(widget.row): widget.max_lines for widget in self.__shown}
        while (item := self.__layout.takeAt(0)) is not None:
            # __layout only ever holds widgets added via addWidget below, never a spacer or nested
            # layout, so item.widget() is never None here
            widget = cast(QWidget, item.widget())
            # hide explicitly first: addWidget queued a `_q_showIfNotHidden` for a row added while
            # the strip was visible, and a row removed before that call runs would otherwise be
            # shown by it as a bare top-level window -- setParent(None) clears the implicit hidden
            # state, an explicit hide() survives it
            widget.hide()
            # unparent immediately -- deleteLater() alone only schedules the actual destruction,
            # leaving the row widget (and its children) discoverable via findChildren() until the
            # next event loop turn, which would leak a stale row into whatever set_rows builds next
            widget.setParent(None)
            widget.deleteLater()
        self.__shown = []
        for row in rows:
            widget = self.__build_row(row, kept_lines.get(MessageBanner.__identity(row), self.__max_lines))
            self.__layout.addWidget(widget)
            self.__shown.append(widget)
        self.setVisible(bool(rows))

    def __only_live_changed(self, rows: Sequence[MessageBannerRow]) -> bool:
        """Whether ``rows`` differ from the shown ones in their live parts at most.

        :param rows: the rows :meth:`set_rows` was just given.
        :returns: whether they can be applied by updating the shown rows' live lines in place.
        """
        return len(rows) == len(self.__shown) and all(
            replace(row, live="") == replace(widget.row, live="") and row.action is widget.row.action
            for row, widget in zip(rows, self.__shown, strict=True)
        )

    @staticmethod
    def __identity(row: MessageBannerRow) -> Hashable:
        """What makes a banner the same banner across a rebuild: its pin, or its severity and text without one.

        :param row: the banner.
        :returns: its identity.
        """
        return row.pin if row.pin is not None else (row.severity, row.text)

    def __resolve_style(self, severity: MessageBannerSeverity) -> MessageBannerSeverityStyle:
        """Pick a severity's style: this instance's own ``styles`` first (for whichever severities it
        names), then the class-wide :attr:`SEVERITY_STYLES`, then :attr:`__DEFAULT_STYLE` -- so a row
        never hard-crashes just because its style isn't registered anywhere.

        :param severity: the severity whose style to resolve.
        :returns: the resolved style.
        """
        if self.__styles is not None and severity in self.__styles:
            return self.__styles[severity]
        return self.SEVERITY_STYLES.get(severity, self.__DEFAULT_STYLE)

    def __build_row(self, row: MessageBannerRow, max_lines: int) -> MessageBanner.RowWidget:
        """Build one banner: an accent-bordered container holding the severity's marker, the capped message, and
        the row's buttons, wired to this strip's signals.

        :param row: the banner to render.
        :param max_lines: how many lines of its text it shows.
        :returns: the built banner, ready to add to the strip.
        """
        style = self.__resolve_style(row.severity)
        widget = MessageBanner.RowWidget(row, max_lines)
        # scoped by the severity attribute, not a bare `QWidget { ... }` rule -- Qt style sheets match
        # a type selector against every matching descendant too, which would paint the same border
        # around the icon/text children; the children have no such property, so the rule stops at the container
        widget.setProperty("severity", row.severity.value)
        widget.setStyleSheet(
            f'QWidget[severity="{row.severity.value}"] {{ border-left: 3px solid {style.margin_color}; }}'
        )
        marker = QLabel()
        if style.icon is not None:
            marker.setPixmap(style.icon.pixmap(self.__ICON_SIZE, self.__ICON_SIZE))
        else:
            marker.setText(self.__DEFAULT_GLYPH)
            marker.setStyleSheet(f"color: {style.margin_color};")
        widget.build(marker)
        widget.setToolTip(self.__activate_hint)
        widget.activated.connect(lambda: self.row_activated.emit(widget.row))
        widget.dismiss_clicked.connect(lambda: self.dismissed.emit(widget.row))
        return widget
