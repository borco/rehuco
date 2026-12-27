"""Tests for the ``.rehudb`` catalog cache -- schema, versioning, roots, rows and queries (#372).

No file is created but by the one test that needs WAL's snapshots, which a shared cache has not: elsewhere
:func:`sqlite3.connect` is patched to hand back shared-cache in-memory databases, one per name, and a second *keeper*
connection to the same name is what a test inspects the database through -- including after the cache under test has
closed its own.
"""

# pylint: disable=too-many-lines  # one cohesive module per subject, see [[appendices.code-conventions]]

import logging
import re
import sqlite3
from collections.abc import Callable, Generator, Sequence
from pathlib import Path
from typing import Any, Final
from uuid import uuid4

from borco_core import fold
from pytest import LogCaptureFixture, fixture, mark, param, raises
from pytest_mock import MockerFixture
from rehuco_core import (
    ASSET_FIELD_NAMES,
    BUILTIN_PLUGINS,
    REHUDB_SUFFIX,
    TYPE_FIELD_COLUMNS,
    TYPE_FIELD_NAMES,
    CatalogCache,
    CatalogField,
    CatalogQuery,
    CatalogRecord,
    CatalogRow,
    MappedRoot,
    RecordKind,
    RecordSignature,
    RehucoFile,
    RootStorage,
    catalog_path_key,
    catalog_type_fields,
    rehudb_path,
)
from rehuco_core.migrations.rehudb import CHAIN, CURRENT_VERSION
from rehuco_core.rehudb import BUSY_TIMEOUT_MS, COLUMN_FIELDS, FOLD_PROBE

from rehuco_core_tests.mapped_roots import location_at, mapped, new_catalog

CACHE_PATH: Final = Path("/fake/cache/rehuco.rehudb")

real_connect: Final = sqlite3.connect
"""The real :func:`sqlite3.connect`, bound before any test patches the module's -- the module is shared, so
patching it for the cache patches it here too."""

INCREMENTAL: Final = 2
"""``PRAGMA auto_vacuum``'s answer for ``INCREMENTAL``."""


class MemoryDatabase:
    """One named in-memory database, alive for as long as its keeper connection is open."""

    def __init__(self) -> None:
        self.__uri: Final = f"file:rehudb-{uuid4()}?mode=memory&cache=shared"
        self.keeper: Final = self.connect()

    def connect(self, *_args: object, **_kwargs: object) -> sqlite3.Connection:
        """A new connection to this database, as the patched :func:`sqlite3.connect` hands it out."""
        return real_connect(self.__uri, uri=True, autocommit=True, check_same_thread=False)

    def scalar(self, statement: str) -> object:
        """The first column of the first row ``statement`` reads, through the keeper."""
        return self.keeper.execute(statement).fetchone()[0]

    def tables(self) -> set[str]:
        """Every table the database holds."""
        return {name for (name,) in self.keeper.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}

    def insert_roots(self, roots: Sequence[MappedRoot]) -> None:
        """Write ``roots`` as a cache of an old schema holds them -- the version-1 columns only, which every version
        has, where :meth:`CatalogCache.reconcile_roots` writes the current ones.

        :param roots: the roots, in order.
        """
        self.keeper.executemany(
            "INSERT INTO roots (id, label, path, position, removable) VALUES (?, ?, ?, ?, ?)",
            [
                (str(root.root_id), root.label, str(root.path), position, int(root.removable))
                for position, root in enumerate(roots)
            ],
        )


@fixture(name="memory")
def fixture_memory() -> Generator[Callable[[], MemoryDatabase]]:
    """Make in-memory databases, and close every keeper when the test ends.

    A keeper left open is a connection the garbage collector closes later, under whichever test happens to
    be running -- a ``ResourceWarning`` blamed on a test that never touched SQLite.

    :yields: the factory.
    """
    made: list[MemoryDatabase] = []

    def make() -> MemoryDatabase:
        database = MemoryDatabase()
        made.append(database)
        return database

    yield make
    for database in made:
        database.keeper.close()


@fixture(name="database")
def fixture_database(mocker: MockerFixture, memory: Callable[[], MemoryDatabase]) -> MemoryDatabase:
    """Route every connection the cache opens to one fresh in-memory database, and fake the folder.

    :param mocker: pytest-mock fixture.
    :param memory: where the database comes from.
    :returns: the database.
    """
    database = memory()
    mocker.patch("rehuco_core.rehudb.sqlite3.connect", side_effect=database.connect)
    mocker.patch.object(Path, "mkdir", autospec=True)
    return database


@fixture(name="cache")
def fixture_cache(database: MemoryDatabase) -> Generator[CatalogCache]:
    """A freshly created cache over :func:`fixture_database`, closed when the test ends.

    :param database: the database it is created in.
    :yields: the open cache.
    """
    del database
    with CatalogCache.open(CACHE_PATH) as cache:
        yield cache


def two_roots() -> tuple[RehucoFile, MappedRoot, MappedRoot]:
    """A ``.rehuco`` with two roots, ``tutorials`` and ``packs``."""
    rehuco = new_catalog()
    rehuco.add_root(location_at("D:/tutorials"))
    rehuco.add_root(location_at("E:/packs"))
    first, second = mapped(rehuco)
    return rehuco, first, second


def nesting(*paths: Path) -> RehucoFile:
    """A ``.rehuco`` holding a root at each path, one of them possibly inside another, as an older or hand-edited
    file may (#498).

    :param paths: the roots' folders, in display order.
    :returns: the file.
    """
    rehuco = new_catalog()
    for path in paths:
        rehuco.add_root(location_at(path), path.name or str(path))
    return rehuco


def record(path: str, **fields: Any) -> CatalogRecord:
    """A ``.rehu`` record at ``path`` with the given fields and a content hash."""
    return CatalogRecord(path, RecordKind.REHU, content_hash="0", **fields)


def upgraded_one_record(memory: Callable[[], MemoryDatabase], mocker: MockerFixture, version: int) -> CatalogRow:
    """Build a cache at ``version`` holding one scanned ``.rehu`` titled ``T``, then reopen it with the full chain.

    :param memory: where the database comes from.
    :param mocker: pytest-mock fixture.
    :param version: the schema version the cache is built at.
    :returns: the one row the upgraded cache reads, its stamp already checked to be current.
    """
    database = memory()
    mocker.patch("rehuco_core.rehudb.sqlite3.connect", side_effect=database.connect)
    mocker.patch.object(Path, "mkdir", autospec=True)
    rehuco, first, _ = two_roots()
    with CatalogCache.open(CACHE_PATH, chain=CHAIN[:version]):
        database.insert_roots(mapped(rehuco))
        database.keeper.execute(
            "INSERT INTO resources (root_id, path, path_key, kind, title, mtime_ns, size, content_hash, scanned_at) "
            "VALUES (?, 'a/info.rehu', 'a/info.rehu', 'rehu', 'T', 42, 7, 'abc', 0)",
            (str(first.root_id),),
        )
    with CatalogCache.open(CACHE_PATH) as upgraded:
        assert upgraded.schema_version == CURRENT_VERSION
        rows = upgraded.rows()
    assert len(rows) == 1
    return rows[0]


def ids(cache: CatalogCache) -> dict[str, int]:
    """Every row's id, by its root-relative path."""
    return {row.record.path: row.resource_id for row in cache.rows()}


# region Creating and versioning


def test_a_fresh_cache_is_incremental_and_stamped_with_the_current_version(
    database: MemoryDatabase, cache: CatalogCache
) -> None:
    """``auto_vacuum`` is chosen before the first table, and the stamp is the chain's head.

    **Test steps:**

    * open a fresh cache on an in-memory database
    * verify ``auto_vacuum`` is incremental and ``user_version`` is the current version
    * verify the cache reports the current schema version and its path, and the catalog tables exist
    """
    assert database.scalar("PRAGMA auto_vacuum") == INCREMENTAL
    assert database.scalar("PRAGMA user_version") == CURRENT_VERSION
    assert cache.schema_version == CURRENT_VERSION
    assert cache.path == CACHE_PATH
    assert {"roots", "resources", "authors", "tags", "publishers"} <= database.tables()


def test_every_connection_enforces_foreign_keys(cache: CatalogCache) -> None:
    """The cascade a root removal relies on is otherwise silently ignored.

    **Test steps:**

    * read the ``foreign_keys`` pragma on the cache's connection
    * verify it is on
    """
    assert cache.connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_the_cache_folder_is_created(mocker: MockerFixture, memory: Callable[[], MemoryDatabase]) -> None:
    """A first run has no cache folder yet.

    **Test steps:**

    * patch the connection to an in-memory database and ``Path.mkdir`` to a mock
    * open and close the cache
    * verify the cache's parent folder was created, with its parents and ``exist_ok``
    """
    database = memory()
    mocker.patch("rehuco_core.rehudb.sqlite3.connect", side_effect=database.connect)
    mkdir = mocker.patch.object(Path, "mkdir", autospec=True)

    CatalogCache.open(CACHE_PATH).close()

    mkdir.assert_called_once_with(CACHE_PATH.parent, parents=True, exist_ok=True)


def test_the_cache_is_named_by_the_rehuco_id() -> None:
    """Moving or renaming the ``.rehuco`` keeps its cache, because its path names nothing.

    **Test steps:**

    * create a new ``.rehuco`` file
    * verify the cache path is the cache folder joined with the ``.rehuco``'s id and the cache suffix
    """
    rehuco = RehucoFile.new()

    assert rehudb_path(Path("/cache"), rehuco.rehuco_id) == Path("/cache") / f"{rehuco.rehuco_id}{REHUDB_SUFFIX}"


