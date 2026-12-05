"""Tests for two texts compared in one table, each line beside its counterpart (#722, [[assets#licenses]])."""

from PySide6.QtGui import QColor, QTextCursor, QTextTable
from pytestqt.qtbot import QtBot
from rehuco_agent.fields.colors import ADDED_BACKGROUND, CHANGED_WORDS_BACKGROUND, REMOVED_BACKGROUND
from rehuco_agent.rehuco.text_comparison import TextComparison
from rehuco_agent.rehuco.text_comparison_table import TextComparisonTable

LONG_TEXT = "\n".join(f"Line {number} of the terms." for number in range(80))
"""A text far taller than the view."""


def show(qtbot: QtBot, saved: str, store: str) -> TextComparisonTable:
    """A shown table comparing two texts.

    :param qtbot: pytest-qt fixture.
    :param saved: the saved text.
    :param store: the store's text.
    :returns: the table.
    """
    table = TextComparisonTable()
    qtbot.addWidget(table)
    table.resize(400, 200)
    table.show()
    table.show_comparison(TextComparison(saved, store))
    return table


def table_of(view: TextComparisonTable) -> QTextTable:
    """The table a view shows.

    :param view: the view.
    :returns: its table.
    """
    found = [frame for frame in view.document().rootFrame().childFrames() if isinstance(frame, QTextTable)]
    assert len(found) == 1
    return found[0]


def cell_text(table: QTextTable, row: int, column: int) -> str:
    """What a cell shows.

    :param table: the table.
    :param row: the cell's row.
    :param column: its column.
    :returns: its text.
    """
    cell = table.cellAt(row, column)
    cursor = cell.firstCursorPosition()
    cursor.setPosition(cell.lastCursorPosition().position(), QTextCursor.MoveMode.KeepAnchor)
    return cursor.selectedText()


def test_each_line_faces_its_counterpart_and_the_blanks_both_hold_are_left_out(qtbot: QtBot) -> None:
    """**Test steps:**

    * compare texts of paragraphs between blank lines, one paragraph dropped by the store and one added
    * verify one table row per paragraph, each side beside its counterpart, a side with none bare, and no blank row
    """
    view = show(qtbot, "Title\n\nOld paragraph.\n\nEnd.", "Title\n\nEnd.\n\nNew paragraph.")

    table = table_of(view)
    rows = [(cell_text(table, row, 0), cell_text(table, row, 1)) for row in range(table.rows())]
    assert rows == [
        ("Title", "Title"),
        ("Old paragraph.", ""),
        ("End.", "End."),
        ("", "New paragraph."),
    ]


def test_markup_in_a_line_is_shown_as_it_is(qtbot: QtBot) -> None:
    """A license's Markdown may hold anything that reads as HTML: it is text here.

    **Test steps:**

    * compare a line holding tags and an ampersand with a changed one
    * verify both cells show the characters as written
    """
    view = show(qtbot, "a <b>bold</b> & more", "a <i>bold</i> & more")

    table = table_of(view)
    assert cell_text(table, 0, 0) == "a <b>bold</b> & more"
    assert cell_text(table, 0, 1) == "a <i>bold</i> & more"


def test_a_line_one_side_alone_holds_is_tinted_and_a_changed_word_marked(qtbot: QtBot) -> None:
    """**Test steps:**

    * compare texts with a removed line, an added one and a line with one word changed
    * verify the removed cell's tint, the added cell's, and the mark on the changed word alone
    """
    view = show(qtbot, "Use it freely.\nGone.", "Use it rarely.\nCome.\nMore.")

    table = table_of(view)
    # rows: changed, changed (Gone/Come), added (More)
    assert table.cellAt(2, 1).format().background().color() == QColor.fromString(ADDED_BACKGROUND)
    view2 = show(qtbot, "a\nGone.", "a")
    assert table_of(view2).cellAt(1, 0).format().background().color() == QColor.fromString(REMOVED_BACKGROUND)
    word = table.cellAt(0, 1).firstCursorPosition()
    word.setPosition(word.position() + len("Use it r"))
    assert word.charFormat().background().color() == QColor.fromString(CHANGED_WORDS_BACKGROUND)
    plain = table.cellAt(0, 1).firstCursorPosition()
    plain.setPosition(plain.position() + 1)
    assert plain.charFormat().background().color() != QColor.fromString(CHANGED_WORDS_BACKGROUND)


def test_a_row_shown_is_selected_at_the_top_and_is_where_the_view_is(qtbot: QtBot) -> None:
    """**Test steps:**

    * compare a long text with itself and show a row far down
    * verify that row's cells are selected, it is at the top of the view, and the view says it is there
    """
    view = show(qtbot, LONG_TEXT, LONG_TEXT)

    view.show_row(50)

    assert view.textCursor().selectedText().startswith("Line 50 of the terms.")
    table = table_of(view)
    assert 0 <= view.cursorRect(table.cellAt(50, 0).firstCursorPosition()).top() < view.fontMetrics().height()
    assert view.current_row() == 50


def test_a_blank_row_left_out_shows_the_next_one(qtbot: QtBot) -> None:
    """**Test steps:**

    * compare texts with a blank line both hold, and show the blank line's row
    * verify the row after it is selected and the view says it is there
    """
    view = show(qtbot, "a\n\nb", "a\n\nb")

    view.show_row(1)

    assert view.textCursor().selectedText().startswith("b")
    assert view.current_row() == 2


def test_with_the_selection_scrolled_away_the_view_is_at_its_top_row(qtbot: QtBot) -> None:
    """**Test steps:**

    * select the first row of a long comparison, then scroll far below it
    * verify the view is at the row at its top, not the one selected
    """
    view = show(qtbot, LONG_TEXT, LONG_TEXT)
    view.show_row(0)

    view.show_row(60)
    view.setTextCursor(QTextCursor(table_of(view).cellAt(0, 0).firstCursorPosition()))
    scroll = view.verticalScrollBar()
    scroll.setValue(scroll.maximum())

    assert view.current_row() > 60


def test_a_view_with_nothing_shown_is_at_its_first_row_and_shows_none(qtbot: QtBot) -> None:
    """**Test steps:**

    * make a view and show a row before any comparison
    * verify nothing is selected and the view is at row 0
    """
    view = TextComparisonTable()
    qtbot.addWidget(view)

    view.show_row(3)

    assert not view.textCursor().hasSelection()
    assert view.current_row() == 0
