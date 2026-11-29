"""Tests for LogView."""

import logging

from borco_pyside.logging.log_entry import LogEntry
from borco_pyside.logging.log_filter_model import LogFilterModel
from borco_pyside.logging.log_level_band import LogLevelBand
from borco_pyside.logging.log_level_delegate import LogLevelDelegate
from borco_pyside.logging.log_link_span import LogLinkSpan
from borco_pyside.logging.log_message_delegate import LogMessageDelegate
from borco_pyside.logging.log_metrics import TEXT_HPADDING, TEXT_VPADDING
from borco_pyside.logging.log_model import LEVEL_COLUMN, MESSAGE_COLUMN, LogModel
from borco_pyside.logging.log_view import COPY_COLUMN_SEPARATOR, LOG_COMMANDS, LOG_COPY_COMMAND, LogView
from borco_pyside.shortcuts import CommandRegistry, Keymap
from borco_pyside.widgets import StringItemListModel
from PySide6.QtCore import QCoreApplication, QEvent, QItemSelectionModel, QPoint, Qt
from PySide6.QtGui import QColor, QGuiApplication, QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractItemView
from pytest import fixture
from pytestqt.qtbot import QtBot

VIEWPORT_HEIGHT = 60
"""Short enough that a few dozen wrapped rows overflow it, which is what gives the scrollbar a range
to be at the bottom of."""

ROW_COUNT = 60


def select_row(view: QAbstractItemView, row: int) -> None:
    """Select one whole row, as a plain click would.

    Through the selection model rather than ``selectRow``, which reads the keyboard modifiers of the last input event:
    an earlier test's Ctrl- or Shift-click leaves them behind in the process, and ``selectRow`` then toggles or extends
    instead of selecting.

    :param view: the view.
    :param row: the row to select.
    """
    flags = QItemSelectionModel.SelectionFlag
    view.selectionModel().setCurrentIndex(view.model().index(row, 0), flags.ClearAndSelect | flags.Rows)


# region helpers


def make_entry(serial: int, level: int = logging.INFO) -> LogEntry:
    """Build one entry the way the bridge would.

    :param serial: its position in the run, also used in the message so rows are told apart.
    :param level: the record's level.
    :returns: the entry.
    """
    message = f"record {serial}"
    record = logging.LogRecord("test", level, __file__, 1, message, None, None)
    return LogEntry(record, message, (), serial)


def fill(model: LogModel, count: int = ROW_COUNT) -> None:
    """Put enough rows in ``model`` that the view has to scroll.

    :param model: the model to fill.
    :param count: how many rows to add.
    """
    model.handle_log_records([make_entry(serial) for serial in range(count)])


# endregion


# region fixtures


@fixture
def model(qtbot: QtBot) -> LogModel:
    """Provide an empty model with room for every row these tests add.

    :param qtbot: pytest-qt bot, ensuring a QApplication exists.
    :returns: the model.
    """
    del qtbot  # only needed so a QApplication exists
    return LogModel(limit=1000)


@fixture
def view(qtbot: QtBot, model: LogModel) -> LogView:
    """Provide a shown view over that model, sized so its content overflows.

    :param qtbot: pytest-qt bot.
    :param model: the model to show.
    :returns: the view, shown and exposed.
    """
    log_view = LogView()
    log_view.setModel(model)
    qtbot.addWidget(log_view)
    log_view.resize(300, VIEWPORT_HEIGHT)
    log_view.show()
    qtbot.waitExposed(log_view)
    return log_view


# endregion


# region construction


def test_installs_a_delegate_per_column(view: LogView) -> None:
    """The level column is painted by the level delegate and the message column by the message one.

    **Test steps:**

    * Read the delegate installed for each column.
    * Assert each is the right class.
    """
    assert isinstance(view.itemDelegateForColumn(LEVEL_COLUMN), LogLevelDelegate)
    assert isinstance(view.itemDelegateForColumn(MESSAGE_COLUMN), LogMessageDelegate)


