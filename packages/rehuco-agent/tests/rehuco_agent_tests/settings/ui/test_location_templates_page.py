"""Tests for LocationTemplatesPage: one resource type's rename-suggestion patterns, with a Try-it
preview (#322).
"""

from typing import Any

from pytest import fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.settings import location_templates_settings
from rehuco_agent.settings.location_replacements_settings import shared_location_replacements_settings
from rehuco_agent.settings.location_templates_settings import (
    DEFAULT_SAMPLE,
    NAME_SUGGESTION_PATTERNS,
    shared_location_templates_settings,
)
from rehuco_agent.settings.ui import location_templates_page
from rehuco_agent.settings.ui.location_template_patterns_editor import LocationTemplatePatternsEditor
from rehuco_agent.settings.ui.location_template_patterns_model import PATTERN_COLUMN, LocationTemplatePatternsModel
from rehuco_agent.settings.ui.location_templates_page import LocationTemplatesPage
from rehuco_agent.settings.ui.settings_dialog import SettingsDialog
from rehuco_agent.settings.ui.settings_frame_filter import SettingsFrameFilter
from rehuco_core import UNKNOWN_PLACEHOLDER_PROBLEM_TEMPLATE, ReplacementRule

# region Sample settings backend
# Mirrors test_screenshot_patterns_settings.py's FakeSettings -- kept as a separate copy rather than a
# shared import, matching this codebase's settings-test convention.
# pylint: disable=duplicate-code


class FakeSettings:  # pylint: disable=invalid-name,missing-function-docstring,redefined-builtin
    """A minimal in-memory stand-in for the ``QSettings`` group/value API."""

    def __init__(self) -> None:
        self.__data: dict[str, Any] = {}
        self.__prefixes: list[str] = []

    @property
    def __prefix(self) -> str:
        return "".join(self.__prefixes)

    def beginGroup(self, name: str) -> None:  # noqa: N802  (Qt API name)
        self.__prefixes.append(f"{name}/")

    def endGroup(self) -> None:  # noqa: N802
        if self.__prefixes:
            self.__prefixes.pop()

    def setValue(self, key: str, value: Any) -> None:  # noqa: N802
        self.__data[self.__prefix + key] = value

    def value(self, key: str, default: Any = None, type: Any = None) -> Any:  # noqa: A002, N802
        del type
        return self.__data.get(self.__prefix + key, default)

    def childGroups(self) -> list[str]:  # noqa: N802
        prefix = self.__prefix
        nested = (key[len(prefix) :] for key in self.__data if key.startswith(prefix))
        return sorted({rest.split("/")[0] for rest in nested if "/" in rest})

    def remove(self, key: str) -> None:
        full = self.__prefix + key
        for stored in list(self.__data):
            if stored == full or stored.startswith(full + "/") or (not key and stored.startswith(full)):
                del self.__data[stored]


# pylint: enable=duplicate-code

# endregion

# region fixtures


@fixture(autouse=True)
def fake_persistent_settings(mocker: MockerFixture) -> FakeSettings:
    """Stand in for ``persistent_settings()`` so save/load never touch real storage.

    Patched on both modules that imported their own reference to it: the shared settings module (used
    by :func:`shared_location_templates_settings`'s lazy load) and the page module itself (used by
    :meth:`LocationTemplatesPage.save_changes`).
    """
    fake = FakeSettings()
    mocker.patch.object(location_templates_settings, "persistent_settings", return_value=fake)
    mocker.patch.object(location_templates_page, "persistent_settings", return_value=fake)
    return fake


@fixture(autouse=True)
def clear_shared_instance_cache() -> Any:
    """Drop the process-wide settings instance around every test, so none inherits another's."""
    shared_location_templates_settings.cache_clear()
    yield
    shared_location_templates_settings.cache_clear()


@fixture(name="page")
def fixture_page(qtbot: QtBot) -> LocationTemplatesPage:
    """A tutorial-type page built over the isolated settings.

    :param qtbot: pytest-qt fixture, which owns the widget's lifetime.
    :returns: the page.
    """
    page = LocationTemplatesPage("tutorial")
    qtbot.addWidget(page)
    return page


