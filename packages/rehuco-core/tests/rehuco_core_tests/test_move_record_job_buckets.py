"""Tests for a move into a bucketed place (#680): its buckets read off the disk once, kept, and settled after it lands.

Split from :mod:`test_move_record_job`, whose fixtures and helpers are imported by name. The splitter is mocked where
what is under test is when the move asks it; :mod:`test_prefix_buckets` is where a split itself is checked. One move
runs the real one, end to end.
"""

import threading
from pathlib import Path, PurePosixPath
from typing import Any, Final
from unittest.mock import MagicMock
from uuid import UUID

from pytest import fixture, mark, param, raises
from pytest_mock import MockerFixture
from rehuco_core import (
    BUCKETS_GUARD,
    BUCKETS_MARKER,
    DEFAULT_TEMPORARY_FOLDER,
    MIN_SPLIT_LIMIT,
    REHUMOVE_SUFFIX,
    BucketChain,
    BucketedPlace,
    JobFailed,
    JobPaused,
    JobWaiting,
    MoveMode,
    MovePhase,
    MoveRecordJob,
    PassedOverFolders,
    RecordLockedError,
    RecordMoveHost,
    RenameCoordinator,
    RenameYieldTimeout,
    move_record_buckets,
    resolve_buckets,
)
from rehuco_core.move_record_buckets import move_splitter
from rehuco_core.move_record_state import STATE_BUCKETED_KEY, STATE_CHAINS_KEY

from rehuco_core_tests.test_move_record_job import (  # noqa: F401  # pylint: disable=unused-import
    DESTINATION_ROOT,
    MODULE,
    SOURCE_ROOT,
    fixture_control,
    fixture_host,
    fixture_roots,
    make_record,
    mover,
)

LAYOUT: Final = PurePosixPath("fab")
"""The layout folder the place's bucketed level is under."""

NAME: Final = "Intro"
"""The record's name at its place, bucketed by its first letter."""

SPLIT_LIMIT: Final = 120
"""The limit the host says, so a test can tell it from the default."""

FAKE_ROOTS: Final = {SOURCE_ROOT: Path("/fake/a"), DESTINATION_ROOT: Path("/fake/b")}
"""The roots' folders for a test that runs on no disk (#735)."""


def bucketed_mover(record: Path, host: MagicMock, **options: object) -> MoveRecordJob:
    """A move of ``record`` into ``fab/{buckets}/Intro`` under the destination root.

    :param record: the source ``.rehu``.
    :param host: the host.
    :param options: overrides of the job's other parameters.
    :returns: the job.
    """
    defaults: dict[str, object] = {"into": LAYOUT, "new_name": NAME, "bucketed": (1,), "mode": MoveMode.RENAME}
    return mover(record, host, **(defaults | options))


@fixture(name="splitter")
def fixture_splitter(mocker: MockerFixture) -> MagicMock:
    """Stand in for the splitter the split phase builds.

    :param mocker: pytest-mock fixture.
    :returns: the class's stand-in; its ``return_value`` is the splitter.
    """
    return mocker.patch("rehuco_core.move_record_buckets.BucketSplitter")


@fixture(name="split_layout")
def fixture_split_layout(roots: dict[UUID, Path]) -> Path:
    """The destination's layout folder, already split, with the bucket ``i`` made.

    :param roots: the roots' folders.
    :returns: the layout folder.
    """
    layout = roots[DESTINATION_ROOT].joinpath(*LAYOUT.parts)
    (layout / "i").mkdir(parents=True)
    (layout / BUCKETS_MARKER).touch()
    return layout


def test_a_rename_into_a_bucketed_place_lands_in_its_bucket_then_splits(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, splitter: MagicMock, split_layout: Path
) -> None:
    """A rename reads its buckets as it starts moving, lands in the bucket, and settles the chain it went into with
    the host's limit as it is then.

    **Test steps:**

    * move a folder record into a bucketed place whose layout folder is split, the host saying a limit of its own
    * verify the record in bucket ``i``, the place kept, and the splitter asked once, with the limit, on that chain
    """
    host.split_limit.return_value = SPLIT_LIMIT
    job = bucketed_mover(make_record(roots[SOURCE_ROOT]), host)

    job.run(control)

    assert job.phase is MovePhase.DONE
    assert job.source == split_layout / "i" / NAME / "info.rehu"
    assert (job.into, job.bucketed, job.chains) == (LAYOUT / "i", (), ())
    assert splitter.call_args.args[0] == SPLIT_LIMIT
    splitter.return_value.settle.assert_called_once_with(split_layout, ("i",))