def test_band_colors_reach_the_level_delegate(view: LogView) -> None:
    """Tints set on the view are what its level delegate paints from.

    The view is where they are set because Designer constructs the promoted view with a parent and
    nothing else -- the tints cannot arrive through its constructor.

    **Test steps:**

    * Set a tint for the errors band on the view.
    * Assert the level delegate now has a tint for that band.
    """
    view.band_colors = {LogLevelBand.ERRORS: QColor("#C62828")}
    delegate = view.itemDelegateForColumn(LEVEL_COLUMN)
    assert isinstance(delegate, LogLevelDelegate)
    assert delegate.tint_for(LogLevelBand.ERRORS) is not None
    assert view.band_colors == delegate.band_colors


def test_replacing_the_model_stops_following_the_old_one(qtbot: QtBot, model: LogModel) -> None:
    """A view handed a second model no longer scrolls for rows arriving in the first.

    Without the disconnect, the abandoned model would still be able to scroll a view showing something
    else entirely.

    **Test steps:**

    * Show one model, then replace it with another.
    * Add a row to the abandoned model.
    * Assert the view still shows the second model, and did not scroll.
    """
    view = LogView()
    view.setModel(model)
    qtbot.addWidget(view)
    view.resize(300, VIEWPORT_HEIGHT)
    view.show()
    qtbot.waitExposed(view)

    replacement = LogModel(limit=1000)
    view.setModel(replacement)
    fill(model)
    qtbot.wait(10)

    assert view.model() is replacement
    assert view.verticalScrollBar().maximum() == 0


def test_detaching_the_model_leaves_the_view_showing_nothing(qtbot: QtBot, model: LogModel) -> None:
    """A view handed no model at all detaches cleanly rather than wiring up to nothing.

    **Test steps:**

    * show a model, then clear it.
    * Add rows to the abandoned model.
    * Assert the view has no model and nothing raised.
    """
    view = LogView()
    view.setModel(model)
    qtbot.addWidget(view)

    view.setModel(None)
    fill(model)
    qtbot.wait(10)

    assert view.model() is None


def test_finds_the_log_model_through_a_proxy(qtbot: QtBot, model: LogModel) -> None:
    """The view can name the model actually holding the entries, however many proxies are in between.

    **Test steps:**

    * Put the model behind a filter proxy and show it.
    * Assert the view reports the model, not the proxy.
    """
    proxy = LogFilterModel()
    proxy.setSourceModel(model)
    view = LogView()
    view.setModel(proxy)
    qtbot.addWidget(view)
    assert view.source_log_model() is model


def test_reports_no_log_model_over_something_else(qtbot: QtBot) -> None:
    """Over a model that is not a log, there is no log model to report.

    **Test steps:**

    * Show a plain string model.
    * Assert the view reports none.
    """
    model = StringItemListModel()
    view = LogView()
    view.setModel(model)
    qtbot.addWidget(view)
    assert view.source_log_model() is None


# endregion


# region following the tail


def test_starts_following(view: LogView) -> None:
    """A freshly built view follows, because a log opened during a job should show the job.

    **Test steps:**

    * Assert the view follows before anything is scrolled.
    """
    assert view.follow_tail


def test_a_new_row_scrolls_into_view_while_following(view: LogView, model: LogModel, qtbot: QtBot) -> None:
    """Records arriving during a job scroll into view, which is what the whole feature is for.

    **Test steps:**

    * Fill the model past the viewport.
    * Assert the view is at the bottom.
    """
    fill(model)
    qtbot.wait(10)
    assert view.at_tail()


def test_scrolling_up_stops_following(view: LogView, model: LogModel, qtbot: QtBot) -> None:
    """A reader who scrolls back to read something is not yanked to the bottom by the next record.

    **Test steps:**

    * Fill the model, then move the scrollbar off the bottom.
    * Assert following stopped.
    """
    fill(model)
    qtbot.wait(10)
    view.verticalScrollBar().setValue(0)
    assert not view.follow_tail


def test_a_new_row_does_not_scroll_while_not_following(view: LogView, model: LogModel, qtbot: QtBot) -> None:
    """Once the reader has scrolled away, arriving records leave the view where they left it.

    **Test steps:**

    * Fill the model and scroll to the top.
    * Add another record.
    * Assert the view is still at the top.
    """
    fill(model)
    qtbot.wait(10)
    view.verticalScrollBar().setValue(0)
    model.handle_log_records([make_entry(ROW_COUNT)])
    qtbot.wait(10)
    assert view.verticalScrollBar().value() == 0


