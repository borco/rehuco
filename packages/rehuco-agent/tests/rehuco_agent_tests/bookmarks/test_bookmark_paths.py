"""Tests for BookmarkPaths: a bookmark's path follows its record's moves and the scans (#787)."""

import json
import threading
from pathlib import Path
from typing import Any, Final, cast
from unittest.mock import Mock

from pytest import fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.bookmarks.bookmark_paths import BookmarkPaths
from rehuco_agent.bookmarks.bookmark_records import BookmarkRecords
from rehuco_agent.bookmarks.bookmarks_store import BookmarksStore
from rehuco_agent.resource_events import ResourceEvents
from rehuco_agent.settings import state_file
from rehuco_agent.settings.identity_settings import shared_identity_settings
from rehuco_agent.settings.root_catalog_settings import RootCatalogSettings
from rehuco_core import RehucoFile, Relocation

from rehuco_agent_tests.bookmarks_isolation import user_bookmarks_path
from rehuco_agent_tests.conftest import MemoryStateFiles
from rehuco_agent_tests.delete_at_teardown import DeleteAtTeardown

from .fake_catalog import OTHER_ROOT, ROOT, FakeCatalog, catalog_row
from .trees import values

WAIT_MS: Final = 2000
LIBRARY: Final = Path.cwd() / "library"


class Rig:
    """The bookmarks ``a``, ``b`` and ``c`` of an open catalog, each at ``library/<uid>/info.rehu``.

    :param store: the bookmarks.
    :param catalog: the catalog, which holds none of them yet.
    :param events: announces the moves.
    :param records: what the catalog holds of the bookmarks.
    :param file: the open catalog's file.
    :param state_files: where the bookmarks file is.
    :param write: the write of a state file, counted.
    """

    def __init__(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        store: BookmarksStore,
        catalog: FakeCatalog,
        events: ResourceEvents,
        records: BookmarkRecords,
        file: RehucoFile,
        state_files: MemoryStateFiles,
        write: Mock,
    ) -> None:
        self.store = store
        self.catalog = catalog
        self.events = events
        self.records = records
        self.file = file
        self.state_files = state_files
        self.write = write

    @property
    def saved(self) -> dict[str, str]:
        """The paths the file holds, by uid."""
        items = json.loads(self.state_files.files[user_bookmarks_path(self.file.rehuco_id)])["items"]
        return {item["uid"]: item["path"] for item in items}

    def move(self, *pairs: tuple[Path, Path]) -> None:
        """Announce a rename.

        :param pairs: what went where.
        """
        self.events.announce_moved(Relocation(pairs))

    def scan(self, qtbot: QtBot) -> None:
        """Have a scan end, and wait for the records to be read.

        :param qtbot: pytest-qt fixture.
        """
        with qtbot.waitSignal(self.records.changed, timeout=WAIT_MS):
            self.catalog.scanned.emit()


def at(folder: str) -> str:
    """Where a record of the library is, as the file holds it.

    :param folder: its folder.
    :returns: the path.
    """
    return (LIBRARY / folder / "info.rehu").as_posix()


def under(root: str, uid: str) -> str:
    """Where the catalog's row of a record says it is, as the file holds it.

    :param root: the folder of its root.
    :param uid: the record's id.
    :returns: the path.
    """
    return (Path.cwd() / root / uid / "info.rehu").as_posix()


@fixture(name="rig")
def fixture_rig(qtbot: QtBot, delete_at_teardown: DeleteAtTeardown, state_files: MemoryStateFiles) -> Rig:
    """The rig, its records read once and no write counted.

    :param qtbot: pytest-qt fixture.
    :param delete_at_teardown: deletes what no widget owns.
    :param state_files: where the bookmarks file is.
    :returns: the rig.
    """
    file = RehucoFile.new()
    items = [{"type": "bookmark", "uid": uid, "name": uid.upper(), "path": at(uid)} for uid in "abc"]
    state_files.files[user_bookmarks_path(file.rehuco_id)] = json.dumps(values(*items))
    store = delete_at_teardown(BookmarksStore(delete_at_teardown(RootCatalogSettings()), shared_identity_settings()))
    catalog = delete_at_teardown(FakeCatalog())
    events = delete_at_teardown(ResourceEvents())
    store.open_catalog(file)
    records = BookmarkRecords(store, cast(Any, catalog), store)
    BookmarkPaths(store, records, cast(Any, catalog), events, store)
    qtbot.waitUntil(lambda: not records.holds("a"), timeout=WAIT_MS)
    write: Any = state_file.write_state_file
    write.reset_mock()  # pylint: disable=no-member
    return Rig(store, catalog, events, records, file, state_files, write)


