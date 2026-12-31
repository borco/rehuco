"""Tests for the scan sidecar (#323): its names, its schema, what it refuses to touch, and what it reads back.

The files are real ones under ``tmp_path``: what is tested is SQLite's handling of them.
"""

import shutil
import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import Final

from pytest import fixture, mark, raises
from pytest_mock import MockerFixture
from rehuco_core import (
    SCAN_APPLICATION_ID,
    BlurBox,
    BlurClass,
    ContentImageEntry,
    ImageScan,
    ListedImage,
    ModelIdentity,
    ScanKey,
    ScannedImage,
    ScanSidecar,
    ScanSidecarError,
    StepFindings,
    StepRecord,
    WorkingImage,
    is_scan_sidecar_name,
    read_sidecar,
    scan_dump,
    scan_key,
    scan_sidecar_owner,
    scan_sidecar_path,
)
from rehuco_core.migrations import rehuimg
from rehuco_core.scan_sidecar import listed_images

FIRST: Final[ScanKey] = ("a/one.jpg", 100, "ffffffff", 0)
SECOND: Final[ScanKey] = ("two.jpg", 200, "", 1_766_000_000_123_456_789)

WORKING: Final = WorkingImage(512, 512, 341, b"RIFF-one")


@fixture(name="sidecar_path")
def fixture_sidecar_path(tmp_path: Path) -> Path:
    """Where a test's sidecar goes: beside an ``info.rehu`` that need not be there.

    :param tmp_path: the test's folder.
    :returns: the path.
    """
    return scan_sidecar_path(tmp_path / "info.rehu")


def write(path: Path, *images: ScannedImage) -> None:
    """Write results to a sidecar.

    :param path: the sidecar.
    :param images: the results.
    """
    with ScanSidecar.open_to_write(path) as sidecar:
        sidecar.write(images)


def raw(path: Path, statement: str) -> None:
    """Run one statement on a file, past the sidecar's own rules.

    :param path: the file.
    :param statement: the SQL.
    """
    connection = sqlite3.connect(path, autocommit=True)
    connection.execute(statement)
    connection.close()


# region Names


@mark.parametrize(
    ("filename", "owner"),
    [
        ("info.rehuimg", "info"),
        ("Hands Pack.REHUIMG", "Hands Pack"),
        ("info.rehuimg-journal", "info"),
        (".rehuimg", None),
        ("info.rehu", None),
        ("rehuimg", None),
    ],
)
def test_a_sidecar_and_its_journal_are_known_by_name(filename: str, owner: str | None) -> None:
    """A scan sidecar, and the journal SQLite puts beside it, belong to the record of their stem.

    **Test steps:**

    * ask whose sidecar each name is, and whether it is one
    * verify the stem, in the case the disk spells it, and ``None`` for anything else
    """
    assert scan_sidecar_owner(filename) == owner
    assert is_scan_sidecar_name(filename) is (owner is not None)


def test_a_name_that_is_no_utf8_is_stored_escaped() -> None:
    """A POSIX file name that is no valid UTF-8 makes a key SQLite can store, the same one each time.

    **Test steps:**

    * make the key of a loose image whose name holds a surrogate, and of an ordinary one
    * verify the first is escaped to plain text and the second unchanged
    """
    broken = ContentImageEntry(None, "caf\udce9.jpg", 1, file=Path("x"), mtime=2)
    plain = ContentImageEntry(None, "café.jpg", 1, file=Path("x"), mtime=2)

    assert scan_key(broken) == ("caf\\udce9.jpg", 1, "", 2)
    assert scan_key(plain) == ("café.jpg", 1, "", 2)


# endregion

# region Writing and reading


