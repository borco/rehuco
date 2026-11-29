"""Tests for LogWidget's pinned records: the reader's Clear keeps them, ``show_pin`` brings one into view, and a pinned
row is marked."""

import logging
from collections.abc import Iterator
from typing import Any, Final, override

from borco_core.logging import LogPin
from borco_pyside.logging.log_bridge import LogBridge
from borco_pyside.logging.log_entry import LogEntry
from borco_pyside.logging.log_level_delegate import PIN_GAP, LogLevelDelegate
from borco_pyside.logging.log_metrics import TEXT_HPADDING
from borco_pyside.logging.log_model import LEVEL_COLUMN, LogModel
from borco_pyside.logging.log_widget import LogWidget
from borco_pyside.theming import Glyph
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QImage, QPainter, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QStyle, QStyleOptionViewItem, QToolBar
from pytest import fixture
from pytestqt.qtbot import QtBot

from borco_pyside_tests.logging.test_log_view import select_row
from borco_pyside_tests.logging.test_log_widget import fill, make_entry, ui, visible_messages


def pinned_entry(message: str, pin: int, serial: int) -> LogEntry:
    """Build a warning carrying a pin, the way the bridge would for a record logged with one.

    :param message: the formatted message.
    :param pin: the pin id it carries.
    :param serial: its position in the run.
    :returns: the entry.
    """
    record = logging.LogRecord("test", logging.WARNING, __file__, 1, message, None, None)
    return LogEntry(record, message, (), serial, (), pin)


@fixture
def widget(qtbot: QtBot) -> LogWidget:
    """Provide a shown widget, small enough that a long history overflows it.

    :param qtbot: pytest-qt bot.
    :returns: the widget.
    """
    log_widget = LogWidget()
    qtbot.addWidget(log_widget)
    log_widget.resize(500, 200)
    log_widget.show()
    qtbot.waitExposed(log_widget)
    return log_widget


@fixture
def bridge() -> Iterator[LogBridge]:
    """Provide a bridge with a bare formatter, closed on teardown.

    :returns: the bridge.
    """
    log_bridge = LogBridge()
    log_bridge.setFormatter(logging.Formatter("%(message)s"))
    yield log_bridge
    log_bridge.close()


def test_the_readers_clear_keeps_the_pinned_record(widget: LogWidget, qtbot: QtBot) -> None:
    """A click on the toolbar's Clear empties the surface but for the records of the notices still on screen.

    **Test steps:**

    * fill the widget with one record per band and a pinned warning, and pin it
    * click the Clear button with the mouse
    * verify only the pinned warning is left
    """
    fill(widget)
    widget.handle_log_records([pinned_entry("still on screen", 7, 10)])
    widget.model.pin(7)
    toolbar = widget.findChild(QToolBar)
    assert toolbar is not None
    button = toolbar.widgetForAction(ui(widget).clear_action)
    assert button is not None

    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    qtbot.wait(10)

    assert visible_messages(widget) == ["still on screen"]


def test_a_plain_clear_on_the_widget_empties_everything(widget: LogWidget) -> None:
    """``clear()`` with no argument -- a surface moving on to another subject -- drops the pinned records too.

    **Test steps:**

    * fill the widget with a pinned warning and pin it
    * clear the widget plainly
    * verify it shows nothing
    """
    widget.handle_log_records([pinned_entry("still on screen", 7, 0)])
    widget.model.pin(7)

    widget.clear()

    assert not visible_messages(widget)


