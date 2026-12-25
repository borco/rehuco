"""Tests for the browsers' Bookmark column: a mark on each record the open catalog's bookmarks hold (#785)."""

from typing import Final
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QStandardItemModel
from PySide6.QtWidgets import QTableView
from pytestqt.qtbot import QtBot
from rehuco_agent.rehuco import TableBrowser
from rehuco_agent.rehuco.catalog_delegates import BOOKMARK_ICON_SIZE
from rehuco_agent.rehuco.catalog_table_model import CatalogColumn, CatalogTableModel
from rehuco_agent.rehuco.saved_columns import saved_column_count
from rehuco_agent.resource_events import ResourceEvents
from rehuco_agent.settings.catalog_state_store import TABLE_BROWSER_KIND, BrowserState
from rehuco_core import CatalogRecord, RecordKind

from .test_catalog_docks import (  # noqa: F401  # pylint: disable=unused-import
    CatalogDocks,
    fixture_cache,
    fixture_cached_rows,
    fixture_catalog,
    fixture_folders,
    fixture_followed,
    fixture_machine,
    fixture_no_open_scan,
    fixture_on_disk,
    fixture_queue,
    fixture_served,
    wait_for_rows,
)
from .test_catalog_table_model import ROOT_ID, column_of, model_of, rehu, row

PATHS: Final = ["tutorials/a/info.rehu", "tutorials/b/info.rehu", "tutorials/c/info.rehu", "tutorials/d.tc"]
"""The rows of :func:`lettered_model`, as the Path column shows them in the cache's order."""


def lettered_model() -> CatalogTableModel:
    """A model of the records ``a``, ``b`` and ``c``, and of a legacy ``.tc``, which has no id.

    :returns: the model.
    """
    return model_of(
        *(row(rehu(f"{uid}/info.rehu", uuid=uid)) for uid in ("a", "b", "c")),
        row(CatalogRecord("d.tc", RecordKind.TC)),
    )


# region The model


def test_a_bookmarked_record_is_marked_and_no_other_is() -> None:
    """**Test steps:**

    * verify no row is marked at first
    * bookmark the second record and one no row has
    * verify the second row alone is marked, a legacy ``.tc`` not among them, and the header reads ``Bookmark``
    """
    model = lettered_model()
    assert column_of(model, CatalogColumn.BOOKMARK) == [None] * 4

    model.set_bookmarked(frozenset({"b", "z"}))

    assert column_of(model, CatalogColumn.BOOKMARK) == [None, True, None, None]
    assert model.headerData(CatalogColumn.BOOKMARK, Qt.Orientation.Horizontal) == "Bookmark"


def test_the_column_repaints_when_the_bookmarks_change_and_not_when_they_do_not(qtbot: QtBot) -> None:
    """A bookmark renamed or moved in its tree announces a change too, and marks nothing new.

    **Test steps:**

    * bookmark a record, and verify one ``dataChanged`` over the Bookmark column alone
    * hand over the same records, and verify there is none
    * do both on a model with no rows, and verify there is none, and that a row it gets later is marked
    """
    model = lettered_model()

    with qtbot.waitSignal(model.dataChanged) as changed:
        model.set_bookmarked(frozenset({"b"}))

    assert changed.args is not None
    top_left, bottom_right, _roles = changed.args
    assert (top_left.row(), top_left.column()) == (0, CatalogColumn.BOOKMARK)
    assert (bottom_right.row(), bottom_right.column()) == (3, CatalogColumn.BOOKMARK)
    with qtbot.assertNotEmitted(model.dataChanged):
        model.set_bookmarked(frozenset({"b"}))

    empty = CatalogTableModel()
    with qtbot.assertNotEmitted(empty.dataChanged):
        empty.set_bookmarked(frozenset({"b"}))
    empty.set_rows([row(rehu("b/info.rehu", uuid="b"))], [ROOT_ID])
    assert column_of(empty, CatalogColumn.BOOKMARK) == [True]


def test_sorting_puts_the_bookmarked_records_together_and_follows_the_bookmarks() -> None:
    """The rest sort first when ascending, as rows with no value do in every column.

    **Test steps:**

    * bookmark the first and third records and sort by the column, ascending and then descending
    * verify the two are last, then first, each group in the cache's order
    * bookmark the second alone, and verify it is first at once
    """
    first, second, third, legacy = PATHS
    model = lettered_model()
    model.set_bookmarked(frozenset({"a", "c"}))

    model.sort(CatalogColumn.BOOKMARK)
    assert column_of(model, CatalogColumn.PATH) == [second, legacy, first, third]

    model.sort(CatalogColumn.BOOKMARK, Qt.SortOrder.DescendingOrder)
    assert column_of(model, CatalogColumn.PATH) == [first, third, second, legacy]

    model.set_bookmarked(frozenset({"b"}))
    assert column_of(model, CatalogColumn.PATH) == [second, first, third, legacy]


# endregion

# region The browser


def cell_image(browser: TableBrowser, row_: int) -> QImage:
    """How a row's Bookmark cell is drawn.

    :param browser: the browser, shown, with the column shown.
    :param row_: the row.
    :returns: the cell's picture.
    """
    view = browser.view
    rect = view.visualRect(browser.model.index(row_, CatalogColumn.BOOKMARK))
    return view.viewport().grab(rect).toImage()


