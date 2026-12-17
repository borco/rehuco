"""Tests for RootLayoutsEditor and its tables: a root's layouts and fallbacks, edited (#578, #637)."""

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, Qt
from PySide6.QtWidgets import QComboBox, QLineEdit, QStyleOptionViewItem, QTableView
from pytest import fixture
from pytestqt.qtbot import QtBot
from rehuco_agent.fields.widgets.string_map_editor import MapChoicesDelegate, StringMapEditor
from rehuco_agent.fields.widgets.string_map_model import KEY_COLUMN, VALUE_COLUMN, StringMapModel
from rehuco_agent.rehuco.root_layouts_editor import RootLayoutsEditor
from rehuco_agent.settings.location_replacements_settings import shared_location_replacements_settings
from rehuco_agent.settings.root_layout_templates_settings import shared_root_layout_templates_settings
from rehuco_core import (
    BUCKETS_LAST_PROBLEM,
    DEFAULT_PLUGIN_REGISTRY,
    KEEP_NOT_LAST_PROBLEM,
    OVERLAP_PROBLEM,
    PLACEHOLDERS,
    UNNAMED_LEVEL_PROBLEM,
    ReplacementRule,
)

LIBRARY = ("{authors}/{title}", "{publisher}/{title}{{ ({count})}}", "{author}/{title}")
"""A library of templates: one every type accepts, one only a type with a count does, one naming no placeholder."""


@fixture(name="editor")
def fixture_editor(qtbot: QtBot) -> RootLayoutsEditor:
    """An editor showing one layout and one fallback.

    :param qtbot: pytest-qt fixture.
    :returns: the editor.
    """
    built = RootLayoutsEditor()
    qtbot.addWidget(built)
    built.set_values({"tutorial": ("{authors}/{title}",)}, {"authors": "Unknown"})
    return built


def tables(editor: RootLayoutsEditor) -> tuple[StringMapEditor, StringMapEditor]:
    """The layouts table and the fallbacks table.

    :param editor: the editor.
    :returns: both, in that order.
    """
    found = tuple(editor.findChild(StringMapEditor, name) for name in ("layouts_editor", "fallbacks_editor"))
    assert all(table is not None for table in found)
    return found  # type: ignore[return-value]


def string_map(table: StringMapEditor) -> StringMapModel:
    """A table's model, as the string map it is.

    :param table: the table.
    :returns: its model.
    """
    assert isinstance(table.model, StringMapModel)
    return table.model


def view(table: StringMapEditor) -> QTableView:
    """A table's view.

    :param table: the table.
    :returns: its view.
    """
    assert isinstance(table.view, QTableView)
    return table.view


def test_the_values_set_are_shown_without_an_edit_being_announced(qtbot: QtBot) -> None:
    """Filling the tables is what the owner does; only a person's edit is announced.

    **Test steps:**

    * build an editor, listen for edits, and set its values
    * verify the maps read back and nothing was announced
    """
    editor = RootLayoutsEditor()
    qtbot.addWidget(editor)

    with qtbot.assertNotEmitted(editor.edited):
        editor.set_values({"*": ("*",)}, {"title": "Untitled"})

    assert (editor.layouts, editor.fallbacks) == ({"*": ("*",)}, {"title": "Untitled"})


def test_an_edit_of_either_table_is_announced_once(qtbot: QtBot, editor: RootLayoutsEditor) -> None:
    """Each table's edit reaches the owner, with the maps as they now are.

    **Test steps:**

    * retype a layout, then the fallback of authors
    * verify an announcement for each and the maps read back
    """
    layouts, fallbacks = tables(editor)

    with qtbot.waitSignal(editor.edited):
        layouts.model.setData(layouts.model.index(0, VALUE_COLUMN), "{title}")
    with qtbot.waitSignal(editor.edited):
        fallbacks.model.setData(fallbacks.model.index(PLACEHOLDERS.index("authors"), VALUE_COLUMN), "Anonymous")

    assert (editor.layouts, editor.fallbacks) == ({"tutorial": ("{title}",)}, {"authors": "Anonymous"})


