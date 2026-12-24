"""The bookmarks tree as the entries of a menu or a toolbar ([[plugins#bookmarks]], #782, #783)."""

from dataclasses import dataclass
from functools import partial
from typing import Final, cast, override

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QAction, QColor, QContextMenuEvent, QMouseEvent, QPainter, QPaintEvent, QPalette
from PySide6.QtWidgets import QMenu, QStyle, QStyleOptionMenuItem, QWidget

from ..fields.colors import ERROR_COLOR
from ..svg_icon_cache import SvgIconCache
from .bookmark_name_delegate import GLYPHS
from .bookmark_opener import BookmarkOpener
from .bookmark_records import BookmarkRecords
from .bookmarks_store import BookmarksStore
from .bookmarks_tree import Bookmark, Folder, Item, ItemKind, ItemRef, Separator

PAINTED_ROLES: Final = (
    QPalette.ColorRole.Text,
    QPalette.ColorRole.WindowText,
    QPalette.ColorRole.ButtonText,
    QPalette.ColorRole.HighlightedText,
)
"""The roles a style may draw an entry's text in."""


class BookmarkEntriesMenu(QMenu):
    """A menu of bookmarks, which draws the entries of records the catalog does not hold in red: a ``QAction`` has no
    color of its own.

    A right-click asks for the context menu of the entry under it (:attr:`context_requested`), and triggers nothing.

    :param title: what it reads.
    :param parent: optional Qt parent.
    """

    context_requested = Signal(object, QPoint)
    """Emitted with the :class:`~PySide6.QtGui.QAction` right-clicked and the global position."""

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(title, parent)
        self.__missing: Final[list[QAction]] = []
        # a missing bookmark's path is its tooltip, as in the dock
        self.setToolTipsVisible(True)

    @property
    def missing(self) -> tuple[QAction, ...]:
        """The entries drawn in red."""
        return tuple(self.__missing)

    def add_missing(self, action: QAction) -> None:
        """Draw an entry of this menu in red.

        :param action: the entry.
        """
        self.__missing.append(action)

    def forget_missing(self) -> None:
        """Draw every entry as the style does."""
        self.__missing.clear()

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802  (Qt API name)
        # a right press on the menu is the context menu's; one outside it closes the menu, as any press does
        if event.button() != Qt.MouseButton.RightButton or not self.rect().contains(event.position().toPoint()):
            super().mousePressEvent(event)

    @override
    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802  (Qt API name)
        # a menu would trigger the entry on a right button's release too
        if event.button() != Qt.MouseButton.RightButton:
            super().mouseReleaseEvent(event)

    @override
    def contextMenuEvent(self, event: QContextMenuEvent) -> None:  # noqa: N802  (Qt API name)
        action = self.actionAt(event.pos())
        if action is not None:
            self.context_requested.emit(action, event.globalPos())
        event.accept()

    @override
    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802  (Qt API name)
        super().paintEvent(event)
        if not self.__missing:
            return
        painter = QPainter(self)
        try:
            for action in self.__missing:
                option = QStyleOptionMenuItem()
                self.initStyleOption(option, action)
                option.rect = self.actionGeometry(action)
                palette = QPalette(option.palette)
                for role in PAINTED_ROLES:
                    palette.setColor(role, QColor(ERROR_COLOR))
                option.palette = palette
                # over an entry already drawn: its background is cleared, so no edge of the first drawing shows
                painter.fillRect(option.rect, self.palette().color(QPalette.ColorRole.Window))
                self.style().drawControl(QStyle.ControlElement.CE_MenuItem, option, painter, self)
        finally:
            painter.end()


@dataclass(frozen=True, slots=True)
class BookmarkEntry:
    """An item's entry in a menu or toolbar.

    **A folder's menu is kept here, never asked of its action**: the wrapper ``QAction.menu()`` answers owns the menu
    (PySide 6.11), which is destroyed with it.

    :param action: the entry; a folder's is its menu's ``menuAction()``.
    :param menu: a folder's menu; ``None`` for the others.
    """

    action: QAction
    menu: BookmarkEntriesMenu | None = None

    def delete_later(self) -> None:
        """Delete what was made for the entry, once it is out of its host."""
        # a folder's action is its menu's own, and goes with it
        (self.menu or self.action).deleteLater()


