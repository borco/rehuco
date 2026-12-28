"""Tests for BookmarkRecords: what the open catalog's cache says of the bookmarked records (#781)."""

import json
import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final, cast

from PySide6.QtCore import QThreadPool
from pytest import LogCaptureFixture, fixture, mark
from pytestqt.qtbot import QtBot
from rehuco_agent.bookmarks.bookmark_records import BookmarkRecords
from rehuco_agent.bookmarks.bookmarks_store import BookmarksStore
from rehuco_agent.rehuco.catalog_table_model import CatalogColumn
from rehuco_agent.settings.identity_settings import shared_identity_settings
from rehuco_agent.settings.root_catalog_settings import RootCatalogSettings
from rehuco_core import RehucoFile
from rehuco_core.bookmarks import ItemKind, ItemRef

from rehuco_agent_tests.bookmarks_isolation import user_bookmarks_path
from rehuco_agent_tests.conftest import MemoryStateFiles
from rehuco_agent_tests.delete_at_teardown import DeleteAtTeardown

from .fake_catalog import OTHER_ROOT, ROOT, FakeCatalog, catalog_row
from .trees import bookmark, values

WAIT_MS: Final = 2000


@fixture(name="catalog")
def fixture_catalog(qtbot: QtBot, delete_at_teardown: DeleteAtTeardown) -> FakeCatalog:
    """A catalog holding ``a`` twice, the copy under the first root first, and not ``b``.

    :param qtbot: pytest-qt fixture, so an application exists.
    :param delete_at_teardown: deletes it.
    :returns: the catalog.
    """
    del qtbot
    catalog = delete_at_teardown(FakeCatalog())
    catalog.rows["a"] = [catalog_row("a"), catalog_row("a", OTHER_ROOT)]  # pylint: disable=unsupported-assignment-operation
    return catalog


@fixture(name="store")
def fixture_store(delete_at_teardown: DeleteAtTeardown, state_files: MemoryStateFiles) -> BookmarksStore:
    """A store of the bookmarks ``a`` and ``b``.

    :param delete_at_teardown: deletes it.
    :param state_files: where its file is.
    :returns: the store.
    """
    file = RehucoFile.new()
    text = json.dumps(values(bookmark("a"), bookmark("b")))
    state_files.files[user_bookmarks_path(file.rehuco_id)] = text  # pylint: disable=unsupported-assignment-operation
    store = delete_at_teardown(BookmarksStore(delete_at_teardown(RootCatalogSettings()), shared_identity_settings()))
    store.open_catalog(file)
    return store


@fixture(name="read")
def fixture_read(qtbot: QtBot) -> Callable[[BookmarkRecords, Callable[[], object]], None]:
    """Does something and waits for the read it starts.

    :param qtbot: pytest-qt fixture.
    :returns: the wait.
    """

    def read(records: BookmarkRecords, act: Callable[[], object]) -> None:
        """Act, and wait for the records to be read.

        :param records: the records.
        :param act: what starts the read.
        """
        with qtbot.waitSignal(records.changed, timeout=WAIT_MS):
            act()

    return read


@fixture(name="records")
def fixture_records(qtbot: QtBot, store: BookmarksStore, catalog: FakeCatalog) -> BookmarkRecords:
    """The records, read once.

    :param qtbot: pytest-qt fixture.
    :param store: the bookmarks.
    :param catalog: the catalog.
    :returns: the records.
    """
    records = BookmarkRecords(store, cast(Any, catalog), store)
    assert records.holds("b")
    assert records.row("a") is None
    qtbot.waitUntil(lambda: not records.holds("b"), timeout=WAIT_MS)
    return records


def test_a_record_is_read_and_one_without_a_row_is_not_held(records: BookmarkRecords) -> None:
    """Until the read, which the fixture waits for, both are held with nothing to show.

    **Test steps:**

    * verify the first record is held, with its row and its values, its server among them
    * verify the second is not, with nothing to show, and one that is not bookmarked is not said to be missing
    """
    assert records.holds("a")
    row = records.row("a")
    assert row is not None and row.root_id == ROOT
    assert records.cell("a", CatalogColumn.TITLE) == "Title of a"
    assert records.cell("a", CatalogColumn.SERVER) == "server1"
    assert records.row("b") is None
    assert records.cell("b", CatalogColumn.TITLE) is None
    assert records.holds("z")