def test_the_layouts_type_is_picked_from_the_installed_types_or_typed(qtbot: QtBot, editor: RootLayoutsEditor) -> None:
    """A layout's type is edited in a combo of ``*`` and every installed type, which takes other text too; its
    template in a combo of ``*`` and the library, and a fallback's text in a plain field.

    **Test steps:**

    * open the editor of the layout's type and read its choices, pick another and write it back
    * open the template's editor, and the fallback text's
    * verify the combo and its choices, the value written, a combo of ``*`` alone for the template of an empty library,
      and a plain field for the fallback
    """
    layouts, fallbacks = tables(editor)
    delegate = view(layouts).itemDelegate()
    assert isinstance(delegate, MapChoicesDelegate)
    key = layouts.model.index(0, KEY_COLUMN)

    combo = delegate.createEditor(view(layouts).viewport(), QStyleOptionViewItem(), key)
    qtbot.addWidget(combo)
    delegate.setEditorData(combo, key)

    assert isinstance(combo, QComboBox) and combo.isEditable()
    assert delegate.choices == ("*", *DEFAULT_PLUGIN_REGISTRY.main_keys)
    assert [combo.itemText(row) for row in range(combo.count())] == list(delegate.choices)
    assert combo.currentText() == "tutorial"
    combo.setCurrentText("reference_images")
    delegate.setModelData(combo, layouts.model, key)
    assert editor.layouts == {"reference_images": ("{authors}/{title}",)}

    template = layouts.model.index(0, VALUE_COLUMN)
    field = delegate.createEditor(view(layouts).viewport(), QStyleOptionViewItem(), template)
    qtbot.addWidget(field)
    delegate.setEditorData(field, template)
    delegate.setModelData(field, layouts.model, template)
    assert isinstance(field, QComboBox) and field.isEditable()
    assert [field.itemText(row) for row in range(field.count())] == ["*"]
    fallback = fallbacks.model.index(0, VALUE_COLUMN)
    plain = view(fallbacks).itemDelegate().createEditor(view(fallbacks).viewport(), QStyleOptionViewItem(), fallback)
    qtbot.addWidget(plain)
    assert isinstance(plain, QLineEdit)
    fallback_delegate = view(fallbacks).itemDelegate()
    fallback_delegate.setEditorData(plain, fallback)
    plain.setText("Anonymous")
    fallback_delegate.setModelData(plain, fallbacks.model, fallback)
    assert editor.fallbacks == {"title": "Anonymous", "authors": "Unknown"}


def template_choices(qtbot: QtBot, editor: RootLayoutsEditor, key: str) -> list[str]:
    """What the template drop-down of a layout of this type offers.

    :param qtbot: pytest-qt fixture.
    :param editor: the editor.
    :param key: the layout's type.
    :returns: the combo's items.
    """
    layouts, _ = tables(editor)
    editor.set_values({key: ("*",)}, {})
    template = layouts.model.index(0, VALUE_COLUMN)
    combo = view(layouts).itemDelegate().createEditor(view(layouts).viewport(), QStyleOptionViewItem(), template)
    qtbot.addWidget(combo)
    assert isinstance(combo, QComboBox)
    return [combo.itemText(row) for row in range(combo.count())]


def test_the_template_drop_down_offers_star_then_the_library_templates_the_type_accepts(
    qtbot: QtBot, editor: RootLayoutsEditor
) -> None:
    """Each row's drop-down is ``*`` and the library's templates valid for that row's type, in library order: ``*``
    takes only the base placeholders, a type with a count also the templates naming it, and one that names an
    unknown placeholder is offered nowhere (#637).

    **Test steps:**

    * put three templates in the library: one of the base placeholders, one naming ``{count}``, one with a typo
    * read the drop-down of a ``*`` row, a ``tutorial`` row and a ``reference_images`` row
    * verify the base template for the first two, both for the third, and the typo in none
    """
    shared_root_layout_templates_settings().templates = LIBRARY

    assert template_choices(qtbot, editor, "*") == ["*", LIBRARY[0]]
    assert template_choices(qtbot, editor, "tutorial") == ["*", LIBRARY[0]]
    assert template_choices(qtbot, editor, "reference_images") == ["*", LIBRARY[0], LIBRARY[1]]