def editor_of(page: LocationTemplatesPage) -> LocationTemplatePatternsEditor:
    """The page's patterns editor, reached through its name-mangled UI attribute.

    :param page: the page.
    :returns: the editor.
    """
    return page._LocationTemplatesPage__ui.patterns_editor  # pyright: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def model_of(page: LocationTemplatesPage) -> LocationTemplatePatternsModel:
    """The patterns model behind the page's editor, at its concrete type.

    :param page: the page.
    :returns: the model.
    """
    model = editor_of(page).model
    assert isinstance(model, LocationTemplatePatternsModel)
    return model


def try_it_text(page: LocationTemplatesPage) -> str:
    """The Try-it preview label's current text.

    :param page: the page.
    :returns: the preview text.
    """
    return page._LocationTemplatesPage__ui.try_it_result_label.text()  # pyright: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def sample_shown(page: LocationTemplatesPage) -> tuple[str, ...]:
    """The sample record as the page's six fields currently show it.

    :param page: the page.
    :returns: ``(title, publisher, authors, year, count, site_id)`` as typed.
    """
    ui = page._LocationTemplatesPage__ui  # pyright: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    return tuple(
        edit.text()
        for edit in (
            ui.sample_title_edit,
            ui.sample_publisher_edit,
            ui.sample_authors_edit,
            ui.sample_year_edit,
            ui.sample_count_edit,
            ui.sample_site_id_edit,
        )
    )


def set_sample_title(page: LocationTemplatesPage, title: str) -> None:
    """Retype the sample record's title field.

    :param page: the page.
    :param title: the new title.
    """
    page._LocationTemplatesPage__ui.sample_title_edit.setText(title)  # pyright: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


# endregion

# region What the page shows


def test_a_fresh_install_shows_the_shipped_patterns_and_the_seeded_sample(page: LocationTemplatesPage) -> None:
    """Nothing saved is the shipped set and the seeded sample record, and nothing to save.

    **Test steps:**

    * build a page over empty storage
    * verify it shows the shipped patterns, the seeded sample, and is not dirty
    """
    assert editor_of(page).values == NAME_SUGGESTION_PATTERNS
    assert sample_shown(page) == DEFAULT_SAMPLE
    assert page.is_dirty() is False


def test_editing_a_pattern_marks_only_the_patterns_frame_dirty(page: LocationTemplatesPage) -> None:
    """The frame highlight follows the edit: a pattern change paints its own frame, and not the Try-it
    frame whose preview merely re-evaluates -- a derived label is not an edit.

    **Test steps:**

    * build a frame filter over the clean page and verify nothing is dirty
    * edit the first pattern
    * verify the patterns frame alone is reported dirty
    """
    ui = page._LocationTemplatesPage__ui  # pyright: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    frame_filter = SettingsFrameFilter(page, "Tutorials")
    assert not frame_filter.dirty_frames()

    model = model_of(page)
    model.setData(model.index(0, PATTERN_COLUMN), "{title} - archive")

    assert frame_filter.dirty_frames() == [ui.patterns_frame]


def test_editing_the_sample_marks_only_the_try_it_frame_dirty(page: LocationTemplatesPage) -> None:
    """The sample record is a setting like the patterns: retyping it dirties its own frame, and the
    page, and nothing else.

    **Test steps:**

    * build a frame filter over the clean page
    * retype the sample title
    * verify the try-it frame alone is dirty, and the page is dirty
    """
    ui = page._LocationTemplatesPage__ui  # pyright: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    frame_filter = SettingsFrameFilter(page, "Tutorials")

    set_sample_title(page, "A Brand New Title")

    assert frame_filter.dirty_frames() == [ui.try_it_frame]
    assert page.is_dirty() is True


def test_the_ordering_column_is_shown(page: LocationTemplatesPage) -> None:
    """Order decides which suggestion is offered first, so the move buttons are part of the page.

    **Test steps:**

    * verify the ordering column is not hidden
    """
    assert editor_of(page).ordering_actions.isHidden() is False


# endregion

# region The count placeholder is per-type (#349)


def test_a_tutorial_page_hides_the_count_sample_row_and_refuses_the_placeholder(page: LocationTemplatesPage) -> None:
    """Tutorial's plugin declares no ``advertised_count``, so its page offers no ``{count}`` and hides
    the Try-it row for it (#349).

    **Test steps:**

    * verify the Count sample row is hidden
    * type a pattern naming ``{count}``
    * verify it is flagged unknown
    """
    ui = page._LocationTemplatesPage__ui  # pyright: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert ui.sample_count_label.isHidden() is True
    assert ui.sample_count_edit.isHidden() is True

    model = model_of(page)
    model.setData(model.index(0, PATTERN_COLUMN), "{title} ({count})")

    assert model.invalid_reason(0) == UNKNOWN_PLACEHOLDER_PROBLEM_TEMPLATE.format(name="count")