@mark.parametrize(
    "unreachable, expected", [({ROOT}, OTHER_ROOT), ({ROOT, OTHER_ROOT}, ROOT)], ids=["one-away", "both-away"]
)
def test_the_row_is_the_copys_that_would_open(
    records: BookmarkRecords,
    catalog: FakeCatalog,
    read: Callable[[BookmarkRecords, Callable[[], object]], None],
    unreachable: set[Any],
    expected: object,
) -> None:
    """**Test steps:**

    * have roots go away, and the catalog say so
    * verify the row is the first copy's whose root is there, or the first of all when none is
    """
    catalog.unreachable = unreachable

    read(records, lambda: catalog.root_reachable.emit(ROOT, False))

    row = records.row("a")
    assert row is not None and row.root_id == expected


def test_the_records_are_read_again_when_the_catalog_or_the_bookmarks_change(
    records: BookmarkRecords,
    store: BookmarksStore,
    catalog: FakeCatalog,
    read: Callable[[BookmarkRecords, Callable[[], object]], None],
) -> None:
    """**Test steps:**

    * have a scan find the second record, then the roots change without it, and verify each is seen
    * rename a bookmark, and verify nothing is looked up
    * bookmark another record, and verify it is looked up
    * let the catalog go, and verify nothing is known of its records
    """
    catalog.rows["b"] = [catalog_row("b")]  # pylint: disable=unsupported-assignment-operation
    read(records, lambda: catalog.rows_changed.emit({1}))
    assert records.holds("b")

    del catalog.rows["b"]  # pylint: disable=unsupported-delete-operation
    read(records, catalog.roots_changed.emit)
    assert not records.holds("b")

    catalog.asked.clear()
    assert store.rename(ItemRef(ItemKind.BOOKMARK, "a"), "Renamed")
    QThreadPool.globalInstance().waitForDone(WAIT_MS)
    assert not catalog.asked

    read(records, lambda: store.add("c", "C", Path("T:/c/info.rehu")))
    assert "c" in catalog.asked and not records.holds("c")

    read(records, store.close_catalog)
    assert records.row("a") is None and records.holds("b")


def test_a_change_during_a_read_is_read_after_it(
    qtbot: QtBot, records: BookmarkRecords, catalog: FakeCatalog, mocker: Any
) -> None:
    """What the first read saw may be stale, so it is not shown.

    **Test steps:**

    * hold a read in its first lookup, and have the catalog change twice meanwhile
    * let it go, and verify one read follows it and the records are what that one found
    """
    started, go_on = threading.Event(), threading.Event()
    find = catalog.find_by_uuid

    def held(uid: str) -> object:
        """Look a record up once the test says so.

        :param uid: its id.
        :returns: its rows, as they were when it was asked.
        """
        rows = find(uid)
        started.set()
        assert go_on.wait(WAIT_MS / 1000)
        return rows

    mocker.patch.object(catalog, "find_by_uuid", held)
    catalog.asked.clear()
    seen: list[bool] = []
    records.changed.connect(lambda: seen.append(records.holds("b")))
    catalog.rows_changed.emit({1})
    assert started.wait(WAIT_MS / 1000)

    catalog.rows["b"] = [catalog_row("b")]  # pylint: disable=unsupported-assignment-operation
    catalog.rows_changed.emit({1})
    catalog.rows_changed.emit({1})
    go_on.set()

    qtbot.waitUntil(lambda: bool(seen), timeout=WAIT_MS)
    assert seen == [True]
    assert len(catalog.asked) == 4


def test_a_refresh_is_the_read_that_is_out_or_a_new_one(
    qtbot: QtBot, records: BookmarkRecords, catalog: FakeCatalog
) -> None:
    """**Test steps:**

    * ask for the records twice in a row
    * verify each was looked up once, and that they were said to be read
    """
    catalog.asked.clear()

    with qtbot.waitSignal(records.changed, timeout=WAIT_MS):
        records.refresh()
        records.refresh()

    assert sorted(catalog.asked) == ["a", "b"]


def test_a_cache_that_cannot_be_read_leaves_what_is_known(
    qtbot: QtBot, records: BookmarkRecords, catalog: FakeCatalog, caplog: LogCaptureFixture
) -> None:
    """**Test steps:**

    * make the cache unreadable, and have the catalog change
    * verify the failure is logged and the records are as they were
    """
    catalog.problem = "locked"

    with caplog.at_level(logging.WARNING):
        catalog.rows_changed.emit({1})
        qtbot.waitUntil(lambda: "could not be read from the cache: locked" in caplog.text, timeout=WAIT_MS)

    assert records.row("a") is not None and not records.holds("b")
