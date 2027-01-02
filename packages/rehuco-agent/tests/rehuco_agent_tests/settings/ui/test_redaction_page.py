"""Tests for RedactionPage: the Images/Redaction settings page (#324, #325)."""

from collections.abc import Iterator
from typing import Any, Final

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QFrame, QLineEdit, QSpinBox, QWidget
from pytest import fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.fields.widgets.redaction_effect import RedactionEffect
from rehuco_agent.settings import reference_images_settings
from rehuco_agent.settings.redaction_rules import RedactionRules
from rehuco_agent.settings.reference_images_settings import (
    AnalysisSettings,
    ReferenceImagesSettings,
    shared_reference_images_settings,
)
from rehuco_agent.settings.ui import redaction_page
from rehuco_agent.settings.ui.redaction_detector_editor import RedactionDetectorEditor
from rehuco_agent.settings.ui.redaction_page import RedactionPage
from rehuco_agent.settings.ui.settings_dialog import SettingsDialog
from rehuco_agent.settings.ui.settings_frame_filter import SettingsFrameFilter
from rehuco_core import MAX_THRESHOLD, MIN_THRESHOLD, PartRule

SERVER: Final = "server:http://localhost:8080/infer"
RULES: Final = RedactionRules(PartRule(False, 10), PartRule(True, 55), PartRule(False, 100), RedactionEffect.SOLID)
"""A choice with every value its own."""


# region fixtures
# Mirrors test_images_files_page.py's FakeSettings exactly -- kept as a separate copy rather than a shared
# import, matching this codebase's settings-test convention.
# pylint: disable=duplicate-code
class FakeSettings:  # pylint: disable=invalid-name,missing-function-docstring,redefined-builtin
    """A minimal in-memory stand-in for the ``QSettings`` group/value API."""

    def __init__(self) -> None:
        self.__data: dict[str, Any] = {}
        self.__group = ""

    def beginGroup(self, name: str) -> None:  # noqa: N802
        self.__group = f"{name}/"

    def endGroup(self) -> None:  # noqa: N802
        self.__group = ""

    def setValue(self, key: str, value: Any) -> None:  # noqa: N802
        self.__data[self.__group + key] = value  # pylint: disable=unsupported-assignment-operation

    def value(self, key: str, default: Any = None, type: Any = None) -> Any:  # noqa: A002, N802
        del type
        return self.__data.get(self.__group + key, default)


# pylint: enable=duplicate-code


@fixture(autouse=True)
def fake_persistent_settings(mocker: MockerFixture) -> FakeSettings:
    """Stand in for ``persistent_settings()`` so save/load never touch real storage.

    :param mocker: pytest-mock fixture.
    :returns: the stand-in, shared by the page and the settings it reads.
    """
    fake = FakeSettings()
    mocker.patch.object(reference_images_settings, "persistent_settings", return_value=fake)
    mocker.patch.object(redaction_page, "persistent_settings", return_value=fake)
    return fake


@fixture(name="analysis", autouse=True)
def fixture_analysis() -> Iterator[AnalysisSettings]:
    """The shared settings the page edits, fresh for each test.

    :returns: them.
    """
    shared_reference_images_settings.cache_clear()
    yield shared_reference_images_settings().analysis
    shared_reference_images_settings.cache_clear()


@fixture(name="page")
def fixture_page(qtbot: QtBot, analysis: AnalysisSettings) -> RedactionPage:
    """A freshly-built page over fresh settings.

    :param qtbot: pytest-qt fixture.
    :param analysis: the settings.
    :returns: the page under test.
    """
    del analysis
    built = RedactionPage()
    qtbot.addWidget(built)
    return built


# endregion


def child[T: QWidget](page: RedactionPage, kind: type[T], name: str) -> T:
    """One of the page's widgets.

    :param page: the page.
    :param kind: its class.
    :param name: its name.
    :returns: it.
    """
    found = page.findChild(kind, name)
    assert isinstance(found, kind)
    return found


def redaction_check_box(page: RedactionPage) -> QCheckBox:
    """The page's *Redact images*.

    :param page: the page.
    :returns: the check box.
    """
    return child(page, QCheckBox, "redaction_check_box")


def detector_editor(page: RedactionPage) -> RedactionDetectorEditor:
    """The page's detector.

    :param page: the page.
    :returns: the editor.
    """
    return child(page, RedactionDetectorEditor, "detector_editor")


def stage_rules(page: RedactionPage) -> None:
    """Have the page's controls show :data:`RULES`.

    :param page: the page.
    """
    for name, rule in (
        ("male_genitals", RULES.male_genitals),
        ("female_genitals", RULES.female_genitals),
        ("female_nipples", RULES.female_nipples),
    ):
        child(page, QCheckBox, f"{name}_check_box").setChecked(rule.redacted)
        child(page, QSpinBox, f"{name}_spin_box").setValue(rule.threshold)
    child(page, QComboBox, "effect_combo_box").setCurrentText("Solid color")