def test_a_reference_images_page_shows_the_count_sample_row_and_accepts_the_placeholder(qtbot: QtBot) -> None:
    """ReferenceImages declares ``advertised_count``, so its page shows the Count sample row and a
    ``{count}`` pattern is valid there (#349).

    **Test steps:**

    * build a reference-images page
    * verify the Count sample row is shown
    * type a pattern naming ``{count}``
    * verify it is not flagged, and the Try-it preview renders it
    """
    page = LocationTemplatesPage("reference_images")
    qtbot.addWidget(page)
    ui = page._LocationTemplatesPage__ui  # pyright: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert ui.sample_count_label.isHidden() is False
    assert ui.sample_count_edit.isHidden() is False

    model = model_of(page)
    model.setData(model.index(0, PATTERN_COLUMN), "{title} ({count})")

    assert model.invalid_reason(0) == ""
    assert f"Sample Title ({DEFAULT_SAMPLE[4]})" in try_it_text(page).splitlines()


# endregion

# region Editing, saving and dropping the patterns


def test_a_blank_row_is_not_yet_a_change_but_a_typed_one_is(page: LocationTemplatesPage) -> None:
    """A blank pattern does not make the page dirty, because applying would not change what is saved.
    The first keystroke is a change, valid or not: saving keeps a broken row rather than dropping it.

    **Test steps:**

    * insert a blank pattern and verify the page stays clean
    * type an unknown-placeholder pattern and verify the page is dirty exactly then
    """
    model = model_of(page)
    row = model.insert(-1)
    assert page.is_dirty() is False

    model.setData(model.index(row, PATTERN_COLUMN), "{title} ({series})")
    assert page.is_dirty() is True


def test_an_unknown_placeholder_is_flagged_but_not_dropped_from_the_editor(page: LocationTemplatesPage) -> None:
    """An invalid row is colored and explained, never silently emptied (#322).

    **Test steps:**

    * stage a pattern naming an unknown placeholder
    * verify the row still holds it, and reports why it is invalid
    """
    model = model_of(page)
    row = model.insert(-1)
    model.setData(model.index(row, PATTERN_COLUMN), "{title} ({series})")

    assert model.entries[row] == "{title} ({series})"
    assert model.invalid_reason(row) != ""


def test_an_edit_makes_the_page_dirty(page: LocationTemplatesPage) -> None:
    """Dirtiness is the staged list against what this type's shared settings resolve to, polled rather
    than signaled.

    **Test steps:**

    * replace the staged patterns
    * verify the page reports itself dirty
    """
    editor_of(page).values = ("{title} - archive",)

    assert page.is_dirty() is True


def test_reordering_the_patterns_makes_the_page_dirty(page: LocationTemplatesPage) -> None:
    """Order is the order suggestions are offered in, so a move is a real edit (#322).

    **Test steps:**

    * move the first shipped pattern down one row
    * verify the page reports itself dirty, and the staged order changed
    """
    model_of(page).move_down(0)

    assert page.is_dirty() is True
    assert editor_of(page).values[1] == NAME_SUGGESTION_PATTERNS[0]


def test_removing_a_pattern_makes_the_page_dirty(page: LocationTemplatesPage) -> None:
    """Dropping a row stages a shorter list (#322).

    **Test steps:**

    * delete the first shipped pattern
    * verify the page reports itself dirty, and the staged list no longer holds it
    """
    model_of(page).delete(0)

    assert page.is_dirty() is True
    assert NAME_SUGGESTION_PATTERNS[0] not in editor_of(page).values


def test_saving_persists_the_patterns_under_this_types_key_and_settles_the_page(page: LocationTemplatesPage) -> None:
    """Save is what makes the staged patterns the ones the next suggestion is handed, for this page's
    type only.

    **Test steps:**

    * stage a pattern set and save it
    * verify the shared settings hold it under ``"tutorial"``, and the page is no longer dirty
    """
    editor_of(page).values = ("{title} - archive",)

    page.save_changes()

    assert shared_location_templates_settings().patterns_for("tutorial") == ("{title} - archive",)
    assert page.is_dirty() is False


