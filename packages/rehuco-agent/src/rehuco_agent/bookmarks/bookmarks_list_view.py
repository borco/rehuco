"""The list of a folder's items in the Bookmarks dock ([[plugins#bookmarks]], #781)."""

from typing import override

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, QRect
from PySide6.QtGui import QPainter, QPalette
from PySide6.QtWidgets import QStyleOptionViewItem
from rehuco_core.bookmarks import ItemKind

from .bookmarks_drop_view import BookmarksDropView
from .bookmarks_tree_model import KIND_ROLE


class BookmarksListView(BookmarksDropView):
    """A :class:`~.bookmarks_drop_view.BookmarksDropView` that draws a separator as one line across the row, which no
    column's delegate could.
    """

    @override
    def drawRow(  # noqa: N802  (Qt API name)
        self, painter: QPainter, options: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> None:
        if index.data(KIND_ROLE) != ItemKind.SEPARATOR:
            super().drawRow(painter, options, index)
            return
        row = QRect(0, options.rect.top(), self.viewport().width(), options.rect.height())
        palette = self.palette()
        role = QPalette.ColorRole.PlaceholderText
        if self.selectionModel().isSelected(index):
            painter.fillRect(row, palette.highlight())
            role = QPalette.ColorRole.HighlightedText
        painter.fillRect(QRect(row.left(), row.center().y(), row.width(), 1), palette.color(role))
