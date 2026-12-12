"""Tests for a scan of one ``.rehuco`` root, full and incremental (#372, #373).

The filesystem is declared, never touched: listings come from :class:`FakeScandir`, a record's stat and bytes
from the same declaration, and its parse from the payload the test gave it.
"""

import sqlite3
from collections.abc import Callable
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Any, Final

from pytest import fixture, mark
from pytest_mock import MockerFixture
from rehuco_core import (
    CURRENT_FORMAT_VERSION,
    CatalogCache,
    CatalogLicenseCheck,
    CatalogRootScan,
    RecordKind,
    RecordSignature,
    RehuDocument,
    RehuFormatError,
    RenameCoordinator,
    RootScanOutcome,
    catalog_path_key,
)
from rehuco_core.rehu_parse_limits import MAX_FILE_BYTES

from rehuco_core_tests.concurrency import SETTLE, running, wait_until
from rehuco_core_tests.fake_directories import FakeDirEntry, FakeScandir
from rehuco_core_tests.mapped_roots import location_at, mapped, new_catalog

ROOT: Final = Path("/fake/library")

real_connect: Final = sqlite3.connect
"""The real :func:`sqlite3.connect`, bound before a test patches the module the cache shares with this one."""


def payload(title: str = "", **core: Any) -> dict[str, Any]:
    """A current-version ``.rehu`` payload whose primary source has ``title``, and ``core`` besides."""
    return {"format_version": CURRENT_FORMAT_VERSION, "core": {"sources": [{"title": title}], **core}}


class FakeTree:  # pylint: disable=too-many-instance-attributes  # one knob per seam the scan reads through
    """A declared directory tree under :data:`ROOT`, mocked at every seam a root scan reads through.

    :param mocker: pytest-mock fixture.
    """

    def __init__(self, mocker: MockerFixture) -> None:
        self.listing: dict[Path, list[FakeDirEntry]] = {ROOT: []}
        self.payloads: dict[Path, dict[str, Any] | Exception] = {}
        self.sizes: dict[Path, int] = {}
        self.mtimes: dict[Path, int] = {}
        self.links: dict[Path, tuple[int, int]] = {}
        """A record's ``(st_ino, st_nlink)``, where it is not a lone name of its own; the device is always 1."""
        self.unreadable: set[Path] = set()
        self.gone_at_end = False
        self.on_list: Callable[[Path], None] = lambda directory: None
        mocker.patch("rehuco_core.rehu_catalog.os.scandir", side_effect=self.__scandir)
        mocker.patch.object(Path, "stat", autospec=True, side_effect=self.__stat)
        self.read_bytes = mocker.patch.object(Path, "read_bytes", autospec=True, side_effect=self.__read_bytes)
        self.is_dir = mocker.patch.object(Path, "is_dir", autospec=True, side_effect=lambda path: not self.gone_at_end)
        mocker.patch.object(RehuDocument, "load", side_effect=self.__load)
        mocker.patch("rehuco_core.rehudb_scan.load_tc", side_effect=self.__load)

    def directory(self, name: str) -> None:
        """Declare a directory, relative to :data:`ROOT`."""
        path = ROOT / name
        self.listing.setdefault(path.parent, []).append(FakeDirEntry(path.name, directory=True))
        self.listing.setdefault(path, [])

    def file(self, name: str, content: dict[str, Any] | Exception | None = None, *, size: int = 10) -> None:
        """Declare a file, relative to :data:`ROOT`, holding ``content`` when it is a record."""
        path = ROOT / name
        self.listing.setdefault(path.parent, []).append(FakeDirEntry(path.name))
        self.payloads[path] = payload() if content is None else content
        self.sizes[path] = size

    def __scandir(self, directory: Path) -> FakeScandir:
        self.on_list(Path(directory))
        if Path(directory) in self.unreadable:
            raise PermissionError(directory)
        if Path(directory) not in self.listing:
            raise FileNotFoundError(directory)
        return FakeScandir(self.listing[Path(directory)])

    def __stat(self, path: Path, **_kwargs: object) -> SimpleNamespace:
        if path not in self.sizes:
            raise FileNotFoundError(path)
        inode, links = self.links.get(path, (1, 1))
        return SimpleNamespace(
            st_size=self.sizes[path], st_mtime_ns=self.mtimes.get(path, 1_000), st_dev=1, st_ino=inode, st_nlink=links
        )

    def __read_bytes(self, path: Path) -> bytes:
        return str(path).encode()

    def __load(self, path: Path | str, **_kwargs: object) -> RehuDocument:
        content = self.payloads[Path(path)]
        if isinstance(content, Exception):
            raise content
        stamp = content.get("format_version", 0)
        # what a real load reads off the file: an unstamped one is version 0
        return RehuDocument(content, Path(path), on_disk_format_version=stamp if isinstance(stamp, int) else 0)


