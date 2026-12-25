"""Tests for when each user last watched a tutorial, in the catalog cache (#794): filled by a scan and by a check of
single records, and read back as one query.

The cache is :mod:`test_rehudb`'s, over an in-memory database, and the tree :mod:`test_rehudb_scan`'s, declared; the
sidecars beside its records are declared here (:class:`FakeSidecars`). No disk is touched.
"""

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Final

from pytest import fixture, mark, param
from pytest_mock import MockerFixture
from rehuco_core import (
    LAST_WATCHED_KEY,
    CatalogCache,
    CatalogRecordUpdater,
    CatalogRootScan,
    LastWatched,
    MappedRoot,
    RecordsChecked,
    RenameCoordinator,
    RootScanResult,
    check_records,
)
from rehuco_core.user_sidecars import UserSidecar, UserSidecarError

from rehuco_core_tests.fake_directories import FakeDirEntry
from rehuco_core_tests.mapped_roots import location_at, mapped, new_catalog
from rehuco_core_tests.test_rehudb import (  # noqa: F401  # pylint: disable=unused-import
    MemoryDatabase,
    fixture_cache,
    fixture_database,
    fixture_filled,
    fixture_memory,
    record,
    upgraded_one_record,
)
from rehuco_core_tests.test_rehudb_scan import (  # noqa: F401  # pylint: disable=unused-import
    ROOT,
    FakeTree,
    fixture_tree,
    payload,
    read_paths,
)

MORNING: Final = "2026-10-12T08:00:00Z"
NOON: Final = "2026-10-12T12:00:00Z"
EVENING: Final = "2026-10-12T20:00:00Z"

COURSE: Final = "course/info.rehu"


class FakeSidecars:
    """The per-user sidecars beside a :class:`FakeTree`'s records, at every seam they are read through.

    :param mocker: pytest-mock fixture.
    :param tree: the tree they are in, whose listing the scan reads.
    """

    def __init__(self, mocker: MockerFixture, tree: FakeTree) -> None:
        self.__tree: Final = tree
        self.__contents: Final[dict[Path, object]] = {}
        self.__mtimes: Final[dict[Path, int]] = {}
        self.read: Final[list[str]] = []
        """The name of every sidecar opened, in order."""
        self.listed: Final[list[Path]] = []
        """Every folder listed for a check of single records, in order."""
        self.unlistable = False
        mocker.patch("rehuco_core.rehudb_last_watched.os", SimpleNamespace(listdir=self.__listdir, stat=self.__stat))
        mocker.patch("rehuco_core.rehudb_last_watched.read_user_sidecar", side_effect=self.__read)

    def write(self, name: str, last_watched: object) -> None:
        """Declare a sidecar, or write one again: its modification time moves on.

        :param name: relative to :data:`ROOT`.
        :param last_watched: what it holds as the time; ``None`` for a sidecar with none, an exception to raise it as
            the sidecar is opened.
        """
        path = ROOT / name
        if path not in self.__contents:
            self.__tree.listing.setdefault(path.parent, []).append(FakeDirEntry(path.name))
        self.__contents[path] = last_watched
        self.__mtimes[path] = self.__mtimes.get(path, 0) + 1

    def repair(self, name: str, last_watched: object) -> None:
        """Make a sidecar readable without a trace in its modification time, as a sharing violation ends."""
        self.__contents[ROOT / name] = last_watched

    def delete(self, name: str, *, still_listed: bool = False) -> None:
        """Delete a sidecar.

        :param name: relative to :data:`ROOT`.
        :param still_listed: whether its folder was listed just before.
        """
        path = ROOT / name
        del self.__contents[path]
        if not still_listed:
            listing = self.__tree.listing[path.parent]
            listing[:] = [entry for entry in listing if entry.name != path.name]

    def __listdir(self, folder: Path) -> list[str]:
        self.listed.append(folder)
        if self.unlistable:
            raise PermissionError(folder)
        return [entry.name for entry in self.__tree.listing[folder]]

    def __stat(self, path: Path) -> SimpleNamespace:
        if path not in self.__contents:
            raise FileNotFoundError(path)
        return SimpleNamespace(st_mtime_ns=self.__mtimes[path], st_size=10)

    def __read(self, path: Path, slug: str) -> UserSidecar:
        self.read.append(path.name)
        content = self.__contents[path]
        if isinstance(content, Exception):
            raise content
        block: dict[str, Any] = {} if content is None else {LAST_WATCHED_KEY: content}
        return UserSidecar(path.name, slug, {"tutorial": block}, "")


