"""Tests for a copy that goes on in the same session (#764, [[appendices.task-queue#priority]]): each file it already
had whole is passed over unread while the original and the copy keep their size and date; after a restart it is read
back, and the check of the copy reads every file all the same.

The fixtures and helpers of :mod:`test_move_record_job` and its siblings are imported by name.
"""

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock
from uuid import UUID

from pytest import mark, param, raises
from pytest_mock import MockerFixture
from rehuco_core import (
    CHECKSUM_READ_CHUNK_SIZE,
    JobPaused,
    MovePhase,
    MoveProgress,
    MoveRecordJob,
    VerifiedCopy,
    VerifiedCopyError,
    generate_checksums,
    verified_copy,
)

from rehuco_core_tests.test_move_record_job import (  # noqa: F401  # pylint: disable=unused-import
    CONTENT,
    DESTINATION_ROOT,
    SOURCE_ROOT,
    fixture_control,
    fixture_host,
    fixture_roots,
    holds_nothing,
    make_record,
    mover,
    target_of,
)
from rehuco_core_tests.test_move_record_job_crash import restored_from


def stopped_after_its_copy(job: MoveRecordJob, control: MagicMock, mocker: MockerFixture) -> Path:
    """Run a move until its files are copied, and stop it there, as a give-way or a pause would before the phase ends.

    :param job: the move.
    :param control: the engine's face to it.
    :param mocker: pytest-mock fixture.
    :returns: the folder its copy was written in.
    """
    copy = VerifiedCopy.copy
    folders: list[Path] = []

    def stopping(self: VerifiedCopy, *arguments: Any, **options: Any) -> Any:
        """Copy, then stop before the phase ends."""
        copy(self, *arguments, **options)
        folders.append(self.target.parent)
        raise JobPaused

    stopped = mocker.patch.object(VerifiedCopy, "copy", autospec=True, side_effect=stopping)
    with raises(JobPaused):
        job.run(control)
    mocker.stop(stopped)
    assert job.phase is MovePhase.MOVE
    return folders[-1]


