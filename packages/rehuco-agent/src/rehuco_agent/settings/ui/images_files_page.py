"""Images / Content Extensions settings page: which files count as one of a resource's content images, inside
its archives and loose in its folder (#222, #294, #650), how large a scan's working images are (#323), and what finds
the regions to redact (#324)."""

from typing import Final

from PySide6.QtWidgets import QWidget
from rehuco_core import CONTENT_IMAGE_EXTENSIONS, MAX_WORKING_IMAGE_SIZE, MIN_WORKING_IMAGE_SIZE

from ...item_action_icons import apply_item_action_icons
from ..persistent_settings import persistent_settings
from ..reference_images_settings import ReferenceImagesSettings, normalize_extensions, shared_reference_images_settings
from .images_files_page_ui import Ui_ImagesFilesPage


class ImagesFilesPage(QWidget):
    """What an image *is*, on disk -- which archive entries a reference-images resource counts as its
    images (#222, #294).

    A sibling of `ImagesDisplayPage` under the "Images" group: that half answers how an image is
    *shown*, this one what counts as one. Wraps `ReferenceImagesSettings`
    ([[data-model#resource-scoping]]); the Recycle Bin choice that used to sit beside it on this page
    moved to `FilesPage` once it started governing more than one image's delete (#298).

    The size a scan makes its working images at is a block of its own below the list (#323), and redaction, with the
    detector it takes, one below that (#324). A detector that cannot be used is not saved.

    Staged in the widget until :meth:`save_changes` writes it and persists it.

    :param parent: optional Qt parent.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.__ui: Final = Ui_ImagesFilesPage()
        self.__ui.setupUi(self)
        self.__ui.extensions_editor.defaults = CONTENT_IMAGE_EXTENSIONS
        apply_item_action_icons(self.__ui.extensions_editor)
        # the one range, so the page never offers what loading would clamp
        self.__ui.working_image_size_spin_box.setRange(MIN_WORKING_IMAGE_SIZE, MAX_WORKING_IMAGE_SIZE)
        self.drop_changes()

    def is_dirty(self) -> bool:
        """Whether anything staged differs from what the shared settings currently hold."""
        reference_images = shared_reference_images_settings()
        analysis = reference_images.analysis
        # normalized before the comparison, so a row saving would drop anyway is not yet a change
        # and auto-apply does not tear a fresh insert out from under its open cell (#53)
        return (
            normalize_extensions(self.__ui.extensions_editor.values) != reference_images.content_image_extensions
            or self.__ui.working_image_size_spin_box.value() != reference_images.working_image_size
            or self.__ui.redaction_check_box.isChecked() != analysis.redaction_enabled
            or self.__ui.detector_editor.settings_value() != analysis.detector
        )

    def can_save(self) -> bool:
        """Whether the staged detector can be used."""
        return not self.__ui.detector_editor.problem

    def can_auto_apply(self) -> bool:
        """Whether changes applied as they are made may be applied now: not while a server's address is typed, each
        letter of which would be another server."""
        return not self.__ui.detector_editor.is_typing

    def save_changes(self) -> None:
        """Push what is staged into the shared settings object and persist it; a detector that cannot be used is left as
        saved."""
        reference_images = shared_reference_images_settings()
        if self.can_save():
            reference_images.analysis.detector = self.__ui.detector_editor.settings_value()
        reference_images.analysis.redaction_enabled = self.__ui.redaction_check_box.isChecked()
        reference_images.extensions = normalize_extensions(self.__ui.extensions_editor.values)
        reference_images.working_image_size = self.__ui.working_image_size_spin_box.value()
        reference_images.save(persistent_settings())
        # refilled from the saved set rather than left as typed: normalization can change it (``JPG``
        # becomes ``.jpg``, blanks and duplicates go, an emptied list restores the shipped formats),
        # and a page still showing what was typed would disagree with what an enumeration matches
        self.__show_saved_extensions()

    def drop_changes(self) -> None:
        """Discard what is staged, re-seeding the page from the shared settings object."""
        self.__show_saved_extensions()
        self.__show_scan_and_redaction(shared_reference_images_settings())

    def seed_defaults(self) -> None:
        """Stage the factory values: what an unloaded `ReferenceImagesSettings` resolves to (#342)."""
        factory = ReferenceImagesSettings()
        self.__ui.extensions_editor.values = factory.content_image_extensions
        self.__show_scan_and_redaction(factory)

    def __show_scan_and_redaction(self, settings: ReferenceImagesSettings) -> None:
        """Fill the blocks below the extensions.

        :param settings: the values to show.
        """
        self.__ui.working_image_size_spin_box.setValue(settings.working_image_size)
        self.__ui.redaction_check_box.setChecked(settings.analysis.redaction_enabled)
        self.__ui.detector_editor.set_settings_value(settings.analysis.detector)

    def __show_saved_extensions(self) -> None:
        """Fill the extensions editor with the set the shared reference-images settings resolve to."""
        self.__ui.extensions_editor.values = shared_reference_images_settings().content_image_extensions