def test_scrolling_back_to_the_bottom_resumes_following(view: LogView, model: LogModel, qtbot: QtBot) -> None:
    """Returning to the bottom is how a reader says "carry on" -- no button required.

    **Test steps:**

    * Fill the model, scroll to the top, then scroll back to the bottom.
    * Assert following resumed.
    """
    fill(model)
    qtbot.wait(10)
    scroll_bar = view.verticalScrollBar()
    scroll_bar.setValue(0)
    assert not view.follow_tail
    scroll_bar.setValue(scroll_bar.maximum())
    assert view.follow_tail


def test_turning_following_back_on_jumps_to_the_tail(view: LogView, model: LogModel, qtbot: QtBot) -> None:
    """A reader turning it on is asking to see the end of the log now, not at the next record.

    **Test steps:**

    * Fill the model and scroll to the top.
    * Set ``follow_tail``.
    * Assert the view is at the bottom.
    """
    fill(model)
    qtbot.wait(10)
    view.verticalScrollBar().setValue(0)
    view.follow_tail = True
    assert view.at_tail()


def test_reports_when_following_changes(view: LogView, model: LogModel, qtbot: QtBot) -> None:
    """The change is reported however it was decided, so a toolbar toggle can stay in step.

    **Test steps:**

    * Fill the model, then scroll away with the signal watched.
    * Assert it fired with ``False``.
    """
    fill(model)
    qtbot.wait(10)
    with qtbot.waitSignal(view.follow_tail_changed) as blocker:
        view.verticalScrollBar().setValue(0)
    assert blocker.args == [False]


def test_setting_following_to_what_it_already_is_reports_nothing(view: LogView, qtbot: QtBot) -> None:
    """A no-op setter is a no-op, so a two-way binding to a toolbar toggle cannot loop.

    **Test steps:**

    * Set ``follow_tail`` to its current value with the signal watched.
    * Assert nothing was emitted.
    """
    with qtbot.assertNotEmitted(view.follow_tail_changed):
        view.follow_tail = True


def test_resizing_re_measures_the_rows(view: LogView, model: LogModel, qtbot: QtBot) -> None:
    """A narrower column wraps onto more lines, so the rows are re-measured rather than left clipped.

    ``ResizeToContents`` alone does not re-ask on a viewport resize.

    **Test steps:**

    * Put one long message in the model and note its row height.
    * Halve the view's width.
    * Assert the row got taller.
    """
    long_message = " ".join(["a wordy message about a file that could not be read"] * 3)
    record = logging.LogRecord("test", logging.INFO, __file__, 1, long_message, None, None)
    model.handle_log_records([LogEntry(record, long_message, (), 0)])
    view.resize(400, VIEWPORT_HEIGHT)
    qtbot.wait(10)
    wide = view.rowHeight(0)

    view.resize(150, VIEWPORT_HEIGHT)
    qtbot.wait(10)

    assert view.rowHeight(0) > wide


def test_a_record_taller_than_the_viewport_is_scrolled_through(view: LogView, model: LogModel, qtbot: QtBot) -> None:
    """One record of 20,000 characters is far taller than the viewport, and every line of it can be scrolled to: the
    view scrolls by the pixel, where scrolling by the row has nowhere to go inside a single row (#709).

    **Test steps:**

    * Put one 20,000-character message in the model.
    * Assert its row is taller than the viewport, and the scrollbar's range covers what does not fit.
    """
    long_message = "x" * 20_000
    record = logging.LogRecord("test", logging.INFO, __file__, 1, long_message, None, None)
    model.handle_log_records([LogEntry(record, long_message, (), 0)])
    qtbot.wait(10)

    viewport_height = view.viewport().height()
    assert view.rowHeight(0) > viewport_height
    assert view.verticalScrollBar().maximum() == view.rowHeight(0) - viewport_height


