"""Tests for the catalog walk -- where the resources are, for the checksum sweep (#242)."""

import logging
from pathlib import Path
from typing import Any, Final
from unittest.mock import MagicMock
from uuid import uuid4

from pytest import LogCaptureFixture, raises
from pytest_mock import MockerFixture
from rehuco_core import (
    INFO_REHU_FILENAME,
    CatalogScanner,
    ContentUnreachableError,
    PassedOverFolders,
    RenameCoordinator,
    enumerate_catalog_resources,
)
from rehuco_core.rehu_content_files import MAX_NAMED_UNREADABLE
from rehuco_core.root_fence import RootFence

from rehuco_core_tests.fake_directories import FakeDirEntry, FakeScandir
from rehuco_core_tests.real_links import directory_link, symlink

ROOT: Final = Path("/fake/library")


def mock_catalog(  # pylint: disable=too-many-arguments
    mocker: MockerFixture,
    filenames: list[str],
    *,
    directories: list[str] | None = None,
    unreadable: list[str] | None = None,
    irregular: list[str] | None = None,
    directory_links: list[str] | None = None,
    junctions: list[str] | None = None,
    record_links: list[str] | None = None,
) -> MagicMock:
    """Mock a directory tree under :data:`ROOT`, read one directory at a time via ``os.scandir``.

    The catalog walk's counterpart of `test_rehu_content_files.mock_tree`, and deliberately a second
    helper rather than a parameter on the first: the two walks patch different modules, and a shared
    helper that took the module to patch would read as though one walk could be tested through the
    other's seam.

    :param mocker: pytest-mock fixture.
    :param filenames: fake paths relative to :data:`ROOT`, ``/``-separated, that are regular files.
    :param directories: fake paths relative to :data:`ROOT` that are directories.
    :param unreadable: fake directory paths whose listing should raise ``OSError`` -- an offline branch
        of a mount. They must also appear in ``directories`` to be reached at all.
    :param irregular: fake paths that are neither a directory nor a regular file.
    :param directory_links: fake paths that are *symlinks to* directories; their target's listing is
        deliberately not modeled, so a test proves the walk never descends by what does not appear.
    :param junctions: fake paths that are Windows junctions to directories, modeled the same way.
    :param record_links: fake paths that are symlinks to regular files.
    :returns: the ``os.scandir`` mock, whose ``side_effect`` a test may wrap.
    """
    offline = {ROOT / name for name in unreadable or []}
    listing: dict[Path, list[FakeDirEntry]] = {ROOT: []}
    for name in directories or []:
        path = ROOT / name
        listing.setdefault(path.parent, []).append(FakeDirEntry(path.name, directory=True))
        listing.setdefault(path, [])
    for name in filenames:
        path = ROOT / name
        listing.setdefault(path.parent, []).append(FakeDirEntry(path.name))
    for name in irregular or []:
        path = ROOT / name
        listing.setdefault(path.parent, []).append(FakeDirEntry(path.name, regular=False))
    for name in directory_links or []:
        path = ROOT / name
        listing.setdefault(path.parent, []).append(FakeDirEntry(path.name, directory=True, regular=False, link=True))
    for name in junctions or []:
        path = ROOT / name
        listing.setdefault(path.parent, []).append(
            FakeDirEntry(path.name, directory=True, regular=False, junction=True)
        )
    for name in record_links or []:
        path = ROOT / name
        listing.setdefault(path.parent, []).append(FakeDirEntry(path.name, link=True))

    def scandir(directory: Path) -> FakeScandir:
        if Path(directory) in offline:
            raise PermissionError(directory)
        if Path(directory) not in listing:
            raise FileNotFoundError(directory)
        return FakeScandir(listing[Path(directory)])

    return mocker.patch("rehuco_core.rehu_catalog.os.scandir", side_effect=scandir)


