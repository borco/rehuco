"""Tests for BookmarkDrag: dragging the entries of the Bookmarks menu and toolbar, where a drop goes, and what stays
open (#784)."""

import json
from typing import Any, Final, cast, override
from unittest.mock import Mock

from PySide6.QtCore import QEvent, QMimeData, QObject, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import (
    QAction,
    QColor,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QMouseEvent,
    QPalette,
    QPlatformSurfaceEvent,
    QWindow,
)
from PySide6.QtWidgets import QApplication, QMenu, QToolButton, QWidget
from pytest import fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.bookmarks import bookmark_drag
from rehuco_agent.bookmarks.bookmark_drag import DropMark
from rehuco_agent.bookmarks.bookmark_entries import BookmarkEntriesMenu
from rehuco_agent.bookmarks.bookmark_opener import BookmarkOpener
from rehuco_agent.bookmarks.bookmark_records import BookmarkRecords
from rehuco_agent.bookmarks.bookmarks_drop_view import LINE_WIDTH
from rehuco_agent.bookmarks.bookmarks_menu import BookmarksMenu
from rehuco_agent.bookmarks.bookmarks_store import BookmarksStore
from rehuco_agent.bookmarks.bookmarks_toolbar import BookmarksToolBar
from rehuco_agent.bookmarks.bookmarks_tree_model import BookmarksTreeModel
from rehuco_agent.settings.identity_settings import shared_identity_settings
from rehuco_agent.settings.root_catalog_settings import RootCatalogSettings
from rehuco_core import RehucoFile
from rehuco_core.bookmarks import ItemRef

from rehuco_agent_tests.bookmarks_isolation import user_bookmarks_path
from rehuco_agent_tests.conftest import MemoryStateFiles
from rehuco_agent_tests.delete_at_teardown import DeleteAtTeardown

from .fake_catalog import FakeCatalog, catalog_row
from .trees import SEPARATOR, bookmark, folder, outline, values

type Surface = BookmarksToolBar | BookmarkEntriesMenu

WAIT_MS: Final = 2000
MOVE: Final = Qt.DropAction.MoveAction
LEFT: Final = Qt.MouseButton.LeftButton
NO_BUTTON: Final = Qt.MouseButton.NoButton
NO_KEYS: Final = Qt.KeyboardModifier.NoModifier
FAR: Final = QPoint(200, 200)

ANATOMY: Final = ["anatomy", "a", ["heads"]]
"""The first folder, as it starts."""


class Parts:
    """The menu and the toolbar over one catalog's bookmarks."""

    def __init__(
        self, store: BookmarksStore, toolbar: BookmarksToolBar, menu: BookmarksMenu, open_bookmark: Mock
    ) -> None:
        self.store = store
        self.toolbar = toolbar
        self.menu = menu
        self.open_bookmark = open_bookmark
        self.file = RehucoFile.new()

    @property
    def outline(self) -> list[Any]:
        """The tree."""
        return outline(self.store.tree)

    def surface(self, name: str) -> Surface:
        """A surface by its name.

        :param name: ``toolbar``, ``vertical`` for the toolbar on its side, or ``menu``, which is opened.
        :returns: it.
        """
        if name == "menu":
            self.menu.popup(QPoint(0, 0))
            return self.menu
        if name == "vertical":
            self.toolbar.setOrientation(Qt.Orientation.Vertical)
            self.toolbar.resize(200, 400)
            QApplication.processEvents()
        return self.toolbar

    def folder_menu(self, surface: Surface, title: str) -> BookmarkEntriesMenu:
        """A folder's menu, found among a surface's children: asking its action for it would own and destroy it.

        :param surface: the surface.
        :param title: the folder's name.
        :returns: it, the newest of that name: one replaced is there until the event loop runs.
        """
        return [menu for menu in surface.findChildren(BookmarkEntriesMenu) if menu.title() == title][-1]

    def data(self, uid: str) -> QMimeData:
        """What a drag of a bookmark, or of a folder, carries.

        :param uid: the bookmark's record, or the folder's id.
        :returns: the data.
        """
        model = BookmarksTreeModel(self.store, parent=self.store)
        item = self.store.find(uid) or self.store.tree.folder(uid)
        assert item is not None
        return model.mimeData([model.index_of(item)])


