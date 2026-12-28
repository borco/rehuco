"""Tests for RootCatalogPage: the Roots › Root Catalog settings page (#457)."""

from pathlib import Path

from PySide6.QtWidgets import QCheckBox, QFileDialog, QLabel, QLineEdit, QPushButton
from pytest import fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.bookmarks.bookmarks_store import shared_bookmarks_store
from rehuco_agent.settings.identity_settings import shared_identity_settings
from rehuco_agent.settings.root_catalog_settings import shared_root_catalog_settings
from rehuco_agent.settings.ui import root_catalog_page
from rehuco_agent.settings.ui.root_catalog_page import BOOKMARKS_FILE_PROBLEM, NO_CATALOG_PLACEHOLDER, RootCatalogPage
from rehuco_agent.settings.ui.settings_dialog import SettingsDialog
from rehuco_agent.settings.ui.settings_page import ExternallySavedPage, SaveGatedPage, SettingsPage
from rehuco_core import DEFAULT_TEMPORARY_FOLDER, RehucoFile, temporary_folder_problem

from rehuco_agent_tests.bookmarks_isolation import user_bookmarks_path
from rehuco_agent_tests.conftest import FakeSettings


@fixture(name="stored")
def stored_fixture(mocker: MockerFixture) -> FakeSettings:
    """Stand in for ``persistent_settings()`` so an Apply never touches real storage.

    :param mocker: pytest-mock fixture.
    :returns: the store the page writes to.
    """
    fake = FakeSettings()
    mocker.patch.object(root_catalog_page, "persistent_settings", return_value=fake)
    return fake


@fixture(name="page")
def page_fixture(qtbot: QtBot, stored: FakeSettings) -> RootCatalogPage:
    """A page seeded from the shared setting.

    :param qtbot: pytest-qt fixture.
    :param stored: the store an Apply writes to.
    :returns: the page.
    """
    del stored
    built = RootCatalogPage()
    qtbot.addWidget(built)
    return built


def box(page: RootCatalogPage) -> QCheckBox:
    """The page's one checkbox.

    :param page: the page.
    :returns: the box.
    """
    found = page.findChild(QCheckBox, "auto_preview_check_box")
    assert found is not None
    return found


def test_the_page_is_a_settings_page_and_says_when_it_is_saved_elsewhere(page: RootCatalogPage) -> None:
    """The dialog treats it as any page, and the optional hook is how it hears of a menu change.

    **Test steps:**

    * check the page against the three protocols, the last saying when it cannot be saved (#739)
    * verify they hold
    """
    assert isinstance(page, SettingsPage)
    assert isinstance(page, ExternallySavedPage)
    assert isinstance(page, SaveGatedPage)


def test_a_fresh_page_shows_the_saved_choice_and_is_clean(page: RootCatalogPage) -> None:
    """Nothing staged yet: the box shows what is applied.

    **Test steps:**

    * build the page over the default setting
    * verify the box is checked and the page is clean
    """
    assert box(page).isChecked()
    assert not page.is_dirty()


def test_a_staged_edit_makes_the_page_dirty_until_it_is_applied(page: RootCatalogPage, stored: FakeSettings) -> None:
    """Ticking the box is an edit; Apply makes it the setting, persists it, and the page is clean again.

    **Test steps:**

    * untick the box, verify the page is dirty and the setting unchanged
    * apply, verify the setting is off, it was written to the store, and the page is clean
    """
    settings = shared_root_catalog_settings()
    box(page).setChecked(False)

    assert page.is_dirty()
    assert settings.auto_preview is True

    page.save_changes()

    assert settings.auto_preview is False
    assert not page.is_dirty()
    stored.beginGroup("root_catalog")
    assert stored.value("auto_preview") is False


def test_dropping_a_staged_edit_shows_the_saved_choice_again(page: RootCatalogPage) -> None:
    """Reset puts back what is applied.

    **Test steps:**

    * untick the box and drop the edit
    * verify the box is checked again and the page is clean
    """
    box(page).setChecked(False)

    page.drop_changes()

    assert box(page).isChecked()
    assert not page.is_dirty()