@fixture(name="tree")
def fixture_tree(mocker: MockerFixture) -> FakeTree:
    """An empty declared tree; a test adds what it needs.

    :param mocker: pytest-mock fixture.
    :returns: the tree.
    """
    return FakeTree(mocker)


def scan(**kwargs: Any) -> Any:
    """Scan :data:`ROOT` over a fresh coordinator."""
    return CatalogRootScan(ROOT, coordinator=kwargs.pop("coordinator", RenameCoordinator()), **kwargs).scan()


def paths(result: Any) -> list[str]:
    """The root-relative paths a scan read, in its order."""
    return [record.path for record in result.records]


def signatures_of(result: Any) -> dict[str, RecordSignature]:
    """What the cache would hand the next scan after ``result`` was applied."""
    return {
        catalog_path_key(record.path): RecordSignature(record.path, record.mtime_ns, record.size, record.error)
        for record in result.records
    }


def read_paths(tree: FakeTree) -> list[Path]:
    """Every record whose bytes were read, in order."""
    return [call.args[0] for call in tree.read_bytes.call_args_list]


# region What a scan reads


def test_a_record_is_read_into_its_common_core(tree: FakeTree) -> None:
    """The fields a browser shows, the value lists, and the record's own signature.

    **Test steps:**

    * declare a folder holding a ``.rehu`` with a type, title, authors, tags, release, size and update date
    * scan the root
    * verify the scan outcome is scanned and the one record carries the path, kind, id, type and title
    * verify its dates, size, author names and merged tags, a stat signature and a hash, and no error
    """
    tree.directory("course")
    tree.file(
        "course/info.rehu",
        payload(
            "Donut",
            id="u1",
            type="tutorial",
            authors=["Ann", {"name": "Bob"}],
            advertised_tags=["3d"],
            extra_tags=["blender"],
            released="2024-03",
            current_size=55,
            updated="2026-01-01",
        ),
    )

    result = scan()

    assert result.outcome is RootScanOutcome.SCANNED
    (record,) = result.records
    assert (record.path, record.kind, record.uuid, record.type, record.title) == (
        "course/info.rehu",
        RecordKind.REHU,
        "u1",
        "tutorial",
        "Donut",
    )
    assert (record.released, record.current_size, record.updated) == ("2024-03", 55, "2026-01-01")
    assert record.authors == ("Ann", "Bob")
    assert record.tags == ("3d", "blender")
    assert (record.mtime_ns, record.size) == (1_000, 10)
    assert record.content_hash
    assert record.error is None


def test_every_sources_publisher_is_kept_the_primarys_first(tree: FakeTree) -> None:
    """``publishers`` is every source's, named once; ``publisher`` is the primary's.

    **Test steps:**

    * declare a ``.rehu`` whose sources repeat a publisher, mark another as primary and add one that is not a source
    * scan the root
    * verify ``publisher`` is the primary's
    * verify ``publishers`` names each publisher once, the primary's first
    """
    content = payload()
    content["core"]["sources"] = [
        {"title": "T", "publisher": "Second"},
        {"publisher": "First", "primary": True},
        {"publisher": "Second"},
        "not a source",
    ]
    tree.file("foo.rehu", content)

    (record,) = scan().records

    assert record.publisher == "First"
    assert record.publishers == ("First", "Second")