def test_each_step_runs_once_in_order(database: MemoryDatabase) -> None:
    """A version-1 file meets a two-step chain: only the second step runs, and the stamp follows it.

    **Test steps:**

    * stamp the database as version 1 and declare a chain of two steps that record when they run
    * open the cache with that chain
    * verify only step two ran, the stamp is 2 and step two's table exists
    """
    database.keeper.execute("PRAGMA user_version = 1")
    ran: list[int] = []
    chain = (
        (1, lambda connection: ran.append(1)),
        (2, lambda connection: (ran.append(2), connection.execute("CREATE TABLE two (x)"))),
    )

    CatalogCache.open(CACHE_PATH, chain=chain).close()  # type: ignore[arg-type]

    assert ran == [2]
    assert database.scalar("PRAGMA user_version") == 2
    assert "two" in database.tables()


def test_a_failing_step_leaves_the_version_it_started_from(database: MemoryDatabase) -> None:
    """Each step is its own transaction, its stamp inside it.

    **Test steps:**

    * declare a chain whose first step creates a table and whose second creates one, then raises
    * open the cache with that chain
    * verify the error propagates, the stamp stays 1 and only the first step's table exists
    """

    def failing(connection: sqlite3.Connection) -> None:
        connection.execute("CREATE TABLE half (x)")
        raise sqlite3.OperationalError("step two broke")

    chain = ((1, lambda connection: connection.execute("CREATE TABLE one (x)")), (2, failing))

    with raises(sqlite3.OperationalError, match="step two broke"):
        CatalogCache.open(CACHE_PATH, chain=chain)  # type: ignore[arg-type]

    assert database.scalar("PRAGMA user_version") == 1
    assert "one" in database.tables()
    assert "half" not in database.tables()


def test_a_newer_cache_is_discarded_and_rebuilt_never_written(
    mocker: MockerFixture, caplog: LogCaptureFixture, memory: Callable[[], MemoryDatabase]
) -> None:
    """There is no downgrade: a cache from a newer build is thrown away, the reason logged.

    **Test steps:**

    * stamp one in-memory database as version 99 with a table of its own, and patch the connection to yield it, then
      a fresh one
    * open the cache, capturing warnings
    * verify the rebuilt cache has the current version and the newer-build reason is logged
    * verify the cache file and its ``-wal`` and ``-shm`` files were unlinked and the newer database was never written
    """
    newer, rebuilt = memory(), memory()
    newer.keeper.execute("PRAGMA user_version = 99")
    newer.keeper.execute("CREATE TABLE future (x)")
    mocker.patch("rehuco_core.rehudb.sqlite3.connect", side_effect=[newer.connect(), rebuilt.connect()])
    mocker.patch.object(Path, "mkdir", autospec=True)
    unlink = mocker.patch.object(Path, "unlink", autospec=True)

    with caplog.at_level(logging.WARNING, logger="rehuco_core.rehudb"), CatalogCache.open(CACHE_PATH) as cache:
        assert cache.schema_version == CURRENT_VERSION

    assert "newer than this build" in caplog.text
    unlinked = {call.args[0] for call in unlink.call_args_list}
    assert unlinked == {CACHE_PATH, Path(f"{CACHE_PATH}-wal"), Path(f"{CACHE_PATH}-shm")}
    assert newer.scalar("PRAGMA user_version") == 99
    assert newer.tables() == {"future"}


def test_a_file_that_is_not_a_database_is_rebuilt(
    mocker: MockerFixture, caplog: LogCaptureFixture, memory: Callable[[], MemoryDatabase]
) -> None:
    """A disposable cache that will not open is replaced rather than reported.

    **Test steps:**

    * patch the connection to yield one whose statements fail as "not a database", then a fresh in-memory one
    * open the cache, capturing warnings
    * verify the rebuilt cache has the current version and the reason is logged
    * verify the broken connection was closed
    """
    broken = mocker.Mock(spec=sqlite3.Connection)
    broken.execute.side_effect = sqlite3.DatabaseError("file is not a database")
    rebuilt = memory()
    mocker.patch("rehuco_core.rehudb.sqlite3.connect", side_effect=[broken, rebuilt.connect()])
    mocker.patch.object(Path, "mkdir", autospec=True)
    mocker.patch.object(Path, "unlink", autospec=True)

    with caplog.at_level(logging.WARNING, logger="rehuco_core.rehudb"), CatalogCache.open(CACHE_PATH) as cache:
        assert cache.schema_version == CURRENT_VERSION

    assert "not a database" in caplog.text
    broken.close.assert_called_once_with()


def test_a_locked_cache_is_refused_not_deleted(mocker: MockerFixture) -> None:
    """A lock is not corruption: the file may be perfectly good, and deleting it would destroy a valid cache.

    **Test steps:**

    * patch the connection to yield one whose statements fail with "database is locked"
    * open the cache
    * verify the lock error propagates, nothing was unlinked and the connection was closed
    """
    locked = mocker.Mock(spec=sqlite3.Connection)
    locked.execute.side_effect = sqlite3.OperationalError("database is locked")
    mocker.patch("rehuco_core.rehudb.sqlite3.connect", return_value=locked)
    mocker.patch.object(Path, "mkdir", autospec=True)
    unlink = mocker.patch.object(Path, "unlink", autospec=True)

    with raises(sqlite3.OperationalError, match="locked"):
        CatalogCache.open(CACHE_PATH)

    unlink.assert_not_called()
    locked.close.assert_called_once_with()


def test_a_connection_waits_for_a_busy_cache_from_its_first_statement(
    mocker: MockerFixture, memory: Callable[[], MemoryDatabase]
) -> None:
    """The busy wait is set on the connection, not by a later pragma, so the version read on open has it.

    **Test steps:**

    * patch the connection to an in-memory database
    * open and close the cache
    * verify the connection was made with a ``timeout`` of the busy timeout in seconds
    """
    database = memory()
    connect = mocker.patch("rehuco_core.rehudb.sqlite3.connect", side_effect=database.connect)
    mocker.patch.object(Path, "mkdir", autospec=True)

    CatalogCache.open(CACHE_PATH).close()

    assert connect.call_args.kwargs["timeout"] == BUSY_TIMEOUT_MS / 1000


def test_the_cache_closes_on_leaving_a_with_block(cache: CatalogCache) -> None:
    """The connection is unusable once the block ends.

    **Test steps:**

    * enter and leave a ``with`` block on the cache
    * verify a statement on its connection raises ``ProgrammingError``
    """
    with cache:
        pass

    with raises(sqlite3.ProgrammingError):
        cache.connection.execute("SELECT 1")


# endregion

# region Roots


def test_reconciling_inserts_roots_in_the_rehuco_order(cache: CatalogCache) -> None:
    """A new id gets a row with nothing scanned under it.

    **Test steps:**

    * reconcile the cache with a ``.rehuco`` that has two roots
    * verify the roots come back in the ``.rehuco``'s order with its labels
    * verify the first root has no reachability and no scan time yet
    """
    rehuco, first, second = two_roots()

    cache.reconcile_roots(mapped(rehuco))

    roots = cache.roots()
    assert [root.root_id for root in roots] == [first.root_id, second.root_id]
    assert [root.label for root in roots] == ["tutorials", "packs"]
    assert roots[0].reachable is None
    assert roots[0].scanned_at is None


def test_a_relabeled_repointed_and_reordered_root_keeps_its_rows(cache: CatalogCache) -> None:
    """Rows are keyed by root id, never by path or label.

    **Test steps:**

    * reconcile two roots and scan a record under the first
    * relabel the first root, move it to the bottom and point it at another path on a removable volume, then
      reconcile again
    * verify the record's row survives under the new label
    * verify the root reads back with the new label, path, position and removable flag
    """
    rehuco, first, _ = two_roots()
    cache.reconcile_roots(mapped(rehuco))
    cache.apply_root_scan(first.root_id, [record("a/info.rehu")])

    rehuco.relabel_root(0, "courses")
    rehuco.move_to_bottom(0)
    other, relabeled = mapped(rehuco)
    moved = MappedRoot(
        relabeled.root_id,
        relabeled.label,
        location_at(Path("F:/elsewhere")),
        Path("F:/elsewhere"),
        RootStorage.REMOVABLE,
    )
    cache.reconcile_roots([other, moved])

    rows = cache.rows()
    assert [row.root_label for row in rows] == ["courses"]
    root = next(root for root in cache.roots() if root.root_id == first.root_id)
    assert (root.label, root.path, root.position, root.removable) == ("courses", Path("F:/elsewhere"), 1, True)


def test_a_root_the_rehuco_no_longer_has_cascades_away(database: MemoryDatabase, cache: CatalogCache) -> None:
    """A missing id loses its row, its resources and their join rows; values nobody names go too.

    **Test steps:**

    * reconcile two roots and scan a record with an author and a tag under the first
    * reconcile again with only the second root
    * verify no rows remain and only the second root is left
    * verify the author join rows and the author values are gone
    """
    rehuco, first, second = two_roots()
    cache.reconcile_roots(mapped(rehuco))
    cache.apply_root_scan(first.root_id, [record("a/info.rehu", authors=("Ann",), tags=("x",))])

    cache.reconcile_roots([second])

    assert not cache.rows()
    assert [root.root_id for root in cache.roots()] == [second.root_id]
    assert database.scalar("SELECT count(*) FROM resource_authors") == 0
    assert database.scalar("SELECT count(*) FROM authors") == 0


