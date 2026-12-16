"""Tests for a staged move sent to another place with its copy kept (#743): in every state before its original stops
being a record, under the same name or another, in the same root or another.

What a place that cannot be had, a cancel, a split or a crash does to one is
`test_move_record_job_redirect_stopped`'s, which imports this module's helpers; the fixtures of
:mod:`test_move_record_job` and its siblings are imported by name. **A file's inode says whether it was copied again**:
the copy is renamed into the new place, so the file landing there is the one staged.
"""

import threading
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Final
from unittest.mock import MagicMock
from uuid import UUID

from pytest import fixture, mark, raises
from pytest_mock import MockerFixture
from rehuco_core import (
    BUCKETS_MARKER,
    REHUMOVE_SUFFIX,
    JobPaused,
    JobWaiting,
    MovePhase,
    MoveRecordJob,
    NewPlace,
    Redirected,
    RedirectRequest,
    VerifiedCopy,
    VerifiedCopyError,
)
from rehuco_core.move_promote import PromoteRefusedError

from rehuco_core_tests.test_move_record_job import (  # noqa: F401  # pylint: disable=unused-import
    CONTENT,
    DESTINATION_ROOT,
    INTO,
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
from rehuco_core_tests.test_move_record_job_crash import make_file_record, restored_from
from rehuco_core_tests.test_move_record_job_promote_crash import finished
from rehuco_core_tests.test_move_record_job_staged import rehumoves

OTHER_ROOT: Final = UUID("00000000-0000-0000-0000-000000000003")
"""Another root on the destination's volume."""

WAIT: Final = 10.0
"""How long an effect is waited for, in seconds: a guard against a hang."""

LABEL: Final = "Move to Jones"


@fixture(name="other_root")
def fixture_other_root(roots: dict[UUID, Path], tmp_path: Path) -> Path:
    """A third root, on the destination's volume.

    :param roots: the roots' folders, this one added.
    :param tmp_path: pytest's folder.
    :returns: its folder.
    """
    roots[OTHER_ROOT] = tmp_path / "c"
    roots[OTHER_ROOT].mkdir()
    return roots[OTHER_ROOT]


def place(
    into: str = "Jones", name: str = NEW_NAME, root: UUID = DESTINATION_ROOT, bucketed: tuple[int, ...] = ()
) -> NewPlace:
    """Where a move is sent.

    :param into: the folder, under the root.
    :param name: the record's name there.
    :param root: the root.
    :param bucketed: the bucketed levels.
    :returns: the place.
    """
    return NewPlace(root, PurePosixPath(into), name, bucketed, LABEL)


def saved() -> bool:
    """A queue that could be written down.

    :returns: ``True``.
    """
    return True


def meanwhile(job: MoveRecordJob, control: MagicMock, phase: MovePhase, action: Callable[[], object]) -> None:
    """Do something once, on the run's thread, in a phase the move has a copy in.

    :param job: the move.
    :param control: the engine's face to it.
    :param phase: the phase.
    :param action: what to do.
    """
    done: list[bool] = []

    def once(*_: object) -> bool:
        """Do it the first time the move is there."""
        if not done and job.phase is phase and job.redirectable:
            done.append(True)
            action()
        return True

    control.capture.side_effect = once
    control.report.side_effect = once


def left_alone(control: MagicMock) -> None:
    """Have the engine's face do nothing more.

    :param control: the engine's face.
    """
    control.capture.side_effect = control.report.side_effect = None


def paused_in(job: MoveRecordJob, control: MagicMock, phase: MovePhase) -> None:
    """Run a move until it is paused in a phase, and let it be run again.

    :param job: the move.
    :param control: the engine's face to it.
    :param phase: the phase.
    """
    meanwhile(job, control, phase, job.pause)
    with raises(JobPaused):
        job.run(control)
    left_alone(control)
    job.resume()
    assert job.phase is phase


def failed_at_promote(job: MoveRecordJob, control: MagicMock, landing: Path) -> None:
    """Run a move until its promote fails: another program put a record where it was going.

    :param job: the move.
    :param control: the engine's face to it.
    :param landing: the folder it reserved.
    """

    def taken() -> None:
        """Put a record of someone else's there."""
        (landing / REHUMOVE_SUFFIX).unlink()
        (landing / "info.rehu").write_text("theirs")

    meanwhile(job, control, MovePhase.FINISH, taken)
    with raises(PromoteRefusedError):
        job.run(control)
    left_alone(control)
    assert job.phase is MovePhase.FINISH


def asked_from_a_thread(job: MoveRecordJob, where: NewPlace, answers: list[RedirectRequest]) -> None:
    """Ask a running move to go elsewhere from another thread, and come back once it was asked.

    :param job: the move.
    :param where: the place.
    :param answers: takes the answer.
    """
    threading.Thread(target=lambda: answers.append(job.redirect(where, saved)), daemon=True).start()
    redirects = job._MoveRecordJob__redirects  # type: ignore[attr-defined]  # pylint: disable=protected-access
    poll = threading.Event()
    for _ in range(int(WAIT / 0.01)):
        if redirects._MoveRedirects__request is not None:  # pylint: disable=protected-access
            return
        poll.wait(0.01)
    raise AssertionError("the move was never asked")


def answered(answers: list[RedirectRequest]) -> RedirectRequest:
    """The answer a move gave a thread that asked it, once that thread has it.

    :param answers: what the thread adds it to.
    :returns: the one answer.
    """
    poll = threading.Event()
    for _ in range(int(WAIT / 0.01)):
        if answers:
            break
        poll.wait(0.01)
    (answer,) = answers
    return answer


# region in each state


@mark.parametrize("phase", [MovePhase.MOVE, MovePhase.TARGET, MovePhase.FINISH])
@mark.parametrize("name", [NEW_NAME, "Renamed"], ids=["same name", "another name"])
def test_a_paused_move_goes_to_the_new_place_with_its_copy(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, phase: MovePhase, name: str
) -> None:
    """A move paused in any phase of its copy goes elsewhere at once, and stays where it was in its run: the old place
    is given back with the folders made for it, and what was staged is renamed into the new one.

    **Test steps:**

    * pause a move in a phase, and send it to another place
    * check the new place is reserved, nothing of the old one is left, and the phase and the staged folder are the same
    * run it, and check the record is at the new place alone, the files it had staged being the ones there
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    paused_in(job, control, phase)
    staged = staged_of(roots)
    content = staged / "content.zip"
    inode = content.stat().st_ino if content.exists() and phase is not MovePhase.MOVE else None

    request = job.redirect(place(name=name), saved)

    assert (request.answer, request.reason, request.idle) == (Redirected.CHANGED, "", True)
    assert (job.phase, job.label, job.owed) == (phase, LABEL, ())
    assert staged_of(roots) == staged
    landing = roots[DESTINATION_ROOT] / "Jones" / name
    assert (landing / REHUMOVE_SUFFIX).is_file()
    assert not (roots[DESTINATION_ROOT] / INTO.parts[0]).exists()

    job.run(control)

    finished(roots, record, job)
    assert job.source == landing / "info.rehu"
    assert (landing / "content.zip").read_bytes() == CONTENT
    assert inode is None or (landing / "content.zip").stat().st_ino == inode


@mark.parametrize("phase", [MovePhase.MOVE, MovePhase.TARGET, MovePhase.FINISH])
def test_a_running_move_goes_to_the_new_place_without_stopping(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, phase: MovePhase
) -> None:
    """A running move does it itself, between two checkpoints, and goes on.

    **Test steps:**

    * ask a move for another place from another thread, in each phase of its copy
    * check the run ended with the record at the new place alone, and the asker was told it was done while running
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    answers: list[RedirectRequest] = []
    meanwhile(job, control, phase, lambda: asked_from_a_thread(job, place(), answers))

    job.run(control)

    finished(roots, record, job)
    assert (answered(answers).answer, answered(answers).idle) == (Redirected.CHANGED, False)
    assert job.source == roots[DESTINATION_ROOT] / "Jones" / NEW_NAME / "info.rehu"
    assert not (roots[DESTINATION_ROOT] / INTO.parts[0]).exists()


def test_a_retried_move_checking_its_original_again_goes_to_the_new_place(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """A retried move starts from the check of its original, with the copy it kept: it goes elsewhere with it.

    **Test steps:**

    * pause a move while its copy is checked, and start it over as a retry does
    * send it elsewhere while it checks its original, and check the record landed there
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    paused_in(job, control, MovePhase.TARGET)
    job.reset()
    answers: list[RedirectRequest] = []
    meanwhile(job, control, MovePhase.SOURCE, lambda: asked_from_a_thread(job, place(), answers))

    job.run(control)

    finished(roots, record, job)
    assert answered(answers).answer is Redirected.CHANGED
    assert job.source == roots[DESTINATION_ROOT] / "Jones" / NEW_NAME / "info.rehu"


def test_a_waiting_move_goes_to_the_new_place(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A move waiting for a save of its record is not running, so whoever asks does it.

    **Test steps:**

    * have a move wait at its last step, and send it elsewhere
    * run it again, the save landed, and check the record is at the new place, its copy checked once
    """
    checks = mocker.spy(VerifiedCopy, "verify_target")
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    host.save_pending.return_value = True
    with raises(JobWaiting):
        job.run(control)

    assert job.redirect(place(), saved).answer is Redirected.CHANGED

    host.save_pending.return_value = False
    job.run(control)
    finished(roots, record, job)
    assert job.source == roots[DESTINATION_ROOT] / "Jones" / NEW_NAME / "info.rehu"
    checks.assert_called_once()


def test_a_move_refused_its_place_goes_on_from_the_promote(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A move that failed at its last step, its place taken, goes straight to the promote at the new one: its copy was
    checked, and nothing changed since. What took the old place is not touched.

    **Test steps:**

    * have a record put where a move is going, so its promote fails, and send the move elsewhere
    * retry it, and check it ran from its last step, checking nothing again
    * check the record landed at the new place, and the one at the old place is as it was
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    failed_at_promote(job, control, target_of(roots))
    checks = mocker.spy(VerifiedCopy, "verify_target")

    assert job.redirect(place(), saved).answer is Redirected.CHANGED
    job.reset()

    assert job.phase is MovePhase.FINISH
    job.run(control)
    finished(roots, record, job)
    checks.assert_not_called()
    assert job.source == roots[DESTINATION_ROOT] / "Jones" / NEW_NAME / "info.rehu"
    assert [path.name for path in target_of(roots).iterdir()] == ["info.rehu"]
    assert (target_of(roots) / "info.rehu").read_text() == "theirs"


@mark.parametrize("changed", ["the copy", "the original", "the original's checksums"])
def test_a_copy_that_may_not_match_any_more_is_checked_again(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, changed: str
) -> None:
    """A copy, or an original, edited while the move sat failed is not taken for checked: a retry starts over. Neither
    is one whose original was verified again, its newer checksums still to be copied.

    **Test steps:**

    * have a move fail at its promote, then change the staged content file, the original's, or its checksum record
    * send it elsewhere and retry it, and check it starts from the original's check
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    failed_at_promote(job, control, target_of(roots))
    folder = staged_of(roots) if changed == "the copy" else record.parent
    path = folder / ("info.checksum" if changed == "the original's checksums" else "content.zip")
    path.write_bytes(path.read_bytes() + b"\n")

    assert job.redirect(place(), saved).answer is Redirected.CHANGED
    job.reset()

    assert job.phase is MovePhase.SOURCE


def test_an_original_edited_before_the_last_step_ran_again_is_checked(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """The last step compares only what no checksum covers, so it never vouches for the content: an edit made while the
    move waited for its last step, which then failed, has the copy checked again.

    **Test steps:**

    * pause a move after its copy was checked, and change the original's content file
    * run it into a promote that fails, send it elsewhere and retry it
    * check it starts from the original's check, which refuses it, the edited original whole
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    paused_in(job, control, MovePhase.FINISH)
    (record.parent / "content.zip").write_bytes(b"edited while the move was paused")
    (target_of(roots) / "theirs.txt").touch()
    with raises(PromoteRefusedError):
        job.run(control)

    assert job.redirect(place(), saved).answer is Redirected.CHANGED
    job.reset()

    assert job.phase is MovePhase.SOURCE
    with raises(VerifiedCopyError, match="did not verify"):
        job.run(control)
    assert (record.parent / "content.zip").read_bytes() == b"edited while the move was paused"


@mark.parametrize("edited", ["while its copy is written", "before its copy is checked"])
def test_an_original_edited_since_it_was_copied_is_checked_again(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, edited: str
) -> None:
    """The check compares the copy with its record alone, so it passes over an original edited meanwhile, to the same
    size too: that one is never taken for checked.

    **Test steps:**

    * edit the original's content file as the last of its bytes are copied, or as its copy is about to be checked
    * have the move fail at its promote, send it elsewhere and retry it
    * check it starts from the original's check, which refuses it, the edited original whole
    """
    record = make_record(roots[SOURCE_ROOT])
    content = record.parent / "content.zip"
    changed = bytes(reversed(CONTENT))
    job = mover(record, host)
    phase = MovePhase.MOVE if edited == "while its copy is written" else MovePhase.TARGET

    def edit(*_: object) -> bool:
        """Edit the original once its copy has its bytes, then have its place taken."""
        staged = job.partial
        if job.phase is phase and staged is not None and (staged / "content.zip").exists():
            content.write_bytes(changed)
        if job.phase is MovePhase.FINISH:
            (target_of(roots) / "theirs.txt").touch()
        return True

    control.report.side_effect = control.capture.side_effect = edit
    with raises(PromoteRefusedError):
        job.run(control)
    left_alone(control)
    assert content.read_bytes() == changed

    assert job.redirect(place(), saved).answer is Redirected.CHANGED
    job.reset()

    assert job.phase is MovePhase.SOURCE
    with raises(VerifiedCopyError, match="did not verify"):
        job.run(control)
    assert content.read_bytes() == changed


def test_a_screenshot_added_meanwhile_is_no_reason_to_check_the_copy_again(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """A file no checksum covers is compared and copied by the last step itself, before and after a change of place.

    **Test steps:**

    * have a move copy a screenshot changed since as its last step runs, and fail its promote
    * change the screenshot once more, send the move elsewhere and retry it
    * check it goes on from its last step, the last screenshot landing
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    paused_in(job, control, MovePhase.FINISH)
    (record.parent / "info00.jpg").write_bytes(b"another shot")
    (target_of(roots) / "theirs.txt").touch()
    with raises(PromoteRefusedError):
        job.run(control)
    (record.parent / "info00.jpg").write_bytes(b"the last shot")

    assert job.redirect(place(), saved).answer is Redirected.CHANGED
    job.reset()

    assert job.phase is MovePhase.FINISH
    job.run(control)
    finished(roots, record, job)
    assert (roots[DESTINATION_ROOT] / "Jones" / NEW_NAME / "info00.jpg").read_bytes() == b"the last shot"


def test_what_someone_put_in_the_reserved_folder_stays(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """A record copied by hand into the folder a move reserved, beside its ``.rehumove``, is what makes the promote
    fail: sending the move elsewhere takes the ``.rehumove`` alone.

    **Test steps:**

    * put a record with a subfolder in a paused move's reserved folder, and run the move into its failed promote
    * send it elsewhere, and check every file put there is as it was, the ``.rehumove`` gone
    * retry it, and check it landed at the new place
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    paused_in(job, control, MovePhase.FINISH)
    (target_of(roots) / "sub").mkdir()
    theirs = {target_of(roots) / "info.rehu": b"theirs", target_of(roots) / "sub" / "precious.zip": b"precious"}
    for path, content in theirs.items():
        path.write_bytes(content)
    with raises(PromoteRefusedError):
        job.run(control)
    assert (target_of(roots) / REHUMOVE_SUFFIX).is_file()

    assert job.redirect(place(), saved).answer is Redirected.CHANGED

    assert {path: path.read_bytes() for path in target_of(roots).rglob("*") if path.is_file()} == theirs
    job.reset()
    job.run(control)
    finished(roots, record, job)
    assert job.source == roots[DESTINATION_ROOT] / "Jones" / NEW_NAME / "info.rehu"


def test_a_move_queued_again_goes_to_the_new_place(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """A retried move still waiting for its turn goes elsewhere with the copy it kept.

    **Test steps:**

    * pause a move as its copy is checked, start it over as a retry does, and send it elsewhere before it runs
    * check it starts from the original's check all the same, and lands at the new place
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    paused_in(job, control, MovePhase.TARGET)
    job.reset()

    assert job.redirect(place(), saved).answer is Redirected.CHANGED

    assert job.phase is MovePhase.SOURCE
    job.run(control)
    finished(roots, record, job)
    assert job.source == roots[DESTINATION_ROOT] / "Jones" / NEW_NAME / "info.rehu"


def test_a_move_that_failed_goes_to_its_own_place_again_with_its_copy(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """The place a failed move was going to, chosen again, keeps the copy: reserved again when it was lost, and left as
    it is when the move still holds it.

    **Test steps:**

    * have a move fail at its promote, clear what took its place, and choose the same place twice
    * check it was reserved once, and the move finishes there
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    failed_at_promote(job, control, target_of(roots))
    (target_of(roots) / "info.rehu").unlink()
    target_of(roots).rmdir()
    same = place(INTO.as_posix())

    assert job.redirect(same, saved).answer is Redirected.CHANGED
    reservation = job.reservation
    assert reservation is not None
    job.label = "Move - Intro"  # as after a restart
    assert job.redirect(same, saved).answer is Redirected.CHANGED

    assert (job.reservation, job.label) == (reservation, LABEL)
    job.reset()
    job.run(control)
    finished(roots, record, job)
    assert job.source == target_of(roots) / "info.rehu"


# endregion

# region where to


def test_a_copy_stays_staged_in_its_root_as_it_goes_to_another(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, other_root: Path
) -> None:
    """Another root on the copy's volume: the copy stays in the temporary folder it is in, saved as such, and is renamed
    across; sent back, the move is as it was.

    **Test steps:**

    * pause a move, send it to another root, and check the copy is where it was and the state says which root
    * send it back to the first root, and to the other again, then run a move restored from the state
    * check the record landed in the other root, with nothing left in the first
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    paused_in(job, control, MovePhase.TARGET)
    staged = staged_of(roots)

    assert job.redirect(place(root=OTHER_ROOT), saved).answer is Redirected.CHANGED
    assert job.staged is not None and job.staged.root == DESTINATION_ROOT
    assert job.partial == staged
    assert job.redirect(place(), saved).answer is Redirected.CHANGED
    assert job.staged.root is None
    assert not any(other_root.iterdir())
    assert job.redirect(place(root=OTHER_ROOT), saved).answer is Redirected.CHANGED

    restored = restored_from(job.capture_state(), host)
    restored.run(control)

    finished(roots, record, restored)
    assert restored.source == other_root / "Jones" / NEW_NAME / "info.rehu"
    assert [path.name for path in other_root.iterdir()] == ["Jones"]
    assert holds_nothing(roots[DESTINATION_ROOT])


def test_each_root_s_file_is_followed_while_the_copy_is_staged_in_another(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, other_root: Path
) -> None:
    """The file naming the temporary folder is the root's the copy is staged in, and it is kept up with, as the new
    root's own is, which the move goes back to needing once sent back.

    **Test steps:**

    * pause a move, the catalog listing a file for each root, and send it to the other root
    * check each root's file is kept, the one the catalog now lists elsewhere among them
    * send it back, and check only the first root's file is
    """
    files = {DESTINATION_ROOT: roots[DESTINATION_ROOT] / ".rehuroot", OTHER_ROOT: other_root / ".rehuroot"}
    job = mover(make_record(roots[SOURCE_ROOT]), host)
    paused_in(job, control, MovePhase.TARGET)
    job.root_file = files[DESTINATION_ROOT]
    host.root_file.side_effect = files.get

    assert job.redirect(place(root=OTHER_ROOT), saved).answer is Redirected.CHANGED
    assert job.staged is not None
    assert (job.root_file, job.staged.root_file) == (files[OTHER_ROOT], files[DESTINATION_ROOT])
    moved = files[DESTINATION_ROOT] = roots[DESTINATION_ROOT] / "moved.rehuroot"
    job.capture_state()
    assert job.staged == replace(job.staged, root_file=moved)

    assert job.redirect(place(), saved).answer is Redirected.CHANGED
    assert (job.root_file, job.staged.root_file) == (moved, None)


def test_a_file_record_lands_under_the_name_of_the_new_place(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """A file record's files carry its name, and were staged under the first place's: each is renamed as it is promoted,
    its checksums naming them as they land.

    **Test steps:**

    * pause a file record's move while its copy is checked, and send it to another place under another name
    * run it, and check its files are there under that name, and its checksum record names them so
    """
    record = make_file_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    paused_in(job, control, MovePhase.TARGET)

    assert job.redirect(place(name="Renamed"), saved).answer is Redirected.CHANGED
    job.run(control)

    finished(roots, record, job)
    landing = roots[DESTINATION_ROOT] / "Jones"
    assert sorted(path.name for path in landing.iterdir()) == ["Renamed.checksum", "Renamed.rehu", "Renamed.zip"]
    checksums = (landing / "Renamed.checksum").read_text()
    assert "Renamed.zip" in checksums and NEW_NAME not in checksums


def test_a_new_place_inside_the_folder_reserved_before_keeps_that_folder(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A place inside the one the move held: that folder is on the way to the new one, so only its ``.rehumove`` goes;
    a cancel then removes the folder too.

    **Test steps:**

    * pause a move, send it inside its own place, and check that folder has no ``.rehumove`` and the new one has
    * take the copy back, and check the destination holds nothing
    """
    synchronous_threads(mocker)
    job = mover(make_record(roots[SOURCE_ROOT]), host)
    paused_in(job, control, MovePhase.TARGET)

    assert job.redirect(place((INTO / NEW_NAME).as_posix(), "Part"), saved).answer is Redirected.CHANGED

    assert not (target_of(roots) / REHUMOVE_SUFFIX).exists()
    assert (target_of(roots) / "Part" / REHUMOVE_SUFFIX).is_file()
    job.abandon()
    assert rehumoves(roots[DESTINATION_ROOT]) == []
    assert holds_nothing(roots[DESTINATION_ROOT])


def test_a_new_place_in_buckets_is_settled_after_the_copy_lands(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A bucketed place is read off the disk as it is reserved, and its level split only once the record is there.

    **Test steps:**

    * pause a move, send it to a bucketed place whose layout is split, and check the bucket it is reserved in
    * run it, and check it landed there, and that level was settled
    """
    splitter = mocker.patch("rehuco_core.move_record_buckets.BucketSplitter")
    layout = roots[DESTINATION_ROOT] / "fab"
    (layout / "i").mkdir(parents=True)
    (layout / BUCKETS_MARKER).touch()
    job = mover(make_record(roots[SOURCE_ROOT]), host)
    paused_in(job, control, MovePhase.TARGET)

    assert job.redirect(place("fab", "Intro", bucketed=(1,)), saved).answer is Redirected.CHANGED
    assert (layout / "i" / "Intro" / REHUMOVE_SUFFIX).is_file()
    splitter.return_value.settle.assert_not_called()
    job.run(control)

    assert job.source == layout / "i" / "Intro" / "info.rehu"
    splitter.return_value.settle.assert_called_once_with(layout, ("i",))


# endregion