def test_every_other_sources_title_is_an_alternate_title(tree: FakeTree) -> None:
    """``alternate_titles`` is every source's title but the primary's, in order, each once (#756); ``title`` is the
    primary's.

    **Test steps:**

    * declare a ``.rehu`` whose primary is its second source, among sources that repeat a title, repeat the primary's,
      hold an empty one, a non-string one and none, and an entry that is not a source
    * scan the root
    * verify ``title`` is the primary's
    * verify ``alternate_titles`` holds each other title once, in source order
    """
    content = payload()
    content["core"]["sources"] = [
        {"title": "Drawing Birds"},
        {"title": "Sketching", "primary": True},
        {"title": "Café Owls"},
        {"title": "Drawing Birds"},
        {"title": "Sketching"},
        {"title": ""},
        {"title": 42},
        {"publisher": "P"},
        "not a source",
    ]
    tree.file("foo.rehu", content)

    (record,) = scan().records

    assert record.title == "Sketching"
    assert record.alternate_titles == ("Drawing Birds", "Café Owls")


def test_every_sources_store_id_is_kept_with_its_publisher_the_primarys_first(tree: FakeTree) -> None:
    """``site_ids`` pairs each source's publisher with its store id, primary first, each pair once (#675).

    **Test steps:**

    * write a record whose sources carry ids: the flagged primary second, one without a publisher, one repeated, one
      with no id, one whose id is not a string, an empty one, and an entry that is not a source
    * scan it
    * verify the pairs, the primary's first, a missing publisher read as an empty site, the rest skipped
    """
    content = payload()
    content["core"]["sources"] = [
        {"publisher": "Udemy", "site_id": "u-9"},
        {"publisher": "Fab", "site_id": "f-1", "primary": True},
        {"site_id": "x-3"},
        {"publisher": "Udemy", "site_id": "u-9"},
        {"publisher": "ArtStation"},
        {"publisher": "Bad", "site_id": 7},
        {"publisher": "Empty", "site_id": ""},
        "not a source",
    ]
    tree.file("foo.rehu", content)

    (record,) = scan().records

    assert record.site_ids == (("Fab", "f-1"), ("Udemy", "u-9"), ("", "x-3"))


def test_a_tutorial_is_read_with_its_durations_and_level(tree: FakeTree) -> None:
    """A tutorial's own fields reach its record; a reference pack's do not (#399).

    **Test steps:**

    * declare a tutorial ``.rehu`` with three durations and a level list holding a non-text entry
    * scan the root
    * verify the three durations and the level, without the non-text entry
    * verify the reference pack counts are empty
    """
    content = payload("Donut", type="tutorial")
    content["tutorial"] = {
        "advertised_duration": 3600,
        "original_duration": 3500,
        "current_duration": 1200,
        "level": ["intermediate", 7, "beginner"],
    }
    tree.file("info.rehu", content)

    (record,) = scan().records

    assert (record.advertised_duration, record.original_duration, record.current_duration) == (3600, 3500, 1200)
    assert record.level == ("intermediate", "beginner")
    assert (record.advertised_count, record.current_count) == (None, None)


def test_a_reference_pack_is_read_with_its_image_counts(tree: FakeTree) -> None:
    """A reference pack's claimed count stays the text it is; its measured count is a number (#399).

    **Test steps:**

    * declare a reference images ``.rehu`` with a text advertised count and a numeric current count
    * scan the root
    * verify the advertised count is the text and the current count the number
    * verify the tutorial duration and level are empty
    """
    content = payload("Faces", type="ReferenceImages")
    content["reference_images"] = {"advertised_count": "500+", "current_count": 480}
    tree.file("info.rehu", content)

    (record,) = scan().records

    assert (record.advertised_count, record.current_count) == ("500+", 480)
    assert (record.advertised_duration, record.level) == (None, ())


