"""Tests for MessageBanner: a strip of banners, one per condition or outcome.

A banner renders its severity's marker and its message; a severity's style is overridable (icon or fallback glyph,
accent color) both class-wide and per-instance; an empty row list shows nothing; several rows stack; a row's action
shows as a button; a call that changes only the rows' live parts updates them in place. The capped lines, the dismiss
button, the double-click and the live line are in ``test_message_banner_input.py``.
"""

from collections.abc import Iterator
from typing import override

from borco_pyside.widgets import (
    LineCappedLabel,
    MessageBanner,
    MessageBannerRow,
    MessageBannerSeverity,
    MessageBannerSeverityStyle,
)
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QAction, QColor, QIcon, QPixmap
from PySide6.QtWidgets import QLabel, QToolButton, QWidget
from pytest import fixture
from pytestqt.qtbot import QtBot


def real_icon() -> QIcon:
    """A real, non-null ``QIcon`` -- a solid-colored pixmap, not backed by any file on disk."""
    pixmap = QPixmap(16, 16)
    pixmap.fill(QColor("blue"))
    return QIcon(pixmap)


@fixture(autouse=True)
def restore_severity_styles() -> Iterator[None]:
    """Snapshot and restore ``MessageBanner.SEVERITY_STYLES`` around every test.

    It is a class-level (app-wide) override seam by design (:attr:`MessageBanner.SEVERITY_STYLES`'s
    own docstring) -- a test that reassigns an entry must not leak that style into every other test.
    """
    original = dict(MessageBanner.SEVERITY_STYLES)
    yield
    MessageBanner.SEVERITY_STYLES.clear()
    MessageBanner.SEVERITY_STYLES.update(original)


def row(text: str = "Something needs attention") -> MessageBannerRow:
    """A sample warning row, seeded with a sensible default message.

    :param text: the row's message.
    :returns: the built row.
    """
    return MessageBannerRow(MessageBannerSeverity.WARNING, text)


def shown_texts(banner: MessageBanner) -> set[str]:
    """The messages a banner's rows show.

    :param banner: the banner.
    :returns: each row's message.
    """
    return {label.text for label in banner.findChildren(LineCappedLabel)}


# region rendering a row
def test_a_row_renders_its_message(qtbot: QtBot) -> None:
    """A row shows its message text.

    **Test steps:**

    * build a banner with one row
    * verify a label shows the message
    """
    banner = MessageBanner()
    qtbot.addWidget(banner)

    banner.set_rows([row(text="Invalid field: title")])

    assert "Invalid field: title" in shown_texts(banner)


def test_an_unconfigured_severity_shows_the_default_style(qtbot: QtBot) -> None:
    """A severity with no ``SEVERITY_STYLES`` entry (the default, empty table) renders with the
    fallback style -- its margin color, and its fallback glyph since it carries no icon -- instead of
    crashing.

    **Test steps:**

    * build a banner with one row, without registering any ``SEVERITY_STYLES`` entry
    * verify a label shows the fallback glyph, colored in the default style's margin color
    """
    banner = MessageBanner()
    qtbot.addWidget(banner)

    banner.set_rows([row()])

    default_style = MessageBanner._MessageBanner__DEFAULT_STYLE  # type: ignore[attr-defined]  # pylint: disable=protected-access
    styled = [label for label in banner.findChildren(QLabel) if default_style.margin_color in label.styleSheet()]
    assert len(styled) == 1
    assert styled[0].text() != ""


def test_a_severitys_configured_icon_is_used_as_the_marker(qtbot: QtBot) -> None:
    """A severity style carrying an ``icon`` renders it as the row's marker (a pixmap), not the
    fallback glyph.

    **Test steps:**

    * override the warning severity's style with a real icon
    * build a banner with one row
    * verify the marker label carries a non-null pixmap and shows no fallback glyph text
    """
    MessageBanner.SEVERITY_STYLES[MessageBannerSeverity.WARNING] = MessageBannerSeverityStyle(  # pylint: disable=unsupported-assignment-operation
        margin_color="#123456", icon=real_icon()
    )
    banner = MessageBanner()
    qtbot.addWidget(banner)

    banner.set_rows([row()])

    markers = [label for label in banner.findChildren(QLabel) if not label.pixmap().isNull()]
    assert len(markers) == 1
    assert markers[0].text() == ""


# endregion


# region per-instance styles
def test_per_instance_styles_take_precedence_over_the_class_table(qtbot: QtBot) -> None:
    """A style passed to the constructor wins over the class-wide ``SEVERITY_STYLES`` for the
    severities it names.

    **Test steps:**

    * register a class-wide warning style with one accent color
    * build a banner passing a per-instance warning style with a different accent color
    * verify the row renders with the per-instance color, not the class-wide one
    """
    MessageBanner.SEVERITY_STYLES[MessageBannerSeverity.WARNING] = MessageBannerSeverityStyle(  # pylint: disable=unsupported-assignment-operation
        margin_color="#c1a55e"
    )
    banner = MessageBanner(styles={MessageBannerSeverity.WARNING: MessageBannerSeverityStyle(margin_color="#1057ee")})
    qtbot.addWidget(banner)

    banner.set_rows([row()])

    stylesheets = " ".join(label.styleSheet() for label in banner.findChildren(QLabel))
    assert "#1057ee" in stylesheets
    assert "#c1a55e" not in stylesheets