def holders(coordinator: RenameCoordinator) -> int:
    """How many readers are inside ``coordinator``'s hold right now.

    Reaches for the private count, as `test_rename_coordination.tracked_count` does for its list: *every
    listing runs inside the hold* is not observable from outside, and a public counter would exist for this
    test alone.
    """
    return getattr(coordinator, "_RenameCoordinator__holders")  # noqa: B009  # name-mangled, see above


# region What the walk finds


def test_a_directory_scoped_and_a_file_scoped_record_are_both_resources(mocker: MockerFixture) -> None:
    """Every ``.rehu`` counts, whichever scoping rule it follows ([[data-model#resource-scoping]])."""
    mock_catalog(
        mocker,
        [f"tutorial/{INFO_REHU_FILENAME}", "packs/foo.rehu", "packs/foo.zip"],
        directories=["tutorial", "packs"],
    )

    found = enumerate_catalog_resources(ROOT)

    assert found.resources == [ROOT / "packs/foo.rehu", ROOT / f"tutorial/{INFO_REHU_FILENAME}"]


def test_several_records_in_one_directory_are_all_found(mocker: MockerFixture) -> None:
    """A folder of file-scoped resources is a folder of resources, not one."""
    mock_catalog(mocker, ["packs/foo.rehu", "packs/bar.rehu", "packs/baz.rehu"], directories=["packs"])

    found = enumerate_catalog_resources(ROOT)

    assert found.resources == [ROOT / "packs/bar.rehu", ROOT / "packs/baz.rehu", ROOT / "packs/foo.rehu"]


def test_a_record_in_the_root_itself_is_found(mocker: MockerFixture) -> None:
    """The root is walked like any other directory -- pointing at one resource is a legal sweep."""
    mock_catalog(mocker, [INFO_REHU_FILENAME, "video.mp4"])

    assert enumerate_catalog_resources(ROOT).resources == [ROOT / INFO_REHU_FILENAME]


def test_a_nested_resource_is_found_and_its_bookkeeping_is_not_mistaken_for_one(mocker: MockerFixture) -> None:
    """A nested record is not a scan boundary, and only a ``.rehu`` is a resource.

    The screenshots, the checksum record and the legacy manifests beside a record are that record's
    bookkeeping (#226) and no walk should offer them as resources -- here by the plainest possible rule:
    a resource is a file whose suffix is ``.rehu``.
    """
    mock_catalog(
        mocker,
        [
            INFO_REHU_FILENAME,
            "info00.jpg",
            "info.checksum",
            "info.sfv",
            f"sub/{INFO_REHU_FILENAME}",
            "sub/info00.jpg",
            "sub/info.checksum",
            "sub/video.mp4",
        ],
        directories=["sub"],
    )

    found = enumerate_catalog_resources(ROOT)

    assert found.resources == [ROOT / INFO_REHU_FILENAME, ROOT / f"sub/{INFO_REHU_FILENAME}"]


def test_a_record_is_recognized_whatever_the_suffix_casing(mocker: MockerFixture) -> None:
    """SMB and macOS hand back casings Windows never wrote, so the suffix test folds case."""
    mock_catalog(mocker, ["packs/foo.REHU"], directories=["packs"])

    assert enumerate_catalog_resources(ROOT).resources == [ROOT / "packs/foo.REHU"]


def test_a_directory_named_like_a_record_is_descended_rather_than_reported(mocker: MockerFixture) -> None:
    """A resource is a *file*; a folder called ``foo.rehu`` is a folder, and may hold resources."""
    mock_catalog(mocker, ["foo.rehu/bar.rehu"], directories=["foo.rehu"])

    assert enumerate_catalog_resources(ROOT).resources == [ROOT / "foo.rehu/bar.rehu"]


def test_an_entry_that_is_neither_a_file_nor_a_directory_is_not_a_resource(mocker: MockerFixture) -> None:
    """A real listing hands back sockets and broken symlinks; none of them is a record to verify."""
    mock_catalog(mocker, [], irregular=["foo.rehu"])

    assert not enumerate_catalog_resources(ROOT).resources