def test_results_are_read_back(sidecar_path: Path) -> None:
    """Every kind of result comes back as written, with a working image's measurements but not its bytes.

    **Test steps:**

    * write a scanned image, a header-only one and a broken one
    * verify the rows, the finished ones being the scanned at its own size and the broken
    * verify the first has working image bytes and the others none
    """
    third: ScanKey = ("bad.jpg", 3, "00000003", 0)
    write(
        sidecar_path,
        ScannedImage(FIRST, 3000, 2000, "abc", working=WORKING),
        ScannedImage(SECOND, 40, 30),
        ScannedImage(third, xxh3="def", error="broken"),
    )

    sidecar = ScanSidecar.open_to_read(sidecar_path)
    assert sidecar is not None
    with sidecar:
        scans = sidecar.scans()
        assert sidecar.version == rehuimg.CURRENT_VERSION
        assert sidecar.working_image(FIRST) == WORKING.webp
        assert sidecar.working_image(SECOND) is None
    assert scans == {
        FIRST: ImageScan(3000, 2000, "abc", None, 512, 512, 341, len(WORKING.webp)),
        SECOND: ImageScan(40, 30),
        third: ImageScan(xxh3="def", error="broken"),
    }
    assert [scans[key].is_finished(512) for key in (FIRST, SECOND, third)] == [True, False, True]
    assert not scans[FIRST].is_finished(256)


def test_a_new_result_replaces_the_old_one(sidecar_path: Path) -> None:
    """Writing an image again keeps one row of it, and takes its working image away when the new result has none.

    **Test steps:**

    * write an image, then again with another working image, then as broken
    * verify the row and the working image after each
    """
    write(sidecar_path, ScannedImage(FIRST, 3000, 2000, "abc", working=WORKING))
    write(sidecar_path, ScannedImage(FIRST, 3000, 2000, "abc", working=WorkingImage(256, 256, 171, b"small")))
    with ScanSidecar.open_to_write(sidecar_path) as sidecar:
        assert sidecar.scans() == {FIRST: ImageScan(3000, 2000, "abc", None, 256, 256, 171, 5)}
        assert sidecar.working_image(FIRST) == b"small"

        sidecar.write([ScannedImage(FIRST, error="broken")])

        assert sidecar.scans() == {FIRST: ImageScan(error="broken")}
        assert sidecar.working_image(FIRST) is None


def test_a_size_alone_takes_nothing_away(sidecar_path: Path) -> None:
    """A size read off a header says nothing of the image's bytes, so what a scan found of them stays (#801).

    **Test steps:**

    * write a scanned image, then its size alone, then the size alone of an image never seen
    * verify the first keeps its XXH3 and working image under the new size, and the second has its size
    """
    write(sidecar_path, ScannedImage(FIRST, 3000, 2000, "abc", working=WORKING))
    with ScanSidecar.open_to_write(sidecar_path) as sidecar:
        before = sidecar.scans()[FIRST]

        sidecar.write([ScannedImage(FIRST, 2000, 3000), ScannedImage(SECOND, 10, 20)])

        assert sidecar.scans() == {FIRST: replace(before, width=2000, height=3000), SECOND: ImageScan(10, 20)}
        assert sidecar.working_image(FIRST) == WORKING.webp


def test_a_dropped_image_takes_its_working_image_along(sidecar_path: Path) -> None:
    """Forgetting an image leaves no working image behind.

    **Test steps:**

    * write two images and drop the first
    * verify only the second is left, and the working images' table is empty
    """
    write(sidecar_path, ScannedImage(FIRST, 1, 1, "abc", working=WORKING), ScannedImage(SECOND, 2, 2))

    with ScanSidecar.open_to_write(sidecar_path) as sidecar:
        sidecar.drop([FIRST])
        assert list(sidecar.scans()) == [SECOND]

    connection = sqlite3.connect(sidecar_path)
    assert connection.execute("SELECT count(*) FROM working_images").fetchone() == (0,)
    connection.close()


def test_an_image_is_stamped_by_the_steps_that_ran(sidecar_path: Path) -> None:
    """A stamp replaces the step's older one, never a newer one, and leaves the others; an image with no row gets none,
    and a dropped one loses its own (#803).

    **Test steps:**

    * stamp a written image by two steps, then by a newer version of one, and an image that is not in the file
    * stamp the first by the older version again, as a machine that has not seen the newer one would
    * verify the stamps read back
    * drop the image, write it again, and verify it has none
    """
    known, unknown = ("a.jpg", 1, "00000001", 0), ("b.jpg", 2, "00000002", 0)
    with ScanSidecar.open_to_write(sidecar_path) as sidecar:
        sidecar.write([ScannedImage(known, 40, 30)])
        sidecar.stamp({known: {"tag": StepRecord(1), "redact": StepRecord(1)}})
        assert sidecar.stamp({known: {"tag": StepRecord(2)}, unknown: {"tag": StepRecord(2)}}) == {unknown}
        sidecar.stamp({known: {"tag": StepRecord(1)}})
        assert sidecar.stamps() == {known: {"tag": StepRecord(2), "redact": StepRecord(1)}}

        sidecar.drop([known])
        sidecar.write([ScannedImage(known, 40, 30)])
        assert not sidecar.stamps()


