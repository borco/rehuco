"""Tests for listing the catalog caches, telling the ones no catalog opens from the ones in use, and removing the chosen
ones (#731).

Every file is real, under ``tmp_path``; the catalogs' state is kept in memory, and its view-state files are plain files
in a folder of their own.
"""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Final
from unittest.mock import Mock
from uuid import UUID, uuid4

from borco_core import Presence
from pytest import fixture, mark, raises
from pytest_mock import MockerFixture
from rehuco_agent.bookmarks.bookmarks_store import default_bookmarks_path
from rehuco_agent.rehuco.catalog_caches import CacheStatus, CatalogCacheEntry, CatalogCaches
from rehuco_agent.settings.catalog_state_store import CATALOG_STATE_FOLDER, CatalogStateStore
from rehuco_core import REHUDB_SUFFIX, SIDECAR_SUFFIXES, CatalogCache, Deleter, rehudb_path

from rehuco_agent_tests.conftest import REAL_PATH_STAT, MemoryCatalogStateStore
from rehuco_agent_tests.mapped_roots import mapped_root
from rehuco_agent_tests.rehuco.test_catalog_copies import write_rehuco

pytestmark = mark.usefixtures("real_path_stat")

WAL_SIZE: Final = 7
SHM_SIZE: Final = 5
DATABASE_SIZE: Final = 11


class OpenCatalog:  # pylint: disable=too-few-public-methods  # a callable with the id a test sets
    """What a page or a dialog asks for the open catalog's id, which a test sets."""

    def __init__(self) -> None:
        self.rehuco_id: UUID | None = None
        """The open catalog's id, or ``None`` for none."""

    def __call__(self) -> UUID | None:
        """The open catalog's id, as a page or a dialog asks."""
        return self.rehuco_id


@dataclass(frozen=True)
class Folders:
    """The folders a test's caches live in, and what remembers their ``.rehuco``s."""

    cache: Path
    """Where the ``.rehudb`` files are."""

    state: Path
    """Where the view-state files are."""

    elsewhere: Path
    """Where a test puts the ``.rehuco`` files its caches were built for."""

    store: MemoryCatalogStateStore
    """What remembers the path each id was opened from."""

    @property
    def caches(self) -> CatalogCaches:
        """The caches of these folders."""
        return CatalogCaches(self.cache, self.state, self.store)

    def add_cache(self, rehuco_id: UUID | None = None, *, view_state: bool = False, sidecars: bool = False) -> UUID:
        """Put a cache in the cache folder.

        :param rehuco_id: its id; a new one when omitted.
        :param view_state: whether it has a view-state file.
        :param sidecars: whether it has its ``-wal`` and ``-shm``.
        :returns: its id.
        """
        rehuco_id = uuid4() if rehuco_id is None else rehuco_id
        database = rehudb_path(self.cache, rehuco_id)
        database.write_bytes(b"d" * DATABASE_SIZE)
        if sidecars:
            database.with_name(database.name + SIDECAR_SUFFIXES[0]).write_bytes(b"w" * WAL_SIZE)
            database.with_name(database.name + SIDECAR_SUFFIXES[1]).write_bytes(b"s" * SHM_SIZE)
        if view_state:
            (self.state / f"{rehuco_id}.json").write_text("{}", encoding="utf-8")
        return rehuco_id

    def remember(self, rehuco_id: UUID, path: Path) -> None:
        """Remember that an id was last opened from a file.

        :param rehuco_id: the catalog's id.
        :param path: the file.
        """
        self.store.remember_path(rehuco_id, path)

    def entry(self, rehuco_id: UUID, open_id: UUID | None = None) -> CatalogCacheEntry:
        """Read the caches and take one.

        :param rehuco_id: the id of the cache wanted.
        :param open_id: the open catalog's id.
        :returns: its entry.
        """
        return next(entry for entry in self.caches.read(open_id) if entry.rehuco_id == rehuco_id)


@fixture(name="folders")
def fixture_folders(tmp_path: Path) -> Folders:
    """Empty cache, state and ``.rehuco`` folders.

    :param tmp_path: pytest's temporary directory.
    :returns: the folders.
    """
    cache, state, elsewhere = tmp_path / "cache", tmp_path / "state", tmp_path / "elsewhere"
    for folder in (cache, state, elsewhere):
        folder.mkdir()
    return Folders(cache, state, elsewhere, MemoryCatalogStateStore())