def test_a_fresh_page_shows_redaction_off_and_every_part_chosen(page: RedactionPage) -> None:
    """Turning redaction on is all there is to do.

    **Test steps:**

    * build the page over fresh settings
    * verify the five switches are off, the three parts are on within the range that is stored, and the page is clean
    """
    names = (
        "redaction_check_box",
        "redact_exports_check_box",
        "detection_markers_check_box",
        "analyze_on_read_check_box",
        "redo_outdated_check_box",
    )
    assert [child(page, QCheckBox, name).isChecked() for name in names] == [False] * 5
    for name in ("male_genitals", "female_genitals", "female_nipples"):
        spin_box = child(page, QSpinBox, f"{name}_spin_box")
        assert child(page, QCheckBox, f"{name}_check_box").isChecked()
        assert (spin_box.minimum(), spin_box.value(), spin_box.maximum()) == (MIN_THRESHOLD, 25, MAX_THRESHOLD)
    assert child(page, QComboBox, "effect_combo_box").currentText() == "Blur"
    assert not page.is_dirty()


def test_the_parts_can_be_chosen_only_while_images_are_redacted(page: RedactionPage) -> None:
    """The parts, the effect, the redaction of copies and the markers are disabled with redaction off; the detector and
    the other switches are not.

    **Test steps:**

    * verify what is enabled on a fresh page
    * turn redaction on, and verify the parts are enabled; turn it off, and verify they are not
    """
    part = child(page, QSpinBox, "male_genitals_spin_box")
    effect = child(page, QComboBox, "effect_combo_box")
    exports = child(page, QCheckBox, "redact_exports_check_box")
    markers = child(page, QCheckBox, "detection_markers_check_box")
    assert not part.isEnabled() and not effect.isEnabled() and not exports.isEnabled() and not markers.isEnabled()
    assert child(page, QCheckBox, "analyze_on_read_check_box").isEnabled()
    assert detector_editor(page).isEnabled()

    redaction_check_box(page).setChecked(True)
    assert part.isEnabled() and effect.isEnabled() and exports.isEnabled() and markers.isEnabled()

    redaction_check_box(page).setChecked(False)
    assert not part.isEnabled() and not effect.isEnabled() and not exports.isEnabled() and not markers.isEnabled()


def test_a_page_built_over_redaction_that_is_on_has_its_parts_enabled(qtbot: QtBot, analysis: AnalysisSettings) -> None:
    """The saved setting decides, not only a click.

    **Test steps:**

    * build the page with redaction saved as on
    * verify a part is enabled
    """
    analysis.redaction_enabled = True
    built = RedactionPage()
    qtbot.addWidget(built)

    assert child(built, QCheckBox, "female_nipples_check_box").isEnabled()


@mark.parametrize(
    ("check_box", "setting"),
    [
        ("redaction_check_box", "redaction_enabled"),
        ("redact_exports_check_box", "redact_exports"),
        ("detection_markers_check_box", "show_detection_markers"),
        ("analyze_on_read_check_box", "analyze_on_read"),
        ("redo_outdated_check_box", "redo_outdated_on_read"),
    ],
)
def test_each_switch_is_a_setting_of_its_own(
    page: RedactionPage, analysis: AnalysisSettings, check_box: str, setting: str
) -> None:
    """One is dirt until it is saved, and is saved alone.

    **Test steps:**

    * turn one on, and verify the page is dirty and nothing is saved
    * save, and verify that setting is on, the others are off and the page is clean
    """
    child(page, QCheckBox, check_box).setChecked(True)
    assert page.is_dirty()
    assert not getattr(analysis, setting)

    page.save_changes()

    names = (
        "redaction_enabled",
        "redact_exports",
        "show_detection_markers",
        "analyze_on_read",
        "redo_outdated_on_read",
    )
    assert [getattr(analysis, name) for name in names] == [name == setting for name in names]
    assert not page.is_dirty()


def test_the_parts_the_effect_and_the_detector_are_saved_and_persisted(
    page: RedactionPage, analysis: AnalysisSettings, fake_persistent_settings: FakeSettings
) -> None:
    """Every control reaches its own setting.

    **Test steps:**

    * stage a choice with every value its own and verify the page is dirty, then a detector, and save
    * verify the shared settings, a fresh load and a clean page
    """
    stage_rules(page)
    assert page.is_dirty()
    assert analysis.rules == RedactionRules()
    detector_editor(page).set_settings_value(SERVER)

    page.save_changes()

    assert (analysis.rules, analysis.detector) == (RULES, SERVER)
    assert not page.is_dirty()
    reloaded = ReferenceImagesSettings()
    reloaded.load(fake_persistent_settings)  # type: ignore[arg-type]
    assert (reloaded.analysis.rules, reloaded.analysis.detector) == (RULES, SERVER)