def test_a_covered_part_kept_by_an_earlier_build_is_no_region(sidecar_path: Path) -> None:
    """Its row is skipped when read, the image still one that was looked at, and gone with the step's next run.

    **Test steps:**

    * stamp an image with two regions, and mark one of them as a covered part, as an earlier build wrote it
    * verify the other alone is read
    * stamp the image by a newer version of the step, and verify the file has the new region's row alone
    """
    known = ("a.jpg", 1, "00000001", 0)
    bare = BlurBox(BlurClass.FEMALE_NIPPLES, 0.75, 0.25, 0.125, 0.5, 0.375)
    other = BlurBox(BlurClass.MALE_GENITALS, 0.5, 0.0, 0.5, 1.0, 1.0)
    with ScanSidecar.open_to_write(sidecar_path) as sidecar:
        sidecar.write([ScannedImage(known, 40, 30)])
        sidecar.stamp({known: {"redact": StepRecord(1, findings=StepFindings(blur_boxes=(bare, other)))}})
    raw(sidecar_path, "UPDATE blur_boxes SET exposed = 0 WHERE class = 'male_genitals'")

    with ScanSidecar.open_to_write(sidecar_path) as sidecar:
        assert sidecar.stamps() == {known: {"redact": StepRecord(1, findings=StepFindings(blur_boxes=(bare,)))}}
        sidecar.stamp({known: {"redact": StepRecord(2, findings=StepFindings(blur_boxes=(bare,)))}})

    connection = sqlite3.connect(sidecar_path)
    assert connection.execute("SELECT class, exposed FROM blur_boxes").fetchall() == [("female_nipples", 1)]
    connection.close()


def test_a_member_is_found_again_whatever_archive_holds_it(sidecar_path: Path) -> None:
    """A member and a loose image share the table, each found by what its container or its folder says of it; a member
    in another archive with the same name, size and value is the same image, and one of another value is not.

    **Test steps:**

    * write a member of one zip and a loose image
    * ask for the member as another zip has it, for a changed one, and for the loose image at another date
    * verify only the first is found
    """
    member = ContentImageEntry(Path("a.zip"), "one.jpg", 10, 0xAB)
    loose = ContentImageEntry(None, "two.jpg", 20, file=Path("two.jpg"), mtime=5)
    write(sidecar_path, ScannedImage(scan_key(member), 1, 1), ScannedImage(scan_key(loose), 2, 2))

    found = read_sidecar(sidecar_path.with_suffix(".rehu"), ScanSidecar.scans, {})

    assert found == {("one.jpg", 10, "000000ab", 0): ImageScan(1, 1), ("two.jpg", 20, "", 5): ImageScan(2, 2)}
    assert scan_key(replace(member, archive=Path("b.zip"))) in found
    assert scan_key(replace(member, crc=0xAC)) not in found
    assert scan_key(replace(loose, mtime=6)) not in found


def test_a_listing_is_read_back_in_order(sidecar_path: Path) -> None:
    """The listing keeps the browse order, an image a pack holds twice, and one nothing is known of yet; another
    listing takes its place whole, and the rows stay.

    **Test steps:**

    * write one image, then a listing of it twice around an image that has no row
    * verify the listing, and that the unknown image got an empty row
    * replace it with a shorter one, and verify the listing and that both rows are still there
    """
    write(sidecar_path, ScannedImage(FIRST, 1, 1))
    listing = (ListedImage("a.zip", FIRST), ListedImage("", SECOND), ListedImage("sub/b.zip", FIRST))

    with ScanSidecar.open_to_write(sidecar_path) as sidecar:
        assert not sidecar.listing()
        sidecar.replace_listing(listing)
        assert sidecar.listing() == listing
        assert sidecar.scans() == {FIRST: ImageScan(1, 1), SECOND: ImageScan()}

        sidecar.replace_listing(listing[1:2])
        assert sidecar.listing() == listing[1:2]
        assert list(sidecar.scans()) == [FIRST, SECOND]