@mark.parametrize("spelled", [param(str, id="as-spelled"), param(str.upper, id="another-case")])
def test_a_root_whose_file_cannot_be_read_is_held_with_its_rows(
    cache: CatalogCache, spelled: Callable[[str], str]
) -> None:
    """A root the ``.rehuco`` still lists but whose ``.rehuroot`` cannot be read is matched to its row by that file, in
    any case on every platform (#629), and kept with its rows, as an offline root is (#577).

    **Test steps:**

    * reconcile two roots, scan a record into the first, then reconcile the second alone, holding the first's file
      as spelled or in upper case
    * verify the first's id is returned as held, its row and its record are kept, and the row names its file
    """
    rehuco, first, second = two_roots()
    cache.reconcile_roots(mapped(rehuco))
    cache.apply_root_scan(first.root_id, [record("a/info.rehu")])
    assert first.file is not None

    held = cache.reconcile_roots([second], [Path(spelled(str(first.file)))])

    assert held == {first.root_id}
    assert [row.record.path for row in cache.rows()] == ["a/info.rehu"]
    kept = next(root for root in cache.roots() if root.root_id == first.root_id)
    assert kept.root_file == first.file


def test_a_held_file_no_row_was_read_from_holds_nothing(cache: CatalogCache) -> None:
    """Only a row read from a held file is kept: a root the ``.rehuco`` dropped, whose file is not the one held, goes
    as it always has.

    **Test steps:**

    * reconcile two roots, then reconcile the second alone, holding a file neither was read from
    * verify nothing is held and the first root is gone
    """
    rehuco, _, second = two_roots()
    cache.reconcile_roots(mapped(rehuco))

    held = cache.reconcile_roots([second], [Path("/elsewhere/other.rehuroot")])

    assert held == frozenset()
    assert [root.root_id for root in cache.roots()] == [second.root_id]


def test_removing_a_root_cascades_and_returns_its_space(database: MemoryDatabase, cache: CatalogCache) -> None:
    """The pages the cascade empties are handed back by ``incremental_vacuum``, not left on the freelist.

    **Test steps:**

    * reconcile two roots, scan 400 large records under the first and one record with a publisher under the second
    * remove the first root
    * verify only the second root's record remains
    * verify the freelist is empty and the second root's publisher is kept
    """
    rehuco, first, second = two_roots()
    cache.reconcile_roots(mapped(rehuco))
    cache.apply_root_scan(first.root_id, [record(f"r{index}/info.rehu", title="x" * 500) for index in range(400)])
    cache.apply_root_scan(second.root_id, [record("kept/info.rehu", publishers=("Pub",))])

    cache.remove_root(first.root_id)

    assert [row.record.path for row in cache.rows()] == ["kept/info.rehu"]
    assert database.scalar("PRAGMA freelist_count") == 0
    assert database.scalar("SELECT count(*) FROM publishers") == 1


def test_clearing_a_root_keeps_the_root_never_scanned_and_returns_its_space(
    database: MemoryDatabase, cache: CatalogCache
) -> None:
    """What was found under a root goes, the root stays as it was before any scan, and a scan of it applies (#717).

    **Test steps:**

    * reconcile two roots, scan 400 large records under the first and one record with a publisher under the second
    * mark the first root unreachable, then clear it
    * verify only the second root's record remains, both roots are still listed, and the first reads never scanned
      and with no reachability
    * verify the freelist is empty and the second root's publisher is kept
    * scan the first root again and verify the scan is applied, not dropped
    """
    rehuco, first, second = two_roots()
    cache.reconcile_roots(mapped(rehuco))
    cache.apply_root_scan(first.root_id, [record(f"r{index}/info.rehu", title="x" * 500) for index in range(400)])
    cache.apply_root_scan(second.root_id, [record("kept/info.rehu", publishers=("Pub",))])
    cache.mark_root_unreachable(first.root_id)

    cache.clear_root(first.root_id)

    assert [row.record.path for row in cache.rows()] == ["kept/info.rehu"]
    roots = {root.root_id: root for root in cache.roots()}
    assert set(roots) == {first.root_id, second.root_id}
    assert (roots[first.root_id].scanned_at, roots[first.root_id].reachable) == (None, None)
    assert database.scalar("PRAGMA freelist_count") == 0
    assert database.scalar("SELECT count(*) FROM publishers") == 1
    assert cache.apply_root_scan(first.root_id, [record("new/info.rehu")])
    assert sorted(row.record.path for row in cache.rows()) == ["kept/info.rehu", "new/info.rehu"]


def test_an_unreachable_root_keeps_its_rows(cache: CatalogCache) -> None:
    """Offline is recorded on the root, and nothing under it changes.

    **Test steps:**

    * reconcile two roots and scan a record under the first
    * mark the first root unreachable
    * verify the root reads as unreachable with its scan time unchanged
    * verify its record is still there
    """
    rehuco, first, _ = two_roots()
    cache.reconcile_roots(mapped(rehuco))
    cache.apply_root_scan(first.root_id, [record("a/info.rehu")], scanned_at=1000.0)

    cache.mark_root_unreachable(first.root_id)

    root = cache.roots()[0]
    assert root.reachable is False
    assert root.scanned_at == 1000.0
    assert [row.record.path for row in cache.rows()] == ["a/info.rehu"]


# endregion

# region Applying a scan


def test_a_scan_replaces_the_roots_rows_and_keeps_the_ids_of_records_found_again(cache: CatalogCache) -> None:
    """A record found again keeps its row; one not found is gone; a new one is added.

    **Test steps:**

    * scan two records under a root and note the id of the first
    * scan again with the first record retitled and a new record, the second left out
    * verify the scan was applied and only the first and new records remain
    * verify the first record kept its id, took its new title and the root reads as reachable
    """
    rehuco, first, _ = two_roots()
    cache.reconcile_roots(mapped(rehuco))
    cache.apply_root_scan(first.root_id, [record("a/info.rehu", title="Old"), record("b/info.rehu")])
    kept = {row.record.path: row.resource_id for row in cache.rows()}["a/info.rehu"]

    applied = cache.apply_root_scan(first.root_id, [record("a/info.rehu", title="New"), record("c/info.rehu")])

    assert applied
    rows = {row.record.path: row for row in cache.rows()}
    assert set(rows) == {"a/info.rehu", "c/info.rehu"}
    assert rows["a/info.rehu"].resource_id == kept
    assert rows["a/info.rehu"].record.title == "New"
    assert cache.roots()[0].reachable is True


def test_a_scan_leaves_the_other_roots_rows_alone(cache: CatalogCache) -> None:
    """A root's scan says nothing about any other root.

    **Test steps:**

    * reconcile two roots and scan a record under the second
    * scan the first root with no records
    * verify only the second root's record remains
    """
    rehuco, first, second = two_roots()
    cache.reconcile_roots(mapped(rehuco))
    cache.apply_root_scan(second.root_id, [record("p/info.rehu")])

    cache.apply_root_scan(first.root_id, [])

    assert [(row.root_id, row.record.path) for row in cache.rows()] == [(second.root_id, "p/info.rehu")]


def test_an_unchanged_record_keeps_its_row_as_it_was_read(cache: CatalogCache) -> None:
    """An incremental scan's unchanged record is kept whole -- id, fields and read time -- while what it did not
    find is swept; an unchanged path with no row (gone from the cache meanwhile) adds none.

    **Test steps:**

    * scan two records under a root and note their ids
    * scan again with no records but one known path and one path never cached listed as unchanged
    * verify the scan was applied
    * verify only the known record remains, with its id, title and read time as they were
    """
    rehuco, first, _ = two_roots()
    cache.reconcile_roots(mapped(rehuco))
    cache.apply_root_scan(first.root_id, [record("a/info.rehu", title="A"), record("b/info.rehu")], scanned_at=1.0)
    before = ids(cache)

    assert cache.apply_root_scan(first.root_id, [], unchanged=("a/info.rehu", "never/cached.rehu"), scanned_at=2.0)

    (row,) = cache.rows()
    assert (row.resource_id, row.record.title, row.scanned_at) == (before["a/info.rehu"], "A", 1.0)


def test_an_unchanged_record_takes_its_new_spelling(cache: CatalogCache, mocker: MockerFixture) -> None:
    """A case-only rename on a case-insensitive filesystem changes no stat signature, only how the path is spelled.

    **Test steps:**

    * make the path key fold case, and scan a record under a root
    * scan again with no records and the same path, spelled with another case, as unchanged
    * verify the record keeps its id and now carries the new spelling
    """
    mocker.patch("rehuco_core.rehudb.catalog_path_key", side_effect=str.casefold)
    rehuco, first, _ = two_roots()
    cache.reconcile_roots(mapped(rehuco))
    cache.apply_root_scan(first.root_id, [record("course/info.rehu")])
    before = ids(cache)

    cache.apply_root_scan(first.root_id, [], unchanged=("Course/info.rehu",))

    assert ids(cache) == {"Course/info.rehu": before["course/info.rehu"]}