def test_an_asset_is_read_with_its_own_fields_and_formats(tree: FakeTree) -> None:
    """An asset's block reaches its record, its ``kind`` as ``asset_kind``, its formats and compatibility in the
    block's order, and its acquisition time as the store gave it (#676).

    **Test steps:**

    * declare an asset carrying every field of its block the cache stores
    * scan it
    * verify each field on the record, and no tutorial field
    """
    content = payload("Rock", type="asset")
    content["asset"] = {
        "kind": "model",
        "licenses": [
            {
                "license": "fab-standard",
                "url": "https://www.fab.com/eula",
                "original_hash": "h1",
                "changed_upstream": True,
            },
            {"license": "fab-ue-only"},
            {"license": "cc-by-4.0", "url": "https://cc", "changed_upstream": True},
        ],
        "formats": ["fbx", "blend"],
        "compatibility": {"unreal": "5.1-5.6", "blender": ">=4,<5"},
        "source_updated": "2025-02",
        "advertised_version": "1.2",
        "current_version": "1.1",
        "advertised_size": 12096296,
        "triangles": 5000,
        "advertised_triangles": "12,40-60",
        "advertised_texture_size": "1024",
        "texture_size": 4096,
        "acquired": "2024-05-03T12:34:56.789123Z",
    }
    tree.file("info.rehu", content)

    (record,) = scan().records

    assert (record.asset_kind, record.formats) == ("model", ("fbx", "blend"))
    assert record.licenses == ("fab-standard", "fab-ue-only", "cc-by-4.0")
    assert record.license_checks == (
        CatalogLicenseCheck("fab-standard", "https://www.fab.com/eula", "h1", True),
        CatalogLicenseCheck("fab-ue-only", None, None, False),
        CatalogLicenseCheck("cc-by-4.0", "https://cc", None, True),
    )
    assert record.compatibility == (("unreal", "5.1-5.6"), ("blender", ">=4,<5"))
    assert (record.source_updated, record.advertised_version, record.current_version) == ("2025-02", "1.2", "1.1")
    assert (record.advertised_size, record.triangles, record.texture_size) == (12096296, 5000, 4096)
    assert (record.advertised_triangles, record.advertised_texture_size) == ("12,40-60", "1024")
    assert record.acquired == "2024-05-03T12:34:56.789123Z"
    assert (record.advertised_duration, record.level) == (None, ())


def test_asset_keys_in_another_types_block_are_left_empty(tree: FakeTree) -> None:
    """A tutorial whose block carries an asset's keys shows none of them, its formats included (#676).

    **Test steps:**

    * declare a tutorial whose block carries ``kind``, ``formats``, ``compatibility`` and ``acquired``
    * scan it
    * verify the record's asset fields are all empty
    """
    content = payload("Donut", type="tutorial")
    content["tutorial"] = {"kind": "model", "formats": ["fbx"], "compatibility": {"a": "b"}, "acquired": "2024"}
    tree.file("info.rehu", content)

    (record,) = scan().records

    assert (record.asset_kind, record.formats, record.compatibility, record.acquired) == (None, (), (), None)


def test_a_field_its_type_does_not_declare_is_left_empty(tree: FakeTree) -> None:
    """A stray count in a tutorial's block, or a block under a type with no fields of its own, shows in no column.

    **Test steps:**

    * declare a tutorial whose block also carries ``current_count``, and a collection whose block carries a duration
    * verify the tutorial's count and the collection's duration are both empty
    """
    tutorial = payload("Donut", type="tutorial")
    tutorial["tutorial"] = {"current_count": 3, "current_duration": 60}
    collection = payload("Series", type="collection")
    collection["collection"] = {"current_duration": 60}
    tree.file("a.rehu", tutorial)
    tree.file("b.rehu", collection)

    first, second = scan().records

    assert (first.current_duration, first.current_count) == (60, None)
    assert second.current_duration is None


def test_a_license_address_is_mirrored_as_a_scan_reads_it(tree: FakeTree) -> None:
    """The cache keeps a license's address stripped, as a check compares it, so a hand-edited address with spaces around
    it is not named for a check that can never settle it (#725).

    **Test steps:**

    * scan an asset whose licenses state an address with spaces around it, and a blank one
    * verify the mirrored address is stripped, and a blank one is none
    """
    content = payload("Rock", type="asset")
    content["asset"] = {
        "kind": "model",
        "licenses": [{"license": "fab-standard", "url": " https://a "}, {"license": "cc-by-4.0", "url": "  "}],
    }
    tree.file("info.rehu", content)

    (record,) = scan().records

    assert record.license_checks == (
        CatalogLicenseCheck("fab-standard", "https://a", None, False),
        CatalogLicenseCheck("cc-by-4.0", None, None, False),
    )