def test_a_records_images_are_listed_by_their_archives() -> None:
    """An archive is named relative to the record's folder, and a loose image by none.

    **Test steps:**

    * list a member of an archive in a subfolder and a loose image
    * verify each place
    """
    folder = Path("/packs/hands")
    member = ContentImageEntry(folder / "sub" / "a.zip", "one.jpg", 10, 1)
    loose = ContentImageEntry(None, "sub/two.jpg", 20, file=folder / "sub" / "two.jpg", mtime=5)

    assert listed_images([member, loose], folder / "info.rehu") == (
        ListedImage("sub/a.zip", scan_key(member)),
        ListedImage("", scan_key(loose)),
    )


def test_a_batch_that_fails_leaves_the_file_as_it_was(sidecar_path: Path) -> None:
    """A batch is one transaction: a failure in the middle of it writes none of it.

    **Test steps:**

    * write one image, then a batch whose second result cannot be stored
    * verify the batch raised and only the first image is there
    """
    write(sidecar_path, ScannedImage(FIRST, 1, 1))

    with raises(sqlite3.Error):
        write(sidecar_path, ScannedImage(SECOND, 2, 2), ScannedImage((None, 1, "", 1)))  # type: ignore[arg-type]

    assert read_sidecar(sidecar_path.with_suffix(".rehu"), ScanSidecar.scans, {}) == {FIRST: ImageScan(1, 1)}


def test_a_transaction_sqlite_already_rolled_back_raises_its_own_error(sidecar_path: Path) -> None:
    """After some failures SQLite rolls back by itself; what is raised is still the failure, not that there is nothing
    to roll back.

    **Test steps:**

    * write a batch whose results roll the transaction back and then raise
    * verify that error is the one raised
    """
    with ScanSidecar.open_to_write(sidecar_path) as sidecar:

        def failing():  # type: ignore[no-untyped-def]
            sidecar._ScanSidecar__connection.execute("ROLLBACK")  # type: ignore[attr-defined]  # pylint: disable=protected-access
            raise sqlite3.OperationalError("disk full")
            yield  # pylint: disable=unreachable

        with raises(sqlite3.OperationalError, match="disk full"):
            sidecar.write(failing())


def test_nothing_but_the_file_is_left_after_a_write(sidecar_path: Path) -> None:
    """The journal is a rollback one, gone with the write: a WAL would not work over a share.

    **Test steps:**

    * write a file whose journal mode somebody turned to WAL
    * verify the mode is back and the folder holds the sidecar alone
    """
    write(sidecar_path, ScannedImage(FIRST, 1, 1))
    raw(sidecar_path, "PRAGMA journal_mode = WAL")

    write(sidecar_path, ScannedImage(SECOND, 2, 2))

    connection = sqlite3.connect(sidecar_path)
    assert connection.execute("PRAGMA journal_mode").fetchone() == ("delete",)
    connection.close()
    assert [path.name for path in sidecar_path.parent.iterdir()] == ["info.rehuimg"]


# endregion

# region What is and is not ours


def test_no_file_reads_as_no_scan(sidecar_path: Path) -> None:
    """Reading where there is no sidecar answers that there is none, and makes none.

    **Test steps:**

    * open a missing sidecar for reading
    * verify the answer, and that no file was made
    """
    assert ScanSidecar.open_to_read(sidecar_path) is None
    assert read_sidecar(sidecar_path.with_suffix(".rehu"), ScanSidecar.scans, None) is None
    assert not sidecar_path.exists()


def test_an_empty_file_is_ours(sidecar_path: Path) -> None:
    """What a crash while creating a sidecar leaves is an empty file: it reads as none and is filled by a write.

    **Test steps:**

    * open an empty file for reading, then write to it
    * verify there was no scan before and there is one after
    """
    sidecar_path.touch()
    assert ScanSidecar.open_to_read(sidecar_path) is None

    write(sidecar_path, ScannedImage(FIRST, 1, 1))

    assert read_sidecar(sidecar_path.with_suffix(".rehu"), ScanSidecar.scans, {}) == {FIRST: ImageScan(1, 1)}


def foreign_database(path: Path) -> None:
    """Write another program's database.

    :param path: where.
    """
    raw(path, "CREATE TABLE notes (text TEXT)")


def no_database(path: Path) -> None:
    """Write a file that is no database.

    :param path: where.
    """
    path.write_bytes(b"holiday pictures " * 100)


