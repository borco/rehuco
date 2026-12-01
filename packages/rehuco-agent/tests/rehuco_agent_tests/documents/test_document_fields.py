"""Tests for the document's field composition ([[plugins#field-toolkit]])."""

# every record field's composition, and every measure row's wiring, belong to one subject -- one
# cohesive module reads better than an arbitrary split, so the module-length cap is lifted here
# pylint: disable=too-many-lines

import json
from pathlib import Path
from threading import Event
from typing import cast

from borco_pyside.widgets import ElidedLabel
from PySide6.QtCore import QCoreApplication, QThreadPool
from PySide6.QtWidgets import QGridLayout, QLabel, QRadioButton, QToolButton, QWidget
from pytest import fixture
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.documents.document_fields import (
    EDITOR_MAIN_TAB,
    MODEL_AGNOSTIC_FIELD_SPECS,
    VIEWER_DESCRIPTION_TAB,
    VIEWER_MAIN_TAB,
    build_document_form,
    composed_field_specs,
)
from rehuco_agent.documents.name_suggestion_model import NameSuggestionModel
from rehuco_agent.documents.rehu_document_image_organizer import RehuDocumentImageOrganizer
from rehuco_agent.documents.rehu_document_model import RehuDocumentModel
from rehuco_agent.fields import (
    PROVENANCE_ABANDONED_TYPE,
    PROVENANCE_NEWER_VERSION,
    PROVENANCE_NOT_CURRENT_TYPE,
    PROVENANCE_PLUGIN_ABSENT,
)
from rehuco_agent.fields.fields_form import CONTENT_COLUMN, LABEL_COLUMN, MISC_COLUMN
from rehuco_agent.fields.type_field import NO_TYPE_LABEL
from rehuco_agent.fields.widgets import (
    ContentCountEdit,
    DurationEdit,
    DurationMeasurementEdit,
    ImageStrip,
    MarkdownView,
    MeasuredValueEdit,
    SingleChoiceRadioButtons,
    SizeMeasurementEdit,
)
from rehuco_agent.fields.widgets.content_count_edit import APPLY_TOOLTIP, COMPUTE_TOOLTIP
from rehuco_agent.fields.widgets.duration_measurement_edit import COMPUTE_TOOLTIP as DURATION_COMPUTE_TOOLTIP
from rehuco_agent.fields.widgets.location_line import LocationLine
from rehuco_agent.fields.widgets.size_measurement_edit import COMPUTE_TOOLTIP as SIZE_COMPUTE_TOOLTIP
from rehuco_agent.pool_relay import PoolRelay
from rehuco_agent.settings.excluded_files_settings import shared_excluded_files_settings
from rehuco_agent.settings.record_url_settings import shared_record_url_settings
from rehuco_agent.settings.reference_images_settings import shared_reference_images_settings
from rehuco_agent.settings.videos_settings import shared_videos_settings
from rehuco_core import (
    BUILTIN_PLUGINS,
    CORE_FIELD_NAMES,
    TUTORIAL_PLUGIN,
    ContentUnreachableError,
    DurationProbeError,
    MediaInfoDurationProbe,
    RehuDocument,
    RenameCoordinator,
    VideoFacts,
)

PACK_PATH = Path.cwd() / "library" / "anatomy-pack.rehu"
"""Stand-in path for a saved, file-scoped reference-images resource -- never touched on disk: the
enumeration that would read it is mocked wherever it matters."""


# region fixtures
@fixture
def model() -> RehuDocumentModel:
    """A tutorial document carrying an unknown field in its active block, plus two inactive blocks --
    one whose plugin is installed here (``reference_images``) and one whose isn't (``daz3d``)."""
    return RehuDocumentModel(
        RehuDocument(
            {
                "core": {"type": "tutorial", "sources": [{"title": "Foo", "primary": True}]},
                "tutorial": {"rating": 4, "mystery": 42},
                "reference_images": {"current_count": 12},
                "daz3d": {"sku": "12345"},
            }
        )
    )


def typed_model(resource_type: str, blocks: dict[str, dict[str, object]] | None = None) -> RehuDocumentModel:
    """A view-model over a document of ``resource_type``, carrying ``blocks`` verbatim.

    :param resource_type: the document's ``type``, installed here or not.
    :param blocks: the plugin blocks to seed the document with, keyed by block key.
    :returns: the model to compose fields over.
    """
    return RehuDocumentModel(RehuDocument({"core": {"type": resource_type}, **(blocks or {})}))


def composed_names(model: RehuDocumentModel) -> list[str]:
    """The names of the record fields ``model``'s type composes, in composition order.

    :param model: the model to compose fields over.
    :returns: each composed spec's field name.
    """
    return [spec.name for spec in composed_field_specs(model)]


def viewer_tooltips(qtbot: QtBot, model: RehuDocumentModel) -> dict[str, str]:
    """Build the viewer surface and collect each flagged value label's provenance tooltip.

    :param qtbot: the Qt fixture owning the built widgets.
    :param model: the model to build the form over.
    :returns: a ``{label text: tooltip}`` mapping of every unknown-flagged label on the viewer tab.
    """
    grids = build_document_form(model, NameSuggestionModel(model), RehuDocumentImageOrganizer(model)).make_viewer(model)
    qtbot.addWidget(grids[VIEWER_MAIN_TAB])
    return {
        label.text(): label.toolTip()
        for label in grids[VIEWER_MAIN_TAB].findChildren(QLabel)
        if label.property("unknown")
    }


def drop_button_for(grid_widget: QWidget, value_text: str) -> QToolButton | None:
    """Find the drop button sharing a grid row with the flagged value label reading ``value_text``.

    The editor grid lays each row out label | misc | content, so a fallback row's value sits in the
    content column and its drop button (when present) in the misc column of the *same* row -- this maps
    one to the other rather than guessing among every button on the surface.

    :param grid_widget: an editor grid widget (one tab's ``QGridLayout`` host).
    :param value_text: the verbatim value label text identifying the row.
    :returns: that row's misc-column `QToolButton`, or ``None`` when the row has no drop button.
    """
    layout = grid_widget.layout()
    assert isinstance(layout, QGridLayout)

    def cell(index: int) -> tuple[QWidget | None, int, int]:
        # getItemPosition is (row, column, rowspan, colspan); the PySide6 stub types it as object, so
        # the cast is what lets a row/column read type-check
        item = layout.itemAt(index)
        row, column, _, _ = cast(tuple[int, int, int, int], layout.getItemPosition(index))
        return (item.widget() if item is not None else None, row, column)

    target_row: int | None = None
    for i in range(layout.count()):
        widget, row, column = cell(i)
        if isinstance(widget, QLabel) and widget.text() == value_text and column == CONTENT_COLUMN:
            target_row = row
            break
    if target_row is None:
        return None
    for i in range(layout.count()):
        widget, row, column = cell(i)
        if isinstance(widget, QToolButton) and row == target_row and column == MISC_COLUMN:
            return widget
    return None


# endregion