def test_saving_one_type_does_not_disturb_another(page: LocationTemplatesPage) -> None:
    """A tutorial page's save never touches another type's entry (#322).

    **Test steps:**

    * customize the reference-images list directly on the shared settings
    * save the tutorial page's staged patterns
    * verify the reference-images list is unchanged
    """
    settings = shared_location_templates_settings()
    settings.patterns = {**settings.patterns, "reference_images": ("{publisher} - {title}",)}

    editor_of(page).values = ("{title} - archive",)
    page.save_changes()

    assert shared_location_templates_settings().patterns_for("reference_images") == ("{publisher} - {title}",)


def test_saving_keeps_an_invalid_row_flagged_and_out_of_the_effective_list(page: LocationTemplatesPage) -> None:
    """A typo is fixed in place, not retyped: Apply keeps the row, the page shows it red, and no
    document is offered it.

    **Test steps:**

    * stage a good pattern alongside one naming an unknown placeholder, and save
    * verify the page comes back showing both, the broken one flagged, and settled
    * verify the shared settings' effective list holds only the good one
    """
    editor_of(page).values = ("{title} - archive", "{title} ({series})")

    page.save_changes()

    assert editor_of(page).values == ("{title} - archive", "{title} ({series})")
    assert model_of(page).invalid_reason(1) != ""
    assert page.is_dirty() is False
    assert shared_location_templates_settings().patterns_for("tutorial") == ("{title} - archive",)


def test_saving_drops_a_blank_row(page: LocationTemplatesPage) -> None:
    """A page still showing a row saving dropped would disagree with the next Apply.

    **Test steps:**

    * stage a good pattern alongside a blank one, and save
    * verify the page comes back showing only the pattern
    """
    editor_of(page).values = ("{title} - archive", "")

    page.save_changes()

    assert editor_of(page).values == ("{title} - archive",)


def test_saving_an_emptied_list_restores_the_shipped_patterns(page: LocationTemplatesPage) -> None:
    """Offering nothing is not an answer a rename suggestion could act on.

    **Test steps:**

    * empty the editor and save
    * verify the shipped patterns come back
    """
    editor_of(page).values = ()

    page.save_changes()

    assert editor_of(page).values == NAME_SUGGESTION_PATTERNS


def test_dropping_changes_reverts_to_the_saved_patterns(page: LocationTemplatesPage) -> None:
    """Cancel is the staged edits going away, not the saved ones.

    **Test steps:**

    * stage a change, then drop it
    * verify the shipped set is back
    """
    editor_of(page).values = ("{title} - archive",)

    page.drop_changes()

    assert editor_of(page).values == NAME_SUGGESTION_PATTERNS


def test_seed_defaults_stages_the_shipped_patterns_over_saved_ones(page: LocationTemplatesPage) -> None:
    """``seed_defaults`` shows the shipped set as a staged edit against whatever this type has saved,
    and puts the shipped sample record back too -- so the try-it frame's own Defaults has a factory
    state to return to (#342).

    **Test steps:**

    * save a custom pattern for this type and drop into it; type a sample title
    * call ``seed_defaults``
    * verify the shipped patterns and sample are shown, and the page is dirty
    """
    settings = shared_location_templates_settings()
    settings.patterns = {**settings.patterns, "tutorial": ("{title} - archive",)}
    page.drop_changes()
    assert editor_of(page).values == ("{title} - archive",)
    ui = page._LocationTemplatesPage__ui  # pyright: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    ui.sample_title_edit.setText("Typed Title")

    page.seed_defaults()

    assert editor_of(page).values == NAME_SUGGESTION_PATTERNS
    assert ui.sample_title_edit.text() == DEFAULT_SAMPLE[0]
    assert page.is_dirty() is True


def test_reset_restores_the_shipped_patterns(page: LocationTemplatesPage) -> None:
    """Reset is the shipped set, offered because there genuinely is a default to go back to.

    **Test steps:**

    * stage a different set
    * trigger the reset action
    * verify the shipped patterns are shown
    """
    editor = editor_of(page)
    editor.values = ("{title} - archive",)

    editor.item_actions.reset_action.trigger()

    assert editor.values == NAME_SUGGESTION_PATTERNS


# endregion

# region The sample record is a setting like the patterns