def newer_version(path: Path) -> None:
    """Write a sidecar of a version this build does not know.

    :param path: where.
    """
    write(path, ScannedImage(FIRST, 1, 1))
    raw(path, f"PRAGMA user_version = {rehuimg.CURRENT_VERSION + 1}")


@mark.parametrize(
    ("make", "reason"),
    [
        (foreign_database, "another program's file"),
        (no_database, "not a scan file"),
        (newer_version, "a newer version of the app"),
    ],
)
def test_a_file_that_is_not_ours_is_left_alone(sidecar_path: Path, make: object, reason: str) -> None:
    """Another program's database, a file that is none, and a newer version's sidecar are refused with the reason,
    whether to read or to write, their bytes untouched; a surface asking for a scan is told there is none.

    **Test steps:**

    * put each at a sidecar's name, and open it both ways
    * verify each refusal names the reason, the file is byte for byte the same, and a lenient read answers *none*
    """
    make(sidecar_path)  # type: ignore[operator]
    before = sidecar_path.read_bytes()

    with raises(ScanSidecarError, match=reason):
        ScanSidecar.open_to_read(sidecar_path)
    with raises(ScanSidecarError, match=reason):
        ScanSidecar.open_to_write(sidecar_path)

    assert sidecar_path.read_bytes() == before
    assert read_sidecar(sidecar_path.with_suffix(".rehu"), ScanSidecar.scans, None) is None


def test_an_older_version_is_brought_up_by_a_write(sidecar_path: Path, mocker: MockerFixture) -> None:
    """A sidecar an older build wrote reads as none until a write walks it through the steps it is missing, its rows
    kept.

    **Test steps:**

    * write a sidecar, then add a step to the chain
    * verify it reads as none, and after a write it is stamped with the new version and holds both rows
    """
    write(sidecar_path, ScannedImage(FIRST, 1, 1))
    newer = rehuimg.CURRENT_VERSION + 1
    chain = (*rehuimg.CHAIN, (newer, lambda connection: connection.execute("ALTER TABLE images ADD COLUMN note TEXT")))
    mocker.patch.object(rehuimg, "CHAIN", chain)
    mocker.patch.object(rehuimg, "CURRENT_VERSION", newer)
    assert ScanSidecar.open_to_read(sidecar_path) is None

    write(sidecar_path, ScannedImage(SECOND, 2, 2))

    with ScanSidecar.open_to_write(sidecar_path) as sidecar:
        assert sidecar.version == newer
        assert list(sidecar.scans()) == [FIRST, SECOND]


def test_a_version_1_file_is_rewritten_empty(sidecar_path: Path) -> None:
    """Version 1 was never released, so its rows are let go rather than carried over (#801).

    **Test steps:**

    * write a version 1 file with an image and its working image
    * verify it reads as none, and after a write it is the current version with the new image alone
    """
    connection = sqlite3.connect(sidecar_path, autocommit=True)
    rehuimg.create_schema_v1(connection)
    connection.execute("INSERT INTO images (id, kind, name, size, fingerprint) VALUES (1, 'zip', 'old.jpg', 1, 1)")
    connection.execute("INSERT INTO working_images VALUES (1, 512, 512, 341, x'00')")
    connection.execute(f"PRAGMA application_id = {SCAN_APPLICATION_ID}")
    connection.execute("PRAGMA user_version = 1")
    connection.close()
    assert ScanSidecar.open_to_read(sidecar_path) is None

    write(sidecar_path, ScannedImage(FIRST, 1, 1, "abc", working=WORKING))

    with ScanSidecar.open_to_write(sidecar_path) as sidecar:
        assert sidecar.version == rehuimg.CURRENT_VERSION
        assert list(sidecar.scans()) == [FIRST]
        assert sidecar.working_image(FIRST) == WORKING.webp