def test_a_converted_record_takes_over_its_legacy_row(cache: CatalogCache) -> None:
    """A ``.rehu`` arriving where a same-stem ``.tc`` had a row -- compared case-folded, in the same directory --
    keeps that row's id; a ``.tc`` in a subdirectory, or of another stem, is a resource of its own.

    **Test steps:**

    * apply a scan holding ``course/Info.TC`` and three ``.tc`` rows it does not cover
    * rescan with ``course/info.rehu`` in the first one's place
    * verify the ``.rehu`` has the first ``.tc``'s id and the other three are untouched
    """
    rehuco, first, _ = two_roots()
    cache.reconcile_roots(mapped(rehuco))
    names = ("course/Info.TC", "course/alpha.tc", "course/other.tc", "course/sub/info.tc")
    legacy = [CatalogRecord(path, RecordKind.TC) for path in names]
    cache.apply_root_scan(first.root_id, legacy)
    before = ids(cache)

    cache.apply_root_scan(first.root_id, [record("course/info.rehu"), *legacy[1:]])

    assert ids(cache) == {
        "course/info.rehu": before["course/Info.TC"],
        "course/alpha.tc": before["course/alpha.tc"],
        "course/other.tc": before["course/other.tc"],
        "course/sub/info.tc": before["course/sub/info.tc"],
    }
    assert {row.record.path: row.record.kind for row in cache.rows()}["course/info.rehu"] is RecordKind.REHU


def test_a_scan_of_a_root_removed_meanwhile_is_dropped(cache: CatalogCache) -> None:
    """Nothing to apply to, so nothing is applied.

    **Test steps:**

    * scan a record under a root id the cache does not have
    * verify the scan was not applied and no rows exist
    """
    assert not cache.apply_root_scan(uuid4(), [record("a/info.rehu")])
    assert not cache.rows()


def test_every_field_of_a_record_round_trips(cache: CatalogCache) -> None:
    """What a scan read is what the browser reads back, values in their own order.

    **Test steps:**

    * declare a record with every field set, its value lists in an order that is not sorted
    * scan it under a root
    * verify the one row's record equals the one written
    * verify the row carries the root's id and label and the scan time
    """
    rehuco, first, _ = two_roots()
    cache.reconcile_roots(mapped(rehuco))
    written = CatalogRecord(
        "Sub/Foo.tc",
        RecordKind.TC,
        uuid="u",
        type="tutorial",
        title="T",
        publisher="P",
        url="https://example.com",
        released="2024-03",
        current_size=123,
        updated="2026-01-01",
        authors=("Zed", "Ann"),
        tags=("b", "a"),
        publishers=("P", "Q"),
        site_ids=(("P", "b2"), ("Q", "a1")),
        advertised_duration=3600,
        original_duration=3500,
        current_duration=1200,
        level=("intermediate", "beginner"),
        advertised_count="500+",
        current_count=480,
        format_version=1,
        mtime_ns=42,
        size=7,
        content_hash="abc",
        error="broken",
    )

    cache.apply_root_scan(first.root_id, [written], scanned_at=5.0)

    (row,) = cache.rows()
    assert row.record == written
    assert (row.root_id, row.root_label, row.scanned_at) == (first.root_id, "tutorials", 5.0)


def test_a_record_without_type_fields_reads_them_empty(cache: CatalogCache, database: MemoryDatabase) -> None:
    """A record whose type has none of the type-specific fields stores nothing for them, ``level`` included.

    **Test steps:**

    * scan a record carrying no type-specific field
    * verify its ``level`` column holds ``NULL``, not an empty array, and the row reads every field empty
    """
    rehuco, first, _ = two_roots()
    cache.reconcile_roots(mapped(rehuco))

    cache.apply_root_scan(first.root_id, [record("a/info.rehu", type="collection")])

    assert database.scalar("SELECT level FROM resources") is None
    (row,) = cache.rows()
    assert row.record == record("a/info.rehu", type="collection")
    assert all(getattr(row.record, name) in {None, ()} for name in TYPE_FIELD_COLUMNS)


def test_a_rescan_shows_a_value_whose_case_changed(cache: CatalogCache) -> None:
    """A file that fixed an author's, tag's or publisher's case shows the new spelling after a rescan (#377).

    The shared value rows are unique case-insensitively, so they keep the first spelling ever stored; what a
    resource shows is its own.

    **Test steps:**

    * scan a record naming ``foo bar`` as author, tag and publisher
    * rescan it naming ``Foo Bar``
    * verify the row reads ``Foo Bar`` in all three
    """
    rehuco, first, _ = two_roots()
    cache.reconcile_roots(mapped(rehuco))
    cache.apply_root_scan(
        first.root_id, [record("a/info.rehu", authors=("foo bar",), tags=("foo bar",), publishers=("foo bar",))]
    )

    cache.apply_root_scan(
        first.root_id, [record("a/info.rehu", authors=("Foo Bar",), tags=("Foo Bar",), publishers=("Foo Bar",))]
    )

    (row,) = cache.rows()
    assert (row.record.authors, row.record.tags, row.record.publishers) == (("Foo Bar",), ("Foo Bar",), ("Foo Bar",))


def test_two_resources_keep_their_own_spelling_of_one_name(cache: CatalogCache) -> None:
    """Each resource shows its file's spelling, while a filter still finds both as one name.

    **Test steps:**

    * scan two records spelling one author differently
    * verify each row reads its own spelling, and an ``authors`` token in either case matches both
    """
    rehuco, first, _ = two_roots()
    cache.reconcile_roots(mapped(rehuco))

    cache.apply_root_scan(
        first.root_id, [record("a/info.rehu", authors=("foo bar",)), record("b/info.rehu", authors=("Foo Bar",))]
    )

    assert {row.record.path: row.record.authors for row in cache.rows()} == {
        "a/info.rehu": ("foo bar",),
        "b/info.rehu": ("Foo Bar",),
    }
    matched = cache.rows(CatalogQuery(tokens=((CatalogField.AUTHORS, "FOO BAR"),)))
    assert {row.record.path for row in matched} == {"a/info.rehu", "b/info.rehu"}


def test_a_row_written_before_spellings_were_kept_reads_the_shared_one(
    cache: CatalogCache, database: MemoryDatabase
) -> None:
    """A join row from a version-1 cache has no spelling of its own until its resource is scanned again.

    **Test steps:**

    * scan a record, then clear its join row's spelling as version 1 left it
    * verify the shared spelling is read instead
    """
    rehuco, first, _ = two_roots()
    cache.reconcile_roots(mapped(rehuco))
    cache.apply_root_scan(first.root_id, [record("a/info.rehu", authors=("Ann",))])

    database.keeper.execute("UPDATE resource_authors SET name = NULL")

    (row,) = cache.rows()
    assert row.record.authors == ("Ann",)


def test_a_version_1_cache_upgrades_and_keeps_its_rows(
    memory: Callable[[], MemoryDatabase], mocker: MockerFixture
) -> None:
    """The version-2 step adds the spelling column without losing what version 1 held.

    **Test steps:**

    * build a version-1 cache holding one record with an author
    * reopen it with the full chain
    * verify the stamp is current and the record still reads its author
    """
    database = memory()
    mocker.patch("rehuco_core.rehudb.sqlite3.connect", side_effect=database.connect)
    mocker.patch.object(Path, "mkdir", autospec=True)
    rehuco, first, _ = two_roots()
    with CatalogCache.open(CACHE_PATH, chain=CHAIN[:1]):
        database.insert_roots(mapped(rehuco))
        database.keeper.execute("BEGIN")
        old_id = database.keeper.execute(
            "INSERT INTO resources (root_id, path, path_key, kind, mtime_ns, size, content_hash, scanned_at) "
            "VALUES (?, 'a/info.rehu', 'a/info.rehu', 'rehu', 0, 0, '0', 0) RETURNING id",
            (str(first.root_id),),
        ).fetchone()[0]
        database.keeper.execute("INSERT INTO authors (name) VALUES ('Ann')")
        database.keeper.execute("INSERT INTO resource_authors VALUES (?, 1, 0)", (old_id,))
        database.keeper.execute("COMMIT")

    with CatalogCache.open(CACHE_PATH) as upgraded:
        assert upgraded.schema_version == CURRENT_VERSION
        assert [row.record.authors for row in upgraded.rows()] == [("Ann",)]


def test_a_version_2_cache_upgrades_keeping_its_rows_empty_and_stale(
    memory: Callable[[], MemoryDatabase], mocker: MockerFixture
) -> None:
    """The version-3 step adds the type-specific columns: a row from before it keeps its place, shows them empty
    rather than wrong, and carries no signature a real file could match, so the next scan reads it again (#399).

    **Test steps:**

    * build a version-2 cache holding one scanned tutorial
    * reopen it with the full chain
    * verify the stamp is current, the row is still there with its title, its type fields are empty, and its
      stat signature and content hash are cleared
    """
    database = memory()
    mocker.patch("rehuco_core.rehudb.sqlite3.connect", side_effect=database.connect)
    mocker.patch.object(Path, "mkdir", autospec=True)
    rehuco, first, _ = two_roots()
    with CatalogCache.open(CACHE_PATH, chain=CHAIN[:2]):
        database.insert_roots(mapped(rehuco))
        database.keeper.execute(
            "INSERT INTO resources (root_id, path, path_key, kind, type, title, mtime_ns, size, content_hash, "
            "scanned_at) VALUES (?, 'a/info.rehu', 'a/info.rehu', 'rehu', 'tutorial', 'T', 42, 7, 'abc', 0)",
            (str(first.root_id),),
        )

    with CatalogCache.open(CACHE_PATH) as upgraded:
        assert upgraded.schema_version == CURRENT_VERSION
        rows = upgraded.rows()
    assert len(rows) == 1
    row = rows[0]
    assert (row.record.title, row.record.type, row.record.size) == ("T", "tutorial", 7)
    assert all(getattr(row.record, name) in {None, ()} for name in TYPE_FIELD_COLUMNS)
    assert (row.record.mtime_ns, row.record.content_hash) == (0, "")