@fixture(name="hold_read")
def fixture_hold_read(rig: Rig, mocker: MockerFixture) -> tuple[threading.Event, threading.Event]:
    """Has the next lookups wait for the test, their rows found before they do.

    :param rig: the rig.
    :param mocker: pytest-mock fixture.
    :returns: set once a lookup waits, and what lets it go.
    """
    started, go_on = threading.Event(), threading.Event()
    find = rig.catalog.find_by_uuid

    def held(uid: str) -> object:
        """Look a record up, and answer once the test says so.

        :param uid: its id.
        :returns: its rows, as they were when it was asked.
        """
        rows = find(uid)
        started.set()
        assert go_on.wait(WAIT_MS / 1000)
        return rows

    mocker.patch.object(rig.catalog, "find_by_uuid", held)
    return started, go_on


# region moves


def test_a_renamed_folder_takes_the_bookmarks_beneath_it_in_one_write(rig: Rig) -> None:
    """**Test steps:**

    * rename the folder all the records are in, and announce it a second time, as the watcher does
    * verify every path in the file is under the new name, after one write
    """
    pair = (LIBRARY, LIBRARY.with_name("renamed"))

    rig.move(pair)
    rig.move(pair)

    assert rig.saved == {uid: under("renamed", uid) for uid in "abc"}
    rig.write.assert_called_once()


def test_a_record_moved_as_files_is_followed_alone(rig: Rig) -> None:
    """**Test steps:**

    * move one record's own files elsewhere
    * verify its bookmark's path is the new file, and the others are as they were
    """
    rig.move(
        (LIBRARY / "a" / "info.rehu", LIBRARY / "z" / "other.rehu"),
        (LIBRARY / "a" / "info.jpg", LIBRARY / "z" / "other.jpg"),
    )

    assert rig.saved == {"a": (LIBRARY / "z" / "other.rehu").as_posix(), "b": at("b"), "c": at("c")}


def test_a_rename_of_the_case_alone_is_followed(rig: Rig) -> None:
    """**Test steps:**

    * rename a record's folder to the same name in another case
    * verify the file spells it so
    """
    rig.move((LIBRARY / "a", LIBRARY / "A"))

    assert rig.saved["a"] == at("A")


def test_a_move_of_something_else_writes_nothing(rig: Rig) -> None:
    """**Test steps:**

    * have the file hold one bookmark with no path, then move a folder whose name starts as a record's does
    * announce an empty move
    * verify nothing was written
    """
    files: dict[Path, str] = rig.state_files.files
    path = user_bookmarks_path(rig.file.rehuco_id)
    held = json.loads(files[path])
    held["items"][1]["path"] = ""
    files[path] = json.dumps(held)
    rig.store.reload()
    pathless = rig.store.find("b")
    assert pathless is not None and pathless.path == ""

    rig.move((LIBRARY / "a folder", LIBRARY / "z"))
    rig.move()

    rig.write.assert_not_called()


# endregion

# region scans


def test_a_scan_that_moved_several_records_is_one_write(rig: Rig, qtbot: QtBot) -> None:
    """No row need have changed in this scan: a watcher may have told the cache before it.

    **Test steps:**

    * have the catalog hold two of the records elsewhere, and not the third, and a scan end
    * verify the two have the catalog's paths and the third its own, after one write
    * have another scan end, and verify nothing more is written
    """
    rig.catalog.rows = {uid: [catalog_row(uid)] for uid in "ab"}

    rig.scan(qtbot)

    assert rig.saved == {"a": under("one", "a"), "b": under("one", "b"), "c": at("c")}
    rig.write.assert_called_once()

    rig.scan(qtbot)
    rig.write.assert_called_once()


@mark.parametrize(
    "unreachable, expected",
    [(set(), under("one", "a")), ({ROOT}, under("two", "a")), ({ROOT, OTHER_ROOT}, at("a"))],
    ids=["both-online", "first-away", "both-away"],
)
def test_the_path_is_the_copys_that_would_open(rig: Rig, qtbot: QtBot, unreachable: set[Any], expected: str) -> None:
    """**Test steps:**

    * have the catalog hold a record under two roots, some of them away, and a scan end
    * verify the path is that of the first copy whose root is there, or as it was when none is
    """
    rig.catalog.rows = {"a": [catalog_row("a"), catalog_row("a", OTHER_ROOT)]}
    rig.catalog.unreachable = unreachable

    rig.scan(qtbot)

    assert rig.saved["a"] == expected


