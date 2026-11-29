"""Tests for MessageBanner driven as a reader drives it: a banner capped at its lines, its live line, its dismiss
button and its double-click, on a shown strip with real mouse input (#709)."""

from borco_pyside.widgets import DEFAULT_MAX_LINES, MessageBanner, MessageBannerRow, MessageBannerSeverity
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QAction, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QToolButton, QVBoxLayout, QWidget
from pytestqt.qtbot import QtBot

LONG_TEXT = " ".join(f"word{index:05d}" for index in range(2000))[:20000]
"""A 20,000-character message, the size that once filled the window (#708)."""

MULTILINE_TEXT = "first line\nsecond line\nthird line\nfourth line"


def shown_banner(qtbot: QtBot, rows: list[MessageBannerRow], width: int = 600) -> tuple[QWidget, MessageBanner]:
    """Show a strip holding ``rows`` above a filler, in a window of a fixed width.

    :param qtbot: pytest-qt bot.
    :param rows: the banners.
    :param width: the window's width.
    :returns: the window and the strip.
    """
    window = QWidget()
    qtbot.addWidget(window)
    layout = QVBoxLayout(window)
    banner = MessageBanner()
    layout.addWidget(banner)
    layout.addStretch(1)
    banner.set_rows(rows)
    window.resize(width, 600)
    window.show()
    qtbot.waitExposed(window)
    qtbot.wait(10)
    return window, banner


def row_widgets(banner: MessageBanner) -> list[MessageBanner.RowWidget]:
    """The banners on screen, top to bottom.

    :param banner: the strip.
    :returns: its row widgets.
    """
    return sorted(banner.findChildren(MessageBanner.RowWidget), key=lambda widget: widget.y())


def line_height(widget: MessageBanner.RowWidget) -> int:
    """One line of a banner's text, as its label lays it out.

    :param widget: the banner.
    :returns: the label's height for a one-word text.
    """
    return widget.text_label.fontMetrics().height()


# region capped lines


def test_a_long_message_shows_its_first_lines_and_how_many_more(qtbot: QtBot) -> None:
    """A 20,000-character message shows :data:`DEFAULT_MAX_LINES` lines, and one more saying how many are not shown.

    **Test steps:**

    * show a strip holding a 20,000-character banner, and grab it
    * verify its text label is at most two lines tall, and lines are hidden
    * verify the *more lines* line is shown and names that count
    """
    _, banner = shown_banner(qtbot, [MessageBannerRow(MessageBannerSeverity.ERROR, LONG_TEXT)])
    banner.grab()

    widget = row_widgets(banner)[0]

    assert widget.text_label.height() <= DEFAULT_MAX_LINES * line_height(widget) + 4
    hidden = widget.text_label.hidden_lines
    # any number: what a line holds depends on the fonts a test before this one loaded (theming/conftest.py)
    assert hidden > 0
    assert widget.more_label.isVisible()
    assert widget.more_label.text() == f"… and {hidden} more lines"


def test_a_message_of_several_lines_keeps_its_breaks_up_to_the_cap(qtbot: QtBot) -> None:
    """A message with line breaks shows its first lines as lines, then says how many more there are.

    **Test steps:**

    * show a strip holding a four-line banner, and grab it
    * verify two lines show and two are hidden, named by the *more lines* line
    """
    _, banner = shown_banner(qtbot, [MessageBannerRow(MessageBannerSeverity.WARNING, MULTILINE_TEXT)])
    banner.grab()

    widget = row_widgets(banner)[0]

    assert widget.text_label.hidden_lines == 2
    assert widget.more_label.text() == "… and 2 more lines"
    assert widget.text_label.height() <= DEFAULT_MAX_LINES * line_height(widget) + 4


def test_a_short_message_has_no_more_lines_line(qtbot: QtBot) -> None:
    """A message that fits shows no *more lines* line and no live line, so it is one line tall.

    **Test steps:**

    * show a strip holding a short banner
    * verify neither extra line is visible, and the text label is one line tall
    """
    _, banner = shown_banner(qtbot, [MessageBannerRow(MessageBannerSeverity.INFO, "Saved")])

    widget = row_widgets(banner)[0]

    assert not widget.more_label.isVisible()
    assert not widget.live_label.isVisible()
    assert widget.text_label.height() <= line_height(widget) + 2


