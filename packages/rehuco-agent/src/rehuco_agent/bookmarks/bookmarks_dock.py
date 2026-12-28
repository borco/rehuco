"""Where a catalog's bookmarks are browsed, arranged and opened from ([[plugins#bookmarks]], #781)."""

import json
from pathlib import Path
from typing import Final, cast, override

from borco_pyside.widgets import HeaderSectionsMenu, RowBandDelegate
from PySide6.QtCore import QAbstractItemModel, QByteArray, QModelIndex, QPersistentModelIndex
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import QLineEdit, QWidget
from rehuco_core.bookmarks import TOP_LEVEL, Bookmark, Folder, Item, ItemRef

from ..fields.path_field import REVEAL_HINT
from ..rehuco.catalog_delegates import COLUMN_DELEGATES
from ..rehuco.catalog_table_model import DEFAULT_HIDDEN, CatalogColumn, title_of
from ..rehuco.file_reveals import reveal_places
from ..rehuco.filter_line import BOOKMARK_TOKEN, BOOKMARKED
from ..rehuco.saved_columns import saved_column_count
from ..rehuco.search_line import SearchLine
from ..settings.catalog_state_store import CatalogStateStore
from ..settings.state_file import decode_bytes, encode_bytes
from .bookmark_commands import BookmarkCommands
from .bookmark_matches_model import BookmarkMatchesModel
from .bookmark_name_delegate import BookmarkNameDelegate
from .bookmark_opener import BookmarkOpener
from .bookmark_records import BookmarkRecords
from .bookmark_search import matching_bookmarks
from .bookmarks_dock_ui import Ui_BookmarksDock
from .bookmarks_folders_model import BookmarksFoldersModel
from .bookmarks_list_view import BookmarksListView
from .bookmarks_store import BookmarksStore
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

    **A search shows a list of its own in place of the folder** (#786), so the folder is found again as it was left: the
    bookmarks of the whole tree that match, flat, in the tree's order. The two lists have the same columns, handed over
    as one takes the other's place. The line is a browser's that implies ``bookmark:yes``; emptying it, or going to a
    folder on the left, ends the search.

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
        self.__matches: Final = BookmarkMatchesModel(self.__model, self)
        self.__items_menu: Final = self.__set_up_list(self.__ui.items_view, self.__model)
        self.__matches_menu: Final = self.__set_up_list(self.__ui.matches_view, self.__matches)
        self.__search_line: Final = SearchLine(self.__ui.search_edit, implied={BOOKMARK_TOKEN: BOOKMARKED})

        self.__folder_commands: Final = BookmarkCommands(
            self.__ui.folders_view, store, self.__folder_at, self.__shown_folder
        )
        self.__item_commands: Final = BookmarkCommands(
            self.__ui.items_view, store, self.__model.item_at, self.__shown_folder
        )
        self.__match_commands: Final = BookmarkCommands(
            self.__ui.matches_view, store, self.__match_at, self.__shown_folder, is_adding=False
        )
        for commands in (self.__folder_commands, self.__item_commands, self.__match_commands):
            commands.open_requested.connect(opener.open)
        self.__connect_views()

        store.changed.connect(self.__follow)
        store.catalog_changed.connect(self.__on_catalog_changed)
        store.user_changed.connect(self.__on_catalog_changed)
        records.changed.connect(self.__on_records_read)
        self.__on_catalog_changed()

    # region the views

    @staticmethod
    def __set_up_list(view: BookmarksListView, model: QAbstractItemModel) -> HeaderSectionsMenu:
        """Give a list its model, its delegates and its columns as they start: the generic browser's, with Type after
        the others.

        :param view: the list.
        :param model: what it shows.
        :returns: the menu its columns are chosen from.
        """
        view.setModel(model)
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
        # a click on the folder shown already changes no current one, and ends a search all the same
        folders_view.clicked.connect(lambda _index: self.__end_search())
        for view in (items_view, self.__ui.matches_view):
            view.selectionModel().selectionChanged.connect(lambda *_selection: self.__show_details())
        items_view.doubleClicked.connect(lambda index: self.__on_double_clicked(self.__model.item_at(index)))
        self.__ui.matches_view.doubleClicked.connect(lambda index: self.__on_double_clicked(self.__match_at(index)))
        self.__search_line.applied.connect(self.__show_list)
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

    def __match_at(self, index: QModelIndex | QPersistentModelIndex) -> Item | None:
        """The bookmark a row of what a search found shows.

        :param index: the row.
        :returns: it, or ``None`` for no row.
        """
        return self.__model.item_at(self.__matches.mapToSource(index))

    def __shown_folder(self) -> Folder:
        """The folder shown: the one the reader went to, or the nearest above it that is still there.

        :returns: the folder.
        """
        tree = self.__store.tree
        found = (tree.folder(folder_id) for folder_id in reversed(self.__place))
        return next((folder for folder in found if folder is not None), tree.root)

    def __go_to(self, folder: Folder) -> None:
        """Show a folder, because the reader asked to, and remember it with the catalog, for the current user.

        :param folder: the folder.
        """
        self.__place = self.__place_of(folder)
        if (catalog_id := self.__store.catalog_id) is not None:
            self.__states.save_bookmarks_folder(catalog_id, self.__store.username, folder.folder_id)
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
        self.__show_list()
        for commands in (self.__folder_commands, self.__item_commands, self.__match_commands):
            commands.refresh()

    def __on_folder_chosen(self, current: QModelIndex) -> None:
        """Show the folder the reader went to on the left.

        :param current: its row.
        """
        folder = self.__folder_at(current)
        if not self.__is_following and isinstance(folder, Folder):
            self.__go_to(folder)
            self.__end_search()

    def __note_expanded(self, index: QModelIndex, is_expanded: bool) -> None:
        """Remember which folders are open on the left.

        :param index: the folder's row.
        :param is_expanded: whether it was opened.
        """
        folder = cast(Folder, self.__folder_at(index))
        (self.__expanded.add if is_expanded else self.__expanded.discard)(folder.folder_id)

    def __on_double_clicked(self, item: Item | None) -> None:
        """Enter a folder, or open a bookmark.

        :param item: what the row clicked shows.
        """
        if isinstance(item, Folder):
            self.__go_to(item)
        elif isinstance(item, Bookmark):
            self.__opener.open(item.uid)

    # endregion

    # region the search

    @property
    def __is_searching(self) -> bool:
        """Whether the line holds text, so what matches it is shown."""
        return bool(self.__search_line.text.strip())

    @property
    def __shown_view(self) -> BookmarksListView:
        """The list shown."""
        ui = self.__ui
        return ui.matches_view if ui.list_stack.currentWidget() is ui.matches_view else ui.items_view

    @property
    def __shown_menu(self) -> HeaderSectionsMenu:
        """The columns' menu of the list shown."""
        return self.__matches_menu if self.__shown_view is self.__ui.matches_view else self.__items_menu

    def __show_list(self) -> None:
        """Show what the line finds, or the folder when it holds nothing."""
        ui, is_searching = self.__ui, self.__is_searching
        view, menu = (ui.matches_view, self.__matches_menu) if is_searching else (ui.items_view, self.__items_menu)
        if ui.list_stack.currentWidget() is not view:
            menu.restore_state(self.__shown_menu.save_state())
            ui.list_stack.setCurrentWidget(view)
        found = is_searching and not self.__search_line.matches_nothing
        self.__matches.show_matches(
            matching_bookmarks(self.__store.tree, self.__search_line.parsed.query, self.__records.row) if found else []
        )
        self.__show_details()

    def __end_search(self) -> None:
        """Empty the line, which shows the folder again; a text not applied yet goes too."""
        if self.__ui.search_edit.text() or self.__is_searching:
            self.__search_line.set_text("")

    # endregion

    # region the details pane

    def __show_details(self) -> None:
        """Show the details of what is selected on the right: one bookmark or folder, or how many items; those of the
        folder shown when nothing is, or nothing's in what a search found."""
        ui = self.__ui
        items = (
            self.__match_commands.selected_items()
            if self.__is_searching
            else self.__item_commands.selected_items() or [self.__shown_folder()]
        )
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
        """Show the current user's bookmarks of the catalog opened, at the folder they left them at, or nothing with
        none open. Another user becoming the current one is shown theirs the same way."""
        catalog_id = self.__store.catalog_id
        self.__ui.splitter.setVisible(catalog_id is not None)
        self.__expanded = {TOP_LEVEL}
        username = self.__store.username
        folder_id = self.__states.load(catalog_id).bookmarks_folder(username) if catalog_id is not None else TOP_LEVEL
        folder = self.__store.tree.folder(folder_id)
        self.__place = self.__place_of(folder) if folder is not None else (TOP_LEVEL, folder_id)
        self.__end_search()
        self.__follow()

    def __on_records_read(self) -> None:
        """Draw what the catalog holds of the bookmarks anew."""
        self.__model.refresh_held()
        self.__show_list()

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
            COLUMNS_STATE_KEY: encode_bytes(self.__shown_menu.save_state()),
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
        menu = self.__shown_menu
        covered = saved_column_count(columns) if menu.restore_state(columns) else 0
        for section, column in enumerate(RECORD_COLUMNS, FIRST_RECORD_COLUMN):
            if section >= covered and column in DEFAULT_HIDDEN:
                self.__shown_view.header().setSectionHidden(section, True)

    # endregion