def test_resizing_while_not_following_leaves_the_position_alone(view: LogView, model: LogModel, qtbot: QtBot) -> None:
    """A reader who scrolled back keeps their place when the window is resized.

    **Test steps:**

    * Fill the model and scroll to the top.
    * Resize the view.
    * Assert it is still at the top.
    """
    fill(model)
    qtbot.wait(10)
    view.verticalScrollBar().setValue(0)
    view.resize(250, VIEWPORT_HEIGHT)
    qtbot.wait(10)
    assert view.verticalScrollBar().value() == 0


def test_an_empty_log_counts_as_being_at_the_tail(view: LogView) -> None:
    """A log short enough to need no scrolling is at its own bottom, which is where the next record lands.

    **Test steps:**

    * Assert a view with nothing in it reports being at the tail.
    """
    assert view.at_tail()


# endregion


# region copying


def test_copies_the_selected_rows(view: LogView, model: LogModel) -> None:
    """A selected row is copied as its level and its message, tab-separated.

    **Test steps:**

    * Fill the model and select two rows.
    * Copy.
    * Assert the clipboard holds both rows, level then message.
    """
    fill(model, 3)
    select_row(view, 0)
    flags = QItemSelectionModel.SelectionFlag
    view.selectionModel().select(model.index(2, 0), flags.Select | flags.Rows)
    view.copy_selected()
    assert QGuiApplication.clipboard().text() == (
        f"INFO{COPY_COLUMN_SEPARATOR}record 0\nINFO{COPY_COLUMN_SEPARATOR}record 2"
    )


def test_copying_nothing_leaves_the_clipboard_alone(view: LogView, model: LogModel) -> None:
    """With no selection nothing is copied -- deliberately not "everything", which would silently
    replace a clipboard the reader filled elsewhere.

    **Test steps:**

    * Put known text on the clipboard.
    * Copy with nothing selected.
    * Assert the clipboard is untouched.
    """
    fill(model, 3)
    QGuiApplication.clipboard().setText("something the reader put there")
    view.copy_selected()
    assert QGuiApplication.clipboard().text() == "something the reader put there"


