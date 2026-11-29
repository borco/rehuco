"""Tests for LoggedBanner: every banner a log record, written as it appears, pinned while it stands, opened by a
double-click, dismissed through its owner (#709)."""

import logging
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import Mock

from borco_core.logging import LogPin
from borco_pyside.logging import LogBridge, LogModel, LogWidget
from borco_pyside.widgets import MessageBanner, MessageBannerSeverity
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QVBoxLayout, QWidget
from pytest import fixture
from pytestqt.qtbot import QtBot
from rehuco_agent.logged_banner import LOG, LoggedBanner, Notice
from rehuco_agent.settings.logs_settings import shared_logs_settings

SCOPE = Path("/fake/scoped.rehu")
LONG_TEXT = " ".join(f"word{index:05d}" for index in range(2000))[:20000]


class Strip:
    """A shown window holding a strip and the log surface its records go to, over a bridge of its own.

    :param qtbot: pytest-qt bot.
    :param bridge: the bridge the banner's logger feeds.
    """

    def __init__(self, qtbot: QtBot, bridge: LogBridge) -> None:
        self.window = QWidget()
        qtbot.addWidget(self.window)
        layout = QVBoxLayout(self.window)
        self.banner = MessageBanner()
        layout.addWidget(self.banner)
        self.log_widget = LogWidget()
        layout.addWidget(self.log_widget, 1)
        self.log_widget.attach_to(bridge)
        self.reveal = Mock()
        self.logged = LoggedBanner(self.banner, lambda: self.log_widget, self.reveal, lambda: SCOPE)
        self.window.resize(700, 500)
        self.window.show()
        qtbot.waitExposed(self.window)

    @property
    def model(self) -> LogModel:
        """The log surface's history."""
        return self.log_widget.model

    def messages(self) -> list[str]:
        """Every message the log surface holds, oldest first.

        :returns: the messages.
        """
        model = self.model
        return [model.data(model.index(row, 0), LogModel.Roles.ENTRY).message for row in range(model.rowCount())]


@fixture
def bridge() -> Iterator[LogBridge]:
    """Provide a bridge on the banner's own logger, at every level, all undone on teardown.

    :returns: the bridge.
    """
    log_bridge = LogBridge()
    log_bridge.setFormatter(logging.Formatter("%(message)s"))
    level = LOG.level
    LOG.addHandler(log_bridge)
    LOG.setLevel(logging.DEBUG)
    yield log_bridge
    LOG.setLevel(level)
    LOG.removeHandler(log_bridge)
    log_bridge.close()


@fixture
def strip(qtbot: QtBot, bridge: LogBridge) -> Strip:
    """Provide a shown strip over a log surface.

    :param qtbot: pytest-qt bot.
    :param bridge: the bridge feeding the surface.
    :returns: the strip.
    """
    return Strip(qtbot, bridge)


def row_widget(banner: MessageBanner, index: int = 0) -> MessageBanner.RowWidget:
    """A banner on screen, top to bottom.

    :param banner: the strip.
    :param index: which banner.
    :returns: its row widget.
    """
    return sorted(banner.findChildren(MessageBanner.RowWidget), key=lambda widget: widget.y())[index]


# region records


def test_a_banner_is_written_once_as_it_appears_at_its_severity(strip: Strip, qtbot: QtBot) -> None:
    """Each banner's text is written to the log when it first shows, at its severity's level, and not again while it
    stands.

    **Test steps:**

    * show an error and an info banner, then show them again
    * verify the log holds each text once, at ERROR and INFO
    """
    notices = [
        Notice(MessageBannerSeverity.ERROR, "Could not rename it."),
        Notice(MessageBannerSeverity.INFO, "Saving…"),
    ]

    strip.logged.show(notices)
    strip.logged.show(notices)
    qtbot.wait(10)

    model = strip.model
    levels = [model.data(model.index(row, 0), LogModel.Roles.ENTRY).record.levelno for row in range(model.rowCount())]
    assert strip.messages() == ["Could not rename it.", "Saving…"]
    assert levels == [logging.ERROR, logging.INFO]


