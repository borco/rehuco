"""Tests for the steps' stamps in the store a record's viewers and its scan share (#803).

The fixtures and helpers of :mod:`test_preview_store` are imported by name.
"""

from dataclasses import replace
from pathlib import Path
from typing import Final
from unittest.mock import MagicMock

from pytest import mark, param
from pytest_mock import MockerFixture
from rehuco_core import (
    REDACT_STEP,
    TAG_STEP,
    AnalysisStep,
    AnalysisWish,
    PreviewStore,
    RenameCoordinator,
    ScanKey,
    ScannedImage,
    ScanSidecar,
    StepRecord,
    WorkingImage,
    read_sidecar,
    scan_sidecar_path,
)
from rehuco_core.record_file_lock import lock_path_for, locked_record

from rehuco_core_tests.test_preview_store import (  # noqa: F401  # pylint: disable=unused-import
    MODULE,
    fixture_coordinator,
    fixture_record,
    fixture_store,
    fixture_timer,
    key,
    listing_of,
    result,
)

TAG: Final = AnalysisStep(TAG_STEP, 2)
REDACT: Final = AnalysisStep(REDACT_STEP, 2)
BOTH: Final = (TAG, REDACT)


def stamps(record: Path) -> dict[ScanKey, dict[str, StepRecord]]:
    """The stamps in a record's sidecar.

    :param record: the record.
    :returns: them, by the images' keys.
    """
    return read_sidecar(record, ScanSidecar.stamps, {})


# region What an image lacks


@mark.parametrize(
    ("stamped", "redo_outdated", "missing"),
    [
        param({}, False, BOTH, id="never analyzed"),
        param({"tag": 2, "redact": 2}, True, (), id="up to date"),
        param({"tag": 2}, False, (REDACT,), id="tagged and not redacted"),
        param({"tag": 1, "redact": 2}, False, (), id="outdated, left as it is"),
        param({"tag": 1, "redact": 2}, True, (TAG,), id="outdated, redone"),
        param({"tag": 3, "redact": 2}, True, (), id="stamped by a newer version"),
    ],
)
def test_an_image_lacks_what_its_stamps_do_not_say(
    store: PreviewStore, stamped: dict[str, int], redo_outdated: bool, missing: tuple[AnalysisStep, ...]
) -> None:
    """Each step is judged alone: one never run is lacked, an older one only when outdated results are redone, and one
    a newer version ran never.

    **Test steps:**

    * stamp an image, and ask which of two steps at version 2 it lacks
    * verify the steps
    """
    store.put([result(1)])
    store.stamp(key(1), {name: StepRecord(version) for name, version in stamped.items()})

    assert store.missing_steps(key(1), AnalysisWish(BOTH, redo_outdated)) == missing


def test_a_step_with_nothing_to_run_is_never_lacked(store: PreviewStore) -> None:
    """Version 0 holds nothing up, whoever asks.

    **Test steps:**

    * ask whether an image lacks a step at version 0, for a viewer and for a scan
    * verify it does not
    """
    store.put([result(1)])

    assert store.missing_steps(key(1), AnalysisWish((AnalysisStep(TAG_STEP),))) == ()
    assert store.missing_steps(key(1), AnalysisWish((AnalysisStep(TAG_STEP),), True, True)) == ()


def test_a_broken_image_lacks_nothing(store: PreviewStore) -> None:
    """An image with nothing to look at is not waited for; one nothing is known of yet is.

    **Test steps:**

    * put a broken image, and ask what it and an unknown one lack
    * verify the first lacks nothing and the second everything
    """
    store.put([ScannedImage(key(1), error="cut short")])

    assert store.missing_steps(key(1), AnalysisWish(BOTH)) == ()
    assert store.missing_steps(key(2), AnalysisWish(BOTH)) == BOTH


