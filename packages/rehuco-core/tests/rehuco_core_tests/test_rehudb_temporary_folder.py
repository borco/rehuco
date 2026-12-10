"""Tests for the cache passing a root's temporary folder over (#735): a staged copy in it is never a record, so no
lookup places a path there, a rename into it drops the rows and one out of it carries none in.

Split from :mod:`test_rehudb`, whose cache, over a shared-cache in-memory database, and whose fixtures are imported by
name.
"""

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from pytest import mark, param
from pytest_mock import MockerFixture
from rehuco_core import CatalogCache, CatalogRoot, MappedRoot, TemporaryFolderNaming
from rehuco_core.migrations.rehudb import CHAIN, CURRENT_VERSION

from rehuco_core_tests.mapped_roots import mapped
from rehuco_core_tests.test_rehudb import (  # noqa: F401  # pylint: disable=unused-import
    CACHE_PATH,
    TUTORIALS,
    MemoryDatabase,
    fixture_cache,
    fixture_database,
    fixture_filled,
    fixture_memory,
    ids,
    record,
    two_roots,
)


def test_reconciling_records_each_roots_temporary_folder(cache: CatalogCache) -> None:
    """The name a root's catalog was mapped with is the cache's, and changes with it.

    **Test steps:**

    * reconcile two roots, the second naming its temporary folder ``Staging``
    * verify each root's name and folder, as the cache reads them back
    * reconcile again with the first's name changed
    * verify the cache follows
    """
    rehuco, first, second = two_roots()

    cache.reconcile_roots([first, replace(second, temporary_folder="Staging")])

    assert [(root.temporary_folder, root.temporary_path) for root in cache.roots()] == [
        ("__TMP", TUTORIALS / "__TMP"),
        ("Staging", Path("E:/packs/Staging")),
    ]

    cache.reconcile_roots([replace(root, temporary_folder="Moving") for root in mapped(rehuco)])

    assert [root.temporary_folder for root in cache.roots()] == ["Moving", "Moving"]


def test_no_path_in_a_temporary_folder_is_located(filled: tuple[CatalogCache, MappedRoot, MappedRoot]) -> None:
    """A path in a root's temporary folder is under no root, its case folded; a folder merely named alike, deeper or
    longer, is the root's as ever.

    **Test steps:**

    * locate a staged copy's record, spelled in another case, and the folder itself
    * locate a record in a folder named longer, and one in a folder of the name deeper down
    * verify the first two are under no root and the last two under the first root
    """
    cache, first, _ = filled

    assert cache.locate(TUTORIALS / "__tmp/Blender Basics_3f9a/info.rehu") is None
    assert cache.locate(TUTORIALS / "__TMP") is None
    longer = cache.locate(TUTORIALS / "__TMP2/info.rehu")
    deeper = cache.locate(TUTORIALS / "blender/__TMP/info.rehu")
    assert longer is not None and deeper is not None
    assert (longer.root.root_id, longer.relative) == (first.root_id, "__TMP2/info.rehu")
    assert (deeper.root.root_id, deeper.relative) == (first.root_id, "blender/__TMP/info.rehu")


def test_a_record_upserted_or_removed_in_a_temporary_folder_changes_nothing(
    filled: tuple[CatalogCache, MappedRoot, MappedRoot],
) -> None:
    """A save, a verify or a notifier's event in the temporary folder finds no root to write to.

    **Test steps:**

    * scan one record into the first root
    * remove the same relative path, but under the temporary folder
    * verify nothing was removed
    """
    cache, first, _ = filled
    cache.apply_root_scan(first.root_id, [record("kept.rehu")])

    assert not cache.remove(TUTORIALS / "__TMP/kept.rehu")
    assert list(ids(cache)) == ["kept.rehu"]


def test_a_rename_into_a_temporary_folder_drops_the_rows_and_one_out_of_it_carries_none(
    filled: tuple[CatalogCache, MappedRoot, MappedRoot],
) -> None:
    """The staged path is never a record's: a rename into it drops the rows, as a move out of every root does, and a
    rename out of it has nothing to carry (#735).

    **Test steps:**

    * scan two records into the first root
    * rename one into the temporary folder, then rename a staged folder out of it
    * verify the first rename dropped its row, the second changed nothing, and the other row stayed
    """
    cache, first, _ = filled
    cache.apply_root_scan(first.root_id, [record("course/info.rehu"), record("kept/info.rehu")])

    assert cache.apply_relocation([(TUTORIALS / "course", TUTORIALS / "__TMP/course_3f9a")]) == 1
    assert cache.apply_relocation([(TUTORIALS / "__TMP/other_77aa", TUTORIALS / "other")]) == 0
    assert list(ids(cache)) == ["kept/info.rehu"]


