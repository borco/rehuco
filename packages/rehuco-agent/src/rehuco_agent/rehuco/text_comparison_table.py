"""Two texts compared in one scrolling table, each line beside its counterpart ([[assets#licenses]], #722)."""

import html
from collections.abc import Sequence
from typing import Final

from PySide6.QtCore import QPoint
from PySide6.QtGui import QTextCursor, QTextTable
from PySide6.QtWidgets import QTextBrowser, QWidget

from ..fields.colors import (
    ADDED_BACKGROUND,
    CHANGED_BACKGROUND,
    CHANGED_WORDS_BACKGROUND,
    REMOVED_BACKGROUND,
)
from .text_comparison import RowKind, Span, TextComparison

ROW_BACKGROUNDS: Final = {
    RowKind.CHANGED: (CHANGED_BACKGROUND, CHANGED_BACKGROUND),
    RowKind.REMOVED: (REMOVED_BACKGROUND, ""),
    RowKind.ADDED: ("", ADDED_BACKGROUND),
}
"""Each kind of row's tint, saved side then store's; a row both sides hold alike has none, and a side with no line is
left bare."""

CELL_STYLE: Final = "vertical-align: top; white-space: pre-wrap;"
"""How a cell lays out its line: from the top, its blanks kept, wrapped at the column's width."""


class TextComparisonTable(QTextBrowser):
    """Two texts compared (:class:`~rehuco_agent.rehuco.text_comparison.TextComparison`) as one table of two columns:
    the saved text's lines on the left, the store's on the right, each beside its counterpart and wrapped, so a long
    paragraph never needs a sideways scroll. A changed row is tinted with its differing words marked; a line one side
    alone holds is tinted on its side and faces a bare cell. The blank lines between paragraphs are left out
    (:meth:`~rehuco_agent.rehuco.text_comparison.TextComparison.is_blank`).

    Read-only, its text selectable. Its place is a row of the comparison (:meth:`current_row`, :meth:`show_row`), so a
    view showing the same comparison another way can take over where this one is.

    :param parent: optional Qt parent.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setOpenLinks(False)
        self.__rows: list[int] = []
        """The comparison's row each table row shows."""

    def show_comparison(self, comparison: TextComparison) -> None:
        """Show a comparison, from its first row.

        :param comparison: the two texts compared.
        """
        self.__rows = [index for index, row in enumerate(comparison.rows) if not comparison.is_blank(row)]
        cells = []
        for index in self.__rows:
            row = comparison.rows[index]
            saved_tint, store_tint = ROW_BACKGROUNDS.get(row.kind, ("", ""))
            saved = "" if row.saved_line is None else comparison.saved_lines[row.saved_line]
            store = "" if row.store_line is None else comparison.store_lines[row.store_line]
            cells.append(
                "<tr>"
                + TextComparisonTable.__cell(saved, row.saved_spans, saved_tint)
                + TextComparisonTable.__cell(store, row.store_spans, store_tint)
                + "</tr>"
            )
        self.setHtml(f'<table width="100%" cellspacing="0" cellpadding="3">{"".join(cells)}</table>')

    def current_row(self) -> int:
        """Where this view is: the row selected, or holding the cursor, while it is on screen, else the row at the top.

        :returns: the comparison's row; 0 while nothing is shown.
        """
        cursor = self.textCursor()
        cursor.setPosition(cursor.selectionStart())
        if not self.viewport().rect().intersects(self.cursorRect(cursor)):
            # the left edge is the document's margin, outside the table: ask inside the left column
            cursor = self.cursorForPosition(QPoint(self.viewport().width() // 4, 0))
        return self.__row_at(cursor)

    def show_row(self, row: int) -> None:
        """Select a row and scroll it to the top; a row left out, a blank line, takes the next one shown.

        :param row: the comparison's row.
        """
        table = self.__table()
        if table is None:
            return
        shown = next((at for at, index in enumerate(self.__rows) if index >= row), len(self.__rows) - 1)
        cursor = table.cellAt(shown, 0).firstCursorPosition()
        cursor.setPosition(table.cellAt(shown, 1).lastCursorPosition().position(), QTextCursor.MoveMode.KeepAnchor)
        self.setTextCursor(cursor)
        scroll = self.verticalScrollBar()
        scroll.setValue(scroll.value() + self.cursorRect(table.cellAt(shown, 0).firstCursorPosition()).top())

    def __table(self) -> QTextTable | None:
        """The table the comparison is shown in.

        :returns: it; ``None`` before a comparison with a row to show is.
        """
        if not self.__rows:
            return None
        return next(
            (frame for frame in self.document().rootFrame().childFrames() if isinstance(frame, QTextTable)), None
        )

    def __row_at(self, cursor: QTextCursor) -> int:
        """The comparison's row a place in the table is in.

        :param cursor: the place.
        :returns: the row; the first one when the place is in none.
        """
        table = cursor.currentTable()
        if table is None or not self.__rows:
            return self.__rows[0] if self.__rows else 0
        return self.__rows[min(table.cellAt(cursor).row(), len(self.__rows) - 1)]

    @staticmethod
    def __cell(line: str, spans: Sequence[Span], tint: str) -> str:
        """One side of a row as a table cell, its differing pieces marked.

        :param line: the line; empty for a side with none.
        :param spans: the pieces of it to mark.
        :param tint: the cell's background; empty for none.
        :returns: the cell's HTML.
        """
        pieces = []
        start = 0
        for span_start, span_end in spans:
            pieces.append(html.escape(line[start:span_start]))
            marked = html.escape(line[span_start:span_end])
            pieces.append(f'<span style="background-color: {CHANGED_WORDS_BACKGROUND}">{marked}</span>')
            start = span_end
        pieces.append(html.escape(line[start:]))
        background = f" background-color: {tint};" if tint else ""
        return f'<td width="50%" style="{CELL_STYLE}{background}">{"".join(pieces)}</td>'