def test_the_walk_never_descends_a_directory_symlink(mocker: MockerFixture) -> None:
    """One pointing at an ancestor would loop forever, one pointing sideways would sweep twice."""
    mock_catalog(mocker, ["packs/foo.rehu"], directories=["packs"], directory_links=["elsewhere"])

    assert enumerate_catalog_resources(ROOT).resources == [ROOT / "packs/foo.rehu"]


def test_the_resources_come_back_sorted_by_path(mocker: MockerFixture) -> None:
    """A stable order is what makes an interrupted sweep resume over the same sequence it left."""
    mock_catalog(
        mocker,
        ["c/foo.rehu", "a/foo.rehu", "b/foo.rehu"],
        directories=["c", "a", "b"],
    )

    found = enumerate_catalog_resources(ROOT)

    assert found.resources == sorted(found.resources, key=str)


# endregion

# region What the walk could not see


def test_an_empty_root_is_reachable_with_no_resources(mocker: MockerFixture) -> None:
    """*Nothing here* and *away* are different answers, which is the whole point of #245's shape."""
    mock_catalog(mocker, [])

    found = enumerate_catalog_resources(ROOT)

    assert not found.resources
    assert found.reachable
    assert found.complete


def test_a_root_that_will_not_list_is_unreachable_rather_than_empty(mocker: MockerFixture) -> None:
    """An unmapped drive answers ``FileNotFoundError``; the walk still reports rather than raises."""
    mocker.patch("rehuco_core.rehu_catalog.os.scandir", side_effect=FileNotFoundError(ROOT))

    found = enumerate_catalog_resources(ROOT)

    assert not found.reachable
    assert found.unreadable == (ROOT,)


def test_an_unreachable_root_is_refused_when_the_caller_asks(mocker: MockerFixture) -> None:
    """The sweep's one refusal: a root it cannot list means the run has nothing to say."""
    mocker.patch("rehuco_core.rehu_catalog.os.scandir", side_effect=PermissionError(ROOT))

    with raises(ContentUnreachableError, match="The folder could not be read"):
        enumerate_catalog_resources(ROOT).require_reachable()


def test_an_offline_branch_costs_its_own_subtree_and_is_named(mocker: MockerFixture) -> None:
    """An offline branch of a mount ([[mounts-and-storage#offline-mounts]]) is reported, not fatal."""
    mock_catalog(
        mocker,
        ["packs/foo.rehu", "away/bar.rehu"],
        directories=["packs", "away"],
        unreadable=["away"],
    )

    found = enumerate_catalog_resources(ROOT)

    assert found.resources == [ROOT / "packs/foo.rehu"]
    assert found.reachable
    assert not found.complete
    assert found.unreadable == (ROOT / "away",)
    found.require_reachable()


def test_the_unreadable_text_names_a_few_and_counts_the_rest(mocker: MockerFixture) -> None:
    """A tree that went away wholesale would otherwise produce a sentence nobody reads."""
    branches = [f"away{index}" for index in range(MAX_NAMED_UNREADABLE + 2)]
    mock_catalog(mocker, [], directories=branches, unreadable=branches)

    text = enumerate_catalog_resources(ROOT).unreadable_text()

    assert text.endswith("(and 2 more)")
    assert text.count(str(ROOT)) == MAX_NAMED_UNREADABLE


def test_the_unreadable_text_names_them_all_when_there_are_few(mocker: MockerFixture) -> None:
    """Nothing is counted away when everything fits."""
    mock_catalog(mocker, [], directories=["away"], unreadable=["away"])

    assert enumerate_catalog_resources(ROOT).unreadable_text() == str(ROOT / "away")


# endregion

# region Stopping


def test_the_checkpoint_runs_once_for_every_directory(mocker: MockerFixture) -> None:
    """A listing is the walk's unit of work, so that is where it asks whether it should still run."""
    mock_catalog(mocker, ["a/foo.rehu", "a/b/bar.rehu"], directories=["a", "a/b"])
    checkpoint = mocker.Mock()

    enumerate_catalog_resources(ROOT, checkpoint=checkpoint)

    assert checkpoint.call_count == 3


