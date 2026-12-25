"""Tests for BookmarksDropView: where a drop on a row goes, and how that is drawn (#781)."""

from typing import Final

from PySide6.QtCore import QMimeData, QModelIndex, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QDragLeaveEvent, QDragMoveEvent, QDropEvent, QPalette
from PySide6.QtWidgets import QTreeView
from pytest import fixture, mark
from pytestqt.qtbot import QtBot

from .dock_parts import DockParts, fixture_parts  # noqa: F401  # pylint: disable=unused-import
from .trees import outline

MOVE: Final = Qt.DropAction.MoveAction
BUTTON: Final = Qt.MouseButton.LeftButton
NO_KEYS: Final = Qt.KeyboardModifier.NoModifier

HELD: Final = ["anatomy", "a", ["heads", "b"]]
"""The first folder, as it starts."""


@fixture(name="shown")
def fixture_shown(qtbot: QtBot, parts: DockParts) -> DockParts:
    """The dock on screen, so its rows have places.

    :param qtbot: pytest-qt fixture.
    :param parts: the dock.
    :returns: the dock, shown.
    """
    parts.dock.show()
    qtbot.waitExposed(parts.dock)
    return parts


def dragged(parts: DockParts, *rows: int) -> QMimeData:
    """What a drag of rows of the list carries.

    :param parts: the dock.
    :param rows: the rows.
    :returns: the data.
    """
    return parts.items_view.model().mimeData([parts.item(row) for row in rows])


def point(view: QTreeView, index: QModelIndex, share: float) -> QPoint:
    """A point of a row.

    :param view: the view.
    :param index: the row.
    :param share: how far down the row, from 0 at its top to 1 at its bottom.
    :returns: the point, in the viewport.
    """
    row = view.visualRect(index)
    return QPoint(row.left() + 5, row.top() + round((row.height() - 1) * share))


def hover(view: QTreeView, data: QMimeData, at: QPoint) -> bool:
    """Move a drag over a view.

    :param view: the view.
    :param data: what is dragged.
    :param at: where, in the viewport.
    :returns: whether the view would take it there.
    """
    event = QDragMoveEvent(at, MOVE, data, BUTTON, NO_KEYS)
    view.dragMoveEvent(event)
    return event.isAccepted()


def drop(view: QTreeView, data: QMimeData, at: QPoint) -> bool:
    """Drop a drag on a view.

    :param view: the view.
    :param data: what is dragged.
    :param at: where, in the viewport.
    :returns: whether the view took it.
    """
    hover(view, data, at)
    event = QDropEvent(QPointF(at), MOVE, data, BUTTON, NO_KEYS)
    view.dropEvent(event)
    return event.isAccepted()


def color_at(view: QTreeView, at: QPoint) -> QColor:
    """What the view draws at a point.

    :param view: the view.
    :param at: the point, in the viewport.
    :returns: the color.
    """
    return view.viewport().grab().toImage().pixelColor(at)


@mark.parametrize(
    "share, expected",
    [
        (0.1, ["c", HELD, "-", "d"]),
        (0.4, ["c", HELD, "-", "d"]),
        (0.6, [HELD, "c", "-", "d"]),
        (0.9, [HELD, "c", "-", "d"]),
    ],
    ids=["top", "above-center", "below-center", "bottom"],
)
def test_a_drop_on_a_folders_row_of_the_list_goes_beside_it(
    shown: DockParts, share: float, expected: list[object]
) -> None:
    """**Test steps:**

    * drop a bookmark on a folder's row of the list, on its upper half or its lower
    * verify it went above the folder or below it, and never into it
    """
    view = shown.items_view

    assert drop(view, dragged(shown, 2), point(view, shown.item(0), share))

    assert outline(shown.store.tree) == expected


def test_a_drop_on_a_row_of_the_list_goes_above_or_below_it(shown: DockParts) -> None:
    """**Test steps:**

    * drop a bookmark on the upper half of another's row, then on the lower half of the separator's
    * verify it went above the one, then below the other
    * drop the separator on the upper half of a folder's row, and verify it went above it
    * move what is not the dock's over a row, and verify it is not taken
    """
    view = shown.items_view

    assert drop(view, dragged(shown, 3), point(view, shown.item(2), 0.3))
    assert outline(shown.store.tree) == [HELD, "-", "d", "c"]

    assert drop(view, dragged(shown, 3), point(view, shown.item(1), 0.7))
    assert outline(shown.store.tree) == [HELD, "-", "c", "d"]

    assert drop(view, dragged(shown, 1), point(view, shown.item(0), 0.4))
    assert outline(shown.store.tree) == ["-", HELD, "c", "d"]

    assert not hover(view, QMimeData(), point(view, shown.item(0), 0.5))


