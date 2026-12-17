"""Tests for a move giving way to a job of priority 0 (#763, [[appendices.task-queue#priority]]): only while a copy
copies its files; every other step runs to its end, since a check stopped would start over.

The fixtures and helpers of :mod:`test_move_record_job` are imported by name.
"""

from pathlib import Path
from unittest.mock import MagicMock
from uuid import UUID

from pytest import mark, raises
from rehuco_core import JobPaused, MoveMode, MovePhase, MoveProgressStep

from rehuco_core_tests.test_move_record_job import (  # noqa: F401  # pylint: disable=unused-import
    CONTENT,
    DESTINATION_ROOT,
    SOURCE_ROOT,
    fixture_control,
    fixture_host,
    fixture_roots,
    make_record,
    mover,
    target_of,
)
from rehuco_core_tests.test_move_record_job_cancelable import steps_of


@mark.parametrize(
    ("mode", "phase", "gives_way"),
    [
        (MoveMode.COPY, MovePhase.SOURCE, False),
        (MoveMode.COPY, MovePhase.MOVE, True),
        (MoveMode.COPY, MovePhase.TARGET, False),
        (MoveMode.COPY, MovePhase.FINISH, False),
        (MoveMode.COPY, MovePhase.CLEANUP, False),
        (MoveMode.COPY, MovePhase.SPLIT, False),
        (MoveMode.RENAME, MovePhase.MOVE, False),
        (MoveMode.RENAME, MovePhase.TARGET, False),
    ],
)
def test_a_move_gives_way_only_while_a_copy_copies(
    roots: dict[UUID, Path], host: MagicMock, mode: MoveMode, phase: MovePhase, gives_way: bool
) -> None:
    """The table of [[appendices.task-queue#priority]]: the copy step, and nothing else; a rename never.

    **Test steps:**

    * put a move in each phase, as a copy and as a rename
    * check whether it says it can give way
    """
    job = mover(make_record(roots[SOURCE_ROOT]), host, mode=mode)
    job.phase = phase

    assert job.can_give_way is gives_way


def test_a_move_asked_during_the_check_of_the_original_finishes_it_and_gives_way_before_the_first_file(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """The check of the original runs to its end; the copy then stops before it copies anything, and goes on after.

    **Test steps:**

    * ask a copy that checks its original to give way, then run it
    * check it stopped in the copy step, the check behind it, with no content copied
    * run it again: check the record moved
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    job.give_way()

    with raises(JobPaused):
        job.run(control)

    assert job.phase is MovePhase.MOVE
    assert steps_of(control) == [MoveProgressStep.CHECKING_ORIGINAL, MoveProgressStep.COPYING]
    assert not list(roots[DESTINATION_ROOT].rglob("content.zip"))
    job.run(control)
    assert not record.parent.exists()
    assert (target_of(roots) / "content.zip").read_bytes() == CONTENT


def test_a_move_asked_while_it_checks_its_copy_runs_to_its_end(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock
) -> None:
    """A check stopped would start over, so a move asked to give way while it checks its copy finishes instead.

    **Test steps:**

    * ask a copy to give way as it begins to check its copy
    * check it ran to its end
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    control.begin.side_effect = lambda step: job.give_way() if step is MoveProgressStep.CHECKING_COPY else None

    job.run(control)

    assert job.phase is MovePhase.DONE
    assert (target_of(roots) / "content.zip").read_bytes() == CONTENT
