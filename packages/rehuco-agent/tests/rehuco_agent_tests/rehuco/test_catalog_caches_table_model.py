"""Tests for the table of catalog caches (#731): what it shows, the two boxes and when each is there, and what is ticked
for removal."""

from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any, Final
from uuid import uuid4

import humanize
from PySide6.QtCore import QModelIndex, Qt
from pytest import mark
from pytestqt.qtbot import QtBot
from rehuco_agent.rehuco.catalog_caches import CacheStatus, CatalogCacheEntry
from rehuco_agent.rehuco.catalog_caches_table_model import (
    CHECKABLE_COLUMNS,
    LAST_USED_FORMAT,
    READ_ONLY_COLUMNS,
    STATUS_HINTS,
    VIEW_STATE_HINT,
    CacheColumn,
    CatalogCachesTableModel,
)

STAMP: Final = 1_700_000_000.0
REMOVE: Final = CHECKABLE_COLUMNS.index(CacheColumn.REMOVE)
VIEW_STATE: Final = CHECKABLE_COLUMNS.index(CacheColumn.VIEW_STATE)
CATALOG: Final = CHECKABLE_COLUMNS.index(CacheColumn.CATALOG)
SIZE: Final = CHECKABLE_COLUMNS.index(CacheColumn.SIZE)
LAST_USED: Final = CHECKABLE_COLUMNS.index(CacheColumn.LAST_USED)
OPENED_FROM: Final = CHECKABLE_COLUMNS.index(CacheColumn.OPENED_FROM)
STATUS: Final = CHECKABLE_COLUMNS.index(CacheColumn.STATUS)
CHECKED: Final = Qt.CheckState.Checked
UNCHECKED: Final = Qt.CheckState.Unchecked


def make_entry(
    status: CacheStatus = CacheStatus.IN_USE, *, path: Path | None = Path("/catalogs/library.rehuco"), **fields: Any
) -> CatalogCacheEntry:
    """A cache as a read found it.

    :param status: what became of its ``.rehuco``.
    :param path: the ``.rehuco`` it was last opened from.
    :param fields: any other field of the entry to give it: ``rehuco_id``, ``size``, ``reason``, ``has_view_state``.
    :returns: the entry.
    """
    entry = CatalogCacheEntry(uuid4(), 2_000_000, STAMP, path, status, "", False, 0)
    return replace(entry, **fields)


def make_model(*entries: CatalogCacheEntry, checkable: bool = True) -> CatalogCachesTableModel:
    """A model holding some caches.

    :param entries: the caches.
    :param checkable: whether it has the two boxes.
    :returns: the model.
    """
    model = CatalogCachesTableModel(checkable=checkable)
    model.set_entries(entries)
    return model