def test_a_crashed_write_is_rolled_back_by_the_next_one(sidecar_path: Path, tmp_path: Path) -> None:
    """A write cut off leaves its journal beside the file. A read is refused until the next write rolls it back, since
    reading may not write; nothing written before is lost.

    **Test steps:**

    * write one image, and copy the file and its journal while a second write is half done and spilled to disk
    * verify the copy reads as none, then a write recovers it, with the first image and without the second
    """
    crashed = tmp_path / "crashed"
    crashed.mkdir()
    write(sidecar_path, ScannedImage(FIRST, 1, 1))
    connection = sqlite3.connect(sidecar_path, autocommit=True)
    connection.execute("PRAGMA cache_size = 1")
    connection.execute("BEGIN IMMEDIATE")
    for number in range(500):
        connection.execute(
            "INSERT INTO images (name, size, hash_value, modified) VALUES (?, 1, '1', 0)", (f"{number}" * 100,)
        )
    for path in sidecar_path.parent.glob("info.rehuimg*"):
        shutil.copy(path, crashed / path.name)
    connection.execute("ROLLBACK")
    connection.close()
    record = crashed / "info.rehu"
    assert (crashed / "info.rehuimg-journal").stat().st_size > 0

    assert read_sidecar(record, ScanSidecar.scans, None) is None

    with ScanSidecar.open_to_write(scan_sidecar_path(record)) as sidecar:
        assert sidecar.scans() == {FIRST: ImageScan(1, 1)}
    assert read_sidecar(record, ScanSidecar.scans, None) == {FIRST: ImageScan(1, 1)}


def test_a_share_that_is_gone_reads_as_no_scan(sidecar_path: Path, mocker: MockerFixture) -> None:
    """A lenient read over a share that does not answer says there is no scan.

    **Test steps:**

    * make the file's ``stat`` fail
    * verify the answer is the one for *missing*
    """
    mocker.patch.object(Path, "stat", side_effect=OSError("the network path was not found"))

    assert read_sidecar(sidecar_path.with_suffix(".rehu"), ScanSidecar.scans, "none") == "none"


# endregion

# region The dump


def test_a_dump_says_everything_but_the_pixels(sidecar_path: Path) -> None:
    """A dump holds the header, each row with its steps' stamps, a working image as its measurements only, and the
    listing.

    **Test steps:**

    * write one scanned image, stamped by two steps, and one broken one, and list both
    * dump the file and verify the data
    """
    write(
        sidecar_path,
        ScannedImage(FIRST, 3000, 2000, "abc", working=WORKING),
        ScannedImage(SECOND, xxh3="def", error="broken"),
    )
    box = BlurBox(BlurClass.FEMALE_NIPPLES, 0.75, 0.25, 0.125, 0.5, 0.375)
    with ScanSidecar.open_to_write(sidecar_path) as sidecar:
        redacted = StepRecord(1, ModelIdentity("small", "aa"), StepFindings(blur_boxes=(box,)))
        sidecar.stamp({FIRST: {"tag": StepRecord(3), "redact": redacted}})
        sidecar.replace_listing([ListedImage("", SECOND), ListedImage("pack.zip", FIRST)])

    assert scan_dump(sidecar_path) == {
        "application_id": "RHIM",
        "version": rehuimg.CURRENT_VERSION,
        "images": [
            {
                "name": "a/one.jpg",
                "size": 100,
                "hash_value": "ffffffff",
                "modified": 0,
                "width": 3000,
                "height": 2000,
                "xxh3": "abc",
                "error": None,
                "working_image": {"made_for": 512, "width": 512, "height": 341, "bytes": 8},
                "stages": {
                    "redact": {
                        "version": 1,
                        "model": {"name": "small", "sha256": "aa"},
                        "blur_boxes": [
                            {
                                "class": "female_nipples",
                                "probability": 0.75,
                                "edges": [0.25, 0.125, 0.5, 0.375],
                            }
                        ],
                    },
                    "tag": {"version": 3, "model": None, "blur_boxes": []},
                },
            },
            {
                "name": "two.jpg",
                "size": 200,
                "hash_value": "",
                "modified": 1_766_000_000_123_456_789,
                "width": None,
                "height": None,
                "xxh3": "def",
                "error": "broken",
                "working_image": None,
                "stages": {},
            },
        ],
        "listing": [{"archive": "", "name": "two.jpg"}, {"archive": "pack.zip", "name": "a/one.jpg"}],
    }
    assert SCAN_APPLICATION_ID == 0x5248494D


def test_a_dump_of_nothing_is_refused(sidecar_path: Path) -> None:
    """There is nothing to dump where there is no scan.

    **Test steps:**

    * dump a missing file
    * verify it raises as a missing file does
    """
    with raises(FileNotFoundError):
        scan_dump(sidecar_path)


# endregion