def test_an_unapplied_sample_edit_is_previewed_but_not_stored(
    page: LocationTemplatesPage, fake_persistent_settings: FakeSettings
) -> None:
    """The preview expands the record as typed, applied or not -- storage waits for Apply.

    **Test steps:**

    * stage the plain title pattern, retype the sample title
    * verify the preview shows the new title while nothing was written
    """
    editor_of(page).values = ("{title}",)

    set_sample_title(page, "A Brand New Title")

    assert try_it_text(page) == "A Brand New Title"
    assert fake_persistent_settings.value("location_try_it/tutorial/title") is None


def test_saving_stores_the_sample_and_settles_the_page(
    page: LocationTemplatesPage, fake_persistent_settings: FakeSettings
) -> None:
    """Apply writes the sample record under this type's sample group, and the page is clean after.

    **Test steps:**

    * retype the sample title and save
    * verify storage holds it and the page is not dirty
    """
    set_sample_title(page, "A Brand New Title")

    page.save_changes()

    assert fake_persistent_settings.value("location_try_it/tutorial/title") == "A Brand New Title"
    assert sample_shown(page)[0] == "A Brand New Title"
    assert page.is_dirty() is False


def test_dropping_changes_restores_the_saved_sample(page: LocationTemplatesPage) -> None:
    """Reset puts the saved record back, as it does the patterns.

    **Test steps:**

    * save a retyped title, then type another and drop
    * verify the saved title is back and the page is clean
    """
    set_sample_title(page, "Saved Title")
    page.save_changes()
    set_sample_title(page, "Unsaved Title")

    page.drop_changes()

    assert sample_shown(page)[0] == "Saved Title"
    assert page.is_dirty() is False


def test_seed_defaults_stages_the_shipped_sample(page: LocationTemplatesPage) -> None:
    """``seed_defaults`` stages the shipped record over a saved one -- a change until applied.

    **Test steps:**

    * save a retyped title, then seed the defaults
    * verify the shipped record is shown and the page is dirty
    """
    set_sample_title(page, "Saved Title")
    page.save_changes()

    page.seed_defaults()

    assert sample_shown(page) == DEFAULT_SAMPLE
    assert page.is_dirty() is True


def test_a_new_page_shows_the_saved_sample(qtbot: QtBot) -> None:
    """What was applied comes back on the next launch, for this type only.

    **Test steps:**

    * type and save a title on a tutorial page
    * drop the shared instance, as a restart would, and build a tutorial and a reference-images page
    * verify the tutorial page shows the saved title and the other the shipped record
    """
    first = LocationTemplatesPage("tutorial")
    qtbot.addWidget(first)
    set_sample_title(first, "A Brand New Title")
    first.save_changes()

    shared_location_templates_settings.cache_clear()
    tutorial = LocationTemplatesPage("tutorial")
    reference_images = LocationTemplatesPage("reference_images")
    qtbot.addWidget(tutorial)
    qtbot.addWidget(reference_images)

    assert sample_shown(tutorial) == ("A Brand New Title", *DEFAULT_SAMPLE[1:])
    assert sample_shown(reference_images) == DEFAULT_SAMPLE


def registered(qtbot: QtBot, page: LocationTemplatesPage) -> SettingsDialog:
    """A settings dialog holding ``page``, the way ``MainWindow`` registers it.

    :param qtbot: pytest-qt fixture, which owns the dialog's lifetime.
    :param page: the page to register.
    :returns: the dialog.
    """
    dialog = SettingsDialog()
    qtbot.addWidget(dialog)
    dialog.add_page("Locations", "Tutorials", page)
    return dialog


def test_the_try_it_frames_apply_stores_the_sample_and_leaves_a_pattern_edit_staged(
    qtbot: QtBot, page: LocationTemplatesPage, fake_persistent_settings: FakeSettings
) -> None:
    """The try-it frame's own Apply commits the sample alone: a pattern edit beside it stays staged.

    **Test steps:**

    * register the page, then edit a pattern and the sample title
    * trigger the try-it frame's Apply
    * verify the title was stored, the pattern was not, and the patterns frame is still dirty
    """
    dialog = registered(qtbot, page)
    ui = page._LocationTemplatesPage__ui  # pyright: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    headers = dialog._SettingsDialog__frame_headers  # type: ignore[attr-defined]  # pylint: disable=protected-access
    model = model_of(page)
    model.setData(model.index(0, PATTERN_COLUMN), "{title} - archive")
    set_sample_title(page, "A Brand New Title")
    dialog._SettingsDialog__refresh_dirty_ui()  # type: ignore[attr-defined]  # pylint: disable=protected-access
    apply_action = headers[ui.try_it_frame].apply_action
    assert apply_action.isEnabled() is True

    apply_action.trigger()

    assert fake_persistent_settings.value("location_try_it/tutorial/title") == "A Brand New Title"
    assert "{title} - archive" not in shared_location_templates_settings().stored_for("tutorial")
    assert editor_of(page).values[0] == "{title} - archive"
    assert page.is_dirty() is True