def test_a_version_3_cache_upgrades_with_no_format_version_and_stale(
    memory: Callable[[], MemoryDatabase], mocker: MockerFixture
) -> None:
    """The version-4 step adds the format version: a row from before it keeps its place, reads no version until it
    is read again, and carries no signature a real file could match (#379).

    **Test steps:**

    * build a version-3 cache holding one scanned ``.rehu``
    * reopen it with the full chain
    * verify the stamp is current, the row is still there with no format version, and its signature is cleared
    """
    row = upgraded_one_record(memory, mocker, 3)
    assert (row.record.title, row.record.format_version) == ("T", None)
    assert (row.record.mtime_ns, row.record.content_hash) == (0, "")


# endregion

# region The folded columns follow fold


def folded_columns(database: MemoryDatabase) -> tuple[object, object, object]:
    """What the first resource's folded title and path, and the first author's folded name, are, read raw."""
    return (
        database.scalar("SELECT folded_title FROM resources"),
        database.scalar("SELECT folded_path FROM resources"),
        database.scalar("SELECT folded FROM authors"),
    )


def one_record_cache(cache: CatalogCache) -> None:
    """Fill ``cache`` with one accented resource and author."""
    rehuco, first, _ = two_roots()
    cache.reconcile_roots(mapped(rehuco))
    cache.apply_root_scan(first.root_id, [record("Caf\u00e9/info.rehu", title="Caf\u00e9", authors=("Jos\u00e9",))])


def test_a_new_cache_remembers_the_fold_that_writes_it(database: MemoryDatabase, cache: CatalogCache) -> None:
    """The fingerprint is there from the first open, and the columns are written with that fold (#475).

    **Test steps:**

    * create a cache and store an accented resource
    * verify the file keeps what the probe folds to, and the folded columns hold the folded text
    """
    one_record_cache(cache)

    assert database.scalar("SELECT value FROM cache_meta WHERE key = 'fold'") == fold(FOLD_PROBE)
    assert folded_columns(database) == ("cafe", "cafe/info.rehu", "jose")


def test_a_cache_written_by_another_fold_is_written_again_from_the_real_columns(
    database: MemoryDatabase, cache: CatalogCache
) -> None:
    """A fingerprint that is not today's means the folded columns cannot be trusted: they are rebuilt (#475).

    **Test steps:**

    * store a resource, then ruin its folded columns and stamp the file with another fingerprint
    * reopen the cache
    * verify the columns hold the folded text again, the fingerprint is today's, and a search finds the row
    """
    one_record_cache(cache)
    database.keeper.execute("UPDATE resources SET folded_title = 'x', folded_path = 'x'")
    database.keeper.execute("UPDATE authors SET folded = 'x'")
    database.keeper.execute("UPDATE cache_meta SET value = 'another fold'")
    cache.close()

    with CatalogCache.open(CACHE_PATH) as reopened:
        assert titles(reopened, CatalogQuery(("cafe",), ((CatalogField.AUTHORS, "JOSE"),))) == ["Caf\u00e9"]

    assert folded_columns(database) == ("cafe", "cafe/info.rehu", "jose")
    assert database.scalar("SELECT value FROM cache_meta WHERE key = 'fold'") == fold(FOLD_PROBE)


def test_a_cache_written_by_this_fold_is_not_touched_on_open(database: MemoryDatabase, cache: CatalogCache) -> None:
    """The check is one read: a file with today's fingerprint keeps its columns as they are, however they look.

    **Test steps:**

    * store a resource and alter a folded column by hand, leaving the fingerprint alone
    * reopen the cache
    * verify the altered column is still altered
    """
    one_record_cache(cache)
    database.keeper.execute("UPDATE resources SET folded_title = 'untouched'")
    cache.close()

    CatalogCache.open(CACHE_PATH).close()

    assert database.scalar("SELECT folded_title FROM resources") == "untouched"


def test_an_edit_to_fold_rewrites_the_columns_on_the_next_open(
    database: MemoryDatabase, cache: CatalogCache, mocker: MockerFixture
) -> None:
    """Changing how folding works needs no migration or version bump: the probe folds differently, so the file is
    written again (#475).

    **Test steps:**

    * store an accented resource, then reopen under a fold that also upper-cases
    * verify the columns hold the new fold's text
    """
    one_record_cache(cache)
    cache.close()
    mocker.patch("rehuco_core.rehudb.fold", side_effect=lambda text: text.upper())

    CatalogCache.open(CACHE_PATH).close()

    assert folded_columns(database) == ("CAF\u00c9", "CAF\u00c9/INFO.REHU", "JOS\u00c9")


def test_a_cache_upgraded_from_before_the_folded_columns_gets_them_filled(
    memory: Callable[[], MemoryDatabase], mocker: MockerFixture
) -> None:
    """The version-5 step only adds empty columns; the open that follows fills them from the stored rows (#475).

    **Test steps:**

    * build a version-4 cache holding an accented resource
    * reopen it with the full chain
    * verify the stamp is current and a search for the unaccented spelling finds the row
    """
    database = memory()
    mocker.patch("rehuco_core.rehudb.sqlite3.connect", side_effect=database.connect)
    mocker.patch.object(Path, "mkdir", autospec=True)
    rehuco, first, _ = two_roots()
    with CatalogCache.open(CACHE_PATH, chain=CHAIN[:4]):
        database.insert_roots(mapped(rehuco))
        database.keeper.execute(
            "INSERT INTO resources (root_id, path, path_key, kind, title, mtime_ns, size, content_hash, scanned_at) "
            "VALUES (?, 'a/info.rehu', 'a/info.rehu', 'rehu', 'Caf\u00e9', 42, 7, 'abc', 0)",
            (str(first.root_id),),
        )

    with CatalogCache.open(CACHE_PATH) as upgraded:
        assert upgraded.schema_version == CURRENT_VERSION
        assert titles(upgraded, CatalogQuery(("cafe",))) == ["Caf\u00e9"]


def test_a_version_7_cache_upgrades_with_its_roots_naming_no_file(
    memory: Callable[[], MemoryDatabase], mocker: MockerFixture
) -> None:
    """The version-8 step adds the root file column (#577): a root from before it keeps its row and names no file until
    its catalog is next reconciled.

    **Test steps:**

    * build a version-7 cache holding one root
    * reopen it with the full chain
    * verify the stamp is current and the root is kept, naming no file
    """
    database = memory()
    mocker.patch("rehuco_core.rehudb.sqlite3.connect", side_effect=database.connect)
    mocker.patch.object(Path, "mkdir", autospec=True)
    rehuco, first, _ = two_roots()
    with CatalogCache.open(CACHE_PATH, chain=CHAIN[:7]):
        database.insert_roots(mapped(rehuco)[:1])

    with CatalogCache.open(CACHE_PATH) as upgraded:
        assert upgraded.schema_version == CURRENT_VERSION
        assert [(root.root_id, root.root_file) for root in upgraded.roots()] == [(first.root_id, None)]


def test_a_refill_another_process_finished_while_this_one_waited_is_not_done_twice(
    database: MemoryDatabase, cache: CatalogCache, mocker: MockerFixture
) -> None:
    """The fingerprint is read again once the write lock is held (#475).

    **Test steps:**

    * ruin a folded column, then reopen with the check answering "stale" before the lock and "current" after it
    * verify the column was not rewritten
    """
    one_record_cache(cache)
    database.keeper.execute("UPDATE resources SET folded_title = 'untouched'")
    cache.close()
    mocker.patch.object(CatalogCache, "_CatalogCache__fold_is_current", side_effect=[False, True])

    CatalogCache.open(CACHE_PATH).close()

    assert database.scalar("SELECT folded_title FROM resources") == "untouched"


# endregion

# region Targeted updates

TUTORIALS: Final = Path("D:/tutorials")
""":func:`two_roots`'s first root's folder."""


@fixture(name="filled")
def fixture_filled(cache: CatalogCache) -> tuple[CatalogCache, MappedRoot, MappedRoot]:
    """A cache whose two roots are reconciled and empty.

    :param cache: the cache.
    :returns: it, and the two roots.
    """
    rehuco, first, second = two_roots()
    cache.reconcile_roots(mapped(rehuco))
    return cache, first, second


def test_a_path_is_located_under_its_innermost_root(cache: CatalogCache) -> None:
    """Component by component, so a sibling folder that merely starts alike is not inside; a root's own folder is
    no record. In a file opened nesting, the innermost root answers -- the one whose scan holds the row (#498).

    **Test steps:**

    * hold a file opened nesting: ``tutorials``, ``packs``, and ``tutorials/blender``
    * locate a record under the inner root, and one elsewhere under the outer root
    * verify each is located under its innermost root, and a look-alike sibling and a root's own folder are not
    """
    rehuco = nesting(TUTORIALS, Path("E:/packs"), TUTORIALS / "blender")
    first, _, inner = mapped(rehuco)
    cache.reconcile_roots(mapped(rehuco))

    located = cache.locate(TUTORIALS / "blender/donut/info.rehu")
    outer = cache.locate(TUTORIALS / "zbrush/info.rehu")

    assert located is not None and outer is not None
    assert (located.root.root_id, located.relative) == (inner.root_id, "donut/info.rehu")
    assert (outer.root.root_id, outer.relative) == (first.root_id, "zbrush/info.rehu")
    assert cache.locate(Path("D:/tutorials2/info.rehu")) is None
    assert cache.locate(TUTORIALS) is None