def test_scanned_type_fields_round_trip_through_the_cache(tree: FakeTree, mocker: MockerFixture) -> None:
    """What a scan read of a tutorial and a reference pack is what the cache reads back (#399).

    **Test steps:**

    * scan a tutorial with its durations and levels and a reference pack with its counts
    * apply the scan to a fresh in-memory cache and read its rows
    * verify each row's record equals the scanned one
    """
    mocker.patch("rehuco_core.rehudb.sqlite3.connect", side_effect=lambda *_a, **_k: real_connect(":memory:"))
    mocker.patch.object(Path, "mkdir", autospec=True)
    tutorial = payload("Donut", type="tutorial")
    tutorial["tutorial"] = {"advertised_duration": 3600, "current_duration": 1200, "level": ["any"]}
    pack = payload("Faces", type="reference_images")
    pack["reference_images"] = {"advertised_count": "500+", "current_count": 480}
    tree.file("a.rehu", tutorial)
    tree.file("b.rehu", pack)
    rehuco = new_catalog()
    rehuco.add_root(location_at(ROOT))
    result = scan()

    with CatalogCache.open(Path("/fake/cache/x.rehudb")) as cache:
        cache.reconcile_roots(mapped(rehuco))
        assert cache.apply_root_scan(mapped(rehuco)[0].root_id, result.records)
        rows = cache.rows()

    assert [row.record for row in rows] == list(result.records)
    assert (rows[0].record.level, rows[1].record.advertised_count) == (("any",), "500+")


def test_a_legacy_record_is_read_only_where_no_rehu_covers_it(tree: FakeTree) -> None:
    """A converted ``foo.tc`` beside its ``foo.rehu`` is not a second resource; a lone one, or a nested
    ``info.tc``, is.

    **Test steps:**

    * declare an ``info.rehu`` beside an ``info.tc``, a lone ``Foo.TC``, and an ``info.tc`` in a subfolder
    * scan the root
    * verify the covered ``info.tc`` is not a record, and the others come back with the right kinds
    * verify two legacy records are counted
    """
    tree.file("info.rehu")
    tree.file("info.tc")
    tree.file("Foo.TC")
    tree.directory("sub")
    tree.file("sub/info.tc")

    result = scan()

    assert paths(result) == ["Foo.TC", "info.rehu", "sub/info.tc"]
    assert [record.kind for record in result.records] == [RecordKind.TC, RecordKind.REHU, RecordKind.TC]
    assert result.legacy_records == 2


def test_a_record_carries_the_format_version_of_its_file(tree: FakeTree) -> None:
    """A ``.rehu``'s own stamp, ``0`` for an unstamped one; a legacy ``.tc`` and an unreadable ``.rehu`` have none
    (#379).

    **Test steps:**

    * declare a current ``.rehu``, an unstamped one, a legacy ``.tc`` and a ``.rehu`` that fails to parse
    * scan the root
    * verify each record's format version is the current one, ``0``, or none for the legacy and broken ones
    """
    tree.file("current.rehu")
    tree.file("unstamped.rehu", {"core": {"sources": [{"title": "Old"}]}})
    tree.file("legacy.tc", {"core": {}})
    tree.file("broken.rehu", RehuFormatError("Not JSON"))

    result = scan()

    versions = {record.path: record.format_version for record in result.records}
    assert versions == {
        "broken.rehu": None,
        "current.rehu": CURRENT_FORMAT_VERSION,
        "legacy.tc": None,
        "unstamped.rehu": 0,
    }


def test_an_unparsable_record_keeps_a_row_with_the_reason(tree: FakeTree) -> None:
    """Reported, not fatal: the scan goes on to the next record.

    **Test steps:**

    * declare a ``.rehu`` that fails to parse and a good one
    * scan the root
    * verify the bad record carries the error and a hash
    * verify the good record is read and one unreadable record is counted
    """
    tree.file("bad.rehu", RehuFormatError("Not JSON"))
    tree.file("good.rehu", payload("Good"))

    result = scan()

    bad, good = result.records
    assert bad.error == "Not JSON"
    assert bad.content_hash
    assert good.title == "Good"
    assert result.unreadable_records == 1


def test_a_record_that_vanished_after_its_listing_keeps_a_row_with_the_reason(tree: FakeTree) -> None:
    """A stat that fails is a reason like any other.

    **Test steps:**

    * declare a ``.rehu`` and remove its size so its stat fails
    * scan the root
    * verify the record carries an error and an empty hash
    """
    tree.file("gone.rehu")
    del tree.sizes[ROOT / "gone.rehu"]

    (record,) = scan().records

    assert record.error is not None
    assert record.content_hash == ""


