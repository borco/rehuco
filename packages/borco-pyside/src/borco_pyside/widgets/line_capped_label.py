"""A plain-text label that wraps its text and shows at most a given number of lines of it."""

import math
from typing import Final, override

from PySide6.QtCore import QPointF, QSize, Signal
from PySide6.QtGui import QPainter, QPaintEvent, QResizeEvent, QTextLayout, QTextOption
from PySide6.QtWidgets import QSizePolicy, QWidget

LAYOUT_CHARACTERS: Final = str.maketrans({"\n": "\u2028", "\r": None, "\t": " "})
"""What the text has replaced before it is laid out: a `QTextLayout` is one paragraph and breaks at a line separator,
never at a newline, so a line break is kept as one; a carriage return goes, and a tab is one space rather than a run to
a tab stop."""


class LineCappedLabel(QWidget):
    """Wraps its text at its width, at a word boundary or anywhere, and paints at most :attr:`max_lines` of it.

    What a notice is shown with when it must never take the window: the rest of the text is not drawn, and
    :attr:`hidden_lines` says how much of it there is, so the host can say so (*... and 3 more lines*) and point at
    where the whole text is read. **It never sets a tooltip with the whole text**: a long text in a tooltip covers
    half the screen.

    It reports the height of the lines it paints through ``heightForWidth`` and its size hints, like
    :class:`WrappingLabel`, and takes whatever width its layout gives it: a long word never makes it wider, since it
    is wrapped anywhere.

    :param parent: optional Qt parent.
    """

    hidden_lines_changed = Signal(int)
    """Fires with :attr:`hidden_lines` when a new text, a new cap or a new width changes it."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.__text = ""
        self.__max_lines = 1
        self.__hidden_lines = 0
        policy = QSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    @property
    def text(self) -> str:
        """The whole text, as set."""
        return self.__text

    @text.setter
    def text(self, text: str) -> None:
        """Replace the text, re-measuring and repainting.

        :param text: the new text; line breaks in it are kept.
        """
        if text == self.__text:
            return
        self.__text = text
        self.__relayout()

    @property
    def max_lines(self) -> int:
        """How many lines are painted at most; never below 1."""
        return self.__max_lines

    @max_lines.setter
    def max_lines(self, max_lines: int) -> None:
        """Change the cap, re-measuring and repainting.

        :param max_lines: the new cap; anything below 1 is raised to 1.
        """
        max_lines = max(1, max_lines)
        if max_lines == self.__max_lines:
            return
        self.__max_lines = max_lines
        self.__relayout()

    @property
    def hidden_lines(self) -> int:
        """How many lines of the text, wrapped at the current width, are not painted."""
        return self.__hidden_lines

    @override
    def hasHeightForWidth(self) -> bool:  # noqa: N802  (Qt API name)
        return True

    @override
    def heightForWidth(self, width: int) -> int:  # noqa: N802  (Qt API name)
        if width <= 0:
            return self.fontMetrics().height()
        layout = self.__layout(width)
        shown = min(layout.lineCount(), self.__max_lines)
        return max(self.fontMetrics().height(), math.ceil(sum(layout.lineAt(row).height() for row in range(shown))))

    @override
    def sizeHint(self) -> QSize:  # noqa: N802  (Qt API name)
        return QSize(self.width(), self.heightForWidth(self.width()))

    @override
    def minimumSizeHint(self) -> QSize:  # noqa: N802  (Qt API name)
        return QSize(0, self.heightForWidth(self.width()))

    @override
    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802  (Qt API name)
        super().resizeEvent(event)
        # width-only: a height change is this widget's own hint being applied, and answering it would re-advertise
        # geometry without end (WrappingLabel's guard)
        if event.size().width() != event.oldSize().width():
            self.__update_hidden_lines()
            self.updateGeometry()

    @override
    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802  (Qt API name)
        del event
        # held in a name for as long as its lines are drawn: a line is a view of its layout
        layout = self.__layout(self.width())
        painter = QPainter(self)
        try:
            painter.setPen(self.palette().color(self.foregroundRole()))
            for row in range(min(layout.lineCount(), self.__max_lines)):
                layout.lineAt(row).draw(painter, QPointF(0, 0))
        finally:
            painter.end()

    def __relayout(self) -> None:
        """Re-measure after a change of text or cap: hidden lines, geometry, paint."""
        self.__update_hidden_lines()
        self.updateGeometry()
        self.update()

    def __update_hidden_lines(self) -> None:
        """Recount the lines not painted at the current width, telling the host when the count changes."""
        hidden = max(0, self.__layout(self.width()).lineCount() - self.__max_lines) if self.width() > 0 else 0
        if hidden == self.__hidden_lines:
            return
        self.__hidden_lines = hidden
        self.hidden_lines_changed.emit(hidden)

    def __layout(self, width: int) -> QTextLayout:
        """Lay the whole text out at ``width``.

        :param width: the width to wrap at.
        :returns: the layout, its first line at the origin.
        """
        layout = QTextLayout(self.__text.translate(LAYOUT_CHARACTERS), self.font())
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(option)
        height = 0.0
        layout.beginLayout()
        while (line := layout.createLine()).isValid():
            line.setLineWidth(max(1, width))
            line.setPosition(QPointF(0, height))
            height += line.height()
        layout.endLayout()
        return layout
