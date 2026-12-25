"""The **Bookmarks** toolbar: the top level of the open catalog's tree ([[plugins#bookmarks]], #783)."""

from typing import Final, cast, override

from PySide6.QtCore import QEvent, QObject, QPoint, Qt
from PySide6.QtGui import (
    QAction,
    QColor,
    QContextMenuEvent,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QMouseEvent,
    QPalette,
)
from PySide6.QtWidgets import QMenu, QToolBar, QToolButton, QWidget
from rehuco_core.bookmarks import Item, ItemRef

from ..fields.colors import ERROR_COLOR
from .bookmark_drag import BookmarkDrag
from .bookmark_entries import PAINTED_ROLES, BookmarkEntries
from .bookmark_opener import BookmarkOpener
from .bookmark_operations import BookmarkOperations
from .bookmark_records import BookmarkRecords
from .bookmarks_store import BookmarksStore

BOOKMARKS_TOOLBAR_OBJECT_NAME: Final = "bookmarks_toolbar"
"""The toolbar's ``objectName``, which the window's saved toolbar state knows it by."""

BOOKMARKS_TOOLBAR_TITLE: Final = "Bookmarks Toolbar"
"""What ``View`` lists it as; the dock is the plain *Bookmarks* there."""


class BookmarksToolBar(QToolBar):
    """The top level of the tree: a bookmark as a button, a folder as a button whose click opens its menu, a separator
    as a separator. It follows every change of the tree, leaving an open folder's menu open, and is empty with no
    catalog open.

    The buttons and the entries of the folders' menus are dragged to other places in the tree
    (:class:`~.bookmark_drag.BookmarkDrag`); a folder's menu therefore opens when the button is let go, not when it is
    pressed.

    A click on a bookmark asks for its record in the preview. A right-click on a button, or on an entry of a folder's
    menu, opens the dock's context menu on it; one beside the buttons offers to add a folder or a separator at the end.
    With no catalog open it is left to the window, whose menu lists its toolbars.

    :param store: the bookmarks.
    :param records: what the open catalog holds of them.
    :param opener: finds the file of a bookmark.
    :param parent: optional Qt parent.
    """

    def __init__(
        self, store: BookmarksStore, records: BookmarkRecords, opener: BookmarkOpener, parent: QWidget | None = None
    ) -> None:
        super().__init__(BOOKMARKS_TOOLBAR_TITLE, parent)
        self.setObjectName(BOOKMARKS_TOOLBAR_OBJECT_NAME)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.__store: Final = store
        self.__drag: Final = BookmarkDrag(store, self, self.__open_folder)
        self.setAcceptDrops(True)
        self.__entries: Final = BookmarkEntries(self, store, records, opener, self.__drag, self.__on_added)
        self.__operations: Final = BookmarkOperations(store, parent or self, lambda: store.tree.root, self)
        self.__operations.open_requested.connect(opener.open)
        store.step_done.connect(self.__entries.follow)
        store.tree_reset.connect(self.rebuild)
        records.changed.connect(self.__on_records_changed)
        self.rebuild()

    def rebuild(self) -> None:
        """Show the top level of the tree as it is now."""
        self.__entries.rebuild()

    def __on_added(self, action: QAction) -> None:
        """Set up the button of an entry just added.

        :param action: the entry.
        """
        button = self.widgetForAction(action)
        button.installEventFilter(self)
        menu = self.__entries.menu_of(action)
        if menu is not None:
            # a click is answered by this toolbar's filter, and a key by the button
            cast(QToolButton, button).setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            menu.context_requested.connect(self.__on_context_requested)
        self.__color_button(action)

    def __on_records_changed(self) -> None:
        """Turn the buttons and the entries of their menus red, or back, without replacing any."""
        self.__entries.refresh_held()
        for action in self.actions():
            self.__color_button(action)

    def __color_button(self, action: QAction) -> None:
        """Write a button's text in red for a record the catalog does not hold.

        :param action: the button's action.
        """
        button = self.widgetForAction(action)
        if not isinstance(button, QToolButton):
            return
        # an empty palette resolves nothing of its own, so the button takes the toolbar's again
        palette = QPalette()
        if self.__entries.is_missing(action):
            for role in PAINTED_ROLES:
                palette.setColor(role, QColor(ERROR_COLOR))
        button.setPalette(palette)

    @override
    def changeEvent(self, event: QEvent) -> None:  # noqa: N802  (Qt API name)
        super().changeEvent(event)
        # the icons are drawn in the palette's text color
        if event.type() == QEvent.Type.PaletteChange:
            self.rebuild()

    # region dragging, and opening a folder

    @override
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802  (Qt API name)
        # a button takes the mouse, so what is pressed is learned from it
        if not isinstance(event, QMouseEvent):
            return super().eventFilter(watched, event)
        action = next((action for action in self.actions() if self.widgetForAction(action) is watched), None)
        # one just taken out is no button of the toolbar's any more
        return action is not None and self.__on_button_mouse(cast(QWidget, watched), action, event)

    def __on_button_mouse(self, button: QWidget, action: QAction, event: QMouseEvent) -> bool:
        """Drag a button, or open a folder's menu on a click.

        :param button: the button, or a separator's line.
        :param action: its action.
        :param event: what the mouse did on it.
        :returns: whether the button is to know nothing of it.
        """
        folder_button = button if self.__entries.menu_of(action) and isinstance(button, QToolButton) else None
        if event.type() == QEvent.Type.MouseMove:
            is_dragged = self.__drag.travel(event)
            if is_dragged and isinstance(button, QToolButton):
                # its release is the drag's, and never comes
                button.setDown(False)
            return is_dragged
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        if event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            self.__drag.press(self, action, event.globalPosition().toPoint())
            if folder_button is not None:
                folder_button.setDown(True)
        else:
            self.__drag.released()
            if folder_button is not None and folder_button.isDown():
                folder_button.setDown(False)
                if folder_button.rect().contains(event.position().toPoint()):
                    self.__open_folder(action)
        return folder_button is not None

    def __open_folder(self, action: QAction) -> None:
        """Show the menu of a folder's button, and close that of any other.

        :param action: the button's action; one of no folder only closes.
        """
        opened = self.__entries.menu_of(action)
        for other in self.actions():
            menu = self.__entries.menu_of(other)
            if menu is not None and menu is not opened:
                menu.close()
        button = self.widgetForAction(action)
        if opened is None or opened.isVisible() or not opened.actions():
            return
        size, screen = opened.sizeHint(), button.screen().availableGeometry()
        corner, far = button.mapToGlobal(QPoint()), button.mapToGlobal(button.rect().bottomRight() + QPoint(1, 1))
        if self.orientation() == Qt.Orientation.Horizontal:
            fits = far.y() + size.height() <= screen.bottom() + 1
            position = QPoint(corner.x(), far.y() if fits else corner.y() - size.height())
        else:
            fits = far.x() + size.width() <= screen.right() + 1
            position = QPoint(far.x() if fits else corner.x() - size.width(), corner.y())
        opened.popup_from(button, position)

    @override
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802  (Qt API name)
        self.__drag.enter(event)

    @override
    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # noqa: N802  (Qt API name)
        self.__drag.over(self, event)

    @override
    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:  # noqa: N802  (Qt API name)
        self.__drag.left(self)
        event.accept()

    @override
    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802  (Qt API name)
        self.__drag.drop(self, event)

    # endregion

    # region the context menu

    @override
    def contextMenuEvent(self, event: QContextMenuEvent) -> None:  # noqa: N802  (Qt API name)
        if self.__store.catalog_id is None:
            # nothing can be added: the window's own menu of its toolbars
            event.ignore()
            return
        event.accept()
        action = self.actionAt(event.pos())
        if action is None:
            self.__run_context_menu(None, event.globalPos())
        else:
            self.__on_context_requested(action, event.globalPos())

    def __on_context_requested(self, action: QAction, position: QPoint) -> None:
        """Open the context menu on a button or an entry of a folder's menu, and run what is chosen.

        :param action: the one right-clicked.
        :param position: where, in global coordinates.
        """
        ref = action.data()
        item = self.__store.tree.item(ref) if isinstance(ref, ItemRef) else None
        if item is not None:
            self.__run_context_menu(item, position)

    def __run_context_menu(self, item: Item | None, position: QPoint) -> None:
        """Open the context menu, and run what is chosen.

        :param item: the item it is for; ``None`` for the space beside the buttons.
        :param position: where, in global coordinates.
        """
        self.__operations.run_context_menu(
            item, QMenu(self), lambda menu: self.exec_context_menu(menu, position), self.__close_menus
        )

    def exec_context_menu(self, menu: QMenu, position: QPoint) -> QAction | None:
        """Show the context menu and wait; the one place it blocks, so a test replaces it.

        :param menu: the menu.
        :param position: where, in global coordinates.
        :returns: the entry chosen, or ``None``.
        """
        return menu.exec(position)

    def __close_menus(self) -> None:
        """Close the folder menu that is open, its own submenus with it."""
        for action in self.actions():
            menu = self.__entries.menu_of(action)
            if menu is not None:
                menu.close()

    # endregion