@fixture(name="sidecars")
def fixture_sidecars(mocker: MockerFixture, tree: FakeTree) -> FakeSidecars:
    """A tree with one tutorial, :data:`COURSE`, and no sidecar yet.

    :param mocker: pytest-mock fixture.
    :param tree: the tree.
    :returns: the sidecars.
    """
    tree.directory("course")
    tree.file(COURSE, payload("Course", type="tutorial"))
    return FakeSidecars(mocker, tree)


@fixture(name="library")
def fixture_library(cache: CatalogCache) -> MappedRoot:
    """The root at :data:`ROOT`, in the cache and never scanned.

    :param cache: the cache.
    :returns: the root.
    """
    rehuco = new_catalog()
    rehuco.add_root(location_at(ROOT))
    (root,) = mapped(rehuco)
    cache.reconcile_roots((root,))
    return root


def scan_into(cache: CatalogCache, root: MappedRoot) -> RootScanResult:
    """Scan :data:`ROOT` with what the cache knows, and apply it, as the scan job does.

    :param cache: the cache.
    :param root: the root.
    :returns: what the scan found.
    """
    result = CatalogRootScan(ROOT, known=cache.signatures(root.root_id), coordinator=RenameCoordinator()).scan()
    assert cache.apply_root_scan(
        root.root_id, result.records, unchanged=result.unchanged, last_watched=result.last_watched
    )
    return result


def check(cache: CatalogCache, *names: str) -> tuple[CatalogRecordUpdater, RecordsChecked]:
    """Check records against the disk, as a notified change of them does, writing nothing yet.

    :param cache: the cache.
    :param names: the records, relative to :data:`ROOT`.
    :returns: the updater to apply it with, and what the check found.
    """
    updater = CatalogRecordUpdater(cache, coordinator=RenameCoordinator())
    return updater, check_records(updater.plan([ROOT / name for name in names]), RenameCoordinator())


def watched(cache: CatalogCache, username: str, limit: int = 10) -> list[tuple[str, str]]:
    """The tutorials a user watched last, as ``(root-relative path, time)``."""
    return [(found.row.record.path, found.last_watched) for found in cache.last_watched(username, limit)]


# region Scanning


def test_a_scan_keeps_when_each_user_last_watched(
    cache: CatalogCache, library: MappedRoot, sidecars: FakeSidecars
) -> None:
    """Each user has a time of their own, and a user whose sidecar holds none has never watched the tutorial.

    **Test steps:**

    * scan a tutorial with the sidecars of three users, one of them with no time
    * verify the two others each find it at their own time, by the name their sidecar is a slug of
    """
    sidecars.write("course/info.user-ana_maria.rehuser", MORNING)
    sidecars.write("course/info.user-bob.rehuser", NOON)
    sidecars.write("course/info.user-carol.rehuser", None)

    scan_into(cache, library)

    assert watched(cache, "Ana Maria") == [(COURSE, MORNING)]
    assert watched(cache, "bob") == [(COURSE, NOON)]
    assert not watched(cache, "carol")


def test_a_rescan_reads_the_sidecars_that_changed_and_not_their_record(
    cache: CatalogCache, library: MappedRoot, sidecars: FakeSidecars, tree: FakeTree
) -> None:
    """A player writes to the sidecar alone, so the record is unchanged and its sidecars are not.

    **Test steps:**

    * scan a tutorial, scan again, and verify nothing was opened the second time
    * write the sidecar again; rescan and verify the time follows, with the record still not opened
    """
    sidecars.write("course/info.user-bob.rehuser", MORNING)
    scan_into(cache, library)
    records_read = len(read_paths(tree))
    sidecars.read.clear()

    assert not scan_into(cache, library).last_watched
    assert not sidecars.read

    sidecars.write("course/info.user-bob.rehuser", NOON)
    assert scan_into(cache, library).unchanged == (COURSE,)
    assert watched(cache, "bob") == [(COURSE, NOON)]
    assert len(read_paths(tree)) == records_read