def test_showing_a_pin_lifts_every_filter_and_selects_its_record(widget: LogWidget) -> None:
    """``show_pin`` shows every band, empties the search, stops following, and selects the pinned record in view.

    **Test steps:**

    * fill the widget with 60 plain records around a pinned warning at row 5
    * hide the warnings, search for something no record says, and follow the tail
    * show the pin
    * verify it was found, every band is shown, the search is empty, the tail is not followed
    * verify the pinned row is the one selected, and lies within the viewport
    """
    widget.handle_log_records([make_entry(logging.INFO, f"plain {serial}", serial) for serial in range(5)])
    widget.handle_log_records([pinned_entry("the notice", 7, 5)])
    widget.handle_log_records([make_entry(logging.INFO, f"plain {serial}", serial) for serial in range(6, 60)])
    widget.model.pin(7)
    controls = ui(widget)
    controls.show_warnings_action.setChecked(False)
    controls.search_edit.setText("nothing says this")
    controls.follow_tail_action.setChecked(True)

    found = widget.show_pin(7)

    assert found
    assert all(
        action.isChecked()
        for action in (
            controls.show_debugs_action,
            controls.show_infos_action,
            controls.show_warnings_action,
            controls.show_errors_action,
        )
    )
    assert controls.search_edit.text() == ""
    assert not controls.follow_tail_action.isChecked()
    view = controls.log_view
    selected = view.selectionModel().selectedRows()
    assert [index.data() for index in selected] == ["WARNING"]
    assert selected[0].row() == 5
    assert view.viewport().rect().intersects(view.visualRect(selected[0]))


def test_showing_a_pin_no_record_carries_selects_nothing(widget: LogWidget) -> None:
    """A pin whose record is not here -- not arrived, or cleared -- still lifts the filters, and selects nothing.

    **Test steps:**

    * fill the widget, select its first row, and hide the infos
    * show pin 99, which no record carries
    * verify it was not found, nothing is selected, and the infos are shown again
    """
    fill(widget)
    controls = ui(widget)
    select_row(controls.log_view, 0)
    controls.show_infos_action.setChecked(False)

    found = widget.show_pin(99)

    assert not found
    assert not controls.log_view.selectionModel().selectedRows()
    assert controls.show_infos_action.isChecked()


def test_a_record_logged_with_a_pin_is_kept_by_it(qtbot: QtBot, bridge: LogBridge) -> None:
    """End to end: a record logged with ``LogPin.stamp`` arrives carrying its pin, and the reader's Clear keeps it.

    **Test steps:**

    * attach a widget to a bridge, and pin a new pin before anything is logged
    * log a plain record and one with the pin's ``extra``, and let the bridge deliver
    * trigger the widget's Clear
    * verify only the pinned record is left, carrying the pin
    """
    widget = LogWidget()
    qtbot.addWidget(widget)
    widget.attach_to(bridge)
    logger = logging.getLogger("borco_pyside.tests.log_widget_pins")
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    logger.addHandler(bridge)
    try:
        pin = LogPin.new()
        widget.model.pin(pin)
        logger.info("plain")
        logger.warning("%s", "the notice", extra=LogPin.stamp(pin))
        qtbot.wait(10)

        ui(widget).clear_action.trigger()
    finally:
        logger.removeHandler(bridge)

    model = widget.model
    assert visible_messages(widget) == ["the notice"]
    assert model.data(model.index(0, LEVEL_COLUMN), LogModel.Roles.ENTRY).pin == pin


LOCK: Final = Glyph("\ue308", "Phosphor-Bold")
"""A mark in an icon font, as the app hands one over: its family is what tells its text from the level name's."""


def test_the_pin_glyph_reaches_the_level_delegate(qtbot: QtBot) -> None:
    """A pin glyph handed to the widget is what the level column marks a pinned row with.

    **Test steps:**

    * build a widget with a pin glyph
    * verify its view and its level delegate hold that glyph
    """
    widget = LogWidget(pin_glyph=LOCK)
    qtbot.addWidget(widget)

    delegate = ui(widget).log_view.itemDelegateForColumn(LEVEL_COLUMN)

    assert isinstance(delegate, LogLevelDelegate)
    assert delegate.pin_glyph == LOCK
    assert ui(widget).log_view.pin_glyph == LOCK


type Drawn = tuple[str, QColor, QFont, QRect]
"""One ``drawText`` the level cell made: the text, the pen's color, the font and the rect."""