def lightness_of(image: QImage) -> set[int]:
    """How light each pixel of a picture is.

    :param image: the picture.
    :returns: the values, 0 for black to 255 for white.
    """
    return {image.pixelColor(x, y).lightness() for x in range(image.width()) for y in range(image.height())}


def test_the_mark_is_drawn_in_a_bookmarked_records_cell_alone(qtbot: QtBot) -> None:
    """**Test steps:**

    * show a browser of two records with the column alone, wide enough to be seen, and bookmark the first
    * verify the first cell holds a drawing on the text color's side of its background, and the second one
      flat color
    * select both rows, and verify the same of the highlighted text's color over the band
    * verify the column asks for the mark's width, not for a word's
    """
    browser = TableBrowser()
    qtbot.addWidget(browser)
    browser.set_rows([row(rehu(f"{uid}/info.rehu", uuid=uid)) for uid in ("a", "b")], [ROOT_ID])
    header = browser.view.horizontalHeader()
    for column in CatalogColumn:
        header.setSectionHidden(column, column is not CatalogColumn.BOOKMARK)
    browser.show()
    qtbot.waitExposed(browser)

    browser.model.set_bookmarked(frozenset({"a"}))

    palette = browser.view.palette()
    # an antialiased glyph this small reaches its color in no pixel for sure: only its side of the background
    text = palette.text().color().lightness()
    [base] = lightness_of(cell_image(browser, 1))
    assert any((value - base) * (text - base) > 0 for value in lightness_of(cell_image(browser, 0)))

    browser.view.selectAll()
    marked = palette.highlightedText().color().lightness()
    [band] = lightness_of(cell_image(browser, 1))
    assert band != base
    assert any((value - band) * (marked - band) > 0 for value in lightness_of(cell_image(browser, 0)))

    hint = browser.view.sizeHintForColumn(CatalogColumn.BOOKMARK)
    assert BOOKMARK_ICON_SIZE < hint < 2 * BOOKMARK_ICON_SIZE


def test_the_column_is_hidden_until_chosen_and_then_stays_shown(qtbot: QtBot) -> None:
    """**Test steps:**

    * build a new browser, and verify its header hides the column
    * choose it in the header's menu, and verify a browser built from that one's state shows it
    """
    browser = TableBrowser()
    qtbot.addWidget(browser)
    assert browser.view.isColumnHidden(CatalogColumn.BOOKMARK)

    entry = next(action for action in browser.sections_menu.build_menu().actions() if action.text() == "Bookmark")
    entry.trigger()

    state = browser.state()
    again = TableBrowser(BrowserState(state.browser_id, TABLE_BROWSER_KIND, "Again", "", state.columns))
    qtbot.addWidget(again)
    assert not again.view.isColumnHidden(CatalogColumn.BOOKMARK)


def test_a_browser_saved_before_the_column_existed_hides_it_and_keeps_its_own(qtbot: QtBot) -> None:
    """The columns' numbers are saved header state, and the Bookmark is the last of them.

    **Test steps:**

    * save a header of every column before the Bookmark, all shown but the title, with the path widened
    * build a browser from it
    * verify the Bookmark is hidden, the title alone besides, and the path as wide as saved
    """
    old = QTableView()
    qtbot.addWidget(old)
    old.setModel(QStandardItemModel(0, CatalogColumn.BOOKMARK, old))
    old.horizontalHeader().setSectionHidden(CatalogColumn.TITLE, True)
    old.horizontalHeader().resizeSection(CatalogColumn.PATH, 321)
    saved = bytes(old.horizontalHeader().saveState().data())

    browser = TableBrowser(BrowserState(uuid4(), TABLE_BROWSER_KIND, "Old", "", saved))
    qtbot.addWidget(browser)

    header = browser.view.horizontalHeader()
    assert saved_column_count(saved) == CatalogColumn.BOOKMARK
    assert {column for column in CatalogColumn if header.isSectionHidden(column)} == {
        CatalogColumn.TITLE,
        CatalogColumn.BOOKMARK,
    }
    assert header.sectionSize(CatalogColumn.PATH) == 321


def test_every_browser_is_told_the_bookmarks_one_opened_later_included(
    qtbot: QtBot, followed: tuple[CatalogDocks, ResourceEvents]
) -> None:
    """**Test steps:**

    * with a browser open, say which record is bookmarked, and open another browser
    * give each a row of that record, and verify both mark it
    * say that none is bookmarked, and verify neither does
    """
    dock, _events = followed
    record = "3f1c9a52-6f0e-4a64-9f0b-2d6f3f1f7a10"
    rows = [row(rehu("a/info.rehu", uuid=record))]

    dock.browsers.set_bookmarked(frozenset({record}))
    dock.browsers.new_browser_action.trigger()
    wait_for_rows(qtbot, dock)

    models = [browser.model for browser in dock.browsers.browsers]
    assert len(models) == 2
    for model in models:
        model.set_rows(rows, [ROOT_ID])
        assert column_of(model, CatalogColumn.BOOKMARK) == [True]

    dock.browsers.set_bookmarked(frozenset())
    assert [column_of(model, CatalogColumn.BOOKMARK) for model in models] == [[None], [None]]


# endregion