@mark.parametrize("share", [0.0, 0.5, 1.0], ids=["top", "middle", "bottom"])
def test_the_folders_view_takes_a_drop_into_the_whole_of_a_row(shown: DockParts, share: float) -> None:
    """**Test steps:**

    * drop a bookmark on the top, the middle or the bottom of a folder's row of the left view
    * verify it went to that folder's end
    """
    view = shown.folders_view

    assert drop(view, dragged(shown, 2), point(view, shown.folder(0), share))

    assert outline(shown.store.tree) == [["anatomy", "a", ["heads", "b"], "c"], "-", "d"]


def test_the_folders_view_takes_a_drop_on_its_top_row_and_none_off_its_rows(shown: DockParts) -> None:
    """**Test steps:**

    * move a bookmark over the space under the left view's rows, and drop it there
    * verify it is not taken and nothing moved
    * drop it on the upper edge of the top row, and verify it went to the end of the top level
    * move what is not the dock's over the top row, and verify it is not taken
    """
    view = shown.folders_view
    under = QPoint(30, view.visualRect(shown.folder(0, 0)).bottom() + 60)

    assert not hover(view, dragged(shown, 2), under)
    assert not drop(view, dragged(shown, 2), under)
    assert outline(shown.store.tree) == [HELD, "-", "c", "d"]

    assert drop(view, dragged(shown, 2), point(view, shown.folder(), 0.0))
    assert outline(shown.store.tree) == [HELD, "-", "d", "c"]

    assert not hover(view, QMimeData(), point(view, shown.folder(), 0.0))


def test_the_folders_view_takes_a_separator_as_anything_else(shown: DockParts) -> None:
    """**Test steps:**

    * drop the separator on a folder's row of the left view
    * verify it went to that folder's end
    * drop it from there on the top row, and verify it went to the end of the top level
    """
    view = shown.folders_view

    assert drop(view, dragged(shown, 1), point(view, shown.folder(0), 0.5))
    assert outline(shown.store.tree) == [["anatomy", "a", ["heads", "b"], "-"], "c", "d"]

    inside = shown.items_view.model().index(2, 0, shown.item(0))
    assert drop(view, shown.items_view.model().mimeData([inside]), point(view, shown.folder(), 0.5))
    assert outline(shown.store.tree) == [HELD, "c", "d", "-"]


def test_where_a_drop_would_go_is_drawn(shown: DockParts) -> None:
    """**Test steps:**

    * move a bookmark over the top of a folder's row of the list, and verify a line of the highlight is drawn there
      and the row is not filled
    * move it over the row's bottom and then below the rows, and verify the line is under the row, then the last one
    * leave the view, and verify nothing is drawn
    * move it over a folder's row of the left view, and verify the row is filled to the view's far edge
    """
    view, left = shown.items_view, shown.folders_view
    palette = view.palette()
    base, highlight = palette.color(QPalette.ColorRole.Base), palette.color(QPalette.ColorRole.Highlight)
    folder, last = view.visualRect(shown.item(0)), view.visualRect(shown.item(3))
    far = QPoint(view.viewport().width() - 3, folder.center().y())
    data = dragged(shown, 2)

    assert hover(view, data, point(view, shown.item(0), 0.0))
    assert color_at(view, far) == base
    assert color_at(view, QPoint(far.x(), folder.top())) == highlight

    assert hover(view, data, point(view, shown.item(0), 1.0))
    assert color_at(view, QPoint(far.x(), folder.bottom() + 1)) == highlight

    assert hover(view, data, QPoint(far.x(), last.bottom() + 40))
    assert color_at(view, QPoint(far.x(), last.bottom() + 1)) == highlight

    view.dragLeaveEvent(QDragLeaveEvent())
    assert color_at(view, QPoint(far.x(), last.bottom() + 1)) == base

    edge = QPoint(left.viewport().width() - 3, left.visualRect(shown.folder(0)).center().y())
    assert color_at(left, edge) == base
    assert hover(left, data, point(left, shown.folder(0), 0.0))
    assert color_at(left, edge) not in (base, highlight)


def test_a_drop_into_an_empty_folder_is_drawn_at_its_top(shown: DockParts) -> None:
    """**Test steps:**

    * show a folder that holds nothing, and move a bookmark over the list
    * verify the line is at the list's top
    * move the folder shown over its own row on the left, and verify nothing is taken or drawn there
    """
    shown.store.create_folder("Empty", "", 0)
    left, view = shown.folders_view, shown.items_view
    data = dragged(shown, 3)
    left.setCurrentIndex(shown.folder(0))
    assert not shown.names

    assert hover(view, data, QPoint(30, 30))
    assert color_at(view, QPoint(30, 0)) == view.palette().color(QPalette.ColorRole.Highlight)

    own = left.model().mimeData([shown.folder(0)])
    assert not hover(left, own, point(left, shown.folder(0), 0.5))
    assert not drop(left, own, point(left, shown.folder(0), 0.5))