@fixture(name="parts")
def fixture_parts(
    qtbot: QtBot, mocker: MockerFixture, delete_at_teardown: DeleteAtTeardown, state_files: MemoryStateFiles
) -> Parts:
    """A shown toolbar and a menu over a folder, a separator and two bookmarks.

    :param qtbot: pytest-qt fixture.
    :param mocker: pytest-mock fixture.
    :param delete_at_teardown: deletes what no widget owns.
    :param state_files: where the bookmarks file is.
    :returns: the two and their store.
    """
    file = RehucoFile.new()
    items = values(folder("anatomy", bookmark("a"), folder("heads")), SEPARATOR, bookmark("c"), bookmark("d"))
    state_files.files[user_bookmarks_path(file.rehuco_id)] = json.dumps(items)  # pylint: disable=unsupported-assignment-operation
    store = delete_at_teardown(BookmarksStore(delete_at_teardown(RootCatalogSettings()), shared_identity_settings()))
    catalog = delete_at_teardown(FakeCatalog())
    catalog.rows = {uid: [catalog_row(uid)] for uid in "acd"}
    store.open_catalog(file)
    records = BookmarkRecords(store, cast(Any, catalog), store)
    open_bookmark = mocker.patch.object(BookmarkOpener, "open")
    opener = BookmarkOpener(store, cast(Any, catalog), mocker.Mock(), store)
    toolbar = BookmarksToolBar(store, records, opener)
    qtbot.addWidget(toolbar)
    toolbar.resize(600, toolbar.sizeHint().height())
    toolbar.show()
    qtbot.waitExposed(toolbar)
    dock = mocker.Mock()
    dock.isClosed.return_value = True
    menu = BookmarksMenu(store, records, opener, QAction("Bookmark", store), dock)
    qtbot.addWidget(menu)
    parts = Parts(store, toolbar, menu, open_bookmark)
    parts.file = file
    return parts


def entry(surface: Surface, text: str) -> QAction:
    """An entry of a surface.

    :param surface: the menu or toolbar.
    :param text: what it reads; ``-`` for the first separator of the tree.
    :returns: it.
    """
    entries = [action for action in surface.actions() if isinstance(action.data(), ItemRef)]
    return next(action for action in entries if ("-" if action.isSeparator() else action.iconText()) == text)


def point(surface: Surface, text: str, share: float) -> QPoint:
    """A point of an entry.

    :param surface: the menu or toolbar.
    :param text: what the entry reads.
    :param share: how far along it, from 0 at its start to 1 at its end.
    :returns: the point, on the surface.
    """
    place = surface.actionGeometry(entry(surface, text))
    if isinstance(surface, BookmarksToolBar) and surface.orientation() == Qt.Orientation.Horizontal:
        return QPoint(place.left() + round((place.width() - 1) * share), place.center().y())
    return QPoint(place.center().x(), place.top() + round((place.height() - 1) * share))


def hover(surface: Surface, data: QMimeData, at: QPoint) -> bool:
    """Move a drag over a surface.

    :param surface: the menu or toolbar.
    :param data: what is dragged.
    :param at: where.
    :returns: whether it would be taken there.
    """
    event = QDragMoveEvent(at, MOVE, data, LEFT, NO_KEYS)
    surface.dragMoveEvent(event)
    return event.isAccepted()


def drop(surface: Surface, data: QMimeData, at: QPoint) -> bool:
    """Drop a drag on a surface.

    :param surface: the menu or toolbar.
    :param data: what is dragged.
    :param at: where.
    :returns: whether it was taken.
    """
    hover(surface, data, at)
    event = QDropEvent(QPointF(at), MOVE, data, LEFT, NO_KEYS)
    surface.dropEvent(event)
    return event.isAccepted()


def mark_of(surface: Surface) -> DropMark | None:
    """The mark a surface shows.

    :param surface: the menu or toolbar.
    :returns: it, or ``None`` when none is on screen.
    """
    found = [found for found in surface.findChildren(DropMark) if found.parent() is surface and found.isVisible()]
    return found[0] if found else None


def mouse(widget: QWidget, kind: QEvent.Type, at: QPoint, buttons: Qt.MouseButton = LEFT) -> None:
    """Send a widget a mouse event of the left button.

    :param widget: the widget.
    :param kind: the event.
    :param at: where on it.
    :param buttons: what is held down.
    """
    button = NO_BUTTON if kind == QEvent.Type.MouseMove else LEFT
    position = QPointF(at)
    event = QMouseEvent(kind, position, QPointF(widget.mapToGlobal(at)), button, buttons, NO_KEYS)
    QApplication.sendEvent(widget, event)


def press(widget: QWidget, at: QPoint) -> None:
    """Press the left button.

    :param widget: the widget under it.
    :param at: where on it.
    """
    mouse(widget, QEvent.Type.MouseButtonPress, at)


def release(widget: QWidget, at: QPoint) -> None:
    """Let the left button go.

    :param widget: the widget that has the mouse.
    :param at: where on it.
    """
    mouse(widget, QEvent.Type.MouseButtonRelease, at, NO_BUTTON)


@fixture(name="drags")
def fixture_drags(mocker: MockerFixture) -> Mock:
    """Replace the system's drag, with the left button held.

    :param mocker: pytest-mock fixture.
    :returns: what stands for ``QDrag``.
    """
    mocker.patch.object(QApplication, "mouseButtons", return_value=LEFT)
    # Windows' own start posts a real mouse move, the left button down, to the test's windows; the module's name
    # for `sys` is replaced, never the system's own platform
    mocker.patch("rehuco_agent.bookmarks.bookmark_drag.sys", platform="linux")
    return mocker.patch.object(bookmark_drag, "QDrag")


# region where a drop goes


