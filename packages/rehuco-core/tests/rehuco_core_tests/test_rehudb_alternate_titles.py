"""Tests for the alternate titles the catalog cache keeps (#756, [[field-schema#sources]]): every source's title but the
primary's, stored beside its row and searched as the title is.

The cache is :mod:`test_rehudb`'s, over a shared-cache in-memory database; its fixtures are imported by name.
:mod:`test_catalog_snapshot` holds the contract that the in-memory matcher answers the same.
"""

from collections.abc import Callable

from pytest import fixture
from pytest_mock import MockerFixture
from rehuco_core import CatalogCache, CatalogQuery, CatalogTextField

from rehuco_core_tests.mapped_roots import mapped
from rehuco_core_tests.test_rehudb import (  # noqa: F401  # pylint: disable=unused-import
    CACHE_PATH,
    MemoryDatabase,
    fixture_cache,
    fixture_database,
    fixture_memory,
    record,
    two_roots,
    upgraded_one_record,
)


@fixture(name="shelf")
def fixture_shelf(cache: CatalogCache) -> CatalogCache:
    """A cache holding three resources: one sold under two other names, one by an author named like them, and one
    with neither.

    :param cache: the cache to fill.
    :returns: it, filled.
    """
    rehuco, first, _ = two_roots()
    cache.reconcile_roots(mapped(rehuco))
    cache.apply_root_scan(
        first.root_id,
        [
            record("a/info.rehu", title="Sketching", alternate_titles=("Drawing Birds", "Café Owls")),
            record("b/info.rehu", title="Painting", authors=("Ann Barnowl",)),
            record("c/info.rehu", title="Inking"),
        ],
    )
    return cache


def titles(cache: CatalogCache, query: CatalogQuery) -> list[str]:
    """The titles of the rows ``query`` reads, in their order."""
    return [row.record.title for row in cache.rows(query)]


def test_alternate_titles_round_trip_in_order(shelf: CatalogCache) -> None:
    """A row reads back its alternate titles as written, in their order, beside a primary title that stays its own.

    **Test steps:**

    * read every row
    * verify the first carries both alternates in order and the others none
    """
    assert [(row.record.title, row.record.alternate_titles) for row in shelf.rows()] == [
        ("Sketching", ("Drawing Birds", "Café Owls")),
        ("Painting", ()),
        ("Inking", ()),
    ]


def test_a_term_finds_a_record_by_part_of_an_alternate_title(shelf: CatalogCache) -> None:
    """A term held only by an alternate title finds the record, in any case and unaccented, as the title would.

    **Test steps:**

    * read a word of each alternate title, in capitals, and one unaccented
    * verify each finds the record sold under it
    """
    assert titles(shelf, CatalogQuery(("BIRDS",))) == ["Sketching"]
    assert titles(shelf, CatalogQuery(("cafe",))) == ["Sketching"]


def test_titles_scope_looks_in_alternate_titles_and_no_other_does(shelf: CatalogCache) -> None:
    """``in:title`` takes in the alternates; a place that is no title does not, though a name there holds the term.

    **Test steps:**

    * read ``owl`` everywhere, kept to titles, and kept to authors
    * verify every place finds what holds it there: both by default, the alternate title alone, the author alone
    """
    assert titles(shelf, CatalogQuery(("owl",))) == ["Sketching", "Painting"]
    assert titles(shelf, CatalogQuery(("owl",), scope=frozenset({CatalogTextField.TITLE}))) == ["Sketching"]
    assert titles(shelf, CatalogQuery(("owl",), scope=frozenset({CatalogTextField.AUTHORS}))) == ["Painting"]


def test_a_term_spanning_two_alternate_titles_finds_nothing(shelf: CatalogCache) -> None:
    """Each title is looked in alone: a term reaching from the end of one into the next is in none of them.

    **Test steps:**

    * read the end of the first alternate and the start of the second, joined by a line break
    * verify nothing is found
    """
    assert not titles(shelf, CatalogQuery(("birds\ncafé",)))


def test_a_rescan_replaces_the_alternate_titles(shelf: CatalogCache, database: MemoryDatabase) -> None:
    """A record read again keeps only the alternates it holds now.

    **Test steps:**

    * scan the first record again with one other alternate
    * verify the old ones are gone from its row, the table and a search, and the new one is found
    """
    (first,) = (root for root in shelf.roots() if root.label == "tutorials")

    shelf.upsert_record(first.root_id, record("a/info.rehu", title="Sketching", alternate_titles=("Ravens",)))

    assert shelf.rows()[0].record.alternate_titles == ("Ravens",)
    assert database.scalar("SELECT count(*) FROM alternate_titles") == 1
    assert not titles(shelf, CatalogQuery(("birds",)))
    assert titles(shelf, CatalogQuery(("raven",))) == ["Sketching"]


def test_a_removed_root_takes_its_alternate_titles(shelf: CatalogCache, database: MemoryDatabase) -> None:
    """The alternates are owned by their row: the cascade that removes it removes them.

    **Test steps:**

    * reconcile again with no root
    * verify no row and no alternate title is left
    """
    shelf.reconcile_roots([])

    assert not shelf.rows()
    assert database.scalar("SELECT count(*) FROM alternate_titles") == 0


def test_a_cache_written_by_another_fold_refolds_its_alternate_titles(
    database: MemoryDatabase, shelf: CatalogCache
) -> None:
    """A fingerprint that is not today's has the alternates' folded column written again, as the title's is (#475).

    **Test steps:**

    * ruin every alternate's folded text and stamp the file with another fingerprint
    * reopen the cache
    * verify an unaccented search finds the record by its accented alternate again
    """
    database.keeper.execute("UPDATE alternate_titles SET folded = 'x'")
    database.keeper.execute("UPDATE cache_meta SET value = 'another fold'")
    shelf.close()

    with CatalogCache.open(CACHE_PATH) as reopened:
        assert titles(reopened, CatalogQuery(("cafe owls",))) == ["Sketching"]

    assert database.scalar("SELECT folded FROM alternate_titles WHERE position = 1") == "cafe owls"


def test_a_version_15_cache_upgrades_with_no_alternate_titles_and_stale(
    memory: Callable[[], MemoryDatabase], mocker: MockerFixture
) -> None:
    """The version-16 step adds the alternate titles: a row from before it reads none, and carries no signature a real
    file could match, so the next scan reads them in.

    **Test steps:**

    * build a version-15 cache holding one scanned record and reopen it with the full chain
    * verify the row is kept, it has no alternate titles, and its signature is cleared
    """
    row = upgraded_one_record(memory, mocker, 15)

    assert row.record.title == "T"
    assert not row.record.alternate_titles
    assert (row.record.mtime_ns, row.record.content_hash) == (0, "")
