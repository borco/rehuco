"""Tests for two texts compared in two panes, scrolled together (#722, [[assets#licenses]])."""

from PySide6.QtCore import QPoint
from PySide6.QtGui import QColor, QTextCursor, QTextFormat
from PySide6.QtWidgets import QPlainTextEdit
from pytestqt.qtbot import QtBot
from rehuco_agent.fields.colors import (
    ADDED_BACKGROUND,
    CHANGED_BACKGROUND,
    CHANGED_WORDS_BACKGROUND,
    REMOVED_BACKGROUND,
)
from rehuco_agent.rehuco.text_comparison import TextComparison
from rehuco_agent.rehuco.text_comparison_panes import TextComparisonPanes

SAVED_TEXT = "\n".join(["Gone."] * 5 + [f"Line {number} of the terms." for number in range(80)])
"""A text far taller than a pane, five lines at its top the store's lacks."""

STORE_TEXT = "\n".join(f"Line {number} of the terms." for number in range(80))
"""The store's text: :data:`SAVED_TEXT` without its first five lines."""


def show(qtbot: QtBot, saved: str, store: str) -> TextComparisonPanes:
    """Shown panes comparing two texts.

    :param qtbot: pytest-qt fixture.
    :param saved: the saved text.
    :param store: the store's text.
    :returns: the panes.
    """
    panes = TextComparisonPanes()
    qtbot.addWidget(panes)
    panes.resize(600, 200)
    panes.show()
    panes.show_comparison(TextComparison(saved, store))
    return panes


def top_line(pane: QPlainTextEdit) -> int:
    """The line at a pane's top.

    :param pane: the pane.
    :returns: the line, counted from 0.
    """
    return pane.cursorForPosition(QPoint(0, 0)).blockNumber()


def marks(pane: QPlainTextEdit) -> list[tuple[int, str, QColor, bool]]:
    """What a pane marks.

    :param pane: the pane.
    :returns: per extra selection, its line, the text it covers, its background and whether it spans the line's width.
    """
    return [
        (
            mark.cursor.blockNumber(),  # type: ignore[attr-defined]
            mark.cursor.selectedText(),  # type: ignore[attr-defined]
            mark.format.background().color(),  # type: ignore[attr-defined]
            bool(mark.format.property(QTextFormat.Property.FullWidthSelection)),  # type: ignore[attr-defined]
        )
        for mark in pane.extraSelections()
    ]


def test_each_text_is_shown_whole_its_differences_marked(qtbot: QtBot) -> None:
    """**Test steps:**

    * compare texts with a changed word, a removed line, an added line and blank lines between paragraphs
    * verify each pane holds its text as it is
    * verify the changed line is tinted on both sides with its word marked, the removed and added lines on their own
      side, and no blank line is tinted
    """
    saved = "Use it freely.\n\nOld.\n\nEnd."
    store = "Use it rarely.\n\nEnd.\n\nNew."

    panes = show(qtbot, saved, store)

    assert panes.saved.toPlainText() == saved
    assert panes.store.toPlainText() == store
    assert marks(panes.saved) == [
        (0, "", QColor.fromString(CHANGED_BACKGROUND), True),
        (0, "freely.", QColor.fromString(CHANGED_WORDS_BACKGROUND), False),
        (2, "", QColor.fromString(REMOVED_BACKGROUND), True),
    ]
    assert marks(panes.store) == [
        (0, "", QColor.fromString(CHANGED_BACKGROUND), True),
        (0, "rarely.", QColor.fromString(CHANGED_WORDS_BACKGROUND), False),
        (4, "", QColor.fromString(ADDED_BACKGROUND), True),
    ]


def test_scrolling_either_pane_brings_the_other_to_the_facing_line(qtbot: QtBot) -> None:
    """The saved text has five lines more at its top, so its line 25 faces the store's line 20.

    **Test steps:**

    * scroll the saved pane to its line 25
    * verify the store's pane is at its line 20
    * scroll the store's pane to its line 50
    * verify the saved pane is at its line 55
    """
    panes = show(qtbot, SAVED_TEXT, STORE_TEXT)

    panes.saved.verticalScrollBar().setValue(25)
    assert top_line(panes.store) == 20

    panes.store.verticalScrollBar().setValue(50)
    assert top_line(panes.saved) == 55


def test_a_line_only_the_other_side_holds_brings_this_side_to_the_line_before_it(qtbot: QtBot) -> None:
    """**Test steps:**

    * scroll the saved pane to one of the five lines the store lacks
    * verify the store's pane stays at its first line
    """
    panes = show(qtbot, SAVED_TEXT, STORE_TEXT)

    panes.saved.verticalScrollBar().setValue(3)

    assert top_line(panes.store) == 0


def test_a_row_shown_is_selected_at_the_top_of_both_panes_and_is_where_the_view_is(qtbot: QtBot) -> None:
    """**Test steps:**

    * show the row of the saved line 45, the store's line 40
    * verify each pane selects its line and holds it at its top, and the view says it is at that row
    """
    panes = show(qtbot, SAVED_TEXT, STORE_TEXT)

    panes.show_row(45)

    assert panes.saved.textCursor().selectedText() == "Line 40 of the terms."
    assert panes.store.textCursor().selectedText() == "Line 40 of the terms."
    assert (top_line(panes.saved), top_line(panes.store)) == (45, 40)
    assert panes.current_row() == 45


def test_a_row_one_side_lacks_puts_that_side_s_cursor_on_the_line_before_unselected(qtbot: QtBot) -> None:
    """**Test steps:**

    * compare texts where the store adds a line, and show its row
    * verify the store's pane selects it, the saved pane's cursor is on the line before with nothing selected
    * verify the view is at the added row, read from the store's pane
    """
    panes = show(qtbot, "a\nb", "a\nnew\nb")

    panes.show_row(1)

    assert panes.store.textCursor().selectedText() == "new"
    assert not panes.saved.textCursor().hasSelection()
    assert panes.saved.textCursor().blockNumber() == 0
    assert panes.current_row() == 1


def test_the_view_is_where_the_reader_last_put_a_cursor_while_it_is_on_screen(qtbot: QtBot) -> None:
    """**Test steps:**

    * put the cursor on the store's line 30, then scroll both panes away from it
    * verify the view is at the row at the saved pane's top
    * scroll back so the line is on screen
    * verify the view is at the cursor's row
    """
    panes = show(qtbot, SAVED_TEXT, STORE_TEXT)
    panes.store.verticalScrollBar().setValue(30)
    panes.store.setTextCursor(QTextCursor(panes.store.document().findBlockByNumber(30)))

    panes.store.verticalScrollBar().setValue(60)
    assert panes.current_row() == top_line(panes.saved) == 65

    panes.store.verticalScrollBar().setValue(29)
    assert panes.current_row() == 35