def test_one_hidden_line_is_said_in_the_singular(qtbot: QtBot) -> None:
    """A message one line over the cap says *1 more line*.

    **Test steps:**

    * show a strip holding a three-line banner
    * verify the *more lines* line reads in the singular
    """
    _, banner = shown_banner(qtbot, [MessageBannerRow(MessageBannerSeverity.WARNING, "one\ntwo\nthree")])

    assert row_widgets(banner)[0].more_label.text() == "… and 1 more line"


def test_no_banner_carries_its_text_as_a_tooltip(qtbot: QtBot) -> None:
    """The whole text is never a tooltip -- one covers half the screen; a banner's tooltip is the hint alone.

    **Test steps:**

    * show a strip, hinted, holding a 20,000-character banner
    * verify no widget in it has a tooltip holding the text, and the banner's own is the hint
    """
    _, banner = shown_banner(qtbot, [MessageBannerRow(MessageBannerSeverity.ERROR, LONG_TEXT)])
    banner.activate_hint = "Double-click to read this in the log"

    widget = row_widgets(banner)[0]

    assert banner.activate_hint == "Double-click to read this in the log"
    assert widget.toolTip() == "Double-click to read this in the log"
    assert all("word00000" not in child.toolTip() for child in widget.findChildren(QWidget))


def test_a_changed_cap_applies_to_banners_shown_after_it(qtbot: QtBot) -> None:
    """A banner on screen keeps the cap it was shown with, through a rebuild too; a banner shown after takes the new.

    **Test steps:**

    * show a strip holding a four-line banner pinned as 1, under the default cap
    * raise the cap to 3, then rebuild the strip with that banner and a new one pinned as 2
    * verify the first still shows 2 lines and the new one 3
    """
    first = MessageBannerRow(MessageBannerSeverity.WARNING, MULTILINE_TEXT, pin=1)
    _, banner = shown_banner(qtbot, [first])

    banner.max_lines = 3
    banner.set_rows([first, MessageBannerRow(MessageBannerSeverity.WARNING, MULTILINE_TEXT, pin=2)])

    widgets = row_widgets(banner)
    assert [widget.max_lines for widget in widgets] == [DEFAULT_MAX_LINES, 3]


# endregion


# region the live line


def test_the_live_part_is_its_own_subdued_line(qtbot: QtBot) -> None:
    """A live part shows on its own line below the message, in the palette's subdued color.

    **Test steps:**

    * show a strip holding a banner with a live part
    * verify the live line is shown below the text, drawn in the placeholder-text role
    """
    _, banner = shown_banner(qtbot, [MessageBannerRow(MessageBannerSeverity.WARNING, "Fetching again", live="in 12 s")])

    widget = row_widgets(banner)[0]

    assert widget.live_label.isVisible()
    assert widget.live_label.text() == "in 12 s"
    assert widget.live_label.foregroundRole() == QPalette.ColorRole.PlaceholderText
    assert widget.live_label.y() >= widget.text_label.y() + widget.text_label.height()


def test_a_press_on_the_remedy_survives_a_live_tick(qtbot: QtBot) -> None:
    """A countdown re-said between a press and its release on the remedy button still triggers it.

    **Test steps:**

    * show a strip holding a banner with an action and a live part
    * press its button, tick the live part, release the button
    * verify the action fired once
    """
    host = QWidget()
    qtbot.addWidget(host)
    action = QAction("Cancel", host)
    fired: list[bool] = []
    action.triggered.connect(lambda: fired.append(True))
    _, banner = shown_banner(
        qtbot, [MessageBannerRow(MessageBannerSeverity.WARNING, "Fetching again", action, live="in 5 s")]
    )
    button = next(button for button in banner.findChildren(QToolButton) if button.defaultAction() is action)

    QTest.mousePress(button, Qt.MouseButton.LeftButton)
    banner.set_rows([MessageBannerRow(MessageBannerSeverity.WARNING, "Fetching again", action, live="in 4 s")])
    QTest.mouseRelease(button, Qt.MouseButton.LeftButton)

    assert fired == [True]


# endregion


# region dismissing


