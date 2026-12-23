"""A tree view that says plainly where a dragged bookmark would go ([[plugins#bookmarks]], #781)."""

from enum import Enum, auto
from typing import Final, override

from borco_pyside.widgets import BandTreeView
from PySide6.QtCore import QModelIndex, QPersistentModelIndex, QPoint, QPointF, QRect
from PySide6.QtGui import QColor, QDragLeaveEvent, QDragMoveEvent, QDropEvent, QPainter, QPaintEvent, QPalette
from PySide6.QtWidgets import QWidget

LINE_WIDTH: Final = 3
"""How thick the line is where a drop goes between two rows, in pixels."""

BAND_ALPHA: Final = 90
"""How much of the highlight fills the folder a drop goes into, of 255."""


class DropPlace(Enum):
    """Where a drop goes, by the row it is over."""

    ABOVE = auto()
    INSIDE = auto()
    BELOW = auto()
    END = auto()
    """After the last row: the drop is over no row."""


class BookmarksDropView(BandTreeView):
    """A :class:`~borco_pyside.widgets.BandTreeView` whose drops are hard to get wrong.

    **A drop only puts things in order**: it goes above the row it is over or below it, by the half it is on, and
    below the last row from the space under the rows. The base view takes nearly every drop on a folder's row into the
    folder, which is easy to do by accident and hard to see happening.

    **After** :meth:`take_drops_into_folders` **a drop only moves things into a folder**: the whole of a row takes it,
    to the folder's end, and nothing is taken off the rows. That is for a view of folders alone, where an order would be
    one among rows it does not show.

    **Where the drop goes is drawn**: a folder that would take it is filled across the view, and a place between rows is
    a thick line.

    :param parent: optional Qt parent.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.__target: tuple[QPersistentModelIndex, DropPlace] | None = None
        """The row a drop would go by and where, while one the view takes is over it."""
        self.__takes_into_folders = False
        """Whether a drop goes into the row it is over, not beside it."""

    def take_drops_into_folders(self) -> None:
        """Take every drop into the row it is over, which is for a view that shows folders alone."""
        self.__takes_into_folders = True

    @override
    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # noqa: N802  (Qt API name)
        if self.__is_refused(event):
            self.__show_target(None)
            event.ignore()
            return
        index, place, position = self.__place_at(event)
        moved = QDragMoveEvent(
            position, event.possibleActions(), event.mimeData(), event.buttons(), event.modifiers(), event.type()
        )
        moved.setDropAction(event.dropAction())
        super().dragMoveEvent(moved)
        event.setDropAction(moved.dropAction())
        event.setAccepted(moved.isAccepted())
        self.__show_target((QPersistentModelIndex(index), place) if moved.isAccepted() else None)

    @override
    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:  # noqa: N802  (Qt API name)
        self.__show_target(None)
        super().dragLeaveEvent(event)

    @override
    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802  (Qt API name)
        self.__show_target(None)
        if self.__is_refused(event):
            event.ignore()
            return
        _index, _place, position = self.__place_at(event)
        dropped = QDropEvent(
            QPointF(position), event.possibleActions(), event.mimeData(), event.buttons(), event.modifiers()
        )
        dropped.setDropAction(event.dropAction())
        super().dropEvent(dropped)
        event.setDropAction(dropped.dropAction())
        event.setAccepted(dropped.isAccepted())

    @override
    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802  (Qt API name)
        super().paintEvent(event)
        if self.__target is None:
            return
        index, place = self.__target
        width = self.viewport().width()
        color = self.palette().color(QPalette.ColorRole.Highlight)
        painter = QPainter(self.viewport())
        try:
            if place is DropPlace.INSIDE:
                row = self.visualRect(index)
                band = QColor(color)
                band.setAlpha(BAND_ALPHA)
                painter.fillRect(QRect(0, row.top(), width, row.height()), band)
                return
            if place is DropPlace.END:
                last = self.model().index(self.model().rowCount(self.rootIndex()) - 1, 0, self.rootIndex())
                left, y = 0, self.visualRect(last).bottom() + 1 if last.isValid() else 0
            else:
                row = self.visualRect(index.sibling(index.row(), 0))
                left, y = row.left(), row.top() if place is DropPlace.ABOVE else row.bottom() + 1
            painter.fillRect(QRect(left, max(y - LINE_WIDTH // 2, 0), width - left, LINE_WIDTH), color)
        finally:
            painter.end()

    def __is_refused(self, event: QDropEvent) -> bool:
        """Whether a drag is where the view takes none.

        :param event: the drag's move or drop.
        :returns: whether the view takes drops into folders, and this one is over no row.
        """
        return self.__takes_into_folders and not self.indexAt(event.position().toPoint()).isValid()

    def __place_at(self, event: QDropEvent) -> tuple[QModelIndex, DropPlace, QPoint]:
        """Where a drag is by this view's rule, and the point that makes the base view agree.

        :param event: the drag's move or drop.
        :returns: the row it is over, invalid for none; where the drop goes by it; and a point of that row the base
            view reads as the same place.
        """
        position = event.position().toPoint()
        index = self.indexAt(position)
        if not index.isValid():
            return index, DropPlace.END, position
        row = self.visualRect(index)
        if self.__takes_into_folders:
            return index, DropPlace.INSIDE, QPoint(position.x(), row.center().y())
        if 2 * (position.y() - row.top()) < row.height():
            return index, DropPlace.ABOVE, QPoint(position.x(), row.top())
        return index, DropPlace.BELOW, QPoint(position.x(), row.bottom())

    def __show_target(self, target: tuple[QPersistentModelIndex, DropPlace] | None) -> None:
        """Draw where a drop would go, or stop drawing it.

        :param target: the row and the place by it; ``None`` for no drop.
        """
        if target != self.__target:
            self.__target = target
            self.viewport().update()