def test_a_record_read_again_keeps_the_times_of_its_unchanged_sidecars(
    cache: CatalogCache, library: MappedRoot, sidecars: FakeSidecars, tree: FakeTree
) -> None:
    """An edit of the ``.rehu`` rewrites its row, and nobody has watched it any less."""
    sidecars.write("course/info.user-bob.rehuser", MORNING)
    scan_into(cache, library)

    tree.mtimes[ROOT / COURSE] = 2_000
    result = scan_into(cache, library)

    assert [found.path for found in result.records] == [COURSE]
    assert watched(cache, "bob") == [(COURSE, MORNING)]


def test_a_deleted_sidecar_takes_its_users_time_with_it(
    cache: CatalogCache, library: MappedRoot, sidecars: FakeSidecars
) -> None:
    """The last one deleted leaves none to read, which is a change too."""
    sidecars.write("course/info.user-bob.rehuser", MORNING)
    scan_into(cache, library)

    sidecars.delete("course/info.user-bob.rehuser")
    scan_into(cache, library)

    assert not watched(cache, "bob")


@mark.parametrize("error", [UserSidecarError("damaged"), PermissionError("in use")], ids=["damaged", "locked"])
def test_a_sidecar_that_cannot_be_read_costs_its_own_user_and_is_tried_again(
    cache: CatalogCache, library: MappedRoot, sidecars: FakeSidecars, error: Exception
) -> None:
    """**Test steps:**

    * scan a tutorial with one sidecar that will not read; verify the other user's time is there
    * make it readable with its time and size as they were; rescan and verify it was read this time
    """
    sidecars.write("course/info.user-ana.rehuser", error)
    sidecars.write("course/info.user-bob.rehuser", NOON)
    scan_into(cache, library)
    assert not watched(cache, "ana")
    assert watched(cache, "bob") == [(COURSE, NOON)]

    sidecars.repair("course/info.user-ana.rehuser", MORNING)
    scan_into(cache, library)

    assert watched(cache, "ana") == [(COURSE, MORNING)]


def test_a_sidecar_gone_since_its_folder_was_listed_leaves_the_row_as_it_was(
    cache: CatalogCache, library: MappedRoot, sidecars: FakeSidecars
) -> None:
    """Its record is being renamed or its state changed: the next look settles it."""
    sidecars.write("course/info.user-bob.rehuser", MORNING)
    scan_into(cache, library)

    sidecars.delete("course/info.user-bob.rehuser", still_listed=True)
    assert not scan_into(cache, library).last_watched

    assert watched(cache, "bob") == [(COURSE, MORNING)]


def test_a_sidecar_gone_as_it_is_opened_leaves_the_row_as_it_was(
    cache: CatalogCache, library: MappedRoot, sidecars: FakeSidecars
) -> None:
    """Gone is not unreadable: its user has not lost their time, only the look was too early."""
    sidecars.write("course/info.user-bob.rehuser", MORNING)
    scan_into(cache, library)

    sidecars.write("course/info.user-bob.rehuser", FileNotFoundError("moved"))
    assert not scan_into(cache, library).last_watched

    assert watched(cache, "bob") == [(COURSE, MORNING)]


@mark.parametrize(
    ("stored", "expected"),
    [
        param("2026-10-12T10:00:00+02:00", [(COURSE, MORNING)], id="an offset, taken to UTC"),
        param("yesterday", [], id="no time"),
        param(5, [], id="no text"),
        param("9999-12-31T23:59:59-10:00", [], id="past the calendar in UTC"),
    ],
)
def test_a_stored_time_is_read_as_utc_or_as_never_watched(
    cache: CatalogCache, library: MappedRoot, sidecars: FakeSidecars, stored: object, expected: list[tuple[str, str]]
) -> None:
    """A hand-edited sidecar may hold anything; the order is by text, so every time kept is spelled alike."""
    sidecars.write("course/info.user-bob.rehuser", stored)

    scan_into(cache, library)

    assert watched(cache, "bob") == expected


# endregion

# region Checking single records


