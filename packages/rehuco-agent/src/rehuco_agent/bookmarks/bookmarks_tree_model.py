"""The open catalog's bookmarks as a Qt tree ([[plugins#bookmarks]], #780, #781)."""

import json
from collections.abc import Callable, Sequence
from typing import Any, Final, override

from PySide6.QtCore import QAbstractItemModel, QMimeData, QModelIndex, QObject, QPersistentModelIndex, Qt
from PySide6.QtGui import QBrush, QColor
from rehuco_core.bookmarks import APPEND, Bookmark, ChangeKind, Folder, Item, ItemKind, ItemRef, Separator, TreeChange

from ..fields.colors import ERROR_COLOR
from ..rehuco.catalog_table_model import COLUMNS, CatalogColumn
from .bookmarks_store import BookmarksStore

type ModelIndex = QModelIndex | QPersistentModelIndex

BOOKMARKS_MIME_TYPE: Final = "application/x-rehuco-bookmarks"
"""What a drag of rows carries: the :class:`~rehuco_core.bookmarks.ItemRef` of each."""

TOP_ROW_NAME: Final = "Bookmarks"
"""What the one top row reads, which everything else is under."""

NAME_COLUMN: Final = 0

RECORD_COLUMNS: Final = tuple(column for column in CatalogColumn if column is not CatalogColumn.BOOKMARK)
"""The generic browser's columns, in its order, but the Bookmark, which would mark every row here (#785)."""

FIRST_RECORD_COLUMN: Final = 1
"""Where :data:`RECORD_COLUMNS` start: one the browsers gain later goes to the end, so a header state saved before it
still names the same columns."""

COLUMN_COUNT: Final = FIRST_RECORD_COLUMN + len(RECORD_COLUMNS)

KIND_ROLE: Final = Qt.ItemDataRole.UserRole + 1
"""What the row is: an :class:`~rehuco_core.bookmarks.ItemKind`."""


