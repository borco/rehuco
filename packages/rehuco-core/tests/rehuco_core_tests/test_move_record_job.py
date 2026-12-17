"""Tests for the move job (#339): a copy across volumes in its kept phases, and a rename on one volume verified on
request. What the queue asks of the job, how it is written down and the host the app lends it are
`test_move_record_job_state`'s, which imports this module's fixtures."""

# the copy's phases, its refusals and its cancels read as one story, and the other move modules import its fixtures and
# helpers by name; one cohesive module reads better than an arbitrary split, so the module-length cap is lifted here.
# pylint: disable=too-many-lines

import errno
import logging
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, Final
from unittest.mock import MagicMock, Mock
from uuid import UUID, uuid4

from borco_core import remove_file
from freezegun.api import FrozenDateTimeFactory
from pytest import LogCaptureFixture, fixture, mark, param, raises
from pytest_mock import MockerFixture
from rehuco_core import (
    DEFAULT_TEMPORARY_FOLDER,
    REHUMOVE_SUFFIX,
    ChecksumRecordError,
    ChecksumReport,
    ChecksumTrust,
    CopyTally,
    Deleter,
    JobCanceled,
    JobControl,
    JobFailed,
    JobPaused,
    JobWaiting,
    Leftover,
    LeftoversRemoved,
    LinkInRecordError,
    LockHolder,
    MoveMode,
    MovePhase,
    MoveRecordJob,
    RecordFileLock,
    RecordMoveHost,
    RenameCoordinator,
    RenameYieldTimeout,
    SourceChangedError,
    SourceListing,
    VerifiedCopy,
    VerifiedCopyError,
    generate_checksums,
    lock_path_for,
    move_record_job,
    verified_copy,
)

from rehuco_core_tests.real_links import directory_link

CONTENT: Final = b"content bytes"
MODULE: Final = "rehuco_core.move_record_job"
NEW_NAME: Final = "Intro [2024]"
INTO: Final = PurePosixPath("Smith") / "2024"
SOURCE_ROOT: Final = UUID("00000000-0000-0000-0000-000000000001")
DESTINATION_ROOT: Final = UUID("00000000-0000-0000-0000-000000000002")
LOCKED_AT: Final = datetime(2026, 10, 12, 10, 0, tzinfo=UTC)


def make_record(root: Path, *, checksums: bool = True) -> Path:
    """A folder record at ``root/Old/Intro`` with one content file and a screenshot.

    :param root: the source root's folder.
    :param checksums: whether to generate its checksum record.
    :returns: its ``info.rehu``.
    """
    folder = root / "Old" / "Intro"
    folder.mkdir(parents=True)
    (folder / "content.zip").write_bytes(CONTENT)
    (folder / "info00.jpg").write_bytes(b"shot")
    record = folder / "info.rehu"
    record.write_text("{}")
    if checksums:
        generate_checksums(record)
    return record


@fixture(name="roots")
def fixture_roots(tmp_path: Path) -> dict[UUID, Path]:
    """Two roots' folders, by id, each there as a mapped root is: a reservation makes folders under a root, never the
    root itself (#744).

    :param tmp_path: pytest's folder.
    :returns: the source root's and the destination root's.
    """
    roots = {SOURCE_ROOT: tmp_path / "a", DESTINATION_ROOT: tmp_path / "b"}
    for folder in roots.values():
        folder.mkdir()
    return roots


@fixture(name="host")
def fixture_host(roots: dict[UUID, Path]) -> MagicMock:
    """A host mapping both roots, each with the default temporary folder and no root file known, with no save pending,
    running each step where it is asked.

    :param roots: the roots' folders.
    :returns: the host.
    """
    host = MagicMock(spec=RecordMoveHost)
    host.root_folder.side_effect = roots.get
    host.temporary_folder.return_value = DEFAULT_TEMPORARY_FOLDER
    host.root_file.return_value = None
    host.save_pending.return_value = False
    return host


@fixture(name="control")
def fixture_control() -> MagicMock:
    """The engine's face to a job.

    :returns: a stand-in recording each report.
    """
    return MagicMock(spec=JobControl)


