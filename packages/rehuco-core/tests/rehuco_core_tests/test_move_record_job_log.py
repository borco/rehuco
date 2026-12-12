"""Tests for what a record's move says in the log as each of its steps ends (#713).

Split from :mod:`test_move_record_job`, whose fixtures and helpers are imported by name.
"""

import logging
from pathlib import Path
from typing import Final
from unittest.mock import MagicMock
from uuid import UUID

from pytest import LogCaptureFixture, mark, raises
from pytest_mock import MockerFixture
from rehuco_core import (
    DEFAULT_TEMPORARY_FOLDER,
    JobCanceled,
    JobPaused,
    Leftover,
    LeftoversRemoved,
    MoveMode,
    MovePhase,
)
from rehuco_core.move_step_log import (
    MAX_NAMED_LEFTOVERS,
    MoveStepLog,
    counted,
    leftover_counts,
    leftovers_text,
    size_text,
)

from rehuco_core_tests.test_move_record_job import (  # noqa: F401  # pylint: disable=unused-import
    DESTINATION_ROOT,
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
    target_of,
)

LABEL: Final = "Move - Intro"
"""What the job of a record made by :func:`make_record` is called."""


def said(caplog: LogCaptureFixture, label: str = LABEL) -> list[str]:
    """What the move said, each line without its label.

    :param caplog: pytest's log capture, at INFO.
    :param label: the move's.
    :returns: the lines, in the order they were written.
    """
    prefix = f"{label}: "
    return [
        record.getMessage().removeprefix(prefix)
        for record in caplog.records
        if record.name == MODULE and record.getMessage().startswith(prefix)
    ]


def size_of(folder: Path) -> int:
    """The size of what a folder holds.

    :param folder: the folder.
    :returns: the bytes its files hold, at any depth.
    """
    return sum(path.stat().st_size for path in folder.rglob("*") if path.is_file())


# region the lines of a copy
def test_a_copy_says_each_of_its_steps(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, caplog: LogCaptureFixture
) -> None:
    """A copy that goes well writes one line a step, in order, with the counts and the places.

    **Test steps:**

    * move a folder record of one content file across roots, checking the original first
    * check the lines: verified before, copied, the files no checksum covers compared, verified after, removed
    """
    record = make_record(roots[SOURCE_ROOT])
    original = record.parent.parent
    job = mover(record, host)

    with caplog.at_level(logging.INFO):
        job.run(control)

    target = target_of(roots)
    lines = said(caplog)
    staged = roots[DESTINATION_ROOT] / DEFAULT_TEMPORARY_FOLDER / f"{NEW_NAME}_"
    assert lines[1].startswith(f"copied 4 files ({size_of(target)} bytes) to {staged}")  # its staged folder (#737)
    lines[1] = "copied"
    assert lines == [
        "verified the checksums of 1 file before copying: 1 matched",
        "copied",
        "verified the checksums of 1 file after copying: 1 matched",
        "compared 2 files no checksum covers, byte for byte: info00.jpg, info.rehu",
        f"removed 4 files and 1 folder from {original}",
    ]