def cell(model: CatalogCachesTableModel, row: int, column: int, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
    """What a cell answers for a role.

    :param model: the model.
    :param row: the row.
    :param column: the column, as the dialog's table numbers them.
    :param role: the role.
    :returns: the answer.
    """
    return model.index(row, column).data(role)


def tick(model: CatalogCachesTableModel, row: int, column: int, state: Qt.CheckState = CHECKED) -> bool:
    """Click a box.

    :param model: the model.
    :param row: the row.
    :param column: the column.
    :param state: what the click sets.
    :returns: whether the model took it.
    """
    return model.setData(model.index(row, column), state, Qt.ItemDataRole.CheckStateRole)


def can_be_clicked(model: CatalogCachesTableModel, row: int, column: int) -> bool:
    """Whether a cell's box can be clicked: it is enabled and checkable.

    :param model: the model.
    :param row: the row.
    :param column: the column.
    :returns: ``True`` when it can.
    """
    flags = model.flags(model.index(row, column))
    return bool(flags & Qt.ItemFlag.ItemIsEnabled) and bool(flags & Qt.ItemFlag.ItemIsUserCheckable)


# region What the table shows


def test_the_dialogs_table_leads_with_its_two_boxes_and_the_pages_has_none() -> None:
    """**Test steps:**

    * build a table with the boxes and one without
    * verify the first's headers are the two boxes then the five of the page, and the second's are the five
    * verify no cell of the second answers a check state, and no cell of it can be clicked
    """
    with_boxes = make_model(make_entry(has_view_state=True))
    without = make_model(make_entry(has_view_state=True), checkable=False)

    headers = [
        [model.headerData(section, Qt.Orientation.Horizontal) for section in range(model.columnCount())]
        for model in (with_boxes, without)
    ]
    assert headers[0] == ["Remove", "View state", "Catalog", "Size", "Last used", "Opened from", "Status"]
    assert headers[1] == [column.value for column in READ_ONLY_COLUMNS]
    assert all(cell(without, 0, column, Qt.ItemDataRole.CheckStateRole) is None for column in range(5))
    assert not any(can_be_clicked(without, 0, column) for column in range(5))


def test_a_cache_is_shown_by_its_catalogs_name_its_size_its_last_use_and_its_path() -> None:
    """**Test steps:**

    * build a table of a cache with a remembered path and one with none
    * verify the first shows the file's stem, size, the time formatted, the path and its status
    * verify the second shows its id for a name and an empty path
    """
    known, unknown = make_entry(path=Path("/catalogs/library.rehuco")), make_entry(CacheStatus.NOT_RECORDED, path=None)
    model = make_model(known, unknown)

    assert cell(model, 0, CATALOG) == "library"
    assert cell(model, 0, SIZE) == humanize.naturalsize(2_000_000)
    assert cell(model, 0, LAST_USED) == datetime.fromtimestamp(STAMP).strftime(LAST_USED_FORMAT)
    assert cell(model, 0, OPENED_FROM) == str(Path("/catalogs/library.rehuco"))
    assert cell(model, 0, STATUS) == "In use"
    assert cell(model, 1, CATALOG) == str(unknown.rehuco_id)
    assert cell(model, 1, OPENED_FROM) == ""
    assert cell(model, 1, STATUS) == "Orphan: not recorded"


def test_a_size_is_aligned_right_and_the_other_cells_are_not_aligned_by_the_model() -> None:
    """**Test steps:**

    * read the alignment of a size cell and a catalog cell
    * verify the size is right-aligned, vertically centered, and the catalog has none set
    """
    model = make_model(make_entry())

    assert cell(model, 0, SIZE, Qt.ItemDataRole.TextAlignmentRole) == int(
        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
    )
    assert cell(model, 0, CATALOG, Qt.ItemDataRole.TextAlignmentRole) is None


def test_the_cache_of_an_unreadable_catalog_says_why_in_its_status() -> None:
    """**Test steps:**

    * build a table of a cache that cannot be checked, for a reason
    * verify its status and its tooltip carry the reason
    """
    model = make_model(make_entry(CacheStatus.CANNOT_CHECK, reason="NAS does not answer"))

    assert cell(model, 0, STATUS) == "Can't check: NAS does not answer"
    assert cell(model, 0, STATUS, Qt.ItemDataRole.ToolTipRole) == (
        "Nothing is known of the catalog file: NAS does not answer."
    )


@mark.parametrize("status", [status for status in CacheStatus if status is not CacheStatus.CANNOT_CHECK])
def test_every_other_status_has_its_tooltip(status: CacheStatus) -> None:
    """**Test steps:**

    * build a table of a cache of the status
    * verify its status cell's tooltip is the status's hint
    """
    model = make_model(make_entry(status))

    assert cell(model, 0, STATUS, Qt.ItemDataRole.ToolTipRole) == STATUS_HINTS[status]


def test_the_other_cells_have_the_tooltips_that_help() -> None:
    """**Test steps:**

    * build a table of a cache with a view state and a path, and one with neither
    * verify the catalog cell names the full id, the path cell the full path and the view state box what it removes
    * verify the second has no tooltip for a path or a view state, nor for a size
    """
    full, bare = make_entry(has_view_state=True), make_entry(CacheStatus.NOT_RECORDED, path=None)
    model = make_model(full, bare)

    assert cell(model, 0, CATALOG, Qt.ItemDataRole.ToolTipRole) == str(full.rehuco_id)
    assert cell(model, 0, OPENED_FROM, Qt.ItemDataRole.ToolTipRole) == str(Path("/catalogs/library.rehuco"))
    assert cell(model, 0, VIEW_STATE, Qt.ItemDataRole.ToolTipRole) == VIEW_STATE_HINT
    assert cell(model, 1, OPENED_FROM, Qt.ItemDataRole.ToolTipRole) is None
    assert cell(model, 1, VIEW_STATE, Qt.ItemDataRole.ToolTipRole) is None
    assert cell(model, 0, SIZE, Qt.ItemDataRole.ToolTipRole) is None


def test_the_model_answers_nothing_for_a_cell_it_does_not_have_or_a_role_it_does_not_use() -> None:
    """**Test steps:**

    * ask for an invalid index, a role no cell uses, a header of the wrong orientation and a header role
    * verify each answers nothing, and the invalid index has no flags
    """
    model = make_model(make_entry())

    assert model.data(QModelIndex()) is None
    assert cell(model, 0, CATALOG, Qt.ItemDataRole.DecorationRole) is None
    assert model.headerData(0, Qt.Orientation.Vertical) is None
    assert model.headerData(0, Qt.Orientation.Horizontal, Qt.ItemDataRole.ToolTipRole) is None
    assert model.flags(QModelIndex()) == Qt.ItemFlag.NoItemFlags
    assert model.rowCount(model.index(0, 0)) == 0 and model.columnCount(model.index(0, 0)) == 0


# endregion

# region The two boxes


def test_a_cache_has_a_remove_box_that_starts_unticked() -> None:
    """**Test steps:**

    * build a table of an orphan and a cache in use
    * verify each has a remove box, clickable and unticked, and nothing is ticked for removal
    """
    model = make_model(make_entry(CacheStatus.FILE_GONE), make_entry())

    for row in range(2):
        assert cell(model, row, REMOVE, Qt.ItemDataRole.CheckStateRole) == UNCHECKED
        assert can_be_clicked(model, row, REMOVE)
    assert not model.checked()


def test_the_view_state_box_waits_for_the_remove_box_and_is_ticked_for_an_orphan_only() -> None:
    """**Test steps:**

    * build a table of an orphan and a cache in use, each with a view state
    * verify the orphan's view state box shows ticked and the other's unticked, both greyed
    * verify clicking a greyed view state box changes nothing
    * tick the orphan's remove box and verify its view state box is clickable now
    """
    orphan, in_use = make_entry(CacheStatus.FILE_GONE, has_view_state=True), make_entry(has_view_state=True)
    model = make_model(orphan, in_use)

    assert cell(model, 0, VIEW_STATE, Qt.ItemDataRole.CheckStateRole) == CHECKED
    assert cell(model, 1, VIEW_STATE, Qt.ItemDataRole.CheckStateRole) == UNCHECKED
    assert not can_be_clicked(model, 0, VIEW_STATE) and not can_be_clicked(model, 1, VIEW_STATE)
    assert tick(model, 1, VIEW_STATE) is False
    assert cell(model, 1, VIEW_STATE, Qt.ItemDataRole.CheckStateRole) == UNCHECKED

    assert tick(model, 0, REMOVE) is True
    assert can_be_clicked(model, 0, VIEW_STATE)


def test_a_catalog_with_no_view_state_has_no_view_state_box() -> None:
    """**Test steps:**

    * build a table of an orphan with no view-state file, and tick its remove box
    * verify its view state cell shows no box and cannot be clicked, and a click on it is refused
    * verify what is ticked for removal keeps the view state
    """
    entry = make_entry(CacheStatus.NOT_RECORDED, has_view_state=False)
    model = make_model(entry)
    tick(model, 0, REMOVE)

    assert cell(model, 0, VIEW_STATE, Qt.ItemDataRole.CheckStateRole) is None
    assert not can_be_clicked(model, 0, VIEW_STATE)
    assert tick(model, 0, VIEW_STATE) is False
    assert model.checked() == ((entry, False),)


def test_ticking_the_boxes_changes_what_is_ticked_for_removal_and_repaints_both(qtbot: QtBot) -> None:
    """**Test steps:**

    * build a table of an orphan with a view state, and tick its remove box, watching what changed
    * verify the change covers both boxes of the row, and the cache is ticked with its view state
    * untick the view state, then the remove box, and verify what is ticked after each
    """
    entry = make_entry(CacheStatus.FILE_GONE, has_view_state=True)
    model = make_model(entry)

    with qtbot.waitSignal(model.dataChanged) as changed:
        tick(model, 0, REMOVE)

    arguments: list[Any] = changed.args or []
    assert [index.column() for index in arguments[:2]] == [REMOVE, VIEW_STATE]
    assert model.checked() == ((entry, True),)
    tick(model, 0, VIEW_STATE, UNCHECKED)
    assert model.checked() == ((entry, False),)
    tick(model, 0, REMOVE, UNCHECKED)
    assert not model.checked()


def test_a_click_on_what_is_no_box_or_with_another_role_is_refused() -> None:
    """**Test steps:**

    * set a check state on a text cell, set an edit role on a box, and set a check state on an invalid index
    * verify all three are refused
    """
    model = make_model(make_entry())

    assert tick(model, 0, CATALOG) is False
    assert model.setData(model.index(0, REMOVE), "x", Qt.ItemDataRole.EditRole) is False
    assert model.setData(QModelIndex(), CHECKED, Qt.ItemDataRole.CheckStateRole) is False
    assert not model.checked()


# endregion

# region The open catalog


def test_the_open_catalogs_row_has_no_boxes_and_reads_open() -> None:
    """**Test steps:**

    * build a table of a cache with a view state, and say it is the open catalog's
    * verify its status reads *Open* with its tooltip, neither box is shown or clickable, and a click is refused
    """
    entry = make_entry(has_view_state=True)
    model = make_model(entry)

    model.set_open_catalog(entry.rehuco_id)

    assert cell(model, 0, STATUS) == "Open"
    assert cell(model, 0, STATUS, Qt.ItemDataRole.ToolTipRole) == STATUS_HINTS[CacheStatus.OPEN]
    for column in (REMOVE, VIEW_STATE):
        assert cell(model, 0, column, Qt.ItemDataRole.CheckStateRole) is None
        assert not can_be_clicked(model, 0, column)
        assert tick(model, 0, column) is False
    assert not model.checked()


def test_a_cache_ticked_when_its_catalog_is_opened_is_unticked(qtbot: QtBot) -> None:
    """**Test steps:**

    * tick a cache, then say its catalog is the open one
    * verify the table announced a change and the cache is no longer ticked for removal
    """
    entry = make_entry(has_view_state=True)
    model = make_model(entry)
    tick(model, 0, REMOVE)

    with qtbot.waitSignal(model.dataChanged):
        model.set_open_catalog(entry.rehuco_id)

    assert not model.checked()


def test_saying_which_catalog_is_open_in_an_empty_table_announces_nothing(qtbot: QtBot) -> None:
    """**Test steps:**

    * say which catalog is open in a table with no rows
    * verify no change was announced
    """
    model = make_model()

    with qtbot.assertNotEmitted(model.dataChanged):
        model.set_open_catalog(uuid4())


def test_the_open_catalog_is_not_counted_among_the_orphans_or_the_ones_that_cannot_be_checked() -> None:
    """**Test steps:**

    * build a table of an orphan and one that cannot be checked, and say the second is open
    * verify the summary counts the orphan only, and not the open one among those that cannot be checked
    """
    orphan, unchecked = make_entry(CacheStatus.FILE_GONE), make_entry(CacheStatus.CANNOT_CHECK, reason="away")
    model = make_model(orphan, unchecked)

    model.set_open_catalog(unchecked.rehuco_id)

    assert (
        model.summary() == f"2 caches, {humanize.naturalsize(4_000_000)} · 1 orphan, {humanize.naturalsize(2_000_000)}"
    )


# endregion

# region Select Orphans, and the summary


def test_select_orphans_ticks_the_orphans_only(qtbot: QtBot) -> None:
    """**Test steps:**

    * build a table of the three orphans, a cache in use, one that cannot be checked and the open one, which is an
      orphan by its file but open
    * select the orphans
    * verify exactly the three orphans besides the open one are ticked, each with its view state when it has one
    * verify selecting again changes nothing and announces nothing
    """
    gone = make_entry(CacheStatus.FILE_GONE, has_view_state=True)
    other = make_entry(CacheStatus.ANOTHER_ID)
    unknown = make_entry(CacheStatus.NOT_RECORDED, path=None)
    in_use = make_entry(has_view_state=True)
    unchecked = make_entry(CacheStatus.CANNOT_CHECK, reason="away", has_view_state=True)
    opened = make_entry(CacheStatus.FILE_GONE)
    model = make_model(gone, other, unknown, in_use, unchecked, opened)
    model.set_open_catalog(opened.rehuco_id)

    model.check_orphans()

    assert model.checked() == ((gone, True), (other, False), (unknown, False))
    with qtbot.assertNotEmitted(model.dataChanged):
        model.check_orphans()
    assert len(model.checked()) == 3


def test_the_summary_counts_what_there_is() -> None:
    """**Test steps:**

    * summarize an empty table, one cache, and a table with several orphans and caches that cannot be checked
    * verify each line, with the singular for one
    """
    one_mb = humanize.naturalsize(1_000_000)
    orphans = [make_entry(CacheStatus.FILE_GONE, size=1_000_000) for _ in range(2)]
    unchecked = [make_entry(CacheStatus.CANNOT_CHECK, reason="away", size=1_000_000) for _ in range(2)]

    assert make_model().summary() == "No catalog caches."
    assert make_model(make_entry(size=1_000_000)).summary() == f"1 cache, {one_mb}"
    assert make_model(*orphans, *unchecked, make_entry(size=1_000_000)).summary() == (
        f"5 caches, {humanize.naturalsize(5_000_000)} · 2 orphans, {humanize.naturalsize(2_000_000)} · "
        "2 can't be checked"
    )


# endregion

# region Reading again


def test_what_was_ticked_stays_ticked_over_a_new_read_for_the_caches_still_there() -> None:
    """**Test steps:**

    * tick two caches, one with its view state unticked, and read again without the second and with a new one
    * verify the first stays ticked, with its view state as it was left, the gone one is gone, the new one is unticked
    * verify a cache whose view state file is gone since reads with no view state to remove
    """
    kept = make_entry(CacheStatus.FILE_GONE, has_view_state=True)
    dropped = make_entry(CacheStatus.FILE_GONE)
    model = make_model(kept, dropped)
    tick(model, 0, REMOVE)
    tick(model, 0, VIEW_STATE, UNCHECKED)
    tick(model, 1, REMOVE)
    new = make_entry(CacheStatus.NOT_RECORDED, path=None)

    model.set_entries((kept, new))

    assert model.checked() == ((kept, False),)
    assert [row.entry for row in model.rows()] == [kept, new]

    lost = CatalogCacheEntry(kept.rehuco_id, kept.size, kept.last_used, kept.rehuco_path, kept.status, "", False, 0)
    model.set_entries((lost,))

    assert model.checked() == ((lost, False),)


def test_a_cache_ticked_before_its_catalog_was_opened_stays_unticked_over_a_new_read() -> None:
    """**Test steps:**

    * tick a cache, say its catalog is the open one, and read again
    * verify it is not ticked
    """
    entry = make_entry(CacheStatus.FILE_GONE)
    model = make_model(entry)
    tick(model, 0, REMOVE)
    model.set_open_catalog(entry.rehuco_id)

    model.set_entries((entry,))

    assert not model.checked()


# endregion


def test_the_view_state_of_a_cache_with_no_catalog_remembered_is_kept_unless_ticked() -> None:
    """A catalog last opened before its path was remembered has a view state and no path: it may well be there, so
    its browsers do not go by default, where those of a catalog known gone do.

    **Test steps:**

    * build a table of a cache not recorded, one whose file is gone and one holding another id, each with a view state
    * select the orphans
    * verify all three are ticked, the first keeping its view state and the other two taking theirs
    """
    unknown = make_entry(CacheStatus.NOT_RECORDED, path=None, has_view_state=True)
    gone = make_entry(CacheStatus.FILE_GONE, has_view_state=True)
    other = make_entry(CacheStatus.ANOTHER_ID, has_view_state=True)
    model = make_model(unknown, gone, other)

    model.check_orphans()

    assert model.checked() == ((unknown, False), (gone, True), (other, True))


def test_a_cache_whose_status_changed_over_a_read_starts_over_unticked() -> None:
    """A cache ticked as an orphan, whose catalog is back by the next read, must not stay ticked with its view state:
    Remove Checked would take a live catalog's cache and browsers. And one first read as unreadable gets an orphan's
    defaults once it is known to be one.

    **Test steps:**

    * tick an orphan whose file is gone, with its view state, and read again finding it in use
    * verify nothing is ticked, and its view state box is back to unticked
    * read a cache that cannot be checked, then again finding its file gone, and select the orphans
    * verify it is ticked with its view state, as an orphan first read so is
    """
    gone = make_entry(CacheStatus.FILE_GONE, has_view_state=True)
    model = make_model(gone)
    tick(model, 0, REMOVE)
    assert model.checked() == ((gone, True),)

    back = replace(gone, status=CacheStatus.IN_USE)
    model.set_entries((back,))

    assert not model.checked()
    assert cell(model, 0, VIEW_STATE, Qt.ItemDataRole.CheckStateRole) == UNCHECKED

    unchecked = make_entry(CacheStatus.CANNOT_CHECK, reason="away", has_view_state=True)
    model.set_entries((unchecked,))
    known = replace(unchecked, status=CacheStatus.FILE_GONE, reason="")
    model.set_entries((known,))
    model.check_orphans()

    assert model.checked() == ((known, True),)