# region build_document_form tests
def test_the_form_flags_each_inactive_block_by_whether_its_plugin_is_installed(
    qtbot: QtBot, model: RehuDocumentModel
) -> None:
    """Every inactive block gets a flagged row whose provenance names *why* it's inactive, split by
    whether its plugin is installed here ([[plugins#plugin-blocks]], [[plugins#fallback-editor]], #84).

    Both are inactive purely because the file's ``type`` names neither -- but the user's remedy differs:
    ``reference_images`` has a plugin here, so the fix is "switch the type to it" (not-current-type);
    ``daz3d`` has none, so the fix is "install the plugin" (plugin-absent).

    **Test steps:**

    * build the viewer over a tutorial document carrying ``reference_images`` and ``daz3d`` blocks
    * verify each block's contents are shown verbatim, tooltipped with the provenance its
      installed-ness selects
    """
    tooltips = viewer_tooltips(qtbot, model)

    assert tooltips["{'current_count': 12}"] == PROVENANCE_NOT_CURRENT_TYPE
    assert tooltips["{'sku': '12345'}"] == PROVENANCE_PLUGIN_ABSENT


def test_a_foreign_block_can_be_dropped_from_the_editor(qtbot: QtBot, model: RehuDocumentModel) -> None:
    """A foreign inactive block's editor row carries a drop action that removes the whole block
    ([[plugins#fallback-editor]], #84).

    The explicit *drop* half of carry-vs-drop: clicking it deletes the block through the model, marks the
    document dirty, and hides the row -- the block-level counterpart of an unknown field's remove.

    **Test steps:**

    * build the editor over a document carrying a foreign ``reference_images`` block
    * click that block's drop button
    * verify the block is gone from the document, the model is dirty, and the row is hidden
    """
    editor = build_document_form(model, NameSuggestionModel(model), RehuDocumentImageOrganizer(model)).make_editor(
        model
    )[EDITOR_MAIN_TAB]
    qtbot.addWidget(editor)
    value = next(label for label in editor.findChildren(QLabel) if label.text() == "{'current_count': 12}")
    drop = drop_button_for(editor, "{'current_count': 12}")
    assert drop is not None

    drop.click()

    assert "reference_images" not in model.document.data
    assert model.dirty is True
    assert value.isHidden() is True


def test_an_abandoned_block_has_no_drop_button(qtbot: QtBot) -> None:
    """A claimed-then-abandoned block gets no drop button -- it is already slated to drop on save
    ([[plugins#fallback-editor]], #84).

    Offering a manual drop there would only bypass the #86 discard-log audit trail the save already
    records. A never-claimed foreign block on the same surface *does* get one, proving the button's
    presence tracks the block's fate, not merely its inactivity.

    **Test steps:**

    * over a tutorial document also carrying a foreign ``reference_images`` block, switch to a third type
      so the former ``tutorial`` block is abandoned
    * build the editor and verify the abandoned block's row has no drop button while the foreign one does
    """
    model = RehuDocumentModel(
        RehuDocument(
            {
                "core": {"type": "tutorial", "sources": [{"title": "Foo", "primary": True}]},
                "tutorial": {"rating": 4},
                "reference_images": {"current_count": 12},
            }
        )
    )
    model.resource_type = "collection"
    editor = build_document_form(model, NameSuggestionModel(model), RehuDocumentImageOrganizer(model)).make_editor(
        model
    )[EDITOR_MAIN_TAB]
    qtbot.addWidget(editor)

    assert drop_button_for(editor, "{'users': {'admin': {'rating': 4}}, 'format_version': 2}") is None
    assert drop_button_for(editor, "{'current_count': 12}") is not None


def test_an_unknown_field_in_the_active_block_keeps_its_own_provenance(qtbot: QtBot, model: RehuDocumentModel) -> None:
    """An unrecognized field *inside* the active block is a different situation from a whole inactive
    block, and says so ([[plugins#fallback-editor]]).

    **Test steps:**

    * build the viewer over a document whose active block holds an unrecognized ``mystery`` key
    * verify it is flagged with the newer-version provenance, not the not-this-type one
    """
    tooltips = viewer_tooltips(qtbot, model)

    assert tooltips["42"] == PROVENANCE_NEWER_VERSION


def test_the_forms_known_fields_are_not_flagged(qtbot: QtBot, model: RehuDocumentModel) -> None:
    """A recognized field is rendered by its own field type, never through the unknown fallback.

    Guards the enumeration boundary: the active block's ``rating`` is a known field and the core block's
    fields aren't blocks at all, so neither may show up flagged.

    **Test steps:**

    * build the viewer
    * verify only the three genuinely-unrecognized values are flagged
    """
    assert len(viewer_tooltips(qtbot, model)) == 3


def test_the_viewer_splits_the_strip_and_the_description_off_the_record_fields(
    qtbot: QtBot, model: RehuDocumentModel
) -> None:
    """``make_viewer`` emits two grids: the image strip and the rendered description on the description
    view, everything else on the main view (#299).

    The two tall, scrolling things sat around the record fields on one surface until the split, each
    competing with the other for height.

    **Test steps:**

    * build the viewer surfaces over the sample model
    * verify exactly the two viewer tabs are emitted, main view first
    * verify the description view holds the strip and the Markdown view
    * verify the main view holds neither the strip nor the description
    """
    grids = build_document_form(model, NameSuggestionModel(model), RehuDocumentImageOrganizer(model)).make_viewer(model)
    for grid in grids.values():
        qtbot.addWidget(grid)

    assert list(grids) == [VIEWER_MAIN_TAB, VIEWER_DESCRIPTION_TAB]

    description = grids[VIEWER_DESCRIPTION_TAB]
    assert description.findChild(ImageStrip) is not None
    assert description.findChild(MarkdownView) is not None

    main = grids[VIEWER_MAIN_TAB]
    assert main.findChild(ImageStrip) is None
    assert main.findChild(MarkdownView) is None


def grid_row_of(grid: QGridLayout, widget: QWidget) -> int:
    """The row of ``grid`` holding ``widget``, directly or inside a row's container.

    :param grid: the viewer grid.
    :param widget: the widget to find.
    :returns: its row.
    """
    for row in range(grid.rowCount()):
        for column in (LABEL_COLUMN, MISC_COLUMN, CONTENT_COLUMN):
            item = grid.itemAtPosition(row, column)
            held = item.widget() if item is not None else None
            if held is not None and (held is widget or held.isAncestorOf(widget)):
                return row
    raise AssertionError("the widget is in no row")


def url_links(grid: QWidget) -> list[ElidedLabel]:
    """The record url links in a viewer grid -- the `ElidedLabel`s that are not the location line.

    :param grid: a viewer grid widget.
    :returns: the url links.
    """
    return [link for link in grid.findChildren(ElidedLabel) if not isinstance(link, LocationLine)]


def test_the_record_url_sits_between_the_strip_and_the_description_and_on_the_main_view(
    qtbot: QtBot, model: RehuDocumentModel
) -> None:
    """The url is drawn on both views -- on the description view between the image strip and the
    description (#620).

    **Test steps:**

    * build the viewer surfaces over a model with a url
    * verify the main view holds one url link
    * verify the description view holds one, in a row after the strip's and before the Markdown view's
    """
    model.url = "https://example.com"
    grids = build_document_form(model, NameSuggestionModel(model), RehuDocumentImageOrganizer(model)).make_viewer(model)
    for grid in grids.values():
        qtbot.addWidget(grid)

    assert len(url_links(grids[VIEWER_MAIN_TAB])) == 1
    description = grids[VIEWER_DESCRIPTION_TAB]
    links = url_links(description)
    assert len(links) == 1
    layout = cast(QGridLayout, description.layout())
    strip, markdown = description.findChild(ImageStrip), description.findChild(MarkdownView)
    assert strip is not None and markdown is not None
    assert grid_row_of(layout, strip) < grid_row_of(layout, links[0]) < grid_row_of(layout, markdown)


