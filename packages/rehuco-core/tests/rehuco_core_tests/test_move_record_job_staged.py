"""Tests for a copying move staging its copy in the destination root's temporary folder and promoting it in the one
step that detaches the original (#737): while the copy is written and checked its place holds the reservation alone,
and everyone holding a path hears only original to final.

The fixtures and helpers of :mod:`test_move_record_job`, :mod:`test_move_record_job_crash` and
:mod:`test_move_record_job_reserve` are imported by name.
"""

import logging
import os
import shutil
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock
from uuid import UUID

from pytest import LogCaptureFixture, mark, raises
from pytest_mock import MockerFixture
from rehuco_core import (
    DEFAULT_TEMPORARY_FOLDER,
    REHUMOVE_SUFFIX,
    JobCanceled,
    JobFailed,
    MovePhase,
    MoveReservation,
    MoveStep,
    PlaceTakenError,
    PromoteRefusedError,
    Relocation,
    RenameCoordinator,
    VerifiedCopy,
    VerifiedCopyError,
    read_rehumove,
)

from rehuco_core_tests.test_move_record_job import (  # noqa: F401  # pylint: disable=unused-import
    CONTENT,
    DESTINATION_ROOT,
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
from rehuco_core_tests.test_move_record_job_crash import crashing_run, make_file_record, restored_from
from rehuco_core_tests.test_move_record_job_reserve import queued


def rehumoves(root: Path) -> list[Path]:
    """Every ``.rehumove`` under a root, a file record's ``<stem>.rehumove`` included.

    :param root: the root's folder.
    :returns: the files.
    """
    return sorted(path for path in root.rglob(f"*{REHUMOVE_SUFFIX}") if path.is_file())


# region staged, then promoted


def test_a_copy_is_written_and_checked_in_its_staged_folder_while_its_place_holds_the_reservation_alone(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """While the copy is written and checked, nothing at its place reads as a record: the place holds the reservation,
    and the copy is in the root's temporary folder. Once promoted, no ``.rehumove`` is left anywhere, and the temporary
    folder is empty.

    **Test steps:**

    * reserve a folder record's place as it is queued, and keep what the place and the staged folder hold as the
      copy is checked
    * move it
    * check the place held the reservation alone and the staged folder the copy; then the record is at its place, the
      original gone, and the destination root holds no ``.rehumove`` and an empty temporary folder
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    queued(job)
    seen: list[tuple[list[str], list[str]]] = []
    check = VerifiedCopy.verify_target

    def checking(copy: VerifiedCopy, *args: Any, **kwargs: Any) -> Any:
        """Keep what the place and the staged folder hold, then check."""
        place, staged = target_of(roots), staged_of(roots)
        seen.append((sorted(entry.name for entry in place.iterdir()), sorted(entry.name for entry in staged.iterdir())))
        return check(copy, *args, **kwargs)

    mocker.patch.object(VerifiedCopy, "verify_target", autospec=True, side_effect=checking)

    job.run(control)

    assert seen == [([REHUMOVE_SUFFIX], [REHUMOVE_SUFFIX, "content.zip", "info.checksum", "info.rehu", "info00.jpg"])]
    assert (target_of(roots) / "content.zip").read_bytes() == CONTENT
    assert job.source == target_of(roots) / "info.rehu"
    assert not record.parent.exists()
    assert rehumoves(roots[DESTINATION_ROOT]) == []
    assert not any((roots[DESTINATION_ROOT] / DEFAULT_TEMPORARY_FOLDER).iterdir())
    assert (job.phase, job.staged, job.reservation) == (MovePhase.DONE, None, None)


def test_a_file_record_s_staged_set_is_promoted_under_its_new_name(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """A file record's files are staged in a folder of their own, under their new names, and promoted into the folder
    they land in as one set, the staged folder then removed.

    **Test steps:**

    * reserve a file record's place as it is queued, and move it
    * check its files are at their place under the new name, the original is gone, and nothing is left staged or
      reserved
    """
    record = make_file_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    queued(job)

    job.run(control)

    place = target_of(roots).parent
    assert (place / f"{NEW_NAME}.zip").read_bytes() == CONTENT
    assert job.source == place / f"{NEW_NAME}.rehu"
    assert not record.exists()
    assert rehumoves(roots[DESTINATION_ROOT]) == []
    assert not any((roots[DESTINATION_ROOT] / DEFAULT_TEMPORARY_FOLDER).iterdir())


def test_a_file_record_s_emptied_staged_folder_that_will_not_go_is_said(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture, caplog: LogCaptureFixture
) -> None:
    """A file record's staged folder that will not go once its set was promoted does not fail the move: the record is
    at its place, and the folder left is said in the log.

    **Test steps:**

    * move a file record, making the removal of its emptied staged folder refuse
    * check its files are at their place, the original is gone, the staged folder is left empty, and the log says so
    """
    record = make_file_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    mocker.patch("rehuco_core.move_promote.remove_folder", side_effect=PermissionError(13, "in use"))

    with caplog.at_level(logging.WARNING):
        job.run(control)

    assert (target_of(roots).parent / f"{NEW_NAME}.zip").read_bytes() == CONTENT
    assert not record.exists()
    (staged,) = (roots[DESTINATION_ROOT] / DEFAULT_TEMPORARY_FOLDER).iterdir()
    assert not any(staged.iterdir())
    assert "could not remove its emptied staged folder" in caplog.text


@mark.parametrize("make", [make_record, make_file_record], ids=["folder record", "file record"])
def test_everyone_holding_a_path_hears_original_to_final_and_never_the_staged_folder(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, make: Any
) -> None:
    """The promote and the detach are one step: what the barrier tells everyone holding a path goes from the original
    straight to the final place, the staged folder never named -- and a path held through the coordinator, as the open
    document and the cache's row hold theirs, is at the final place once the step is done.

    **Test steps:**

    * listen to the coordinator's renames, track the original's record through it, and move the record
    * check one relocation was heard, from the original to the final place, naming nothing under the temporary folder
    * check the tracked path is the record at its place
    """
    record = make(roots[SOURCE_ROOT])
    coordinator = RenameCoordinator()
    heard: list[Relocation] = []
    coordinator.add_rename_listener(heard.append)
    location = coordinator.track(record)
    job = mover(record, host, coordinator=coordinator)

    job.run(control)

    assert len(heard) == 1
    relocation = heard[0]
    assert relocation.relocate(record) == job.source
    temporary = roots[DESTINATION_ROOT] / DEFAULT_TEMPORARY_FOLDER
    assert not any(target.is_relative_to(temporary) for _, target in relocation.pairs)
    assert location.path == job.source


# endregion

# region what is kept


def test_a_copy_whose_original_is_deleted_meanwhile_fails_and_keeps_its_staged_copy(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """An original deleted by hand while it is copied leaves the copy all there is: the move fails saying so, and keeps
    the staged copy and its place's reservation.

    **Test steps:**

    * reserve a folder record's place as it is queued, and run it, deleting the original at its first progress
    * check it failed saying the original is gone and where the copy is, and the staged copy and the reservation are
      both still there
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host, check_source=False)
    queued(job)

    def delete(done: int, total: int | None = None) -> None:
        """Delete the original once the copy has written something."""
        del total
        if done and record.parent.exists():
            shutil.rmtree(record.parent)

    control.report.side_effect = delete

    with raises(JobFailed, match="original is gone") as failed:
        job.run(control)

    assert str(staged_of(roots)) in str(failed.value)
    assert (staged_of(roots) / REHUMOVE_SUFFIX).is_file()
    assert (target_of(roots) / REHUMOVE_SUFFIX).is_file()
    assert job.reservation is not None


def test_a_promoted_copy_that_cannot_be_taken_back_keeps_the_promote_pending(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture, caplog: LogCaptureFixture
) -> None:
    """An original's ``.rehu`` that refuses to go after the copy was renamed in, with the copy refusing to go back to
    the temporary folder too, leaves the record in both places: the run fails with the original's refusal, says so,
    and keeps the promote pending, for the next run to read off the disk.

    **Test steps:**

    * move a folder record, making the removal of the original's record and the rename back both refuse
    * check it failed, the original and the promoted copy are whole, the log says the record is in both places, and
      the promote is still pending
    """
    record = make_record(roots[SOURCE_ROOT])
    mocker.patch.object(VerifiedCopy, "remove_record", side_effect=PermissionError(13, "Access is denied"))
    rename = os.rename

    def renaming(source: Any, target: Any) -> None:
        """Rename, refusing to take the promoted copy back."""
        if Path(source) == target_of(roots):
            raise PermissionError(13, "in use")
        rename(source, target)

    mocker.patch("rehuco_core.move_promote.os.rename", side_effect=renaming)
    job = mover(record, host)

    with caplog.at_level(logging.ERROR), raises(PermissionError, match="Access is denied"):
        job.run(control)

    assert record.is_file()
    assert (target_of(roots) / "content.zip").read_bytes() == CONTENT
    assert "the record is in both places now" in caplog.text
    assert job.pending is not None and job.pending.step is MoveStep.PROMOTE


def test_a_record_put_at_the_place_in_the_gap_is_left_untouched_and_the_copy_kept(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A record that lands at the place between the reservation being cleared and the copy renamed in is not the
    move's: the promote fails, touching nothing there, and the checked copy stays staged with its token, the original
    whole. A retry is refused while the place is taken.

    **Test steps:**

    * reserve a folder record's place as it is queued; make clearing the reservation put a record there right after
    * move it
    * check it failed naming where the copy is, the record put there is whole, the staged copy holds the token and
      the content, and the original is whole
    * retry it, and check it is refused for the place being taken, the copy still staged
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    queued(job)
    vacate = MoveReservation.vacate

    def vacating(reservation: MoveReservation, destination: Path, name: str) -> bool:
        """Clear the place, then put a record there."""
        cleared = vacate(reservation, destination, name)
        (destination / name).mkdir()
        (destination / name / "info.rehu").write_text('{"theirs": true}')
        return cleared

    mocker.patch.object(MoveReservation, "vacate", autospec=True, side_effect=vacating)

    with raises(PromoteRefusedError, match="kept in") as failed:
        job.run(control)

    assert str(staged_of(roots)) in str(failed.value)
    assert [entry.name for entry in target_of(roots).iterdir()] == ["info.rehu"]
    assert (target_of(roots) / "info.rehu").read_text() == '{"theirs": true}'
    holder = read_rehumove(staged_of(roots) / REHUMOVE_SUFFIX)
    assert holder is not None and holder.staged == staged_of(roots).name
    assert (staged_of(roots) / "content.zip").read_bytes() == CONTENT
    assert record.is_file()
    assert job.reservation is None

    job.reset()
    with raises(PlaceTakenError, match="already exists"):
        job.run(control)
    assert (target_of(roots) / "info.rehu").read_text() == '{"theirs": true}'
    assert (staged_of(roots) / "content.zip").read_bytes() == CONTENT


# endregion

# region taken back


def test_a_canceled_copy_s_staged_folder_is_taken_back(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """A cancel takes back what the copy put in its staged folder, then that folder and the reservation.

    **Test steps:**

    * reserve a folder record's place as it is queued, and cancel it once it wrote something
    * check the cancel came out, the destination root holds nothing, and the original is whole
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host, check_source=False)
    queued(job)

    def cancel(done: int, total: int | None = None) -> None:
        """Cancel, once the copy has written something."""
        del total
        if done:
            job.cancel()

    control.report.side_effect = cancel

    with raises(JobCanceled):
        job.run(control)

    assert holds_nothing(roots[DESTINATION_ROOT])
    assert (record.parent / "content.zip").read_bytes() == CONTENT


def test_a_refused_copy_s_staged_folder_is_taken_back(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A copy refused at its check is taken back the same way: the staged folder, then the reservation.

    **Test steps:**

    * reserve a folder record's place as it is queued, and make the check refuse the copy
    * move it
    * check it was refused, the destination root holds nothing, and the original is whole
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    queued(job)

    def refuse(*_: Any, **__: Any) -> None:
        """Refuse the copy."""
        raise VerifiedCopyError("The copy did not match.")

    mocker.patch.object(VerifiedCopy, "verify_target", autospec=True, side_effect=refuse)

    with raises(VerifiedCopyError):
        job.run(control)

    assert holds_nothing(roots[DESTINATION_ROOT])
    assert (record.parent / "content.zip").read_bytes() == CONTENT


# endregion

# region a copy saved before staging


def saved_before_staging(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, *, reserved: bool, wrote: bool = True
) -> dict[str, Any]:
    """Crash a folder record's move once its copy wrote something, and turn its state and the disk into one saved by a
    build before #737: the copy at its place, no staged copy, with its reservation or without.

    :param roots: the roots' folders, the record made in the source one.
    :param host: the host mapping them.
    :param control: the engine's face to the move.
    :param reserved: whether the move held its reservation.
    :param wrote: whether the copy wrote anything at its place; when not, the reserved place holds its ``.rehumove``
        alone and the journal names nothing.
    :returns: the state.
    """
    (record,) = roots[SOURCE_ROOT].rglob("info.rehu")
    states = crashing_run(mover(record, host, check_source=False), control)
    # what such a build wrote down: the files written under its place, and its folder when no reservation made it
    journal = {"written": [f"{NEW_NAME}/content.zip"], "made": [] if reserved else [NEW_NAME]}
    state = states[-1] | {"staged": None, "journal": journal if wrote else {"written": [], "made": []}}
    if not reserved:
        state["reservation"] = None
        shutil.rmtree(target_of(roots))
    staged = staged_of(roots)
    if wrote:
        (staged / REHUMOVE_SUFFIX).unlink()
        target_of(roots).mkdir(parents=True, exist_ok=True)
        for entry in staged.iterdir():
            entry.rename(target_of(roots) / entry.name)
        staged.rmdir()
    else:
        shutil.rmtree(staged)
    return state


@mark.parametrize("reserved", [False, True], ids=["unreserved", "reserved"])
def test_a_copy_saved_writing_straight_to_its_place_finishes_there(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, reserved: bool
) -> None:
    """A move saved while it copied straight to its place -- by a build before #737 -- goes on copying there, and
    finishes as it did: its place's ``.rehumove``, when it held one, goes once the record is there.

    **Test steps:**

    * crash a folder record's move once its copy wrote something, and turn its state and the disk into one saved
      before staging: the copy at its place, no staged copy, with its reservation or without
    * restore it and run it
    * check the record is at its place, the original gone, and no ``.rehumove`` is left
    """
    record = make_record(roots[SOURCE_ROOT])
    restored = restored_from(saved_before_staging(roots, host, control, reserved=reserved), host)

    restored.run(control)

    assert restored.phase is MovePhase.DONE
    assert (target_of(roots) / "content.zip").read_bytes() == CONTENT
    assert restored.source == target_of(roots) / "info.rehu"
    assert not record.parent.exists()
    assert rehumoves(roots[DESTINATION_ROOT]) == []


def test_a_copy_saved_writing_straight_to_its_place_that_wrote_nothing_gives_its_place_back(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A move saved by a build before #737, holding its reservation and having written nothing yet, is canceled: its
    place is given back, and there is nothing to say it took back.

    **Test steps:**

    * turn a crashed move into one saved before staging, its reservation held, nothing written
    * restore it and abandon it
    * check the destination holds nothing, and the move holds no reservation
    """
    synchronous_threads(mocker)
    make_record(roots[SOURCE_ROOT])
    restored = restored_from(saved_before_staging(roots, host, control, reserved=True, wrote=False), host)

    restored.abandon()

    assert holds_nothing(roots[DESTINATION_ROOT])
    assert restored.reservation is None


def test_a_copy_saved_writing_straight_to_its_place_whose_reservation_cannot_be_read_is_left(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture, caplog: LogCaptureFixture
) -> None:
    """A move saved by a build before #737 whose reservation cannot be read when it is canceled removes nothing at its
    place: nothing proves the files there are its own. It forgets the reservation and what it wrote, and says why.

    **Test steps:**

    * turn a crashed move into one saved before staging, its reservation held and its copy at its place
    * restore it, make reading the reservation fail, and abandon it
    * check the copy is still at its place, the move holds no reservation, and the log says why
    """
    synchronous_threads(mocker)
    make_record(roots[SOURCE_ROOT])
    restored = restored_from(saved_before_staging(roots, host, control, reserved=True), host)
    mocker.patch.object(MoveReservation, "held_at", autospec=True, side_effect=PermissionError(13, "denied"))

    with caplog.at_level(logging.WARNING):
        restored.abandon()

    assert (target_of(roots) / "content.zip").read_bytes() == CONTENT
    assert restored.reservation is None
    assert "its reservation could not be read" in caplog.text


# endregion