def test_a_record_carries_the_owners_scope_and_its_banners_pin(strip: Strip, qtbot: QtBot) -> None:
    """A banner's record is about what its owner is about, and carries the pin its banner shows.

    **Test steps:**

    * show one banner
    * verify its record carries the scope, and the pin of the banner shown
    """
    strip.logged.show([Notice(MessageBannerSeverity.WARNING, "Locked.")])
    qtbot.wait(10)

    entry = strip.model.data(strip.model.index(0, 0), LogModel.Roles.ENTRY)
    assert SCOPE in entry.scopes
    assert entry.pin is not None
    assert entry.pin == strip.banner.rows[0].pin  # pylint: disable=no-member  # astroid reads a row's field as a signal's


def test_a_live_part_is_never_written(strip: Strip, qtbot: QtBot) -> None:
    """A countdown re-said each second writes nothing: the live part is not the banner's text.

    **Test steps:**

    * show a banner with a live part, then the same with three other live parts
    * verify one record, saying the text alone
    """
    for seconds in (12, 11, 10, 9):
        strip.logged.show([Notice(MessageBannerSeverity.WARNING, "Fetching again", live=f"in {seconds} s")])
    qtbot.wait(10)

    assert strip.messages() == ["Fetching again"]
    assert strip.banner.rows[0].live == "in 9 s"  # pylint: disable=no-member  # astroid reads a row's field as a signal's


def test_a_changed_text_is_a_new_record_and_moves_the_pin(strip: Strip, qtbot: QtBot) -> None:
    """A banner whose text changed is a new banner: a new record, pinned, and the old one let go.

    **Test steps:**

    * show a banner, then one with another text in its place
    * clear the log as the reader does, keeping pinned records
    * verify only the new record is left, pinned, and the banner shows its pin
    """
    strip.logged.show([Notice(MessageBannerSeverity.WARNING, "attempt 1 of 4")])
    strip.logged.show([Notice(MessageBannerSeverity.WARNING, "attempt 2 of 4")])
    qtbot.wait(10)

    strip.log_widget.clear(skip_pinned=True)

    assert strip.messages() == ["attempt 2 of 4"]
    pin = strip.banner.rows[0].pin  # pylint: disable=no-member  # astroid reads a row's field as a signal's
    row = strip.model.row_for_pin(pin or -1)
    assert row == 0


def test_a_banner_gone_lets_its_record_go(strip: Strip, qtbot: QtBot) -> None:
    """A record is kept only while its banner stands: the reader's next Clear takes it once the banner went.

    **Test steps:**

    * show a banner, then nothing
    * clear the log keeping pinned records
    * verify nothing is left
    """
    strip.logged.show([Notice(MessageBannerSeverity.WARNING, "Locked.")])
    qtbot.wait(10)
    strip.logged.show([])

    strip.log_widget.clear(skip_pinned=True)

    assert strip.messages() == []


# endregion


# region the reader


def test_a_double_click_opens_the_log_at_the_banners_record(strip: Strip, qtbot: QtBot) -> None:
    """A double-click on a short banner and on an elided one each reveals the log, lifts its filters, stops following
    and selects that banner's record.

    **Test steps:**

    * fill the log with plain records, then show a short and a 20,000-character banner
    * hide the warnings in the log and search for nothing
    * double-click each banner's text with the mouse
    * verify the log was revealed each time, the filters lifted, and the banner's record selected
    """
    for index in range(30):
        logging.getLogger("rehuco_agent.logged_banner").info("plain %d", index)
    strip.logged.show(
        [Notice(MessageBannerSeverity.WARNING, "Short."), Notice(MessageBannerSeverity.WARNING, LONG_TEXT)]
    )
    qtbot.wait(10)
    log_ui = strip.log_widget._LogWidget__ui  # type: ignore[attr-defined]  # pylint: disable=protected-access

    for index, text in ((0, "Short."), (1, LONG_TEXT)):
        log_ui.show_warnings_action.setChecked(False)
        log_ui.search_edit.setText("nothing says this")
        target = row_widget(strip.banner, index).text_label
        QTest.mouseDClick(target, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(4, 4))

        selected = log_ui.log_view.selectionModel().selectedRows()
        assert [index.data(LogModel.Roles.ENTRY).message for index in selected] == [text]
        assert log_ui.show_warnings_action.isChecked()
        assert log_ui.search_edit.text() == ""
        assert not log_ui.follow_tail_action.isChecked()
    assert strip.reveal.call_count == 2