def test_an_oversized_record_is_refused_without_being_read(tree: FakeTree) -> None:
    """The parse limit is applied before the bytes are hashed, so a stray huge file costs a stat.

    **Test steps:**

    * declare a ``.rehu`` one byte over the size limit
    * scan the root
    * verify the record carries an error and its size
    * verify its bytes were never read
    """
    tree.file("huge.rehu", size=MAX_FILE_BYTES + 1)

    (record,) = scan().records

    assert record.error is not None
    assert record.size == MAX_FILE_BYTES + 1
    tree.read_bytes.assert_not_called()


def test_progress_counts_records_as_they_are_read(tree: FakeTree, mocker: MockerFixture) -> None:
    """A running count, since a first scan has no total to show a percentage of.

    **Test steps:**

    * declare two records and scan the root with a progress callback
    * verify the callback was called with 1, then 2
    """
    tree.file("a.rehu")
    tree.file("b.rehu")
    progress = mocker.Mock()

    scan(progress=progress)

    assert [call.args for call in progress.call_args_list] == [(1,), (2,)]


def test_the_checkpoint_runs_for_every_directory_and_every_record(tree: FakeTree, mocker: MockerFixture) -> None:
    """A cancel bites within one listing or one read.

    **Test steps:**

    * declare a subfolder with one record and a second record beside it, and scan the root with a checkpoint callback
    * verify the checkpoint ran four times, once for each of two directories and two records
    """
    tree.directory("sub")
    tree.file("sub/a.rehu")
    tree.file("b.rehu")
    checkpoint = mocker.Mock()

    scan(checkpoint=checkpoint)

    assert checkpoint.call_count == 4


# endregion

# region Incremental


def test_a_rescan_reads_only_what_changed_or_is_new(tree: FakeTree) -> None:
    """An unchanged record is a stat; one whose time or size moved is read again, as is one the cache never had;
    one that vanished is in neither list, which is what lets the cache sweep it.

    **Test steps:**

    * scan four records, and keep their signatures
    * touch one, resize another, delete the third, add a fifth
    * rescan against the signatures; verify which were read and which were reported unchanged
    """
    for name in ("same.rehu", "touched.rehu", "resized.rehu", "gone.rehu"):
        tree.file(name, payload("Old"))
    known = signatures_of(scan())
    tree.mtimes[ROOT / "touched.rehu"] = 2_000
    tree.sizes[ROOT / "resized.rehu"] = 11
    tree.payloads[ROOT / "touched.rehu"] = payload("Touched")
    tree.listing[ROOT] = [entry for entry in tree.listing[ROOT] if entry.name != "gone.rehu"]
    tree.file("new.rehu", payload("New"))
    tree.read_bytes.reset_mock()

    result = scan(known=known)

    assert paths(result) == ["new.rehu", "resized.rehu", "touched.rehu"]
    assert [record.title for record in result.records] == ["New", "Old", "Touched"]
    assert result.unchanged == ("same.rehu",)
    assert ROOT / "same.rehu" not in read_paths(tree)


def test_a_row_that_could_not_be_read_or_was_cleared_is_read_again(tree: FakeTree) -> None:
    """An error row is asked again in case it now reads; a signature a schema step cleared matches no file.

    **Test steps:**

    * declare two records, and known signatures for them: one with an error, one cleared to time zero
    * scan the root with those signatures known
    * verify both records are read again
    * verify none is reported as unchanged
    """
    tree.file("bad.rehu", payload("Fixed"))
    tree.file("stale.rehu", payload("Stale"))
    known = {
        catalog_path_key("bad.rehu"): RecordSignature("bad.rehu", 1_000, 10, "Not JSON"),
        catalog_path_key("stale.rehu"): RecordSignature("stale.rehu", 0, 10),
    }

    result = scan(known=known)

    assert [record.title for record in result.records] == ["Fixed", "Stale"]
    assert not result.unchanged


def test_a_known_record_that_vanished_after_its_listing_keeps_a_row_with_the_reason(tree: FakeTree) -> None:
    """A stat that fails is no match: the record goes to the reader, which names why.

    **Test steps:**

    * declare a record, scan it once and keep its signatures, then remove its size so its stat fails
    * scan the root again with those signatures known
    * verify the record is read again and carries an error
    """
    tree.file("gone.rehu")
    known = signatures_of(scan())
    del tree.sizes[ROOT / "gone.rehu"]

    (record,) = scan(known=known).records

    assert record.error is not None