@mark.parametrize("surface_name", ["toolbar", "vertical", "menu"])
@mark.parametrize(
    "text, share, expected",
    [
        ("Anatomy", 0.1, ["d", ANATOMY, "-", "c"]),
        ("Anatomy", 0.35, [["anatomy", "a", ["heads"], "d"], "-", "c"]),
        ("Anatomy", 0.65, [["anatomy", "a", ["heads"], "d"], "-", "c"]),
        ("Anatomy", 0.9, [ANATOMY, "d", "-", "c"]),
        ("C", 0.3, [ANATOMY, "-", "d", "c"]),
        ("C", 0.7, [ANATOMY, "-", "c", "d"]),
        ("-", 0.0, [ANATOMY, "d", "-", "c"]),
        ("-", 1.0, [ANATOMY, "-", "d", "c"]),
    ],
)
def test_a_drop_goes_by_the_part_of_the_entry_it_is_on(
    parts: Parts, surface_name: str, text: str, share: float, expected: list[Any]
) -> None:
    """**Test steps:**

    * drop the last bookmark on a part of a folder's entry, a bookmark's or a separator's
    * verify it went into the folder from its middle half, and before or after the entry otherwise
    """
    surface = parts.surface(surface_name)

    assert drop(surface, parts.data("d"), point(surface, text, share))

    assert parts.outline == expected


