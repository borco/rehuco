"""Tests for the scan nobody asked for, and for what every scan leaves out (#804).

The packs and the sidecars are real files, as in ``test_scan_images_job``, whose fixtures these are.
"""

import json
from pathlib import Path
from typing import Final

from pytest import fixture, mark, param
from pytest_mock import MockerFixture
from rehuco_core import ArchiveCache, ImageExtractor, JobOutcome, ScanImagesJob

from rehuco_core_tests.scan_images_helpers import encoded, write_pack
from rehuco_core_tests.test_scan_images_job import (  # noqa: F401  # pylint: disable=unused-import
    MODULE,
    PACK,
    Control,
    fixture_one_by_one,
    fixture_record,
    fixture_scanned,
    run,
    scans,
)

STORED_SIZE: Final = 24
"""The size the working images were made at before the setting changed."""

NEW_SIZE: Final = 32
"""The size they are to have now."""


@fixture(name="half_scanned")
def fixture_half_scanned(record: Path, scanned: list[str]) -> Path:
    """The record with ``a.jpg`` scanned at :data:`STORED_SIZE`, the pack's other images come since.

    :param record: the record.
    :param scanned: the names scanned so far, emptied.
    :returns: it.
    """
    write_pack(record.parent / "pack.zip", {"a.jpg": PACK["a.jpg"]})
    run(ScanImagesJob(record, working_size=STORED_SIZE))
    write_pack(record.parent / "pack.zip", PACK)
    scanned.clear()
    return record


# region The working images of another size


@mark.parametrize(
    ("idle", "names", "stored"),
    [
        param(True, ["b.jpg", "c.jpg"], STORED_SIZE, id="idle"),
        param(False, ["a.jpg", "b.jpg", "c.jpg"], NEW_SIZE, id="asked for"),
    ],
)
def test_only_a_scan_asked_for_makes_images_again(
    half_scanned: Path, scanned: list[str], idle: bool, names: list[str], stored: int
) -> None:
    """After the working image size changed, an idle scan makes the images that are missing at the new size and leaves
    the others; one the user asks for makes them all again.

    **Test steps:**

    * scan a pack with one image stored at another size
    * verify which images were scanned, the size each is stored at, and that all count as scanned
    """
    outcome = run(ScanImagesJob(half_scanned, working_size=NEW_SIZE, idle=idle))

    assert outcome == JobOutcome("Images scanned: 3 of 3", True)
    assert sorted(scanned) == names
    found = scans(half_scanned)
    assert (found["a.jpg"].made_for, found["b.jpg"].made_for) == (stored, NEW_SIZE)


def test_a_scan_asked_for_while_an_idle_one_runs_is_that_one(half_scanned: Path, scanned: list[str]) -> None:
    """A user who asks for the scan during its run gets the images made again too: the run goes over the record once
    more.

    **Test steps:**

    * run an idle scan, clearing its flag once two images are done
    * verify the image kept at another size was made again after the missing ones, which were scanned once
    """
    job = ScanImagesJob(half_scanned, working_size=NEW_SIZE, idle=True)

    job.run(Control(2, lambda: setattr(job, "idle", False)))

    assert sorted(scanned[:2]) == ["b.jpg", "c.jpg"]
    assert scanned[2:] == ["a.jpg"]
    assert scans(half_scanned)["a.jpg"].made_for == NEW_SIZE


# endregion

# region The archives


@mark.parametrize(
    ("idle", "kept", "closed_between"),
    [param(True, 2, False, id="idle"), param(False, 0, True, id="asked for")],
)
def test_an_idle_scan_keeps_its_archives_open(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    record: Path, one_by_one: ImageExtractor, mocker: MockerFixture, idle: bool, kept: int, closed_between: bool
) -> None:
    """While a scan steps aside for a viewer nothing of it is read. An idle one has its archives open still when its
    turn comes; one the user asked for closes them with every batch, as ever. Neither keeps any once its run is over.

    **Test steps:**

    * scan a pack one image at a time, every batch written as it comes
    * verify whether the archives were to stay open in both passes, and whether they were closed between two reads
    * verify that what was to stay open was let go, and every archive closed
    """
    mocker.patch(f"{MODULE}.BATCH_SECONDS", 0.0)
    keep_open, let_idle = mocker.spy(ArchiveCache, "keep_open"), mocker.spy(ArchiveCache, "let_idle")
    close_idle, close = mocker.spy(ArchiveCache, "close_idle_handles"), mocker.spy(ArchiveCache, "close")

    run(ScanImagesJob(record, idle=idle, extractor=one_by_one))

    assert (keep_open.call_count, let_idle.call_count) == (kept, kept)
    assert close_idle.called is closed_between
    # one for the sizes, one for the images
    assert close.call_count == 2


# endregion

# region What is left out


def test_a_scan_leaves_out_trash_and_nothing_else(record: Path) -> None:
    """What the systems and a NAS leave behind is nobody's content, inside an archive or beside it; a pack kept in a
    trash folder is not looked into (#804).

    **Test steps:**

    * scan a pack zipped on a Mac from a NAS, with a pack in the NAS's trash folder and a loose resource fork beside it
    * verify only the images were scanned, and the outcome is clean
    """
    folder = record.parent
    write_pack(
        folder / "pack.zip", {**PACK, "__MACOSX/a.jpg": b"no image", "poses/@eaDir/b.jpg/SYNOPHOTO_THUMB_S.jpg": b"no"}
    )
    (folder / "@Recycle").mkdir()
    write_pack(folder / "@Recycle" / "old.zip", {"old.jpg": encoded(10, 10)})
    (folder / "@Recycle" / "damaged.zip").write_bytes(b"no archive")
    (folder / "._loose.jpg").write_bytes(b"no image")
    (folder / "loose.jpg").write_bytes(encoded(20, 10))

    assert run(ScanImagesJob(record)) == JobOutcome("Images scanned: 4 of 4", True)

    assert sorted(scans(record)) == ["a.jpg", "b.jpg", "c.jpg", "loose.jpg"]


# endregion

# region Saved and restored


@mark.parametrize("idle", [True, False])
def test_an_idle_scan_comes_back_as_one(record: Path, idle: bool) -> None:
    """The next session's run keeps to what this one's would have done.

    **Test steps:**

    * restore a job from its state passed through JSON
    * verify whether it is idle
    """
    restored = ScanImagesJob()

    restored.restore_state(json.loads(json.dumps(ScanImagesJob(record, idle=idle).capture_state())))

    assert restored.idle is idle


def test_a_state_from_before_idle_scans_is_a_scan_asked_for(record: Path) -> None:
    """A queue saved before there were idle scans held only what the user asked for, with this machine's exclusions.

    **Test steps:**

    * restore a state without the flag and with exclusions
    * verify the job is not idle, and that it runs
    """
    state = ScanImagesJob(record).capture_state()
    del state["idle"]
    restored = ScanImagesJob(idle=True)

    restored.restore_state(state | {"excluded_patterns": ["*.jpg"]})

    assert not restored.idle
    assert run(restored) == JobOutcome("Images scanned: 3 of 3", True)


# endregion