def mover(record: Path | None, host: MagicMock, **options: Any) -> MoveRecordJob:
    """A move of ``record`` from the source root into :data:`INTO` under the destination root.

    :param record: the source ``.rehu``.
    :param host: the host.
    :param options: overrides of the job's other parameters.
    :returns: the job.
    """
    arguments: dict[str, Any] = {
        "source_root": SOURCE_ROOT,
        "destination_root": DESTINATION_ROOT,
        "into": INTO,
        "new_name": NEW_NAME,
        "coordinator": RenameCoordinator(),
        "trust": None,
        "host": host,
    } | options
    return MoveRecordJob(record, **arguments)


def synchronous_threads(mocker: MockerFixture) -> None:
    """Run what the job would hand a thread of its own at once, here, so a test sees it done.

    :param mocker: pytest-mock fixture.
    """
    thread = mocker.patch(f"{MODULE}.threading.Thread")
    thread.side_effect = lambda target, **_: MagicMock(start=target)


def target_of(roots: dict[UUID, Path]) -> Path:
    """Where a moved folder record lands.

    :param roots: the roots' folders.
    :returns: its folder at the destination.
    """
    return roots[DESTINATION_ROOT].joinpath(*INTO.parts) / NEW_NAME


def holds_nothing(root: Path) -> bool:
    """Whether a destination root holds nothing but its temporary folder, empty: what a copy taken back leaves (#737).

    :param root: the root's folder.
    :returns: whether it does.
    """
    return all(entry.name == DEFAULT_TEMPORARY_FOLDER and not any(entry.iterdir()) for entry in root.iterdir())


def staged_of(roots: dict[UUID, Path]) -> Path:
    """The one folder a copy is staged in under the destination root's temporary folder (#737).

    :param roots: the roots' folders.
    :returns: the staged folder.
    """
    (staged,) = (roots[DESTINATION_ROOT] / DEFAULT_TEMPORARY_FOLDER).iterdir()
    return staged