def test_each_record_url_placement_follows_its_setting_live(qtbot: QtBot, model: RehuDocumentModel) -> None:
    """Each view's url line shows and hides with its own setting while the document stays open (#620).

    **Test steps:**

    * build the viewer surfaces in a shown host, both settings on
    * turn the Main View's setting off, then back on, and verify only the main view's link follows
    * do the same for the Description View's setting
    """
    model.url = "https://example.com"
    grids = build_document_form(model, NameSuggestionModel(model), RehuDocumentImageOrganizer(model)).make_viewer(model)
    for grid in grids.values():
        qtbot.addWidget(grid)
        grid.show()
    (main,) = url_links(grids[VIEWER_MAIN_TAB])
    (description,) = url_links(grids[VIEWER_DESCRIPTION_TAB])
    settings = shared_record_url_settings()

    assert (main.isVisible(), description.isVisible()) == (True, True)
    settings.show_on_main_view = False
    assert (main.isVisible(), description.isVisible()) == (False, True)
    settings.show_on_main_view = True
    assert (main.isVisible(), description.isVisible()) == (True, True)
    settings.show_on_description_view = False
    assert (main.isVisible(), description.isVisible()) == (True, False)
    settings.show_on_description_view = True
    assert (main.isVisible(), description.isVisible()) == (True, True)


def test_the_description_viewer_fills_the_height_its_strip_leaves(qtbot: QtBot, model: RehuDocumentModel) -> None:
    """The rendered description is the description view's filling row, so it grows with the dock
    instead of keeping its natural height under a trailing stretch (#299).

    **Test steps:**

    * build the description view over the sample model
    * verify exactly one grid row carries stretch, and that it is the one holding the Markdown view
    """
    grid_widget = build_document_form(model, NameSuggestionModel(model), RehuDocumentImageOrganizer(model)).make_viewer(
        model
    )[VIEWER_DESCRIPTION_TAB]
    qtbot.addWidget(grid_widget)
    grid = cast(QGridLayout, grid_widget.layout())

    stretched = [row for row in range(grid.rowCount()) if grid.rowStretch(row) > 0]
    assert len(stretched) == 1
    # a vertical row spans the whole grid width from the label column, holding its widgets in one container
    item = grid.itemAtPosition(stretched[0], LABEL_COLUMN)
    assert item is not None
    container = item.widget()
    assert container is not None
    assert container.findChild(MarkdownView) is not None


def test_the_type_is_a_radio_group_in_the_editor_and_nothing_in_the_viewer(
    qtbot: QtBot, model: RehuDocumentModel
) -> None:
    """The type is edited by a radio group on the main editor; the viewer shows nothing for it -- the
    colored badge it used to show there now lives on `DocumentWidget`'s own toolbar, driven from the
    model directly rather than through this field (#309, [[plugins#plugin-blocks]], #83, #310).

    **Test steps:**

    * build both surfaces
    * verify the editor holds the type radio group, and the viewer holds no radio group
    """
    form = build_document_form(model, NameSuggestionModel(model), RehuDocumentImageOrganizer(model))
    editor = form.make_editor(model)[EDITOR_MAIN_TAB]
    viewer = form.make_viewer(model)[VIEWER_MAIN_TAB]
    qtbot.addWidget(editor)
    qtbot.addWidget(viewer)

    assert editor.findChildren(SingleChoiceRadioButtons)
    assert not viewer.findChildren(SingleChoiceRadioButtons)


def type_radios(grid: QWidget) -> dict[str, QRadioButton]:
    """The Main Editor grid's type radio buttons keyed by their label.

    :param grid: the Main Editor grid to inspect.
    :returns: a ``label -> QRadioButton`` map.
    """
    return {
        button.text(): button for button in grid.findChildren(SingleChoiceRadioButtons)[0].findChildren(QRadioButton)
    }


def test_a_bare_unresolved_type_is_offered_checked_but_disabled(qtbot: QtBot) -> None:
    """A document whose type names no installed plugin and carries no block is still shown as that type
    -- checked -- but the radio is disabled: leaving it is one-way, there is no block to switch back
    into, while the installed types stay pickable (#310, [[plugins#plugin-blocks]]).

    **Test steps:**

    * build the main editor over a document typed ``audiopack`` with no ``audiopack`` block
    * verify its radio is checked yet disabled, and an installed type's radio is enabled
    """
    grid = main_editor(qtbot, typed_model("audiopack"))

    radios = type_radios(grid)
    assert radios["Audiopack"].isChecked() is True
    assert radios["Audiopack"].isEnabled() is False
    assert radios["Tutorial"].isEnabled() is True


def test_a_carried_foreign_block_type_stays_pickable(qtbot: QtBot) -> None:
    """A not-installed type the document *carries* a block for is a resurrection target
    ([[plugins#plugin-blocks]]'s worked example), so its radio is checked and enabled, not grayed like a
    bare one (#310).

    **Test steps:**

    * build the main editor over a document typed ``audiopack`` that also holds an ``audiopack`` block
    * verify its radio is checked and enabled
    """
    grid = main_editor(qtbot, typed_model("audiopack", {"audiopack": {"x": 1}}))

    assert type_radios(grid)["Audiopack"].isChecked() is True
    assert type_radios(grid)["Audiopack"].isEnabled() is True


def test_a_type_less_document_shows_its_placeholder_checked_and_plain(qtbot: QtBot) -> None:
    """A brand-new document's empty type is offered as the checked placeholder radio, enabled -- it is
    the document's starting point, not a missing plugin, so it is not grayed (#310).

    **Test steps:**

    * build the main editor over a type-less document
    * verify the placeholder radio is checked and enabled
    """
    grid = main_editor(qtbot, typed_model(""))

    assert type_radios(grid)[NO_TYPE_LABEL].isChecked() is True
    assert type_radios(grid)[NO_TYPE_LABEL].isEnabled() is True


def test_a_type_switch_flags_the_abandoned_block_apart_from_a_foreign_one(qtbot: QtBot) -> None:
    """After a switch, a claimed-then-abandoned inactive block reads as will-drop-on-save while a
    never-claimed foreign block reads as carried ([[plugins#plugin-blocks]]'s steps 1 vs 4, #83).

    This is the "visually distinguish former-identity from foreign" the slice honors: the abandoned
    block's provenance warns it will be deleted, the foreign block's says it is kept.

    **Test steps:**

    * over a tutorial document also carrying a foreign ``reference_images`` block, switch to a third type
    * rebuild the viewer (as the widget does on a switch) and read each flagged block's provenance tooltip
    * verify the abandoned ``tutorial`` block warns of deletion and the foreign one says it is kept
    """
    model = RehuDocumentModel(
        RehuDocument(
            {
                "core": {"type": "tutorial", "sources": [{"title": "Foo", "primary": True}]},
                "tutorial": {"rating": 4},
                "reference_images": {"current_count": 12},
            }
        )
    )
    model.resource_type = "collection"

    tooltips = viewer_tooltips(qtbot, model)

    assert tooltips["{'users': {'admin': {'rating': 4}}, 'format_version': 2}"] == PROVENANCE_ABANDONED_TYPE
    assert tooltips["{'current_count': 12}"] == PROVENANCE_NOT_CURRENT_TYPE


