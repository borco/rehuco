"""Tests for a copying move's reservation of its place, as the job keeps it (#744): made as the move is queued, found
again by every run, and given back only where it still holds the job's token."""

import logging
import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final
from unittest.mock import MagicMock
from uuid import UUID

from borco_core import Presence
from pytest import LogCaptureFixture, mark, param, raises
from pytest_mock import MockerFixture
from rehuco_core import (
    DEFAULT_TEMPORARY_FOLDER,
    REHUMOVE_SUFFIX,
    JobCanceled,
    JobFailed,
    JobPaused,
    MoveMode,
    MovePhase,
    MoveRecordJob,
    RehumoveHolder,
    VerifiedCopy,
    VerifiedCopyError,
    read_rehumove,
)
from rehuco_core.rehumove_file import create_rehumove

from rehuco_core_tests.test_move_record_job import (  # noqa: F401  # pylint: disable=unused-import
    CONTENT,
    DESTINATION_ROOT,
    MODULE,
    SOURCE_ROOT,
    fixture_control,
    fixture_host,
    fixture_roots,
    holds_nothing,
    make_record,
    mover,
    synchronous_threads,
    target_of,
)

THEIRS: Final = RehumoveHolder(
    "theirs", "id", None, "/c/Other/info.rehu", "laptop", "someone", datetime(2026, 12, 1, tzinfo=UTC), "x"
)
"""Another move's hold on the same place."""


def queued(job: MoveRecordJob, keep: Callable[[], bool] = lambda: True) -> str | None:
    """Reserve a copy's place as the agent does when it queues it.

    :param job: the copy.
    :param keep: what writing the queue down answers.
    :returns: why the place could not be reserved, or ``None``.
    """
    with job.reserving():
        return job.reserve_queued(keep)


def swap(roots: dict[UUID, Path]) -> Path:
    """Put another move's reservation where this move's was: what the job finds there is no longer its own.

    :param roots: the roots' folders.
    :returns: the reservation's file.
    """
    path = target_of(roots) / REHUMOVE_SUFFIX
    path.unlink()
    create_rehumove(path, THEIRS)
    return path


# region reserving as it is queued