# region a copy across volumes
def test_a_copy_moves_the_record_and_removes_the_original(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """A copy runs its four phases: the original checked, copied, the copy checked, the original removed -- and the
    record is then where the job's source says.

    **Test steps:**

    * move a folder record with its checksums from one root to the other
    * check the copy holds its files, the original is gone, the source and outcome name the copy, and the host was
      asked once whether a save of the original had landed
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)

    job.run(control)

    target = target_of(roots)
    assert (target / "content.zip").read_bytes() == CONTENT
    assert not record.parent.exists()
    assert job.phase is MovePhase.DONE
    assert job.source == target / "info.rehu"
    assert job.outcome is not None and job.outcome.clean
    assert job.outcome.summary == f"Moved to {target.parent}"
    host.save_pending.assert_called_once_with(record)


def test_a_record_with_no_checksums_is_not_moved(roots: dict[UUID, Path], host: MagicMock, control: MagicMock) -> None:
    """With nothing to check a copy against, the move stops before anything is written.

    **Test steps:**

    * move a folder record with no checksum record, creating missing ones off
    * check it raises and the destination root holds nothing
    """
    record = make_record(roots[SOURCE_ROOT], checksums=False)

    with raises(VerifiedCopyError, match="has no checksum record"):
        mover(record, host).run(control)

    assert holds_nothing(roots[DESTINATION_ROOT])


def test_a_missing_record_is_made_first_when_allowed(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """With creating allowed, the original is verified even with checking it turned off -- which writes its record --
    and the move goes on.

    **Test steps:**

    * move a folder record with no checksum record, checking the original off and creating missing ones on
    * check the move landed with a checksum record at the copy
    """
    record = make_record(roots[SOURCE_ROOT], checksums=False)

    mover(record, host, check_source=False, create_if_missing=True).run(control)

    assert (target_of(roots) / "info.checksum").is_file()


def test_a_complete_record_is_not_verified_when_that_is_turned_off(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """Checking the original is a setting; the copy's check is not.

    **Test steps:**

    * move a folder record with its checksums, checking the original off, counting verifies
    * check one verify ran, at the copy
    """
    record = make_record(roots[SOURCE_ROOT])
    spy = mocker.spy(VerifiedCopy, "verify_target")
    verify = mocker.patch("rehuco_core.move_record_job.verify_checksums")

    mover(record, host, check_source=False).run(control)

    verify.assert_not_called()
    spy.assert_called_once()


def test_an_original_that_does_not_verify_is_not_moved(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A source that fails its own check is never copied.

    **Test steps:**

    * make the source verify report a mismatch
    * check the move raises naming it, and nothing reached the destination
    """
    record = make_record(roots[SOURCE_ROOT])
    mocker.patch(
        "rehuco_core.move_record_job.verify_checksums",
        return_value=ChecksumReport(statuses={"content.zip": "mismatched"}),
    )

    with raises(VerifiedCopyError, match="The original did not verify"):
        mover(record, host).run(control)

    assert holds_nothing(roots[DESTINATION_ROOT])


def test_a_corrupted_copy_keeps_the_original(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A copy whose bytes differ from the record stops the move at its check, the original untouched -- and the copy
    is removed, as a cancel removes it: nothing unverified stays at the destination.

    **Test steps:**

    * let the copy run, then change a byte of the copied content
    * check the move raises at the target phase, the original is whole, and the destination root holds nothing
    """
    record = make_record(roots[SOURCE_ROOT])
    real = VerifiedCopy.copy

    def corrupting(self: VerifiedCopy, *args: Any, **kwargs: Any) -> CopyTally:
        tally = real(self, *args, **kwargs)
        (self.target.parent / "content.zip").write_bytes(b"X" + CONTENT[1:])
        return tally

    mocker.patch.object(VerifiedCopy, "copy", autospec=True, side_effect=corrupting)
    job = mover(record, host)

    with raises(VerifiedCopyError, match="did not match"):
        job.run(control)

    assert job.phase is MovePhase.TARGET
    assert (record.parent / "content.zip").read_bytes() == CONTENT
    assert holds_nothing(roots[DESTINATION_ROOT])


def test_a_paused_copy_comes_back_from_its_saved_state_and_finishes(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """A copy paused part-way is written down, and a job restored from that state finishes it.

    **Test steps:**

    * pause a move at its first checkpoint, which is in the copy, and capture its state
    * restore a new job from it and run that
    * check the paused job was in the move phase, and the restored one moved the record
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host, check_source=False)
    job.pause()

    with raises(JobPaused):
        job.run(control)

    assert job.phase is MovePhase.MOVE
    restored = mover(None, host)
    restored.restore_state(job.capture_state())
    restored.run(control)

    assert not record.parent.exists()
    assert (target_of(roots) / "content.zip").read_bytes() == CONTENT


def test_a_canceled_copy_takes_back_what_it_wrote(roots: dict[UUID, Path], host: MagicMock, control: MagicMock) -> None:
    """Canceling a copy part-way removes what it wrote and made; the original is untouched.

    **Test steps:**

    * cancel a move once its copy has reported progress
    * check the cancel came out, the destination root holds nothing, and the original is whole
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host, check_source=False)
    control.report.side_effect = lambda done, total=None: job.cancel() if done else None

    with raises(JobCanceled):
        job.run(control)

    assert holds_nothing(roots[DESTINATION_ROOT])
    assert (record.parent / "content.zip").read_bytes() == CONTENT


def test_a_cancel_that_cannot_take_everything_back_logs_what_stayed(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture, caplog: LogCaptureFixture
) -> None:
    """What a canceled copy cannot remove is logged; the cancel still comes out.

    **Test steps:**

    * make the staged copy's content file refuse to go, and cancel a move once its copy reported progress
    * check the cancel came out, the file was logged, and the staged folder still says whose it is
    """
    record = make_record(roots[SOURCE_ROOT])
    remove = remove_file

    def refusing(path: Path, **options: Any) -> None:
        """Refuse the content file, as a file another program holds open is."""
        if path.name == "content.zip":
            raise PermissionError(errno.EACCES, "Access is denied")
        remove(path, **options)

    mocker.patch.object(verified_copy, "remove_file", side_effect=refusing)
    job = mover(record, host, check_source=False)
    control.report.side_effect = lambda done, total=None: job.cancel() if done else None

    with caplog.at_level(logging.WARNING), raises(JobCanceled):
        job.run(control)

    assert f"left {staged_of(roots) / 'content.zip'} (Access is denied)" in caplog.text
    assert job.left_behind is not None and "content.zip (Access is denied)" in job.left_behind
    assert (staged_of(roots) / REHUMOVE_SUFFIX).is_file()


def test_a_move_with_nothing_to_move_or_nowhere_to_go_is_refused(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """Run without the start check, a move with no record raises a bug's ``ValueError``; one with a destination root
    unmapped fails as the move's own refusal (#719).

    **Test steps:**

    * run a move with no record, then one to a root this machine does not map
    * check the first raises ``ValueError`` and the second ``JobFailed``, each saying which
    """
    with raises(ValueError, match="no record"):
        mover(None, host).run(control)
    with raises(JobFailed, match="not mapped"):
        mover(make_record(roots[SOURCE_ROOT]), host, destination_root=uuid4(), check_source=False).run(control)


def test_a_paused_copy_given_up_on_takes_back_what_it_wrote(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """The queue never runs a paused job it cancels or removes; told so, the job takes its copy back itself.

    **Test steps:**

    * pause a copy once it has reported progress, then tell the job it was given up on
    * check the destination root holds nothing, and the original is whole
    """
    record = make_record(roots[SOURCE_ROOT])
    synchronous_threads(mocker)
    job = mover(record, host, check_source=False)
    control.report.side_effect = lambda done, total=None: job.pause() if done else None
    with raises(JobPaused):
        job.run(control)
    assert any(roots[DESTINATION_ROOT].iterdir())

    job.abandon()

    assert holds_nothing(roots[DESTINATION_ROOT])
    assert (record.parent / "content.zip").read_bytes() == CONTENT


def test_a_copy_given_up_on_with_its_root_unmapped_is_left_and_said_so(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture, caplog: LogCaptureFixture
) -> None:
    """With the destination root no longer mapped there is nowhere to take the copy back from: it stays, logged.

    **Test steps:**

    * pause a copy once it has reported progress, unmap its destination root, and give the job up
    * check the copy is still there and the log says so
    """
    record = make_record(roots[SOURCE_ROOT])
    synchronous_threads(mocker)
    job = mover(record, host, check_source=False)
    control.report.side_effect = lambda done, total=None: job.pause() if done else None
    with raises(JobPaused):
        job.run(control)
    destination = roots.pop(DESTINATION_ROOT)

    with caplog.at_level(logging.WARNING):
        job.abandon()

    assert destination.exists()
    assert "was left in place" in caplog.text


def test_a_cancel_taken_back_leaves_the_copy_alone(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """A cancel dropped by a resume before the run is no cancel: the move runs to its end and keeps its copy.

    **Test steps:**

    * cancel a move, resume it, and run it
    * check the record moved
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    job.cancel()
    job.resume()

    job.run(control)

    assert (target_of(roots) / "info.rehu").is_file()
    assert not record.parent.exists()


def test_removing_the_original_waits_for_a_save(roots: dict[UUID, Path], host: MagicMock, control: MagicMock) -> None:
    """A save of the record still on its way would land in a folder about to go: the move waits for it.

    **Test steps:**

    * say a save of the record is pending, and move it
    * check the move waits at its finish phase, the original still there
    """
    record = make_record(roots[SOURCE_ROOT])
    host.save_pending.return_value = True
    job = mover(record, host)

    with raises(JobWaiting, match="save"):
        job.run(control)

    assert job.phase is MovePhase.FINISH
    assert record.exists()


@mark.parametrize(
    "holder",
    [
        param(LockHolder("bob", "elsewhere", 4242, "rehuco-agent", LOCKED_AT), id="another-machine"),
        param(LockHolder.current("ann", LOCKED_AT.timestamp()), id="this-process"),
    ],
)
def test_removing_the_original_waits_for_a_held_lock(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, holder: LockHolder, freezer: FrozenDateTimeFactory
) -> None:
    """A record whose lock is held is being written: the move waits rather than removing it, and leaves that lock
    alone -- refused before the rename barrier, so a video playing from it is not paused for nothing. This process's
    own lock is refused there too: the step, which takes the lock, would refuse it a moment later (#635).

    **Test steps:**

    * freeze the clock at the lock's time, so a run reaching this test minutes after collection still finds it fresh
    * write that lock beside the record naming its holder, and move it through a barrier with a before-listener
    * check the move waits at its finish phase, the original whole, the lock as written, and the listener never told
    """
    freezer.move_to(LOCKED_AT)
    record = make_record(roots[SOURCE_ROOT])
    lock = lock_path_for(record)
    held = holder.text()
    lock.write_text(held, encoding="utf-8")
    coordinator = RenameCoordinator()
    told: list[Path] = []
    coordinator.add_before_rename_listener(told.append)
    job = mover(record, host, coordinator=coordinator)

    with raises(JobWaiting, match="locked"):
        job.run(control)

    assert job.phase is MovePhase.FINISH
    assert record.is_file()
    assert lock.read_text(encoding="utf-8") == held
    assert not told


def test_an_original_in_a_folder_that_takes_no_lock_is_still_removed(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A folder this process may not create a lock in -- a read-only one on POSIX (#711) -- takes none, and the move
    finishes all the same: no save can land there either (#635).

    **Test steps:**

    * refuse every lock file under the source root the way such a folder does, and move a record
    * check the move finished, the copy there and the original gone
    """
    record = make_record(roots[SOURCE_ROOT])
    create = getattr(RecordFileLock, "_RecordFileLock__create")  # noqa: B009  # name-mangled: what the folder refuses

    def refused_at_the_source(lock: RecordFileLock, text: str) -> None:
        """Refuse a lock file in the source root; create any other."""
        if lock.path.is_relative_to(roots[SOURCE_ROOT]):
            raise PermissionError("read-only folder")
        create(lock, text)

    mocker.patch.object(RecordFileLock, "_RecordFileLock__create", autospec=True, side_effect=refused_at_the_source)
    # no source verify: one run a second after the record was made re-dates its entries, and that write takes a lock
    job = mover(record, host, check_source=False)

    job.run(control)

    assert job.phase is MovePhase.DONE
    assert (target_of(roots) / "content.zip").read_bytes() == CONTENT
    assert not record.parent.exists()


def test_the_original_is_removed_with_its_lock_held(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """The original's lock is held across the step's listing and its removal, so another machine's save cannot come
    between the two (#635), and is gone once the original is.

    **Test steps:**

    * move a record, noting whether its lock is there when the original is checked in the step, and when the move is
      announced
    * check it was there for the one and gone for the other, before the cleanup removed the folder
    """
    record = make_record(roots[SOURCE_ROOT])
    check = VerifiedCopy.check_unchanged
    locked: list[bool] = []

    def check_noting_the_lock(copy: VerifiedCopy, listing: SourceListing) -> None:
        """Note whether the lock is held, then check."""
        locked.append(lock_path_for(record).is_file())
        check(copy, listing)

    mocker.patch.object(VerifiedCopy, "check_unchanged", check_noting_the_lock)
    coordinator = RenameCoordinator()
    coordinator.add_rename_listener(lambda _relocation: locked.append(lock_path_for(record).is_file()))
    job = mover(record, host, coordinator=coordinator)

    job.run(control)

    assert locked == [True, False]
    assert job.phase is MovePhase.DONE


def test_what_the_original_kept_is_said_in_the_outcome(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A file of the original that will not go makes the move's outcome not clean, naming it.

    **Test steps:**

    * make the cleanup leave one item, and move the record
    * check the outcome is not clean and names it
    """
    record = make_record(roots[SOURCE_ROOT])
    mocker.patch(
        f"{MODULE}.remove_leftovers",
        return_value=LeftoversRemoved(0, 0, [Leftover("kept.txt", "Access is denied", folder=False)]),
    )
    job = mover(record, host)

    job.run(control)

    assert job.outcome is not None and not job.outcome.clean
    assert "kept.txt (Access is denied)" in job.outcome.summary


def test_a_quit_before_the_cleanup_still_removes_what_is_left(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """Once the original stopped being a record, what is left of it is written down: a retry stays in the cleanup,
    and a job restored from that state removes it.

    **Test steps:**

    * make the cleanup fail the first time, and move a record: the job stops in its cleanup phase, the copy whole
    * retry it in place: the phase stays
    * restore a new job from its state and run it: the original is gone, the left folders too
    """
    record = make_record(roots[SOURCE_ROOT])
    cleanup = mocker.patch(f"{MODULE}.remove_leftovers", side_effect=PermissionError(errno.EACCES, "denied"))
    job = mover(record, host, remove_empty_folders=True)

    with raises(PermissionError):
        job.run(control)

    assert job.phase is MovePhase.CLEANUP
    assert not record.exists() and (record.parent / "content.zip").exists()
    job.reset()
    assert job.phase is MovePhase.CLEANUP

    mocker.stop(cleanup)
    restored = mover(None, host)
    restored.restore_state(job.capture_state())
    restored.run(control)

    assert restored.phase is MovePhase.DONE and restored.cleanup is None
    assert not (roots[SOURCE_ROOT] / "Old").exists()
    assert restored.outcome is not None and restored.outcome.clean


def test_a_move_given_up_on_in_its_cleanup_finishes_removing_the_original(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """The copy verified, so a cancel past that point takes nothing back: the job given up on finishes the cleanup,
    and the copy stays.

    **Test steps:**

    * make the cleanup fail once, and move a record: the job stops in its cleanup phase
    * give the job up
    * check the original is gone, the copy is whole, and the job is done
    """
    record = make_record(roots[SOURCE_ROOT])
    synchronous_threads(mocker)
    cleanup = mocker.patch(f"{MODULE}.remove_leftovers", side_effect=PermissionError(errno.EACCES, "denied"))
    job = mover(record, host)
    with raises(PermissionError):
        job.run(control)
    mocker.stop(cleanup)

    job.abandon()

    assert job.phase is MovePhase.DONE
    assert not record.parent.exists()
    assert (target_of(roots) / "content.zip").read_bytes() == CONTENT


def test_a_record_holding_a_link_is_not_moved_and_leaves_nothing(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """A link found in the record refuses the move, and nothing is left at the destination.

    **Test steps:**

    * link an outside folder into a record, and move it with checking the original off
    * check the move raises, the destination root holds nothing, and the original is whole
    """
    record = make_record(roots[SOURCE_ROOT])
    outside = roots[SOURCE_ROOT].parent / "outside"
    outside.mkdir()
    directory_link(record.parent / "linked", outside)

    with raises(LinkInRecordError):
        mover(record, host, check_source=False).run(control)

    assert holds_nothing(roots[DESTINATION_ROOT])
    assert record.exists()


def test_a_copy_stopped_by_anything_but_a_refusal_is_kept_to_resume_from(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A share that goes away is no verdict on the copy: what was copied stays, for a retry to resume from.

    **Test steps:**

    * make the copy's check fail with an I/O error, and move a record
    * check the error came out and the copy is still in its staged folder
    """
    record = make_record(roots[SOURCE_ROOT])
    mocker.patch.object(VerifiedCopy, "verify_target", side_effect=OSError(errno.EIO, "the share went away"))

    with raises(OSError, match="went away"):
        mover(record, host).run(control)

    assert (staged_of(roots) / "content.zip").read_bytes() == CONTENT


def test_a_reader_that_does_not_let_go_makes_the_move_wait(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A reader still holding the record when the original is to be detached, or renamed, is waited for, not failed
    on.

    **Test steps:**

    * make the barrier time out, and move a record as a copy, then another as a rename
    * check each waits, the copy at its finish phase with the original whole
    """
    record = make_record(roots[SOURCE_ROOT])
    mocker.patch.object(RenameCoordinator, "run", side_effect=RenameYieldTimeout("A task is still reading."))
    copying = mover(record, host)
    renaming = mover(record, host, mode=MoveMode.RENAME, new_name="Other")

    with raises(JobWaiting, match="still reading"):
        copying.run(control)
    with raises(JobWaiting, match="still reading"):
        renaming.run(control)

    assert copying.phase is MovePhase.FINISH
    assert record.exists()


def test_an_original_that_changed_is_compared_again(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """An original found changed when it is to be detached is brought level again, and then detached.

    **Test steps:**

    * make the first detach say the original changed, and move a record, counting the comparisons
    * check the copy was brought level twice, and the move landed
    """
    record = make_record(roots[SOURCE_ROOT])
    real = VerifiedCopy.check_unchanged
    calls: list[int] = []

    def changed_once(self: VerifiedCopy, listing: Any) -> None:
        calls.append(1)
        if len(calls) == 1:
            raise SourceChangedError("The record changed while being moved.")
        real(self, listing)

    mocker.patch.object(VerifiedCopy, "check_unchanged", autospec=True, side_effect=changed_once)
    reconcile = mocker.spy(VerifiedCopy, "reconcile")

    mover(record, host).run(control)

    assert reconcile.call_count == 2
    assert not record.parent.exists()


def test_the_original_place_is_forgotten_by_the_trust(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """Once the original is gone, the trust it earned where it was is dropped; the copy earned its own.

    **Test steps:**

    * move a record with a trust stand-in
    * check the original's place was forgotten
    """
    record = make_record(roots[SOURCE_ROOT])
    trust = MagicMock(spec=ChecksumTrust)
    trust.trusted_since.return_value = None

    mover(record, host, trust=trust).run(control)

    trust.forget.assert_called_once_with(record)


def test_the_left_folders_go_when_asked(roots: dict[UUID, Path], host: MagicMock, control: MagicMock) -> None:
    """With the setting on, the folders the record left are removed while empty, up to its root.

    **Test steps:**

    * move a folder record with removing left-behind folders on
    * check its old parent folder is gone and its root is not
    """
    record = make_record(roots[SOURCE_ROOT])

    mover(record, host, remove_empty_folders=True).run(control)

    assert not (roots[SOURCE_ROOT] / "Old").exists()
    assert roots[SOURCE_ROOT].is_dir()


def test_a_left_folder_holding_only_an_excluded_file_goes_through_the_deleter(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """A folder the record left holding only a ``.DS_Store`` is empty: the file goes through the deleter handed to the
    job, then the folder (#714).

    **Test steps:**

    * put a ``.DS_Store`` in the record's old parent folder
    * move the record with removing left-behind folders on, and a deleter that unlinks and remembers
    * check the deleter was handed the file, and the old parent folder is gone
    """
    record = make_record(roots[SOURCE_ROOT])
    junk = roots[SOURCE_ROOT] / "Old" / ".DS_Store"
    junk.write_bytes(b"junk")
    deleter = Mock(spec=Deleter)
    deleter.delete.side_effect = lambda path: path.unlink()

    mover(record, host, remove_empty_folders=True, deleter=deleter).run(control)

    deleter.delete.assert_called_once_with(junk)
    assert not (roots[SOURCE_ROOT] / "Old").exists()


def test_a_restored_move_asks_the_app_for_its_deleter_and_keeps_its_patterns(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A move handed no deleter -- every move the app queues, and one restored after a restart -- asks the app's
    provider as it removes, and the patterns it was queued with decide what is no content (#714).

    **Test steps:**

    * put a ``cache.tmp`` in the record's old parent folder, and make the provider answer a deleter that unlinks
    * queue a move naming ``*.tmp`` excluded, restore another from its state, and run that one
    * check the provider's deleter was handed the file, and the old parent folder is gone
    """
    record = make_record(roots[SOURCE_ROOT])
    junk = roots[SOURCE_ROOT] / "Old" / "cache.tmp"
    junk.write_bytes(b"junk")
    deleter = mocker.patch(f"{MODULE}.DEFAULT_DELETER_PROVIDER").resolve.return_value
    deleter.delete.side_effect = Path.unlink
    queued = mover(record, host, remove_empty_folders=True, excluded_patterns=("*.tmp",))
    restored = mover(None, host)
    restored.restore_state(queued.capture_state())

    restored.run(control)

    deleter.delete.assert_called_once_with(junk)
    assert not (roots[SOURCE_ROOT] / "Old").exists()


def test_a_left_folder_whose_excluded_file_the_deleter_refuses_stays(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """A file the deleter refuses keeps its folder, and the move still ends (#714).

    **Test steps:**

    * put a ``.DS_Store`` in the record's old parent folder
    * move the record with a deleter that refuses
    * check the folder and the file stay, and the move is done
    """
    record = make_record(roots[SOURCE_ROOT])
    junk = roots[SOURCE_ROOT] / "Old" / ".DS_Store"
    junk.write_bytes(b"junk")
    deleter = Mock(spec=Deleter)
    deleter.delete.side_effect = PermissionError(errno.EACCES, "denied")

    job = mover(record, host, remove_empty_folders=True, deleter=deleter)
    job.run(control)

    assert junk.is_file()
    assert job.phase is MovePhase.DONE


# endregion


# region a rename on one volume
def test_a_verified_rename_checks_before_and_after(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A rename with its setting on verifies the record, renames it through the rename barrier, and verifies it again.

    **Test steps:**

    * move a folder record as a rename, verifying on, counting verifies
    * check two verifies ran, the record is at the destination, and the outcome names it
    """
    record = make_record(roots[SOURCE_ROOT])
    spy = mocker.spy(move_record_job, "verify_checksums")
    job = mover(record, host, mode=MoveMode.RENAME, check_renamed=True)

    job.run(control)

    assert spy.call_count == 2
    assert job.source == target_of(roots) / "info.rehu"
    assert job.outcome is not None and job.outcome.summary == f"Moved to {target_of(roots).parent}"


def test_an_unverified_rename_reads_nothing(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """With its setting off, a rename is only the rename.

    **Test steps:**

    * move a folder record with no checksums as a rename, verifying off, removing left folders on
    * check nothing was verified, the record moved, and its old parent is gone
    """
    record = make_record(roots[SOURCE_ROOT], checksums=False)
    verify = mocker.patch("rehuco_core.move_record_job.verify_checksums")

    mover(record, host, mode=MoveMode.RENAME, remove_empty_folders=True).run(control)

    verify.assert_not_called()
    assert (target_of(roots) / "content.zip").is_file()
    assert not (roots[SOURCE_ROOT] / "Old").exists()


@mark.parametrize(
    ("after", "raised", "said"),
    [
        param(ChecksumReport(statuses={"a": "missing"}), VerifiedCopyError, "did not verify there", id="mismatch"),
        param(ChecksumRecordError("Not JSON: info.checksum"), JobFailed, "Not JSON", id="unreadable-record"),
    ],
)
def test_a_rename_that_does_not_verify_after_says_so(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    roots: dict[UUID, Path],
    host: MagicMock,
    control: MagicMock,
    mocker: MockerFixture,
    after: object,
    raised: type[Exception],
    said: str,
) -> None:
    """The record moved, so a failed check after it -- a mismatch, or a checksum record this build cannot read (#719)
    -- is reported as that, and the move is over: a retry never renames it again.

    **Test steps:**

    * make the first verify clean and the second refuse, and rename with verifying on
    * check the move raises naming the refusal, its phase is done, and the record is at the destination
    """
    record = make_record(roots[SOURCE_ROOT])
    mocker.patch(
        "rehuco_core.move_record_job.verify_checksums",
        side_effect=[ChecksumReport(statuses={"content.zip": "matched"}), after],
    )
    job = mover(record, host, mode=MoveMode.RENAME, check_renamed=True)

    with raises(raised, match=said):
        job.run(control)

    assert job.phase is MovePhase.DONE
    assert (target_of(roots) / "info.rehu").is_file()


def test_a_rename_across_devices_becomes_a_copy(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A rename the system refuses as crossing devices is done as a verified copy instead.

    **Test steps:**

    * make the coordinator's rename raise ``EXDEV``, and move a folder record as a rename
    * check the job turned into a copy and the record moved
    """
    record = make_record(roots[SOURCE_ROOT])
    mocker.patch.object(RenameCoordinator, "rename", side_effect=OSError(errno.EXDEV, "cross-device link"))
    job = mover(record, host, mode=MoveMode.RENAME)

    job.run(control)

    assert job.mode is MoveMode.COPY
    assert not record.parent.exists()
    assert (target_of(roots) / "content.zip").read_bytes() == CONTENT


def test_a_rename_failing_otherwise_fails_the_move(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """Any other refusal is the move's failure, and the job stays a rename.

    **Test steps:**

    * make the coordinator's rename raise a denial, and move a folder record as a rename
    * check the denial came out, and nothing was undone (a rename's cancel has nothing to take back)
    """
    record = make_record(roots[SOURCE_ROOT])
    mocker.patch.object(RenameCoordinator, "rename", side_effect=PermissionError(errno.EACCES, "denied"))
    job = mover(record, host, mode=MoveMode.RENAME)

    with raises(PermissionError):
        job.run(control)

    assert job.mode is MoveMode.RENAME


def test_a_canceled_rename_has_nothing_to_take_back(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """A rename canceled before it ran leaves everything as it was.

    **Test steps:**

    * cancel a verified rename before it starts
    * check the cancel came out and the record is where it was
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host, mode=MoveMode.RENAME, check_renamed=True)
    job.cancel()

    with raises(JobCanceled):
        job.run(control)

    assert record.exists()


# endregion
