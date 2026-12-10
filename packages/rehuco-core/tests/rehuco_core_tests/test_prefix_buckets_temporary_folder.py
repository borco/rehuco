"""Tests for a root's temporary folder at the top of a folder a layout buckets (#735): no entry of its listing, never
moved by a split or a join, never looked in for split folders.

No disk is touched: each folder is declared as what :func:`os.scandir` lists of it, the questions asked of a folder
beside its listing are answered by stand-ins, and the mover is one too -- what is under test is which entries a
split or a join is handed, and so what it may ask the mover to move. :mod:`test_prefix_buckets` and
:mod:`test_bucket_joiner` are where a move itself is checked.
"""

from pathlib import Path, PurePosixPath
from typing import Final
from unittest.mock import MagicMock

from pytest import fixture, mark
from pytest_mock import MockerFixture
from rehuco_core import (
    BUCKETS_MARKER,
    MIN_SPLIT_LIMIT,
    BucketJoiner,
    BucketListing,
    BucketMover,
    BucketSplitter,
    JoinResult,
    PassedOverFolders,
    split_folders,
)

from rehuco_core_tests.fake_directories import FakeDirEntry, FakeScandir

MODULE: Final = "rehuco_core.prefix_buckets"
JOINER_MODULE: Final = "rehuco_core.bucket_joiner"

ROOT: Final = Path("/fake/library")
"""The root's folder, on no disk."""

TEMPORARY: Final = "__TMP"
"""The root's temporary folder's name."""

PASSED_OVER: Final = PassedOverFolders.at(ROOT, TEMPORARY)
"""The root's temporary folder, as a split or a join is handed it."""

LIMIT: Final = MIN_SPLIT_LIMIT
"""The smallest limit a split takes."""


def file_records(count: int) -> list[FakeDirEntry]:
    """As many file records as asked, each listed as its ``.rehu``, all landing in the bucket ``0``.

    :param count: how many.
    :returns: the entries.
    """
    return [FakeDirEntry(f"{index:04x}.rehu") for index in range(count)]


@fixture(name="tree")
def fixture_tree(mocker: MockerFixture) -> dict[Path, list[FakeDirEntry]]:
    """Declare what each folder lists, and answer every other question a listing or a split asks of the disk: no
    folder is split, pinned or a folder record, none is the same as another, and no path is taken.

    :param mocker: pytest-mock fixture.
    :returns: the listings by folder, filled by the test; a folder not declared lists nothing.
    """
    listings: dict[Path, list[FakeDirEntry]] = {}
    mocker.patch(f"{MODULE}.os.scandir", side_effect=lambda folder: FakeScandir(listings.get(Path(folder), [])))
    mocker.patch(f"{MODULE}.is_split", return_value=False)
    mocker.patch(f"{MODULE}.is_never_split", return_value=False)
    mocker.patch(f"{MODULE}.is_record_folder", return_value=False)
    mocker.patch("rehuco_core.temporary_folders.os.path.samefile", return_value=False)
    mocker.patch.object(Path, "exists", return_value=False)
    return listings


@fixture(name="mover")
def fixture_mover() -> MagicMock:
    """What a split or a join moves through, moving nothing.

    :returns: the stand-in, recording what it was asked to move.
    """
    return MagicMock(spec=BucketMover)


# region Listing


@mark.parametrize("spelled", [TEMPORARY, TEMPORARY.lower()])
def test_a_listing_leaves_the_temporary_folder_out_of_its_entries(
    tree: dict[Path, list[FakeDirEntry]], spelled: str
) -> None:
    """The temporary folder is no entry of the root's top, however its case is spelled on the disk.

    **Test steps:**

    * declare a file record, a folder record and the temporary folder at the root's top
    * list the root with the temporary folder passed over, and without
    * verify only the listing without it holds the temporary folder
    """
    tree[ROOT] = [FakeDirEntry("abc.rehu"), FakeDirEntry("Jane", directory=True), FakeDirEntry(spelled, directory=True)]

    passed = BucketListing.of(ROOT, 0, PASSED_OVER)
    whole = BucketListing.of(ROOT, 0)

    assert [entry.name for entry in passed.entries] == ["Jane", "abc"]
    assert sorted(entry.name for entry in whole.entries) == sorted(["Jane", "abc", spelled])


def test_a_folder_named_like_the_temporary_folder_below_the_roots_top_is_an_entry(
    tree: dict[Path, list[FakeDirEntry]],
) -> None:
    """Only the folder at the root's top is passed over: one of its name in a layout folder below is an entry.

    **Test steps:**

    * declare a folder named as the temporary folder in a layout folder below the root's top
    * list the layout folder with the root's temporary folder passed over
    * verify the folder is an entry
    """
    tree[ROOT / "Fab"] = [FakeDirEntry(TEMPORARY, directory=True)]

    listing = BucketListing.of(ROOT / "Fab", 0, PASSED_OVER)

    assert [(entry.name, entry.path) for entry in listing.entries] == [(TEMPORARY, ROOT / "Fab" / TEMPORARY)]