def test_a_resumed_copy_says_what_an_earlier_run_had_written(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, caplog: LogCaptureFixture
) -> None:
    """The copy line counts what the run wrote and, apart, what a run before it had.

    **Test steps:**

    * pause a move that skips its original's check, once its first file was written
    * restore it into a new job and run that
    * check the second run says it goes on from its move phase, and its copy line counts one file as already
      there
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host, check_source=False)
    control.report.side_effect = lambda done, total=None: job.pause() if done >= len(b"content bytes") else None
    with raises(JobPaused):
        job.run(control)
    control.report.side_effect = None
    restored = mover(None, host)
    restored.restore_state(job.capture_state())

    with caplog.at_level(logging.INFO):
        restored.run(control)

    assert said(caplog)[0] == "going on from its move phase"
    copied = [line for line in said(caplog) if line.startswith("copied")]
    assert len(copied) == 1 and copied[0].endswith("; 1 file already there from an earlier run")
    assert copied[0].startswith("copied 3 files (")


def test_a_move_with_no_check_before_says_none(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, caplog: LogCaptureFixture
) -> None:
    """A step that did not run says nothing: no verify line before a copy whose setting is off.

    **Test steps:**

    * move a record whose original is complete, with the check of the original off
    * check no line says the original was verified, and the copy was verified
    """
    record = make_record(roots[SOURCE_ROOT])

    with caplog.at_level(logging.INFO):
        mover(record, host, check_source=False).run(control)

    lines = said(caplog)
    assert not any("before copying" in line for line in lines)
    assert any("after copying" in line for line in lines)


def test_a_canceled_copy_says_it_took_the_copy_back(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, caplog: LogCaptureFixture
) -> None:
    """A copy taken back on a cancel says what it removed and from where.

    **Test steps:**

    * cancel a move once its copy has reported progress
    * check the lines say it was canceled, then that the copy was taken back, counting the files it had written --
      its folders are its reservation's (#744) -- and that the reservation was given back
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host, check_source=False)
    control.report.side_effect = lambda done, total=None: job.cancel() if done else None

    with caplog.at_level(logging.INFO), raises(JobCanceled):
        job.run(control)

    canceled, last = said(caplog)
    assert canceled == "canceled"
    assert last.startswith("took back the copy: 1 file and 0 folders of it from ")
    assert f"of it from {roots[DESTINATION_ROOT] / DEFAULT_TEMPORARY_FOLDER / NEW_NAME}_" in last  # staged (#737)
    assert f"{LABEL}: gave back its reservation of {roots[DESTINATION_ROOT] / 'Smith' / '2024'}" in caplog.text
    assert holds_nothing(roots[DESTINATION_ROOT])