# region Statuses


def test_a_cache_whose_catalog_is_there_and_holds_its_id_is_in_use(folders: Folders) -> None:
    """**Test steps:**

    * make a cache whose id was opened from a ``.rehuco`` holding that id
    * verify it is *In use*, with the file's path
    """
    rehuco_id = folders.add_cache()
    catalog = write_rehuco(folders.elsewhere / "home.rehuco", rehuco_id)
    folders.remember(rehuco_id, folders.elsewhere / "home.rehuco")

    entry = folders.entry(rehuco_id)

    assert (entry.status, entry.rehuco_path, entry.status.is_orphan) == (CacheStatus.IN_USE, catalog.path, False)


def test_a_cache_no_catalog_was_remembered_for_is_an_orphan(folders: Folders) -> None:
    """**Test steps:**

    * make a cache whose id has no remembered path
    * verify it is an orphan, *not recorded*, with no path
    """
    rehuco_id = folders.add_cache()

    entry = folders.entry(rehuco_id)

    assert (entry.status, entry.rehuco_path, entry.status.is_orphan) == (CacheStatus.NOT_RECORDED, None, True)


def test_a_cache_whose_catalog_was_deleted_is_an_orphan(folders: Folders) -> None:
    """**Test steps:**

    * make a cache whose id was opened from a file that is not there, on a drive that answers
    * verify it is an orphan, *file gone*
    """
    rehuco_id = folders.add_cache()
    folders.remember(rehuco_id, folders.elsewhere / "deleted.rehuco")

    entry = folders.entry(rehuco_id)

    assert (entry.status, entry.status.is_orphan) == (CacheStatus.FILE_GONE, True)


def test_a_cache_whose_catalog_holds_another_id_now_is_an_orphan(folders: Folders) -> None:
    """**Test steps:**

    * make a cache whose id was opened from a ``.rehuco`` that holds another id now
    * verify it is an orphan, *another id*
    """
    rehuco_id = folders.add_cache()
    write_rehuco(folders.elsewhere / "split.rehuco", uuid4())
    folders.remember(rehuco_id, folders.elsewhere / "split.rehuco")

    entry = folders.entry(rehuco_id)

    assert (entry.status, entry.status.is_orphan) == (CacheStatus.ANOTHER_ID, True)


def test_a_cache_whose_catalog_cannot_be_read_cannot_be_checked(folders: Folders) -> None:
    """**Test steps:**

    * make a cache whose id was opened from a file that is there and is no ``.rehuco``
    * verify it is *Can't check*, not an orphan, naming the file
    """
    rehuco_id = folders.add_cache()
    (folders.elsewhere / "broken.rehuco").write_text("not json", encoding="utf-8")
    folders.remember(rehuco_id, folders.elsewhere / "broken.rehuco")

    entry = folders.entry(rehuco_id)

    assert (entry.status, entry.status.is_orphan) == (CacheStatus.CANNOT_CHECK, False)
    assert entry.status_text == "Can't check: broken.rehuco cannot be read"


def test_a_cache_whose_drive_does_not_answer_cannot_be_checked(folders: Folders, mocker: MockerFixture) -> None:
    """A drive or share that does not answer says nothing about the file: the cache is not an orphan.

    **Test steps:**

    * make a cache whose id was opened from a file on a drive that does not answer
    * verify it is *Can't check*, not an orphan, with the reason the drive does not answer
    """
    rehuco_id = folders.add_cache()
    folders.remember(rehuco_id, folders.elsewhere / "away.rehuco")
    mocker.patch("rehuco_agent.rehuco.catalog_caches.presence_of", return_value=Presence.OFFLINE)

    entry = folders.entry(rehuco_id)

    assert (entry.status, entry.status.is_orphan) == (CacheStatus.CANNOT_CHECK, False)
    assert entry.status_text.startswith("Can't check: ") and entry.status_text.endswith(" does not answer")


# endregion

# region Reading


