"""Tests for the license checks the catalog cache mirrors from an asset's ``licenses`` (#724, [[assets#licenses]]): each
license's original hash and whether the store's text changed since, and the groups of records a License Update offers.

The cache is :mod:`test_rehudb`'s, over a shared-cache in-memory database; its fixtures are imported by name.
"""

from collections.abc import Callable
from pathlib import Path

from pytest_mock import MockerFixture
from rehuco_core import CatalogCache, CatalogLicenseCheck, ChangedLicenseGroup, MappedRoot

from rehuco_core_tests.mapped_roots import mapped
from rehuco_core_tests.test_rehudb import (  # noqa: F401  # pylint: disable=unused-import
    MemoryDatabase,
    fixture_cache,
    fixture_database,
    fixture_memory,
    record,
    two_roots,
    upgraded_one_record,
)

EULA = "https://www.fab.com/eula"
"""The address the Standard License states."""


def check(license_id: str, original_hash: str | None, changed: bool, url: str | None = EULA) -> CatalogLicenseCheck:
    """A license check as the cache mirrors it.

    :param license_id: the license's id.
    :param original_hash: its original text's hash; ``None`` for an edited text.
    :param changed: whether the store's text changed since.
    :param url: where the store states its terms.
    :returns: the check.
    """
    return CatalogLicenseCheck(license_id, url, original_hash, changed)


def filled(cache: CatalogCache) -> tuple[MappedRoot, MappedRoot]:
    """Fill a cache's two roots with assets holding checked licenses: two of one original text changed, one of another
    changed, one unchanged, one changed of another license, one with no check, two edited texts that differ from the
    store's, and one changed in the second root.

    :param cache: the cache.
    :returns: its two roots.
    """
    rehuco, first, second = two_roots()
    cache.reconcile_roots(mapped(rehuco))
    cache.apply_root_scan(
        first.root_id,
        [
            record("b/info.rehu", type="asset", license_checks=(check("fab-standard", "h1", True),)),
            record("a/info.rehu", type="asset", license_checks=(check("fab-standard", "h1", True),)),
            record("c/info.rehu", type="asset", license_checks=(check("fab-standard", "h2", True),)),
            record("d/info.rehu", type="asset", license_checks=(check("fab-standard", "h3", False),)),
            record("e/info.rehu", type="asset", license_checks=(check("cc-by-4.0", "h4", True, "https://cc"),)),
            record("f/info.rehu", type="asset", licenses=("fab-standard",)),
            record("i/info.rehu", type="asset", license_checks=(check("fab-standard", None, True),)),
            record("h/info.rehu", type="asset", license_checks=(check("fab-standard", None, True),)),
        ],
    )
    cache.apply_root_scan(
        second.root_id, [record("g/info.rehu", type="asset", license_checks=(check("fab-standard", "h1", True),))]
    )
    return first, second


def test_a_records_license_checks_read_back_in_order(cache: CatalogCache) -> None:
    """A record's checks are kept in the order its ``licenses`` holds them, and a rescan replaces them whole: a check
    the record no longer holds is gone.

    **Test steps:**

    * scan a record holding two checked licenses, the second listed first
    * verify the row reads both back in that order
    * scan it again holding one, now flagged
    * verify the row reads only that one, flagged
    """
    rehuco, first, _ = two_roots()
    cache.reconcile_roots(mapped(rehuco))
    checks = (check("fab-uefn-reference-only", "h9", False), check("fab-standard", "h1", False))
    cache.apply_root_scan(first.root_id, [record("a/info.rehu", type="asset", license_checks=checks)])

    (row,) = cache.rows()
    assert row.record.license_checks == checks

    cache.apply_root_scan(
        first.root_id, [record("a/info.rehu", type="asset", license_checks=(check("fab-standard", "h1", True),))]
    )

    (row,) = cache.rows()
    assert row.record.license_checks == (check("fab-standard", "h1", True),)