# endregion

# region Splitting


def test_the_temporary_folder_does_not_count_toward_the_split_limit(
    tree: dict[Path, list[FakeDirEntry]], mover: MagicMock, mocker: MockerFixture
) -> None:
    """A root top holding as many records as the limit, beside its temporary folder, is not over the limit.

    **Test steps:**

    * declare as many file records as the limit and the temporary folder at the root's top
    * settle the root with the temporary folder passed over
    * verify the root is not marked split and the mover was asked for nothing
    """
    tree[ROOT] = [*file_records(LIMIT), FakeDirEntry(TEMPORARY, directory=True)]
    touch = mocker.patch.object(Path, "touch")

    BucketSplitter(LIMIT, mover, passed_over=PASSED_OVER).settle(ROOT, ())

    touch.assert_not_called()
    assert not mover.mock_calls


@mark.parametrize("passed", [True, False])
def test_a_split_of_the_root_top_never_moves_the_temporary_folder(
    tree: dict[Path, list[FakeDirEntry]], mover: MagicMock, mocker: MockerFixture, passed: bool
) -> None:
    """A root top over the limit splits, its records going into their bucket, and the temporary folder is never
    handed to the mover; not passed over, it would be moved into a bucket like any folder.

    **Test steps:**

    * declare one more file record than the limit and the temporary folder at the root's top
    * settle the root, with the temporary folder passed over and without
    * verify the root is marked split and every record moved into its bucket either way
    * verify the temporary folder is moved only when it is not passed over
    """
    tree[ROOT] = [*file_records(LIMIT + 1), FakeDirEntry(TEMPORARY, directory=True)]
    touch = mocker.patch.object(Path, "touch")
    mocker.patch(f"{MODULE}.bucket_of", return_value=PurePosixPath())
    passed_over = PASSED_OVER if passed else PassedOverFolders()

    BucketSplitter(LIMIT, mover, passed_over=passed_over).settle(ROOT, ())

    touch.assert_called_once_with()
    moved = [call.args for call in mover.move_record.call_args_list]
    assert moved == [(ROOT / f"{index:04x}.rehu", ROOT / "0") for index in range(LIMIT + 1)]
    folders = [call.args for call in mover.move_folder.call_args_list]
    assert folders == ([] if passed else [(ROOT / TEMPORARY, ROOT / "_", TEMPORARY)])


# endregion

# region Finding split folders


def test_the_split_folders_are_never_looked_for_in_the_temporary_folder(
    tree: dict[Path, list[FakeDirEntry]], mocker: MockerFixture
) -> None:
    """A staged copy of a split folder is no split folder of the root.

    **Test steps:**

    * declare a split folder at the root's top, and one inside the temporary folder
    * find the split folders with the temporary folder passed over, and without
    * verify only the search without it finds the one inside, and the search with it never lists the folder
    """
    tree[ROOT] = [FakeDirEntry("Fab", directory=True), FakeDirEntry(TEMPORARY, directory=True)]
    tree[ROOT / "Fab"] = [FakeDirEntry(BUCKETS_MARKER)]
    tree[ROOT / TEMPORARY] = [FakeDirEntry("Fab", directory=True)]
    tree[ROOT / TEMPORARY / "Fab"] = [FakeDirEntry(BUCKETS_MARKER)]
    scandir = mocker.patch(f"{MODULE}.os.scandir", side_effect=lambda folder: FakeScandir(tree.get(Path(folder), [])))

    passed = split_folders(ROOT, passed_over=PASSED_OVER)
    listed = [Path(call.args[0]) for call in scandir.call_args_list]
    whole = split_folders(ROOT)

    assert passed == (ROOT / "Fab",)
    assert listed == [ROOT, ROOT / "Fab"]
    assert set(whole) == {ROOT / "Fab", ROOT / TEMPORARY / "Fab"}


# endregion

# region Joining


def test_a_join_surveys_its_folder_with_the_temporary_folder_passed_over(
    mover: MagicMock, mocker: MockerFixture
) -> None:
    """A join counts what its folder's listing holds, so the listing is asked with the temporary folder passed over:
    the folder is neither counted toward the join limit nor handed to the mover.

    **Test steps:**

    * replace the listing with one of a folder that holds no buckets
    * join the root's top with a joiner passing the temporary folder over
    * verify the listing was asked of the root with the temporary folder passed over, and nothing was moved
    """
    listing = mocker.patch(f"{JOINER_MODULE}.BucketListing")
    listing.of.return_value = BucketListing()
    mocker.patch(f"{JOINER_MODULE}.is_split", return_value=False)

    result = BucketJoiner(LIMIT, mover, passed_over=PASSED_OVER).join(ROOT, 0)

    assert result is JoinResult.NONE
    listing.of.assert_called_once_with(ROOT, 0, PASSED_OVER)
    assert not mover.mock_calls


# endregion
