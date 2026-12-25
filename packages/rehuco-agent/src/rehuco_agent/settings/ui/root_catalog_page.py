"""Roots › Root Catalog settings page: how the Roots view drives the Documents preview (#457), the default name of a
root's temporary folder (#739), and the file of the current user's bookmarks of the open catalog (#780)."""

from pathlib import Path
from typing import Final

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QFileDialog, QWidget
from rehuco_core import DEFAULT_TEMPORARY_FOLDER, temporary_folder_problem

from ...bookmarks.bookmarks_store import default_bookmarks_path, shared_bookmarks_store
from ...fields.colors import ERROR_COLOR
from ..identity_settings import shared_identity_settings
from ..persistent_settings import persistent_settings
from ..root_catalog_settings import DEFAULT_AUTO_PREVIEW, shared_root_catalog_settings
from .root_catalog_page_ui import Ui_RootCatalogPage

BOOKMARKS_FILE_PROBLEM: Final = "Name the file by its whole path, or leave this empty."
NO_CATALOG_PLACEHOLDER: Final = "No catalog is open"


class RootCatalogPage(QWidget):
    """Configure whether the Roots view previews the record of the row it stands on, what a root's temporary folder is
    called when its file names none, and which file holds the current user's bookmarks of the open catalog on this
    machine.

    The choices are staged until :meth:`save_changes` writes them, like every settings page here. **The preview can
    also be saved behind the page's back**, by the Root Catalog menu, which applies it as it is clicked. The page says
    so (:attr:`saved_changed`) and the dialog rebases it: a page with no edit shows the new saved value and stays
    clean; a page with an edit keeps it, and it stops being one if it now equals the saved value.

    **A name that cannot be a temporary folder's is never saved**: its reason is shown under the field, and nothing is
    applied until it is fixed or reset (:meth:`can_save`). A bookmarks file not named by its whole path is refused the
    same way.

    **The bookmarks file is the current user's for the open catalog**: with none open its field is empty and disabled,
    and opening another catalog, or changing the user, drops a path staged for the one before.

    :param parent: optional Qt parent.
    """

    saved_changed = Signal()
    """Emitted whenever a saved value changes -- by this page's Apply, the menu's toggle, another catalog opened or
    another current user."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.__ui: Final = Ui_RootCatalogPage()
        self.__ui.setupUi(self)
        self.__ui.temporary_folder_problem_label.setStyleSheet(f"color: {ERROR_COLOR};")
        self.__ui.bookmarks_file_problem_label.setStyleSheet(f"color: {ERROR_COLOR};")
        self.__ui.temporary_folder_edit.textChanged.connect(self.__show_problem)
        self.__ui.bookmarks_file_edit.textChanged.connect(self.__show_problem)
        self.__ui.bookmarks_file_browse_button.clicked.connect(self.__on_browse_clicked)
        self.drop_changes()
        self.__show_problem()
        settings = shared_root_catalog_settings()
        settings.auto_preview_changed.connect(lambda _value: self.saved_changed.emit())
        settings.temporary_folder_changed.connect(lambda _value: self.saved_changed.emit())
        settings.bookmarks_files_changed.connect(lambda _value: self.saved_changed.emit())
        shared_bookmarks_store().catalog_changed.connect(self.__on_bookmarks_owner_changed)
        shared_identity_settings().current_username_changed.connect(self.__on_bookmarks_owner_changed)

    def __temporary_folder(self) -> str:
        """The staged name of the temporary folder."""
        return self.__ui.temporary_folder_edit.text().strip()

    def __bookmarks_file(self) -> str:
        """The staged path of the current user's bookmarks of the open catalog."""
        return self.__ui.bookmarks_file_edit.text().strip()

    @staticmethod
    def __saved_bookmarks_file() -> str:
        """The saved path of the current user's bookmarks of the open catalog; empty when there is none, or no catalog
        is open."""
        catalog_id = shared_bookmarks_store().catalog_id
        if catalog_id is None:
            return ""
        return shared_root_catalog_settings().bookmarks_file(catalog_id, shared_identity_settings().current_username)

    def __bookmarks_file_problem(self) -> str:
        """Why the staged path cannot be the bookmarks'; empty when it can."""
        path = self.__bookmarks_file()
        return "" if not path or Path(path).is_absolute() else BOOKMARKS_FILE_PROBLEM

    def __show_problem(self) -> None:
        """Say under each field why what it holds cannot be used, or nothing."""
        for label, problem in (
            (self.__ui.temporary_folder_problem_label, temporary_folder_problem(self.__temporary_folder())),
            (self.__ui.bookmarks_file_problem_label, self.__bookmarks_file_problem()),
        ):
            label.setText(problem)
            label.setVisible(bool(problem))

    def __show_bookmarks_file(self) -> None:
        """Show the saved path of the current user's bookmarks of the open catalog, over the one used without it."""
        catalog_id = shared_bookmarks_store().catalog_id
        edit = self.__ui.bookmarks_file_edit
        edit.setText(self.__saved_bookmarks_file())
        edit.setPlaceholderText(
            NO_CATALOG_PLACEHOLDER
            if catalog_id is None
            else str(default_bookmarks_path(catalog_id, shared_identity_settings().current_username))
        )
        edit.setEnabled(catalog_id is not None)
        self.__ui.bookmarks_file_browse_button.setEnabled(catalog_id is not None)

    def __on_bookmarks_owner_changed(self) -> None:
        """Show the catalog now open, or the user now current; a path staged for the one before is dropped, or it would
        be saved for this one."""
        self.__show_bookmarks_file()
        self.saved_changed.emit()

    def __on_browse_clicked(self) -> None:
        """Pick the bookmarks file, one that is there or a new one, leaving a canceled pick untouched."""
        start = self.__bookmarks_file() or self.__ui.bookmarks_file_edit.placeholderText()
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Bookmarks File",
            start,
            "Bookmarks (*.json);;All files (*)",
            # a file that is there is read, not overwritten
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if path:
            self.__ui.bookmarks_file_edit.setText(path)

    def can_save(self) -> bool:
        """Whether the staged values may be saved: the name can be a temporary folder's, the path a bookmarks file's."""
        return not temporary_folder_problem(self.__temporary_folder()) and not self.__bookmarks_file_problem()

    def is_dirty(self) -> bool:
        """Whether a staged choice differs from what is saved."""
        settings = shared_root_catalog_settings()
        return (
            self.__ui.auto_preview_check_box.isChecked() != settings.auto_preview
            or self.__temporary_folder() != settings.temporary_folder
            or self.__bookmarks_file() != self.__saved_bookmarks_file()
        )

    def save_changes(self) -> None:
        """Apply the staged choices, to every place that shows them, and persist them. Refuses while :meth:`can_save`
        is false."""
        if not self.can_save():
            return
        settings = shared_root_catalog_settings()
        # all read first: setting one is heard at once, and rebases the page
        preview, name = self.__ui.auto_preview_check_box.isChecked(), self.__temporary_folder()
        bookmarks_file, catalog_id = self.__bookmarks_file(), shared_bookmarks_store().catalog_id
        settings.auto_preview = preview
        settings.temporary_folder = name
        if catalog_id is not None:
            settings.set_bookmarks_file(catalog_id, shared_identity_settings().current_username, bookmarks_file)
        settings.save(persistent_settings())

    def drop_changes(self) -> None:
        """Discard the staged edits, re-seeding the page from the shared settings."""
        settings = shared_root_catalog_settings()
        self.__ui.auto_preview_check_box.setChecked(settings.auto_preview)
        self.__ui.temporary_folder_edit.setText(settings.temporary_folder)
        self.__show_bookmarks_file()

    def seed_defaults(self) -> None:
        """Stage the factory values (#342)."""
        self.__ui.auto_preview_check_box.setChecked(DEFAULT_AUTO_PREVIEW)
        self.__ui.temporary_folder_edit.setText(DEFAULT_TEMPORARY_FOLDER)
        self.__ui.bookmarks_file_edit.clear()