def test_a_failed_step_is_lacked_by_whoever_retries_it(record: Path, store: PreviewStore) -> None:
    """A failure is not waited for again, but by a scan; a new version of the step is tried, and a success clears it.
    The file is told nothing of it.

    **Test steps:**

    * have one of two steps fail, and verify a viewer lacks the other only and a scan both
    * verify a viewer lacks the failed step's next version
    * stamp it by an older version, and verify the failure no longer hides it
    * write, and verify the file has no stamp of a failed step
    """
    store.put([result(1), result(2)])
    store.fail(key(1), [TAG])
    store.fail(key(2), [TAG])

    assert store.missing_steps(key(1), AnalysisWish(BOTH)) == (REDACT,)
    assert store.missing_steps(key(1), AnalysisWish(BOTH, retry_failed=True)) == BOTH
    newer = AnalysisStep(TAG_STEP, 3)
    assert store.missing_steps(key(1), AnalysisWish((newer,))) == (newer,)

    store.stamp(key(1), {TAG_STEP: StepRecord(1)})
    assert store.missing_steps(key(1), AnalysisWish((TAG,), redo_outdated=True)) == (TAG,)

    store.write()
    assert stamps(record) == {key(1): {TAG_STEP: StepRecord(1)}}


# endregion

# region Kept in the file


def test_stamps_are_written_after_a_while_and_read_back(record: Path, store: PreviewStore, timer: MagicMock) -> None:
    """A stamp waits for the timer, keeps the image's others, and is there for the next store of the record.

    **Test steps:**

    * write an image, stamp one step, and verify the timer was started and the file has no stamp yet
    * run the timer, stamp the other step, and write
    * load a store of another barrier, by both ways of loading, and verify it knows both
    """
    store.write([result(1)])
    timer.reset_mock()
    store.stamp(key(1), {TAG_STEP: StepRecord(2)})
    timer.assert_called_once()
    assert not stamps(record)

    timer.call_args.args[1]()
    assert stamps(record) == {key(1): {TAG_STEP: StepRecord(2)}}
    store.stamp(key(1), {REDACT_STEP: StepRecord(2)})
    store.write()
    assert stamps(record) == {key(1): {TAG_STEP: StepRecord(2), REDACT_STEP: StepRecord(2)}}

    for load in (PreviewStore.load, PreviewStore.load_to_write):
        other = PreviewStore.of(record, RenameCoordinator())
        assert other.missing_steps(key(1), AnalysisWish(BOTH)) == BOTH
        load(other)
        assert other.missing_steps(key(1), AnalysisWish(BOTH)) == ()


def test_stamps_go_in_with_their_image(record: Path, store: PreviewStore) -> None:
    """An image analyzed before it was written gets its row first; the stamp of one with no row yet waits for it.

    **Test steps:**

    * put and stamp an image, and stamp one that was not put
    * write, and verify the file has the first image's stamp only
    * put the other and write, and verify it has both
    """
    store.put([result(1)])
    store.stamp(key(1), {TAG_STEP: StepRecord(2)})
    store.stamp(key(2), {TAG_STEP: StepRecord(2)})

    store.write()
    assert stamps(record) == {key(1): {TAG_STEP: StepRecord(2)}}

    store.write([result(2)])
    assert stamps(record) == {key(1): {TAG_STEP: StepRecord(2)}, key(2): {TAG_STEP: StepRecord(2)}}


def test_loading_again_keeps_unwritten_stamps(store: PreviewStore) -> None:
    """What is not in the file yet stays on top of what is.

    **Test steps:**

    * write a stamp, add another, and load
    * verify the image lacks neither step
    """
    store.put([result(1)])
    store.stamp(key(1), {TAG_STEP: StepRecord(2)})
    store.write()
    store.stamp(key(1), {REDACT_STEP: StepRecord(2)})

    store.load()

    assert store.missing_steps(key(1), AnalysisWish(BOTH)) == ()


def test_a_working_image_of_another_size_keeps_the_stamps(record: Path, store: PreviewStore) -> None:
    """An image scanned again is the same image, so its steps are not run again.

    **Test steps:**

    * write a stamped image, and write its result again with a working image of another size
    * verify the stamp is still in the file and in the store
    """
    store.put([result(1)])
    store.stamp(key(1), {TAG_STEP: StepRecord(2)})
    store.write()

    store.write([replace(result(1), working=WorkingImage(256, 20, 15, b"smaller"))])

    assert store.working_image(key(1)) == b"smaller"
    assert stamps(record) == {key(1): {TAG_STEP: StepRecord(2)}}
    assert store.missing_steps(key(1), AnalysisWish((TAG,))) == ()