def test_progress_counts_every_record_whether_read_or_not(tree: FakeTree, mocker: MockerFixture) -> None:
    """The count the job sets against the previous total includes the records skipped.

    **Test steps:**

    * declare two records, scan once and keep the signatures, then change the second's time
    * scan again with those signatures known and a progress callback
    * verify the callback was called with 1, then 2, though only one record was read
    """
    tree.file("a.rehu")
    tree.file("b.rehu")
    known = signatures_of(scan())
    tree.mtimes[ROOT / "b.rehu"] = 2_000
    progress = mocker.Mock()

    scan(known=known, progress=progress)

    assert [call.args for call in progress.call_args_list] == [(1,), (2,)]


def test_only_a_record_with_several_names_and_a_real_inode_carries_an_identity(tree: FakeTree) -> None:
    """A lone file has no identity to share; a file on a share reporting a zero inode has none to trust, so two such
    files are never taken for one (#498).

    **Test steps:**

    * declare a lone record, a hardlinked one, and two hardlinked records reporting inode 0
    * verify only the hardlinked one with a real inode carries an identity, and nothing is dropped
    """
    for name in ("lone.rehu", "linked.rehu", "zero1.rehu", "zero2.rehu"):
        tree.file(name)
    tree.links[ROOT / "linked.rehu"] = (5, 2)
    tree.links[ROOT / "zero1.rehu"] = (0, 2)
    tree.links[ROOT / "zero2.rehu"] = (0, 2)

    result = scan()

    assert result.identities == {"linked.rehu": "1:5"}
    assert len(result.records) == 4
    assert not result.hardlinked


# endregion

# region Descent


def test_records_nested_inside_a_tutorial_are_found_by_every_scan(tree: FakeTree) -> None:
    """No type ends the descent (#373): a nested ``info.rehu`` and a file-scoped record deep inside a tutorial are
    resources of their own, as the content walk treats them (#254), and a rescan still reaches them.

    **Test steps:**

    * declare a tutorial with a nested ``info.rehu`` and a deeper ``<stem>.rehu``
    * scan; verify all three are read
    * rescan against the first scan's rows; verify all three are found, unchanged
    """
    tree.directory("course")
    tree.file("course/info.rehu", payload("Course", type="tutorial"))
    tree.directory("course/foo")
    tree.directory("course/foo/bar")
    tree.file("course/foo/bar/info.rehu", payload("Nested"))
    tree.file("course/foo/bonus.rehu", payload("Bonus"))

    first = scan()
    rescan = scan(known=signatures_of(first))

    nested = ["course/info.rehu", "course/foo/bonus.rehu", "course/foo/bar/info.rehu"]
    assert paths(first) == nested
    assert rescan.unchanged == tuple(nested)


# endregion

# region Online and offline


def test_a_root_that_does_not_list_is_offline_and_nothing_is_read(tree: FakeTree) -> None:
    """Offline is not empty: the result says so, and carries nothing to apply.

    **Test steps:**

    * declare a record and make the root itself unlistable
    * scan the root
    * verify the outcome is offline, the result is not applicable and it holds no records
    """
    tree.file("a.rehu")
    tree.unreadable.add(ROOT)

    result = scan()

    assert result.outcome is RootScanOutcome.OFFLINE
    assert not result.applicable
    assert not result.records


def test_a_root_that_goes_away_before_the_end_is_not_applied(tree: FakeTree) -> None:
    """A mount dropping mid-walk looks like folders vanishing; the probe at the end tells them apart.

    **Test steps:**

    * declare a record and make the root look gone at the end of the walk
    * scan the root
    * verify the outcome is went-offline, the result is not applicable and it holds no records
    """
    tree.file("a.rehu")
    tree.gone_at_end = True

    result = scan()

    assert result.outcome is RootScanOutcome.WENT_OFFLINE
    assert not result.applicable
    assert not result.records


def test_an_unreadable_branch_under_an_online_root_is_named_and_contributes_nothing(tree: FakeTree) -> None:
    """A root is wholly online: what a branch would not show is not kept.

    **Test steps:**

    * declare a record under a folder that cannot be listed, and another record beside it
    * scan the root
    * verify the result is applicable and holds only the readable record
    * verify the unreadable folder is named
    """
    tree.directory("away")
    tree.file("away/lost.rehu")
    tree.file("kept.rehu")
    tree.unreadable.add(ROOT / "away")

    result = scan()

    assert result.applicable
    assert paths(result) == ["kept.rehu"]
    assert result.unreadable_branches == (ROOT / "away",)


