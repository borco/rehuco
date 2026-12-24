"""The **Bookmarks** toolbar: the top level of the open catalog's tree ([[plugins#bookmarks]], #783)."""

from typing import Final, override

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QAction, QColor, QContextMenuEvent, QPalette
from PySide6.QtWidgets import QMenu, QToolBar, QToolButton, QWidget

from ..fields.colors import ERROR_COLOR
from .bookmark_entries import PAINTED_ROLES, BookmarkEntries, BookmarkEntry
from .bookmark_opener import BookmarkOpener
from .bookmark_operations import BookmarkOperations
from .bookmark_records import BookmarkRecords
from .bookmarks_store import BookmarksStore
from .bookmarks_tree import ItemRef

BOOKMARKS_TOOLBAR_OBJECT_NAME: Final = "bookmarks_toolbar"
"""The toolbar's ``objectName``, which the window's saved toolbar state knows it by."""

BOOKMARKS_TOOLBAR_TITLE: Final = "Bookmarks Toolbar"
"""What ``View`` lists it as; the dock is the plain *Bookmarks* there."""


class BookmarksToolBar(QToolBar):
    """The top level of the tree: a bookmark as a button, a folder as a button whose click opens its menu, a separator
    as a separator. It follows every change of the tree, and is empty with no catalog open.

    A click on a bookmark asks for its record in the preview. A right-click on a button, or on an entry of a folder's
    menu, opens the dock's context menu on it; one beside the buttons is left to the window.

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
        self.__entries: Final = BookmarkEntries(store, records, opener)
        self.__shown: Final[list[BookmarkEntry]] = []
        """The top level's entries, a button each."""
        self.__operations: Final = BookmarkOperations(store, parent or self, lambda: store.tree.root, self)
        self.__operations.open_requested.connect(opener.open)
        store.changed.connect(self.rebuild)
        store.catalog_changed.connect(self.rebuild)
        records.changed.connect(self.__on_records_changed)
        self.rebuild()

    def rebuild(self) -> None:
        """Show the top level of the tree as it is now."""
        for entry in self.__shown:
            self.removeAction(entry.action)
            entry.delete_later()
        self.__shown.clear()
        for item in self.__store.tree.root.children:
            entry = self.__entries.add(self, item)
            self.__shown.append(entry)
            button = self.widgetForAction(entry.action)
            if entry.menu is not None and isinstance(button, QToolButton):
                button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
                entry.menu.context_requested.connect(self.__on_context_requested)
            self.__color_button(entry.action)

    def __on_records_changed(self) -> None:
        """Turn the buttons and the entries of their menus red, or back, without replacing any."""
        self.__entries.refresh_held(self)
        for entry in self.__shown:
            self.__color_button(entry.action)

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

    # region the context menu

    @override
    def contextMenuEvent(self, event: QContextMenuEvent) -> None:  # noqa: N802  (Qt API name)
        action = self.actionAt(event.pos())
        if action is None:
            # beside the buttons: the window's own menu of its toolbars
            event.ignore()
            return
        event.accept()
        self.__on_context_requested(action, event.globalPos())

    def __on_context_requested(self, action: QAction, position: QPoint) -> None:
        """Open the context menu on a button or an entry of a folder's menu, and run what is chosen.

        :param action: the one right-clicked.
        :param position: where, in global coordinates.
        """
        ref = action.data()
        item = self.__store.tree.item(ref) if isinstance(ref, ItemRef) else None
        if item is not None:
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
        for entry in self.__shown:
            if entry.menu is not None:
                entry.menu.close()

    # endregion
