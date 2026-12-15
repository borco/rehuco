"""Tests for the move job (#339) coming back after a crash (#736): what it saved while it ran, what it finds on disk,
and what a queue that could not be saved makes it do.

Split from :mod:`test_move_record_job_state`; the fixtures and helpers of :mod:`test_move_record_job` are imported by
name.
"""

import errno
import json
import logging
import shutil
from collections.abc import Callable, Sequence
from pathlib import Path
from threading import Event
from typing import Any, Final
from unittest.mock import MagicMock
from uuid import UUID

from borco_core import Presence
from pytest import LogCaptureFixture, mark, raises
from pytest_mock import MockerFixture
from rehuco_core import (
    DEFAULT_TEMPORARY_FOLDER,
    FINISHED_JOB_STATES,
    RECORD_MOVE_KIND,
    CopyJournal,
    JobCanceled,
    JobFailed,
    JobState,
    JobStatus,
    JobWaiting,
    MoveMode,
    MovePhase,
    MoveRecordJob,
    MoveStep,
    RecordMoveHost,
    RenameCoordinator,
    TaskJobRegistry,
    TaskQueue,
    generate_checksums,
)

from rehuco_core_tests.test_move_record_job import (  # noqa: F401  # pylint: disable=unused-import
    CONTENT,
    DESTINATION_ROOT,
    INTO,
    MODULE,
    NEW_NAME,
    SOURCE_ROOT,
    fixture_control,
    fixture_host,
    fixture_roots,
    holds_nothing,
    make_record,
    mover,
    staged_of,
    synchronous_threads,
    target_of,
)
from rehuco_core_tests.test_move_record_job_offline import offline

TIMEOUT: Final = 30.0
"""How long a test waits for a queue's job to end, in seconds."""


# region Sample classes


class Crash(BaseException):
    """The process going away mid-run: nothing in the job catches it, and nothing after it runs."""


class QueueFile:
    """Keeps a queue in a file, as the agent's store does, and copies the disk aside once: the image a crash at that
    moment would leave -- the file as last written, everything else as it then is.

    :param queue: the queue to keep.
    :param world: the folder holding the roots, where the file goes too.
    :param image: where the disk is copied to.
    """

    def __init__(self, queue: TaskQueue, world: Path, image: Path) -> None:
        self.__queue: Final = queue
        self.__world: Final = world
        self.__image: Final = image
        self.__states: Final[dict[int, JobState]] = {}
        self.ended: Final = Event()
        """Set once a job reached a state it does not leave by itself."""

    def save(self) -> bool:
        """Write the queue down.

        :returns: ``True``.
        """
        (self.__world / "queue.json").write_text(json.dumps(self.__queue.serialize()))
        return True

    def job_enqueued(self, status: JobStatus, index: int) -> None:
        """Save the new job."""
        del index
        self.__states[status.serial] = status.state
        self.save()

    def job_updated(self, status: JobStatus) -> None:
        """Save a job that moved; copy the disk aside at the first bytes a copy wrote."""
        job = self.__queue.job(status.serial)
        copying = isinstance(job, MoveRecordJob) and job.phase is MovePhase.MOVE
        if status.done and copying and not self.__image.exists():
            shutil.copytree(self.__world, self.__image)
        if self.__states.get(status.serial) != status.state:
            self.__states[status.serial] = status.state
            self.save()
        if status.state in FINISHED_JOB_STATES:
            self.ended.set()

    def job_captured(self, status: JobStatus) -> bool:
        """Save a running job's state.

        :returns: ``True``.
        """
        del status
        return self.save()

    def jobs_reordered(self, serials: Sequence[int]) -> None:
        """Nothing these tests reorder."""

    def jobs_removed(self, serials: Sequence[int]) -> None:
        """Nothing these tests remove."""

    def queue_paused_changed(self, paused: bool) -> None:
        """Nothing these tests pause."""


# endregion