def test_a_held_lock_keeps_the_stamps(record: Path, store: PreviewStore, mocker: MockerFixture) -> None:
    """Stamps that could not be written go with the next write.

    **Test steps:**

    * flush a stamp while someone else's lock is beside the record, and verify it is not in the file
    * remove the lock and flush, and verify it is
    """
    store.write([result(1)])
    store.stamp(key(1), {TAG_STEP: StepRecord(2)})
    mocker.patch(f"{MODULE}.locked_record", side_effect=lambda path, *, user: locked_record(path, user=user, timeout=0))
    lock_path_for(record).write_text("someone", encoding="utf-8")

    store.flush()
    assert not stamps(record)

    lock_path_for(record).unlink()
    store.flush()
    assert stamps(record) == {key(1): {TAG_STEP: StepRecord(2)}}


def test_a_stamp_that_comes_during_a_write_is_kept(record: Path, store: PreviewStore, mocker: MockerFixture) -> None:
    """A write lets go of the stamps it wrote only.

    **Test steps:**

    * stamp the other step while the first one's stamp is being written
    * write again, and verify the file has both
    """
    store.put([result(1)])
    store.stamp(key(1), {TAG_STEP: StepRecord(2)})
    stamp = ScanSidecar.stamp

    def another(sidecar: ScanSidecar, versions: dict[ScanKey, dict[str, StepRecord]]) -> set[ScanKey]:
        store.stamp(key(1), {REDACT_STEP: StepRecord(2)})
        return stamp(sidecar, versions)

    patched = mocker.patch.object(ScanSidecar, "stamp", autospec=True, side_effect=another)
    store.write()
    assert stamps(record) == {key(1): {TAG_STEP: StepRecord(2)}}

    patched.side_effect = stamp
    store.write()
    assert stamps(record) == {key(1): {TAG_STEP: StepRecord(2), REDACT_STEP: StepRecord(2)}}


def test_stamps_wait_for_a_move_to_end(record: Path, store: PreviewStore, timer: MagicMock) -> None:
    """Nothing is written during a move, and the stamps shortly after it.

    **Test steps:**

    * write an image, pause, stamp it, and verify no timer was started
    * resume, run the timer, and verify the stamp is in the file
    """
    store.write([result(1)])
    timer.reset_mock()
    store.pause_writes()
    store.stamp(key(1), {TAG_STEP: StepRecord(2)})
    timer.assert_not_called()

    store.resume_writes()
    timer.call_args.args[1]()

    assert stamps(record) == {key(1): {TAG_STEP: StepRecord(2)}}


def test_a_file_that_may_not_be_written_still_has_its_images_analyzed_once(
    record: Path, store: PreviewStore, mocker: MockerFixture
) -> None:
    """Where nothing can be kept, a step that ran is still known for as long as the store lives.

    **Test steps:**

    * refuse the write of a stamped image, and stamp another one after that
    * verify neither lacks the step, also once the store is loaded again, and that there is no file
    """
    mocker.patch(f"{MODULE}.locked_record", side_effect=PermissionError("Access is denied"))
    store.put([result(1), result(2)])
    store.stamp(key(1), {TAG_STEP: StepRecord(2)})
    store.flush()
    store.stamp(key(2), {TAG_STEP: StepRecord(2)})

    assert [store.missing_steps(key(number), AnalysisWish((TAG,))) for number in (1, 2)] == [(), ()]
    store.load()
    assert [store.missing_steps(key(number), AnalysisWish((TAG,))) for number in (1, 2)] == [(), ()]
    assert not scan_sidecar_path(record).exists()


def test_the_stamps_of_an_image_that_is_gone_go_with_it(record: Path, store: PreviewStore) -> None:
    """An image no longer in the pack is forgotten, its stamps and failures too.

    **Test steps:**

    * write one stamped image and hold another, neither of them in the pack, then take the pack's listing
    * verify both lack the step again, also once the file is loaded before it was written
    * write, and verify the file has no stamp
    """
    store.put([result(1)])
    store.stamp(key(1), {TAG_STEP: StepRecord(2)})
    store.write()
    store.put([result(2)])
    store.stamp(key(2), {TAG_STEP: StepRecord(2)})
    store.fail(key(2), [REDACT])

    assert store.take_listing(listing_of(record), record) == 2
    store.load()

    assert [store.missing_steps(key(number), AnalysisWish(BOTH)) for number in (1, 2)] == [BOTH, BOTH]
    store.write()
    assert not stamps(record)


# endregion