def test_a_severity_absent_from_per_instance_styles_falls_back_to_the_class_table(qtbot: QtBot) -> None:
    """A severity the per-instance ``styles`` does not name still resolves through the class-wide
    ``SEVERITY_STYLES`` -- the per-instance table layers over, rather than replaces, the class one.

    **Test steps:**

    * register a class-wide warning style
    * build a banner whose per-instance ``styles`` names only the info severity
    * build a warning row and verify it renders with the class-wide warning color
    """
    MessageBanner.SEVERITY_STYLES[MessageBannerSeverity.WARNING] = MessageBannerSeverityStyle(  # pylint: disable=unsupported-assignment-operation
        margin_color="#c1a55e"
    )
    banner = MessageBanner(styles={MessageBannerSeverity.INFO: MessageBannerSeverityStyle(margin_color="#1057ee")})
    qtbot.addWidget(banner)

    banner.set_rows([row()])

    stylesheets = " ".join(label.styleSheet() for label in banner.findChildren(QLabel))
    assert "#c1a55e" in stylesheets


def test_two_banners_style_the_same_severity_differently(qtbot: QtBot) -> None:
    """Two banners in one process, each with its own per-instance ``styles``, render the same severity
    differently -- the isolation the class-wide table cannot provide.

    **Test steps:**

    * build two banners, each passing a different per-instance warning style
    * seed each with a warning row
    * verify each renders with its own accent color
    """
    first = MessageBanner(styles={MessageBannerSeverity.WARNING: MessageBannerSeverityStyle(margin_color="#1057ee")})
    second = MessageBanner(styles={MessageBannerSeverity.WARNING: MessageBannerSeverityStyle(margin_color="#c1a55e")})
    qtbot.addWidget(first)
    qtbot.addWidget(second)

    first.set_rows([row()])
    second.set_rows([row()])

    assert "#1057ee" in " ".join(label.styleSheet() for label in first.findChildren(QLabel))
    assert "#c1a55e" in " ".join(label.styleSheet() for label in second.findChildren(QLabel))


# endregion


# region multiple rows and rebuilding
def test_multiple_rows_stack(qtbot: QtBot) -> None:
    """Several rows all render, each with its own message.

    **Test steps:**

    * build a banner with two rows
    * verify both messages are shown
    """
    banner = MessageBanner()
    qtbot.addWidget(banner)

    banner.set_rows([row(text="First notice"), row(text="Second notice")])

    assert {"First notice", "Second notice"} <= shown_texts(banner)


def test_set_rows_replaces_the_previous_rows(qtbot: QtBot) -> None:
    """A later ``set_rows`` call discards the rows from an earlier one -- the rebuild-wholesale
    behavior a cleared lock reason (or a successful convert) relies on.

    **Test steps:**

    * seed the banner with one row, then replace it with a different one
    * verify only the new row's text remains
    """
    banner = MessageBanner()
    qtbot.addWidget(banner)
    banner.set_rows([row(text="Stale notice")])

    banner.set_rows([row(text="Fresh notice")])

    assert shown_texts(banner) == {"Fresh notice"}


class ShowRecorder(QObject):
    """Records, for every ``Show`` a watched widget receives, whether it was a top-level window then."""

    def __init__(self) -> None:
        super().__init__()
        self.shown_as_window: list[bool] = []

    @override
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802 (Qt override)
        """Record a ``Show``, and let every event through.

        :param watched: the watched widget.
        :param event: the event it is about to receive.
        :returns: always ``False``.
        """
        if event.type() == QEvent.Type.Show and isinstance(watched, QWidget):
            self.shown_as_window.append(watched.isWindow())
        return False


def test_a_row_removed_before_its_deferred_show_is_never_shown_as_a_window(qtbot: QtBot) -> None:
    """A row added while the strip is visible, then removed before the event loop runs, is never shown
    on its own as a top-level window.

    Adding a widget to a visible parent's layout queues a deferred show for it, and a removed row is
    unparented at once -- so without an explicit hide, that deferred show pops it up as a bare window:
    the flash a short-lived busy row made, replaced before its first paint.

    **Test steps:**

    * show a banner with one row, so the strip is visible
    * replace that row with one of another severity (so it is rebuilt, not reworded in place), then
      clear the strip before any event is processed
    * let the event loop run, and verify the removed row was never shown at all
    """
    banner = MessageBanner()
    qtbot.addWidget(banner)
    banner.set_rows([row(text="first")])
    banner.show()
    qtbot.waitExposed(banner)
    banner.set_rows([MessageBannerRow(MessageBannerSeverity.INFO, "second")])
    layout = banner.layout()
    assert layout is not None
    item = layout.itemAt(0)
    assert item is not None
    recorder = ShowRecorder()
    removed = item.widget()
    assert removed is not None
    removed.installEventFilter(recorder)

    banner.set_rows([])
    qtbot.wait(50)

    assert not recorder.shown_as_window