def crashing_run(
    job: MoveRecordJob,
    control: MagicMock,
    *,
    before: Callable[[], bool] | None = None,
    after: Callable[[], bool] | None = None,
) -> list[dict[str, Any]]:
    """Run ``job`` as the queue would, keeping each state it hands over, until it crashes: at a hand-over ``before``
    or ``after`` picks, or with neither once its copy has written its first bytes.

    :param job: the move.
    :param control: the engine's face to it; left as it was found.
    :param before: asked at each hand-over; ``True`` crashes before the state is kept.
    :param after: asked once each state is kept; ``True`` crashes then.
    :returns: every state the queue would have written down, the one it took at enqueue first.
    """
    states = [job.capture_state()]

    def report(done: int, total: int | None = None) -> None:
        """Crash once the copy has written something, when no hand-over was picked."""
        del total
        if before is None and after is None and done and job.phase is MovePhase.MOVE:
            raise Crash

    def capture() -> bool:
        """Keep the state as the queue would write it, crashing where asked."""
        if before is not None and before():
            raise Crash
        states.append(job.capture_state())
        if after is not None and after():
            raise Crash
        return True

    control.capture.side_effect = capture
    control.report.side_effect = report
    with raises(Crash):
        job.run(control)
    control.capture.side_effect = None
    control.report.side_effect = None
    return states


def restored_from(state: dict[str, Any], host: MagicMock) -> MoveRecordJob:
    """A move as a restart brings it back.

    :param state: the state the saved queue holds.
    :param host: the host.
    :returns: a new job, restored.
    """
    job = mover(None, host)
    job.restore_state(state)
    return job


def make_file_record(root: Path) -> Path:
    """A file record at ``root/Old/foo.rehu`` with one content file and its checksums.

    :param root: the source root's folder.
    :returns: its ``foo.rehu``.
    """
    folder = root / "Old"
    folder.mkdir(parents=True)
    (folder / "foo.zip").write_bytes(CONTENT)
    record = folder / "foo.rehu"
    record.write_text("{}")
    generate_checksums(record)
    return record


def host_of(world: Path) -> tuple[dict[UUID, Path], MagicMock]:
    """Two roots under ``world``, and a host mapping them.

    :param world: the folder holding both roots.
    :returns: the roots' folders by id, and the host.
    """
    roots = {SOURCE_ROOT: world / "a", DESTINATION_ROOT: world / "b"}
    host = MagicMock(spec=RecordMoveHost)
    host.root_folder.side_effect = roots.get
    host.temporary_folder.return_value = DEFAULT_TEMPORARY_FOLDER
    host.root_file.return_value = None
    host.save_pending.return_value = False
    return roots, host


def run_kept(queue: TaskQueue, world: Path, image: Path, start: Callable[[], object]) -> None:
    """Keep ``queue`` in a file under ``world``, start its work, wait for a job to end, and shut the queue down.

    :param queue: the queue.
    :param world: the folder holding the roots and the queue's file.
    :param image: where the disk is copied to at a copy's first bytes.
    :param start: what gives the queue its job.
    """
    kept = QueueFile(queue, world, image)
    queue.add_listener(kept)
    start()
    assert kept.ended.wait(TIMEOUT)
    queue.shutdown()


# region a copy that crashed