def test_a_star_row_of_the_library_is_not_offered_a_second_time(qtbot: QtBot, editor: RootLayoutsEditor) -> None:
    """The drop-down has ``*`` already, so a ``*`` the library holds, flagged there, adds nothing (#637).

    **Test steps:**

    * put a ``*`` and a template in the library
    * verify the drop-down offers ``*`` once, then the template
    """
    shared_root_layout_templates_settings().templates = ("*", LIBRARY[0])

    assert template_choices(qtbot, editor, "tutorial") == ["*", LIBRARY[0]]


def test_a_template_invalid_for_its_type_is_flagged_and_still_saved_as_typed(editor: RootLayoutsEditor) -> None:
    """A template the type cannot use is colored with the reason as its tooltip, and kept (#637).

    **Test steps:**

    * set layouts of a typo for ``tutorial``, of ``{count}`` for ``*``, of ``{count}`` for ``reference_images``, and
      of ``*`` for another type, each naming the title
    * verify the first two have a warning color and a reason, the last two have neither
    * verify all four are read back as typed
    """
    layouts, _ = tables(editor)
    typed = {
        "tutorial": ("{author}",),
        "*": ("{count} {title}",),
        "reference_images": ("{count} {title}",),
        "other": ("*",),
    }
    editor.set_values(typed, {})

    def flagged(row: int) -> tuple[bool, bool]:
        index = layouts.model.index(row, VALUE_COLUMN)
        return (
            index.data(Qt.ItemDataRole.ForegroundRole) is not None,
            bool(index.data(Qt.ItemDataRole.ToolTipRole)),
        )

    assert [flagged(row) for row in range(4)] == [(True, True), (True, True), (False, False), (False, False)]
    assert editor.layouts == typed


def test_a_buckets_level_is_any_types_and_a_misplaced_one_is_flagged(editor: RootLayoutsEditor) -> None:
    """Every type's template may name ``{buckets}``, as a level of its own before another; as the last level it is
    flagged with the reason (#680).

    **Test steps:**

    * set a ``*`` template bucketing its last level, and a ``tutorial`` one ending in ``{buckets}``
    * verify the first is not flagged and the second is, its tooltip the reason
    """
    layouts, _ = tables(editor)
    editor.set_values({"*": ("{site}/{buckets}/{site_id}",), "tutorial": ("{title}/{buckets}",)}, {})

    good, misplaced = (layouts.model.index(row, VALUE_COLUMN) for row in range(2))

    assert good.data(Qt.ItemDataRole.ToolTipRole) in (None, "")
    assert misplaced.data(Qt.ItemDataRole.ToolTipRole) == BUCKETS_LAST_PROBLEM


def test_the_fallbacks_are_one_fixed_row_per_placeholder_and_only_what_is_filled_is_kept(
    editor: RootLayoutsEditor,
) -> None:
    """The fallbacks table always lists the placeholders that name a field, whatever the root holds, with only *When
    empty* editable; an empty one is not written, and a key of no placeholder is dropped (#637).

    **Test steps:**

    * show fallbacks of authors and of a key that is no placeholder
    * verify one row per placeholder, the key column read-only and the value column editable
    * verify only the authors fallback is read back, and that an empty cell leaves it out again
    """
    _, fallbacks = tables(editor)
    editor.set_values({}, {"authors": "Unknown", "color": "Red"})
    model = fallbacks.model

    assert [model.index(row, KEY_COLUMN).data() for row in range(model.rowCount())] == list(PLACEHOLDERS)
    assert not model.flags(model.index(0, KEY_COLUMN)) & Qt.ItemFlag.ItemIsEditable
    assert model.flags(model.index(0, VALUE_COLUMN)) & Qt.ItemFlag.ItemIsEditable
    assert editor.fallbacks == {"authors": "Unknown"}

    model.setData(model.index(PLACEHOLDERS.index("authors"), VALUE_COLUMN), "")
    assert editor.fallbacks == {}