def test_auto_apply_commits_a_sample_edit(
    qtbot: QtBot, page: LocationTemplatesPage, fake_persistent_settings: FakeSettings
) -> None:
    """Under "Apply changes as they're made" a sample edit is committed by the next poll, like any
    other frame's.

    **Test steps:**

    * register the page and turn auto-apply on
    * retype the sample title and run one poll tick
    * verify the title was stored and the page is clean
    """
    dialog = registered(qtbot, page)
    dialog._SettingsDialog__auto_apply_check_box.set_checked(True)  # type: ignore[attr-defined]  # pylint: disable=protected-access
    set_sample_title(page, "A Brand New Title")

    dialog._SettingsDialog__poll_dirty_state()  # type: ignore[attr-defined]  # pylint: disable=protected-access

    assert fake_persistent_settings.value("location_try_it/tutorial/title") == "A Brand New Title"
    assert page.is_dirty() is False


# endregion

# region The Try-it preview follows the patterns and the sample record


def test_the_try_it_preview_shows_the_names_a_document_would_be_offered(page: LocationTemplatesPage) -> None:
    """The names alone, one per line in pattern order -- what a `PathField` would show, with nothing
    about the patterns they came from.

    **Test steps:**

    * stage two patterns
    * verify the preview is exactly the two sanitized names, in order
    """
    editor_of(page).values = ("{title}", "{publisher} - {title}")

    assert try_it_text(page).splitlines() == ["Sample Title", "Sample Publisher - Sample Title"]


def test_the_try_it_preview_refreshes_when_a_pattern_is_edited(page: LocationTemplatesPage) -> None:
    """Editing a pattern updates the preview immediately.

    **Test steps:**

    * stage one pattern
    * edit the pattern
    * verify the preview changed to match
    """
    editor_of(page).values = ("{title}",)
    assert try_it_text(page) == "Sample Title"

    model = model_of(page)
    model.setData(model.index(0, PATTERN_COLUMN), "{publisher} - {title}")

    assert try_it_text(page) == "Sample Publisher - Sample Title"


def test_the_try_it_preview_refreshes_when_the_sample_record_is_edited(page: LocationTemplatesPage) -> None:
    """Editing the sample title changes what the preview shows the pattern resolving to.

    **Test steps:**

    * stage the plain ``{title}`` pattern and read its preview
    * retype the sample title field
    * verify the preview changed to the new title
    """
    editor_of(page).values = ("{title}",)
    before = try_it_text(page)

    set_sample_title(page, "A Brand New Title")

    after = try_it_text(page)
    assert after != before
    assert "A Brand New Title" in after


def test_the_try_it_preview_leaves_out_a_pattern_naming_an_unknown_placeholder(
    page: LocationTemplatesPage,
) -> None:
    """An invalid pattern contributes no name, exactly as it would on a document -- the row above is
    where it is flagged and explained, not the preview.

    **Test steps:**

    * stage a good pattern and one naming an unknown placeholder
    * verify the preview holds the good pattern's name alone, and the row is flagged
    """
    editor_of(page).values = ("{title}", "{title} ({series})")

    assert try_it_text(page) == "Sample Title"
    assert model_of(page).invalid_reason(1) == UNKNOWN_PLACEHOLDER_PROBLEM_TEMPLATE.format(name="series")


def test_the_try_it_preview_falls_back_to_the_shipped_set_when_no_row_is_valid(page: LocationTemplatesPage) -> None:
    """A list with no valid row is, on a document, the shipped set -- so that is what the preview shows,
    rather than an empty box that would promise a document no suggestions at all.

    **Test steps:**

    * stage nothing but an invalid pattern
    * verify the preview is what the shipped patterns name the sample
    """
    editor_of(page).values = ("{title} ({series})",)

    assert try_it_text(page).splitlines() == [
        "Sample Title",
        "Sample Publisher - Sample Title",
        "Sample Title [2025]",
        "Jane Doe, John Roe - Sample Title",
    ]