def test_only_a_scan_gives_the_catalogs_paths(rig: Rig, qtbot: QtBot) -> None:
    """**Test steps:**

    * have the catalog hold a record elsewhere, and say its rows changed with no scan ended
    * verify nothing is written once the records were read
    """
    rig.catalog.rows = {"a": [catalog_row("a")]}

    with qtbot.waitSignal(rig.records.changed, timeout=WAIT_MS):
        rig.catalog.rows_changed.emit({1})

    rig.write.assert_not_called()


def test_a_move_during_the_scans_read_is_not_undone(
    rig: Rig, qtbot: QtBot, hold_read: tuple[threading.Event, threading.Event]
) -> None:
    """What the read found is where the record was.

    **Test steps:**

    * have the catalog hold a record, a scan end, and hold the read that follows
    * move the record meanwhile, the catalog following it
    * let the read go, and verify the path is where the move put it
    """
    started, go_on = hold_read
    rig.catalog.rows = {"a": [catalog_row("a")]}
    rig.catalog.scanned.emit()
    assert started.wait(WAIT_MS / 1000)

    rig.catalog.rows = {"a": [catalog_row("a", OTHER_ROOT)]}
    rig.catalog.rows_changed.emit({1})
    rig.move((LIBRARY / "a", Path.cwd() / "two" / "a"))
    with qtbot.waitSignal(rig.records.changed, timeout=WAIT_MS):
        go_on.set()

    assert rig.saved["a"] == under("two", "a")
    rig.write.assert_called_once()


def test_another_catalogs_bookmarks_are_not_given_the_scans_paths(
    rig: Rig, qtbot: QtBot, hold_read: tuple[threading.Event, threading.Event]
) -> None:
    """**Test steps:**

    * have a scan end, and hold the read that follows
    * open another catalog, with a bookmark of the same record, then let the read go
    * verify nothing is written once the records were read
    """
    started, go_on = hold_read
    rig.catalog.rows = {"a": [catalog_row("a")]}
    rig.catalog.scanned.emit()
    assert started.wait(WAIT_MS / 1000)

    other = RehucoFile.new()
    files: dict[Path, str] = rig.state_files.files
    files[user_bookmarks_path(other.rehuco_id)] = files[user_bookmarks_path(rig.file.rehuco_id)]
    rig.store.open_catalog(other)
    with qtbot.waitSignal(rig.records.changed, timeout=WAIT_MS):
        go_on.set()

    assert rig.records.row("a") is not None
    rig.write.assert_not_called()


# endregion

# region a file not written


def scan_and_move(rig: Rig, qtbot: QtBot) -> None:
    """Have a scan end that finds a record elsewhere, then a folder of records be renamed.

    :param rig: the rig.
    :param qtbot: pytest-qt fixture.
    """
    rig.catalog.rows = {"a": [catalog_row("a")]}
    rig.scan(qtbot)
    rig.move((LIBRARY, LIBRARY.with_name("renamed")))


def test_a_newer_versions_file_is_passed_over_without_a_word(rig: Rig, qtbot: QtBot) -> None:
    """**Test steps:**

    * have a later version save the file, and the store read it
    * have a scan and a move each find a record elsewhere
    * verify nothing was written, and nothing said
    """
    files: dict[Path, str] = rig.state_files.files
    path = user_bookmarks_path(rig.file.rehuco_id)
    files[path] = json.dumps(json.loads(files[path]) | {"version": 2})
    rig.store.reload()
    refused = Mock()
    rig.store.change_refused.connect(refused)

    scan_and_move(rig, qtbot)

    rig.write.assert_not_called()
    refused.assert_not_called()


def test_a_write_that_fails_is_said(rig: Rig, qtbot: QtBot, mocker: MockerFixture) -> None:
    """**Test steps:**

    * make every write fail, and have a scan and a move each find a record elsewhere
    * verify each failure was said once, and the paths shown are as they were
    """
    mocker.patch.object(state_file, "write_state_file", return_value=False)
    refused: list[str] = []
    rig.store.change_refused.connect(refused.append)

    scan_and_move(rig, qtbot)

    assert len(refused) == 2
    assert all(text.startswith("Failed to update the bookmarks' paths. ") for text in refused)
    bookmark = rig.store.find("a")
    assert bookmark is not None and bookmark.path == at("a")


# endregion
