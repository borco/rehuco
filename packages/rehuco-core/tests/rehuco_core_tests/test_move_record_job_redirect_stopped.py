"""Tests for a staged move sent to another place (#743) when something is in the way: the place cannot be had, the move
has no copy to send, it is canceled after, a split holds the buckets, or the process goes away at any step.

Split from :mod:`test_move_record_job_redirect`, whose helpers are imported by name.
"""

import logging
import threading
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock
from uuid import UUID

from borco_core import Presence
from pytest import LogCaptureFixture, mark, param, raises
from pytest_mock import MockerFixture
from rehuco_core import (
    BUCKETS_GUARD,
    DEFAULT_TEMPORARY_FOLDER,
    REHUMOVE_SUFFIX,
    JobFailed,
    MovePhase,
    MoveReservation,
    Redirected,
    RedirectRequest,
    VerifiedCopy,
    move_redirect,
)
from rehuco_core.move_owed import OwedPlace, restored_owed
from rehuco_core.move_promote import finish_entries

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
from rehuco_core_tests.test_move_record_job_crash import Crash, make_file_record, restored_from
from rehuco_core_tests.test_move_record_job_offline import offline
from rehuco_core_tests.test_move_record_job_promote_crash import crash_mid_set, crashed_promote, finished
from rehuco_core_tests.test_move_record_job_redirect import (  # noqa: F401  # pylint: disable=unused-import
    OTHER_ROOT,
    WAIT,
    answered,
    asked_from_a_thread,
    fixture_other_root,
    meanwhile,
    paused_in,
    place,
    saved,
)

# region refused, or too late


@mark.parametrize(
    ("why", "reason"),
    [
        param("taken", "already", id="taken"),
        param("unsaved", "could not be saved", id="queue not saved"),
        param("unmapped", "not mapped", id="root not mapped"),
        param("offline", "does not answer", id="root not answering"),
    ],
)
def test_a_place_that_cannot_be_reserved_changes_nothing(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture, why: str, reason: str
) -> None:
    """Refused, the move goes where it went, its place and its copy as they were, and the reason is a sentence.

    **Test steps:**

    * pause a move, and send it to a place that is taken, whose root is not mapped or does not answer, or with the queue
      not saved
    * check the reason, that its state is what it was, and that it finishes at its first place
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    paused_in(job, control, MovePhase.TARGET)
    if why == "taken":
        (roots[DESTINATION_ROOT] / "Jones" / NEW_NAME).mkdir(parents=True)
        (roots[DESTINATION_ROOT] / "Jones" / NEW_NAME / "a.txt").touch()
    if why == "offline":
        mocker.patch("rehuco_core.move_redirect.presence_of", return_value=Presence.OFFLINE)
    before, files = job.capture_state(), sorted(roots[DESTINATION_ROOT].rglob("*"))

    request = job.redirect(place(root=OTHER_ROOT) if why == "unmapped" else place(), lambda: why != "unsaved")

    assert request.answer is Redirected.REFUSED and reason in request.reason
    assert job.capture_state() == before
    assert sorted(roots[DESTINATION_ROOT].rglob("*")) == files
    mocker.stopall()
    job.run(control)
    finished(roots, record, job)
    assert job.source == target_of(roots) / "info.rehu"


def test_a_surprise_while_going_elsewhere_is_a_refusal_the_run_never_sees(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture, caplog: LogCaptureFixture
) -> None:
    """An error nothing foresaw is said and logged, and the move's own run goes on to its first place.

    **Test steps:**

    * have the reservation raise something unforeseen while a running move is asked to go elsewhere
    * check the answer is a refusal, the log has it, and the move landed where it was going
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    answers: list[RedirectRequest] = []
    meanwhile(job, control, MovePhase.TARGET, lambda: asked_from_a_thread(job, place(), answers))
    mocker.patch("rehuco_core.move_redirect.reserve_place", side_effect=RuntimeError("surprise"))

    with caplog.at_level(logging.ERROR):
        job.run(control)

    finished(roots, record, job)
    assert (answered(answers).answer, answered(answers).reason) == (Redirected.REFUSED, "surprise")
    assert job.source == target_of(roots) / "info.rehu"
    assert "could not be changed" in caplog.text