def test_a_version_14_cache_upgrades_with_its_roots_passing_the_default_temporary_folder_over(
    memory: Callable[[], MemoryDatabase], mocker: MockerFixture
) -> None:
    """The version-15 step adds the temporary folder column (#735): a root from before it has no name recorded, and
    passes the default folder over until its catalog is next reconciled.

    **Test steps:**

    * build a version-14 cache holding one root
    * reopen it with the full chain
    * verify the stamp is current, the root has no name recorded and the default folder stands in
    * verify a path in ``__TMP`` is under no root, in any case, and one beside it is under the root
    """
    database = memory()
    mocker.patch("rehuco_core.rehudb.sqlite3.connect", side_effect=database.connect)
    mocker.patch.object(Path, "mkdir", autospec=True)
    rehuco, first, _ = two_roots()
    with CatalogCache.open(CACHE_PATH, chain=CHAIN[:14]):
        database.insert_roots(mapped(rehuco)[:1])

    with CatalogCache.open(CACHE_PATH) as upgraded:
        assert upgraded.schema_version == CURRENT_VERSION
        assert [(root.root_id, root.temporary_folder, root.temporary_path) for root in upgraded.roots()] == [
            (first.root_id, None, TUTORIALS / "__TMP")
        ]
        assert upgraded.locate(TUTORIALS / "__TMP/info.rehu") is None
        assert upgraded.locate(TUTORIALS / "__tmp/copy_3f9a/info.rehu") is None
        beside = upgraded.locate(TUTORIALS / "course/info.rehu")
        assert beside is not None and beside.relative == "course/info.rehu"


@mark.parametrize(
    ("recorded", "settings_default", "name"),
    [
        param("Staging", "Holding", "Staging", id="recorded"),
        param(None, "Holding", "Holding", id="settings-default"),
        param(None, None, "__TMP", id="app-default"),
        param(None, "a/b", "__TMP", id="settings-default-names-no-folder"),
        param("a/b", "Holding", "Holding", id="recorded-names-no-folder"),
    ],
)
def test_a_root_row_with_no_usable_name_passes_the_default_folder_over(
    mocker: MockerFixture, recorded: str | None, settings_default: str | None, name: str
) -> None:
    """A row's temporary folder is the name recorded; with none, or one that cannot name a folder, the Settings
    default the app lent, then the app's own (#735).

    **Test steps:**

    * lend the Settings default, when there is one, and build a root row with the recorded name
    * verify the row's name and folder
    * verify a path in that folder holds no record, in any case, and one in a folder of another name does
    """
    naming = mocker.patch("rehuco_core.rehudb.DEFAULT_TEMPORARY_FOLDER_NAMING", TemporaryFolderNaming())
    naming.install(None if settings_default is None else lambda: settings_default)
    row = CatalogRoot(uuid4(), "tutorials", TUTORIALS, 0, False, None, None, temporary_folder=recorded)

    assert (row.temporary_folder, row.temporary_name, row.temporary_path) == (recorded, name, TUTORIALS / name)
    assert row.holds_no_record(f"{name.lower()}/copy_3f9a/info.rehu")
    assert row.holds_no_record(name)
    assert not row.holds_no_record(f"{name}2/info.rehu")
    assert not row.holds_no_record(f"course/{name}/info.rehu")


def test_a_row_with_no_recorded_name_is_located_past_the_settings_default(
    filled: tuple[CatalogCache, MappedRoot, MappedRoot], database: MemoryDatabase, mocker: MockerFixture
) -> None:
    """A lookup passes over the folder the Settings default names for a root none is recorded for, and no longer the
    app's own (#735).

    **Test steps:**

    * blank the name recorded for every root, and lend ``Holding`` as the Settings default
    * locate a path in ``Holding`` and one in ``__TMP``
    * verify the first is under no root and the second under the first root
    """
    cache, first, _ = filled
    database.keeper.execute("UPDATE roots SET temporary_folder = NULL")
    naming = mocker.patch("rehuco_core.rehudb.DEFAULT_TEMPORARY_FOLDER_NAMING", TemporaryFolderNaming())
    naming.install(lambda: "Holding")

    assert cache.locate(TUTORIALS / "Holding/copy_3f9a/info.rehu") is None
    located = cache.locate(TUTORIALS / "__TMP/info.rehu")
    assert located is not None
    assert (located.root.root_id, located.relative) == (first.root_id, "__TMP/info.rehu")