def test_a_drop_past_the_last_button_goes_after_it(parts: Parts) -> None:
    """**Test steps:**

    * drop the first folder past the toolbar's last button
    * verify it went to the end
    * empty the toolbar, and verify a drag is taken anywhere on it, the mark at its start
    """
    toolbar = parts.toolbar
    data = parts.data("anatomy")

    assert drop(toolbar, data, QPoint(toolbar.width() - 5, toolbar.height() // 2))
    assert parts.outline == ["-", "c", "d", ANATOMY]

    parts.store.delete([ItemRef.of(item) for item in parts.store.tree.root.children])
    assert hover(toolbar, data, QPoint(100, 5))
    shown = mark_of(toolbar)
    assert shown is not None and shown.geometry().left() == 0


@mark.parametrize("surface_name", ["toolbar", "menu"])
def test_what_cannot_go_there_is_refused(parts: Parts, surface_name: str) -> None:
    """**Test steps:**

    * drag a folder over its own entry's middle, and over its own menu
    * verify neither takes it, nothing is marked and nothing moves
    * drag what is not a bookmark over an entry, and verify it is not taken
    """
    surface = parts.surface(surface_name)
    own = parts.folder_menu(surface, "Anatomy")
    own.popup(QPoint(0, 0))
    before = parts.outline
    data = parts.data("anatomy")

    assert not drop(surface, data, point(surface, "Anatomy", 0.5))
    assert not drop(own, data, point(own, "A", 0.2))
    assert not hover(surface, QMimeData(), point(surface, "C", 0.2))

    assert mark_of(surface) is None and mark_of(own) is None
    assert parts.outline == before


def test_the_commands_of_the_menu_take_nothing(parts: Parts) -> None:
    """**Test steps:**

    * drag a bookmark over a command of the Bookmarks menu, and outside every entry
    * verify neither takes it
    """
    parts.surface("menu")
    command = parts.menu.actionGeometry(parts.menu.actions()[1]).center()

    assert not hover(parts.menu, parts.data("d"), command)
    assert not hover(parts.menu, parts.data("d"), QPoint(-5, -5))


def test_a_drag_of_bookmarks_is_let_in_and_no_other(parts: Parts) -> None:
    """**Test steps:**

    * bring a drag of a bookmark over each surface, then one of something else
    * verify the first is taken and the second is not
    """
    for surface in (parts.toolbar, parts.surface("menu")):
        for data, taken in ((parts.data("d"), True), (QMimeData(), False)):
            event = QDragEnterEvent(QPoint(5, 5), MOVE, data, LEFT, NO_KEYS)
            surface.dragEnterEvent(event)
            assert event.isAccepted() == taken
        assert surface.acceptDrops()


@mark.parametrize("surface_name", ["toolbar", "vertical", "menu"])
def test_where_a_drop_would_go_is_drawn(parts: Parts, surface_name: str) -> None:
    """**Test steps:**

    * drag over a folder's middle, and verify its entry is filled, still to be read through
    * drag over a bookmark's start, and verify a line of the highlight there
    * leave, and verify nothing is drawn
    """
    surface = parts.surface(surface_name)
    data = parts.data("d")

    assert hover(surface, data, point(surface, "Anatomy", 0.5))
    band = mark_of(surface)
    assert band is not None and band.geometry() == surface.actionGeometry(entry(surface, "Anatomy"))

    assert hover(surface, data, point(surface, "C", 0.1))
    line = mark_of(surface)
    assert line is not None and line is band
    place, at = surface.actionGeometry(entry(surface, "C")), line.geometry()
    across = surface_name == "toolbar"
    assert min(at.width(), at.height()) == LINE_WIDTH
    assert abs((at.center().x() - place.left()) if across else (at.center().y() - place.top())) <= 1
    highlight = surface.palette().color(QPalette.ColorRole.Highlight)
    assert surface.grab(at).toImage().pixelColor(1, 1) == highlight

    surface.dragLeaveEvent(QDragLeaveEvent())
    assert mark_of(surface) is None


def test_a_line_at_the_edge_is_drawn_whole(parts: Parts) -> None:
    """**Test steps:**

    * lay the last button against the toolbar's far edge, and drag past it
    * verify the whole line is on the toolbar
    """
    toolbar = parts.toolbar
    toolbar.resize(toolbar.actionGeometry(entry(toolbar, "D")).right() + 1, toolbar.height())
    place = QRect(toolbar.actionGeometry(entry(toolbar, "D")))

    assert hover(toolbar, parts.data("c"), QPoint(place.right(), place.center().y()))

    shown = mark_of(toolbar)
    assert shown is not None and toolbar.rect().contains(shown.geometry())
    assert QColor(shown.palette().color(QPalette.ColorRole.Highlight)).isValid()


# endregion

# region resting on a folder


def test_resting_on_a_folder_of_the_menu_opens_it(qtbot: QtBot, parts: Parts) -> None:
    """**Test steps:**

    * hold a drag over a folder's entry of the open menu, moving on it a little
    * verify its menu opens, and takes the drop, both menus staying open
    """
    parts.surface("menu")
    inside = parts.folder_menu(parts.menu, "Anatomy")

    hover(parts.menu, parts.data("d"), point(parts.menu, "Anatomy", 0.4))
    hover(parts.menu, parts.data("d"), point(parts.menu, "Anatomy", 0.5))
    qtbot.waitUntil(inside.isVisible, timeout=WAIT_MS)

    assert drop(inside, parts.data("d"), point(inside, "A", 0.1))
    assert parts.outline == [["anatomy", "d", "a", ["heads"]], "-", "c"]
    assert parts.menu.isVisible() and inside.isVisible()


def test_resting_on_a_button_opens_its_folder_and_closes_the_other(qtbot: QtBot, parts: Parts) -> None:
    """**Test steps:**

    * hold a drag over a folder's button, and verify its menu opens
    * hold it over another folder's, and verify that one opens and the first closes
    * hold it over a bookmark's, and verify it closes too
    """
    parts.store.create_folder("Blender")
    parts.store.file_bookmark("c", "C", parts.store.folders()[-1][0])
    toolbar = parts.toolbar
    QApplication.processEvents()
    first, second = parts.folder_menu(toolbar, "Anatomy"), parts.folder_menu(toolbar, "Blender")

    hover(toolbar, parts.data("d"), point(toolbar, "Anatomy", 0.5))
    qtbot.waitUntil(first.isVisible, timeout=WAIT_MS)

    hover(toolbar, parts.data("d"), point(toolbar, "Blender", 0.5))
    qtbot.waitUntil(second.isVisible, timeout=WAIT_MS)
    assert not first.isVisible()

    hover(toolbar, parts.data("a"), point(toolbar, "D", 0.2))
    qtbot.waitUntil(lambda: not second.isVisible(), timeout=WAIT_MS)


def test_a_drag_that_moves_on_opens_nothing(qtbot: QtBot, parts: Parts) -> None:
    """**Test steps:**

    * drag over a folder's button and leave the toolbar at once
    * verify its menu does not open
    """
    hover(parts.toolbar, parts.data("d"), point(parts.toolbar, "Anatomy", 0.5))
    parts.toolbar.dragLeaveEvent(QDragLeaveEvent())

    qtbot.wait(bookmark_drag.HOLD_MS + 100)

    assert not parts.folder_menu(parts.toolbar, "Anatomy").isVisible()


@mark.parametrize("surface_name", ["toolbar", "menu"])
def test_a_folder_deleted_under_a_resting_drag_opens_nothing(qtbot: QtBot, parts: Parts, surface_name: str) -> None:
    """**Test steps:**

    * hold a drag over a folder's entry, and delete the folder before its menu opens
    * verify nothing opens, and nothing fails
    """
    surface = parts.surface(surface_name)
    hover(surface, parts.data("d"), point(surface, "Anatomy", 0.5))

    parts.store.delete([entry(surface, "Anatomy").data()])
    qtbot.wait(bookmark_drag.HOLD_MS + 100)

    assert reads(surface) == ["-", "C", "D"]
    assert not any(menu.isVisible() for menu in surface.findChildren(BookmarkEntriesMenu))


# endregion

# region the mouse


def test_an_entry_of_the_menu_is_dragged_and_its_release_is_no_click(qtbot: QtBot, parts: Parts, drags: Mock) -> None:
    """**Test steps:**

    * press a bookmark in the open menu and move past the drag distance, dropping it on another while dragged
    * verify what was dragged, that the menu is open and that the mark is gone
    * let the button go, and verify nothing is opened
    * click the bookmark, and verify it is
    """
    menu = parts.surface("menu")
    at = point(menu, "C", 0.5)

    def dropped(_action: Qt.DropAction) -> None:
        hover(menu, parts.data("c"), point(menu, "D", 0.9))

    drags.return_value.exec.side_effect = dropped

    press(menu, at)
    mouse(menu, QEvent.Type.MouseMove, at + QPoint(1, 0))
    qtbot.wait(20)
    drags.assert_not_called()

    mouse(menu, QEvent.Type.MouseMove, at + FAR)
    qtbot.waitUntil(lambda: drags.return_value.exec.called, timeout=WAIT_MS)
    drags.assert_called_once_with(menu)
    [carried] = drags.return_value.setMimeData.call_args.args
    assert carried.data("application/x-rehuco-bookmarks") == parts.data("c").data("application/x-rehuco-bookmarks")
    [picture] = drags.return_value.setPixmap.call_args.args
    assert not picture.isNull()
    assert mark_of(menu) is None

    release(menu, at)
    assert menu.isVisible()
    parts.open_bookmark.assert_not_called()

    press(menu, at)
    release(menu, at)
    parts.open_bookmark.assert_called_once_with("c", preview=True)


class SurfaceWatch(QObject):
    """Follows whether a window has a native one behind it."""

    def __init__(self, window: QWindow) -> None:
        super().__init__(window)
        self.has_native = True
        self.lost = 0
        window.installEventFilter(self)

    @override
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802  (Qt API name)
        if isinstance(event, QPlatformSurfaceEvent):
            self.has_native = event.surfaceEventType() == QPlatformSurfaceEvent.SurfaceEventType.SurfaceCreated
            self.lost += not self.has_native
        return super().eventFilter(watched, event)


@mark.parametrize(
    "surface_name, closed_by", [("toolbar", "rest"), ("menu", "rest"), ("menu", "itself"), ("menu", "whole")]
)
def test_the_menu_a_drag_started_from_keeps_its_window_when_it_closes(
    qtbot: QtBot, parts: Parts, drags: Mock, surface_name: str, closed_by: str
) -> None:
    """On Windows, Qt ends a drag by a release sent to the window it started from, and crashes when that window has no
    native one (#784).

    **Test steps:**

    * drag an entry out of an open folder's menu, and rest on another folder until that one opens and the first closes,
      or have the first close by itself, or the Bookmarks menu with it
    * verify the first menu's window lost its native one, and has one again before the drag ends
    """
    parts.store.create_folder("Blender")
    parts.store.file_bookmark("d", "D", parts.store.folders()[-1][0])
    QApplication.processEvents()
    surface = parts.surface(surface_name)
    source, other = parts.folder_menu(surface, "Anatomy"), parts.folder_menu(surface, "Blender")
    if surface_name == "menu":
        surface.setActiveAction(entry(surface, "Anatomy"))  # type: ignore[union-attr]
    else:
        source.popup(QPoint(0, 0))
    watch = SurfaceWatch(source.windowHandle())
    whole = SurfaceWatch(cast(QWindow, surface.window().windowHandle()))
    seen: list[tuple[int, bool]] = []

    def dropped(_action: Qt.DropAction) -> None:
        if closed_by == "rest":
            hover(surface, parts.data("a"), point(surface, "Blender", 0.5))
            qtbot.waitUntil(other.isVisible, timeout=WAIT_MS)
        else:
            (source if closed_by == "itself" else surface).close()
            qtbot.wait(20)
            assert closed_by == "itself" or whole.has_native
        assert not source.isVisible()
        seen.append((watch.lost, watch.has_native))

    drags.return_value.exec.side_effect = dropped
    at = point(source, "A", 0.5)

    press(source, at)
    mouse(source, QEvent.Type.MouseMove, at + FAR)
    qtbot.waitUntil(lambda: bool(seen), timeout=2 * WAIT_MS)

    assert seen == [(1, True)]


def test_a_drop_made_while_moving_is_no_click(qtbot: QtBot, parts: Parts, drags: Mock) -> None:
    """Qt sends a move with no button down ahead of a release that comes at another place than the last move.

    **Test steps:**

    * drag a bookmark of the menu, then send such a move and the release over a bookmark
    * verify nothing is opened and the menu stays
    """
    menu = parts.surface("menu")
    at = point(menu, "C", 0.5)
    press(menu, at)
    mouse(menu, QEvent.Type.MouseMove, at + FAR)
    qtbot.waitUntil(lambda: drags.return_value.exec.called, timeout=WAIT_MS)

    mouse(menu, QEvent.Type.MouseMove, at, NO_BUTTON)
    release(menu, at)

    parts.open_bookmark.assert_not_called()
    assert menu.isVisible()


@mark.parametrize("ended", ["dropped", "refused", "opened by it"])
def test_a_drag_from_elsewhere_ends_in_no_click(qtbot: QtBot, parts: Parts, ended: str) -> None:
    """A drag started in the dock ends in a release that reaches the open menu, as one started in the menu does.

    **Test steps:**

    * drag what the menu did not start over it, dropping it on a bookmark, letting go where it is refused, or over a
      button whose folder it has just opened
    * send the release over a bookmark, and verify nothing is opened
    """
    surface = parts.surface("toolbar" if ended == "opened by it" else "menu")
    released_on = surface
    if ended == "dropped":
        assert drop(surface, parts.data("d"), point(surface, "C", 0.2))
    elif ended == "refused":
        assert not hover(surface, QMimeData(), point(surface, "C", 0.2))
    else:
        hover(surface, parts.data("d"), point(surface, "Anatomy", 0.5))
        released_on = parts.folder_menu(surface, "Anatomy")
        qtbot.waitUntil(released_on.isVisible, timeout=WAIT_MS)
    at = point(released_on, "A" if ended == "opened by it" else "C", 0.5)

    mouse(released_on, QEvent.Type.MouseMove, at, NO_BUTTON)
    release(released_on, at)

    parts.open_bookmark.assert_not_called()
    assert released_on.isVisible()


def test_a_release_that_never_came_leaves_the_menu_opened_next_alone(qtbot: QtBot, parts: Parts, drags: Mock) -> None:
    """**Test steps:**

    * drag a bookmark of the menu, close the menu with no release, and open it again
    * let a button go on a bookmark, as when it was pressed on the menu bar, and verify it is opened
    """
    menu = parts.surface("menu")
    press(menu, point(menu, "C", 0.5))
    mouse(menu, QEvent.Type.MouseMove, FAR * 2)
    qtbot.waitUntil(lambda: drags.return_value.exec.called, timeout=WAIT_MS)
    menu.close()

    parts.surface("menu")
    at = point(menu, "C", 0.5)
    mouse(menu, QEvent.Type.MouseMove, at)
    release(menu, at)

    parts.open_bookmark.assert_called_once()


@mark.parametrize("platform", ["win32", "linux"])
def test_only_windows_is_sent_the_move_its_drag_waits_for(
    qtbot: QtBot, parts: Parts, mocker: MockerFixture, drags: Mock, platform: str
) -> None:
    """**Test steps:**

    * drag a button on Windows, and on another system
    * verify the move Qt waits for is posted on Windows alone, before the drag
    """
    mocker.patch("rehuco_agent.bookmarks.bookmark_drag.sys", platform=platform)
    wake = mocker.patch("rehuco_agent.bookmarks.drag_start_windows.NativeDragStart.wake", create=True)
    drags.return_value.exec.side_effect = lambda _action: wake.assert_called_once() if platform == "win32" else None
    button = parts.toolbar.widgetForAction(entry(parts.toolbar, "C"))

    press(button, button.rect().center())
    mouse(button, QEvent.Type.MouseMove, button.rect().center() + FAR)
    qtbot.waitUntil(lambda: drags.return_value.exec.called, timeout=WAIT_MS)

    assert wake.called == (platform == "win32")


def test_a_command_is_not_dragged(qtbot: QtBot, parts: Parts, drags: Mock) -> None:
    """**Test steps:**

    * press a command of the menu and move away
    * verify nothing is dragged
    """
    menu = parts.surface("menu")
    at = menu.actionGeometry(menu.actions()[1]).center()

    press(menu, at)
    mouse(menu, QEvent.Type.MouseMove, at + FAR)
    qtbot.wait(20)

    drags.assert_not_called()


@mark.parametrize("reason", ["gone", "let go"])
def test_a_drag_with_nothing_left_to_drag_does_not_start(
    qtbot: QtBot, parts: Parts, mocker: MockerFixture, drags: Mock, reason: str
) -> None:
    """**Test steps:**

    * press a button and move away, then delete its bookmark, or let the mouse button go, before the drag starts
    * verify it never does
    """
    button = parts.toolbar.widgetForAction(entry(parts.toolbar, "C"))
    press(button, button.rect().center())
    mouse(button, QEvent.Type.MouseMove, button.rect().center() + FAR)
    if reason == "gone":
        parts.store.delete([entry(parts.toolbar, "C").data()])
    else:
        mocker.patch.object(QApplication, "mouseButtons", return_value=NO_BUTTON)

    qtbot.wait(20)

    drags.assert_not_called()


@mark.parametrize("text", ["Anatomy", "-", "C"])
def test_a_button_is_dragged_and_not_clicked(qtbot: QtBot, parts: Parts, drags: Mock, text: str) -> None:
    """**Test steps:**

    * press a folder's button, a separator or a bookmark's, move away and let go
    * verify it was dragged, that the button is up, and that nothing opened
    """
    button = parts.toolbar.widgetForAction(entry(parts.toolbar, text))
    at = button.rect().center()

    press(button, at)
    mouse(button, QEvent.Type.MouseMove, at + FAR)
    qtbot.waitUntil(lambda: drags.return_value.exec.called, timeout=WAIT_MS)
    release(button, at)

    drags.assert_called_once_with(parts.toolbar)
    assert not isinstance(button, QToolButton) or not button.isDown()
    assert not parts.folder_menu(parts.toolbar, "Anatomy").isVisible()
    parts.open_bookmark.assert_not_called()


def test_a_folders_button_opens_on_the_release_on_it(parts: Parts) -> None:
    """**Test steps:**

    * press a folder's button, and verify it is down and its menu closed
    * let go beside it, and verify the menu stays closed; let go on it, and verify it opens
    """
    button = cast(QToolButton, parts.toolbar.widgetForAction(entry(parts.toolbar, "Anatomy")))
    menu, at = parts.folder_menu(parts.toolbar, "Anatomy"), button.rect().center()

    press(button, at)
    assert button.isDown() and not menu.isVisible()
    release(button, at + FAR)
    assert not button.isDown() and not menu.isVisible()

    press(button, at)
    release(button, at)
    assert menu.isVisible()


def test_a_right_press_on_a_button_is_the_buttons_own(qtbot: QtBot, parts: Parts) -> None:
    """**Test steps:**

    * click a folder's button with the right button
    * verify its menu stays closed
    """
    qtbot.mouseClick(
        parts.toolbar.widgetForAction(entry(parts.toolbar, "Anatomy")), Qt.MouseButton.RightButton, NO_KEYS
    )

    assert not parts.folder_menu(parts.toolbar, "Anatomy").isVisible()


def test_a_press_on_its_button_closes_a_folders_menu_for_good(parts: Parts) -> None:
    """**Test steps:**

    * open a folder's menu and the one inside it, and press outside both, beside the button, then on it
    * verify only the press on the button is kept from what is under it, which would open the menu again
    """
    toolbar = parts.toolbar
    parts.store.file_bookmark("c", "C", "heads")
    button = toolbar.widgetForAction(entry(toolbar, "Anatomy"))
    menu, inner = parts.folder_menu(toolbar, "Anatomy"), parts.folder_menu(toolbar, "Heads")
    kept = Qt.WidgetAttribute.WA_NoMouseReplay

    for at, expected in ((QPoint(-40, -40), False), (button.rect().center(), True)):
        press(button, button.rect().center())
        release(button, button.rect().center())
        menu.setActiveAction(entry(menu, "Heads"))
        menu.setAttribute(kept, False)
        press(inner, inner.mapFromGlobal(button.mapToGlobal(at)))
        assert menu.testAttribute(kept) == expected
        menu.close()


@mark.parametrize("orientation", [Qt.Orientation.Horizontal, Qt.Orientation.Vertical])
@mark.parametrize("at_the_edge", [False, True])
def test_a_folders_menu_opens_beside_its_button(
    parts: Parts, mocker: MockerFixture, orientation: Qt.Orientation, at_the_edge: bool
) -> None:
    """**Test steps:**

    * click a folder's button on a toolbar across or on its side, with room past it or at the screen's edge
    * verify the menu does not cover the button
    """
    toolbar = parts.toolbar
    parts.surface("vertical" if orientation == Qt.Orientation.Vertical else "toolbar")
    button = toolbar.widgetForAction(entry(toolbar, "Anatomy"))
    screen = toolbar.screen().availableGeometry()
    toolbar.move(screen.bottomRight() - button.geometry().bottomRight() if at_the_edge else screen.topLeft())
    popup = mocker.patch.object(BookmarkEntriesMenu, "popup")
    menu = parts.folder_menu(toolbar, "Anatomy")

    press(button, button.rect().center())
    release(button, button.rect().center())

    opened = QRect(popup.call_args.args[0], menu.sizeHint())
    assert not opened.intersects(QRect(button.mapToGlobal(QPoint()), button.size()))


def test_a_menu_that_drags_nothing_is_a_plain_menu(qtbot: QtBot) -> None:
    """**Test steps:**

    * click an entry of a menu given no drag, and send it a drag's events
    * verify the entry is triggered and nothing is taken
    """
    menu = BookmarkEntriesMenu("Plain")
    qtbot.addWidget(menu)
    chosen: list[bool] = []
    menu.addAction("One").triggered.connect(lambda _checked=False: chosen.append(True))
    menu.popup(QPoint(0, 0))
    at = menu.actionGeometry(menu.actions()[0]).center()
    data = QMimeData()

    mouse(menu, QEvent.Type.MouseMove, at, NO_BUTTON)
    press(menu, at)
    release(menu, at)
    menu.dragMoveEvent(QDragMoveEvent(at, MOVE, data, LEFT, NO_KEYS))
    menu.dragLeaveEvent(QDragLeaveEvent())
    menu.dropEvent(QDropEvent(QPointF(at), MOVE, data, LEFT, NO_KEYS))

    assert len(chosen) == 1
    assert not menu.acceptDrops() and mark_of(menu) is None


# endregion

# region what stays open


def reads(surface: Surface) -> list[Any]:
    """What a surface shows of the tree, in the shape of :func:`~.trees.outline` by its names, each separator checked to
    name its own row.

    :param surface: the menu or toolbar.
    :returns: the entries.
    """
    lines: list[Any] = []
    root = surface
    while isinstance(parent := root.parentWidget(), BookmarkEntriesMenu | BookmarksToolBar):
        root = parent
    entries = [action for action in surface.actions() if isinstance(action.data(), ItemRef)]
    for row, action in enumerate(entries):
        if action.isSeparator():
            assert action.data().row == row
            lines.append("-")
        elif action.data().kind == "folder":
            menus = root.findChildren(BookmarkEntriesMenu)
            menu = [menu for menu in menus if menu.title() == action.text()][-1]
            lines.append([action.iconText(), *reads(menu)])
        else:
            lines.append(action.iconText())
    return lines


@mark.parametrize("surface_name", ["toolbar", "menu"])
def test_every_change_is_followed_with_the_menus_left_open(parts: Parts, surface_name: str) -> None:
    """**Test steps:**

    * open a folder's menu, and move, add, rename and delete around it and in it
    * verify the surface after each, the same menu open throughout and the untouched entry the same one
    """
    surface = parts.surface(surface_name)
    opened = parts.folder_menu(surface, "Anatomy")
    opened.popup(QPoint(0, 0))
    kept = entry(surface, "D")
    separator = parts.store.tree.root.children[1]

    parts.store.move([ItemRef.of(separator)], "", 4)
    assert reads(surface) == [["Anatomy", "A", ["Heads"]], "C", "D", "-"]
    parts.store.move([ItemRef.of(separator)], "", 0)
    assert reads(surface) == ["-", ["Anatomy", "A", ["Heads"]], "C", "D"]
    parts.store.move([entry(surface, "C").data()], "heads")
    assert reads(surface) == ["-", ["Anatomy", "A", ["Heads", "C"]], "D"]
    parts.store.move([entry(opened, "Heads").data()], "", 0)
    assert reads(surface) == [["Heads", "C"], "-", ["Anatomy", "A"], "D"]
    parts.store.add_separator("anatomy", 0)
    assert reads(surface) == [["Heads", "C"], "-", ["Anatomy", "-", "A"], "D"]
    parts.store.rename(entry(opened, "A").data(), "Bones")
    parts.store.rename(entry(surface, "Heads").data(), "Skulls")
    parts.store.delete([ItemRef.of(parts.store.tree.root.children[1])])
    assert reads(surface) == [["Skulls", "C"], ["Anatomy", "-", "Bones"], "D"]

    assert opened.isVisible()
    assert entry(surface, "D") is kept
    entry(opened, "Bones").trigger()
    parts.open_bookmark.assert_called_once_with("a", preview=True)


def test_a_folder_moved_out_of_one_then_deleted_keeps_its_own_menu(parts: Parts) -> None:
    """**Test steps:**

    * move a folder out of another and delete the other at once, before the event loop runs
    * put a bookmark in the folder moved, and verify its menu shows it
    """
    toolbar = parts.toolbar

    parts.store.move([ItemRef.of(cast(Any, parts.store.tree.folder("heads")))], "", 0)
    parts.store.delete([entry(toolbar, "Anatomy").data()])
    parts.store.move([entry(toolbar, "C").data()], "heads")

    assert reads(toolbar) == [["Heads", "C"], "-", "D"]


def test_an_open_menu_follows_the_tree_to_nothing_and_back(parts: Parts) -> None:
    """**Test steps:**

    * delete everything while the Bookmarks menu is open, and verify the commands alone are left
    * create a folder, and verify it comes back under a separator
    * close the catalog, and verify the commands alone again
    """
    menu = parts.surface("menu")
    commands = len(menu.actions()) - 5

    parts.store.delete([ItemRef.of(item) for item in parts.store.tree.root.children])
    assert len(menu.actions()) == commands

    parts.store.create_folder("Blender")
    assert [action.text() for action in menu.actions()[commands:]] == ["", "Blender"]
    assert menu.actions()[commands].isSeparator()

    parts.store.close_catalog()
    assert len(menu.actions()) == commands


def test_a_closed_menu_is_left_until_it_opens(parts: Parts) -> None:
    """**Test steps:**

    * delete a bookmark and close the catalog with the Bookmarks menu closed
    * verify the menu is as it was, and empty of the tree once opened
    """
    before = QMenu.actions(parts.menu)

    parts.store.delete([entry(parts.toolbar, "C").data()])
    parts.store.close_catalog()
    assert parts.menu.actions() == before

    menu = parts.surface("menu")
    assert len(menu.actions()) == len(before) - 5


def test_a_drop_the_file_refuses_changes_nothing(parts: Parts, mocker: MockerFixture) -> None:
    """**Test steps:**

    * have the bookmarks file fail to be written, and drop a bookmark
    * verify the failure is said and the toolbar stays as it was
    """
    said: list[str] = []
    parts.store.change_refused.connect(said.append)
    mocker.patch("rehuco_agent.bookmarks.bookmarks_store.state_file.write_state_file", return_value=False)

    drop(parts.toolbar, parts.data("d"), point(parts.toolbar, "C", 0.1))

    assert len(said) == 1 and said[0].startswith("Failed to move the bookmarks.")
    assert reads(parts.toolbar) == [["Anatomy", "A", ["Heads"]], "-", "C", "D"]


# endregion