def test_the_copy_shortcut_copies_the_selection(view: LogView, model: LogModel, qtbot: QtBot) -> None:
    """The platform's copy shortcut works on the view itself, with no action for a host to add.

    **Test steps:**

    * Fill the model, select a row, and press the copy shortcut.
    * Assert the clipboard holds that row.
    """
    fill(model, 3)
    QGuiApplication.clipboard().clear()
    select_row(view, 1)
    qtbot.keyClick(view, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    assert QGuiApplication.clipboard().text() == f"INFO{COPY_COLUMN_SEPARATOR}record 1"


def test_an_installed_registry_rekeys_copy(qtbot: QtBot) -> None:
    """A host keeping a keymap rebinds the view's copy key; the scope stays the view's own subtree.

    **Test steps:**

    * Install a registry holding the log commands, overriding copy to Ctrl+Shift+C.
    * Build a view.
    * Assert its copy action carries the override, subtree-scoped.
    """
    registry = CommandRegistry()
    registry.register(*LOG_COMMANDS)
    keymap = Keymap()
    keymap.set_keys(LOG_COPY_COMMAND, [QKeySequence("Ctrl+Shift+C")])
    registry.set_keymap(keymap)
    registry.install()

    view = LogView()
    qtbot.addWidget(view)

    assert view.copy_action.shortcuts() == [QKeySequence("Ctrl+Shift+C")]
    assert view.copy_action.shortcutContext() == Qt.ShortcutContext.WidgetWithChildrenShortcut


def test_the_context_menu_offers_copy(view: LogView, model: LogModel) -> None:
    """Copying has a visible affordance -- a right-click menu -- not just a shortcut to know about.

    **Test steps:**

    * Assert the view's context menu is its own actions, and the copy action is among them.
    * Assert triggering that action copies the selection.
    """
    fill(model, 3)
    select_row(view, 1)
    QGuiApplication.clipboard().clear()

    assert view.contextMenuPolicy() == Qt.ContextMenuPolicy.ActionsContextMenu
    assert view.copy_action in view.actions()
    view.copy_action.trigger()
    assert QGuiApplication.clipboard().text() == f"INFO{COPY_COLUMN_SEPARATOR}record 1"


def test_another_key_is_left_to_the_base_view(view: LogView, model: LogModel, qtbot: QtBot) -> None:
    """Every other key still does what a table view does with it.

    **Test steps:**

    * Fill the model, select the first row, and press Down.
    * Assert the selection moved.
    """
    fill(model, 3)
    select_row(view, 0)
    qtbot.keyClick(view, Qt.Key.Key_Down)
    assert view.currentIndex().row() == 1


# endregion


# region links

LINKED_MESSAGE = "Pack - https://store.example/pack: added"
TITLE_SPAN = LogLinkSpan(0, 4, "record")
URL_SPAN = LogLinkSpan(7, 33, "page")


LINKED_VIEW_WIDTH = 600
"""Wide enough for :data:`LINKED_MESSAGE` on one line beside the vertical scroll bar, so :func:`message_point`'s first
line holds every character it is asked for."""


def add_linked_row(view: LogView, model: LogModel) -> None:
    """Widen ``view`` to :data:`LINKED_VIEW_WIDTH` and put one record with a title link and an address link in
    ``model``.

    :param view: the view showing ``model``.
    :param model: the model.
    """
    view.resize(LINKED_VIEW_WIDTH, VIEWPORT_HEIGHT)
    record = logging.LogRecord("test", logging.INFO, __file__, 1, LINKED_MESSAGE, None, None)
    model.handle_log_records([LogEntry(record, LINKED_MESSAGE, (), 0, (TITLE_SPAN, URL_SPAN))])


def message_point(view: LogView, characters: int) -> QPoint:
    """The viewport point just inside the character at an offset of the first row's message, on its first line.

    :param view: the view.
    :param characters: how many characters of the message lie before the point.
    :returns: the point.
    """
    rect = view.visualRect(view.model().index(0, MESSAGE_COLUMN))
    advance = view.fontMetrics().horizontalAdvance(LINKED_MESSAGE[:characters])
    return QPoint(rect.left() + TEXT_HPADDING + advance + 2, rect.top() + TEXT_VPADDING + 3)


def test_a_click_on_a_link_reports_its_target(view: LogView, model: LogModel) -> None:
    """A press and release on the same link report that link's target, once.

    **Test steps:**

    * Show a row with a title link and an address link.
    * Click the title, then the address, with real mouse input.
    * Assert the targets reported, in order.
    """
    add_linked_row(view, model)
    reported: list[object] = []
    view.link_activated.connect(reported.append)

    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, message_point(view, 0))
    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, message_point(view, 9))

    assert reported == ["record", "page"]


def test_a_click_off_a_link_reports_nothing_and_still_selects(view: LogView, model: LogModel) -> None:
    """Plain text, the level column and the empty space beside the text are not links, and the row is selected.

    **Test steps:**

    * Click the dash between the links, the level cell, and the space far right of the text.
    * Assert nothing was reported and the row is selected.
    """
    add_linked_row(view, model)
    reported: list[object] = []
    view.link_activated.connect(reported.append)
    level_rect = view.visualRect(model.index(0, LEVEL_COLUMN))
    message_rect = view.visualRect(model.index(0, MESSAGE_COLUMN))

    for point in (
        message_point(view, 5),
        level_rect.center(),
        QPoint(message_rect.right() - 2, message_rect.top() + TEXT_VPADDING + 3),
    ):
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)

    assert not reported
    assert view.selectionModel().selectedRows()


def test_a_click_on_a_link_selects_its_row(view: LogView, model: LogModel) -> None:
    """Clicking a link is also a click on the row, as ever.

    **Test steps:**

    * Click the title link.
    * Assert its row is selected.
    """
    add_linked_row(view, model)

    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, message_point(view, 0))

    assert [index.row() for index in view.selectionModel().selectedRows()] == [0]


def test_a_click_with_ctrl_or_shift_held_selects_and_reports_nothing(view: LogView, model: LogModel) -> None:
    """A modified click is the selection gesture it is anywhere on the row, on a link too: on a scan's line nearly all
    the text is link, and picking rows to copy must open none of them.

    **Test steps:**

    * Show two linked rows, and click the first's title plainly.
    * Ctrl+click the second row's title, then Shift+click the first's.
    * Assert only the plain click was reported, and both rows are selected.
    """
    add_linked_row(view, model)
    add_linked_row(view, model)
    reported: list[object] = []
    view.link_activated.connect(reported.append)
    second = message_point(view, 0) + QPoint(0, view.rowHeight(0))

    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, message_point(view, 0))
    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier, second)
    QTest.mouseClick(
        view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, message_point(view, 0)
    )

    assert reported == ["record"]
    assert sorted(index.row() for index in view.selectionModel().selectedRows()) == [0, 1]