def test_the_changed_licenses_are_grouped_by_license_address_and_original(cache: CatalogCache) -> None:
    """The groups hold only records whose store text changed, one group per license, address and original hash, each
    group's records in root order and then by path, as absolute paths under their root. The edited texts, which hold
    no hash, share one group, first of their license's.

    **Test steps:**

    * fill both roots with changed, unchanged, unchecked and edited licenses
    * ask for the groups under both roots
    * verify the four groups of changed records, in license and hash order, with their paths
    """
    first, second = filled(cache)
    library, packs = first.path, second.path

    groups = cache.changed_license_groups({first.root_id, second.root_id})

    assert groups == [
        ChangedLicenseGroup("cc-by-4.0", "https://cc", "h4", (library / "e" / "info.rehu",)),
        ChangedLicenseGroup("fab-standard", EULA, None, (library / "h" / "info.rehu", library / "i" / "info.rehu")),
        ChangedLicenseGroup(
            "fab-standard",
            EULA,
            "h1",
            (library / "a" / "info.rehu", library / "b" / "info.rehu", packs / "g" / "info.rehu"),
        ),
        ChangedLicenseGroup("fab-standard", EULA, "h2", (library / "c" / "info.rehu",)),
    ]


def test_the_changed_licenses_are_looked_for_under_the_roots_and_licenses_asked(cache: CatalogCache) -> None:
    """A record under a root not asked for is left out, and so is a license not asked for.

    **Test steps:**

    * fill both roots
    * ask for the groups under the first root alone, of the Standard License alone
    * verify only that root's records of that license, and no CC BY group
    """
    first, _ = filled(cache)
    library = first.path

    groups = cache.changed_license_groups({first.root_id}, {"fab-standard"})

    assert [(group.original_hash, group.records) for group in groups] == [
        (None, (library / "h" / "info.rehu", library / "i" / "info.rehu")),
        ("h1", (library / "a" / "info.rehu", library / "b" / "info.rehu")),
        ("h2", (library / "c" / "info.rehu",)),
    ]


def test_a_version_12_cache_upgrades_with_no_license_checks_and_stale(
    memory: Callable[[], MemoryDatabase], mocker: MockerFixture
) -> None:
    """The version-13 step adds the license checks: a row from before it reads none, and carries no signature a real
    file could match, so the next scan reads them in.

    **Test steps:**

    * build a version-12 cache holding one scanned record and reopen it with the full chain
    * verify the row is kept, it has no license checks, and its signature is cleared
    """
    row = upgraded_one_record(memory, mocker, 12)

    assert row.record.title == "T"
    assert not row.record.license_checks
    assert (row.record.mtime_ns, row.record.content_hash) == (0, "")


def test_no_root_asked_finds_no_group(cache: CatalogCache) -> None:
    """With no root asked for, nothing is found, though the cache holds changed records.

    **Test steps:**

    * fill both roots
    * ask for the groups under no root
    * verify none
    """
    filled(cache)

    assert not cache.changed_license_groups(set())


def test_a_group_names_its_records_by_absolute_path(cache: CatalogCache) -> None:
    """Each record of a group is its root's folder joined with its root-relative path.

    **Test steps:**

    * fill both roots, and ask for the second root's groups
    * verify its one record's path is the second root's folder joined with ``g/info.rehu``
    """
    _, second = filled(cache)

    (group,) = cache.changed_license_groups({second.root_id})

    assert group.records == (Path(second.path, "g", "info.rehu"),)


def test_a_version_13_cache_upgrades_with_its_signatures_cleared(
    memory: Callable[[], MemoryDatabase], mocker: MockerFixture
) -> None:
    """The version-14 step has every row read again, so the licenses a version-13 scan left out are mirrored.

    **Test steps:**

    * build a version-13 cache holding one scanned record and reopen it with the full chain
    * verify the row is kept and its signature is cleared
    """
    row = upgraded_one_record(memory, mocker, 13)

    assert row.record.title == "T"
    assert (row.record.mtime_ns, row.record.content_hash) == (0, "")