def test_the_dismiss_button_hands_the_banner_to_its_owner(strip: Strip) -> None:
    """A click on an outcome's ``[x]`` calls the dismiss its owner gave; a condition has no ``[x]``.

    **Test steps:**

    * show an outcome with a dismiss and a condition without
    * click the outcome's dismiss button with the mouse
    * verify the owner's dismiss was called once, and the condition has no button
    """
    dismiss = Mock()
    strip.logged.show(
        [
            Notice(MessageBannerSeverity.ERROR, "Could not rename it.", dismiss=dismiss),
            Notice(MessageBannerSeverity.WARNING, "Locked."),
        ]
    )
    button = row_widget(strip.banner, 0).dismiss_button
    assert button is not None

    QTest.mouseClick(button, Qt.MouseButton.LeftButton)

    dismiss.assert_called_once_with()
    assert row_widget(strip.banner, 1).dismiss_button is None


def test_the_strip_follows_the_banner_lines_setting(strip: Strip) -> None:
    """A strip takes the configured number of lines at once, and again on every change of the setting.

    **Test steps:**

    * verify the strip's cap is the setting's
    * change the setting
    * verify the strip's cap followed
    """
    settings = shared_logs_settings()
    assert strip.banner.max_lines == settings.banner_lines

    settings.banner_lines = 5

    assert strip.banner.max_lines == 5


def test_a_strip_with_no_log_still_writes_its_records(qtbot: QtBot, bridge: LogBridge) -> None:
    """With no log surface to pin in -- the window's, before it exists -- a banner's record is still written.

    **Test steps:**

    * build a strip whose log surface is ``None``, and a surface on the same bridge to read it with
    * show a banner
    * verify the record was written, with a pin
    """
    banner = MessageBanner()
    qtbot.addWidget(banner)
    reader = LogWidget()
    qtbot.addWidget(reader)
    reader.attach_to(bridge)
    logged = LoggedBanner(banner, lambda: None, Mock())

    logged.show([Notice(MessageBannerSeverity.WARNING, "Locked.")])
    qtbot.wait(10)

    entry = reader.model.data(reader.model.index(0, 0), LogModel.Roles.ENTRY)
    assert entry.message == "Locked."
    assert entry.pin is not None
    assert LogPin.of(entry.record) == entry.pin


def test_a_double_click_with_no_log_only_asks_to_reveal_it(qtbot: QtBot) -> None:
    """With no log surface -- the window's, before it exists -- a double-click still asks for the log, and selects
    nothing anywhere.

    **Test steps:**

    * show a strip whose log surface is ``None``, holding one banner
    * double-click the banner's text with the mouse
    * verify the reveal was asked for once
    """
    banner = MessageBanner()
    qtbot.addWidget(banner)
    reveal = Mock()
    logged = LoggedBanner(banner, lambda: None, reveal)
    logged.show([Notice(MessageBannerSeverity.WARNING, "Locked.")])
    banner.show()
    qtbot.waitExposed(banner)

    QTest.mouseDClick(
        row_widget(banner).text_label, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(4, 4)
    )

    reveal.assert_called_once_with()


def test_a_forgotten_banner_is_written_again(qtbot: QtBot, strip: Strip) -> None:
    """Once the strip forgets its banners -- its log emptied for another subject -- a banner standing on is written
    again, and pinned anew, with or without a log to unpin from.

    **Test steps:**

    * show a banner, then forget, then show it again
    * do the same on a strip with no log surface
    * verify the log holds the banner's text twice, and the banner shown carries the second record's pin
    """
    notice = Notice(MessageBannerSeverity.WARNING, "Locked.")
    strip.logged.show([notice])
    strip.logged.forget()
    strip.logged.show([notice])
    unlogged = LoggedBanner(MessageBanner(strip.window), lambda: None, Mock())
    unlogged.show([notice])
    unlogged.forget()
    qtbot.wait(10)

    model = strip.model
    assert strip.messages().count("Locked.") >= 2
    pin = strip.banner.rows[0].pin  # pylint: disable=no-member  # astroid reads a row's field as a signal's
    assert pin is not None
    assert model.data(model.index(model.row_for_pin(pin) or 0, 0), LogModel.Roles.PINNED)


# endregion