def test_whatever_the_checkpoint_raises_leaves_the_walk(mocker: MockerFixture) -> None:
    """A cancel a walk swallowed is a walk that cannot be stopped."""

    class Stop(Exception):
        """Whatever a caller's checkpoint raises -- the walk knows nothing about it."""

    mock_catalog(mocker, ["a/foo.rehu"], directories=["a"])

    with raises(Stop):
        enumerate_catalog_resources(ROOT, checkpoint=mocker.Mock(side_effect=Stop))


# endregion

# region Legacy records (#372)


def test_a_legacy_record_is_not_collected_unless_asked_for(mocker: MockerFixture) -> None:
    """The checksum sweep verifies ``.rehu`` resources only."""
    mock_catalog(mocker, ["foo.tc", "bar.rehu"])

    assert CatalogScanner(ROOT).scan().resources == [ROOT / "bar.rehu"]


def test_a_legacy_record_counts_where_no_rehu_of_its_stem_sits_beside_it(mocker: MockerFixture) -> None:
    """A ``.tc`` a conversion left behind is covered by the ``.rehu`` that replaced it, the stem compared
    case-folded; a nested ``info.tc`` is a resource of its own."""
    mock_catalog(
        mocker,
        [INFO_REHU_FILENAME, "info.tc", "Foo.tc", "foo.rehu", "bar.TC", "sub/info.tc"],
        directories=["sub"],
    )

    found = CatalogScanner(ROOT, include_legacy=True).scan()

    assert found.resources == [ROOT / "bar.TC", ROOT / "foo.rehu", ROOT / INFO_REHU_FILENAME, ROOT / "sub/info.tc"]


# endregion

# region Walking one listing at a time (#372)


def test_the_walk_yields_every_directory_the_root_first(mocker: MockerFixture) -> None:
    """One :class:`CatalogDirectory` per listing, an unreadable one included and marked."""
    mock_catalog(mocker, ["a/foo.rehu"], directories=["a", "away"], unreadable=["away"])

    directories = list(CatalogScanner(ROOT).walk())

    assert directories[0].path == ROOT
    assert {(directory.path, directory.listed) for directory in directories} == {
        (ROOT, True),
        (ROOT / "a", True),
        (ROOT / "away", False),
    }
    assert next(directory for directory in directories if directory.path == ROOT / "a").records == (
        ROOT / "a/foo.rehu",
    )


def test_every_listing_runs_inside_the_coordinators_hold(mocker: MockerFixture) -> None:
    """Each directory read is one chunk under the hold, closed before the next ([[data-model#cache-schema]])."""
    scandir = mock_catalog(mocker, ["a/foo.rehu"], directories=["a"])
    listing = scandir.side_effect
    coordinator = RenameCoordinator()
    held: list[int] = []

    def counted(directory: Path) -> Any:
        held.append(holders(coordinator))
        return listing(directory)

    scandir.side_effect = counted

    for _ in CatalogScanner(ROOT, coordinator=coordinator).walk():
        assert holders(coordinator) == 0

    assert held == [1, 1]


def test_a_directory_renamed_between_listings_is_listed_under_its_new_name(mocker: MockerFixture) -> None:
    """The directories still to visit are tracked, so a rename landing mid-walk moves them too."""
    scandir = mock_catalog(mocker, ["old/info.rehu"], directories=["old"])
    listing = scandir.side_effect
    scandir.side_effect = lambda directory: listing(ROOT / "old" if Path(directory) == ROOT / "new" else directory)
    mocker.patch.object(Path, "is_file", autospec=True, return_value=True)
    mocker.patch.object(Path, "exists", autospec=True, return_value=False)
    mocker.patch.object(Path, "rename", autospec=True)
    coordinator = RenameCoordinator()
    walk = CatalogScanner(ROOT, coordinator=coordinator).walk()

    assert next(walk).path == ROOT
    coordinator.rename(ROOT / "old/info.rehu", "new")
    renamed = next(walk)

    assert renamed.path == ROOT / "new"
    assert renamed.records == (ROOT / "new/info.rehu",)