class BookmarksTreeModel(QAbstractItemModel):
    """The rows of a :class:`~.bookmarks_store.BookmarksStore`'s tree, in its order, under one top row that stands for
    the tree's own root: a view shows the top level as any other folder, and drops onto it.

    **Name, then the generic browser's columns** but its Bookmark (:data:`RECORD_COLUMNS`), which only a bookmark of a
    record the catalog holds fills.

    A rename and a drop are the store's changes, so they are written before they show, and every model over the store
    follows each of them, whoever asked for it.

    A bookmark the open catalog does not hold is drawn red with its path as the tooltip, and is otherwise a row like
    any other. The resolver is asked once for each record and its answer kept, since it reads the catalog's cache and a
    view asks at every paint: :meth:`refresh_held` asks again.

    :param store: what the rows are read from and changed through.
    :param holds: whether the open catalog holds a record, by its uid; ``None`` to draw no row red.
    :param parent: optional Qt parent.
    :param cell: a record's value in one of the browser's columns, by its uid; ``None`` to fill none.
    """

    def __init__(
        self,
        store: BookmarksStore,
        holds: Callable[[str], bool] | None = None,
        parent: QObject | None = None,
        *,
        cell: Callable[[str, CatalogColumn], object] | None = None,
    ) -> None:
        super().__init__(parent)
        self.__store: Final = store
        self.__holds: Final = holds
        self.__cell: Final = cell
        self.__held: dict[str, bool] = {}
        store.tree_resetting.connect(self.__on_tree_resetting)
        store.tree_reset.connect(self.__on_tree_reset)
        store.step_starting.connect(self.__on_step_starting)
        store.step_done.connect(self.__on_step_done)

    # region Rows and items

    def item_at(self, index: ModelIndex) -> Item | None:
        """The item a row shows.

        :param index: the row.
        :returns: the item, the tree's root for the top row; ``None`` for an invalid index.
        """
        item = index.internalPointer() if index.isValid() else None
        return item if isinstance(item, Item) else None

    def index_of(self, item: Item) -> QModelIndex:
        """Where an item's row is.

        :param item: an item of the store's tree.
        :returns: the row's index; the top row's for the tree's root.
        """
        return self.createIndex(item.row, NAME_COLUMN, item)

    def refresh_held(self) -> None:
        """Ask again which records the open catalog holds, and what it says of them: a scan ended, or its rows
        changed."""
        self.__held.clear()
        self.__redraw(self.__root)

    @property
    def __root(self) -> Folder:
        """The tree's own root, which the top row shows."""
        return self.__store.tree.root

    def __redraw(self, folder: Folder) -> None:
        """Tell the views the rows of a folder, and those beneath them, may be drawn differently now.

        :param folder: the folder.
        """
        if not folder.children:
            return
        first, last = self.index_of(folder.children[0]), self.index_of(folder.children[-1])
        self.dataChanged.emit(first, last.siblingAtColumn(COLUMN_COUNT - 1))
        for item in folder.children:
            if isinstance(item, Folder):
                self.__redraw(item)

    def __is_missing(self, item: Item) -> bool:
        """Whether a row is a bookmark of a record the open catalog does not hold.

        :param item: the row's item.
        :returns: whether it is.
        """
        if self.__holds is None or not isinstance(item, Bookmark):
            return False
        if item.uid not in self.__held:
            self.__held[item.uid] = self.__holds(item.uid)  # pylint: disable=unsupported-assignment-operation
        return not self.__held[item.uid]

    # endregion

    # region Following the store

    def __on_tree_resetting(self) -> None:
        """The store is about to show another tree."""
        self.beginResetModel()

    def __on_tree_reset(self) -> None:
        """The store shows another tree, perhaps another catalog's."""
        self.__held.clear()
        self.endResetModel()

    def __on_step_starting(self, change: TreeChange) -> None:
        """Announce a step before the store's tree makes it.

        :param change: the step.
        """
        parent = self.index_of(change.parent)
        if change.kind == ChangeKind.INSERT:
            self.beginInsertRows(parent, change.row, change.row)
        elif change.kind == ChangeKind.REMOVE:
            self.beginRemoveRows(parent, change.row, change.row)
        elif change.kind == ChangeKind.MOVE and change.destination is not None:
            destination = self.index_of(change.destination)
            self.beginMoveRows(parent, change.row, change.row, destination, change.destination_row)

    def __on_step_done(self, change: TreeChange) -> None:
        """Announce that the store's tree made a step.

        :param change: the step.
        """
        if change.kind == ChangeKind.INSERT:
            self.endInsertRows()
        elif change.kind == ChangeKind.REMOVE:
            self.endRemoveRows()
        elif change.kind == ChangeKind.MOVE:
            self.endMoveRows()
        else:
            index = self.index_of(change.parent.children[change.row])
            self.dataChanged.emit(index, index.siblingAtColumn(COLUMN_COUNT - 1))

    # endregion

    # region QAbstractItemModel

    @override
    def index(self, row: int, column: int, parent: ModelIndex = QModelIndex()) -> QModelIndex:
        if not self.hasIndex(row, column, parent):
            return QModelIndex()
        folder = self.item_at(parent)
        return self.createIndex(row, column, folder.children[row] if isinstance(folder, Folder) else self.__root)

    @override
    def parent(self, child: ModelIndex) -> QModelIndex:  # type: ignore[override]
        item = self.item_at(child)
        return self.index_of(item.parent) if item is not None and item.parent is not None else QModelIndex()

    @override
    def rowCount(self, parent: ModelIndex = QModelIndex()) -> int:  # noqa: N802  (Qt API)
        if not parent.isValid():
            return 1
        folder = self.item_at(parent)
        return len(folder.children) if isinstance(folder, Folder) and parent.column() == NAME_COLUMN else 0

    @override
    def columnCount(self, parent: ModelIndex = QModelIndex()) -> int:  # noqa: N802  (Qt API)
        del parent
        return COLUMN_COUNT

    @override
    def headerData(  # noqa: N802  (Qt API)
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if orientation != Qt.Orientation.Horizontal or role != Qt.ItemDataRole.DisplayRole:
            return None
        return "Name" if section == NAME_COLUMN else COLUMNS[RECORD_COLUMNS[section - FIRST_RECORD_COLUMN]].title

    @override
    def data(self, index: ModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        item = self.item_at(index)
        if item is None:
            return None
        if role == KIND_ROLE:
            return item.kind
        if role == Qt.ItemDataRole.ForegroundRole and self.__is_missing(item):
            return QBrush(QColor(ERROR_COLOR))
        if role == Qt.ItemDataRole.ToolTipRole and isinstance(item, Bookmark) and self.__is_missing(item):
            return item.native_path or None
        if index.column() != NAME_COLUMN:
            return self.__record_data(item, RECORD_COLUMNS[index.column() - FIRST_RECORD_COLUMN], role)
        return self.__name_data(item, role)

    def __name_data(self, item: Item, role: int) -> str | None:
        """What a cell of the Name column says.

        :param item: the row's item.
        :param role: what is asked of it.
        :returns: the item's name, the top row's for the tree's root; ``None`` for a separator or another role.
        """
        if role not in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole):
            return None
        if item is self.__root:
            return TOP_ROW_NAME
        return item.name if isinstance(item, Folder | Bookmark) else None

    def __record_data(self, item: Item, column: CatalogColumn, role: int) -> Any:
        """What a cell of the browser's columns says.

        :param item: the row's item.
        :param column: the column.
        :param role: what is asked of it.
        :returns: the record's value or its alignment; ``None`` for a row with no record the catalog holds.
        """
        if role == Qt.ItemDataRole.TextAlignmentRole and COLUMNS[column].numeric:
            return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        if role != Qt.ItemDataRole.DisplayRole or self.__cell is None or not isinstance(item, Bookmark):
            return None
        value = self.__cell(item.uid, column)
        return None if value == "" else value

    @override
    def setData(  # noqa: N802  (Qt API)
        self, index: ModelIndex, value: Any, role: int = Qt.ItemDataRole.EditRole
    ) -> bool:
        item = self.item_at(index)
        if role != Qt.ItemDataRole.EditRole or item is None or not str(value).strip():
            return False
        return self.__store.rename(ItemRef.of(item), str(value))

    @override
    def flags(self, index: ModelIndex) -> Qt.ItemFlag:
        item = self.item_at(index)
        if item is None:
            return Qt.ItemFlag.NoItemFlags
        flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if item is self.__root:
            return flags | Qt.ItemFlag.ItemIsDropEnabled
        flags |= Qt.ItemFlag.ItemIsDragEnabled
        if not isinstance(item, Separator) and index.column() == NAME_COLUMN:
            flags |= Qt.ItemFlag.ItemIsEditable
        if isinstance(item, Folder):
            return flags | Qt.ItemFlag.ItemIsDropEnabled
        return flags | Qt.ItemFlag.ItemNeverHasChildren

    # endregion

    # region Drag and drop

    # removeRows is left to refuse, as the base class does: a view asks for it after a drag that moved its rows, and
    # the drop has moved them already

    @override
    def supportedDropActions(self) -> Qt.DropAction:  # noqa: N802  (Qt API)
        return Qt.DropAction.MoveAction

    @override
    def mimeTypes(self) -> list[str]:  # noqa: N802  (Qt API)
        return [BOOKMARKS_MIME_TYPE]

    @override
    def mimeData(self, indexes: Sequence[QModelIndex]) -> QMimeData:  # noqa: N802  (Qt API)
        # a view hands over every shown cell of the rows it drags
        refs = dict.fromkeys(ItemRef.of(item) for index in indexes if (item := self.item_at(index)) is not None)
        mime = QMimeData()
        mime.setData(BOOKMARKS_MIME_TYPE, json.dumps([[ref.kind, ref.key, ref.row] for ref in refs]).encode("utf-8"))
        return mime

    @override
    def canDropMimeData(  # noqa: N802  (Qt API)
        self, data: QMimeData, action: Qt.DropAction, row: int, column: int, parent: ModelIndex
    ) -> bool:
        del row, column  # where in the folder changes nothing about whether it takes them
        folder = self.item_at(parent)
        if (
            action != Qt.DropAction.MoveAction
            or not data.hasFormat(BOOKMARKS_MIME_TYPE)
            or not isinstance(folder, Folder)
        ):
            return False
        tree = self.__store.tree
        dragged = [tree.item(ref) for ref in self.__refs_of(data)]
        return not any(isinstance(item, Folder) and tree.is_under(folder, item) for item in dragged)

    @override
    def dropMimeData(  # noqa: N802  (Qt API)
        self, data: QMimeData, action: Qt.DropAction, row: int, column: int, parent: ModelIndex
    ) -> bool:
        folder = self.item_at(parent)
        if not self.canDropMimeData(data, action, row, column, parent) or not isinstance(folder, Folder):
            return False
        return self.__store.move(self.__refs_of(data), folder.folder_id, row if row >= 0 else APPEND)

    @staticmethod
    def __refs_of(data: QMimeData) -> list[ItemRef]:
        """The items a drag carries.

        :param data: what :meth:`mimeData` made.
        :returns: their names.
        """
        entries = json.loads(bytes(data.data(BOOKMARKS_MIME_TYPE).data()).decode("utf-8"))
        return [ItemRef(ItemKind(kind), key, row) for kind, key, row in entries]

    # endregion
