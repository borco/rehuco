"""Tests for the browsers filtered by what is bookmarked: how they follow the bookmarks, and the Bookmark column's menu
(#786)."""

from collections.abc import Iterator
from typing import Any, Final

from PySide6.QtCore import QPoint
from pytest import MonkeyPatch, fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.rehuco import TableBrowser
from rehuco_agent.rehuco.catalog_table_model import CatalogColumn
from rehuco_core import CatalogRecord, CatalogRow, RecordKind

from .test_catalog_docks import (  # noqa: F401  # pylint: disable=unused-import
    REHUCO_PATH,
    CatalogDocks,
    catalog_row,
    first_browser,
    fixture_cache,
    fixture_cached_rows,
    fixture_catalog,
    fixture_dock,
    fixture_folders,
    fixture_machine,
    fixture_no_open_scan,
    fixture_on_disk,
    fixture_queue,
    fixture_served,
    wait_for_rows,
)
from .test_table_browser import ROOT_ID, menu_at, right_click, row

BOOKMARK_TEXTS: Final = ["Show only bookmarked", "Show only unbookmarked", "Show all"]


# region Following the bookmarks


@fixture(name="lettered")
def fixture_lettered(qtbot: QtBot, dock: CatalogDocks, cached_rows: list[CatalogRow], served: Any) -> CatalogDocks:
    """A catalog open on the records ``a``, ``b`` and ``c``, and a legacy ``.tc``, which has no id.

    :param qtbot: pytest-qt fixture.
    :param dock: the catalog's docks.
    :param cached_rows: what the mock catalog holds.
    :param served: the served ``.rehuco``.
    :returns: the docks, with one browser showing every row.
    """
    del served
    records = [CatalogRecord(f"{uid}/info.rehu", RecordKind.REHU, uuid=uid, title=uid.upper()) for uid in "abc"]
    records.append(CatalogRecord("d.tc", RecordKind.TC, title="D"))
    cached_rows.extend(catalog_row(number, 0, record) for number, record in enumerate(records, 1))
    dock.catalog.open_rehuco(REHUCO_PATH)
    qtbot.waitUntil(lambda: titles(first_browser(dock)) == ["A", "B", "C", "D"])
    return dock


def titles(browser: TableBrowser) -> list[str]:
    """The titles a browser shows.

    :param browser: the browser.
    :returns: them, in row order.
    """
    model = browser.model
    return [model.index(at, CatalogColumn.TITLE).data() for at in range(model.rowCount())]


def selected_titles(browser: TableBrowser) -> list[str]:
    """The titles of the rows selected.

    :param browser: the browser.
    :returns: them.
    """
    return [index.data() for index in browser.view.selectionModel().selectedRows(CatalogColumn.TITLE)]


def test_a_filtered_browser_follows_the_bookmarks_and_keeps_its_selection(qtbot: QtBot, lettered: CatalogDocks) -> None:
    """**Test steps:**

    * with two records bookmarked, filter one browser by ``bookmark:yes`` and another by ``bookmark:no``
    * verify each shows its own half, the legacy record among those not bookmarked
    * select a row that stays in each, bookmark a third record and let one go
    * verify the rows moved from one browser to the other, with no reset and the selection kept
    """
    lettered.browsers.set_bookmarked(frozenset("ab"))
    lettered.browsers.new_browser_action.trigger()
    wait_for_rows(qtbot, lettered)
    marked, others = lettered.browsers.browsers
    marked.set_filter_text("bookmark:yes")
    others.set_filter_text("bookmark:no")
    assert (titles(marked), titles(others)) == (["A", "B"], ["C", "D"])
    marked.view.selectRow(1)
    others.view.selectRow(1)

    with qtbot.assertNotEmitted(marked.model.modelReset), qtbot.assertNotEmitted(others.model.modelReset):
        lettered.browsers.set_bookmarked(frozenset("bc"))

    assert (sorted(titles(marked)), sorted(titles(others))) == (["B", "C"], ["A", "D"])
    assert (selected_titles(marked), selected_titles(others)) == (["B"], ["D"])


def test_a_change_of_the_tree_that_bookmarks_nothing_else_changes_no_row(qtbot: QtBot, lettered: CatalogDocks) -> None:
    """A bookmark renamed or moved in the tree announces the same records again.

    **Test steps:**

    * filter by ``bookmark:yes``, and announce the same records again
    * verify no row was added, removed or reset
    """
    lettered.browsers.set_bookmarked(frozenset("ab"))
    browser = first_browser(lettered)
    browser.set_filter_text("bookmark:yes")
    model = browser.model

    with (
        qtbot.assertNotEmitted(model.modelReset),
        qtbot.assertNotEmitted(model.rowsInserted),
        qtbot.assertNotEmitted(model.rowsRemoved),
    ):
        lettered.browsers.set_bookmarked(frozenset("ab"))

    assert titles(browser) == ["A", "B"]