def test_a_players_write_is_found_by_a_check_as_no_change_of_the_record(
    cache: CatalogCache, library: MappedRoot, sidecars: FakeSidecars, tree: FakeTree
) -> None:
    """What the notifier reports after a player's write: the time is kept, the record is not read, and nothing says its
    row changed.

    **Test steps:**

    * scan a tutorial, then write its sidecar again
    * check the record; verify the one finding is about its sidecars, and the ``.rehu`` was not opened
    * apply it and verify the query has the new time, and a further check finds nothing
    """
    sidecars.write("course/info.user-bob.rehuser", MORNING)
    scan_into(cache, library)
    records_read = len(read_paths(tree))
    sidecars.write("course/info.user-bob.rehuser", NOON)

    updater, checked = check(cache, COURSE)
    assert not checked.findings
    assert [finding.watched.users for finding in checked.last_watched] == [(("bob", NOON),)]
    updater.apply_last_watched(checked.last_watched)

    assert watched(cache, "bob") == [(COURSE, NOON)]
    assert len(read_paths(tree)) == records_read
    assert not check(cache, COURSE)[1].last_watched


def test_verifying_a_record_keeps_the_time_and_says_the_record_is_as_it_was(
    cache: CatalogCache, library: MappedRoot, sidecars: FakeSidecars
) -> None:
    """The one-record form of the same."""
    scan_into(cache, library)
    sidecars.write("course/info.user-bob.rehuser", NOON)

    assert not CatalogRecordUpdater(cache, coordinator=RenameCoordinator()).verify(ROOT / COURSE)

    assert watched(cache, "bob") == [(COURSE, NOON)]


def test_a_record_new_to_the_cache_gets_its_times_with_its_row(
    cache: CatalogCache, library: MappedRoot, sidecars: FakeSidecars, mocker: MockerFixture
) -> None:
    """The record is written first, so its times have a row to go on."""
    del library
    mocker.patch.object(Path, "is_file", autospec=True, return_value=True)
    sidecars.write("course/info.user-bob.rehuser", NOON)

    updater, checked = check(cache, COURSE)
    updater.apply(checked.findings)
    updater.apply_last_watched(checked.last_watched)

    assert watched(cache, "bob") == [(COURSE, NOON)]


def test_a_finding_about_sidecars_read_again_meanwhile_is_dropped(
    cache: CatalogCache, library: MappedRoot, sidecars: FakeSidecars
) -> None:
    """**Test steps:**

    * check a record whose sidecar changed, and hold the answer
    * write the sidecar once more and scan, then apply the held answer
    * verify the scan's time stands
    """
    scan_into(cache, library)
    sidecars.write("course/info.user-bob.rehuser", MORNING)
    updater, checked = check(cache, COURSE)
    sidecars.write("course/info.user-bob.rehuser", NOON)
    scan_into(cache, library)

    updater.apply_last_watched(checked.last_watched)

    assert watched(cache, "bob") == [(COURSE, NOON)]


def test_a_finding_about_a_record_removed_meanwhile_is_dropped(
    cache: CatalogCache, library: MappedRoot, sidecars: FakeSidecars
) -> None:
    """Its row is gone, and nothing brings it back."""
    scan_into(cache, library)
    sidecars.write("course/info.user-bob.rehuser", MORNING)
    updater, checked = check(cache, COURSE)
    cache.remove(ROOT / COURSE)

    updater.apply_last_watched(checked.last_watched)

    assert not cache.rows()
    assert not cache.write_last_watched(library.root_id, COURSE, LastWatched("bob:1:1", (("bob", MORNING),)))


def test_a_folder_of_many_records_is_listed_once_per_check(
    cache: CatalogCache, library: MappedRoot, sidecars: FakeSidecars, tree: FakeTree
) -> None:
    """A flat folder of thousands would otherwise be listed thousands of times over."""
    del library
    names = [f"course/{stem}.rehu" for stem in "abc"]
    for name in names:
        tree.file(name, payload(type="tutorial"))
    sidecars.write("course/b.user-bob.rehuser", NOON)

    _, checked = check(cache, *names)

    assert sidecars.listed == [ROOT / "course"]
    assert [finding.check.path for finding in checked.last_watched] == [ROOT / "course/b.rehu"]


def test_a_folder_that_does_not_list_leaves_the_row_as_it_was(
    cache: CatalogCache, library: MappedRoot, sidecars: FakeSidecars
) -> None:
    """It says nothing about its sidecars, least of all that there are none."""
    sidecars.write("course/info.user-bob.rehuser", MORNING)
    scan_into(cache, library)
    sidecars.unlistable = True

    assert not check(cache, COURSE)[1].last_watched


