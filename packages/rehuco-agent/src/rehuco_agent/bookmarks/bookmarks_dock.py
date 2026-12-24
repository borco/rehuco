"""Where a catalog's bookmarks are browsed, arranged and opened from ([[plugins#bookmarks]], #781)."""

import json
from pathlib import Path
from typing import Final, cast, override

from borco_pyside.widgets import HeaderSectionsMenu, RowBandDelegate
from PySide6.QtCore import QByteArray, QModelIndex, QPersistentModelIndex
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import QLineEdit, QWidget

from ..fields.path_field import REVEAL_HINT
from ..rehuco.catalog_delegates import COLUMN_DELEGATES
from ..rehuco.catalog_table_model import DEFAULT_HIDDEN, CatalogColumn, title_of
from ..rehuco.file_reveals import reveal_places
from ..rehuco.table_browser import TableBrowser
from ..settings.catalog_state_store import CatalogStateStore
from ..settings.state_file import decode_bytes, encode_bytes
from .bookmark_commands import BookmarkCommands
from .bookmark_name_delegate import BookmarkNameDelegate
from .bookmark_opener import BookmarkOpener
from .bookmark_records import BookmarkRecords
from .bookmarks_dock_ui import Ui_BookmarksDock
from .bookmarks_folders_model import BookmarksFoldersModel
from .bookmarks_store import BookmarksStore
from .bookmarks_tree import TOP_LEVEL, Bookmark, Folder, Item, ItemRef
from .bookmarks_tree_model import (
    COLUMN_COUNT,
    FIRST_RECORD_COLUMN,
    NAME_COLUMN,
    RECORD_COLUMNS,
    BookmarksTreeModel,
)

NAME_COLUMN_WIDTH: Final = 280
"""How wide the Name column starts."""

FOLDERS_WIDTH: Final = 220
ITEMS_WIDTH: Final = 580
"""How the width is split between the folders and what one holds, until the user drags the handle."""

SPLIT_STATE_KEY: Final = "split"
COLUMNS_STATE_KEY: Final = "columns"