def test_a_copy_going_on_in_the_same_session_reads_nothing_it_had_whole(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A copy stopped once its files were written, and run again, neither hashes nor writes any of them again, keeps
    them out of the speed, and the move finishes.

    **Test steps:**

    * stop a move once its files were copied
    * run it again
    * check no file was hashed or copied, the content was told as passed over, and the record moved
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    stopped_after_its_copy(job, control, mocker)
    hashed = mocker.spy(verified_copy, "digest_content")
    copied = mocker.spy(VerifiedCopy, "copy_file")
    passed_over = mocker.spy(MoveProgress, "passed_over")

    job.run(control)

    assert hashed.call_count == 0
    assert copied.call_count == 0
    assert len(CONTENT) in [told.args[1] for told in passed_over.call_args_list]
    assert job.phase is MovePhase.DONE
    assert not record.parent.exists()
    assert (target_of(roots) / "content.zip").read_bytes() == CONTENT


def test_a_copy_restored_after_a_restart_reads_its_files_back_once(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """Nothing of a session is saved: a copy restored from its state reads its content back, and having read it whole,
    passes it over when it goes on in that session.

    **Test steps:**

    * stop a move once its files were copied, and restore a new job from its state
    * stop the restored job once it copied: check it hashed the content
    * run it again: check nothing was hashed or copied, and the record moved
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    stopped_after_its_copy(job, control, mocker)
    restored = restored_from(job.capture_state(), host)
    hashed = mocker.spy(verified_copy, "digest_content")

    stopped_after_its_copy(restored, control, mocker)

    assert hashed.call_count == 1
    hashed.reset_mock()
    copied = mocker.spy(VerifiedCopy, "copy_file")
    restored.run(control)
    assert hashed.call_count == 0
    assert copied.call_count == 0
    assert not record.parent.exists()
    assert (target_of(roots) / "content.zip").read_bytes() == CONTENT


@mark.parametrize("end", [param("original", id="the original"), param("copy", id="the copy")])
def test_a_file_whose_date_changed_at_either_end_is_read_back(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture, end: str
) -> None:
    """A file touched at either end while the copy stood is no longer as it was had whole, so its copy is read back
    against the record, and kept when it is whole.

    **Test steps:**

    * stop a move once its files were copied, then change the date of the content at one end
    * run it again
    * check the content was hashed and not copied again, and the record moved
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    folder = stopped_after_its_copy(job, control, mocker)
    touched = (record.parent if end == "original" else folder) / "content.zip"
    os.utime(touched, ns=(touched.stat().st_atime_ns, touched.stat().st_mtime_ns - 10**9))
    hashed = mocker.spy(verified_copy, "digest_content")
    copied = mocker.spy(VerifiedCopy, "copy_file")

    job.run(control)

    assert hashed.call_count == 1
    assert copied.call_count == 0
    assert not record.parent.exists()


def test_a_file_no_checksum_covers_that_changed_is_copied_again(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A screenshot edited while the copy stood is copied again, and lands as it is now.

    **Test steps:**

    * stop a move once its files were copied, then rewrite the original's screenshot
    * run it again
    * check only the screenshot was copied again, and its copy holds the new bytes
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    stopped_after_its_copy(job, control, mocker)
    (record.parent / "info00.jpg").write_bytes(b"another shot")
    copied = mocker.spy(VerifiedCopy, "copy_file")

    job.run(control)

    assert [call.args[1].source.name for call in copied.call_args_list] == ["info00.jpg"]
    assert (target_of(roots) / "info00.jpg").read_bytes() == b"another shot"


def test_a_copy_passed_over_is_still_checked_before_the_original_goes(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """Nothing is taken on trust: a copy corrupted with its size and date put back is passed over by the copy, and the
    check of the copy refuses it, the original kept.

    **Test steps:**

    * stop a move once its files were copied, then change a byte of the copied content, its date put back
    * run it again
    * check the move failed at its check, the original is whole, and the destination holds nothing
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    folder = stopped_after_its_copy(job, control, mocker)
    copy = folder / "content.zip"
    stat = copy.stat()
    copy.write_bytes(b"X" + CONTENT[1:])
    os.utime(copy, ns=(stat.st_atime_ns, stat.st_mtime_ns))

    with raises(VerifiedCopyError, match="did not match"):
        job.run(control)

    assert job.phase is MovePhase.TARGET
    assert (record.parent / "content.zip").read_bytes() == CONTENT
    assert holds_nothing(roots[DESTINATION_ROOT])


@mark.parametrize("ask", [param(MoveRecordJob.give_way, id="giving way"), param(MoveRecordJob.pause, id="paused")])
def test_a_copy_stopped_inside_a_file_goes_on_from_that_file(
    roots: dict[UUID, Path],
    host: MagicMock,
    control: MagicMock,
    mocker: MockerFixture,
    ask: Callable[[MoveRecordJob], None],
) -> None:
    """A copy stopped at a chunk of its second content file, for a job of priority 0 or by the user, goes on with that
    file: the first, which it had whole, is neither hashed nor copied again.

    **Test steps:**

    * move a record of two content files, asking it to stop once the second one's bytes are counted
    * check it stopped in its copy, then run it again
    * check only the file in hand was read back and copied again, with the screenshot and the ``.rehu`` never reached,
      and the record moved whole
    """
    record = make_record(roots[SOURCE_ROOT], checksums=False)
    more = b"m" * (CHECKSUM_READ_CHUNK_SIZE + 1)  # two chunks, so a stop after the first leaves it in part
    (record.parent / "more.zip").write_bytes(more)
    generate_checksums(record)
    job = mover(record, host, check_source=False)  # so the first bytes counted are the copy's
    control.report.side_effect = lambda done, total=None: ask(job) if len(CONTENT) < done < total else None
    with raises(JobPaused):
        job.run(control)
    assert job.phase is MovePhase.MOVE
    control.report.side_effect = None
    hashed = mocker.spy(verified_copy, "digest_content")
    copied = mocker.spy(VerifiedCopy, "copy_file")
    if ask is MoveRecordJob.give_way:
        job.go_on()
    else:
        job.resume()

    job.run(control)

    assert [call.args[0].path.name for call in hashed.call_args_list] == ["more.zip"]
    assert [call.args[1].source.name for call in copied.call_args_list] == ["more.zip", "info00.jpg", "info.rehu"]
    assert not record.parent.exists()
    assert (target_of(roots) / "content.zip").read_bytes() == CONTENT
    assert (target_of(roots) / "more.zip").read_bytes() == more


@mark.parametrize("restart", [param(False, id="the same session"), param(True, id="after a restart")])
def test_a_copy_stopped_after_a_file_s_last_chunk_still_gives_it_its_date(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, restart: bool
) -> None:
    """A copy stopped once a file's last chunk was written, before its date was set, finds the file whole as it goes
    on, and gives it the original's date.

    **Test steps:**

    * date a record's content in the past, and move it, stopping once the content's bytes are counted
    * check the copy stopped with the content whole, dated as written
    * run it again, as it is or restored from its state
    * check the moved content has the original's date
    """
    record = make_record(roots[SOURCE_ROOT])
    content = record.parent / "content.zip"
    os.utime(content, ns=(content.stat().st_atime_ns, content.stat().st_mtime_ns - 3600 * 10**9))
    date = content.stat().st_mtime_ns
    job = mover(record, host, check_source=False)  # so the first bytes counted are the copy's
    control.report.side_effect = lambda done, total=None: job.give_way() if done == len(CONTENT) else None
    with raises(JobPaused):
        job.run(control)
    (stopped,) = roots[DESTINATION_ROOT].rglob("content.zip")
    assert stopped.read_bytes() == CONTENT
    assert stopped.stat().st_mtime_ns != date
    control.report.side_effect = None
    job.go_on()

    (restored_from(job.capture_state(), host) if restart else job).run(control)

    assert (target_of(roots) / "content.zip").stat().st_mtime_ns == date