def test_a_click_on_the_dismiss_button_reports_its_row(qtbot: QtBot) -> None:
    """A dismissible banner's ``[x]`` reports which banner, and leaves it standing for its owner to clear.

    **Test steps:**

    * show a strip holding a dismissible banner and a state banner
    * click the dismissible one's button with the mouse
    * verify ``dismissed`` carried that row, and both rows still stand
    """
    result = MessageBannerRow(MessageBannerSeverity.ERROR, "Could not rename", pin=3, dismissible=True)
    state = MessageBannerRow(MessageBannerSeverity.WARNING, "Locked", pin=4)
    _, banner = shown_banner(qtbot, [result, state])
    button = row_widgets(banner)[0].dismiss_button
    assert button is not None

    with qtbot.waitSignal(banner.dismissed, timeout=1000) as dismissed:
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)

    assert dismissed.args == [result]
    assert banner.rows == (result, state)


def test_the_dismiss_button_is_square(qtbot: QtBot) -> None:
    """The ``[x]`` is as wide as it is tall, whatever its glyph measures.

    **Test steps:**

    * show a strip holding a dismissible banner
    * verify its dismiss button's width equals its height
    """
    _, banner = shown_banner(
        qtbot, [MessageBannerRow(MessageBannerSeverity.INFO, "Checksums verified: nothing to check.", dismissible=True)]
    )

    button = row_widgets(banner)[0].dismiss_button

    assert button is not None
    assert button.width() == button.height()


def test_a_state_banner_has_no_dismiss_button(qtbot: QtBot) -> None:
    """A banner that is not dismissible shows no ``[x]``.

    **Test steps:**

    * show a strip holding a state banner with no action
    * verify it has no dismiss button, and no button at all
    """
    _, banner = shown_banner(qtbot, [MessageBannerRow(MessageBannerSeverity.WARNING, "Locked")])

    assert row_widgets(banner)[0].dismiss_button is None
    assert banner.findChildren(QToolButton) == []


# endregion


# region double-clicking


def test_a_double_click_anywhere_on_a_banner_reports_it(qtbot: QtBot) -> None:
    """A double-click on the text, the marker, the *more lines* line or the live line asks for the banner.

    **Test steps:**

    * show a strip holding a long banner with a live part
    * double-click its text, its marker, its *more lines* line and its live line with the mouse
    * verify each reported that banner
    """
    long_row = MessageBannerRow(MessageBannerSeverity.ERROR, LONG_TEXT, pin=5, live="in 3 s")
    _, banner = shown_banner(qtbot, [long_row])
    widget = row_widgets(banner)[0]
    reported: list[object] = []
    banner.row_activated.connect(reported.append)
    layout = widget.layout()
    assert layout is not None
    first = layout.itemAt(0)
    assert first is not None
    marker = first.widget()
    assert marker is not None and marker not in (widget.text_label, widget.more_label, widget.live_label)

    for target in (widget.text_label, marker, widget.more_label, widget.live_label):
        QTest.mouseDClick(target, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(4, 4))

    assert reported == [long_row] * 4


def test_a_right_button_double_click_reports_nothing(qtbot: QtBot) -> None:
    """Only the left button's double-click asks for a banner; another button's is left to the widget.

    **Test steps:**

    * show a strip holding a banner
    * double-click its text with the right button
    * verify no banner was reported
    """
    _, banner = shown_banner(qtbot, [MessageBannerRow(MessageBannerSeverity.WARNING, "Locked.")])
    reported: list[object] = []
    banner.row_activated.connect(reported.append)

    QTest.mouseDClick(
        row_widgets(banner)[0].text_label, Qt.MouseButton.RightButton, Qt.KeyboardModifier.NoModifier, QPoint(4, 4)
    )

    assert not reported


def test_a_double_click_on_a_button_reports_nothing(qtbot: QtBot) -> None:
    """A double-click on the remedy button or the ``[x]`` is the button's own.

    **Test steps:**

    * show a strip holding a dismissible banner with an action
    * double-click each of its buttons with the mouse
    * verify no banner was reported
    """
    host = QWidget()
    qtbot.addWidget(host)
    action = QAction("Find holders", host)
    _, banner = shown_banner(
        qtbot, [MessageBannerRow(MessageBannerSeverity.ERROR, "Could not rename", action, pin=6, dismissible=True)]
    )
    reported: list[object] = []
    banner.row_activated.connect(reported.append)

    for button in banner.findChildren(QToolButton):
        QTest.mouseDClick(button, Qt.MouseButton.LeftButton)

    assert len(banner.findChildren(QToolButton)) == 2
    assert not reported


# endregion