def test_a_press_dragged_off_its_link_and_back_reports_nothing(view: LogView, model: LogModel) -> None:
    """A press that leaves its link is a drag to select rows, and stays one when it comes back to where it began.

    **Test steps:**

    * Press on a title, move down onto the next row's plain text, move back onto the title and release.
    * Assert nothing was reported.
    * Press, move within the same title and release, and assert that one is reported: a hand is never still.
    """
    add_linked_row(view, model)
    add_linked_row(view, model)
    reported: list[object] = []
    view.link_activated.connect(reported.append)
    viewport = view.viewport()
    title, none = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier

    QTest.mousePress(viewport, title, none, message_point(view, 0))
    QTest.mouseMove(viewport, message_point(view, 5) + QPoint(0, view.rowHeight(0)))
    QTest.mouseMove(viewport, message_point(view, 0))
    QTest.mouseRelease(viewport, title, none, message_point(view, 0))

    assert not reported

    QTest.mousePress(viewport, title, none, message_point(view, 0))
    QTest.mouseMove(viewport, message_point(view, 1))
    QTest.mouseRelease(viewport, title, none, message_point(view, 1))

    assert reported == ["record"]


def test_a_press_on_one_link_released_on_another_reports_nothing(view: LogView, model: LogModel) -> None:
    """A press that is dragged to somewhere else is a selection gesture, not a click on either link.

    **Test steps:**

    * Press on the title, move to the address and release.
    * Assert nothing was reported; likewise for a press on a link released on plain text.
    """
    add_linked_row(view, model)
    reported: list[object] = []
    view.link_activated.connect(reported.append)
    viewport = view.viewport()

    for released_at in (message_point(view, 9), message_point(view, 5)):
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, message_point(view, 0))
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, released_at)

    assert not reported


def test_only_the_left_button_activates_a_link(view: LogView, model: LogModel) -> None:
    """A right-click opens the context menu and nothing else.

    **Test steps:**

    * Right-click the title link, then middle-click it.
    * Assert nothing was reported.
    """
    add_linked_row(view, model)
    reported: list[object] = []
    view.link_activated.connect(reported.append)

    for button in (Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton):
        QTest.mouseClick(view.viewport(), button, Qt.KeyboardModifier.NoModifier, message_point(view, 0))

    assert not reported


def test_the_pointer_is_a_hand_over_a_link_only(view: LogView, model: LogModel) -> None:
    """The hand shows over a link and goes back to the arrow over plain text and when the pointer leaves.

    **Test steps:**

    * Move the pointer over the title, then over the dash, then over the address.
    * Assert the viewport's cursor shape after each; then leave the view and assert it is the arrow.
    """
    add_linked_row(view, model)
    viewport = view.viewport()

    def shape_at(characters: int) -> Qt.CursorShape:
        QTest.mouseMove(viewport, message_point(view, characters))
        return viewport.cursor().shape()

    assert shape_at(0) == Qt.CursorShape.PointingHandCursor
    assert shape_at(5) == Qt.CursorShape.ArrowCursor
    assert shape_at(9) == Qt.CursorShape.PointingHandCursor

    QCoreApplication.sendEvent(view, QEvent(QEvent.Type.Leave))
    assert viewport.cursor().shape() == Qt.CursorShape.ArrowCursor


def test_copying_a_linked_row_copies_plain_text(view: LogView, model: LogModel) -> None:
    """Links are data beside the message: a copied line reads as the plain text it always was.

    **Test steps:**

    * Select a linked row and copy it.
    * Assert the clipboard holds the level, a tab and the message, with nothing else.
    """
    add_linked_row(view, model)
    select_row(view, 0)

    view.copy_selected()

    assert QGuiApplication.clipboard().text() == f"INFO{COPY_COLUMN_SEPARATOR}{LINKED_MESSAGE}"


# endregion