# endregion

# region The query


@fixture(name="watching")
def fixture_watching(
    filled: tuple[CatalogCache, MappedRoot, MappedRoot],
) -> tuple[CatalogCache, MappedRoot, MappedRoot]:
    """Two roots with what ``bob`` watched: three tutorials in the first and one in the second, and in the first an
    asset and a tutorial that cannot be read, watched last of all.

    :param filled: the cache and its two roots.
    :returns: them.
    """
    cache, first, second = filled
    times = {"a.rehu": MORNING, "b.rehu": EVENING, "c.rehu": NOON, "asset.rehu": "2027-01-01T00:00:00Z"}
    times["broken.rehu"] = "2027-01-02T00:00:00Z"
    cache.apply_root_scan(
        first.root_id,
        [
            *(record(path, type="tutorial") for path in ("a.rehu", "b.rehu", "c.rehu")),
            record("asset.rehu", type="asset"),
            record("broken.rehu", type="tutorial", error="damaged"),
        ],
        last_watched={path: LastWatched(path, (("bob", time),)) for path, time in times.items()},
    )
    cache.apply_root_scan(
        second.root_id,
        [record("p.rehu", type="tutorial"), record("q.rehu", type="tutorial")],
        last_watched={
            "p.rehu": LastWatched("p", (("ana", NOON), ("bob", "2026-10-12T13:00:00Z"))),
            "q.rehu": LastWatched("q", (("ana", EVENING),)),
        },
    )
    return cache, first, second


def test_the_tutorials_a_user_watched_last_come_the_most_recent_first(
    watching: tuple[CatalogCache, MappedRoot, MappedRoot],
) -> None:
    """Each user has their own, over every root; a record of another type and one that cannot be read are left out."""
    cache, _, _ = watching

    assert [path for path, _ in watched(cache, "bob")] == ["b.rehu", "p.rehu", "c.rehu", "a.rehu"]
    assert watched(cache, "ana") == [("q.rehu", EVENING), ("p.rehu", NOON)]


def test_the_limit_counts_only_what_is_listed(watching: tuple[CatalogCache, MappedRoot, MappedRoot]) -> None:
    """The records left out, and those of a root not asked for, take no place: both are newer than what is listed."""
    cache, first, second = watching

    assert [path for path, _ in watched(cache, "bob", 2)] == ["b.rehu", "p.rehu"]
    assert [found.row.record.path for found in cache.last_watched("bob", 2, [first.root_id])] == ["b.rehu", "c.rehu"]
    assert [found.row.record.path for found in cache.last_watched("bob", 1, [second.root_id])] == ["p.rehu"]
    assert not cache.last_watched("bob", 2, [])


@mark.parametrize("username", ["nobody", "!!!", ""], ids=["never watched", "no slug", "empty"])
def test_a_user_with_no_sidecar_has_watched_nothing(
    watching: tuple[CatalogCache, MappedRoot, MappedRoot], username: str
) -> None:
    """A name that can name no sidecar is no error, only a user with none."""
    assert not watching[0].last_watched(username, 10)


def test_a_renamed_record_keeps_its_times_and_a_removed_one_takes_them_along(
    database: MemoryDatabase, watching: tuple[CatalogCache, MappedRoot, MappedRoot]
) -> None:
    """**Test steps:**

    * rename one tutorial and remove another
    * verify the first is listed under its new path, and the table holds nothing of the second
    """
    cache, first, _ = watching
    held = database.scalar("SELECT count(*) FROM resource_last_watched")
    assert isinstance(held, int)

    cache.apply_relocation([(first.path / "b.rehu", first.path / "moved.rehu")])
    cache.remove(first.path / "c.rehu")

    assert [path for path, _ in watched(cache, "bob")] == ["moved.rehu", "p.rehu", "a.rehu"]
    assert database.scalar("SELECT count(*) FROM resource_last_watched") == held - 1


# endregion


def test_a_version_16_cache_upgrades_without_its_records_going_stale(
    memory: Callable[[], MemoryDatabase], mocker: MockerFixture
) -> None:
    """No record has to be read again: a row that says nothing of its sidecars already differs from any there are."""
    row = upgraded_one_record(memory, mocker, 16)

    assert (row.record.title, row.record.mtime_ns, row.record.size) == ("T", 42, 7)
