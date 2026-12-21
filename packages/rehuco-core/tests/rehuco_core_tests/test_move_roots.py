"""Tests for what a changed or removed root means for a move (#772): offered at the root it goes to while nothing was
copied, and gone on with otherwise. The real job, driven as :mod:`test_move_record_job_partial` drives it."""

from pathlib import Path
from unittest.mock import MagicMock
from uuid import UUID

from rehuco_core import JobRoot, MoveRecordJob, RootChange, RootedTaskJob

from .test_move_record_job import (  # noqa: F401  # pylint: disable=unused-import
    DESTINATION_ROOT,
    SOURCE_ROOT,
    fixture_control,
    fixture_host,
    fixture_roots,
    make_record,
    mover,
)
from .test_move_record_job_partial import paused_copy

SOURCE_GOES_ON = JobRoot(SOURCE_ROOT, RootChange.CONTINUE)


def test_a_move_that_did_nothing_yet_is_offered_at_the_root_it_goes_to(
    roots: dict[UUID, Path], host: MagicMock
) -> None:
    """It stays unless it is chosen to go, and only while it does not run; the root it leaves offers nothing.

    **Test steps:**

    * make a move that was not started
    * verify what it says of each root, and that a move of nothing names none
    """
    job = mover(make_record(roots[SOURCE_ROOT]), host)

    assert isinstance(job, RootedTaskJob)
    assert job.roots == (JobRoot(DESTINATION_ROOT, RootChange.KEEP, until_started=True), SOURCE_GOES_ON)
    assert not MoveRecordJob().roots


def test_a_restored_move_names_the_roots_it_was_queued_with(roots: dict[UUID, Path], host: MagicMock) -> None:
    """The roots come back by identity, so a move from before a restart is found by the root all the same.

    **Test steps:**

    * restore a move from another's captured state
    * verify it says the same of the same roots
    """
    job = mover(make_record(roots[SOURCE_ROOT]), host)
    restored = MoveRecordJob(host=host)

    restored.restore_state(job.capture_state())

    assert restored.roots == job.roots


def test_a_move_with_a_partial_copy_goes_on(roots: dict[UUID, Path], host: MagicMock, control: MagicMock) -> None:
    """Paused part-way, it has files staged: no change of a root takes it off the queue.

    **Test steps:**

    * pause a copy part-way and verify it goes on at both ends
    """
    job = paused_copy(make_record(roots[SOURCE_ROOT]), host, control)

    assert job.partial is not None
    assert [root.change for root in job.roots] == [RootChange.CONTINUE, RootChange.CONTINUE]
