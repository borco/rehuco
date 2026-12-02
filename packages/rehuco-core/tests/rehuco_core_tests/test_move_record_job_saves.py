"""Tests for a move's last step against a save of its record (#635): the step runs on the move's own thread, so a save
can be queued after the move asked whether one was on its way.

Split from :mod:`test_move_record_job`, whose fixtures and helpers are imported by name.
"""

from contextlib import AbstractContextManager
from pathlib import Path
from threading import Event, Thread, current_thread
from typing import Final
from unittest.mock import MagicMock
from uuid import UUID

from pytest_mock import MockerFixture
from rehuco_core import MovePhase, Relocation, RenameCoordinator, SaveRecordJob, SourceListing, VerifiedCopy

from rehuco_core_tests.access.test_records import on_disk, tutorial_data, write_record
from rehuco_core_tests.concurrency import SETTLE
from rehuco_core_tests.test_move_record_job import (  # noqa: F401  # pylint: disable=unused-import
    SOURCE_ROOT,
    fixture_control,
    fixture_host,
    fixture_roots,
    make_record,
    mover,
    target_of,
)
from rehuco_core_tests.test_save_record_job import snapshot


class LateSave:
    """A save of an edit to a record, queued just after a move asked whether one was on its way, and held so it asks to
    hold the rename barrier only once the move's last step has raised it.

    :param record: the record.
    :param coordinator: the barrier the move and the save share.
    """

    def __init__(self, record: Path, coordinator: RenameCoordinator) -> None:
        self.job: Final = SaveRecordJob(snapshot(record, description="edited"), coordinator=coordinator)
        self.thread: Final = Thread(target=self.job.write, daemon=True)
        self.__holding: Final = coordinator.holding
        self.__detach: Final = VerifiedCopy.detach_source
        self.__barrier_up: Final = Event()
        self.__asked: Final = Event()

    def queue(self, _record: Path) -> bool:
        """Answer the move that no save is on its way, and queue one.

        :returns: ``False``.
        """
        self.thread.start()
        return False

    def holding(self) -> AbstractContextManager[None]:
        """For the save: wait for the barrier, say it asked to hold, then hold. The move's own reads just hold.

        :returns: the barrier's hold.
        """
        if current_thread() is self.thread:
            assert self.__barrier_up.wait(SETTLE)
            self.__asked.set()
        return self.__holding()

    def detach(self, copy: VerifiedCopy, listing: SourceListing) -> Relocation:
        """Let the save ask to hold, then detach the original.

        :param copy: the move's copy.
        :param listing: the original as reconciled.
        :returns: what moved.
        """
        self.__barrier_up.set()
        assert self.__asked.wait(SETTLE)
        return self.__detach(copy, listing)


def test_a_save_queued_between_the_check_and_the_removal_lands_at_the_copy(
    roots: dict[UUID, Path], host: MagicMock, control: MagicMock, mocker: MockerFixture
) -> None:
    """A save queued once the move found none on its way waits for the step at the rename barrier, then writes where
    the record went: the copy (#635).

    **Test steps:**

    * make a record, and have the host queue a save of an edit to it on another thread as it answers *no save*
    * hold the save until the barrier is up, and the step until the save has asked to hold
    * move the record
    * verify the move finished, the copy holds the edit, and the original's folder is gone
    """
    record = make_record(roots[SOURCE_ROOT])
    write_record(record, tutorial_data())
    coordinator = RenameCoordinator()
    save = LateSave(record, coordinator)
    host.save_pending.side_effect = save.queue
    mocker.patch.object(coordinator, "holding", side_effect=save.holding)
    mocker.patch.object(VerifiedCopy, "detach_source", autospec=True, side_effect=save.detach)
    job = mover(record, host, coordinator=coordinator)

    job.run(control)
    save.thread.join(SETTLE)

    assert job.phase is MovePhase.DONE
    assert not save.thread.is_alive()
    assert save.job.result is not None
    assert on_disk(target_of(roots) / "info.rehu")["core"]["description"] == "edited"
    assert not record.parent.exists()
