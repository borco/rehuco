"""The bookmarks a search found, as one flat list ([[plugins#bookmarks]], #786)."""

from collections.abc import Sequence
from typing import Any, Final, override

from PySide6.QtCore import QAbstractProxyModel, QModelIndex, QObject, Qt
from rehuco_core.bookmarks import Bookmark, BookmarksTree, Folder

from .bookmarks_tree_model import BookmarksTreeModel, ModelIndex


class BookmarkMatchesModel(QAbstractProxyModel):
    """Some of the bookmarks of a :class:`~.bookmarks_tree_model.BookmarksTreeModel`, side by side whatever folder each
    is in, with the tree's own cells: a rename and a drag are the tree's.

    **Which ones is told to it** (:meth:`show_matches`), and only the rows that differ change, so a selection survives.
    One leaving the tree leaves the list as it does, before the tree's model would be asked where it is.

    :param source: the tree's own model.
    :param parent: optional Qt parent.
    """

    def __init__(self, source: BookmarksTreeModel, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.__source: Final = source
        self.__matches: list[Bookmark] = []
        self.setSourceModel(source)
        source.rowsAboutToBeRemoved.connect(self.__on_source_removing)
        source.modelAboutToBeReset.connect(lambda: self.show_matches(()))
        source.dataChanged.connect(self.__on_source_data_changed)

    def show_matches(self, matches: Sequence[Bookmark]) -> None:
        """List these bookmarks, in this order.

        :param matches: bookmarks of the source's tree, each once.
        """
        self.__keep(set(matches))
        shown = self.__matches
        held = set(shown)
        row = 0
        while row < len(matches):
            if row < len(shown) and shown[row] is matches[row]:
                row += 1
            elif matches[row] in held:
                self.__move(shown.index(matches[row]), row)
                row += 1
            else:
                end = next((at for at in range(row, len(matches)) if matches[at] in held), len(matches))
                self.beginInsertRows(QModelIndex(), row, end - 1)
                shown[row:row] = matches[row:end]
                self.endInsertRows()
                row = end

    def __keep(self, kept: set[Bookmark]) -> None:
        """Take every other bookmark off the list.

        :param kept: those that stay.
        """
        shown = self.__matches
        end = len(shown)
        while end:
            if shown[end - 1] in kept:
                end -= 1
                continue
            start = end
            while start and shown[start - 1] not in kept:
                start -= 1
            self.beginRemoveRows(QModelIndex(), start, end - 1)
            del shown[start:end]
            self.endRemoveRows()
            end = start

    def __move(self, source: int, target: int) -> None:
        """Move a row up.

        :param source: the row.
        :param target: the row it takes, above it.
        """
        self.beginMoveRows(QModelIndex(), source, source, QModelIndex(), target)
        self.__matches.insert(target, self.__matches.pop(source))
        self.endMoveRows()

    def __on_source_removing(self, parent: QModelIndex, first: int, last: int) -> None:
        """Take off what is about to leave the tree.

        :param parent: the folder it leaves.
        :param first: the first row that goes.
        :param last: the last one.
        """
        folder = self.__source.item_at(parent)
        going = folder.children[first : last + 1] if isinstance(folder, Folder) else []
        gone = {
            item
            for top in going
            for item in (BookmarksTree.walk(top) if isinstance(top, Folder) else (top,))
            if isinstance(item, Bookmark)
        }
        self.__keep(set(self.__matches) - gone)

    def __on_source_data_changed(self) -> None:
        """Have every row drawn anew: the few shown are not worth telling apart."""
        if self.__matches:
            last = self.index(len(self.__matches) - 1, self.columnCount() - 1)
            self.dataChanged.emit(self.index(0, 0), last)

    # region QAbstractProxyModel

    @override
    def mapToSource(self, proxyIndex: ModelIndex) -> QModelIndex:  # noqa: N802, N803  (Qt API)
        if not proxyIndex.isValid():
            return QModelIndex()
        return self.__source.index_of(self.__matches[proxyIndex.row()]).siblingAtColumn(proxyIndex.column())

    @override
    def mapFromSource(self, sourceIndex: ModelIndex) -> QModelIndex:  # noqa: N802, N803  (Qt API)
        item = self.__source.item_at(sourceIndex)
        if not isinstance(item, Bookmark) or item not in self.__matches:
            return QModelIndex()
        return self.index(self.__matches.index(item), sourceIndex.column())

    @override
    def index(self, row: int, column: int, parent: ModelIndex = QModelIndex()) -> QModelIndex:
        return self.createIndex(row, column) if self.hasIndex(row, column, parent) else QModelIndex()

    @override
    def parent(self, child: ModelIndex) -> QModelIndex:  # type: ignore[override]
        del child
        return QModelIndex()

    @override
    def rowCount(self, parent: ModelIndex = QModelIndex()) -> int:  # noqa: N802  (Qt API)
        return 0 if parent.isValid() else len(self.__matches)

    @override
    def columnCount(self, parent: ModelIndex = QModelIndex()) -> int:  # noqa: N802  (Qt API)
        return 0 if parent.isValid() else self.__source.columnCount()

    @override
    def headerData(  # noqa: N802  (Qt API)
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        # the base class asks by the first row's cell, which an empty list does not have
        return self.__source.headerData(section, orientation, role)

    # endregion