# endregion


# region Other roots and links (#498)


def test_the_walk_never_descends_a_junction_nor_takes_a_symlinked_record(mocker: MockerFixture) -> None:
    """A junction is a directory link under another name; a symlink to a ``.rehu`` would catalog its target twice.

    **Test steps:**

    * declare a real record, a junction, and a symlink to a record
    * verify only the real record is found
    """
    mock_catalog(mocker, ["packs/foo.rehu"], directories=["packs"], junctions=["elsewhere"], record_links=["link.rehu"])

    assert enumerate_catalog_resources(ROOT).resources == [ROOT / "packs/foo.rehu"]


def test_the_walk_leaves_out_another_root_and_names_it_once(mocker: MockerFixture, caplog: LogCaptureFixture) -> None:
    """A directory the fence says is another root is not entered -- its records are that root's -- and the root is
    named in ``met_roots``, logged the first time it is met.

    **Test steps:**

    * declare two directories the fence matches to one other root, and a plain one
    * walk with that fence
    * verify only the plain directory's record is found, the root is met, and logged once
    """
    mock_catalog(
        mocker,
        ["plain/a.rehu", "inner/b.rehu", "again/c.rehu"],
        directories=["plain", "inner", "again"],
    )
    other = uuid4()
    fence = mocker.Mock(spec=RootFence)
    fence.match.side_effect = lambda directory: other if directory.name in {"inner", "again"} else None
    scanner = CatalogScanner(ROOT, fence=fence)
    assert scanner.met_roots == frozenset()

    with caplog.at_level(logging.WARNING, logger="rehuco_core.rehu_catalog"):
        found = scanner.scan()

    assert found.resources == [ROOT / "plain/a.rehu"]
    assert scanner.met_roots == frozenset({other})
    assert caplog.text.count("is another root of this catalog") == 1


def test_a_real_walk_never_descends_a_directory_link(tmp_path: Path) -> None:
    """What the declared tree claims, on a real listing: the directory link a user makes here -- a junction on
    Windows, a symlink elsewhere -- is not entered.

    **Test steps:**

    * make a record in a folder, and a junction (or symlink) to that folder
    * walk the tree; verify the record is found once, under its own name
    """
    (tmp_path / "packs").mkdir()
    (tmp_path / "packs" / "foo.rehu").write_text("{}", encoding="utf-8")
    directory_link(tmp_path / "alias", tmp_path / "packs")

    assert enumerate_catalog_resources(tmp_path).resources == [tmp_path / "packs" / "foo.rehu"]


def test_a_real_walk_never_descends_a_directory_symlink_nor_takes_a_symlinked_record(tmp_path: Path) -> None:
    """What the declared tree claims, on a real listing: a directory symlink is not entered, and a symlinked
    ``.rehu`` is no record.

    **Test steps:**

    * make a record in a folder, a symlink to that folder, and a symlink to the record
    * walk the tree; verify the record is found once, under its own name
    """
    (tmp_path / "packs").mkdir()
    (tmp_path / "packs" / "foo.rehu").write_text("{}", encoding="utf-8")
    symlink(tmp_path / "symlinked", tmp_path / "packs")
    symlink(tmp_path / "link.rehu", tmp_path / "packs" / "foo.rehu")

    assert enumerate_catalog_resources(tmp_path).resources == [tmp_path / "packs" / "foo.rehu"]


# endregion

# region A root's temporary folder (#735)