def test_the_factory_choice_is_staged_over_a_saved_one(page: RootCatalogPage) -> None:
    """Defaults stage the factory value like typing: nothing is saved until Apply decides.

    **Test steps:**

    * apply a choice of off, then ask for the defaults
    * verify the box is checked, the page is dirty, and the setting is still off
    """
    box(page).setChecked(False)
    page.save_changes()

    page.seed_defaults()

    assert box(page).isChecked()
    assert page.is_dirty()
    assert shared_root_catalog_settings().auto_preview is False


def test_the_page_says_so_whenever_the_saved_choice_changes(qtbot: QtBot, page: RootCatalogPage) -> None:
    """The menu applies the setting at once: the page, which saves on Apply, is told so it can be rebased.

    **Test steps:**

    * change the shared setting as the menu does, and then apply the page
    * verify the page said the saved choice changed each time
    """
    settings = shared_root_catalog_settings()

    with qtbot.waitSignal(page.saved_changed, timeout=1000):
        settings.auto_preview = False

    box(page).setChecked(True)
    with qtbot.waitSignal(page.saved_changed, timeout=1000):
        page.save_changes()


# region the temporary folder (#739)


def name_edit(page: RootCatalogPage) -> QLineEdit:
    """The field of the temporary folder's default name.

    :param page: the page.
    :returns: the field.
    """
    found = page.findChild(QLineEdit, "temporary_folder_edit")
    assert found is not None
    return found


def problem_label(page: RootCatalogPage) -> QLabel:
    """The line under the field saying why its name cannot be used.

    :param page: the page.
    :returns: the label.
    """
    found = page.findChild(QLabel, "temporary_folder_problem_label")
    assert found is not None
    return found


def test_the_temporary_folders_name_is_staged_applied_dropped_and_reset(
    page: RootCatalogPage, stored: FakeSettings
) -> None:
    """The name is staged like any edit: applied and persisted by Apply, put back by Reset, and the app's own by
    Defaults.

    **Test steps:**

    * type a name with spaces around it, and verify the page is dirty and the setting unchanged
    * apply, and verify the setting and the store have the name alone and the page is clean
    * type another and drop it; then ask for the defaults, and verify what the field says each time
    """
    settings = shared_root_catalog_settings()
    assert name_edit(page).text() == DEFAULT_TEMPORARY_FOLDER
    name_edit(page).setText(" __STAGE ")
    assert page.is_dirty()
    assert settings.temporary_folder == DEFAULT_TEMPORARY_FOLDER

    page.save_changes()

    assert settings.temporary_folder == "__STAGE"
    assert not page.is_dirty()
    stored.beginGroup("root_catalog")
    assert stored.value("temporary_folder") == "__STAGE"

    name_edit(page).setText("__OTHER")
    page.drop_changes()
    assert name_edit(page).text() == "__STAGE"
    page.seed_defaults()
    assert name_edit(page).text() == DEFAULT_TEMPORARY_FOLDER
    assert page.is_dirty()


@mark.parametrize("name", ["", "a/b", ".hidden", "x"])
def test_a_name_that_cannot_be_used_says_why_and_is_never_saved(
    page: RootCatalogPage, stored: FakeSettings, name: str
) -> None:
    """Apply keeps the saved name while the field's cannot name a folder, and the reason stands under the field.

    **Test steps:**

    * type the name, untick the preview, and apply
    * verify the reason is shown, the page cannot be saved, and nothing was applied or persisted
    * type a usable name and verify the reason is gone and the page can be saved
    """
    settings = shared_root_catalog_settings()
    assert problem_label(page).isHidden()
    name_edit(page).setText(name)
    box(page).setChecked(False)

    assert problem_label(page).text() == temporary_folder_problem(name) != ""
    assert not problem_label(page).isHidden()
    assert not page.can_save()
    page.save_changes()
    assert settings.temporary_folder == DEFAULT_TEMPORARY_FOLDER
    assert settings.auto_preview is True
    stored.beginGroup("root_catalog")
    assert stored.value("temporary_folder") is None

    name_edit(page).setText("__STAGE")
    assert problem_label(page).isHidden()
    assert page.can_save()