def main_editor(qtbot: QtBot, model: RehuDocumentModel) -> QWidget:
    """Build ``model``'s main editor surface.

    :param qtbot: the Qt fixture owning the built widgets.
    :param model: the model to build the form over.
    :returns: the Main Editor grid; the caller keeps it referenced for as long as it inspects it, since
        ``qtbot`` tracks it only weakly.
    """
    editor = build_document_form(model, NameSuggestionModel(model), RehuDocumentImageOrganizer(model)).make_editor(
        model
    )[EDITOR_MAIN_TAB]
    qtbot.addWidget(editor)
    return editor


def content_count_editor(grid: QWidget) -> ContentCountEdit:
    """Find the content count's composite editor on an already-built editor grid.

    :param grid: the editor surface to search.
    :returns: the ``current_count`` row's editor.
    """
    editor = grid.findChild(ContentCountEdit)
    assert isinstance(editor, ContentCountEdit)
    return editor


def row_editor(grid: QWidget, label_text: str) -> QWidget:
    """Find one row's composite editor by its row label.

    Used for the rows that are not one of the two measurement pairs (``advertised_duration``'s plain
    editor, an unknown field) -- a pair's own editor is a single widget on the surface, found directly by
    type (:func:`size_editor`, :func:`duration_editor`) rather than by label.

    :param grid: the editor surface to search.
    :param label_text: the row's label, e.g. ``"Advertised Duration"``.
    :returns: that row's editor widget; the caller asserts which kind it expected.
    """
    layout = grid.layout()
    assert isinstance(layout, QGridLayout)
    for i in range(layout.count()):
        item = layout.itemAt(i)
        widget = item.widget() if item is not None else None
        row, column, _, _ = cast(tuple[int, int, int, int], layout.getItemPosition(i))
        if isinstance(widget, QLabel) and widget.text() == label_text and column == LABEL_COLUMN:
            content = layout.itemAtPosition(row, CONTENT_COLUMN)
            editor = content.widget() if content is not None else None
            assert editor is not None
            return editor
    raise AssertionError(f"no {label_text!r} row on this surface")


def size_editor(grid: QWidget) -> SizeMeasurementEdit:
    """Find the size pair's composite editor on an already-built editor grid.

    No label to search by, unlike the durations: the two sizes are **one** editor holding both rows
    (#232), so there is exactly one of these on the surface.

    :param grid: the editor surface to search.
    :returns: the size pair's editor.
    """
    editor = grid.findChild(SizeMeasurementEdit)
    assert isinstance(editor, SizeMeasurementEdit)
    return editor


def size_copy_tooltip(label_text: str) -> str:
    """The tooltip naming the size pair's copy action for one of its rows.

    The pair's two copy buttons are icon-only and identical, so what tells them apart is which field each
    stores into -- named in the tooltip, which is therefore also how a test picks one.

    :param label_text: the row's label, ``"Original Size"`` or ``"Current Size"``.
    :returns: that row's copy tooltip.
    """
    return f"Store the computed size in {label_text}"


def duration_editor(grid: QWidget) -> DurationMeasurementEdit:
    """Find the duration pair's composite editor on an already-built editor grid.

    No label to search by, unlike ``advertised_duration``: the two measured durations are **one** editor
    holding both rows (#233), so there is exactly one of these on the surface.

    :param grid: the editor surface to search.
    :returns: the duration pair's editor.
    """
    editor = grid.findChild(DurationMeasurementEdit)
    assert isinstance(editor, DurationMeasurementEdit)
    return editor


def duration_copy_tooltip(label_text: str) -> str:
    """The tooltip naming the duration pair's copy action for one of its rows.

    The pair's two copy buttons are icon-only and identical, so what tells them apart is which field each
    stores into -- named in the tooltip, which is therefore also how a test picks one.

    :param label_text: the row's label, ``"Original Duration"`` or ``"Current Duration"``.
    :returns: that row's copy tooltip.
    """
    return f"Store the computed duration in {label_text}"


def press(editor: QWidget, tooltip: str) -> None:
    """Press the measure row's button whose action carries ``tooltip``.

    Both buttons are icon-only, so the tooltip is what names them apart within one row -- and the search
    is scoped to the row, since the two size rows carry identical tooltips.

    :param editor: the composite editor holding the buttons.
    :param tooltip: the action's tooltip, the row's own ``COMPUTE_TOOLTIP`` or ``APPLY_TOOLTIP``.
    """
    button = next(button for button in editor.findChildren(QToolButton) if button.toolTip() == tooltip)
    button.click()


def test_compute_counts_the_resources_content_images_with_the_configured_extensions(
    qtbot: QtBot, mocker: MockerFixture
) -> None:
    """The count row's Compute action enumerates *this* document's archives, with the extension set the
    user configured -- the wiring the toolkit cannot build for itself (#197, #222, #198) -- inside the
    document's own rename barrier, so a rename asked for mid-count is not refused over it (#355).

    **Test steps:**

    * select a custom extension list in the shared reference-images settings
    * build a reference-images document with a rename coordinator, and its editor, with the enumeration
      mocked to find two entries
    * press Compute and verify the enumeration was handed the document's own path, that set, that
      coordinator and the excluded-files globs
    * verify the measured count reached the row, without touching the stored one
    """
    settings = shared_reference_images_settings()
    settings.extensions = ("bmp", "tif")
    enumerate_content_images = mocker.patch(
        "rehuco_agent.documents.document_fields.enumerate_content_images",
        return_value=[object(), object()],
    )
    coordinator = RenameCoordinator()
    model = RehuDocumentModel(
        RehuDocument({"core": {"type": "reference_images"}}, PACK_PATH), rename_coordinator=coordinator
    )
    grid = main_editor(qtbot, model)
    editor = content_count_editor(grid)

    compute(qtbot, editor, COMPUTE_TOOLTIP)

    enumerate_content_images.assert_called_once_with(
        PACK_PATH, (".bmp", ".tif"), coordinator, shared_excluded_files_settings().excluded_file_patterns
    )
    assert editor.computed == 2
    assert model.current_count is None


def test_compute_measures_nothing_for_a_document_with_no_path(qtbot: QtBot, mocker: MockerFixture) -> None:
    """A document that has never been saved has nothing on disk to count, so the enumeration is not even
    reached -- and no count of ``0`` is reported for it (#198).

    **Test steps:**

    * build the editor over a path-less reference-images document, with the enumeration mocked
    * press Compute
    * verify the enumeration was never called and nothing was computed
    """
    enumerate_content_images = mocker.patch("rehuco_agent.documents.document_fields.enumerate_content_images")
    model = typed_model("reference_images")
    grid = main_editor(qtbot, model)
    editor = content_count_editor(grid)

    compute(qtbot, editor, COMPUTE_TOOLTIP)

    enumerate_content_images.assert_not_called()
    assert editor.computed is None


def test_applying_the_measured_count_writes_it_to_the_document(qtbot: QtBot, mocker: MockerFixture) -> None:
    """Compute then Apply is the whole path from the archives to the stored field -- and only the second
    half of it changes the document (#198).

    **Test steps:**

    * build the editor over a document whose stored count is stale beside a claimed ``500+``, with the
      enumeration finding three
    * press Compute and verify the document is untouched and still clean
    * press Apply and verify the block now holds the measured count, and the model went dirty
    * verify ``advertised_count`` was written by neither press -- nobody can measure a claim
    """
    mocker.patch(
        "rehuco_agent.documents.document_fields.enumerate_content_images",
        return_value=[object(), object(), object()],
    )
    model = RehuDocumentModel(
        RehuDocument(
            {
                "core": {"type": "reference_images"},
                "reference_images": {"current_count": 1, "advertised_count": "500+"},
            },
            PACK_PATH,
        )
    )
    grid = main_editor(qtbot, model)
    editor = content_count_editor(grid)

    compute(qtbot, editor, COMPUTE_TOOLTIP)

    assert model.document.active_field("current_count") == 1
    assert model.dirty is False

    press(editor, APPLY_TOOLTIP)

    assert model.document.active_field("current_count") == 3
    assert model.dirty is True
    assert model.document.active_field("advertised_count") == "500+"