@mark.parametrize("state", ["nothing copied", "canceled", "landed"])
def test_a_move_with_no_copy_to_send_is_too_late(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture, state: str
) -> None:
    """Nothing is changed for a move with no copy to send: none made, given up on though its copy was kept, or landed.

    **Test steps:**

    * ask each such move to go elsewhere
    * check it says too late, and no place was made
    """
    synchronous_threads(mocker)
    job = mover(make_record(roots[SOURCE_ROOT]), host)
    if state == "canceled":
        paused_in(job, control, MovePhase.TARGET)
        job.keep_partial(True)
        job.abandon()
        assert job.partial is not None
    elif state == "landed":
        job.run(control)

    assert job.redirect(place(), saved).answer is Redirected.TOO_LATE

    assert not (roots[DESTINATION_ROOT] / "Jones").exists()


def test_a_cancel_after_going_elsewhere_leaves_nothing(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture, other_root: Path
) -> None:
    """A move sent to another root and then canceled takes back its copy, staged in the first, and its place.

    **Test steps:**

    * pause a move, send it to another root, and abandon it
    * check both roots hold nothing, and the original is whole
    """
    synchronous_threads(mocker)
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    paused_in(job, control, MovePhase.TARGET)
    assert job.redirect(place(root=OTHER_ROOT), saved).answer is Redirected.CHANGED

    job.abandon()

    assert holds_nothing(roots[DESTINATION_ROOT])
    assert not any(other_root.iterdir())
    assert (record.parent / "content.zip").read_bytes() == CONTENT


def test_a_copy_whose_staging_root_is_not_mapped_is_left(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture, other_root: Path
) -> None:
    """A move sent to another root, where the root its copy is in is not mapped: its run says the root is missing, and
    a cancel leaves both the copy and the place, as for any root that is not mapped.

    **Test steps:**

    * pause a move, send it to another root, and unmap the first one
    * check its run fails, and an abandon leaves the copy whole
    """
    synchronous_threads(mocker)
    job = mover(make_record(roots[SOURCE_ROOT]), host)
    paused_in(job, control, MovePhase.TARGET)
    assert job.redirect(place(root=OTHER_ROOT), saved).answer is Redirected.CHANGED
    staged = staged_of(roots)
    del roots[DESTINATION_ROOT]

    with raises(JobFailed, match="not mapped"):
        job.run(control)
    job.abandon()

    assert (staged / "content.zip").is_file()
    assert (other_root / "Jones" / NEW_NAME).is_dir()


# endregion

# region between a split and a crash