def test_the_urls_a_scan_may_write_are_the_distinct_ones_hashed_or_never_checked(cache: CatalogCache) -> None:
    """An address is asked for when a license of the root stating it holds a hash or was never checked; one only
    flagged without a hash, one stating no address, and one of another root are not.

    **Test steps:**

    * fill both roots, and add a license stating another address that is flagged without a hash, one stating none, and
      one never checked
    * ask for the first root's addresses
    * verify the Standard License's address and the never-checked one's, each once, and no other
    """
    first, _ = filled(cache)
    cache.apply_root_scan(
        first.root_id,
        [
            record("a/info.rehu", type="asset", license_checks=(check("fab-standard", "h1", True),)),
            record("b/info.rehu", type="asset", license_checks=(check("fab-standard", None, True, "https://edited"),)),
            record("c/info.rehu", type="asset", license_checks=(check("fab-ue-only", None, False, None),)),
            record("d/info.rehu", type="asset", license_checks=(check("cc-by-4.0", None, False, "https://never"),)),
        ],
    )

    assert cache.license_urls(first.root_id) == ["https://never", EULA]


def test_a_license_is_due_when_its_flag_does_not_say_what_the_hashes_do(cache: CatalogCache) -> None:
    """A hashed license is due when the store's hash differs and it is not flagged, or matches and it is flagged; an
    unhashed one is due only while it was never checked.

    **Test steps:**

    * scan records holding each of those cases, and ones that are not due
    * ask which are due, the store's hash at the address being ``new``
    * verify only the due ones are named, each with its address
    """
    first, _ = filled(cache)
    cache.apply_root_scan(
        first.root_id,
        [
            record("1-differs/info.rehu", type="asset", license_checks=(check("fab-standard", "old", False),)),
            record("2-flagged-again/info.rehu", type="asset", license_checks=(check("fab-standard", "old", True),)),
            record("3-matches-flagged/info.rehu", type="asset", license_checks=(check("fab-standard", "new", True),)),
            record("4-matches/info.rehu", type="asset", license_checks=(check("fab-standard", "new", False),)),
            record("5-never/info.rehu", type="asset", license_checks=(check("fab-standard", None, False),)),
            record("6-edited/info.rehu", type="asset", license_checks=(check("fab-standard", None, True),)),
            record(
                "7-other-address/info.rehu", type="asset", license_checks=(check("fab-standard", "old", False, "u"),)
            ),
            record(
                "8-two/info.rehu",
                type="asset",
                license_checks=(check("fab-standard", "old", False), check("cc-by-4.0", "new", True, "https://cc")),
            ),
        ],
    )

    due = cache.due_license_checks(first.root_id, {EULA: "new"})

    assert due == {
        "1-differs/info.rehu": {"fab-standard": EULA},
        "3-matches-flagged/info.rehu": {"fab-standard": EULA},
        "5-never/info.rehu": {"fab-standard": EULA},
        "8-two/info.rehu": {"fab-standard": EULA},
    }
    assert list(due) == sorted(due)


def test_the_licenses_of_another_root_are_never_due(cache: CatalogCache) -> None:
    """A root's due licenses are its own: the second root holds one that would be due, and is not named.

    **Test steps:**

    * fill both roots, the second holding a hashed license the store's hash differs from
    * ask which are due under the first root
    * verify the second root's record is not among them
    """
    first, _ = filled(cache)

    due = cache.due_license_checks(first.root_id, {EULA: "other"})

    assert "g/info.rehu" not in due
    assert "d/info.rehu" in due


def test_nothing_is_due_when_no_hash_was_read(cache: CatalogCache) -> None:
    """With no store hash to compare, nothing is asked of the cache and nothing is due.

    **Test steps:**

    * fill both roots
    * ask which are due, having read no hash
    * verify none
    """
    first, _ = filled(cache)

    assert cache.due_license_checks(first.root_id, {}) == {}