def test_a_cache_is_measured_with_its_sidecars_and_its_view_state_is_noted(folders: Folders) -> None:
    """**Test steps:**

    * make a cache with its ``-wal``, ``-shm`` and view-state file, and one with the ``.rehudb`` alone
    * verify the first's size is the three database files' and the second's the ``.rehudb``'s
    * verify only the first has a view state
    """
    whole = folders.add_cache(view_state=True, sidecars=True)
    bare = folders.add_cache()

    assert folders.entry(whole).size == DATABASE_SIZE + WAL_SIZE + SHM_SIZE
    assert folders.entry(bare).size == DATABASE_SIZE
    assert (folders.entry(whole).has_view_state, folders.entry(bare).has_view_state) == (True, False)


def test_a_cache_was_last_used_when_the_newest_of_its_files_was_written(folders: Folders) -> None:
    """The view state is written on every close, so it can be newer than the database.

    **Test steps:**

    * make a cache and set its files' times, the view state's the newest
    * verify its last use is the view state's time
    """
    rehuco_id = folders.add_cache(view_state=True, sidecars=True)
    database = rehudb_path(folders.cache, rehuco_id)
    for file, stamp in (
        (database, 1_000_000_000),
        (database.with_name(database.name + SIDECAR_SUFFIXES[0]), 1_100_000_000),
        (database.with_name(database.name + SIDECAR_SUFFIXES[1]), 1_050_000_000),
        (folders.state / f"{rehuco_id}.json", 1_200_000_000),
    ):
        os.utime(file, (stamp, stamp))

    assert folders.entry(rehuco_id).last_used == 1_200_000_000


def test_the_newest_cache_is_listed_first(folders: Folders) -> None:
    """**Test steps:**

    * make three caches with their times set apart
    * verify they are listed newest first
    """
    ids = [folders.add_cache() for _ in range(3)]
    for rehuco_id, stamp in zip(ids, (1_100_000_000, 1_300_000_000, 1_200_000_000), strict=True):
        os.utime(rehudb_path(folders.cache, rehuco_id), (stamp, stamp))

    assert [entry.rehuco_id for entry in folders.caches.read()] == [ids[1], ids[2], ids[0]]


def test_a_file_that_is_no_cache_of_an_id_is_not_listed(folders: Folders) -> None:
    """**Test steps:**

    * put in the cache folder a ``.rehudb`` not named by an id, one named by an id in capitals, a ``-wal`` of a cache
      that is not there, and a cache
    * verify only the cache is listed
    """
    listed = folders.add_cache()
    (folders.cache / f"notes{REHUDB_SUFFIX}").write_bytes(b"x")
    (folders.cache / f"{str(uuid4()).upper()}{REHUDB_SUFFIX}").write_bytes(b"x")
    (folders.cache / f"{uuid4()}{REHUDB_SUFFIX}{SIDECAR_SUFFIXES[0]}").write_bytes(b"x")

    assert [entry.rehuco_id for entry in folders.caches.read()] == [listed]


def test_a_cache_folder_that_is_not_there_holds_no_caches(folders: Folders, tmp_path: Path) -> None:
    """**Test steps:**

    * read the caches of a folder that does not exist
    * verify there are none
    """
    caches = CatalogCaches(tmp_path / "never made", folders.state, folders.store)

    assert not caches.read()


def make_cache_with_an_unreachable_root(path: Path) -> None:
    """Write a real cache holding one root marked unreachable.

    :param path: the cache file.
    """
    root = mapped_root(path.parent / "away", "away")
    with CatalogCache.open(path) as cache:
        cache.reconcile_roots([root])
        cache.mark_root_unreachable(root.root_id)


def test_a_cache_counts_the_roots_it_could_not_reach_but_the_open_ones_is_not_asked(folders: Folders) -> None:
    """**Test steps:**

    * make two caches, each holding a root marked unreachable
    * read them with the second one's id as the open catalog's
    * verify the first counts one offline root and the second none
    """
    first, second = uuid4(), uuid4()
    for rehuco_id in (first, second):
        make_cache_with_an_unreachable_root(rehudb_path(folders.cache, rehuco_id))

    assert folders.entry(first, open_id=second).offline_roots == 1
    assert folders.entry(second, open_id=second).offline_roots == 0