def test_both_edits_are_applied_when_the_page_is_rebased_meanwhile(page: RootCatalogPage) -> None:
    """Setting the preview is heard at once, and the dialog rebases the page then: the name typed is still applied.

    **Test steps:**

    * have the page drop its edits whenever it says the saved values changed, as a rebase can
    * untick the preview, type a name and apply
    * verify both were applied
    """
    page.saved_changed.connect(page.drop_changes)
    box(page).setChecked(False)
    name_edit(page).setText("__STAGE")

    page.save_changes()

    settings = shared_root_catalog_settings()
    assert settings.auto_preview is False
    assert settings.temporary_folder == "__STAGE"


# endregion

# region the bookmarks file (#780)


def bookmarks_edit(page: RootCatalogPage) -> QLineEdit:
    """The field of the open catalog's bookmarks file.

    :param page: the page.
    :returns: the field.
    """
    found = page.findChild(QLineEdit, "bookmarks_file_edit")
    assert found is not None
    return found


def browse_button(page: RootCatalogPage) -> QPushButton:
    """The button that picks the bookmarks file.

    :param page: the page.
    :returns: the button.
    """
    found = page.findChild(QPushButton, "bookmarks_file_browse_button")
    assert found is not None
    return found


@fixture(name="catalog")
def catalog_fixture() -> RehucoFile:
    """An open catalog.

    :returns: it.
    """
    opened = RehucoFile.new()
    shared_bookmarks_store().open_catalog(opened)
    return opened


@fixture(name="file")
def file_fixture() -> str:
    """A file named by its whole path on this platform.

    :returns: the path.
    """
    return str(Path(Path.cwd().anchor) / "share" / "bookmarks.json")


def test_with_no_catalog_open_there_is_no_file_to_choose(page: RootCatalogPage) -> None:
    """**Test steps:**

    * build the page with no catalog open, ask for the defaults, and apply
    * verify the field and its button are disabled, it says why, and nothing was chosen for any catalog
    * open a catalog and close it, and verify the field follows
    """
    assert not bookmarks_edit(page).isEnabled() and not browse_button(page).isEnabled()
    assert bookmarks_edit(page).placeholderText() == NO_CATALOG_PLACEHOLDER
    page.seed_defaults()
    assert not page.is_dirty()
    page.save_changes()
    assert shared_root_catalog_settings().bookmarks_files == {}

    shared_bookmarks_store().open_catalog(RehucoFile.new())
    assert bookmarks_edit(page).isEnabled() and browse_button(page).isEnabled()
    shared_bookmarks_store().close_catalog()
    assert not bookmarks_edit(page).isEnabled()


def test_the_open_catalogs_file_is_staged_applied_dropped_and_reset(
    catalog: RehucoFile, page: RootCatalogPage, stored: FakeSettings, file: str
) -> None:
    """**Test steps:**

    * verify the empty field shows the default file behind it
    * type a path with spaces around it: verify the page is dirty and nothing is chosen
    * apply: verify it is chosen for the open catalog and persisted, and the page is clean
    * type another and drop it, then ask for the defaults: verify what the field says each time
    """
    settings = shared_root_catalog_settings()
    assert bookmarks_edit(page).placeholderText() == str(user_bookmarks_path(catalog.rehuco_id))
    bookmarks_edit(page).setText(f" {file} ")
    assert page.is_dirty()
    assert settings.bookmarks_file(catalog.rehuco_id, shared_identity_settings().current_username) == ""

    page.save_changes()

    assert settings.bookmarks_file(catalog.rehuco_id, shared_identity_settings().current_username) == file
    assert not page.is_dirty()
    stored.beginGroup("root_catalog")
    assert str(catalog.rehuco_id) in stored.value("user_bookmarks_files")

    bookmarks_edit(page).setText("other")
    page.drop_changes()
    assert bookmarks_edit(page).text() == file
    page.seed_defaults()
    assert bookmarks_edit(page).text() == ""
    assert page.is_dirty()