def test_a_browser_opened_later_is_filtered_by_the_same_bookmarks(qtbot: QtBot, lettered: CatalogDocks) -> None:
    """**Test steps:**

    * bookmark a record, then open another browser and filter it by ``bookmark:yes``
    * verify it shows that record alone, beside a word that matches it, and nothing beside one that does not
    """
    lettered.browsers.set_bookmarked(frozenset("b"))
    lettered.browsers.new_browser_action.trigger()
    wait_for_rows(qtbot, lettered)
    [_first, later] = lettered.browsers.browsers

    later.set_filter_text("bookmark:yes")
    assert titles(later) == ["B"]
    later.set_filter_text("in:title b bookmark:yes")
    assert titles(later) == ["B"]
    later.set_filter_text("in:title c bookmark:yes")
    assert not titles(later)


def test_a_change_of_too_many_bookmarks_reads_every_row(
    qtbot: QtBot, lettered: CatalogDocks, mocker: MockerFixture
) -> None:
    """**Test steps:**

    * with an update in place worth one row at most, filter by ``bookmark:yes`` and bookmark three records
    * verify the rows are read anew, and right
    """
    mocker.patch("rehuco_agent.rehuco.browsers_dock.IN_PLACE_LIMIT", 1)
    browser = first_browser(lettered)
    browser.set_filter_text("bookmark:yes")
    assert not titles(browser)

    with qtbot.waitSignal(browser.model.modelReset):
        lettered.browsers.set_bookmarked(frozenset("abc"))

    assert titles(browser) == ["A", "B", "C"]


# endregion

# region The Bookmark column's menu


@fixture(name="browser")
def fixture_browser(qtbot: QtBot) -> Iterator[TableBrowser]:
    """A browser of one row that shows its Bookmark column.

    :param qtbot: pytest-qt fixture.
    :yields: the browser.
    """
    browser = TableBrowser()
    qtbot.addWidget(browser)
    browser.view.setColumnHidden(CatalogColumn.BOOKMARK, False)
    browser.set_rows([row("a.rehu", 1)], [ROOT_ID])
    yield browser


@mark.parametrize("before", ["", "bookmark:yes", "bookmark:no"])
@mark.parametrize("entry, after", [(0, " bookmark:yes"), (1, " bookmark:no"), (2, "")], ids=BOOKMARK_TEXTS)
def test_an_entry_of_the_bookmark_column_sets_its_token_and_keeps_the_rest(
    browser: TableBrowser, monkeypatch: MonkeyPatch, before: str, entry: int, after: str
) -> None:
    """**Test steps:**

    * right-click a Bookmark cell of a browser filtered by a word, a field and maybe the token
    * verify the three entries are offered, and choose one
    * verify the line holds the word, the field and what was chosen, applied
    """
    browser.set_filter_text(f"intro {before} tags:python")

    actions = right_click(browser, CatalogColumn.BOOKMARK, monkeypatch)
    assert [action.text() for action in actions] == BOOKMARK_TEXTS
    actions[entry].trigger()

    assert " ".join(browser.filter_text.split()) == f"intro tags:python{after}"
    assert len(browser.query.uid_conditions) == bool(after)


def test_a_selection_adds_its_own_entries_after_a_separator(browser: TableBrowser, monkeypatch: MonkeyPatch) -> None:
    """**Test steps:**

    * select the row and right-click its Bookmark cell, then its Title cell
    * verify the first menu holds the column's entries, a separator and the selection's, and the second those alone
    """
    browser.view.selectRow(0)

    texts = [action.text() for action in right_click(browser, CatalogColumn.BOOKMARK, monkeypatch)]

    assert texts[:4] == [*BOOKMARK_TEXTS, ""]
    assert texts[4:] == [action.text() for action in right_click(browser, CatalogColumn.TITLE, monkeypatch)]


def test_the_column_answers_under_the_last_row(browser: TableBrowser, monkeypatch: MonkeyPatch) -> None:
    """Its own filter may leave no row to right-click, and must still be taken off.

    **Test steps:**

    * empty the table, and right-click where the Bookmark column would show a row, then the Title column
    * verify the first offers the three entries, and the second opens nothing
    """
    browser.set_filter_text("bookmark:yes")
    browser.set_rows([], [ROOT_ID])
    view = browser.view

    actions = menu_at(browser, QPoint(view.columnViewportPosition(CatalogColumn.BOOKMARK) + 2, 40), monkeypatch)
    assert [action.text() for action in actions] == BOOKMARK_TEXTS
    actions[2].trigger()
    assert browser.filter_text == ""

    assert not menu_at(browser, QPoint(view.columnViewportPosition(CatalogColumn.TITLE) + 2, 40), monkeypatch)


# endregion
