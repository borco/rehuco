"""The folders alone of the bookmarks tree, as the left of the Bookmarks dock shows them ([[plugins#bookmarks]],
#781)."""

from typing import override

from PySide6.QtCore import QModelIndex, QObject, QPersistentModelIndex, QSortFilterProxyModel
from rehuco_core.bookmarks import ItemKind

from .bookmarks_tree_model import KIND_ROLE, NAME_COLUMN, BookmarksTreeModel


class BookmarksFoldersModel(QSortFilterProxyModel):
    """The folder rows of a :class:`~.bookmarks_tree_model.BookmarksTreeModel`, in its order, by name alone.

    :param source: the tree's own model.
    :param parent: optional Qt parent.
    """

    def __init__(self, source: BookmarksTreeModel, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.setSourceModel(source)

    @override
    def filterAcceptsRow(  # noqa: N802  (Qt API)
        self, source_row: int, source_parent: QModelIndex | QPersistentModelIndex
    ) -> bool:
        index = self.sourceModel().index(source_row, NAME_COLUMN, source_parent)
        return index.data(KIND_ROLE) == ItemKind.FOLDER

    @override
    def filterAcceptsColumn(  # noqa: N802  (Qt API)
        self, source_column: int, source_parent: QModelIndex | QPersistentModelIndex
    ) -> bool:
        del source_parent
        return source_column == NAME_COLUMN