def test_a_queued_copy_holds_its_place_until_the_record_is_there(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """A copy reserves its folder as it is queued, the state naming it; the run copies into it, and once the record is
    there no ``.rehumove`` is left.

    **Test steps:**

    * reserve a copy's place as it is queued, and check the folder holds only the reservation, named in the state
    * run it, and check the record moved, with no ``.rehumove`` left
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host, record_id="the-id")

    assert queued(job) is None

    assert [entry.name for entry in target_of(roots).iterdir()] == [REHUMOVE_SUFFIX]
    holder = read_rehumove(target_of(roots) / REHUMOVE_SUFFIX)
    assert holder is not None and holder.record_id == "the-id"
    assert job.capture_state()["reservation"]["token"] == holder.token

    job.run(control)

    assert job.phase is MovePhase.DONE
    assert (target_of(roots) / "content.zip").read_bytes() == CONTENT
    assert not (target_of(roots) / REHUMOVE_SUFFIX).exists()
    assert job.reservation is None


def test_a_rename_reserves_nothing_as_it_is_queued(roots: dict[UUID, Path], host: MagicMock) -> None:
    """A rename takes its place in one step, so it reserves nothing ahead of it.

    **Test steps:**

    * queue a rename
    * check nothing was reserved, and nothing made
    """
    job = mover(make_record(roots[SOURCE_ROOT]), host, mode=MoveMode.RENAME)

    assert queued(job) is None

    assert job.reservation is None
    assert holds_nothing(roots[DESTINATION_ROOT])


@mark.parametrize(
    "why, reason",
    [
        param("taken", "already exists", id="taken"),
        param("unsaved", "could not be saved", id="queue not saved"),
        param("offline", "does not answer", id="share off"),
    ],
)
def test_a_place_that_cannot_be_reserved_says_why_and_makes_nothing(
    roots: dict[UUID, Path], host: MagicMock, mocker: MockerFixture, why: str, reason: str
) -> None:
    """A place that is taken, a queue that cannot be written, or a destination that does not answer reserves nothing,
    and says why.

    **Test steps:**

    * put a folder at the place, or answer *not written*, or turn the destination's share off; queue a copy
    * check the reason, no reservation, and nothing new at the destination
    """
    job = mover(make_record(roots[SOURCE_ROOT]), host)
    if why == "taken":
        target_of(roots).mkdir(parents=True)
    if why == "offline":
        mocker.patch(f"{MODULE}.presence_of", return_value=Presence.OFFLINE)

    refused = queued(job, keep=lambda: why != "unsaved")

    assert refused is not None and reason in refused
    assert job.reservation is None
    assert not any((target_of(roots) if why == "taken" else roots[DESTINATION_ROOT]).iterdir())


def test_a_copy_refused_as_it_was_queued_and_canceled_makes_nothing(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """A copy whose reservation was refused is taken off the queue, canceling it; were its run already started, it
    stops before it reserves anything of its own.

    **Test steps:**

    * cancel a copy, and run it
    * check it was canceled and the destination holds nothing
    """
    job = mover(make_record(roots[SOURCE_ROOT]), host)
    job.cancel()

    with raises(JobCanceled):
        job.run(control)

    assert holds_nothing(roots[DESTINATION_ROOT])


# endregion

# region found again by every run


def test_a_copy_whose_reservation_is_gone_fails_without_copying_and_a_retry_reserves_again(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """A copy whose reserved place is gone copies nothing, rather than writing into a place nobody holds; a retry
    reserves anew.

    **Test steps:**

    * reserve a copy's place as it is queued, then remove the folder by hand, and run it
    * check it failed saying the place is gone, and nothing is at the destination
    * retry it, and check the record moved
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    queued(job)
    (target_of(roots) / REHUMOVE_SUFFIX).unlink()
    target_of(roots).rmdir()

    with raises(JobFailed, match="is gone; nothing was copied"):
        job.run(control)

    assert not target_of(roots).exists()
    assert job.reservation is None
    job.reset()
    job.run(control)
    assert (target_of(roots) / "content.zip").read_bytes() == CONTENT


def test_a_record_put_at_the_reserved_place_is_left_untouched(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A record someone put at the reserved path is not the move's: the run copies nothing into it, and giving the
    move up removes nothing of it.

    **Test steps:**

    * reserve a copy's place as it is queued, then put a record there by hand in place of the reservation
    * run the move, then give it up
    * check it failed, and the record put there is whole
    """
    synchronous_threads(mocker)
    job = mover(make_record(roots[SOURCE_ROOT]), host)
    queued(job)
    (target_of(roots) / REHUMOVE_SUFFIX).unlink()
    (target_of(roots) / "info.rehu").write_text("{}", encoding="utf-8")
    (target_of(roots) / "theirs.zip").write_bytes(b"theirs")

    with raises(JobFailed, match="is gone"):
        job.run(control)
    job.abandon()

    assert sorted(entry.name for entry in target_of(roots).iterdir()) == ["info.rehu", "theirs.zip"]


@mark.parametrize("how", ["idle cancel", "running cancel", "refusal", "discard", "release"])
def test_a_reservation_swapped_for_another_s_is_never_removed(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    roots: dict[UUID, Path],
    host: MagicMock,
    control: MagicMock,
    mocker: MockerFixture,
    caplog: LogCaptureFixture,
    how: str,
) -> None:
    """A place that holds another move's token by the time this move gives it back is left as found -- whether the
    move is canceled idle or running, refused, discarded or its row cleared. The copy is not there but in its staged
    folder, the move's by a token of its own, so it is taken back all the same (#737).

    **Test steps:**

    * reserve a copy's place; swap its reservation for another's before it is given back, each way
    * check the other's reservation is still there, nothing of it was removed, and the log says so
    * for a copy that ran, check its staged folder was taken back
    """
    synchronous_threads(mocker)
    job = mover(make_record(roots[SOURCE_ROOT]), host, check_source=False)
    queued(job)
    if how == "running cancel":

        def cancel_once_written(done: int, total: int | None = None) -> None:
            del total
            if done and job.reservation is not None and (target_of(roots) / REHUMOVE_SUFFIX).exists():
                swap(roots)
                job.cancel()

        control.report.side_effect = cancel_once_written
        with raises(JobCanceled):
            job.run(control)
    elif how == "refusal":

        def refuse(*_: Any, **__: Any) -> None:
            swap(roots)
            raise VerifiedCopyError("The copy did not match.")

        mocker.patch.object(VerifiedCopy, "verify_target", autospec=True, side_effect=refuse)
        with raises(VerifiedCopyError):
            job.run(control)
    else:
        swap(roots)
        with caplog.at_level(logging.WARNING):
            {"idle cancel": job.abandon, "discard": job.discard_partial, "release": job.release}[how]()

    holder = read_rehumove(target_of(roots) / REHUMOVE_SUFFIX)
    assert holder is not None and holder.token == THEIRS.token
    assert job.reservation is None
    assert "another holding the place, so nothing there was removed" in caplog.text
    if how in ("running cancel", "refusal"):
        assert [entry.name for entry in target_of(roots).iterdir()] == [REHUMOVE_SUFFIX]
        assert not any((roots[DESTINATION_ROOT] / DEFAULT_TEMPORARY_FOLDER).iterdir())


# endregion

# region given back


@mark.parametrize("original_gone", [False, True], ids=["original whole", "original gone"])
def test_a_row_cleared_with_no_copy_gives_its_place_back(
    roots: dict[UUID, Path], host: MagicMock, mocker: MockerFixture, original_gone: bool
) -> None:
    """A finished row cleared while its move holds no copy gives its place back, folders made for it included -- also
    when its original is gone meanwhile, since there is no copy that could be all that is left of it.

    **Test steps:**

    * reserve a copy's place, take its original away or not, then release it as a cleared row is
    * check the destination holds nothing
    """
    synchronous_threads(mocker)
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    queued(job)
    if original_gone:
        shutil.rmtree(record.parent)

    job.release()

    assert holds_nothing(roots[DESTINATION_ROOT])
    assert job.reservation is None


def test_a_kept_copy_keeps_its_reservation_when_its_row_is_cleared(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A copy kept at its place keeps the place too: its row cleared, the reservation stays with it.

    **Test steps:**

    * reserve a copy's place, pause it once it has copied something, and release it
    * check the copy and its reservation are still there
    """
    synchronous_threads(mocker)
    job = mover(make_record(roots[SOURCE_ROOT]), host, check_source=False)
    queued(job)
    control.report.side_effect = lambda done, total=None: job.pause() if done else None
    with raises(JobPaused):
        job.run(control)

    job.release()

    assert (target_of(roots) / REHUMOVE_SUFFIX).is_file()
    assert job.reservation is not None


def test_a_reservation_that_cannot_be_read_back_leaves_everything(
    roots: dict[UUID, Path], host: MagicMock, mocker: MockerFixture, caplog: LogCaptureFixture
) -> None:
    """A reservation that cannot be found again -- its share failing a read -- proves nothing, so nothing is removed.

    **Test steps:**

    * reserve a copy's place, make finding it again fail, and give the move up
    * check the place is still there, the move holds no reservation, and the log says why
    """
    synchronous_threads(mocker)
    job = mover(make_record(roots[SOURCE_ROOT]), host)
    queued(job)
    mocker.patch("rehuco_core.move_take_back.found_again", side_effect=OSError("share gone"))

    with caplog.at_level(logging.WARNING):
        job.abandon()

    assert (target_of(roots) / REHUMOVE_SUFFIX).is_file()
    assert job.reservation is None
    assert "its reservation could not be read, so nothing there was removed: share gone" in caplog.text


# endregion

# region a copy queued before reservations


@mark.parametrize("cancels", [False, True], ids=["finished", "canceled"])
def test_a_copy_queued_before_reservations_goes_on_without_one(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture, cancels: bool
) -> None:
    """A copy that wrote at its place before reservations existed goes on as it did, holding none, naming its folders
    in its journal, and is taken back by that journal.

    **Test steps:**

    * run a copy that reserves nothing, pausing it once it copied something; resume it, with reserving back
    * check it finished holding no reservation -- or, canceled, took back all it wrote
    """
    job = mover(make_record(roots[SOURCE_ROOT]), host, check_source=False)
    reclaim = mocker.patch(f"{MODULE}.reclaim_place")
    control.report.side_effect = lambda done, total=None: job.pause() if done else None
    with raises(JobPaused):
        job.run(control)
    mocker.stop(reclaim)
    control.report.side_effect = (lambda done, total=None: job.cancel() if done else None) if cancels else None
    job.resume()

    if cancels:
        with raises(JobCanceled):
            job.run(control)
        assert holds_nothing(roots[DESTINATION_ROOT])
    else:
        job.run(control)
        assert job.phase is MovePhase.DONE
    assert job.reservation is None


# endregion