def test_the_try_it_preview_merges_patterns_naming_the_sample_the_same_way(page: LocationTemplatesPage) -> None:
    """Two patterns naming the sample the same way are offered once on a document, so the preview shows
    the name once.

    **Test steps:**

    * stage the plain title pattern and the optional-year one, then blank the sample year
    * verify the preview is the one name
    """
    editor_of(page).values = ("{title}", "{title}{{ [{year}]}}")
    page._LocationTemplatesPage__ui.sample_year_edit.setText("")  # pyright: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    assert try_it_text(page) == DEFAULT_SAMPLE[0]


def test_the_try_it_preview_leaves_out_a_pattern_that_names_nothing(page: LocationTemplatesPage) -> None:
    """An all-optional pattern whose groups all dropped is not offered on a document, so it shows
    nothing here either, a ``{title}`` the sample leaves empty included (#746).

    **Test steps:**

    * stage a pattern that is one optional group, then blank the field it depends on
    * verify the preview is empty
    """
    editor_of(page).values = ("{{{title}}}",)
    page._LocationTemplatesPage__ui.sample_title_edit.setText("")  # pyright: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    assert try_it_text(page) == ""


def test_the_try_it_preview_names_the_site_and_leaves_out_a_name_starting_with_a_dot(
    page: LocationTemplatesPage,
) -> None:
    """``{site}`` is the sample's publisher and ``{site_id}`` its own field; a name starting with a dot is not offered
    on a document, so it is not shown either (#680).

    **Test steps:**

    * stage a pattern naming the site and its id, and one rendering a name that starts with a dot
    * verify the preview is the first alone
    """
    editor_of(page).values = ("{site} {site_id}", ".{title}")

    assert try_it_text(page) == f"{DEFAULT_SAMPLE[1]} {DEFAULT_SAMPLE[5]}"


def test_the_try_it_preview_runs_through_the_saved_replacement_rules(page: LocationTemplatesPage) -> None:
    """A rendered candidate goes through the saved location-replacement rules before it is sanitized
    (#350), the same seam a document's suggestions go through.

    **Test steps:**

    * clear the shared replacement rules and stage a pattern with a literal underscore
    * verify the preview shows it unreplaced
    * set a rule turning the underscore into a space
    * verify the preview shows the replaced separator
    """
    shared_location_replacements_settings().rules = ()
    editor_of(page).values = ("{publisher}_{title}",)
    assert try_it_text(page) == "Sample Publisher_Sample Title"

    shared_location_replacements_settings().rules = (ReplacementRule("_", " "),)

    assert try_it_text(page) == "Sample Publisher Sample Title"


def test_the_try_it_preview_follows_a_saved_replacement_rule_change_live(page: LocationTemplatesPage) -> None:
    """Saving the Location Replacements page updates an already-open Locations page's preview, the same
    live-follow `LocationTemplatesSettings.patterns_changed` already gets (#350).

    **Test steps:**

    * clear the shared replacement rules and stage a pattern with a literal underscore
    * read the preview before any rule is saved
    * assign a rule, as a save would
    * verify the preview picked up the change with no rebuild of the page
    """
    shared_location_replacements_settings().rules = ()
    editor_of(page).values = ("{publisher}_{title}",)
    before = try_it_text(page)

    shared_location_replacements_settings().rules = (ReplacementRule("_", " "),)

    after = try_it_text(page)
    assert after != before
    assert after == "Sample Publisher Sample Title"


@mark.parametrize("resource_type", ["tutorial", "reference_images", "collection", "asset"])
def test_each_type_reads_and_writes_only_its_own_entry(resource_type: str, qtbot: QtBot) -> None:
    """The same page class, parametrized by type, never leaks one type's patterns into another's
    (#322).

    **Test steps:**

    * customize every other type's list on the shared settings
    * build a page for ``resource_type`` and verify it shows the shipped defaults, unaffected
    """
    other_types = {"tutorial", "reference_images", "collection", "asset"} - {resource_type}
    settings = shared_location_templates_settings()
    settings.patterns = {other: ("{publisher} - {title}",) for other in other_types}

    page = LocationTemplatesPage(resource_type)
    qtbot.addWidget(page)

    assert editor_of(page).values == NAME_SUGGESTION_PATTERNS


# endregion