def test_a_tutorial_has_no_content_count_row_to_compute(qtbot: QtBot) -> None:
    """The measure wiring follows the declaration: a Tutorial composes no content count, so its editor
    has no such row at all ([[field-schema#resource-types]], #195).

    **Test steps:**

    * build a tutorial document's main editor
    * verify it holds no content-count editor
    """
    model = typed_model("tutorial")
    grid = main_editor(qtbot, model)

    assert grid.findChild(ContentCountEdit) is None


def compute(
    qtbot: QtBot, editor: MeasuredValueEdit | SizeMeasurementEdit | DurationMeasurementEdit, tooltip: str
) -> None:
    """Press a measure surface's Compute and wait for the off-thread measurement to report back (#223).

    Every kind of measurement runs on a worker thread, so a click alone proves nothing: the assertion has
    to wait for the surface to leave its busy state. All three shapes qualify -- the single-value rows and
    the two pairs, which carry the same ``busy`` (#232, #233).

    :param qtbot: the pytest-qt bot driving the event loop while the measurement runs.
    :param editor: the measure row or pair to compute on.
    :param tooltip: that surface's own compute tooltip.
    """
    press(editor, tooltip)
    qtbot.waitUntil(lambda: not editor.busy)


def test_compute_sums_the_resources_content_with_the_configured_exclusions(qtbot: QtBot, mocker: MockerFixture) -> None:
    """The size row's Compute measures *this* document's content, with the excluded-name list the user
    configured -- the wiring the toolkit cannot build for itself (#223, #226).

    **Test steps:**

    * set a custom pattern list in the shared excluded-files settings
    * build a document's editor with the size scan mocked to find a gigabyte
    * press the pair's one Compute and verify the scan was handed the document's own path and that list
    * verify the measured size reached the pair, without touching either stored one
    """
    shared_excluded_files_settings().patterns = ("*.tmp",)
    content_size_on_disk = mocker.patch(
        "rehuco_agent.documents.document_fields.content_size_on_disk",
        return_value=1073741824,
    )
    model = RehuDocumentModel(RehuDocument({"core": {"type": "tutorial"}}, PACK_PATH))
    grid = main_editor(qtbot, model)
    editor = size_editor(grid)

    compute(qtbot, editor, SIZE_COMPUTE_TOOLTIP)

    content_size_on_disk.assert_called_once_with(PACK_PATH, ("*.tmp",))
    assert editor.computed == 1073741824
    assert model.original_size is None
    assert model.current_size is None


def test_size_compute_measures_nothing_for_a_document_with_no_path(qtbot: QtBot, mocker: MockerFixture) -> None:
    """A document that has never been saved has nothing on disk to measure, so the scan is not even
    reached -- and no size of ``0`` is reported for it (#223).

    **Test steps:**

    * build the editor over a path-less document, with the size scan mocked
    * press the pair's Compute
    * verify the scan was never called and nothing was computed
    """
    content_size_on_disk = mocker.patch("rehuco_agent.documents.document_fields.content_size_on_disk")
    model = typed_model("tutorial")
    grid = main_editor(qtbot, model)
    editor = size_editor(grid)

    compute(qtbot, editor, SIZE_COMPUTE_TOOLTIP)

    content_size_on_disk.assert_not_called()
    assert editor.computed is None


def test_a_resource_that_will_not_read_computes_nothing_rather_than_a_short_size(
    qtbot: QtBot, mocker: MockerFixture
) -> None:
    """Core refuses a partial sum rather than reporting it (#245), and this surface reports *nothing
    measured* for it -- a smaller number would be copied over a real ``original_size`` as though the
    resource had shed those files.

    **Test steps:**

    * build the editor over a document whose size scan refuses with ``ContentUnreachableError``
    * press Compute
    * verify nothing was computed, and the stored size is untouched
    """
    mocker.patch(
        "rehuco_agent.documents.document_fields.content_size_on_disk",
        side_effect=ContentUnreachableError("Part of the resource could not be read: Z:/pack/extras"),
    )
    model = RehuDocumentModel(RehuDocument({"core": {"type": "tutorial", "original_size": 8192}}, PACK_PATH))
    grid = main_editor(qtbot, model)
    editor = size_editor(grid)

    compute(qtbot, editor, SIZE_COMPUTE_TOOLTIP)

    assert editor.computed is None
    assert model.original_size == 8192


def test_the_two_size_rows_accept_one_measurement_independently(qtbot: QtBot, mocker: MockerFixture) -> None:
    """One scan fills both rows, and each row's copy stores it into that field alone: ``original_size``
    is the footprint when complete, the denominator for *how much is left*
    ([[field-schema#duration-size]], #223, #232).

    **Test steps:**

    * build the editor over a document whose two sizes disagree, with the scan finding a third number
    * press the pair's one Compute, then copy into ``Current Size`` alone
    * verify the scan ran **once**, ``current_size`` took the measurement, and ``original_size`` is
      untouched
    """
    content_size_on_disk = mocker.patch(
        "rehuco_agent.documents.document_fields.content_size_on_disk", return_value=4096
    )
    model = RehuDocumentModel(
        RehuDocument({"core": {"type": "tutorial", "original_size": 8192, "current_size": 1024}}, PACK_PATH)
    )
    grid = main_editor(qtbot, model)
    editor = size_editor(grid)

    compute(qtbot, editor, SIZE_COMPUTE_TOOLTIP)
    press(editor, size_copy_tooltip("Current Size"))

    content_size_on_disk.assert_called_once()
    assert model.current_size == 4096
    assert model.original_size == 8192


def test_duration_compute_sums_the_resources_videos_with_the_configured_exclusions(
    qtbot: QtBot, mocker: MockerFixture
) -> None:
    """The duration pair's Compute measures *this* document's videos, reading the same excluded-name list
    the size scan does -- one content set, decided once (#224, #226) -- under the backend and the video
    formats the Videos / Extensions settings page holds (#225).

    **Test steps:**

    * set a custom pattern list in the shared excluded-files settings, and a custom video format in the
      shared videos settings
    * build a tutorial's editor with the duration scan mocked to find 2h 15m
    * press the pair's one Compute and verify the scan was handed the document's own path, that list, the
      configured formats and a probe built from the selected backend
    * verify the total reached the pair, without touching either stored one, and each video's own length was handed
      to the model to keep (#316)
    """
    shared_excluded_files_settings().patterns = ("*.tmp",)
    shared_videos_settings().extensions = ("mkv",)
    measured = {"lesson.mkv": VideoFacts(8100.0)}
    content_videos = mocker.patch("rehuco_agent.documents.document_fields.content_videos", return_value=measured)
    posted = mocker.patch.object(RehuDocumentModel, "post_measured_videos")
    model = RehuDocumentModel(RehuDocument({"core": {"type": "tutorial"}}, PACK_PATH))
    grid = main_editor(qtbot, model)
    editor = duration_editor(grid)

    compute(qtbot, editor, DURATION_COMPUTE_TOOLTIP)

    path, probe = content_videos.call_args.args
    assert path == PACK_PATH
    assert isinstance(probe, MediaInfoDurationProbe)
    assert content_videos.call_args.kwargs == {
        "video_extensions": (".mkv",),
        "excluded_patterns": ("*.tmp",),
    }
    assert editor.computed == 8100
    assert model.original_duration is None
    assert model.current_duration is None
    posted.assert_called_once_with(PoolRelay.instance(), model.key, measured)