def test_the_fallbacks_table_cannot_grow_and_takes_the_whole_width(qtbot: QtBot, editor: RootLayoutsEditor) -> None:
    """No row can be added, duplicated or removed from the fallbacks, and with no button column the table takes the
    editor's whole width (#637).

    **Test steps:**

    * ask the fallbacks table to insert, remove, duplicate and delete a row
    * verify five rows still, and the three actions hidden
    * show the editor and verify the button column hidden and the table as wide as its editor
    """
    _, fallbacks = tables(editor)
    model = fallbacks.model

    assert not model.insertRow(0)
    assert not model.removeRow(0)
    fallbacks.item_actions.duplicate_action.trigger()
    fallbacks.item_actions.delete_action.trigger()

    assert model.rowCount() == len(PLACEHOLDERS)
    assert not any(
        action.isVisible()
        for action in (
            fallbacks.item_actions.insert_action,
            fallbacks.item_actions.duplicate_action,
            fallbacks.item_actions.delete_action,
        )
    )
    editor.show()
    qtbot.waitExposed(editor)
    assert not fallbacks.item_actions.isVisible()
    assert fallbacks.view.width() == fallbacks.width()


def test_f2_is_left_to_the_roots_views_edit_toggle(editor: RootLayoutsEditor) -> None:
    """F2 turns the Roots view's edit mode off from inside these tables, so they neither arm it nor edit on it; and
    a map has no factory value to reset to.

    **Test steps:**

    * read each table's edit shortcut, edit triggers and Reset
    * verify no F2, and Reset hidden
    """
    for table in tables(editor):
        assert table.item_actions.edit_action.shortcut().isEmpty()
        assert not view(table).editTriggers() & QTableView.EditTrigger.EditKeyPressed
        assert not table.item_actions.reset_action.isVisible()


def test_a_map_choices_delegate_with_no_choices_edits_keys_in_a_plain_field(qtbot: QtBot) -> None:
    """With nothing to offer, the key column is a plain field too.

    **Test steps:**

    * open a key's editor through a delegate given no choices
    * verify a line edit
    """
    editor = StringMapEditor()
    qtbot.addWidget(editor)
    editor.mapping = {"a": "b"}
    delegate = MapChoicesDelegate(editor)

    field = delegate.createEditor(editor, QStyleOptionViewItem(), QPersistentModelIndex(editor.model.index(0, 0)))
    qtbot.addWidget(field)

    assert isinstance(field, QLineEdit)


def test_the_layouts_table_repeats_types_and_orders_its_rows_the_fallbacks_do_not(editor: RootLayoutsEditor) -> None:
    """The layouts table has the move buttons and takes a type twice; the fallbacks table has neither (#638).

    **Test steps:**

    * show the editor, set two templates for a type and a ``*``
    * move the second row to the top through the table's own ordering
    * verify the ordering column shown only on the layouts, the layouts read in the new order, and the type's
      templates together
    """
    editor.show()
    layouts, fallbacks = tables(editor)
    editor.set_values({"tutorial": ("{title}", "{authors}/{title}"), "*": ("*",)}, {})

    assert layouts.ordering_actions.isVisible()
    assert not fallbacks.ordering_actions.isVisible()
    assert editor.layouts == {"tutorial": ("{title}", "{authors}/{title}"), "*": ("*",)}

    string_map(layouts).move_to_top(1)

    assert editor.layouts == {"tutorial": ("{authors}/{title}", "{title}"), "*": ("*",)}


def test_an_exact_repeat_in_the_layouts_is_read_back_once(editor: RootLayoutsEditor) -> None:
    """A row alike in type and template to an earlier row is ignored (#638).

    **Test steps:**

    * set the layouts, then duplicate the first row through the model
    * verify the layouts read back as before
    """
    layouts, _ = tables(editor)
    before = editor.layouts

    string_map(layouts).duplicate(0)

    assert string_map(layouts).count == 2
    assert editor.layouts == before


def test_a_star_or_an_unnamed_last_level_is_flagged_with_its_reason(editor: RootLayoutsEditor) -> None:
    """A template breaking the ``*`` or the last-level rule is colored, its tooltip the reason, and kept (#746).

    **Test steps:**

    * set a ``*`` that is not last, a last level naming no record, and ``{publisher}/*``
    * verify the first two flagged with their reasons, the third not, all read back as typed
    """
    layouts, _ = tables(editor)
    typed = {"tutorial": ("*/{title}", "{publisher}/{authors}", "{publisher}/*")}
    editor.set_values(typed, {})

    def reason(row: int) -> object:
        return layouts.model.index(row, VALUE_COLUMN).data(Qt.ItemDataRole.ToolTipRole)

    assert [reason(row) for row in range(3)] == [KEEP_NOT_LAST_PROBLEM, UNNAMED_LEVEL_PROBLEM, None]
    assert editor.layouts == typed