def test_the_changes_are_dropped_and_the_defaults_staged(qtbot: QtBot, analysis: AnalysisSettings) -> None:
    """Dropping the changes brings the saved values back; the page's defaults stage the factory ones.

    **Test steps:**

    * build the page over values of the user's own, stage others and drop them
    * seed the defaults
    * verify the saved ones and a clean page, then those of a fresh install once they are saved
    """
    analysis.redaction_enabled = analysis.analyze_on_read = analysis.redo_outdated_on_read = True
    analysis.rules = RULES
    analysis.detector = SERVER
    built = RedactionPage()
    qtbot.addWidget(built)
    built.seed_defaults()
    assert built.is_dirty()

    built.drop_changes()
    assert not built.is_dirty()
    assert redaction_check_box(built).isChecked()

    built.seed_defaults()
    built.save_changes()
    fresh = AnalysisSettings()
    for name in ("redaction_enabled", "analyze_on_read", "redo_outdated_on_read", "rules", "detector"):
        assert getattr(analysis, name) == getattr(fresh, name)


def test_a_detector_that_cannot_be_used_is_not_saved(page: RedactionPage, analysis: AnalysisSettings) -> None:
    """The page asks not to be saved, and what is saved all the same keeps the detector there was.

    **Test steps:**

    * choose a server of another computer over a saved one, turn redaction on, and verify the page cannot be saved
    * save all the same, and verify the detector is the one before and redaction is on
    """
    analysis.detector = SERVER
    page.drop_changes()
    assert page.can_save()

    detector_editor(page).set_settings_value("server:http://10.0.0.1/")
    redaction_check_box(page).setChecked(True)
    assert not page.can_save()

    page.save_changes()
    assert (analysis.redaction_enabled, analysis.detector) == (True, SERVER)


def test_an_address_is_not_applied_letter_by_letter(page: RedactionPage, qtbot: QtBot) -> None:
    """Each letter would be another server, and another start for every image on screen.

    **Test steps:**

    * type an address, and verify the page can be saved but not applied by itself
    * leave the field, and verify it can
    """
    edit = child(page, QLineEdit, "server_edit")

    qtbot.keyClicks(edit, "http://localhost")
    assert (page.can_save(), page.can_auto_apply()) == (True, False)

    qtbot.keyClick(edit, Qt.Key.Key_Return)
    assert page.can_auto_apply()


def test_the_dialog_follows_the_menu_and_keeps_what_is_staged(
    page: RedactionPage, analysis: AnalysisSettings, qtbot: QtBot
) -> None:
    """*Redact images* saved from the menu is shown, and an edit in another block stays one (#325).

    **Test steps:**

    * register the page in the dialog and stage another effect
    * turn redaction on as the menu does
    * verify the check box shows it, the effect is still staged, and saving writes both
    """
    dialog = SettingsDialog()
    qtbot.addWidget(dialog)
    dialog.add_page("Images", "Redaction", page)
    effect = child(page, QComboBox, "effect_combo_box")
    effect.setCurrentText("Mosaic")

    analysis.redaction_enabled = True

    assert redaction_check_box(page).isChecked()
    assert effect.currentText() == "Mosaic"
    assert page.is_dirty()

    page.save_changes()
    assert (analysis.redaction_enabled, analysis.rules.effect) == (True, RedactionEffect.MOSAIC)


def test_saving_in_the_dialog_writes_every_control(
    page: RedactionPage, analysis: AnalysisSettings, qtbot: QtBot
) -> None:
    """The dialog fills the page again while it is being saved, which loses nothing staged (#795).

    **Test steps:**

    * register the page in the dialog, stage every control and save
    * verify every setting, and a clean page
    """
    dialog = SettingsDialog()
    qtbot.addWidget(dialog)
    dialog.add_page("Images", "Redaction", page)
    for name in ("redaction_check_box", "analyze_on_read_check_box", "redo_outdated_check_box"):
        child(page, QCheckBox, name).setChecked(True)
    stage_rules(page)
    detector_editor(page).set_settings_value(SERVER)

    page.save_changes()

    assert (analysis.redaction_enabled, analysis.analyze_on_read, analysis.redo_outdated_on_read) == (True,) * 3
    assert (analysis.rules, analysis.detector) == (RULES, SERVER)
    assert not page.is_dirty()


@mark.parametrize(
    ("term", "shown"),
    [("nipples", "parts_frame"), ("outdated", "redaction_frame"), ("local server", "detector_frame")],
)
def test_each_block_is_found_by_its_own_words(page: RedactionPage, term: str, shown: str) -> None:
    """Each block is a frame the filter shows or hides by itself (#67).

    **Test steps:**

    * filter by a word one block has
    * verify that block is shown, and no other
    """
    SettingsFrameFilter(page, "Redaction").apply(term, show_full_on_title_match=False)

    names = ("redaction_frame", "parts_frame", "detector_frame")
    assert [child(page, QFrame, name).isVisibleTo(page) for name in names] == [name == shown for name in names]