def test_duration_compute_measures_nothing_for_a_document_with_no_path(qtbot: QtBot, mocker: MockerFixture) -> None:
    """A document that has never been saved has no videos to measure, so the scan is not even reached --
    and no duration of ``0`` is reported for it (#224).

    **Test steps:**

    * build the editor over a path-less tutorial, with the duration scan mocked
    * press the pair's Compute
    * verify the scan was never called and nothing was computed
    """
    content_videos = mocker.patch("rehuco_agent.documents.document_fields.content_videos")
    model = typed_model("tutorial")
    grid = main_editor(qtbot, model)
    editor = duration_editor(grid)

    compute(qtbot, editor, DURATION_COMPUTE_TOOLTIP)

    content_videos.assert_not_called()
    assert editor.computed is None


def test_a_probe_that_cannot_run_computes_nothing_rather_than_zero(qtbot: QtBot, mocker: MockerFixture) -> None:
    """A backend that cannot run here reports *nothing measured*, never a duration of ``0``: a silent
    zero is indistinguishable from a tutorial holding no video, and would be applied over a real
    ``original_duration`` without anyone noticing (#224).

    Making that visible *before* a scan is run is the settings page's job (#225); what this pins is that
    it never reads as a measurement.

    **Test steps:**

    * build the editor over a tutorial whose duration scan raises ``DurationProbeError``
    * press Compute
    * verify nothing was computed, and the stored duration is untouched
    """
    mocker.patch(
        "rehuco_agent.documents.document_fields.content_videos",
        side_effect=DurationProbeError("ffprobe was not found on PATH, and no path is configured."),
    )
    model = RehuDocumentModel(
        RehuDocument({"core": {"type": "tutorial"}, "tutorial": {"original_duration": 8100}}, PACK_PATH)
    )
    grid = main_editor(qtbot, model)
    editor = duration_editor(grid)

    compute(qtbot, editor, DURATION_COMPUTE_TOOLTIP)

    assert editor.computed is None
    assert model.original_duration == 8100


def test_a_resource_that_will_not_read_computes_no_duration_either(qtbot: QtBot, mocker: MockerFixture) -> None:
    """The same refusal reaches the duration pair through the same walk, and reads the same way here: a
    runtime totaled over the branches that answered is not this tutorial's (#245).

    **Test steps:**

    * build the editor over a tutorial whose duration scan refuses with ``ContentUnreachableError``
    * press Compute
    * verify nothing was computed, and the stored duration is untouched
    """
    mocker.patch(
        "rehuco_agent.documents.document_fields.content_videos",
        side_effect=ContentUnreachableError("Part of the resource could not be read: Z:/pack/extras"),
    )
    model = RehuDocumentModel(
        RehuDocument({"core": {"type": "tutorial"}, "tutorial": {"original_duration": 8100}}, PACK_PATH)
    )
    grid = main_editor(qtbot, model)
    editor = duration_editor(grid)

    compute(qtbot, editor, DURATION_COMPUTE_TOOLTIP)

    assert editor.computed is None
    assert model.original_duration == 8100


def test_the_two_duration_rows_accept_one_measurement_independently(qtbot: QtBot, mocker: MockerFixture) -> None:
    """One scan fills both rows, and each row's copy stores it into that field alone: ``original_duration``
    is the length when complete, the denominator for *how much is left*
    ([[field-schema#duration-size]], #224, #233).

    **Test steps:**

    * build the editor over a tutorial whose two durations disagree, with the scan finding a third number
    * press the pair's one Compute, then copy into ``Current Duration`` alone
    * verify the scan ran **once**, ``current_duration`` took the measurement, and ``original_duration``
      is untouched
    """
    content_videos = mocker.patch(
        "rehuco_agent.documents.document_fields.content_videos", return_value={"a.mp4": VideoFacts(4050.0)}
    )
    model = RehuDocumentModel(
        RehuDocument(
            {"core": {"type": "tutorial"}, "tutorial": {"original_duration": 8100, "current_duration": 7000}},
            PACK_PATH,
        )
    )
    grid = main_editor(qtbot, model)
    editor = duration_editor(grid)

    compute(qtbot, editor, DURATION_COMPUTE_TOOLTIP)
    press(editor, duration_copy_tooltip("Current Duration"))

    content_videos.assert_called_once()
    assert model.current_duration == 4050
    assert model.original_duration == 8100


def test_the_advertised_duration_has_no_measure_row(qtbot: QtBot) -> None:
    """The claim carries no Compute: ``advertised_duration`` exists so ``original_duration`` can be
    checked against it -- *"did I get everything"* -- and measuring it would erase the comparison
    ([[field-schema#duration-size]], #224).

    **Test steps:**

    * build a tutorial's editor
    * verify the advertised row's editor is a plain `DurationEdit` and not a measure row
    """
    grid = main_editor(qtbot, typed_model("tutorial"))

    editor = row_editor(grid, "Advertised Duration")

    assert isinstance(editor, DurationEdit)
    assert not isinstance(editor, MeasuredValueEdit)


# endregion


# region composed_field_specs tests
def test_a_reference_images_document_composes_no_duration_and_no_level() -> None:
    """A ReferenceImages resource shows only the fields its own type declares
    ([[field-schema#resource-types]], #195).

    The bug this closes: composed from one flat list for every type, a ``reference_images`` document
    rendered three durations and a ``Level`` -- all four Tutorial-only. It declares no duration at all,
    which is why the value that leaked as `720` in tc4 has nowhere to land.

    ``viewed``/``todo`` go with them: progress through timed material is not something a reference-image
    pack has. ``complete`` stays, meaning *has all its parts* -- every image of the pack.

    **Test steps:**

    * compose the record fields for a ``reference_images`` document
    * verify no duration, no ``level`` and neither progress flag is composed
    * verify the fields it does share are still there
    """
    names = composed_names(typed_model("reference_images"))

    assert not [name for name in names if name.endswith("_duration")]
    for absent in ("level", "viewed", "todo"):
        assert absent not in names
    for present in ("rating", "collections", "complete", "online", "keep", "favorite"):
        assert present in names


def test_a_reference_images_document_composes_the_count_pair() -> None:
    """The claimed/measured count pair renders on ReferenceImages, each through its own toolkit type
    ([[field-schema#resource-types]], [[field-schema#field-types]], #196, #198).

    The type's fields of its own: one count was declared on the view-model, coerced by core and
    round-tripped for slices, while no `FieldSpec` named it -- so it appeared on neither surface. The two
    take different types deliberately: ``advertised_count`` is text, because the claim it carries may be
    open-ended (``500+``), while ``current_count`` is the measured integer whose ``None`` renders empty
    and whose genuine ``0`` renders honestly, keeping an unscanned archive distinguishable from one
    holding no content images ([[field-schema#deferred-items]]).

    **Test steps:**

    * compose the record fields for a ``reference_images`` document
    * verify each count is composed exactly once, under its own field type
    """
    specs = [spec for spec in composed_field_specs(typed_model("reference_images")) if spec.name.endswith("_count")]

    assert [(spec.name, spec.type) for spec in specs] == [
        ("advertised_count", "count_claim"),
        ("current_count", "content_count"),
    ]