@mark.parametrize(
    ("named", "passed_over"),
    [
        param("__STAGING", PassedOverFolders((FAKE_ROOTS[DESTINATION_ROOT] / "__STAGING",)), id="named"),
        param(None, PassedOverFolders((FAKE_ROOTS[DESTINATION_ROOT] / DEFAULT_TEMPORARY_FOLDER,)), id="none-known"),
    ],
)
def test_a_split_after_a_move_passes_over_the_destination_roots_temporary_folder(
    mocker: MockerFixture, control: MagicMock, splitter: MagicMock, named: str | None, passed_over: PassedOverFolders
) -> None:
    """The splitter is handed the destination root's temporary folder, asked of the host as the split starts, so a
    split of the root's top never moves it; with none known, the default is passed over, which is where a copy would be
    staged (#735).

    **Test steps:**

    * run a job in its split phase over roots on no disk, the host naming the destination root's temporary folder
    * verify the host was asked for the destination root alone, and the splitter handed the folder at that root's top
    * verify the chain was settled and the move done
    """
    host = MagicMock(spec=RecordMoveHost)
    host.root_folder.side_effect = FAKE_ROOTS.get
    host.temporary_folder.side_effect = {SOURCE_ROOT: "__SOURCE", DESTINATION_ROOT: named}.get
    host.root_file.return_value = None
    mocker.patch.object(Path, "is_dir", return_value=True)
    job = bucketed_mover(FAKE_ROOTS[SOURCE_ROOT] / "Intro" / "info.rehu", host)
    job.phase = MovePhase.SPLIT
    job.chains = (BucketChain(LAYOUT, ("i",)),)

    job.run(control)

    host.temporary_folder.assert_called_once_with(DESTINATION_ROOT)
    assert splitter.call_args.args[3] == passed_over
    splitter.return_value.settle.assert_called_once_with(FAKE_ROOTS[DESTINATION_ROOT].joinpath(*LAYOUT.parts), ("i",))
    assert job.phase is MovePhase.DONE


def test_a_copy_into_a_bucketed_place_settles_after_its_cleanup(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, splitter: MagicMock, split_layout: Path
) -> None:
    """A copy lands in the bucket read when it started copying, and the split comes once its original is gone.

    **Test steps:**

    * copy a folder record into a bucketed place
    * verify the copy in the bucket, the original gone, and the split asked
    """
    record = make_record(roots[SOURCE_ROOT])
    job = bucketed_mover(record, host, mode=MoveMode.COPY)

    job.run(control)

    assert (split_layout / "i" / NAME / "content.zip").is_file()
    assert not record.exists()
    splitter.return_value.settle.assert_called_once_with(split_layout, ("i",))


def test_a_verified_rename_settles_after_its_check(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, splitter: MagicMock, split_layout: Path
) -> None:
    """A rename verified after it lands is settled once its check passed.

    **Test steps:**

    * rename a folder record into a bucketed place, verifying it after
    * verify the move done and the split asked
    """
    job = bucketed_mover(make_record(roots[SOURCE_ROOT]), host, check_renamed=True)

    job.run(control)

    assert job.phase is MovePhase.DONE
    splitter.return_value.settle.assert_called_once_with(split_layout, ("i",))


def test_a_place_with_no_buckets_is_never_settled(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, splitter: MagicMock
) -> None:
    """A move to a place without buckets ends at its landing, as it always did.

    **Test steps:**

    * rename a folder record into a plain place
    * verify the move done and no splitter built
    """
    job = mover(make_record(roots[SOURCE_ROOT]), host, mode=MoveMode.RENAME)

    job.run(control)

    assert job.phase is MovePhase.DONE
    splitter.assert_not_called()