def test_a_cancel_keeping_the_copy_says_where_it_stays_and_a_retry_says_it_starts_over(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, caplog: LogCaptureFixture
) -> None:
    """A cancel asked to keep the copy says where it is; the retry says it starts over with it.

    **Test steps:**

    * ask a copy to keep its partial copy, and cancel it once it reported progress
    * check the one line says it was canceled and names the kept copy
    * reset the job, as a retry does, and run it: its first line says it starts over with one file kept
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host, check_source=False)
    job.keep_partial(True)
    control.report.side_effect = lambda done, total=None: job.cancel() if done else None

    with caplog.at_level(logging.INFO), raises(JobCanceled):
        job.run(control)

    assert said(caplog) == [f"canceled; the copy in {staged_of(roots)} was kept"]
    caplog.clear()
    control.report.side_effect = None
    job.reset()

    with caplog.at_level(logging.INFO):
        job.run(control)

    assert said(caplog)[0] == "starting over with 1 file of an earlier copy kept, each checked again"


def test_a_move_that_leaves_many_items_says_how_many_not_each(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """The outcome of a move that left a great many items stays short, naming only the first few (#708).

    **Test steps:**

    * make the cleanup leave two hundred files and eighteen folders of the record's folder, and move a record
    * check the outcome is not clean, counts them by kind and reason, names three from the folder the record was in,
      and holds none of the others
    """
    record = make_record(roots[SOURCE_ROOT])
    left = [
        Leftover(str(record.parent / f"file{index:03}.bin"), "Access is denied", folder=False) for index in range(200)
    ]
    left += [
        Leftover(str(record.parent / f"folder{index:02}"), "The directory is not empty", folder=True)
        for index in range(18)
    ]
    mocker.patch(f"{MODULE}.remove_leftovers", return_value=LeftoversRemoved(0, 0, left))
    job = mover(record, host)

    job.run(control)

    assert job.outcome is not None and not job.outcome.clean
    assert job.outcome.summary.startswith(
        f"Moved to {target_of(roots).parent}; 200 files and 18 folders of the original could not be removed "
        "(Access is denied: 200; The directory is not empty: 18), the first: "
        + ", ".join(str(Path(record.parent.name) / f"file{index:03}.bin") for index in range(3))
        + ". The log names each."
    )
    assert str(record.parent) not in job.outcome.summary
    assert "file003.bin" not in job.outcome.summary
    assert len(job.outcome.summary) < 400


def test_a_move_that_leaves_part_of_its_original_says_so(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, caplog: LogCaptureFixture, mocker: MockerFixture
) -> None:
    """The removal line is written whatever happened, with what stayed.

    **Test steps:**

    * make the cleanup remove three files and one folder and leave one file and one folder, and move a record
    * check the removal line counts them and says one file and one folder could not be removed
    """
    record = make_record(roots[SOURCE_ROOT])
    mocker.patch(
        f"{MODULE}.remove_leftovers",
        return_value=LeftoversRemoved(
            3,
            1,
            [Leftover("kept.txt", "Access is denied", folder=False), Leftover("kept", "Access is denied", folder=True)],
        ),
    )

    with caplog.at_level(logging.INFO):
        mover(record, host).run(control)

    assert said(caplog)[-1] == (
        f"removed 3 files and 1 folder from {record.parent.parent}; 1 file and 1 folder could not be removed"
    )


# endregion


# region the lines of a rename
def test_a_verified_rename_says_its_checks_and_its_places(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, caplog: LogCaptureFixture
) -> None:
    """A rename says so in one line with its two places, and its checks when the setting asks for them.

    **Test steps:**

    * move a folder record as a rename, verifying on
    * check the lines: verified before renaming, renamed from the old folder to the new, verified after renaming
    """
    record = make_record(roots[SOURCE_ROOT])
    old = record.parent

    with caplog.at_level(logging.INFO):
        mover(record, host, mode=MoveMode.RENAME, check_renamed=True).run(control)

    assert said(caplog) == [
        "verified the checksums of 1 file before renaming: 1 matched",
        f"renamed {old} to {target_of(roots)}",
        "verified the checksums of 1 file after renaming: 1 matched",
    ]


def test_an_unverified_rename_says_only_the_rename(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, caplog: LogCaptureFixture
) -> None:
    """With its setting off a rename reads nothing, and says only that it was done.

    **Test steps:**

    * move a folder record as a rename, verifying off
    * check there is one line, the rename's
    """
    record = make_record(roots[SOURCE_ROOT])
    old = record.parent

    with caplog.at_level(logging.INFO):
        job = mover(record, host, mode=MoveMode.RENAME)
        job.run(control)

    assert said(caplog) == [f"renamed {old} to {target_of(roots)}"]
    assert job.phase is MovePhase.DONE


def test_a_file_record_rename_names_its_files(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, caplog: LogCaptureFixture
) -> None:
    """A rename of a file record says which ``.rehu`` went where.

    **Test steps:**

    * move a file record as a rename
    * check the line names the old ``.rehu`` and the new one
    """
    folder = roots[SOURCE_ROOT] / "Old"
    folder.mkdir(parents=True)
    record = folder / "Intro.rehu"
    record.write_text("{}")

    job = mover(record, host, mode=MoveMode.RENAME)

    with caplog.at_level(logging.INFO):
        job.run(control)

    destination = target_of(roots).parent
    assert said(caplog, job.label) == [f"renamed {record} to {destination / 'Intro [2024].rehu'}"]


# endregion


def test_nothing_compared_says_nothing(caplog: LogCaptureFixture) -> None:
    """A step that compared no file writes no line.

    **Test steps:**

    * say that no files were compared
    * check nothing was logged
    """
    with caplog.at_level(logging.INFO):
        MoveStepLog(logging.getLogger(MODULE), lambda: LABEL).compared([])

    assert not caplog.records


# region the words
@mark.parametrize(
    ("count", "text"),
    [(0, "0 files"), (1, "1 file"), (2, "2 files")],
)
def test_a_count_agrees_with_its_noun(count: int, text: str) -> None:
    """A count and its noun are plural except for one.

    **Test steps:**

    * count zero, one and two files
    * check each reads right
    """
    assert counted(count, "file") == text


@mark.parametrize(
    ("size", "text"),
    [
        (0, "0 bytes"),
        (1023, "1023 bytes"),
        (1024, "1.0 KiB"),
        (1536, "1.5 KiB"),
        (5 * 1024**3, "5.0 GiB"),
        (3 * 1024**5, "3072.0 TiB"),
    ],
)
def test_a_size_reads_in_the_largest_unit_above_one(size: int, text: str) -> None:
    """A size is named in the unit that keeps it above one, up to tebibytes.

    **Test steps:**

    * name sizes at and around each unit's edge
    * check each reads right
    """
    assert size_text(size) == text


# endregion


# region the leftovers


HELD: Final = Path("roots") / "held"
"""The folder the leftovers' record was in."""


def leftovers(files: int, folders: int = 0) -> list[Leftover]:
    """Items that stayed.

    :param files: how many files.
    :param folders: how many folders.
    :returns: the files, then the folders, each in :data:`HELD` and refused for its kind's reason.
    """
    return [Leftover(str(HELD / f"f{index}"), "Access is denied", folder=False) for index in range(files)] + [
        Leftover(str(HELD / f"d{index}"), "The directory is not empty", folder=True) for index in range(folders)
    ]


@mark.parametrize(
    ("files", "folders", "text"),
    [
        (1, 0, "1 file"),
        (0, 1, "1 folder"),
        (2, 1, "2 files and 1 folder"),
        (214, 18, "214 files and 18 folders"),
    ],
)
def test_leftovers_are_counted_by_kind(files: int, folders: int, text: str) -> None:
    """Files and folders that stayed are counted apart, a kind with none left out.

    **Test steps:**

    * count leftovers of each mix
    * check each reads right
    """
    assert leftover_counts(leftovers(files, folders)) == text


def test_a_few_leftovers_are_each_named_with_their_reason() -> None:
    """Up to the cap, every item is named, from the folder the record was in.

    **Test steps:**

    * word as many leftovers as the cap allows
    * check each is named with its reason
    """
    assert leftovers_text(leftovers(MAX_NAMED_LEFTOVERS), str(HELD)) == (
        "could not remove from the original: f0 (Access is denied); f1 (Access is denied); f2 (Access is denied)"
    )


def test_more_leftovers_than_the_cap_are_counted_by_reason_and_the_first_named() -> None:
    """One over the cap, the text counts instead of naming each.

    **Test steps:**

    * word the cap's worth of files and one folder
    * check the counts, the reasons, the first names and the pointer to the log
    """
    assert leftovers_text(leftovers(MAX_NAMED_LEFTOVERS, 1), str(HELD)) == (
        "3 files and 1 folder of the original could not be removed "
        "(Access is denied: 3; The directory is not empty: 1), the first: f0, f1, f2. The log names each."
    )


def test_a_leftover_is_named_from_the_folder_holding_it() -> None:
    """An item's path is read from the folder down, its folders kept.

    **Test steps:**

    * name an item two folders below a folder
    * check the path starts below the folder
    """
    item = Leftover(str(HELD / "Intro" / "sub" / "part.bin"), "Access is denied", folder=False)

    assert item.within(str(HELD)) == str(Path("Intro") / "sub" / "part.bin")


def test_a_leftover_outside_the_folder_keeps_its_whole_path() -> None:
    """An item the folder does not hold is named whole, never guessed at.

    **Test steps:**

    * name an item from a folder beside its own
    * check its whole path is kept
    """
    item = Leftover(str(HELD / "part.bin"), "Access is denied", folder=False)

    assert item.within(str(HELD.parent / "other")) == item.path


# endregion