def test_one_record_is_written_and_removed_on_its_own(filled: tuple[CatalogCache, MappedRoot, MappedRoot]) -> None:
    """A save writes its row, a deletion drops it and the values only it named; neither touches another row.

    **Test steps:**

    * scan one record, then upsert a second with a title and an author
    * verify the upsert succeeded and the new row carries its title and scan time
    * remove the new record by its full path
    * verify only the first record remains and no row is found by the removed author, and removing it again, or a
      path under no root, removes nothing
    """
    cache, first, _ = filled
    cache.apply_root_scan(first.root_id, [record("kept.rehu")])

    assert cache.upsert_record(first.root_id, record("new.rehu", title="New", authors=("Ann",)), scanned_at=5.0)
    rows = {row.record.path: row for row in cache.rows()}
    assert (rows["new.rehu"].record.title, rows["new.rehu"].scanned_at) == ("New", 5.0)

    assert cache.remove(TUTORIALS / "new.rehu")
    assert list(ids(cache)) == ["kept.rehu"]
    assert not cache.rows(CatalogQuery(tokens=((CatalogField.AUTHORS, "Ann"),)))
    assert not cache.remove(TUTORIALS / "new.rehu")
    assert not cache.remove(Path("Z:/elsewhere/new.rehu"))


def test_the_rows_at_or_beneath_a_path_are_found_by_id(filled: tuple[CatalogCache, MappedRoot, MappedRoot]) -> None:
    """A record, a folder's subtree, and nothing for a path under no root or a sibling that merely starts alike
    (#379).

    **Test steps:**

    * scan three records under the first root
    * verify a record, a folder and an outside path each name the rows they hold
    """
    cache, first, _ = filled
    cache.apply_root_scan(first.root_id, [record("a/info.rehu"), record("a/b/info.rehu"), record("ab/info.rehu")])
    by_path = ids(cache)

    assert cache.resource_ids([TUTORIALS / "a" / "info.rehu"]) == {by_path["a/info.rehu"]}
    assert cache.resource_ids([TUTORIALS / "a", Path("Z:/elsewhere/a")]) == {
        by_path["a/info.rehu"],
        by_path["a/b/info.rehu"],
    }
    assert not cache.resource_ids([TUTORIALS, Path("Z:/elsewhere")])


def test_rows_read_by_id_are_only_those_that_also_match(filled: tuple[CatalogCache, MappedRoot, MappedRoot]) -> None:
    """The few rows a change touched, still narrowed by the query, with their values (#379).

    **Test steps:**

    * scan three records, two of them by one author
    * verify reading two ids returns those two, and with an author token only the one that matches
    """
    cache, first, _ = filled
    cache.apply_root_scan(
        first.root_id,
        [record("a.rehu", authors=("Ann",)), record("b.rehu", authors=("Bob",)), record("c.rehu", authors=("Ann",))],
    )
    by_path = ids(cache)
    wanted = {by_path["a.rehu"], by_path["b.rehu"]}

    assert [row.record.path for row in cache.rows(ids=wanted)] == ["a.rehu", "b.rehu"]
    (row,) = cache.rows(CatalogQuery(tokens=((CatalogField.AUTHORS, "Ann"),)), ids=wanted)
    assert (row.record.path, row.record.authors) == ("a.rehu", ("Ann",))
    assert not cache.rows(ids=())


def test_a_record_of_a_root_not_in_the_cache_is_not_written(cache: CatalogCache) -> None:
    """Nothing to write it under.

    **Test steps:**

    * upsert a record under a root id the cache does not have
    * verify nothing was written and no rows exist
    """
    assert not cache.upsert_record(uuid4(), record("a.rehu"))
    assert not cache.rows()


def test_a_roots_resources_are_counted(filled: tuple[CatalogCache, MappedRoot, MappedRoot]) -> None:
    """The count is what a root's removal would drop, and no other root's.

    **Test steps:**

    * count the first root's resources before any scan
    * scan two records under the first root and one under the second
    * verify each root's count is its own, and an unknown root counts zero
    """
    cache, first, second = filled
    assert cache.resource_count(first.root_id) == 0
    cache.apply_root_scan(first.root_id, [record("a.rehu"), record("b.rehu")])
    cache.apply_root_scan(second.root_id, [record("p.rehu")])

    assert cache.resource_count(first.root_id) == 2
    assert cache.resource_count(second.root_id) == 1
    assert cache.resource_count(uuid4()) == 0


def test_a_signature_is_what_its_row_was_read_at(filled: tuple[CatalogCache, MappedRoot, MappedRoot]) -> None:
    """One row's, or every row's under a root, keyed as a scan looks them up.

    **Test steps:**

    * scan a record with a time and size under the first root and another under the second
    * verify the first root's signatures are keyed by the path key and equal what the record was read at
    * verify one row's signature is that same value, and a path under another root has none
    """
    cache, first, second = filled
    cache.apply_root_scan(first.root_id, [record("a.rehu", mtime_ns=7, size=3)])
    cache.apply_root_scan(second.root_id, [record("p.rehu")])

    expected = RecordSignature("a.rehu", 7, 3)
    assert cache.signatures(first.root_id) == {catalog_path_key("a.rehu"): expected}
    assert cache.signature(first.root_id, "a.rehu") == expected
    assert cache.signature(first.root_id, "p.rehu") is None


def test_a_resource_type_is_what_its_row_says_found_by_its_place(
    filled: tuple[CatalogCache, MappedRoot, MappedRoot],
) -> None:
    """An indexed lookup by root and relative path: the type as the record spells it, ``None`` for a path with no row
    (#456).

    **Test steps:**

    * scan a reference-images record, a typeless one and a record under the other root
    * verify the type of each, its path in other case (found only where the filesystem folds case),
      a missing path and the wrong root
    """
    cache, first, second = filled
    cache.apply_root_scan(first.root_id, [record("Pack/info.rehu", type="ReferenceImages"), record("plain.rehu")])
    cache.apply_root_scan(second.root_id, [record("other.rehu", type="tutorial")])

    assert cache.resource_type(first.root_id, "Pack/info.rehu") == "ReferenceImages"
    assert cache.resource_type(first.root_id, "pack/INFO.rehu") == (
        "ReferenceImages" if catalog_path_key("A") == catalog_path_key("a") else None
    )
    assert cache.resource_type(first.root_id, "plain.rehu") == ""
    assert cache.resource_type(first.root_id, "missing.rehu") is None
    assert cache.resource_type(first.root_id, "other.rehu") is None
    assert cache.resource_type(second.root_id, "other.rehu") == "tutorial"


def test_a_resource_uuid_is_what_its_row_says_found_by_its_place(
    filled: tuple[CatalogCache, MappedRoot, MappedRoot],
) -> None:
    """An indexed lookup by root and relative path: the record's id, ``""`` for a legacy record, ``None`` for a path
    with no row (#395).

    **Test steps:**

    * scan a record with an id, a legacy one without, and a record under the other root
    * verify the id of each, its path in other case (found only where the filesystem folds case),
      a missing path and the wrong root
    """
    cache, first, second = filled
    identifier = "0f8fad5b-d9cb-469f-a165-70867728950e"
    cache.apply_root_scan(first.root_id, [record("Pack/info.rehu", uuid=identifier), record("old.tc")])
    cache.apply_root_scan(second.root_id, [record("other.rehu", uuid="x")])

    assert cache.resource_uuid(first.root_id, "Pack/info.rehu") == identifier
    assert cache.resource_uuid(first.root_id, "pack/INFO.rehu") == (
        identifier if catalog_path_key("A") == catalog_path_key("a") else None
    )
    assert cache.resource_uuid(first.root_id, "old.tc") == ""
    assert cache.resource_uuid(first.root_id, "missing.rehu") is None
    assert cache.resource_uuid(first.root_id, "other.rehu") is None
    assert cache.resource_uuid(second.root_id, "other.rehu") == "x"


def test_a_uuid_finds_every_record_carrying_it(filled: tuple[CatalogCache, MappedRoot, MappedRoot]) -> None:
    """The rows carrying an id, one per copy, in root order and then by path; an empty id and an unknown one find
    nothing (#779).

    **Test steps:**

    * scan two copies of one record under different roots, one with another id and a legacy record without one
    * verify both copies are found, the first root's first
    * verify an empty id, which the legacy record's row holds, and an unknown one find nothing
    """
    cache, first, second = filled
    identifier = "0f8fad5b-d9cb-469f-a165-70867728950e"
    cache.apply_root_scan(second.root_id, [record("copy.rehu", uuid=identifier)])
    cache.apply_root_scan(
        first.root_id, [record("Pack/info.rehu", uuid=identifier), record("other.rehu", uuid="x"), record("old.tc")]
    )

    assert [(row.root_id, row.record.path) for row in cache.find_by_uuid(identifier)] == [
        (first.root_id, "Pack/info.rehu"),
        (second.root_id, "copy.rehu"),
    ]
    assert not cache.find_by_uuid("")
    assert not cache.find_by_uuid("missing")