def test_a_tutorial_document_composes_neither_count() -> None:
    """The other direction: a Tutorial composes neither half of the ReferenceImages-only count pair
    ([[field-schema#resource-types]], #195, #198).

    Asserted over the declaration as well as the composed names: #196 gave the count a field spec and
    #198 split it in two, and this pair of assertions is what pins that both landed on
    ReferenceImages alone rather than on the one shared list.

    **Test steps:**

    * verify a Tutorial composes its own durations and ``level``
    * verify neither the composed specs nor the Tutorial declaration names either count
    """
    names = composed_names(typed_model("tutorial"))

    assert "advertised_duration" in names
    assert "level" in names
    for absent in ("advertised_count", "current_count"):
        assert absent not in names
        assert absent not in TUTORIAL_PLUGIN.field_names


def test_a_tutorial_composes_the_two_measured_durations_apart_from_the_claim() -> None:
    """The three durations do not all take the same toolkit type ([[field-schema#duration-size]], #224,
    #233).

    ``original_duration`` and ``current_duration`` are **measured**, so they compose as **one**
    ``duration_pair`` spec carrying the shared compute/copy row. ``advertised_duration`` is the coarse web
    claim kept precisely so ``original_duration`` can be checked against it -- *"did I get everything"* --
    so it stays a plain ``duration``: a measure row on it would erase the comparison by inviting the two
    to be made equal. The same split ``count_claim``/``content_count`` already draws on the count pair.

    **Test steps:**

    * compose the record fields for a Tutorial
    * verify each duration spec is composed exactly once, under its own field type
    """
    specs = [spec for spec in composed_field_specs(typed_model("tutorial")) if spec.name.endswith("_duration")]

    assert [(spec.name, spec.type, spec.partner_name) for spec in specs] == [
        ("advertised_duration", "duration", None),
        ("original_duration", "duration_pair", "current_duration"),
    ]


def test_a_collection_composes_the_common_core_and_none_of_the_resource_fields() -> None:
    """A Collection declares no fields of its own, so it composes the common core and stops
    ([[field-schema#resource-types]], #195).

    A series node is not something rated, marked viewed, or filed under a learning path -- so none of
    the fields Tutorial and ReferenceImages share appear on it either. Which fields the type eventually
    gains is deferred until a real collection is in hand ([[field-schema#deferred-items]]).

    **Test steps:**

    * compose the record fields for a ``collection`` document
    * verify every composed name is a common-core one
    * verify the shared resource fields, the durations, and ``level`` are all absent
    """
    names = composed_names(typed_model("collection"))

    assert names
    assert all(name in CORE_FIELD_NAMES for name in names)
    for absent in ("rating", "complete", "collections", "learning_paths", "level", "current_duration"):
        assert absent not in names


def test_a_not_installed_type_composes_the_common_core_and_falls_back_for_its_whole_block() -> None:
    """A type with no plugin installed here keeps today's behavior: its block's keys reach the generic
    fallback rows ([[plugins#fallback-editor]], #195).

    The guard against a narrowed field list *swallowing* a value: a ``daz3d`` block's ``level`` renders
    on no type, so recognition has to narrow with the composition -- the same declaration answers both,
    and an undeclared key surfaces as an unknown field the user can read and drop.

    **Test steps:**

    * compose over a ``daz3d`` document whose block holds a Tutorial-only key and a foreign one
    * verify only common-core fields compose
    * verify **both** block keys reach the unknown-field fallback
    """
    model = typed_model("daz3d", {"daz3d": {"level": ["any"], "sku": "12345"}})

    assert all(name in CORE_FIELD_NAMES for name in composed_names(model))
    assert model.unknown_field_names() == ["level", "sku"]


def test_a_stray_field_of_another_type_falls_back_rather_than_going_unrendered() -> None:
    """A field its own type doesn't declare is surfaced through the fallback, not swallowed -- and is
    carried verbatim either way (#195).

    The model's `SimpleProperty` set stays whole, so it is the *composition* that is per-type, not the
    view-model: a Tutorial carrying a stray ``current_count`` still round-trips it, and the block's own
    keys are what the fallback reports.

    **Test steps:**

    * verify a Tutorial block's ``current_count`` reads as an unknown field
    * verify a ReferenceImages block's ``level`` does the same, in the other direction
    """
    tutorial = typed_model("tutorial", {"tutorial": {"current_count": 3, "level": ["any"]}})
    reference_images = typed_model("reference_images", {"reference_images": {"current_count": 3, "level": ["any"]}})

    assert tutorial.unknown_field_names() == ["current_count"]
    assert reference_images.unknown_field_names() == ["level"]


def test_a_type_switch_recomposes_to_the_incoming_types_fields_and_back() -> None:
    """Switching the type re-resolves the composition to the incoming type's declaration, both ways
    ([[plugins#plugin-blocks]], #83, #195).

    A type switch already drives a full rebuild through ``active_block_changed``; this extends *what*
    gets rebuilt rather than adding a seam, so the durations leave on the way to ReferenceImages and
    come back on the way home.

    **Test steps:**

    * compose over a Tutorial, then switch the type to ``reference_images`` and recompose
    * verify the durations and ``level`` are gone
    * switch back and verify they return
    """
    model = typed_model("tutorial")
    assert "original_duration" in composed_names(model)

    model.resource_type = "reference_images"

    names = composed_names(model)
    assert "original_duration" not in names
    assert "level" not in names

    model.resource_type = "tutorial"

    assert "original_duration" in composed_names(model)
    assert "level" in composed_names(model)


def test_a_pair_spec_narrows_to_the_names_the_type_declares(mocker: MockerFixture) -> None:
    """A spec naming two model fields survives on either name and is narrowed to the declared ones, so a
    type declaring one composes a coherent single row rather than a composite bound to a field that type
    does not have (#232).

    Both sizes are common core today, so no shipped declaration exercises this -- which is exactly why it
    is pinned against a narrowed declaration rather than left as a fact about the current plugins: the
    rule must hold when a future type stops being that accident.

    **Test steps:**

    * narrow the core declaration so only ``current_size`` is declared, then compose a Tutorial
    * verify the pair spec survives, led by ``current_size`` with no partner
    * narrow away both names and verify the spec is gone entirely
    """
    core_without_original = tuple(name for name in CORE_FIELD_NAMES if name != "original_size")
    mocker.patch("rehuco_agent.documents.document_fields.CORE_FIELD_NAMES", core_without_original)

    specs = [spec for spec in composed_field_specs(typed_model("tutorial")) if spec.type == "size_pair"]
    assert [(spec.name, spec.partner_name) for spec in specs] == [("current_size", None)]

    mocker.patch(
        "rehuco_agent.documents.document_fields.CORE_FIELD_NAMES",
        tuple(name for name in core_without_original if name != "current_size"),
    )

    assert not [spec for spec in composed_field_specs(typed_model("tutorial")) if spec.type == "size_pair"]


