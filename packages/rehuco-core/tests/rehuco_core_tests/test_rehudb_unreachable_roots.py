"""Tests for counting the roots a cache holds unreachable rows for, without opening it the way a scan does (#731).

The caches are real files under ``tmp_path``: what is asked is whether a connection that cannot write reads one at all.
"""

from pathlib import Path
from typing import Final

from rehuco_core import REHUDB_SUFFIX, CatalogCache, count_unreachable_roots

from rehuco_core_tests.mapped_roots import mapped
from rehuco_core_tests.test_rehudb import two_roots

NOT_A_DATABASE: Final = b"this is no database, and no cache either" * 20


def test_a_cache_counts_the_roots_its_last_scan_could_not_reach(tmp_path: Path) -> None:
    """A root that would not list keeps its rows and is marked, and only those are counted.

    **Test steps:**

    * build a cache of two roots, close it, and count
    * reopen it to mark one root unreachable, close it and count, then the other, then the first reachable again
    * verify the counts are 0, 1, 2 and 1
    """
    rehuco, first, second = two_roots()
    path = tmp_path / f"cache{REHUDB_SUFFIX}"
    with CatalogCache.open(path) as cache:
        cache.reconcile_roots(mapped(rehuco))
    counts = [count_unreachable_roots(path)]
    for root_id, reachable in ((first.root_id, False), (second.root_id, False), (first.root_id, True)):
        with CatalogCache.open(path) as cache:
            cache.mark_root_reachable(root_id, reachable)
        counts.append(count_unreachable_roots(path))

    assert counts == [0, 1, 2, 1]


def test_a_file_that_is_no_cache_counts_none_and_is_left_as_it_was(tmp_path: Path) -> None:
    """Asking never creates, migrates or discards: a missing file stays missing and a file that is no database stays
    as it is, where opening it as a cache would replace it.

    **Test steps:**

    * count a file that does not exist, and one holding text
    * verify both count 0, the first was not created and the second's bytes are unchanged
    """
    missing = tmp_path / f"missing{REHUDB_SUFFIX}"
    text = tmp_path / f"text{REHUDB_SUFFIX}"
    text.write_bytes(NOT_A_DATABASE)

    assert (count_unreachable_roots(missing), count_unreachable_roots(text)) == (0, 0)

    assert not missing.exists()
    assert text.read_bytes() == NOT_A_DATABASE


def test_a_cache_is_left_as_it_was_by_a_count(tmp_path: Path) -> None:
    """A cache with a root marked unreachable is counted and nothing in its folder changes.

    **Test steps:**

    * build a cache with one root marked unreachable and close it
    * note the folder's files and the cache's bytes, count, and note them again
    * verify the count is 1 and neither the files nor the bytes changed
    """
    rehuco, first, _ = two_roots()
    path = tmp_path / f"cache{REHUDB_SUFFIX}"
    with CatalogCache.open(path) as cache:
        cache.reconcile_roots(mapped(rehuco))
        cache.mark_root_unreachable(first.root_id)
    before = (sorted(file.name for file in tmp_path.iterdir()), path.read_bytes())

    counted = count_unreachable_roots(path)

    assert counted == 1
    assert (sorted(file.name for file in tmp_path.iterdir()), path.read_bytes()) == before