@mark.usefixtures("catalog")
def test_a_path_that_is_not_whole_says_why_and_is_never_saved(page: RootCatalogPage) -> None:
    """**Test steps:**

    * type a bare file name and apply
    * verify the reason is shown, the page cannot be saved, and nothing was chosen
    * clear the field and verify the reason is gone
    """
    label = page.findChild(QLabel, "bookmarks_file_problem_label")
    assert label is not None and label.isHidden()
    bookmarks_edit(page).setText("bookmarks.json")

    assert label.text() == BOOKMARKS_FILE_PROBLEM and not label.isHidden()
    assert not page.can_save()
    page.save_changes()
    assert shared_root_catalog_settings().bookmarks_files == {}

    bookmarks_edit(page).clear()
    assert label.isHidden() and page.can_save()


@mark.usefixtures("catalog")
def test_browse_stages_the_file_picked_and_a_cancel_leaves_the_field(
    mocker: MockerFixture, page: RootCatalogPage, file: str
) -> None:
    """A file that is there is picked without a question about overwriting it.

    **Test steps:**

    * pick a file, then cancel a second pick
    * verify the field has the file both times, and how the dialog was opened
    """
    dialog = mocker.patch.object(QFileDialog, "getSaveFileName", return_value=(file, ""))
    browse_button(page).click()
    assert bookmarks_edit(page).text() == file

    dialog.return_value = ("", "")
    browse_button(page).click()
    assert bookmarks_edit(page).text() == file
    assert dialog.call_args.args[2] == file
    assert dialog.call_args.kwargs["options"] == QFileDialog.Option.DontConfirmOverwrite


def test_a_path_staged_for_one_catalog_is_not_saved_for_the_next(
    qtbot: QtBot, catalog: RehucoFile, page: RootCatalogPage, file: str
) -> None:
    """In the dialog, which keeps a page's edits when its saved values change behind its back.

    **Test steps:**

    * put the page in a settings dialog, stage a path for the open catalog and an edit in another frame
    * open another catalog, one with a file of its own chosen
    * verify the field shows that catalog's file, the other frame keeps its edit, and Apply chose nothing for either
    """
    settings = shared_root_catalog_settings()
    other = RehucoFile.new()
    chosen = f"{file}.other"
    settings.set_bookmarks_file(other.rehuco_id, shared_identity_settings().current_username, chosen)
    dialog = SettingsDialog()
    qtbot.addWidget(dialog)
    dialog.add_page("Roots", "Root Catalog", page)
    bookmarks_edit(page).setText(file)
    box(page).setChecked(False)

    shared_bookmarks_store().open_catalog(other)

    assert bookmarks_edit(page).text() == chosen
    assert not box(page).isChecked()
    page.save_changes()
    assert settings.bookmarks_files == {user_bookmarks_path(other.rehuco_id).name: chosen}
    assert settings.bookmarks_file(catalog.rehuco_id, shared_identity_settings().current_username) == ""


def test_a_change_of_the_user_shows_their_file_and_drops_a_path_staged_for_the_one_before(
    catalog: RehucoFile, page: RootCatalogPage, file: str
) -> None:
    """**Test steps:**

    * choose a file, stage another, and change the current user
    * verify the field is empty over the new user's default file, and applying chooses nothing for them
    * choose one for them and change back: verify the first user's file is shown
    """
    settings, identity = shared_root_catalog_settings(), shared_identity_settings()
    first = identity.current_username
    settings.set_bookmarks_file(catalog.rehuco_id, first, file)
    bookmarks_edit(page).setText(f"{file}.staged")

    identity.current_username = "someone else"

    assert bookmarks_edit(page).text() == ""
    assert bookmarks_edit(page).placeholderText().endswith(f"{catalog.rehuco_id}.user-someone_else.bookmarks.json")
    assert not page.is_dirty()
    page.save_changes()
    assert settings.bookmarks_file(catalog.rehuco_id, "someone else") == ""

    bookmarks_edit(page).setText(f"{file}.other")
    page.save_changes()
    assert settings.bookmarks_file(catalog.rehuco_id, "someone else") == f"{file}.other"
    identity.current_username = first
    assert bookmarks_edit(page).text() == file


# endregion
