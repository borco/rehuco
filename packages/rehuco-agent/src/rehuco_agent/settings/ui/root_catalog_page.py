"""Roots › Root Catalog settings page: how the Roots view drives the Documents preview (#457), and the default name of a
root's temporary folder (#739)."""

from typing import Final

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget
from rehuco_core import DEFAULT_TEMPORARY_FOLDER, temporary_folder_problem

from ...fields.colors import ERROR_COLOR
from ..persistent_settings import persistent_settings
from ..root_catalog_settings import DEFAULT_AUTO_PREVIEW, shared_root_catalog_settings
from .root_catalog_page_ui import Ui_RootCatalogPage


class RootCatalogPage(QWidget):
    """Configure whether the Roots view previews the record of the row it stands on, and what a root's temporary folder
    is called when its file names none.

    The choices are staged until :meth:`save_changes` writes them, like every settings page here. **The preview can
    also be saved behind the page's back**, by the Root Catalog menu, which applies it as it is clicked. The page says
    so (:attr:`saved_changed`) and the dialog rebases it: a page with no edit shows the new saved value and stays
    clean; a page with an edit keeps it, and it stops being one if it now equals the saved value.

    **A name that cannot be a temporary folder's is never saved**: its reason is shown under the field, and nothing is
    applied until it is fixed or reset (:meth:`can_save`).

    :param parent: optional Qt parent.
    """

    saved_changed = Signal()
    """Emitted whenever a saved value changes -- by this page's Apply or the menu's toggle."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.__ui: Final = Ui_RootCatalogPage()
        self.__ui.setupUi(self)
        self.__ui.temporary_folder_problem_label.setStyleSheet(f"color: {ERROR_COLOR};")
        self.__ui.temporary_folder_edit.textChanged.connect(self.__show_problem)
        self.drop_changes()
        self.__show_problem()
        settings = shared_root_catalog_settings()
        settings.auto_preview_changed.connect(lambda _value: self.saved_changed.emit())
        settings.temporary_folder_changed.connect(lambda _value: self.saved_changed.emit())

    def __temporary_folder(self) -> str:
        """The staged name of the temporary folder."""
        return self.__ui.temporary_folder_edit.text().strip()

    def __show_problem(self) -> None:
        """Say under the field why its name cannot be a temporary folder's, or nothing."""
        label = self.__ui.temporary_folder_problem_label
        label.setText(temporary_folder_problem(self.__temporary_folder()))
        label.setVisible(bool(label.text()))

    def can_save(self) -> bool:
        """Whether the staged values may be saved: the name can be a temporary folder's."""
        return not temporary_folder_problem(self.__temporary_folder())

    def is_dirty(self) -> bool:
        """Whether a staged choice differs from what is saved."""
        settings = shared_root_catalog_settings()
        return (
            self.__ui.auto_preview_check_box.isChecked() != settings.auto_preview
            or self.__temporary_folder() != settings.temporary_folder
        )

    def save_changes(self) -> None:
        """Apply the staged choices, to every place that shows them, and persist them. Refuses while :meth:`can_save`
        is false."""
        if not self.can_save():
            return
        settings = shared_root_catalog_settings()
        # both read first: setting one is heard at once, and rebases the page
        preview, name = self.__ui.auto_preview_check_box.isChecked(), self.__temporary_folder()
        settings.auto_preview = preview
        settings.temporary_folder = name
        settings.save(persistent_settings())

    def drop_changes(self) -> None:
        """Discard the staged edits, re-seeding the page from the shared settings."""
        settings = shared_root_catalog_settings()
        self.__ui.auto_preview_check_box.setChecked(settings.auto_preview)
        self.__ui.temporary_folder_edit.setText(settings.temporary_folder)

    def seed_defaults(self) -> None:
        """Stage the factory values (#342)."""
        self.__ui.auto_preview_check_box.setChecked(DEFAULT_AUTO_PREVIEW)
        self.__ui.temporary_folder_edit.setText(DEFAULT_TEMPORARY_FOLDER)