def test_a_split_waits_for_a_locked_record_or_a_busy_reader(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, splitter: MagicMock, split_layout: Path
) -> None:
    """A record the split must move that is locked elsewhere, or a reader slow to let go, makes the move wait in its
    split phase, the chain kept for the retry.

    **Test steps:**

    * have the splitter raise a lock error, then a reader timeout
    * run the move each time
    * verify each wait's retry, the phase still the split's and the chain kept
    """
    del split_layout
    job = bucketed_mover(make_record(roots[SOURCE_ROOT]), host)
    record = roots[SOURCE_ROOT] / "x.rehu"
    splitter.return_value.settle.side_effect = [RecordLockedError(record, None), RenameYieldTimeout("busy")]

    with raises(JobWaiting) as locked:
        job.run(control)
    with raises(JobWaiting) as busy:
        job.run(control)

    assert locked.value.retry_after == move_record_buckets.LOCK_HELD_RETRY
    assert busy.value.retry_after == move_record_buckets.READERS_BUSY_RETRY
    assert job.phase is MovePhase.SPLIT
    assert job.chains == (BucketChain(LAYOUT, ("i",)),)


def test_a_level_whose_layout_folder_is_gone_is_not_settled(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, splitter: MagicMock
) -> None:
    """A level whose layout folder another move's split took away, on a root that answers, ends the move instead of
    failing it: the record landed, and the folder it is in now is settled by the next arrival.

    **Test steps:**

    * run a job in its split phase, with one chain under a folder that is not there and one under a folder that is
    * verify the move done, and only the folder that is there settled
    """
    job = bucketed_mover(make_record(roots[SOURCE_ROOT]), host)
    there = roots[DESTINATION_ROOT].joinpath(*LAYOUT.parts)
    there.mkdir(parents=True)
    job.phase = MovePhase.SPLIT
    job.chains = (BucketChain(PurePosixPath("gone"), ("a",)), BucketChain(LAYOUT, ()))

    job.run(control)

    assert job.phase is MovePhase.DONE
    splitter.return_value.settle.assert_called_once_with(there, ())


def test_a_retry_in_the_split_goes_on_with_the_split(roots: dict[UUID, Path], host: MagicMock) -> None:
    """A retried move whose record has landed only settles its buckets again.

    **Test steps:**

    * reset a job in its split phase
    * verify it is still there
    """
    job = bucketed_mover(make_record(roots[SOURCE_ROOT]), host)
    job.phase = MovePhase.SPLIT

    job.reset()

    assert job.phase is MovePhase.SPLIT