def test_a_template_leading_into_another_types_bucketed_folder_is_flagged_naming_it(editor: RootLayoutsEditor) -> None:
    """A template that could lead into a folder another row's template buckets is colored, its tooltip naming that
    template, and kept; the bucketing one is not flagged (#747).

    **Test steps:**

    * set ``{publisher}/{title}`` for any type and ``{buckets}/{site_id}`` for tutorials
    * verify the first flagged in color with the reason naming the second, the second not, both read back as typed
    """
    layouts, _ = tables(editor)
    typed = {"*": ("{publisher}/{title}",), "tutorial": ("{buckets}/{site_id}",)}
    editor.set_values(typed, {})
    plain, bucketing = (layouts.model.index(row, VALUE_COLUMN) for row in range(2))

    assert plain.data(Qt.ItemDataRole.ForegroundRole) is not None
    assert plain.data(Qt.ItemDataRole.ToolTipRole) == OVERLAP_PROBLEM.format(other="{buckets}/{site_id}")
    assert bucketing.data(Qt.ItemDataRole.ToolTipRole) is None
    assert editor.layouts == typed


def test_new_location_replacements_flag_the_rows_again_without_an_edit(qtbot: QtBot, editor: RootLayoutsEditor) -> None:
    """A fixed folder name is compared as the Location Replacements render it, so a rule that makes two names one
    flags the row when it is set, and no edit is announced (#747).

    **Test steps:**

    * with no replacement rules, set ``A - B/{title}`` above ``A: B/{buckets}/{title}``, which are apart as written
    * add a rule turning the colon into a dash
    * verify the rows repainted, the first now flagged naming the second, and nothing announced
    """
    layouts, _ = tables(editor)
    shared_location_replacements_settings().rules = ()
    editor.set_values({"*": ("A - B/{title}", "A: B/{buckets}/{title}")}, {})
    plain = layouts.model.index(0, VALUE_COLUMN)
    assert plain.data(Qt.ItemDataRole.ToolTipRole) is None

    with qtbot.assertNotEmitted(editor.edited), qtbot.waitSignal(layouts.model.dataChanged):
        shared_location_replacements_settings().rules = (ReplacementRule(": ", " - "),)

    assert plain.data(Qt.ItemDataRole.ToolTipRole) == OVERLAP_PROBLEM.format(other="A: B/{buckets}/{title}")


def test_an_edit_of_one_row_flags_the_rows_above_it_again(qtbot: QtBot, editor: RootLayoutsEditor) -> None:
    """A row's problem reads the other rows, so an edit below a flagged row repaints it too, and is announced once
    (#747).

    **Test steps:**

    * set ``BAR/{title}`` above ``{buckets}/{site_id}``, then retype the second as ``FOO/{buckets}/{site_id}`` and back
      again
    * verify the first row repainted each time, its flag cleared then back, and one announcement per edit
    """
    layouts, _ = tables(editor)
    editor.set_values({"*": ("BAR/{title}", "{buckets}/{site_id}")}, {})
    plain = layouts.model.index(0, VALUE_COLUMN)
    announced: list[None] = []
    editor.edited.connect(lambda: announced.append(None))

    def from_the_top(top_left: QModelIndex, *_rest: object) -> bool:
        return top_left.row() == 0

    with qtbot.waitSignal(layouts.model.dataChanged, check_params_cb=from_the_top):
        layouts.model.setData(layouts.model.index(1, VALUE_COLUMN), "FOO/{buckets}/{site_id}")
    assert plain.data(Qt.ItemDataRole.ToolTipRole) is None

    with qtbot.waitSignal(layouts.model.dataChanged, check_params_cb=from_the_top):
        layouts.model.setData(layouts.model.index(1, VALUE_COLUMN), "{buckets}/{site_id}")
    assert plain.data(Qt.ItemDataRole.ToolTipRole) == OVERLAP_PROBLEM.format(other="{buckets}/{site_id}")
    assert len(announced) == 2
