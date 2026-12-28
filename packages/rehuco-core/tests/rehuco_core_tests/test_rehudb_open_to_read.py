"""Tests for opening a cache another program keeps, to read it alone (#440).

The caches are real files under ``tmp_path``: what is asked is what a connection leaves behind.
"""

import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Final

from pytest import fixture, mark, raises
from pytest_mock import MockerFixture
from rehuco_core import REHUDB_SUFFIX, CatalogCache

from rehuco_core_tests.mapped_roots import mapped
from rehuco_core_tests.test_rehudb import two_roots

NOT_A_DATABASE: Final = b"this is no database, and no cache either" * 20


def contents(folder: Path) -> dict[str, bytes]:
    """Every file of a folder.

    :param folder: the folder.
    :returns: their bytes, by name.
    """
    return {file.name: file.read_bytes() for file in folder.iterdir()}


@fixture(name="path")
def fixture_path(tmp_path: Path) -> Path:
    """A closed cache with two roots.

    :param tmp_path: a folder of the test's own.
    :returns: its file.
    """
    path = tmp_path / f"cache{REHUDB_SUFFIX}"
    with CatalogCache.open(path) as cache:
        cache.reconcile_roots(mapped(two_roots()[0]))
    return path


def test_a_cache_is_read_and_left_as_it_was(path: Path) -> None:
    """It answers, refuses a write, and leaves nothing in the folder, a ``-wal`` and a ``-shm`` included.

    **Test steps:**

    * open a closed cache, read its roots and try to write
    * close it, and verify the folder holds the same files with the same bytes
    """
    before = contents(path.parent)

    with CatalogCache.open_to_read(path) as cache:
        assert [root.label for root in cache.roots()] == ["tutorials", "packs"]
        with raises(sqlite3.OperationalError, match="readonly"):
            cache.connection.execute("DELETE FROM roots")

    assert contents(path.parent) == before


def test_what_an_open_writer_committed_is_read(path: Path) -> None:
    """The agent's last writes may still be in the ``-wal``.

    **Test steps:**

    * write through a cache left open, and read through a second one
    """
    with CatalogCache.open(path) as writer:
        writer.connection.execute("UPDATE roots SET label = 'renamed'")
        with CatalogCache.open_to_read(path) as cache:
            assert {root.label for root in cache.roots()} == {"renamed"}


@mark.parametrize("change", [-1, 1])
def test_a_cache_of_another_version_is_refused_and_kept(path: Path, change: int) -> None:
    """An older one is the agent's to upgrade, and a newer one is not discarded.

    **Test steps:**

    * stamp a cache one version away and open it
    * verify the refusal, and that its bytes are the same
    """
    with closing(sqlite3.connect(path)) as connection:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        connection.execute(f"PRAGMA user_version = {version + change}")
    before = contents(path.parent)

    with raises(sqlite3.DatabaseError, match="schema version"):
        CatalogCache.open_to_read(path)

    assert contents(path.parent) == before


def test_a_missing_file_and_one_that_is_no_cache_are_refused_and_left(tmp_path: Path) -> None:
    """**Test steps:**

    * open a file that is not there, and one holding text
    * verify both are refused, the first not created and the second unchanged
    """
    text = tmp_path / f"text{REHUDB_SUFFIX}"
    text.write_bytes(NOT_A_DATABASE)

    for path in (tmp_path / f"missing{REHUDB_SUFFIX}", text):
        with raises(sqlite3.Error):
            CatalogCache.open_to_read(path)

    assert contents(tmp_path) == {text.name: NOT_A_DATABASE}


def test_what_a_writer_that_did_not_close_left_is_read_and_folded_in(path: Path, tmp_path: Path) -> None:
    """An agent that crashed leaves its last writes in a ``-wal``; the last connection to close folds it into the file.

    **Test steps:**

    * write through a cache left open, and copy its files as a crash would leave them
    * read the copy, and verify the write is there and that only the cache file is left
    """
    crashed = tmp_path / "crashed"
    crashed.mkdir()
    with CatalogCache.open(path) as writer:
        writer.connection.execute("UPDATE roots SET label = 'renamed'")
        for file in path.parent.glob(f"{path.name}*"):
            shutil.copy(file, crashed)
    assert len(contents(crashed)) == 3

    with CatalogCache.open_to_read(crashed / path.name) as cache:
        assert {root.label for root in cache.roots()} == {"renamed"}

    assert list(contents(crashed)) == [path.name]


def test_a_cache_on_a_share_is_asked_for_with_its_server_in_the_path(mocker: MockerFixture) -> None:
    """SQLite refuses an address whose host is a server.

    **Test steps:**

    * open a cache on a share over a connection that reads no version
    * verify the address asked for, with its space quoted
    """
    connect = mocker.patch("rehuco_core.rehudb.sqlite3.connect")

    with raises(sqlite3.DatabaseError, match="schema version"):
        CatalogCache.open_to_read(Path("//server/share/my app/cache.rehudb"))

    assert connect.call_args.args[0] == "file:////server/share/my%20app/cache.rehudb?mode=rw"
    connect.return_value.close.assert_called_once_with()