def test_every_declared_field_spec_is_claimed_by_the_core_or_a_plugin() -> None:
    """No entry in the toolkit-type map renders on **no** type ([[field-schema#resource-types]], #195).

    Guards the hole this slice found: ``current_count`` was declared on the model and coerced by core
    while no `FieldSpec` named it, so it rendered nowhere. This pins the reverse -- a spec whose name no
    declaration claims is composed for no type at all, which is the same defect seen from the other end.

    **Test steps:**

    * collect every name the core and the shipped plugins declare
    * verify **every** name each entry in the toolkit-type map binds is one of them -- a pair spec's
      ``partner_name`` included (#232), since an unclaimed partner is the same render-nowhere hole one
      narrowing away
    """
    declared = {*CORE_FIELD_NAMES, *(name for plugin in BUILTIN_PLUGINS for name in plugin.field_names)}

    assert {name for spec in MODEL_AGNOSTIC_FIELD_SPECS for name in spec.names} <= declared


# endregion


# region measurements and a switched record (#470)
def two_packs(tmp_path: Path) -> tuple[Path, Path]:
    """Two real reference-images records, so a model can switch between them without its form rebuilding.

    :param tmp_path: the folder to write both under.
    :returns: the two ``.rehu`` paths.
    """
    paths = (tmp_path / "a" / "info.rehu", tmp_path / "b" / "info.rehu")
    for path in paths:
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"core": {"type": "reference_images"}}), encoding="utf-8")
    return paths


def all_editors(qtbot: QtBot, model: RehuDocumentModel) -> dict[object, QWidget]:
    """Build every editor surface of ``model``'s form, and return them all.

    A model that loads another record keeps its form and reseeds every bound editor, so a test that keeps
    only the main tab leaves the others to be collected under the model's feet.

    :param qtbot: the Qt fixture owning the built widgets.
    :param model: the model to build the form over.
    :returns: the surfaces by tab; the caller keeps them referenced.
    """
    names = NameSuggestionModel(model)
    organizer = RehuDocumentImageOrganizer(model)
    form = build_document_form(model, names, organizer)
    tabs = form.make_editor(model)
    for tab in tabs.values():
        qtbot.addWidget(tab)
    # the form and its helpers live as long as the surface the caller keeps
    setattr(tabs[EDITOR_MAIN_TAB], "form_keepers", (names, organizer, form))
    return cast(dict[object, QWidget], tabs)


def test_a_measurement_does_not_outlive_the_record_it_was_made_for(
    qtbot: QtBot, mocker: MockerFixture, tmp_path: Path
) -> None:
    """The measured count and sizes are what this session found in one record; the record that replaces it
    in the preview starts with none (#470).

    **Test steps:**

    * measure the count and the size in record ``A``, with both scans mocked
    * load record ``B`` into the same model, which keeps its form
    * verify neither editor shows a measurement any more, and the stored values are untouched
    """
    mocker.patch("rehuco_agent.documents.document_fields.enumerate_content_images", return_value=[object()])
    mocker.patch("rehuco_agent.documents.document_fields.content_size_on_disk", return_value=1024)
    path_a, path_b = two_packs(tmp_path)
    model = RehuDocumentModel(RehuDocument.load(path_a))
    tabs = all_editors(qtbot, model)
    grid = tabs[EDITOR_MAIN_TAB]
    count, size = content_count_editor(grid), size_editor(grid)
    compute(qtbot, count, COMPUTE_TOOLTIP)
    compute(qtbot, size, SIZE_COMPUTE_TOOLTIP)
    assert (count.computed, size.computed) == (1, 1024)

    model.load(path_b)

    assert (count.computed, size.computed) == (None, None)
    assert model.current_count is None
    assert model.original_size is None


def test_an_answer_for_another_record_is_dropped(qtbot: QtBot, mocker: MockerFixture, tmp_path: Path) -> None:
    """A scan still running when the preview moves on reports into nothing: its answer is about ``A``, and
    ``B`` is shown (#470).

    **Test steps:**

    * start a count in record ``A`` whose scan waits on a gate
    * load record ``B`` and verify the editor already left its busy state with nothing computed
    * open the gate and let the scan finish, then verify ``B`` still shows nothing
    * measure again in ``B`` and verify that answer lands
    """
    gate = Event()

    def scan(*_: object) -> list[object]:
        assert gate.wait(10)
        return [object(), object()]

    enumerate_content_images = mocker.patch(
        "rehuco_agent.documents.document_fields.enumerate_content_images", side_effect=scan
    )
    path_a, path_b = two_packs(tmp_path)
    model = RehuDocumentModel(RehuDocument.load(path_a))
    tabs = all_editors(qtbot, model)
    editor = content_count_editor(tabs[EDITOR_MAIN_TAB])
    press(editor, COMPUTE_TOOLTIP)
    assert editor.busy is True

    model.load(path_b)
    assert editor.busy is False
    assert editor.computed is None
    gate.set()
    QThreadPool.globalInstance().waitForDone()
    QCoreApplication.processEvents()

    assert editor.computed is None

    enumerate_content_images.side_effect = lambda *_: [object()]
    compute(qtbot, editor, COMPUTE_TOOLTIP)
    assert editor.computed == 1


def test_an_answer_posted_just_before_the_switch_is_dropped_too(
    qtbot: QtBot, mocker: MockerFixture, tmp_path: Path
) -> None:
    """The judgment is made on the GUI thread, after the switch, not on the worker: an answer the worker
    posted a moment *before* the switch is still about ``A``, and is still dropped (#470).

    **Test steps:**

    * start a count in record ``A`` and let its scan finish, without letting the GUI thread process the
      queued answer
    * load record ``B``, then process the queue
    * verify the answer never reached the editor
    """
    gate = Event()

    def scan(*_: object) -> list[object]:
        assert gate.wait(10)
        return [object(), object()]

    mocker.patch("rehuco_agent.documents.document_fields.enumerate_content_images", side_effect=scan)
    path_a, path_b = two_packs(tmp_path)
    model = RehuDocumentModel(RehuDocument.load(path_a))
    tabs = all_editors(qtbot, model)
    editor = content_count_editor(tabs[EDITOR_MAIN_TAB])
    press(editor, COMPUTE_TOOLTIP)
    gate.set()
    # the worker has posted its answer; the GUI thread has not processed it yet
    QThreadPool.globalInstance().waitForDone()

    model.load(path_b)
    QCoreApplication.processEvents()

    assert editor.computed is None
    assert editor.busy is False


def test_a_measurement_that_ends_in_its_own_record_lands(qtbot: QtBot, mocker: MockerFixture, tmp_path: Path) -> None:
    """Neither a revert of the same file nor a rename is a switch, so a scan running through one still lands
    (#470).

    **Test steps:**

    * start a count in record ``A`` whose scan waits on a gate
    * revert the model, which reads the same file again
    * open the gate and verify the answer arrived
    """
    gate = Event()

    def scan(*_: object) -> list[object]:
        assert gate.wait(10)
        return [object(), object()]

    mocker.patch("rehuco_agent.documents.document_fields.enumerate_content_images", side_effect=scan)
    path_a, _ = two_packs(tmp_path)
    model = RehuDocumentModel(RehuDocument.load(path_a))
    tabs = all_editors(qtbot, model)
    editor = content_count_editor(tabs[EDITOR_MAIN_TAB])
    press(editor, COMPUTE_TOOLTIP)

    model.revert()
    gate.set()
    qtbot.waitUntil(lambda: not editor.busy)

    assert editor.computed == 2


# endregion