def test_a_bucketed_move_whose_root_is_not_mapped_cannot_read_its_buckets(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """With the destination root unmapped, there is no disk to read the buckets off.

    **Test steps:**

    * run a bucketed move whose destination root this machine does not map
    * verify it fails as the move's own refusal, saying so
    """
    host.root_folder.side_effect = {SOURCE_ROOT: roots[SOURCE_ROOT]}.get
    job = bucketed_mover(make_record(roots[SOURCE_ROOT]), host)

    with raises(JobFailed, match="not mapped"):
        job.run(control)


def test_a_bucketed_move_keeps_its_buckets_across_a_restart(roots: dict[UUID, Path], host: MagicMock) -> None:
    """The levels still to resolve and the chains still to settle are written down and read back.

    **Test steps:**

    * capture a job with levels to resolve, then one with a chain to settle, and restore each into a fresh job
    * verify each comes back as it was
    """
    record = make_record(roots[SOURCE_ROOT])
    waiting = bucketed_mover(record, host)
    settling = bucketed_mover(record, host, bucketed=())
    settling.chains = (BucketChain(LAYOUT, ("i", "in")),)

    for job in (waiting, settling):
        restored = MoveRecordJob(host=host)
        restored.restore_state(job.capture_state())
        assert (restored.bucketed, restored.chains) == (job.bucketed, job.chains)


def test_a_state_saved_before_buckets_has_none(roots: dict[UUID, Path], host: MagicMock) -> None:
    """A move saved before buckets existed restores with none to resolve or settle.

    **Test steps:**

    * capture a plain move, drop the bucket keys, and restore it
    * verify no levels and no chains
    """
    state = mover(make_record(roots[SOURCE_ROOT]), host).capture_state()
    del state[STATE_BUCKETED_KEY], state[STATE_CHAINS_KEY]

    restored = MoveRecordJob(host=host)
    restored.restore_state(state)

    assert (restored.bucketed, restored.chains) == ((), ())


def test_a_state_with_malformed_buckets_is_refused(roots: dict[UUID, Path], host: MagicMock) -> None:
    """Levels that are not indices, or chains that are not a list, refuse the state.

    **Test steps:**

    * restore a state whose levels hold a name, then one whose chains are an object
    * verify both refused
    """
    state = mover(make_record(roots[SOURCE_ROOT]), host).capture_state()

    with raises(ValueError, match="indices"):
        MoveRecordJob(host=host).restore_state(state | {STATE_BUCKETED_KEY: ["1"]})
    with raises(ValueError, match="not a list"):
        MoveRecordJob(host=host).restore_state(state | {STATE_CHAINS_KEY: {}})


def test_a_move_into_a_crowded_layout_folder_splits_it(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """End to end: a record moved into a layout folder already at the limit splits it, every record in its bucket.

    **Test steps:**

    * fill the destination's layout folder with as many file records as the limit
    * move a folder record into ``fab/{buckets}/Intro`` with the host at that limit
    * verify the marker, the moved record in ``i``, and every other record in the bucket of its first character
    """
    layout = roots[DESTINATION_ROOT].joinpath(*LAYOUT.parts)
    layout.mkdir(parents=True)
    for index in range(MIN_SPLIT_LIMIT):
        (layout / f"{index % 10}{index:03}.rehu").write_text("{}", encoding="utf-8")
    host.split_limit.return_value = MIN_SPLIT_LIMIT
    job = bucketed_mover(make_record(roots[SOURCE_ROOT]), host)

    job.run(control)

    assert (layout / BUCKETS_MARKER).is_file()
    assert job.source == layout / "i" / NAME / "info.rehu"
    assert all(path.parent.name == path.name[0] for path in layout.rglob("*.rehu") if path.name != "info.rehu")
    assert not list(layout.glob("*.rehu"))


# pylint: disable-next=too-many-arguments,too-many-positional-arguments  # each is what the job asks or is asked
def test_a_retried_rename_reads_its_buckets_again(
    roots: dict[UUID, Path],
    host: MagicMock,
    control: MagicMock,
    splitter: MagicMock,
    split_layout: Path,
    mocker: MockerFixture,
) -> None:
    """A rename that failed after reading its buckets reads them again: a rebalance may have joined them since, and the
    bucket it read is then no bucket (#681).

    **Test steps:**

    * fail a rename once its buckets are read; join the layout's folder; retry it
    * verify it landed in the layout's own folder, and settled the chain it then had
    """
    coordinator = RenameCoordinator()
    job = bucketed_mover(make_record(roots[SOURCE_ROOT]), host, coordinator=coordinator)
    refused = mocker.patch.object(coordinator, "rename", side_effect=PermissionError("in use"))
    with raises(PermissionError):
        job.run(control)
    mocker.stop(refused)
    assert job.into == LAYOUT / "i"
    (split_layout / BUCKETS_MARKER).unlink()
    (split_layout / "i").rmdir()

    job.reset()
    job.run(control)

    assert job.source == split_layout / NAME / "info.rehu"
    splitter.return_value.settle.assert_called_once_with(split_layout, ())


def test_a_copy_goes_on_into_the_bucket_its_reservation_is_in(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, split_layout: Path, mocker: MockerFixture
) -> None:
    """A copy stopped part-way finds its reservation again on each run, by its name and the folders there are, and goes
    on into the bucket that holds it (#744) -- never a place read afresh.

    **Test steps:**

    * have a copy stopped as it copies, then run it twice more
    * verify the buckets were read once a run, and each run went into the bucket holding the reservation
    """
    resolve = mocker.spy(move_record_buckets, "resolve_buckets")
    copy = mocker.patch("rehuco_core.move_places.VerifiedCopy")
    copy.return_value.copy.side_effect = OSError("stopped")
    job = bucketed_mover(make_record(roots[SOURCE_ROOT]), host, mode=MoveMode.COPY, check_source=False)
    mocker.patch(f"{MODULE}.check_move_source", return_value=False)

    with raises(OSError, match="stopped"):
        job.run(control)
    assert (split_layout / "i" / NAME / REHUMOVE_SUFFIX).is_file()
    for _ in range(2):
        with raises(OSError, match="stopped"):
            job.run(control)
        assert job.into == LAYOUT / "i"
    assert resolve.call_count == 3


def test_a_move_reads_its_buckets_with_the_guard_held(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, splitter: MagicMock, mocker: MockerFixture
) -> None:
    """No rebalance takes a step between a move reading its buckets and saying which it read (#681).

    **Test steps:**

    * rename a record into a bucketed place, recording whether the guard was held as the buckets were read
    * verify it was, and is free again
    """
    del splitter
    (roots[DESTINATION_ROOT] / LAYOUT).mkdir(parents=True)
    guarded: list[bool] = []

    def resolve(*arguments: Any) -> BucketedPlace:
        """Read the buckets, recording the guard."""
        guarded.append(BUCKETS_GUARD.locked())
        return resolve_buckets(*arguments)

    mocker.patch("rehuco_core.move_record_buckets.resolve_buckets", side_effect=resolve)

    bucketed_mover(make_record(roots[SOURCE_ROOT]), host).run(control)

    assert guarded == [True]
    assert not BUCKETS_GUARD.locked()


@mark.parametrize("mode", [MoveMode.RENAME, MoveMode.COPY])
def test_a_place_in_a_folder_no_rule_buckets_pauses_the_move(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, split_layout: Path, mode: MoveMode
) -> None:
    """A move into a folder split where its layout has no buckets stops before it touches anything, and goes on once the
    folder is joined (#681).

    **Test steps:**

    * move a record into the plain place ``fab/Intro``, ``fab`` being split
    * verify the pause and its reason, nothing moved, and no chain that would hold a balance back
    * join the folder, resume, and verify it landed
    """
    record = make_record(roots[SOURCE_ROOT])
    job = bucketed_mover(record, host, bucketed=(), mode=mode)

    with raises(JobPaused) as paused:
        job.run(control)

    assert paused.value.reason is not None and paused.value.reason.startswith("fab is split into buckets")
    assert record.is_file()
    assert not (split_layout / NAME).exists()
    assert not job.chains
    (split_layout / BUCKETS_MARKER).unlink()
    (split_layout / "i").rmdir()
    job.resume()
    job.run(control)
    assert (split_layout / NAME / "info.rehu").is_file()


def test_a_move_s_split_is_guarded_against_a_place_read_meanwhile(tmp_path: Path) -> None:
    """A move's split holds :data:`~rehuco_core.BUCKETS_GUARD` over each folder it splits (#744): a copy reserving its
    place on another thread waits for it, rather than land beside the buckets of a folder already listed.

    **Test steps:**

    * crowd a folder, and settle it with a move's splitter, trying the guard from another thread at each move
    * check the guard was held each time
    """
    free: list[bool] = []

    def probe() -> None:
        """Try the guard from a thread of its own, as a copy being queued would."""

        def attempt() -> None:
            taken = BUCKETS_GUARD.acquire(blocking=False)  # pylint: disable=consider-using-with  # released below
            free.append(taken)
            if taken:
                BUCKETS_GUARD.release()

        thread = threading.Thread(target=attempt)
        thread.start()
        thread.join()

    host = MagicMock(spec=RecordMoveHost)
    host.split_limit.return_value = MIN_SPLIT_LIMIT
    for index in range(MIN_SPLIT_LIMIT + 1):
        (tmp_path / f"{index:04x}.rehu").write_text("{}", encoding="utf-8")

    move_splitter(host, tmp_path, None, RenameCoordinator(), probe).settle(tmp_path, ())

    assert len(free) > MIN_SPLIT_LIMIT
    assert not any(free)