# endregion

# region Renames


@mark.parametrize("incremental", [False, True], ids=["full", "incremental"])
def test_a_directory_scoped_rename_succeeds_while_the_scan_is_inside_that_directory(
    tree: FakeTree, mocker: MockerFixture, incremental: bool
) -> None:
    """The scan is parked inside ``old/``'s listing when the rename arrives: the rename waits out that one
    listing rather than the scan, and the record the scan then reads is found under its new name. A rescan that
    knew it under the old one reads it again rather than reporting a row the rename has not reached unchanged.

    **Test steps:**

    * park the scan inside ``old/``'s listing
    * rename ``old/info.rehu``'s folder on another thread; check it waits
    * let the listing finish; check the rename lands and the record is read from ``new/``
    """
    mocker.patch.object(Path, "is_file", autospec=True, return_value=True)
    mocker.patch.object(Path, "exists", autospec=True, return_value=False)
    renamed = mocker.patch.object(Path, "rename", autospec=True)
    tree.directory("old")
    tree.file("old/info.rehu", payload("Moved"))
    tree.payloads[ROOT / "new/info.rehu"] = tree.payloads[ROOT / "old/info.rehu"]
    tree.sizes[ROOT / "new/info.rehu"] = 10
    inside, proceed = Event(), Event()

    def park(directory: Path) -> None:
        if directory == ROOT / "old":
            inside.set()
            proceed.wait(SETTLE)

    tree.on_list = park
    coordinator = RenameCoordinator()
    known = {catalog_path_key("old/info.rehu"): RecordSignature("old/info.rehu", 1_000, 10)} if incremental else None
    results: list[Any] = []

    with running(lambda: results.append(scan(coordinator=coordinator, known=known))):
        assert inside.wait(SETTLE)
        with running(lambda: coordinator.rename(ROOT / "old/info.rehu", "new")):
            assert wait_until(lambda: coordinator.yield_wanted)
            renamed.assert_not_called()
            proceed.set()
            assert wait_until(lambda: renamed.called)
        assert wait_until(lambda: bool(results))

    assert len(results) == 1
    result = results[0]
    assert paths(result) == ["new/info.rehu"]
    assert result.records[0].title == "Moved"


def test_the_root_itself_renamed_at_the_very_end_still_yields_root_relative_paths(
    tree: FakeTree, mocker: MockerFixture
) -> None:
    """The root and its records are read under one hold, so a rename asked for while the scan probes its
    root waits for the probe and the result is wholly pre-rename -- never an old root paired with records
    already moved, which is a ``ValueError`` out of ``relative_to``.

    **Test steps:**

    * declare a record at the root, and make the scan's final root probe wait until released
    * run the scan on a thread, and once it is probing ask the coordinator to rename the record on another
    * release the probe when the rename is waiting, and wait for the scan's result
    * verify one result, scanned, with the root as it was and the record's path relative to it
    """
    mocker.patch.object(Path, "is_file", autospec=True, return_value=True)
    mocker.patch.object(Path, "exists", autospec=True, return_value=False)
    mocker.patch.object(Path, "rename", autospec=True)
    tree.file("info.rehu", payload("Root resource"))
    coordinator = RenameCoordinator()
    probed, proceed = Event(), Event()

    def probing(path: Path) -> bool:
        del path
        probed.set()
        proceed.wait(SETTLE)
        return True

    tree.is_dir.side_effect = probing
    results: list[Any] = []

    with running(lambda: results.append(CatalogRootScan(ROOT, coordinator=coordinator).scan())):
        assert probed.wait(SETTLE)
        with running(lambda: coordinator.rename(ROOT / "info.rehu", "moved")):
            assert wait_until(lambda: coordinator.yield_wanted)
            proceed.set()
        assert wait_until(lambda: bool(results))

    assert len(results) == 1
    assert results[0].outcome is RootScanOutcome.SCANNED
    assert results[0].root == ROOT
    assert paths(results[0]) == ["info.rehu"]


# endregion