def test_an_empty_row_list_shows_nothing(qtbot: QtBot) -> None:
    """With no rows, the strip renders no content and hides itself, taking no layout space.

    **Test steps:**

    * show a banner, then seed it with a row and verify it becomes visible
    * clear it with an empty row list and verify it reports not visible, with no labels left
    """
    banner = MessageBanner()
    qtbot.addWidget(banner)
    banner.show()
    qtbot.waitExposed(banner)
    banner.set_rows([row()])
    assert banner.isVisible() is True

    banner.set_rows([])

    assert banner.isVisible() is False
    assert banner.findChildren(QLabel) == []


# endregion


# region actions and rewording
def test_a_rows_action_shows_as_a_button_that_triggers_it(qtbot: QtBot) -> None:
    """A row carrying an action shows it as a button after the message; clicking it triggers the action.

    **Test steps:**

    * build a banner with one row carrying an action
    * click its button
    * verify the action fired once
    """
    banner = MessageBanner()
    qtbot.addWidget(banner)
    action = QAction("Cancel", banner)
    fired: list[bool] = []
    action.triggered.connect(lambda: fired.append(True))

    banner.set_rows([MessageBannerRow(MessageBannerSeverity.WARNING, "Waiting", action)])

    buttons = banner.findChildren(QToolButton)
    assert len(buttons) == 1
    assert buttons[0].defaultAction() is action
    qtbot.mouseClick(buttons[0], Qt.MouseButton.LeftButton)
    assert len(fired) == 1


def test_a_row_without_an_action_shows_no_button(qtbot: QtBot) -> None:
    """A message-only row shows no button at all.

    **Test steps:**

    * build a banner with one row carrying no action and no dismiss
    * verify it holds no tool button
    """
    banner = MessageBanner()
    qtbot.addWidget(banner)

    banner.set_rows([row()])

    assert banner.findChildren(QToolButton) == []


def test_a_live_only_change_updates_the_shown_row_in_place(qtbot: QtBot) -> None:
    """Rows differing only in their live parts update the shown widgets rather than rebuild them -- so a
    countdown re-said every second never replaces the button under a press.

    **Test steps:**

    * show a row carrying an action and a live part
    * set the same row again with a new live part
    * verify the button is the very same widget, and the live line shows the new part
    """
    banner = MessageBanner()
    qtbot.addWidget(banner)
    action = QAction("Cancel", banner)
    banner.set_rows([MessageBannerRow(MessageBannerSeverity.WARNING, "Fetching again", action, live="in 5 s")])
    button = banner.findChildren(QToolButton)[0]

    banner.set_rows([MessageBannerRow(MessageBannerSeverity.WARNING, "Fetching again", action, live="in 4 s")])

    assert banner.findChildren(QToolButton) == [button]
    texts = {label.text() for label in banner.findChildren(QLabel)}
    assert "in 4 s" in texts
    assert "in 5 s" not in texts
    assert banner.rows[0].live == "in 4 s"  # pylint: disable=no-member  # astroid reads a banner row's fields as a signal's


def test_a_changed_text_rebuilds_the_row(qtbot: QtBot) -> None:
    """A row whose text changed is a new banner, with a new record: it is rebuilt.

    **Test steps:**

    * show a row carrying an action
    * set it again with a new text
    * verify the row shows the new text, on a new button
    """
    banner = MessageBanner()
    qtbot.addWidget(banner)
    action = QAction("Cancel", banner)
    banner.set_rows([MessageBannerRow(MessageBannerSeverity.WARNING, "attempt 1 of 4", action)])
    button = banner.findChildren(QToolButton)[0]

    banner.set_rows([MessageBannerRow(MessageBannerSeverity.WARNING, "attempt 2 of 4", action)])

    assert shown_texts(banner) == {"attempt 2 of 4"}
    assert banner.findChildren(QToolButton) != [button]


def test_a_different_action_rebuilds_the_row(qtbot: QtBot) -> None:
    """A row whose action is not the very same one is rebuilt, so its button is bound to the new action.

    **Test steps:**

    * show a row with one action, then the same row with another action
    * verify there is one button, bound to the second action
    """
    banner = MessageBanner()
    qtbot.addWidget(banner)
    first = QAction("Cancel", banner)
    second = QAction("Cancel", banner)
    banner.set_rows([MessageBannerRow(MessageBannerSeverity.WARNING, "Waiting", first)])

    banner.set_rows([MessageBannerRow(MessageBannerSeverity.WARNING, "Waiting", second)])

    buttons = banner.findChildren(QToolButton)
    assert len(buttons) == 1
    assert buttons[0].defaultAction() is second


# endregion