def test_a_record_is_found_by_its_root_and_path(filled: tuple[CatalogCache, MappedRoot, MappedRoot]) -> None:
    """The address of a record's web page names it so (#440).

    **Test steps:**

    * fill two roots, each with a record at the same path
    * look one up by its root and path, then a path only the other root has, and none's
    """
    cache, first, second = filled
    cache.apply_root_scan(first.root_id, [record("Pack/info.rehu", title="First")])
    cache.apply_root_scan(second.root_id, [record("Pack/info.rehu", title="Second"), record("other.rehu")])

    found = cache.row_at(second.root_id, "Pack/info.rehu")

    assert found is not None
    assert (found.root_id, found.record.title) == (second.root_id, "Second")
    assert cache.row_at(first.root_id, "other.rehu") is None
    assert cache.row_at(first.root_id, "Pack") is None


def test_a_signature_matches_only_a_readable_uncleared_row_of_the_same_time_and_size() -> None:
    """An error row and a cleared one are always read again.

    **Test steps:**

    * match a signature against the same time and size, a different time and a different size
    * match a signature that carries an error, and one cleared to time zero
    * verify only the first match is true
    """
    assert RecordSignature("a", 7, 3).matches(7, 3)
    assert not RecordSignature("a", 7, 3).matches(8, 3)
    assert not RecordSignature("a", 7, 3).matches(7, 4)
    assert not RecordSignature("a", 7, 3, "Not JSON").matches(7, 3)
    assert not RecordSignature("a", 0, 3).matches(0, 3)


# endregion

# region Querying


@fixture(name="library")
def fixture_library(cache: CatalogCache) -> CatalogCache:
    """A cache holding a few resources across two roots.

    :param cache: the cache to fill.
    :returns: it, filled.
    """
    rehuco, first, second = two_roots()
    cache.reconcile_roots(mapped(rehuco))
    cache.apply_root_scan(
        first.root_id,
        [
            record("blender/donut/info.rehu", title="Donut 100%", type="tutorial", authors=("Ann",), tags=("3d",)),
            record("blender/rig/info.rehu", title="Rigging", type="tutorial", authors=("Bob",), tags=("3d", "rig")),
            record("zbrush/info.rehu", title="Sculpt_1", type="tutorial", authors=("Ann",), publishers=("Pub",)),
        ],
    )
    cache.apply_root_scan(second.root_id, [record("faces.rehu", title="Faces", type="reference_images")])
    return cache


def titles(cache: CatalogCache, query: CatalogQuery) -> list[str]:
    """The titles of the rows ``query`` reads, in their order."""
    return [row.record.title for row in cache.rows(query)]


def test_every_row_comes_back_in_root_order(library: CatalogCache) -> None:
    """No query reads everything, the ``.rehuco``'s first root first.

    **Test steps:**

    * read the library with an empty query
    * verify every title comes back, the first root's first
    """
    assert titles(library, CatalogQuery()) == ["Donut 100%", "Rigging", "Sculpt_1", "Faces"]


def test_free_text_matches_title_or_path_case_insensitively(library: CatalogCache) -> None:
    """Free text is a substring of either.

    **Test steps:**

    * query the library with free text found in a title, in capitals
    * query it with free text found in a path, in lowercase
    * verify each query returns the one resource it names
    """
    assert titles(library, CatalogQuery(("RIG",))) == ["Rigging"]
    assert titles(library, CatalogQuery(("zbrush",))) == ["Sculpt_1"]


def test_free_text_terms_all_match_in_any_order(library: CatalogCache) -> None:
    """``foo bar`` is every word, not the phrase (#475); a term may be in the title and another in the path.

    **Test steps:**

    * read with two words in the other order, with a phrase that is not there, and with a title word and a path word
    * verify the words match, the phrase does not, and the split match finds its row
    """
    assert titles(library, CatalogQuery(("rig", "blender"))) == ["Rigging"]
    assert not titles(library, CatalogQuery(("rig blender",)))
    assert titles(library, CatalogQuery(("donut", "blender"))) == ["Donut 100%"]
    assert not titles(library, CatalogQuery(("donut", "zbrush")))


def test_free_text_and_values_ignore_diacritics_both_ways(cache: CatalogCache) -> None:
    """ "jose" finds "José" and "José" finds "Jose", for a title and an author alike, an NFD title and ``ß`` (#475).

    **Test steps:**

    * store resources with accented, decomposed and ``ß`` titles and authors
    * verify plain and accented terms find them, and an accented author token finds the plain spelling
    """
    rehuco, first, _ = two_roots()
    cache.reconcile_roots(mapped(rehuco))
    cache.apply_root_scan(
        first.root_id,
        [
            record("a/info.rehu", title="Café José", authors=("José",)),
            record("b/info.rehu", title="Cafe Jose", authors=("Jose",)),
            record("c/info.rehu", title="Résumé"),
            record("d/info.rehu", title="Straße"),
        ],
    )

    assert titles(cache, CatalogQuery(("jose",))) == ["Café José", "Cafe Jose"]
    assert titles(cache, CatalogQuery(("JOSÉ", "cafe"))) == ["Café José", "Cafe Jose"]
    assert titles(cache, CatalogQuery(("resume",))) == ["Résumé"]
    assert titles(cache, CatalogQuery(("strasse",))) == ["Straße"]
    assert titles(cache, CatalogQuery(tokens=((CatalogField.AUTHORS, "jose"),))) == ["Café José", "Cafe Jose"]
    assert titles(cache, CatalogQuery(tokens=((CatalogField.AUTHORS, "JOSÉ"),))) == ["Café José", "Cafe Jose"]


def test_a_fullwidth_percent_in_a_term_is_not_a_wildcard(cache: CatalogCache) -> None:
    """``％`` folds to ``%``, and is escaped after folding so it stays a character (#475).

    **Test steps:**

    * store a title with a percent and one without, search with the fullwidth percent
    * verify only the title holding a percent matches
    """
    rehuco, first, _ = two_roots()
    cache.reconcile_roots(mapped(rehuco))
    cache.apply_root_scan(first.root_id, [record("a/info.rehu", title="50% off"), record("b/info.rehu", title="500")])

    assert titles(cache, CatalogQuery(("0％",))) == ["50% off"]


def test_a_moved_row_keeps_its_folded_path(library: CatalogCache) -> None:
    """A rewritten path is searchable by its new name, not its old one (#475).

    **Test steps:**

    * rescan a root with a record at a path that differs only in how it is spelled, and leave another unchanged
    * verify free text finds the new spelling and the unchanged row's path
    """
    first = library.roots()[0]
    library.apply_root_scan(
        first.root_id, [record("blender/donut/info.rehu", title="Donut 100%")], unchanged=("zbrush/info.rehu",)
    )

    assert titles(library, CatalogQuery(("zbrush",))) == ["Sculpt_1"]
    assert titles(library, CatalogQuery(("donut",))) == ["Donut 100%"]


def test_free_text_takes_like_wildcards_literally(library: CatalogCache) -> None:
    """``%`` and ``_`` are characters a title can hold, not patterns a reader meant.

    **Test steps:**

    * query the library with free text holding a ``%``, and with one holding a ``_``
    * query it with free text whose ``_`` would match a letter if it were a wildcard
    * verify the first two find the titles that hold those characters and the third finds nothing
    """
    assert titles(library, CatalogQuery(("0%",))) == ["Donut 100%"]
    assert titles(library, CatalogQuery(("t_1",))) == ["Sculpt_1"]
    assert not titles(library, CatalogQuery(("_ig",)))


def test_a_value_token_matches_one_value_whole_and_case_insensitively(library: CatalogCache) -> None:
    """``authors``, ``tags`` and ``publishers`` each look through their join.

    **Test steps:**

    * query the library with an author, a tag and a publisher token, each in another case than stored
    * query it with an author token that is only part of a name
    * verify the first three find the resources that carry the value and the last finds nothing
    """
    assert titles(library, CatalogQuery(tokens=((CatalogField.AUTHORS, "ann"),))) == ["Donut 100%", "Sculpt_1"]
    assert titles(library, CatalogQuery(tokens=((CatalogField.TAGS, "rig"),))) == ["Rigging"]
    assert titles(library, CatalogQuery(tokens=((CatalogField.PUBLISHERS, "PUB"),))) == ["Sculpt_1"]
    assert not titles(library, CatalogQuery(tokens=((CatalogField.AUTHORS, "An"),)))


def test_a_type_token_matches_the_type(library: CatalogCache) -> None:
    """The type is a column of its own.

    **Test steps:**

    * query the library with a ``type`` token naming the reference images type
    * verify only the reference pack comes back
    """
    assert titles(library, CatalogQuery(tokens=((CatalogField.TYPE, "reference_images"),))) == ["Faces"]


def test_a_folder_token_is_a_label_and_path_prefix(library: CatalogCache) -> None:
    """``folder`` addresses ``<label>/<relative path>``, a whole folder at a time.

    **Test steps:**

    * query the library with a ``folder`` token naming a subfolder of one root, with a trailing slash
    * query it with a token naming another root's label alone, and with a partial folder name
    * verify the subfolder's resources and the other root's resource come back, and the partial name finds nothing
    """
    blender = CatalogQuery(tokens=((CatalogField.FOLDER, "tutorials/blender/"),))
    assert titles(library, blender) == ["Donut 100%", "Rigging"]
    assert titles(library, CatalogQuery(tokens=((CatalogField.FOLDER, "packs"),))) == ["Faces"]
    assert not titles(library, CatalogQuery(tokens=((CatalogField.FOLDER, "tutorials/blend"),)))


