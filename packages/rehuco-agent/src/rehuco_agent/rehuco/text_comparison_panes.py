"""Two texts compared in two panes side by side, scrolled together ([[assets#licenses]], #722)."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Final

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor, QTextFormat
from PySide6.QtWidgets import QHBoxLayout, QPlainTextEdit, QSplitter, QTextEdit, QWidget

from ..fields.colors import ADDED_BACKGROUND, CHANGED_BACKGROUND, CHANGED_WORDS_BACKGROUND, REMOVED_BACKGROUND
from .text_comparison import RowKind, Span, TextComparison

SAVED_TINTS: Final = {RowKind.CHANGED: CHANGED_BACKGROUND, RowKind.REMOVED: REMOVED_BACKGROUND}
"""The tint of a saved line, by its row's kind; a line held alike has none."""

STORE_TINTS: Final = {RowKind.CHANGED: CHANGED_BACKGROUND, RowKind.ADDED: ADDED_BACKGROUND}
"""The tint of a line of the store's, by its row's kind."""


class TextComparisonPanes(QWidget):
    """Two texts compared (:class:`~rehuco_agent.rehuco.text_comparison.TextComparison`) as two read-only panes side by
    side, the saved text on the left and the store's on the right, each wrapped, each as it is. A changed line is
    tinted on both sides with its differing words marked; a line one side alone holds is tinted on its side.

    **Scrolling one pane scrolls the other** to the line facing its top line: a line both hold, else the nearest
    before it. Lines of different lengths wrap to different heights, so the two drift between those lines and line up
    again at each.

    Its place is a row of the comparison (:meth:`current_row`, :meth:`show_row`), so a view showing the same
    comparison another way can take over where this one is.

    :param parent: optional Qt parent.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.saved: Final = TextComparisonPanes.__make_pane()
        """The pane of the saved text."""
        self.store: Final = TextComparisonPanes.__make_pane()
        """The pane of the store's text."""
        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(self.saved)
        splitter.addWidget(self.store)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(splitter)
        self.__comparison = TextComparison("", "")
        self.__following = False
        """Set while one pane is scrolled to follow the other, so it does not follow back."""
        self.__placed: QPlainTextEdit = self.saved
        """The pane whose cursor the reader placed last: where :meth:`current_row` looks first."""
        self.saved.verticalScrollBar().valueChanged.connect(lambda _value: self.__follow(self.saved))
        self.store.verticalScrollBar().valueChanged.connect(lambda _value: self.__follow(self.store))
        self.saved.cursorPositionChanged.connect(lambda: self.__place(self.saved))
        self.store.cursorPositionChanged.connect(lambda: self.__place(self.store))

    def show_comparison(self, comparison: TextComparison) -> None:
        """Show a comparison, from its first line.

        :param comparison: the two texts compared.
        """
        self.__comparison = comparison
        with self.__follow_off():
            self.saved.setPlainText("\n".join(comparison.saved_lines))
            self.store.setPlainText("\n".join(comparison.store_lines))
        rows = [row for row in comparison.rows if not comparison.is_blank(row)]
        self.saved.setExtraSelections(
            TextComparisonPanes.__marks(
                self.saved, [(row.saved_line, SAVED_TINTS.get(row.kind), row.saved_spans) for row in rows]
            )
        )
        self.store.setExtraSelections(
            TextComparisonPanes.__marks(
                self.store, [(row.store_line, STORE_TINTS.get(row.kind), row.store_spans) for row in rows]
            )
        )
        self.__placed = self.saved

    def current_row(self) -> int:
        """Where this view is: the row selected, or holding the cursor, in the pane the reader last placed it in while
        it is on screen, else the row at the top of the saved text's pane.

        :returns: the comparison's row.
        """
        pane = self.__placed
        cursor = pane.textCursor()
        cursor.setPosition(cursor.selectionStart())
        if not pane.viewport().rect().intersects(pane.cursorRect(cursor)):
            pane, cursor = self.saved, self.saved.cursorForPosition(QPoint(0, 0))
        return self.__row_of(pane, cursor.blockNumber())

    def show_row(self, row: int) -> None:
        """Select a row's line in each pane that holds one, and scroll both to it.

        :param row: the comparison's row.
        """
        comparison = self.__comparison
        entry = comparison.rows[min(max(row, 0), len(comparison.rows) - 1)]
        with self.__follow_off():
            TextComparisonPanes.__select(self.saved, comparison.saved_line_of(row), whole=entry.saved_line is not None)
            TextComparisonPanes.__select(self.store, comparison.store_line_of(row), whole=entry.store_line is not None)
        self.__placed = self.saved if entry.saved_line is not None else self.store

    def __follow(self, source: QPlainTextEdit) -> None:
        """Scroll the other pane to the line facing ``source``'s top line, the part of it scrolled past too.

        :param source: the pane the reader scrolled.
        """
        if self.__following:
            return
        target = self.store if source is self.saved else self.saved
        top = source.cursorForPosition(QPoint(0, 0)).block()
        line = (
            self.__comparison.store_line_of(self.__comparison.row_of_saved_line(top.blockNumber()))
            if source is self.saved
            else self.__comparison.saved_line_of(self.__comparison.row_of_store_line(top.blockNumber()))
        )
        block = target.document().findBlockByNumber(line)
        into = min(max(source.verticalScrollBar().value() - top.firstLineNumber(), 0), max(block.lineCount() - 1, 0))
        with self.__follow_off():
            target.verticalScrollBar().setValue(block.firstLineNumber() + into)

    def __place(self, pane: QPlainTextEdit) -> None:
        """Note the pane whose cursor the reader moved.

        :param pane: the pane.
        """
        if not self.__following:
            self.__placed = pane

    def __row_of(self, pane: QPlainTextEdit, line: int) -> int:
        """The row a pane's line is in.

        :param pane: the pane.
        :param line: its line.
        :returns: the comparison's row.
        """
        comparison = self.__comparison
        return comparison.row_of_saved_line(line) if pane is self.saved else comparison.row_of_store_line(line)

    @contextmanager
    def __follow_off(self) -> Iterator[None]:
        """Let the code move the panes without either following the other, or the move counting as the reader's.

        :returns: the context.
        """
        self.__following = True
        try:
            yield
        finally:
            self.__following = False

    @staticmethod
    def __make_pane() -> QPlainTextEdit:
        """A read-only, wrapping pane whose text can be selected.

        :returns: the pane.
        """
        pane = QPlainTextEdit()
        pane.setReadOnly(True)
        pane.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        pane.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        return pane

    @staticmethod
    def __select(pane: QPlainTextEdit, line: int, *, whole: bool) -> None:
        """Put a pane's cursor on a line and scroll the line to the top.

        :param pane: the pane.
        :param line: the line.
        :param whole: whether to select the line, else only to put the cursor at its start.
        """
        block = pane.document().findBlockByNumber(line)
        cursor = QTextCursor(block)
        if whole:
            cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
        pane.setTextCursor(cursor)
        pane.verticalScrollBar().setValue(block.firstLineNumber())

    @staticmethod
    def __marks(
        pane: QPlainTextEdit, lines: list[tuple[int | None, str | None, tuple[Span, ...]]]
    ) -> list[QTextEdit.ExtraSelection]:
        """The tints of a pane's lines and the marks of their differing words.

        :param pane: the pane.
        :param lines: per row, its line on this side (``None`` for none), the line's tint (``None`` for none) and the
            pieces to mark.
        :returns: the pane's extra selections.
        """
        marks = []
        document = pane.document()
        for line, tint, spans in lines:
            if line is None or tint is None:
                continue
            block = document.findBlockByNumber(line)
            whole = QTextEdit.ExtraSelection()
            whole.cursor = QTextCursor(block)  # type: ignore[attr-defined]
            whole.format = TextComparisonPanes.__tint(tint)  # type: ignore[attr-defined]
            whole.format.setProperty(QTextFormat.Property.FullWidthSelection, True)  # type: ignore[attr-defined]
            marks.append(whole)
            for start, end in spans:
                word = QTextEdit.ExtraSelection()
                cursor = QTextCursor(block)
                cursor.setPosition(block.position() + start)
                cursor.setPosition(block.position() + end, QTextCursor.MoveMode.KeepAnchor)
                word.cursor = cursor  # type: ignore[attr-defined]
                word.format = TextComparisonPanes.__tint(CHANGED_WORDS_BACKGROUND)  # type: ignore[attr-defined]
                marks.append(word)
        return marks

    @staticmethod
    def __tint(color: str) -> QTextCharFormat:
        """A format that paints a background.

        :param color: the background, as ``#AARRGGBB``.
        :returns: the format.
        """
        text_format = QTextCharFormat()
        text_format.setBackground(QColor.fromString(color))
        return text_format