def test_the_caches_of_this_app_are_read_from_its_folders(folders: Folders, mocker: MockerFixture) -> None:
    """**Test steps:**

    * point the app's cache and config folders at temporary ones, and make a cache with a view state
    * read ``CatalogCaches.for_this_app()``
    * verify it lists the cache and finds its view state in the ``catalogs`` folder of the config folder
    """
    config = folders.state.parent / "config"
    (config / "catalogs").mkdir(parents=True)
    mocker.patch("rehuco_agent.rehuco.catalog_caches.cache_folder", return_value=folders.cache)
    mocker.patch("rehuco_agent.rehuco.catalog_caches.config_folder", return_value=config)
    rehuco_id = folders.add_cache()
    (config / "catalogs" / f"{rehuco_id}.json").write_text("{}", encoding="utf-8")

    entries = CatalogCaches.for_this_app().read()

    assert [(entry.rehuco_id, entry.has_view_state) for entry in entries] == [(rehuco_id, True)]


# endregion

# region Removing


def unlinking_deleter() -> Mock:
    """A deleter that removes the file, so a test sees what is left, and remembers what it was asked.

    :returns: it.
    """
    deleter = Mock(spec=Deleter)
    deleter.delete.side_effect = lambda path: path.unlink()
    return deleter


def test_a_removal_takes_the_sidecars_then_the_database_then_the_view_state_when_asked(folders: Folders) -> None:
    """**Test steps:**

    * make a cache with its sidecars and view state, and remove it with the view state
    * verify the ``-wal`` and ``-shm`` went first, the ``.rehudb`` next and the view state last, and nothing is left
    """
    rehuco_id = folders.add_cache(view_state=True, sidecars=True)
    deleter = unlinking_deleter()
    database = rehudb_path(folders.cache, rehuco_id)

    folders.caches.remove(folders.entry(rehuco_id), deleter, None, view_state=True)

    assert [call.args[0] for call in deleter.delete.call_args_list] == [
        database.with_name(database.name + SIDECAR_SUFFIXES[0]),
        database.with_name(database.name + SIDECAR_SUFFIXES[1]),
        database,
        folders.state / f"{rehuco_id}.json",
    ]
    assert not list(folders.cache.iterdir()) and not list(folders.state.iterdir())


def test_a_removal_never_takes_the_bookmarks(folders: Folders) -> None:
    """Nothing but the owner removes them, whatever is ticked (#780).

    **Test steps:**

    * make a cache with view state and a bookmarks file beside it, and remove it with the view state
    * verify the bookmarks file alone is left
    """
    rehuco_id = folders.add_cache(view_state=True, sidecars=True)
    bookmarks = folders.state / default_bookmarks_path(rehuco_id).name
    bookmarks.write_text("{}", encoding="utf-8")

    folders.caches.remove(folders.entry(rehuco_id), unlinking_deleter(), None, view_state=True)

    assert not list(folders.cache.iterdir())
    assert list(folders.state.iterdir()) == [bookmarks]


def test_a_removal_keeps_the_view_state_unless_asked(folders: Folders) -> None:
    """**Test steps:**

    * make a cache with its sidecars and view state, and remove it without the view state
    * verify the three database files are gone and the view state is there
    """
    rehuco_id = folders.add_cache(view_state=True, sidecars=True)

    folders.caches.remove(folders.entry(rehuco_id), unlinking_deleter(), None, view_state=False)

    assert not list(folders.cache.iterdir())
    assert [file.name for file in folders.state.iterdir()] == [f"{rehuco_id}.json"]


def test_a_removal_skips_the_files_a_cache_does_not_have(folders: Folders) -> None:
    """**Test steps:**

    * make a cache with the ``.rehudb`` alone and remove it, asking for a view state it has none of
    * verify the deleter was asked for the ``.rehudb`` only
    """
    rehuco_id = folders.add_cache()
    deleter = unlinking_deleter()

    folders.caches.remove(folders.entry(rehuco_id), deleter, None, view_state=True)

    deleter.delete.assert_called_once_with(rehudb_path(folders.cache, rehuco_id))