def test_the_walk_never_enters_a_roots_temporary_folder(mocker: MockerFixture) -> None:
    """A copying move stages its copy, ``.rehu`` included, in the root's temporary folder: never a record.

    **Test steps:**

    * declare a record in a plain folder and one in the root's ``__TMP`` folder
    * walk with ``__TMP`` passed over
    * verify only the plain record is found, and ``__TMP`` is never listed
    """
    scandir = mock_catalog(mocker, ["packs/a.rehu", "__TMP/copy/b.rehu"], directories=["packs", "__TMP", "__TMP/copy"])

    found = CatalogScanner(ROOT, passed_over=PassedOverFolders.at(ROOT, "__TMP")).scan()

    assert found.resources == [ROOT / "packs/a.rehu"]
    assert found.complete
    assert ROOT / "__TMP" not in {Path(call.args[0]) for call in scandir.call_args_list}


def test_the_walk_passes_over_a_temporary_folder_spelled_in_another_case(mocker: MockerFixture) -> None:
    """Root folders are matched folding case on every OS (#629), and so is the temporary folder.

    **Test steps:**

    * declare a record in a folder ``__tmp`` at the root's top
    * walk with ``__TMP`` passed over
    * verify no record is found
    """
    mock_catalog(mocker, ["__tmp/copy/b.rehu"], directories=["__tmp", "__tmp/copy"])

    found = CatalogScanner(ROOT, passed_over=PassedOverFolders.at(ROOT, "__TMP")).scan()

    assert not found.resources


def test_a_folder_named_like_the_temporary_folder_deeper_down_is_walked(mocker: MockerFixture) -> None:
    """Only the root-top folder is passed over: a ``__TMP`` folder elsewhere is a folder like any other.

    **Test steps:**

    * declare a record in ``packs/__TMP``, a folder that only shares the name, its parent no folder of the root's
    * walk with the root's ``__TMP`` passed over
    * verify the record is found
    """
    mocker.patch("rehuco_core.temporary_folders.os.path.samefile", return_value=False)
    mock_catalog(mocker, ["packs/__TMP/b.rehu"], directories=["packs", "packs/__TMP"])

    found = CatalogScanner(ROOT, passed_over=PassedOverFolders.at(ROOT, "__TMP")).scan()

    assert found.resources == [ROOT / "packs/__TMP/b.rehu"]


def test_a_walk_started_inside_a_temporary_folder_yields_nothing(mocker: MockerFixture) -> None:
    """A walk pointed at a staged copy -- a folder a user picked -- finds no record there, and lists nothing.

    **Test steps:**

    * declare a record inside the root's ``__TMP`` folder
    * walk from inside ``__TMP``, with it passed over
    * verify the walk yields no directory and never lists one
    """
    scandir = mock_catalog(mocker, ["__TMP/copy/b.rehu"], directories=["__TMP", "__TMP/copy"])

    walked = list(CatalogScanner(ROOT / "__TMP/copy", passed_over=PassedOverFolders.at(ROOT, "__TMP")).walk())

    assert not walked
    scandir.assert_not_called()


def test_enumerating_resources_passes_the_temporary_folder_over(mocker: MockerFixture) -> None:
    """The sweep's entry point hands its passed-over folders to the walk.

    **Test steps:**

    * declare a record in a plain folder and one in the root's ``__TMP`` folder
    * enumerate the resources with ``__TMP`` passed over
    * verify only the plain record is found
    """
    mock_catalog(mocker, ["packs/a.rehu", "__TMP/b.rehu"], directories=["packs", "__TMP"])

    found = enumerate_catalog_resources(ROOT, passed_over=PassedOverFolders.at(ROOT, "__TMP"))

    assert found.resources == [ROOT / "packs/a.rehu"]


def test_with_nothing_passed_over_the_temporary_folder_is_walked(mocker: MockerFixture) -> None:
    """The walk excludes no folder by name on its own: a root none is known of is walked whole.

    **Test steps:**

    * declare a record in a folder ``__TMP``
    * walk with no temporary folder
    * verify the record is found
    """
    mock_catalog(mocker, ["__TMP/b.rehu"], directories=["__TMP"])

    found = CatalogScanner(ROOT, passed_over=PassedOverFolders.at(ROOT, None)).scan()

    assert found.resources == [ROOT / "__TMP/b.rehu"]


# endregion