def test_a_folder_token_folds_the_label_as_ascii_and_the_path_as_the_filesystem_does(library: CatalogCache) -> None:
    """The root's label is matched ignoring ASCII case; the path beneath it by its key (#454), which folds as this
    filesystem does -- so ``BLENDER`` finds ``blender`` where ``normcase`` says they are one folder, and only there.

    **Test steps:**

    * query the library with a ``folder`` token holding a root's label in capitals
    * query it with a token whose folder is spelled in capitals
    * verify the label matches whatever its case
    * verify the shouted folder finds a result exactly when the path keys of its two spellings are equal
    """
    assert titles(library, CatalogQuery(tokens=((CatalogField.FOLDER, "TUTORIALS"),))) == [
        "Donut 100%",
        "Rigging",
        "Sculpt_1",
    ]
    shouted = CatalogQuery(tokens=((CatalogField.FOLDER, "Tutorials/BLENDER"),))

    assert bool(titles(library, shouted)) == (catalog_path_key("BLENDER") == catalog_path_key("blender"))


def test_a_folder_token_takes_like_wildcards_literally(library: CatalogCache) -> None:
    """``%`` and ``_`` in a folder are characters, not patterns.

    **Test steps:**

    * query the library with a ``folder`` token whose ``_`` would match a letter if it were a wildcard
    * query it with a token ending in ``%``
    * verify both find nothing
    """
    assert not titles(library, CatalogQuery(tokens=((CatalogField.FOLDER, "tutorials/_lender"),)))
    assert not titles(library, CatalogQuery(tokens=((CatalogField.FOLDER, "tutorials/%"),)))


def test_two_resources_sharing_a_value_under_different_spellings_each_keep_their_own(cache: CatalogCache) -> None:
    """The value row keeps the first spelling ever written; each resource's join keeps what its record said, and a
    token finds both whatever its case.

    **Test steps:**

    * scan two records whose authors are the same name spelled in two cases
    * query with an ``authors`` token in a third case
    * verify both records come back, each with the spelling its own record gave
    """
    rehuco, first, _ = two_roots()
    cache.reconcile_roots(mapped(rehuco))
    cache.apply_root_scan(
        first.root_id,
        [record("a/info.rehu", title="A", authors=("Ann",)), record("b/info.rehu", title="B", authors=("ann",))],
    )

    rows = cache.rows(CatalogQuery(tokens=((CatalogField.AUTHORS, "ANN"),)))

    assert [(row.record.title, row.record.authors) for row in rows] == [("A", ("Ann",)), ("B", ("ann",))]


def test_a_repeated_value_field_must_match_both_values(library: CatalogCache) -> None:
    """Two tokens of one field narrow, each an independent clause.

    **Test steps:**

    * query the library with two ``tags`` tokens
    * verify only the resource that carries both tags comes back
    """
    both = CatalogQuery(tokens=((CatalogField.TAGS, "3d"), (CatalogField.TAGS, "rig")))

    assert titles(library, both) == ["Rigging"]


@mark.parametrize(
    "token",
    [
        (CatalogField.FOLDER, "tutorials/blender"),
        (CatalogField.AUTHORS, "ann"),
        (CatalogField.TAGS, "rig"),
        (CatalogField.PUBLISHERS, "pub"),
    ],
    ids=lambda token: token[0].value,
)
def test_a_token_on_its_own_reads_resources_through_an_index_never_a_scan(
    library: CatalogCache, token: tuple[CatalogField, str]
) -> None:
    """Every statement one token runs reaches ``resources`` through an index (#454): a plan that scans the table and
    probes a join once per row is what made ``authors:`` cost 758 ms at 100k resources, and a folder token ORed over
    its label splits scans unless every term is on the table's own indexed columns. The planner's choice here does not
    depend on the row count, so the small library is enough -- but each token is asked alone, since beside another
    it may ride that one's index as a mere filter.

    **Test steps:**

    * trace the statements the connection runs while the library is read with the one token
    * ask the planner for the query plan of each statement that reads ``resources``
    * verify there are nine such statements
    * verify no plan has a full ``SCAN`` of ``resources``
    """
    statements: list[str] = []
    connection = library.connection
    connection.set_trace_callback(statements.append)
    try:
        library.rows(CatalogQuery(tokens=(token,)))
    finally:
        connection.set_trace_callback(None)
    plans = {
        statement: [step for (*_, step) in connection.execute(f"EXPLAIN QUERY PLAN {statement}")]
        for statement in statements
        if "FROM resources r" in statement
    }

    # the rows, the five value tables, the sources' ids, the alternate titles and the license checks
    assert len(plans) == 9
    assert not [step for steps in plans.values() for step in steps if re.fullmatch(r"SCAN r( .*)?", step)]


def test_tokens_and_text_must_all_match(library: CatalogCache) -> None:
    """Every condition narrows.

    **Test steps:**

    * query the library with free text, an author token and a tag token together
    * verify only the resource that satisfies all three comes back
    """
    query = CatalogQuery(("o",), ((CatalogField.AUTHORS, "Ann"), (CatalogField.TAGS, "3d")))

    assert titles(library, query) == ["Donut 100%"]


def test_a_matching_row_still_carries_all_its_values(library: CatalogCache) -> None:
    """Narrowing by one tag does not narrow the tags a row reads back.

    **Test steps:**

    * query the library with one ``tags`` token
    * verify the one row's record still carries all its tags
    """
    (row,) = library.rows(CatalogQuery(tokens=((CatalogField.TAGS, "rig"),)))

    assert row.record.tags == ("3d", "rig")


def test_rows_read_while_a_scan_commits_show_the_catalog_as_it_was_before_the_scan(tmp_path: Path) -> None:
    """The value tables and the rows are read in one snapshot (#528): a scan committing after the names were read but
    before the rows were would show its new rows without their authors. A file under ``tmp_path``, since WAL's
    snapshots are what is tested, and the in-memory shared cache locks tables instead.

    **Test steps:**

    * scan one record by one author
    * read every row, a second scan adding a record by another author committing just as the rows are read
    * verify that read shows the catalog before the second scan, and the next read the new record with its author
    """
    rehuco, first, _ = two_roots()
    path = tmp_path / f"cache{REHUDB_SUFFIX}"
    with CatalogCache.open(path) as reader, CatalogCache.open(path) as writer:
        writer.reconcile_roots(mapped(rehuco))
        writer.apply_root_scan(first.root_id, [record("a.rehu", authors=("Ann",))])

        def scan_as_the_rows_are_read(statement: str) -> None:
            if "ORDER BY roots.position" in statement:
                writer.apply_root_scan(
                    first.root_id, [record("a.rehu", authors=("Ann",)), record("b.rehu", authors=("Bob",))]
                )

        reader.connection.set_trace_callback(scan_as_the_rows_are_read)
        try:
            during = reader.rows()
        finally:
            reader.connection.set_trace_callback(None)
        after = reader.rows()

    assert [(row.record.path, row.record.authors) for row in during] == [("a.rehu", ("Ann",))]
    assert [(row.record.path, row.record.authors) for row in after] == [("a.rehu", ("Ann",)), ("b.rehu", ("Bob",))]


# endregion

# region A type's columns


def test_a_type_contributes_the_stored_fields_its_plugin_declares() -> None:
    """A tutorial contributes its durations and level, a reference pack -- by any of its spellings -- its image
    counts, and an asset every field of its block, its ``kind`` as ``asset_kind`` (#676) and its formats and licenses
    last, kept in tables of their own, in the cache's order (#399, #678, #705).

    **Test steps:**

    * ask for a tutorial's, a reference pack's (by its tc4 spelling) and an asset's fields
    * verify the first two are their types' stored fields, in the cache's order
    * verify the asset's, read as the block fields they hold, are its block's in its declared order, the formats and
      licenses last
    """
    assert catalog_type_fields("tutorial") == ("advertised_duration", "original_duration", "current_duration", "level")
    assert catalog_type_fields("ReferenceImages") == ("advertised_count", "current_count")
    assert catalog_type_fields("asset")[0] == "asset_kind"
    assert tuple(COLUMN_FIELDS.get(column, column) for column in catalog_type_fields("asset")) == (
        *(name for name in ASSET_FIELD_NAMES if name not in {"licenses", "formats"}),
        "formats",
        "licenses",
    )


def test_a_type_declaring_none_of_them_contributes_nothing() -> None:
    """A Collection declares no field of its own, a type no plugin claims declares nothing, and a record with no
    type has none.

    **Test steps:**

    * ask for a Collection's, an unclaimed type's and an empty type's columns
    * verify each is empty
    """
    assert not catalog_type_fields("collection")
    assert not catalog_type_fields("daz3d")
    assert not catalog_type_fields("")


def test_every_stored_type_field_is_some_plugins() -> None:
    """No type-specific column is one no built-in type would ever fill, a column named apart from its field read as
    that field.

    **Test steps:**

    * collect every field a built-in plugin declares
    * verify each type-specific column's field is among them
    """
    declared = {name for plugin in BUILTIN_PLUGINS for name in plugin.field_names}

    assert {COLUMN_FIELDS.get(column, column) for column in TYPE_FIELD_NAMES} <= declared


# endregion