def test_a_copy_that_crashed_comes_back_from_its_saved_state_and_finishes(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """A copy interrupted without a pause is restored from the last state it handed over, adopts what it wrote, and
    finishes -- rather than refusing its own folder as *already exists*.

    **Test steps:**

    * move a folder record, crashing once the copy has written its first bytes, keeping each state handed over
    * check the last state names the reservation of the record's own folder, in the move phase
    * restore a new job from it and run it
    * check the record moved whole and the original is gone
    """
    record = make_record(roots[SOURCE_ROOT])
    states = crashing_run(mover(record, host, check_source=False), control)

    assert states[-1]["phase"] == MovePhase.MOVE.value
    assert states[-1]["reservation"]["folder_record"]
    assert NEW_NAME not in states[-1]["journal"]["made"]  # the reservation's, never the copy's to name (#744)
    restored_from(states[-1], host).run(control)

    assert (target_of(roots) / "content.zip").read_bytes() == CONTENT
    assert not record.parent.exists()


def test_a_file_record_s_copy_that_crashed_comes_back_and_finishes(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """A file record's files land in a folder the move did not make, so each is handed over before it is written,
    and a copy that crashed finds them all its own.

    **Test steps:**

    * make the destination folder, then move a file record into it, crashing once its first bytes are written
    * check the last state names the file being written
    * restore a new job from it and run it
    * check the record's files are at the destination under the new name and the original is gone
    """
    record = make_file_record(roots[SOURCE_ROOT])
    destination = roots[DESTINATION_ROOT].joinpath(*INTO.parts)
    destination.mkdir(parents=True)
    states = crashing_run(mover(record, host, check_source=False), control)

    assert states[-1]["journal"] == {"written": [f"{NEW_NAME}.zip"], "made": []}
    restored_from(states[-1], host).run(control)

    assert (destination / f"{NEW_NAME}.zip").read_bytes() == CONTENT
    assert (destination / f"{NEW_NAME}.rehu").is_file()
    assert not record.exists()


def test_a_copy_that_crashed_and_is_given_up_on_at_once_takes_back_what_its_reservation_holds(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A copy restored after a crash and given up on before it runs again takes back the file the crashed run wrote
    unnamed: its staged folder is proven the move's by its token (#737), so all in it is the copy's.

    **Test steps:**

    * move a folder record, crashing once its first bytes are written, and restore a job from the last state
    * give the restored job up while it is idle
    * check the destination root holds nothing and the original is whole
    """
    synchronous_threads(mocker)
    record = make_record(roots[SOURCE_ROOT])
    states = crashing_run(mover(record, host, check_source=False), control)
    assert (staged_of(roots) / "content.zip").exists()

    restored_from(states[-1], host).abandon()

    assert holds_nothing(roots[DESTINATION_ROOT])
    assert (record.parent / "content.zip").read_bytes() == CONTENT


def test_a_copy_that_crashed_and_is_canceled_once_it_runs_again_takes_back_all_it_wrote(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """A copy restored after a crash names what the crashed run wrote as it goes over it, so a cancel once it runs
    again takes everything back.

    **Test steps:**

    * move a folder record, crashing once its first bytes are written, and restore a job from the last state
    * run the restored job, canceling it at its first progress past zero
    * check the cancel came out, the destination root holds nothing, and the original is whole
    """
    record = make_record(roots[SOURCE_ROOT])
    states = crashing_run(mover(record, host, check_source=False), control)
    restored = restored_from(states[-1], host)
    control.report.side_effect = lambda done, total=None: restored.cancel() if done else None

    with raises(JobCanceled):
        restored.run(control)

    assert holds_nothing(roots[DESTINATION_ROOT])
    assert (record.parent / "content.zip").read_bytes() == CONTENT


def test_a_copy_whose_original_is_gone_is_not_taken_back(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture, caplog: LogCaptureFixture
) -> None:
    """A copy is only ever taken back beside a whole original: with the original's record gone, the copy may be all
    there is, so giving the move up leaves it and says so.

    **Test steps:**

    * move a folder record, crashing once its first bytes are written, and restore a job from the last state
    * delete the original's record by hand, then give the restored job up
    * check the copy's file is still in its staged folder, and the log says why
    """
    synchronous_threads(mocker)
    record = make_record(roots[SOURCE_ROOT])
    states = crashing_run(mover(record, host, check_source=False), control)
    restored = restored_from(states[-1], host)
    record.unlink()

    with caplog.at_level(logging.WARNING):
        restored.abandon()

    assert (staged_of(roots) / "content.zip").read_bytes() == CONTENT
    assert "the original is gone" in caplog.text


def test_a_copy_that_crashed_before_its_reservation_was_made_gives_it_back_quietly(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture, caplog: LogCaptureFixture
) -> None:
    """A crash between the reservation being written down and being made leaves a state naming a place with nothing
    there (#744); giving that move up removes nothing, and says so.

    **Test steps:**

    * move a folder record, crashing right after the hand-over that names its reservation, before it is made
    * restore a job from the last state and give it up
    * check the destination root holds nothing, and the log says the reservation was gone
    """
    synchronous_threads(mocker)
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host, check_source=False)
    states = crashing_run(job, control, after=lambda: job.reservation is not None)
    assert states[-1]["reservation"] is not None

    with caplog.at_level(logging.WARNING):
        restored_from(states[-1], host).abandon()

    assert holds_nothing(roots[DESTINATION_ROOT])
    assert "was gone, so nothing there was removed" in caplog.text


# endregion

# region what a move hands over


def test_a_move_hands_its_state_over_at_every_phase_change(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """Each phase change is handed over, the reservation before it is made, and the promote that detaches the original
    before it is done (#737).

    **Test steps:**

    * move a folder record, keeping the phase and the pending step of each state handed over
    * check they run through every phase in order, the reservation first (#744) and the finish phase twice -- the
      second time with the promote pending -- and none is handed over at done: the engine writes the finish down with
      its outcome
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    handed: list[tuple[str, str | None]] = []

    def capture() -> bool:
        """Keep the phase and the pending step of the state handed over."""
        state = job.capture_state()
        handed.append((state["phase"], state["pending"] and state["pending"]["step"]))
        return True

    control.capture.side_effect = capture

    job.run(control)

    assert handed == [
        (MovePhase.SOURCE.value, None),
        (MovePhase.MOVE.value, None),
        (MovePhase.TARGET.value, None),
        (MovePhase.FINISH.value, None),
        (MovePhase.FINISH.value, MoveStep.PROMOTE.value),
        (MovePhase.CLEANUP.value, None),
    ]
    assert job.pending is None


def test_a_rename_that_becomes_a_copy_hands_over_each_step(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A rename says it is about to rename; refused as crossing devices, it hands over that it is a copy now, back at
    its source check, with no rename pending -- and then all a copy hands over.

    **Test steps:**

    * make the coordinator's rename raise ``EXDEV``, and move a folder record as a rename, keeping the phase, the mode
      and the pending step of each state handed over
    * check the rename was pending once, the copy started from its source check, and the record moved
    """
    record = make_record(roots[SOURCE_ROOT])
    mocker.patch.object(RenameCoordinator, "rename", side_effect=OSError(errno.EXDEV, "cross-device link"))
    job = mover(record, host, mode=MoveMode.RENAME)
    handed: list[tuple[str, str, str | None]] = []

    def capture() -> bool:
        """Keep the phase, the mode and the pending step of the state handed over."""
        state = job.capture_state()
        handed.append((state["phase"], state["mode"], state["pending"] and state["pending"]["step"]))
        return True

    control.capture.side_effect = capture

    job.run(control)

    assert handed[:3] == [
        (MovePhase.MOVE.value, MoveMode.RENAME.value, None),
        (MovePhase.MOVE.value, MoveMode.RENAME.value, MoveStep.RENAME.value),
        (MovePhase.SOURCE.value, MoveMode.COPY.value, None),
    ]
    # a copy now: its reservation handed over first (#744), then all a copy hands over
    assert [phase for phase, _, _ in handed[3:]] == ["source", "move", "target", "finish", "finish", "cleanup"]
    assert (target_of(roots) / "content.zip").read_bytes() == CONTENT


# endregion

# region a crash around the step that cannot be taken back


def test_a_crash_after_the_original_was_detached_comes_back_to_the_cleanup(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """The original stops being a record before the queue can say so. A crash between the two leaves a saved move
    still in its finish phase -- with the promote pending (#737), which is what lets it see the record is at the copy
    now and go on to remove what is left of the original.

    **Test steps:**

    * move a folder record, crashing at the hand-over that follows the detach
    * check the last state is in the finish phase with the promote pending, the original's record is gone and its
      content file is not
    * restore a job from it, and check it may start
    * run it, and check it finished: the record is at the copy, the original is gone, and the outcome says moved
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    states = crashing_run(job, control, before=lambda: job.phase is MovePhase.CLEANUP)

    assert (states[-1]["phase"], states[-1]["pending"]["step"]) == ("finish", "promote")
    assert not record.exists()
    assert (record.parent / "content.zip").exists()
    restored = restored_from(states[-1], host)
    assert restored.validate() is None
    restored.run(control)

    assert restored.phase is MovePhase.DONE
    assert restored.source == target_of(roots) / "info.rehu"
    assert restored.origin == record
    assert not record.parent.exists()
    assert restored.outcome is not None and restored.outcome.summary.startswith("Moved to")


def test_a_crash_before_the_original_was_detached_detaches_it_again(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """A detach that was said but not made is simply made by the finish phase: the original is still a record, so
    the pending step is dropped.

    **Test steps:**

    * move a folder record, crashing right after the hand-over that says the detach is pending
    * check the original's record is still there
    * restore a job from the last state and run it
    * check it finished with nothing pending, the record moved and the original gone
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    states = crashing_run(job, control, after=lambda: job.pending is not None)

    assert record.exists()
    restored = restored_from(states[-1], host)
    assert restored.pending is not None
    restored.run(control)

    assert (restored.phase, restored.pending) == (MovePhase.DONE, None)
    assert (target_of(roots) / "info.rehu").is_file()
    assert not record.parent.exists()


def test_a_move_given_up_on_after_a_crash_past_the_detach_keeps_the_copy(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """Past the detach the copy is the record. A move restored from before it and given up on while idle must not
    take the copy back as if the original were whole: it reads the disk first, and finishes removing the original.

    **Test steps:**

    * move a folder record, crashing at the hand-over that follows the detach, and restore a job from the last state
    * give the restored job up while it is idle
    * check the copy is whole with its record, what was left of the original is gone, and the move is done
    """
    synchronous_threads(mocker)
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    states = crashing_run(job, control, before=lambda: job.phase is MovePhase.CLEANUP)
    restored = restored_from(states[-1], host)

    restored.abandon()

    assert (target_of(roots) / "info.rehu").is_file()
    assert (target_of(roots) / "content.zip").read_bytes() == CONTENT
    assert not record.parent.exists()
    assert restored.phase is MovePhase.DONE


def test_a_pending_step_waits_for_an_end_that_does_not_answer(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """Which side of the detach a crash fell on cannot be read off a share that is off: the move waits with the step
    still pending, and one given up on meanwhile removes nothing.

    **Test steps:**

    * move a folder record, crashing at the hand-over that follows the detach, and restore a job from the last state
    * make the source's share not answer, and check the job may start, and running it waits for the source
    * give it up, and check the copy and what is left of the original are both still there, the step still pending
    """
    synchronous_threads(mocker)
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    states = crashing_run(job, control, before=lambda: job.phase is MovePhase.CLEANUP)
    restored = restored_from(states[-1], host)
    offline(mocker, roots[SOURCE_ROOT])

    assert restored.validate() is None
    with raises(JobWaiting, match="Waiting for the source"):
        restored.run(control)
    restored.abandon()

    assert restored.pending is not None
    assert (target_of(roots) / "content.zip").exists()
    assert (record.parent / "content.zip").exists()


def test_a_pending_step_waits_for_a_landing_place_that_does_not_answer(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """With the record gone from where it was, only its landing place can say whether it moved; when that alone does
    not answer, the move waits for the destination.

    **Test steps:**

    * move a folder record, crashing at the hand-over that follows the detach, and restore a job from the last state
    * make the record read as gone, its landing place as not answering, and both roots as present
    * run the job, and check it waits for the destination with the step still pending
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    states = crashing_run(job, control, before=lambda: job.phase is MovePhase.CLEANUP)
    restored = restored_from(states[-1], host)
    landed = target_of(roots) / "info.rehu"
    answers = {record: Presence.GONE, landed: Presence.OFFLINE}
    mocker.patch(f"{MODULE}.presence_of", side_effect=lambda path, *_, **__: answers.get(path, Presence.PRESENT))

    with raises(JobWaiting, match="Waiting for the destination"):
        restored.run(control)

    assert restored.pending is not None


def test_a_crash_after_a_verified_rename_was_made_comes_back_to_its_check(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """A rename moves the record before the queue can say so. A crash between the two leaves a saved move that still
    names the record where it was -- with the rename pending, so it finds the record at its new place and checks it
    there instead of failing as *no longer exists*.

    **Test steps:**

    * move a folder record as a verified rename, crashing at the hand-over that follows the rename
    * check the last state is in the move phase with the rename pending, and the record is at its new place
    * restore a job from it, check it may start, and run it
    * check it finished, following the record to its new place
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host, mode=MoveMode.RENAME, check_renamed=True)
    states = crashing_run(job, control, before=lambda: job.phase is MovePhase.TARGET)

    assert (states[-1]["phase"], states[-1]["pending"]["step"]) == ("move", "rename")
    assert not record.exists()
    restored = restored_from(states[-1], host)
    assert restored.validate() is None
    restored.run(control)

    assert restored.phase is MovePhase.DONE
    assert restored.source == target_of(roots) / "info.rehu"
    assert (target_of(roots) / "content.zip").read_bytes() == CONTENT


def test_a_rename_that_was_made_before_a_crash_is_not_made_again(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """An unverified rename is the whole move, so one made before a crash leaves nothing to do but say so; and a
    record that is at neither end is gone, pending step or not.

    **Test steps:**

    * move a folder record as a rename, keeping each state handed over, and take the one with the rename pending
    * restore a job from it, check it may start, run it, and check it is done with an outcome, at the new place
    * remove the record from its new place, restore another job, and check it says the record no longer exists
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host, mode=MoveMode.RENAME)
    states: list[dict[str, Any]] = []
    control.capture.side_effect = lambda: states.append(job.capture_state()) or True
    job.run(control)
    (pending,) = [state for state in states if state["pending"]]

    restored = restored_from(pending, host)
    assert restored.validate() is None
    restored.run(control)

    assert (restored.phase, restored.pending) == (MovePhase.DONE, None)
    assert restored.source == target_of(roots) / "info.rehu"
    assert restored.outcome is not None
    shutil.rmtree(target_of(roots))
    assert "no longer exists" in str(restored_from(pending, host).validate())


def test_a_pending_step_under_an_unmapped_destination_says_the_root_is_not_mapped(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """With the destination root unmapped the landing place cannot be named, so a record gone from where it was is
    not called gone: the move says which root to map.

    **Test steps:**

    * move a folder record as a rename, keeping the state handed over with the rename pending
    * restore a job from it on a machine mapping only the source root, and check what it says
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host, mode=MoveMode.RENAME)
    states: list[dict[str, Any]] = []
    control.capture.side_effect = lambda: states.append(job.capture_state()) or True
    job.run(control)
    (pending,) = [state for state in states if state["pending"]]
    host.root_folder.side_effect = {SOURCE_ROOT: roots[SOURCE_ROOT]}.get

    assert "not mapped" in str(restored_from(pending, host).validate())


def test_a_partial_copy_is_not_discarded_while_a_step_is_unsettled(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture, caplog: LogCaptureFixture
) -> None:
    """Clearing a restored move's row asks for its partial copy to be removed. With the detach pending and the
    source's share off, nobody can say the original is whole, so the copy -- by then maybe the only record -- stays.

    **Test steps:**

    * move a folder record, crashing at the hand-over that follows the detach, and restore a job from the last state
    * make the source's share not answer, and discard the job's partial copy
    * check the copy is whole with its record, and the log says why it was left
    """
    synchronous_threads(mocker)
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    states = crashing_run(job, control, before=lambda: job.phase is MovePhase.CLEANUP)
    restored = restored_from(states[-1], host)
    offline(mocker, roots[SOURCE_ROOT])

    with caplog.at_level(logging.WARNING):
        restored.discard_partial()

    assert (target_of(roots) / "info.rehu").is_file()
    assert (target_of(roots) / "content.zip").read_bytes() == CONTENT
    assert "unsettled" in caplog.text


def test_a_file_record_s_rename_left_half_made_fails_and_says_what_is_left(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """A file record is renamed a file at a time, its ``.rehu`` first, so a crash part-way leaves a record at its
    new place with files still at the old one. The restored move says so and fails rather than calling it moved;
    once the files are put with the record, it checks the record there whatever its setting, and is done.

    **Test steps:**

    * make the destination folder, move a file record into it as a rename, keeping the state handed over with the
      rename pending, then put its content file back where it was, as a crash after the first file would leave it
    * restore a job from that state, and check running it fails naming the file, the rename still pending
    * move the file to the record's new place, run the job again, and check it is done at the new place
    """
    record = make_file_record(roots[SOURCE_ROOT])
    destination = roots[DESTINATION_ROOT].joinpath(*INTO.parts)
    destination.mkdir(parents=True)
    job = mover(record, host, mode=MoveMode.RENAME)
    states: list[dict[str, Any]] = []
    control.capture.side_effect = lambda: states.append(job.capture_state()) or True
    job.run(control)
    (pending,) = [state for state in states if state["pending"]]
    (destination / f"{NEW_NAME}.zip").rename(record.with_suffix(".zip"))

    restored = restored_from(pending, host)
    with raises(JobFailed, match=r"being renamed when the app stopped: foo\.zip of it is still in"):
        restored.run(control)
    assert restored.pending is not None

    record.with_suffix(".zip").rename(destination / f"{NEW_NAME}.zip")
    restored.run(control)

    assert (restored.phase, restored.pending) == (MovePhase.DONE, None)
    assert restored.source == destination / f"{NEW_NAME}.rehu"


def test_a_file_record_with_no_checksums_renamed_before_a_crash_is_done_unchecked(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """The check a crash-interrupted rename of a file record gets is of its checksum record; one that has none has
    nothing to check, and is done -- also when the folder it left is gone.

    **Test steps:**

    * make the destination folder, move a file record with no checksums into it as a rename, removing the folders it
      leaves empty, keeping the state handed over with the rename pending
    * restore a job from that state and run it
    * check it is done at the new place
    """
    folder = roots[SOURCE_ROOT] / "Old"
    folder.mkdir(parents=True)
    (folder / "foo.zip").write_bytes(CONTENT)
    (folder / "foo.rehu").write_text("{}")
    destination = roots[DESTINATION_ROOT].joinpath(*INTO.parts)
    destination.mkdir(parents=True)
    job = mover(folder / "foo.rehu", host, mode=MoveMode.RENAME, remove_empty_folders=True)
    states: list[dict[str, Any]] = []
    control.capture.side_effect = lambda: states.append(job.capture_state()) or True
    job.run(control)
    (pending,) = [state for state in states if state["pending"]]
    assert not folder.exists()

    restored = restored_from(pending, host)
    restored.run(control)

    assert restored.phase is MovePhase.DONE
    assert restored.source == destination / f"{NEW_NAME}.rehu"


def test_a_file_record_named_and_never_written_is_not_counted_as_taken_back(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture, caplog: LogCaptureFixture
) -> None:
    """A file record's file is named before its first byte; a crash between the two leaves a journal naming a file
    that is not there, and taking that copy back says it removed none.

    **Test steps:**

    * make the destination folder, and move a file record into it, crashing right after the hand-over that names its
      first file
    * restore a job from the last state and give it up
    * check the line says no file and no folder was taken back
    """
    synchronous_threads(mocker)
    record = make_file_record(roots[SOURCE_ROOT])
    roots[DESTINATION_ROOT].joinpath(*INTO.parts).mkdir(parents=True)
    job = mover(record, host, check_source=False)
    states = crashing_run(job, control, after=lambda: bool(job.journal.written))

    with caplog.at_level(logging.INFO):
        restored_from(states[-1], host).abandon()

    assert "took back the copy: 0 files and 0 folders" in caplog.text


# endregion

# region a queue that could not be saved


def test_a_copy_makes_nothing_while_the_queue_cannot_be_saved(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """A copy whose folders could not be written down first does not make them: it waits, holding nothing, and goes
    on once the queue can be saved.

    **Test steps:**

    * answer every hand-over with *not written*, and move a folder record
    * check the move waits, the destination root was not made, and the journal names nothing
    * answer *written*, run it again, and check the record moved
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host, check_source=False)
    control.capture.return_value = False

    with raises(JobWaiting, match="could not be saved"):
        job.run(control)

    assert holds_nothing(roots[DESTINATION_ROOT])
    assert job.journal == CopyJournal()
    control.capture.return_value = True
    job.run(control)
    assert (target_of(roots) / "content.zip").read_bytes() == CONTENT


def test_a_file_record_s_file_is_not_written_while_the_queue_cannot_be_saved(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """A file record's file that could not be written down first is not written, and leaves the journal.

    **Test steps:**

    * make the destination folder, answer every hand-over with *not written*, and move a file record into it
    * check the move waits, the destination folder is empty, and the journal names nothing
    """
    record = make_file_record(roots[SOURCE_ROOT])
    destination = roots[DESTINATION_ROOT].joinpath(*INTO.parts)
    destination.mkdir(parents=True)
    job = mover(record, host, check_source=False)
    control.capture.return_value = False

    with raises(JobWaiting, match="could not be saved"):
        job.run(control)

    assert not list(destination.iterdir())
    assert job.journal == CopyJournal()


@mark.parametrize("mode", [MoveMode.COPY, MoveMode.RENAME])
def test_the_original_is_not_touched_while_the_queue_cannot_be_saved(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mode: MoveMode
) -> None:
    """The step that cannot be taken back is not taken unsaid: a copy does not detach its original, and a rename does
    not rename, while the queue cannot be saved -- and the step is no longer pending once the move waits.

    **Test steps:**

    * answer *not written* to the hand-over that says a step is pending, and move a folder record
    * check the move waits, the original's record is where it was, and nothing is pending
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host, mode=mode)
    control.capture.side_effect = lambda: job.pending is None

    with raises(JobWaiting, match="could not be saved"):
        job.run(control)

    assert record.is_file()
    assert job.pending is None


# endregion

# region through the queue and its file


@mark.parametrize("make", [make_record, make_file_record], ids=["folder record", "file record"])
def test_a_copy_restored_from_the_file_a_crash_left_finishes(tmp_path: Path, make: Callable[[Path], Path]) -> None:
    """The whole of #736, through the real queue: a copy is interrupted without a pause, the queue is restored from
    the file as it was last written, and the move finishes.

    **Test steps:**

    * run a move in a queue kept in a file, copying the disk aside when the copy has written its first bytes: the
      image a crash at that moment would leave
    * check the image's file holds the move running, in its move phase, its journal or its reservation naming what it
      had claimed
    * restore a new queue from the image's file, over the image's roots, and let it run
    * check the move is done, the record is at the destination, and the original is gone
    """
    world, image = tmp_path / "before", tmp_path / "after"
    world.mkdir()
    roots, host = host_of(world)
    record = make(roots[SOURCE_ROOT])
    roots[DESTINATION_ROOT].joinpath(*INTO.parts).mkdir(parents=True)
    queue = TaskQueue()

    run_kept(queue, world, image, lambda: queue.enqueue(mover(record, host, check_source=False)))

    (saved,) = json.loads((image / "queue.json").read_text())
    assert (saved["job_state"], saved["state"]["phase"]) == (JobState.RUNNING.value, MovePhase.MOVE.value)
    assert saved["state"]["reservation"] is not None or saved["state"]["journal"]["written"]
    crashed_roots, crashed_host = host_of(image)
    registry = TaskJobRegistry()
    registry.register(RECORD_MOVE_KIND, lambda: MoveRecordJob(coordinator=RenameCoordinator(), host=crashed_host))
    restarted = TaskQueue()

    run_kept(
        restarted,
        image,
        tmp_path / "unused",
        lambda: restarted.restore([saved], registry, unfinished_state=JobState.QUEUED),
    )

    assert [status.state for status in restarted.jobs()] == [JobState.DONE]
    content = f"{NEW_NAME}.zip" if make is make_file_record else "content.zip"
    assert [path.name for path in crashed_roots[DESTINATION_ROOT].rglob("*.zip")] == [content]
    assert len(list(crashed_roots[DESTINATION_ROOT].rglob("*.rehu"))) == 1
    assert not list(crashed_roots[SOURCE_ROOT].rglob("*.rehu"))


# endregion