class BookmarkEntries:
    """Makes the entries of the tree's items, for a menu or a toolbar: a bookmark as an action which shows its record
    in the preview, a folder as an action with a :class:`BookmarkEntriesMenu` of its items, a separator as a separator.
    Each entry's data names its item (:class:`~.bookmarks_tree.ItemRef`).

    :param store: the bookmarks.
    :param records: what the open catalog holds of them.
    :param opener: finds the file of a bookmark.
    """

    def __init__(self, store: BookmarksStore, records: BookmarkRecords, opener: BookmarkOpener) -> None:
        self.__store: Final = store
        self.__records: Final = records
        self.__opener: Final = opener
        self.__icons: Final = SvgIconCache()

    def add(self, host: QWidget, item: Item) -> BookmarkEntry:
        """Add an item's entry to a menu or a toolbar. A folder's menu passes what is right-clicked in it on to the
        menu it is in.

        :param host: the menu or toolbar.
        :param item: the item.
        :returns: the entry.
        """
        submenu = None
        if isinstance(item, Separator):
            action = QAction(host)
            action.setSeparator(True)
        elif isinstance(item, Folder):
            submenu = BookmarkEntriesMenu(self.__text(item.name), host)
            submenu.setIcon(self.__icons.icon(GLYPHS[ItemKind.FOLDER], host.palette().color(QPalette.ColorRole.Text)))
            if isinstance(host, BookmarkEntriesMenu):
                submenu.context_requested.connect(host.context_requested)
            for child in item.children:
                self.add(submenu, child)
            action = submenu.menuAction()
        else:
            # the third kind of item there is
            bookmark = cast(Bookmark, item)
            action = QAction(self.__text(bookmark.name), host)
            action.triggered.connect(partial(self.__preview, bookmark.uid))
        action.setData(ItemRef.of(item))
        # a toolbar's button reads this: made by Qt from the text it would lose any "..." in a name, and given here it
        # is not escaped by the button
        if isinstance(item, Folder | Bookmark):
            action.setIconText(self.__text(item.name))
        host.addAction(action)
        if isinstance(item, Bookmark):
            self.__show_held(host, action, item)
        return BookmarkEntry(action, submenu)

    def refresh_held(self, host: QWidget) -> None:
        """Draw a menu's or toolbar's entries, and those of its folders, as the records are held now. The entries stay
        as they are, under the pointer.

        :param host: the menu or toolbar.
        """
        for shown in (host, *host.findChildren(BookmarkEntriesMenu)):
            if isinstance(shown, BookmarkEntriesMenu):
                shown.forget_missing()
            for action in shown.actions():
                ref = action.data()
                item = self.__store.tree.item(ref) if isinstance(ref, ItemRef) else None
                if isinstance(item, Bookmark):
                    self.__show_held(shown, action, item)
            shown.update()

    def is_missing(self, action: QAction) -> bool:
        """Whether an entry is a bookmark whose record the catalog does not hold.

        :param action: the entry.
        :returns: whether it is.
        """
        ref = action.data()
        return isinstance(ref, ItemRef) and ref.kind == ItemKind.BOOKMARK and not self.__records.holds(ref.key)

    def __show_held(self, host: QWidget, action: QAction, bookmark: Bookmark) -> None:
        """Draw a bookmark's entry as its record is held by the catalog or not: red, with its path as the tooltip,
        for one that is not.

        :param host: the menu or toolbar the entry is in.
        :param action: the entry.
        :param bookmark: the bookmark.
        """
        is_missing = self.is_missing(action)
        color = QColor(ERROR_COLOR) if is_missing else host.palette().color(QPalette.ColorRole.Text)
        action.setIcon(self.__icons.icon(GLYPHS[ItemKind.BOOKMARK], color))
        action.setToolTip(bookmark.native_path if is_missing else "")
        if is_missing and isinstance(host, BookmarkEntriesMenu):
            host.add_missing(action)

    @staticmethod
    def __text(name: str) -> str:
        """A name as a menu entry, where ``&`` would mark a mnemonic.

        :param name: the name.
        :returns: the entry's text.
        """
        return name.replace("&", "&&")

    def __preview(self, uid: str, _checked: bool = False) -> None:
        """Show a bookmark's record in the preview.

        :param uid: the record's id.
        :param _checked: what the action's signal carries.
        """
        self.__opener.open(uid, preview=True)