class BookmarksDock(QWidget):  # pylint: disable=too-many-instance-attributes
    """The open catalog's bookmarks laid out as Firefox's Library: the folders on the left, on the right what the
    folder shown holds, and beneath it the details of what is selected.

    **One model, two views** (:class:`~.bookmarks_tree_model.BookmarksTreeModel`): the right one is rooted at the folder
    shown, the left one shows the folders alone through a proxy, so a drag, a drop and a rename are the same in both.

    **The folder shown is kept by its id**, and with the catalog's state. When it goes, the nearest folder above it is
    shown, and what is saved is left as it is until the reader goes to another. With no catalog open the dock is empty.

    :param store: the bookmarks.
    :param records: what the open catalog holds of them.
    :param opener: opens one.
    :param parent: optional Qt parent.
    """

    def __init__(
        self, store: BookmarksStore, records: BookmarkRecords, opener: BookmarkOpener, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.__store: Final = store
        self.__records: Final = records
        self.__opener: Final = opener
        self.__states: Final = CatalogStateStore()
        self.__place: tuple[str, ...] = (TOP_LEVEL,)
        """The folder shown, and before it those it is in, from the top level down."""
        self.__expanded: set[str] = {TOP_LEVEL}
        """The folders open on the left, which a tree read anew closes."""
        self.__is_following = False
        """Whether the views are being changed by the tree, not by the reader."""
        self.__detailed: ItemRef | None = None
        """What the details pane names."""

        self.__ui: Final = Ui_BookmarksDock()
        self.__ui.setupUi(self)
        # before the model's own: the views answer its first row removed
        store.tree_resetting.connect(self.__on_tree_changing)
        store.step_starting.connect(self.__on_tree_changing)
        self.__model: Final = BookmarksTreeModel(store, records.holds, self, cell=records.cell)
        self.__folders: Final = BookmarksFoldersModel(self.__model, self)
        self.__ui.folders_view.setModel(self.__folders)
        self.__ui.folders_view.take_drops_into_folders()
        self.__ui.folders_view.setItemDelegate(BookmarkNameDelegate(self.__ui.folders_view))
        self.__ui.splitter.setSizes([FOLDERS_WIDTH, ITEMS_WIDTH])
        self.__ui.splitter.setStretchFactor(1, 1)
        self.__sections_menu: Final = self.__set_up_items_view()

        self.__folder_commands: Final = BookmarkCommands(
            self.__ui.folders_view, store, self.__folder_at, self.__shown_folder
        )
        self.__item_commands: Final = BookmarkCommands(
            self.__ui.items_view, store, self.__model.item_at, self.__shown_folder
        )
        for commands in (self.__folder_commands, self.__item_commands):
            commands.open_requested.connect(opener.open)
        self.__connect_views()

        store.changed.connect(self.__follow)
        store.catalog_changed.connect(self.__on_catalog_changed)
        records.changed.connect(self.__on_records_read)
        self.__on_catalog_changed()

    # region the views

    def __set_up_items_view(self) -> HeaderSectionsMenu:
        """Give the right view its model, its delegates and its columns as they start: the generic browser's, with
        Type after the others.

        :returns: the menu its columns are chosen from.
        """
        view = self.__ui.items_view
        view.setModel(self.__model)
        view.setItemDelegateForColumn(NAME_COLUMN, BookmarkNameDelegate(view))
        header = view.header()
        for section, column in enumerate(RECORD_COLUMNS, FIRST_RECORD_COLUMN):
            delegate = COLUMN_DELEGATES.get(column, RowBandDelegate)
            view.setItemDelegateForColumn(section, delegate(view))
            header.setSectionHidden(section, column in DEFAULT_HIDDEN)
        menu = HeaderSectionsMenu(header)
        header.resizeSection(NAME_COLUMN, NAME_COLUMN_WIDTH)
        header.moveSection(header.visualIndex(FIRST_RECORD_COLUMN + CatalogColumn.TYPE), COLUMN_COUNT - 1)
        return menu

    def __connect_views(self) -> None:
        """Follow what the reader does in the views and the details pane."""
        folders_view, items_view = self.__ui.folders_view, self.__ui.items_view
        folders_view.selectionModel().currentChanged.connect(self.__on_folder_chosen)
        folders_view.expanded.connect(lambda index: self.__note_expanded(index, True))
        folders_view.collapsed.connect(lambda index: self.__note_expanded(index, False))
        items_view.selectionModel().selectionChanged.connect(lambda *_selection: self.__show_details())
        items_view.doubleClicked.connect(self.__on_double_clicked)
        for edit in (self.__ui.name_edit, self.__ui.folder_name_edit):
            edit.editingFinished.connect(lambda edit=edit: self.__on_name_edited(edit))
        self.__ui.path_value.set_hint(REVEAL_HINT)
        self.__ui.path_value.open_requested.connect(self.__on_path_clicked)

    def __folder_at(self, index: QModelIndex | QPersistentModelIndex) -> Item | None:
        """The folder a row of the left view shows.

        :param index: the row.
        :returns: it, or ``None`` for no row.
        """
        return self.__model.item_at(self.__folders.mapToSource(index))

    def __shown_folder(self) -> Folder:
        """The folder shown: the one the reader went to, or the nearest above it that is still there.

        :returns: the folder.
        """
        tree = self.__store.tree
        found = (tree.folder(folder_id) for folder_id in reversed(self.__place))
        return next((folder for folder in found if folder is not None), tree.root)

    def __go_to(self, folder: Folder) -> None:
        """Show a folder, because the reader asked to, and remember it with the catalog.

        :param folder: the folder.
        """
        self.__place = self.__place_of(folder)
        if (catalog_id := self.__store.catalog_id) is not None:
            self.__states.save_bookmarks_folder(catalog_id, folder.folder_id)
        self.__follow()

    @staticmethod
    def __place_of(folder: Folder) -> tuple[str, ...]:
        """Where a folder is.

        :param folder: the folder.
        :returns: the ids from the top level down to it.
        """
        ids: list[str] = []
        at: Folder | None = folder
        while at is not None:
            ids.append(at.folder_id)
            at = at.parent
        return tuple(reversed(ids))

    def __on_tree_changing(self, *_change: object) -> None:
        """Take what the views do from here on as the tree's doing: a removed row makes its neighbor the current one,
        which the reader did not choose.

        :param _change: the step, when it is one.
        """
        self.__is_following = True

    def __follow(self) -> None:
        """Bring both views to the folder shown, once the tree changed or the reader went to another."""
        self.__is_following = True
        folder = self.__shown_folder()
        root = self.__model.index_of(folder)
        items_view, folders_view = self.__ui.items_view, self.__ui.folders_view
        if items_view.rootIndex() != root:
            items_view.setRootIndex(root)
            items_view.selectionModel().clear()
        # kept up to date where the folder was moved; one that is gone keeps the place it may come back to
        if folder.folder_id == self.__place[-1]:
            self.__place = self.__place_of(folder)
        for folder_id in tuple(self.__expanded):
            if (expanded := self.__store.tree.folder(folder_id)) is not None:
                folders_view.expand(self.__folders.mapFromSource(self.__model.index_of(expanded)))
        current = self.__folders.mapFromSource(root)
        if folders_view.currentIndex() != current:
            folders_view.setCurrentIndex(current)
            folders_view.scrollTo(current)
        self.__is_following = False
        self.__folder_commands.refresh()
        self.__item_commands.refresh()
        self.__show_details()

    def __on_folder_chosen(self, current: QModelIndex) -> None:
        """Show the folder the reader went to on the left.

        :param current: its row.
        """
        folder = self.__folder_at(current)
        if not self.__is_following and isinstance(folder, Folder):
            self.__go_to(folder)

    def __note_expanded(self, index: QModelIndex, is_expanded: bool) -> None:
        """Remember which folders are open on the left.

        :param index: the folder's row.
        :param is_expanded: whether it was opened.
        """
        folder = cast(Folder, self.__folder_at(index))
        (self.__expanded.add if is_expanded else self.__expanded.discard)(folder.folder_id)

    def __on_double_clicked(self, index: QModelIndex) -> None:
        """Enter a folder, or open a bookmark.

        :param index: the row clicked.
        """
        item = self.__model.item_at(index)
        if isinstance(item, Folder):
            self.__go_to(item)
        elif isinstance(item, Bookmark):
            self.__opener.open(item.uid)

    # endregion

    # region the details pane

    def __show_details(self) -> None:
        """Show the details of what is selected on the right: one bookmark or folder, or how many items; those of the
        folder shown when nothing is."""
        ui = self.__ui
        items = self.__item_commands.selected_items() or [self.__shown_folder()]
        item = items[0] if len(items) == 1 else None
        is_named = isinstance(item, Folder | Bookmark) and item.parent is not None
        detailed = ItemRef.of(item) if item is not None and is_named else None
        if detailed != self.__detailed:
            # a name half typed for one item is never given to another
            for edit in (ui.name_edit, ui.folder_name_edit):
                edit.setModified(False)
        self.__detailed = detailed
        if len(items) > 1:
            ui.count_label.setText(f"{len(items)} items selected")
            ui.details_stack.setCurrentWidget(ui.count_page)
        elif isinstance(item, Bookmark):
            row = self.__records.row(item.uid)
            self.__set_name(ui.name_edit, item.name)
            for label, text in (
                (ui.title_value, title_of(row) if row is not None else ""),
                (ui.rehu_id_value, item.uid),
            ):
                label.setText(text)
                # cut off at the pane's edge when it is longer
                label.setToolTip(text)
            path = item.native_path
            ui.path_value.set_location(path)
            ui.path_value.set_path(path)
            ui.path_value.set_openable(bool(path))
            ui.details_stack.setCurrentWidget(ui.bookmark_page)
        elif isinstance(item, Folder) and is_named:
            self.__set_name(ui.folder_name_edit, item.name)
            ui.details_stack.setCurrentWidget(ui.folder_page)
        else:
            ui.details_stack.setCurrentWidget(ui.empty_page)

    def __on_path_clicked(self) -> None:
        """Reveal the file of the bookmark shown in the system's file browser, as a document's location does."""
        bookmark = self.__store.find(self.__detailed.key) if self.__detailed is not None else None
        if bookmark is not None and bookmark.path:
            reveal_places(self, [Path(bookmark.path)])

    @staticmethod
    def __set_name(edit: QLineEdit, name: str) -> None:
        """Show a name in its field, unless the reader is typing one there.

        :param edit: the field.
        :param name: the name.
        """
        if not edit.isModified():
            edit.setText(name)

    def __on_name_edited(self, edit: QLineEdit) -> None:
        """Give what the details pane shows the name typed there; a blank one, or one that could not be saved, is put
        back.

        :param edit: the field.
        """
        if not edit.isModified() or self.__detailed is None:
            return
        edit.setModified(False)
        if edit.text().strip():
            self.__store.rename(self.__detailed, edit.text())
        self.__show_details()

    # endregion

    # region the catalog

    def __on_catalog_changed(self) -> None:
        """Show the bookmarks of the catalog opened, at the folder they were left at, or nothing with none open."""
        catalog_id = self.__store.catalog_id
        self.__ui.splitter.setVisible(catalog_id is not None)
        self.__expanded = {TOP_LEVEL}
        folder_id = self.__states.load(catalog_id).bookmarks_folder if catalog_id is not None else TOP_LEVEL
        folder = self.__store.tree.folder(folder_id)
        self.__place = self.__place_of(folder) if folder is not None else (TOP_LEVEL, folder_id)
        self.__follow()

    def __on_records_read(self) -> None:
        """Draw what the catalog holds of the bookmarks anew."""
        self.__model.refresh_held()
        self.__show_details()

    @override
    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802  (Qt API name)
        # another machine may have changed a shared file
        self.__store.reload()
        super().showEvent(event)

    # endregion

    # region the layout

    def save_state(self) -> bytes:
        """The split and the columns, for the window's layout.

        :returns: UTF-8 JSON, readable by :meth:`restore_state`.
        """
        values = {
            SPLIT_STATE_KEY: encode_bytes(bytes(self.__ui.splitter.saveState().data())),
            COLUMNS_STATE_KEY: encode_bytes(self.__sections_menu.save_state()),
        }
        return json.dumps(values).encode("utf-8")

    def restore_state(self, state: bytes) -> None:
        """Put back a split and columns :meth:`save_state` made; what cannot be read leaves its own as it is.

        :param state: the bytes.
        """
        try:
            values = json.loads(state.decode("utf-8"))
        except ValueError:
            return
        if not isinstance(values, dict):
            return
        self.__ui.splitter.restoreState(QByteArray(decode_bytes(values.get(SPLIT_STATE_KEY))))
        columns = decode_bytes(values.get(COLUMNS_STATE_KEY))
        if not columns:
            return
        # the header shows a column that came after the state was saved, as every one after a state it refuses
        covered = TableBrowser.saved_column_count(columns) if self.__sections_menu.restore_state(columns) else 0
        for section, column in enumerate(RECORD_COLUMNS, FIRST_RECORD_COLUMN):
            if section >= covered and column in DEFAULT_HIDDEN:
                self.__ui.items_view.header().setSectionHidden(section, True)

    # endregion