def test_a_split_holding_the_buckets_never_stops_the_run(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """A checkpoint between two chunks is inside the rename barrier, which a split waits for holding the buckets' guard:
    the move passes the request by, and does it at a later checkpoint.

    **Test steps:**

    * hold the guard from another thread while a move copies and is asked to go elsewhere
    * check it came to the check of its copy, the request unanswered; let the guard go, and check it landed there
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    held, let_go = threading.Event(), threading.Event()
    answers: list[RedirectRequest] = []
    unanswered: list[bool] = []

    def split() -> None:
        """Hold the guard until told."""
        with BUCKETS_GUARD:
            held.set()
            let_go.wait(WAIT)

    splitting = threading.Thread(target=split, daemon=True)

    def copying() -> None:
        """Have the guard held, and ask."""
        splitting.start()
        assert held.wait(WAIT)
        asked_from_a_thread(job, place(), answers)

    meanwhile(job, control, MovePhase.MOVE, copying)
    asking = control.capture.side_effect

    def captured() -> bool:
        """Once the copy is about to be checked, let the guard go."""
        if job.phase is MovePhase.TARGET and not let_go.is_set():
            unanswered.append(not answers)
            let_go.set()
            splitting.join(WAIT)
        return asking()

    control.capture.side_effect = captured

    job.run(control)

    finished(roots, record, job)
    assert unanswered == [True]
    assert answered(answers).answer is Redirected.CHANGED
    assert job.source == roots[DESTINATION_ROOT] / "Jones" / NEW_NAME / "info.rehu"


@mark.parametrize("crash", ["after the first save", "with both places held", "before the last save"])
def test_a_crash_while_going_elsewhere_leaves_one_place(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture, crash: str, other_root: Path
) -> None:
    """The state saved before anything is made names both places, so wherever the process went away the old one is given
    back, and the copy goes to the new one.

    **Test steps:**

    * pause a move, and crash it as it goes elsewhere: the state saved, the new place made, or the old one given back
    * run a move restored from the state saved -- retried when its new place was never made
    * check the record landed at the new place alone, and nothing of the old one is left
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    paused_in(job, control, MovePhase.TARGET)
    states: list[dict[str, Any]] = []

    def keep() -> bool:
        """Keep the state, crashing at the first save or the second."""
        if states:
            raise Crash
        states.append(job.capture_state())
        if crash == "after the first save":
            raise Crash
        return True

    if crash == "with both places held":
        mocker.patch("rehuco_core.move_redirect.give_back_owed", side_effect=Crash)
    with raises(Crash):
        job.redirect(place(root=OTHER_ROOT), keep)
    mocker.stopall()

    restored = restored_from(states[0], host)
    assert len(restored.owed) == 1
    if crash == "after the first save":
        with raises(JobFailed, match="its copy is kept"):
            restored.run(control)
        restored.reset()
    restored.run(control)

    finished(roots, record, restored)
    assert restored.source == other_root / "Jones" / NEW_NAME / "info.rehu"
    assert holds_nothing(roots[DESTINATION_ROOT])


def test_a_move_canceled_after_a_crash_gives_both_places_back(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A move that came back holding both places, and is canceled before it runs, gives back both, and the folder one
    made on the way to the other.

    **Test steps:**

    * crash a paused move as it goes inside its own place, both places held
    * restore it and abandon it, and check the destination holds nothing
    """
    synchronous_threads(mocker)
    job = mover(make_record(roots[SOURCE_ROOT]), host)
    paused_in(job, control, MovePhase.TARGET)
    states: list[dict[str, Any]] = []

    def keep() -> bool:
        """Keep the state."""
        states.append(job.capture_state())
        return True

    give_back = mocker.patch("rehuco_core.move_redirect.give_back_owed", side_effect=Crash)
    with raises(Crash):
        job.redirect(place((INTO / NEW_NAME).as_posix(), "Part"), keep)
    mocker.stop(give_back)

    restored_from(states[0], host).abandon()

    assert holds_nothing(roots[DESTINATION_ROOT])


def test_a_move_canceled_after_a_crash_with_its_destination_away_says_the_place_it_owes(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A move that came back holding both places, canceled while the destination's share does not answer, gives
    neither back: the place it no longer goes to is said on its row, for a later clear.

    **Test steps:**

    * crash a paused move as it goes inside its own place, both places held
    * restore it, take the destination's share away, and abandon it
    * check its row says the place it was sent away from could not be given back, and that place is still there
    """
    synchronous_threads(mocker)
    job = mover(make_record(roots[SOURCE_ROOT]), host)
    paused_in(job, control, MovePhase.TARGET)
    states: list[dict[str, Any]] = []

    def keep() -> bool:
        """Keep the state."""
        states.append(job.capture_state())
        return True

    give_back = mocker.patch("rehuco_core.move_redirect.give_back_owed", side_effect=Crash)
    with raises(Crash):
        job.redirect(place((INTO / NEW_NAME).as_posix(), "Part"), keep)
    mocker.stop(give_back)
    restored = restored_from(states[0], host)
    offline(mocker, roots[DESTINATION_ROOT])

    restored.abandon()

    owed = str(target_of(roots))
    assert any(item.path == owed and "could not be given back" in item.reason for item in restored.left)
    assert target_of(roots).is_dir()


def test_a_crash_partway_through_a_set_under_another_name_is_finished(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A file record sent to another name, its set half renamed in when the process went away: the rest goes in under
    that name, the checksums naming the files so.

    **Test steps:**

    * send a paused file record's move to another name, and crash its promote at the second file
    * run a move restored from the last state, and check the whole set, and what its checksums name
    """
    record = make_file_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    paused_in(job, control, MovePhase.TARGET)
    assert job.redirect(place(name="Renamed"), saved).answer is Redirected.CHANGED
    crash_mid_set(mocker, roots[DESTINATION_ROOT] / DEFAULT_TEMPORARY_FOLDER)
    state = crashed_promote(job, control)
    mocker.stopall()

    restored = restored_from(state, host)
    restored.run(control)

    finished(roots, record, restored)
    landing = roots[DESTINATION_ROOT] / "Jones"
    assert sorted(path.name for path in landing.iterdir()) == ["Renamed.checksum", "Renamed.rehu", "Renamed.zip"]
    checksums = (landing / "Renamed.checksum").read_text()
    assert "Renamed.zip" in checksums and NEW_NAME not in checksums


def test_an_original_that_will_not_go_takes_a_renamed_set_back(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A file record's set promoted under the new place's name, its original's ``.rehu`` refusing to go, goes back to
    the staged folder under the name it was staged by, so a retry finds it.

    **Test steps:**

    * send a paused file record's move to another name, and refuse the removal of the original's record once
    * check the set is staged as it was, and the original whole
    * retry it, and check it landed under the new name
    """
    record = make_file_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    paused_in(job, control, MovePhase.TARGET)
    staged = sorted(path.name for path in staged_of(roots).iterdir())
    assert job.redirect(place(name="Renamed"), saved).answer is Redirected.CHANGED
    mocker.patch.object(VerifiedCopy, "remove_record", side_effect=PermissionError(13, "Access is denied"))
    with raises(PermissionError):
        job.run(control)
    mocker.stopall()

    assert sorted(path.name for path in staged_of(roots).iterdir()) == staged
    assert record.is_file()
    job.reset()
    job.run(control)
    finished(roots, record, job)
    assert job.source == roots[DESTINATION_ROOT] / "Jones" / "Renamed.rehu"


def test_entries_renamed_before_the_crash_are_left_and_an_unreadable_record_is_said(
    tmp_path: Path, caplog: LogCaptureFixture
) -> None:
    """Finishing a set renames only the entries that still name no file, and a record it cannot read is logged.

    **Test steps:**

    * finish the entries of a set whose record names its files as they are, and check it is untouched
    * spoil the record, finish them again, and check the log says so
    """
    record = make_file_record(tmp_path)
    checksums = record.with_suffix(".checksum")
    before = checksums.read_bytes()

    finish_entries(record.parent, "fo", "foo")
    assert checksums.read_bytes() == before
    finish_entries(record.parent, "other", "foo")
    assert checksums.read_bytes() == before

    checksums.write_text("not a record")
    with caplog.at_level(logging.WARNING):
        finish_entries(record.parent, "other", "foo")
    assert "still names its files' old names" in caplog.text


def test_a_place_that_cannot_be_given_back_stays_owed(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture, caplog: LogCaptureFixture
) -> None:
    """An old place that could not be given back is said in the log and given back by a later run; a last save that
    fails undoes nothing.

    **Test steps:**

    * pause a move, and send it elsewhere, the old place unreadable and the last save failing
    * check the move goes to the new place, still owing the old one
    * run it, and check the old place is gone
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    paused_in(job, control, MovePhase.TARGET)
    saves = iter([True, False])
    mocker.patch("rehuco_core.move_reservation.remove_file", side_effect=PermissionError("in use"))

    with caplog.at_level(logging.WARNING):
        assert job.redirect(place(), lambda: next(saves)).answer is Redirected.CHANGED

    assert [(owed.into, owed.name) for owed in job.owed] == [(INTO, NEW_NAME)]
    assert "could not give back its place" in caplog.text and "could not be saved" in caplog.text
    mocker.stopall()
    job.run(control)
    finished(roots, record, job)
    assert not (roots[DESTINATION_ROOT] / INTO.parts[0]).exists()


def test_an_old_folder_in_use_is_removed_by_a_later_run(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A reserved folder held open as it is given back has lost its ``.rehumove`` already, as one a crash fell on has:
    it stays owed, and goes with the folders made for it once it can.

    **Test steps:**

    * pause a move, and send it elsewhere with its old folder in use
    * check the folder is there, empty, and owed; run the move, and check nothing of the old place is left
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    paused_in(job, control, MovePhase.TARGET)
    mocker.patch("rehuco_core.move_left_behind.remove_folder", side_effect=PermissionError("in use"))

    assert job.redirect(place(), saved).answer is Redirected.CHANGED

    assert not any(target_of(roots).iterdir())
    assert len(job.owed) == 1
    mocker.stopall()
    job.run(control)
    finished(roots, record, job)
    assert not (roots[DESTINATION_ROOT] / INTO.parts[0]).exists()


def test_an_old_place_another_move_holds_by_now_is_left(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, caplog: LogCaptureFixture
) -> None:
    """A ``.rehumove`` with another token at the old place is another move's: it stays, and is not owed.

    **Test steps:**

    * pause a move owing a place, its reservation there replaced by another move's
    * give back what it owes, and check the other's file is as it was
    """
    job = mover(make_record(roots[SOURCE_ROOT]), host)
    paused_in(job, control, MovePhase.TARGET)
    assert job.reservation is not None
    job.owed = (OwedPlace(DESTINATION_ROOT, INTO, NEW_NAME, (), replace(job.reservation, token="another")),)
    places = job._MoveRecordJob__places  # type: ignore[attr-defined]  # pylint: disable=protected-access

    with caplog.at_level(logging.WARNING):
        move_redirect.give_back_owed(job, places)

    assert not job.owed
    assert (target_of(roots) / REHUMOVE_SUFFIX).is_file()
    assert "another holding the place" in caplog.text


def test_a_place_owed_in_an_unmapped_root_stays_owed(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A root unmapped since keeps its place owed, until it is mapped again.

    **Test steps:**

    * have a move owe a place, unmap that root, and give back what it owes: it still owes it
    * map it again, give it back, and check nothing is owed
    """
    job = mover(make_record(roots[SOURCE_ROOT]), host)
    paused_in(job, control, MovePhase.TARGET)
    mocker.patch("rehuco_core.move_redirect.give_back_one", side_effect=OSError("gone"))
    job.redirect(place(), saved)
    mocker.stopall()
    places = job._MoveRecordJob__places  # type: ignore[attr-defined]  # pylint: disable=protected-access
    folder = roots.pop(DESTINATION_ROOT)

    move_redirect.give_back_owed(job, places)
    assert len(job.owed) == 1

    roots[DESTINATION_ROOT] = folder
    move_redirect.give_back_owed(job, places)
    assert not job.owed


# endregion

# region what is written down


def test_a_copy_that_cannot_be_listed_has_no_mark(roots: dict[UUID, Path], host: MagicMock, control: MagicMock) -> None:
    """A move staging nothing, or one whose original cannot be listed, is never taken for checked.

    **Test steps:**

    * ask the mark of a move staging nothing, then of one with a copy, then with its record gone
    * check only the copy with its original has one
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    places = job._MoveRecordJob__places  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert move_redirect.checked_mark(places, record) == ""
    paused_in(job, control, MovePhase.TARGET)
    assert move_redirect.checked_mark(places, record) != ""

    assert move_redirect.checked_mark(places, roots[SOURCE_ROOT] / "gone" / "info.rehu") == ""


def test_an_owed_place_comes_back_as_it_was_written() -> None:
    """What a move owes is read back as it was saved, and nothing for a state saved before there was any.

    **Test steps:**

    * write an owed place down and read it back, and read a state with none
    """
    owed = OwedPlace(DESTINATION_ROOT, INTO, NEW_NAME, (), MoveReservation("token", True, ("Smith",)))

    assert restored_owed([owed.to_state()]) == (owed,)
    assert not restored_owed(None)


@mark.parametrize(
    "state",
    [
        param("owed", id="no list"),
        param(["owed"], id="no place"),
        param([{"root": "not-an-id"}], id="no root"),
        param([{"root": str(DESTINATION_ROOT), "into": 1, "name": NEW_NAME}], id="no folder"),
    ],
)
def test_an_owed_place_that_is_not_one_is_refused(state: Any) -> None:
    """A saved value of another shape is no move's.

    **Test steps:**

    * read values that are not owed places
    * check each is refused
    """
    with raises(ValueError):
        restored_owed(state)


# endregion
