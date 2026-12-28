"""The **Add Bookmark** and **Edit Bookmark** dialog ([[plugins#bookmarks]], #782)."""

from enum import Enum, auto
from typing import Final

from PySide6.QtCore import QModelIndex, Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QWidget
from rehuco_core.bookmarks import TOP_LEVEL, Folder, ItemKind

from ..svg_icon_cache import SvgIconCache
from .bookmark_dialog_ui import Ui_BookmarkDialog
from .bookmark_name_delegate import GLYPHS, BookmarkNameDelegate
from .bookmarks_folders_model import BookmarksFoldersModel
from .bookmarks_store import BookmarksStore
from .bookmarks_tree_model import TOP_ROW_NAME, BookmarksTreeModel

NEW_FOLDER_NAME: Final = "New Folder"
CHOOSE_TEXT: Final = "Choose…"

CHOOSE: Final = 1
"""What the *Choose…* entry of the drop-down carries, told from a folder's id by not being a text."""


class BookmarkOutcome(Enum):
    """How the dialog was left, other than with nothing to do."""

    SAVE = auto()
    REMOVE = auto()


class BookmarkDialog(QDialog):
    """A bookmark's name and folder, asked for as Firefox does: a drop-down of the top level, the recent folders and
    *Choose…*, and beneath it, when unfolded, the folder tree with **New Folder**.

    The dialog changes nothing itself but **New Folder**, which creates its folder at once, and which stays whatever
    the dialog is left with. The rest is read from it once it is closed (:attr:`outcome`).

    :param store: the bookmarks, whose folders are shown.
    :param name: what the *Name* field starts with.
    :param folder_id: the folder chosen at first.
    :param is_edit: whether the record is bookmarked already: *Edit Bookmark*, with *Remove Bookmark* in place of
        *Cancel*.
    :param show_editor: what the *Show editor when saving* box starts as.
    :param parent: optional Qt parent.
    """

    def __init__(  # pylint: disable=too-many-arguments
        self,
        store: BookmarksStore,
        *,
        name: str,
        folder_id: str,
        is_edit: bool,
        show_editor: bool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.__store: Final = store
        self.__folder_id = folder_id
        self.__outcome: BookmarkOutcome | None = None
        self.__icons: Final = SvgIconCache()

        self.__ui: Final = Ui_BookmarkDialog()
        self.__ui.setupUi(self)
        self.setWindowTitle("Edit Bookmark" if is_edit else "Add Bookmark")
        self.__ui.name_edit.setText(name)
        self.__ui.name_edit.selectAll()
        self.__ui.show_editor_check.setChecked(show_editor)
        buttons = self.__ui.button_box
        if is_edit:
            remove = buttons.addButton("&Remove Bookmark", QDialogButtonBox.ButtonRole.DestructiveRole)
            remove.setAutoDefault(False)
            remove.clicked.connect(self.__on_remove_clicked)
        else:
            buttons.addButton(QDialogButtonBox.StandardButton.Cancel)

        self.__model: Final = BookmarksTreeModel(store, parent=self)
        self.__folders: Final = BookmarksFoldersModel(self.__model, self)
        view = self.__ui.folders_view
        view.setModel(self.__folders)
        view.setItemDelegate(BookmarkNameDelegate(view))
        view.selectionModel().currentChanged.connect(self.__on_folder_chosen)
        # after the views' own, which the models' reset closes and clears
        store.tree_reset.connect(self.__show_folder)
        # a folder named in place is listed under its new name
        store.changed.connect(self.__refill_locations)

        self.__ui.unfold_button.toggled.connect(self.__unfold)
        self.__ui.location_combo.activated.connect(self.__on_location_activated)
        self.__ui.new_folder_button.clicked.connect(self.__on_new_folder_clicked)
        self.accepted.connect(self.__on_accepted)
        self.__show_folder()
        self.__unfold(False)

    @property
    def outcome(self) -> BookmarkOutcome | None:
        """What was asked for; ``None`` when the dialog was left without saving."""
        return self.__outcome

    @property
    def name(self) -> str:
        """The name typed."""
        return self.__ui.name_edit.text()

    @property
    def folder_id(self) -> str:
        """The folder chosen; the top level for one that is gone."""
        return self.__folder_id if self.__store.tree.folder(self.__folder_id) is not None else TOP_LEVEL

    @property
    def show_editor(self) -> bool:
        """Whether *Show editor when saving* is checked."""
        return self.__ui.show_editor_check.isChecked()

    def __on_accepted(self) -> None:
        """Note that *Save* was asked for."""
        self.__outcome = BookmarkOutcome.SAVE

    def __on_remove_clicked(self) -> None:
        """Leave the dialog asking for the bookmark's removal."""
        self.__outcome = BookmarkOutcome.REMOVE
        self.done(QDialog.DialogCode.Rejected)

    def __show_folder(self) -> None:
        """Show the chosen folder in the drop-down and in the tree."""
        folder_id = self.folder_id
        self.__fill_locations(folder_id)
        found = self.__store.tree.folder(folder_id)
        # the chosen folder is one the tree has; the root stands in where the type allows none
        folder = found if found is not None else self.__store.tree.root
        view = self.__ui.folders_view
        index = self.__index_of(folder)
        view.expand(self.__index_of(self.__store.tree.root))
        above = folder.parent
        while above is not None:
            view.expand(self.__index_of(above))
            above = above.parent
        view.setCurrentIndex(index)
        view.scrollTo(index)

    def __index_of(self, folder: Folder) -> QModelIndex:
        """A folder's row in the tree shown.

        :param folder: the folder.
        :returns: the row.
        """
        return self.__folders.mapFromSource(self.__model.index_of(folder))

    def __refill_locations(self) -> None:
        """List the folders anew after a change to the tree."""
        self.__fill_locations(self.folder_id)

    def __fill_locations(self, chosen: str) -> None:
        """List the top level, the recent folders and then *Choose…*, as Firefox does, the chosen one selected. A
        folder reads its name alone.

        :param chosen: the chosen folder's id, listed after the recent ones when it is not one of them.
        """
        combo = self.__ui.location_combo
        icon = self.__icons.icon(GLYPHS[ItemKind.FOLDER], self.palette().color(QPalette.ColorRole.Text))
        combo.clear()
        combo.addItem(icon, TOP_ROW_NAME, TOP_LEVEL)
        listed = [folder_id for folder_id in dict.fromkeys((*self.__store.recent_folders(), chosen)) if folder_id]
        folders = [folder for folder_id in listed if (folder := self.__store.tree.folder(folder_id)) is not None]
        if folders:
            combo.insertSeparator(combo.count())
        for folder in folders:
            combo.addItem(icon, folder.name, folder.folder_id)
        combo.insertSeparator(combo.count())
        combo.addItem(CHOOSE_TEXT, CHOOSE)
        combo.setCurrentIndex(combo.findData(chosen))

    def __unfold(self, is_unfolded: bool) -> None:
        """Show or hide the folder tree and what goes with it.

        :param is_unfolded: whether to show them.
        """
        self.__ui.unfold_button.setChecked(is_unfolded)
        self.__ui.unfold_button.setArrowType(Qt.ArrowType.UpArrow if is_unfolded else Qt.ArrowType.DownArrow)
        self.__ui.folders_view.setVisible(is_unfolded)
        self.__ui.new_folder_button.setVisible(is_unfolded)
        self.__ui.main_layout.activate()
        self.resize(self.width(), self.sizeHint().height())

    def __on_location_activated(self, row: int) -> None:
        """Take the folder picked from the drop-down, or unfold the tree to pick one.

        :param row: the entry picked.
        """
        data = self.__ui.location_combo.itemData(row)
        if data == CHOOSE:
            self.__unfold(True)
        else:
            self.__folder_id = str(data)
        self.__show_folder()

    def __on_folder_chosen(self, current: QModelIndex) -> None:
        """Take the folder clicked in the tree.

        :param current: its row.
        """
        folder = self.__model.item_at(self.__folders.mapToSource(current))
        if isinstance(folder, Folder) and folder.folder_id != self.__folder_id:
            self.__folder_id = folder.folder_id
            self.__fill_locations(folder.folder_id)

    def __on_new_folder_clicked(self) -> None:
        """Create a folder inside the chosen one, choose it, and let it be named in place."""
        folder_id = self.__store.create_folder(NEW_FOLDER_NAME, self.folder_id)
        if folder_id is None:
            return
        self.__folder_id = folder_id
        self.__show_folder()
        view = self.__ui.folders_view
        view.setFocus()
        view.edit(view.currentIndex())