def test_the_open_catalogs_cache_is_not_removed(folders: Folders) -> None:
    """The rule is the caches', not the page's: whoever asks, the open catalog's cache stays.

    **Test steps:**

    * make a cache and remove it naming its id as the open catalog's
    * verify the removal is refused and nothing was deleted
    """
    rehuco_id = folders.add_cache(view_state=True, sidecars=True)
    deleter = unlinking_deleter()
    entry = folders.entry(rehuco_id)

    with raises(ValueError, match="open catalog"):
        folders.caches.remove(entry, deleter, rehuco_id, view_state=True)

    deleter.delete.assert_not_called()
    assert len(list(folders.cache.iterdir())) == 3


def test_a_file_that_cannot_be_removed_stops_its_cache_and_leaves_the_rest(folders: Folders) -> None:
    """A ``-wal`` must not be left beside a removed ``.rehudb``, and the view state is not taken from a cache that was
    not.

    **Test steps:**

    * make a cache with its sidecars and view state, and a deleter refusing the ``.rehudb``
    * remove it with the view state
    * verify the refusal is raised, the sidecars are gone, and the ``.rehudb`` and the view state are there
    """
    rehuco_id = folders.add_cache(view_state=True, sidecars=True)
    database = rehudb_path(folders.cache, rehuco_id)
    deleter = Mock(spec=Deleter)

    def refuse_the_database(path: Path) -> None:
        if path == database:
            raise PermissionError("in use")
        path.unlink()

    deleter.delete.side_effect = refuse_the_database

    with raises(PermissionError):
        folders.caches.remove(folders.entry(rehuco_id), deleter, None, view_state=True)

    assert [file.name for file in folders.cache.iterdir()] == [database.name]
    assert [file.name for file in folders.state.iterdir()] == [f"{rehuco_id}.json"]


# endregion


def test_a_file_of_a_cache_that_cannot_be_looked_at_is_left_out_of_its_size(
    folders: Folders, mocker: MockerFixture
) -> None:
    """**Test steps:**

    * make a cache with its sidecars, and have the look at its ``-wal`` refused
    * verify the cache is still listed, its size the ``.rehudb``'s and the ``-shm``'s
    """
    rehuco_id = folders.add_cache(sidecars=True)
    database = rehudb_path(folders.cache, rehuco_id)
    wal = database.with_name(database.name + SIDECAR_SUFFIXES[0])

    def stat(path: Path, **kwargs: bool) -> os.stat_result:
        if path == wal:
            raise PermissionError("denied")
        return REAL_PATH_STAT(path, **kwargs)

    mocker.patch.object(Path, "stat", stat)

    assert folders.entry(rehuco_id).size == DATABASE_SIZE + SHM_SIZE


def test_the_path_an_id_was_opened_from_is_read_from_its_state_file(tmp_path: Path, mocker: MockerFixture) -> None:
    """The record #730 keeps is a file: the caches are told apart from real state files, not only a store in memory.

    **Test steps:**

    * point the app's config folder at a temporary one, and have the real store remember a path for one of two caches
    * read the caches through the real store
    * verify the one with a state file naming a deleted catalog is *file gone* with a view state, and the other *not
      recorded* with none
    """
    cache, config = tmp_path / "cache", tmp_path / "config"
    cache.mkdir()
    mocker.patch("rehuco_agent.settings.catalog_state_store.config_folder", return_value=config)
    store = CatalogStateStore()
    recorded, unrecorded = uuid4(), uuid4()
    for rehuco_id in (recorded, unrecorded):
        rehudb_path(cache, rehuco_id).write_bytes(b"d")
    store.remember_path(recorded, tmp_path / "deleted.rehuco")

    entries = {entry.rehuco_id: entry for entry in CatalogCaches(cache, config / CATALOG_STATE_FOLDER, store).read()}

    assert (entries[recorded].status, entries[recorded].has_view_state) == (CacheStatus.FILE_GONE, True)
    assert entries[recorded].rehuco_path == tmp_path / "deleted.rehuco"
    assert (entries[unrecorded].status, entries[unrecorded].has_view_state) == (CacheStatus.NOT_RECORDED, False)