class RecordingPainter(QPainter):
    """A painter that keeps what each ``drawText`` drew, and with which pen and font, then draws it.

    :param device: what to paint on.
    """

    def __init__(self, device: QImage) -> None:
        super().__init__(device)
        self.drawn: list[Drawn] = []

    @override
    def drawText(self, *args: Any) -> None:  # type: ignore[override]  # noqa: N802  (Qt API name)
        """Keep the text, the pen's color, the font and the rect, then draw.

        :param args: ``drawText``'s own arguments: a rect first and the text last, as the delegate calls it.
        """
        self.drawn.append((str(args[-1]), self.pen().color(), QFont(self.font()), QRect(args[0])))
        super().drawText(*args)


def drawn_in_level_cell(qtbot: QtBot, *, pinned: bool, selected: bool) -> list[Drawn]:
    """Paint one warning's level cell and record every text drawn in it.

    :param qtbot: pytest-qt bot, ensuring a QApplication exists.
    :param pinned: whether the row's record is pinned.
    :param selected: whether the row is painted selected.
    :returns: what was drawn, in order.
    """
    del qtbot
    model = LogModel()
    model.handle_log_records([pinned_entry("message", 7, 0)])
    if pinned:
        model.pin(7)
    delegate = LogLevelDelegate()
    delegate.pin_glyph = LOCK
    option = QStyleOptionViewItem()
    option.rect = QRect(0, 0, 100, 24)
    if selected:
        option.state |= QStyle.StateFlag.State_Selected
    image = QImage(option.rect.size(), QImage.Format.Format_ARGB32)
    painter = RecordingPainter(image)
    try:
        delegate.paint(painter, option, model.index(0, LEVEL_COLUMN))
    finally:
        painter.end()
    return painter.drawn


def level_and_mark(drawn: list[Drawn]) -> tuple[Drawn, Drawn | None]:
    """The level name drawn, and the mark drawn after it if any.

    :param drawn: what the cell drew.
    :returns: the level name's draw, and the mark's or ``None``.
    """
    level = next(draw for draw in drawn if draw[0] == "WARNING")
    mark = next((draw for draw in drawn if draw[0] == LOCK.codepoint), None)
    return level, mark


def test_an_unpinned_row_draws_no_mark(qtbot: QtBot) -> None:
    """A row whose record is not pinned has nothing after its level name.

    **Test steps:**

    * paint an unpinned warning's level cell
    * verify no mark was drawn
    """
    _, mark = level_and_mark(drawn_in_level_cell(qtbot, pinned=False, selected=False))

    assert mark is None


def test_a_pinned_row_draws_its_mark_just_after_its_level_name_in_its_own_font(qtbot: QtBot) -> None:
    """The mark is drawn right after the level name, in the glyph's font, while the name keeps the view's.

    **Test steps:**

    * paint a pinned warning's level cell
    * verify the mark starts the gap after the name's advance, in the glyph's family, and the name is not in it
    """
    level, mark = level_and_mark(drawn_in_level_cell(qtbot, pinned=True, selected=False))

    assert mark is not None
    assert mark[2].family() == "Phosphor-Bold"
    assert level[2].family() != "Phosphor-Bold"
    assert mark[3].left() == TEXT_HPADDING + QFontMetrics(level[2]).horizontalAdvance("WARNING") + PIN_GAP


def test_the_mark_takes_the_level_names_color_selected_or_not(qtbot: QtBot) -> None:
    """The mark is drawn in the pen the level name was: the text color on a plain row, the highlighted-text color on a
    selected one -- never a color of its own the selection would leave behind.

    **Test steps:**

    * paint a pinned warning's level cell, unselected and selected
    * verify each time the mark's color is the name's, and the selected one's is the highlighted-text color
    """
    for selected in (False, True):
        level, mark = level_and_mark(drawn_in_level_cell(qtbot, pinned=True, selected=selected))

        assert mark is not None
        assert mark[1] == level[1]
    assert level[1] == QGuiApplication.palette().color(QPalette.ColorRole.HighlightedText)
