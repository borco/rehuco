"""Tests for a cancel racing a pause, a wait or a Resume of a running move, and for the row a failed step leaves
(#769): run through the real queue, each request landing at the moment a hook picks.

The fixtures and helpers of :mod:`test_move_record_job` and its siblings are imported by name.
"""

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock
from uuid import UUID

from pytest import fixture, mark, param
from pytest_mock import MockerFixture
from rehuco_core import (
    JobCanceled,
    JobControl,
    JobPaused,
    JobState,
    JobWaiting,
    MoveRecordJob,
    SourceChangedError,
    TaskQueue,
    VerifiedCopy,
)

from rehuco_core_tests.tasks.test_task_queue import RecordingListener, wait_for_state
from rehuco_core_tests.test_move_record_job import (  # noqa: F401  # pylint: disable=unused-import
    DESTINATION_ROOT,
    SOURCE_ROOT,
    fixture_host,
    fixture_roots,
    holds_nothing,
    make_record,
    mover,
    synchronous_threads,
)


@fixture(name="queue")
def fixture_queue() -> Iterator[TaskQueue]:
    """A queue, shut down when the test ends.

    :yields: the queue.
    """
    queue = TaskQueue()
    yield queue
    queue.shutdown()


@fixture(name="listener")
def fixture_listener(queue: TaskQueue) -> RecordingListener:
    """A listener on the queue, recording every row it is told of.

    :param queue: the queue.
    :returns: the listener.
    """
    listener = RecordingListener()
    queue.add_listener(listener)
    return listener


def paused_in_the_copy(queue: TaskQueue, host: MagicMock, mocker: MockerFixture) -> None:
    """Pause the move as its copy begins, so its run ends paused with the copy staged.

    :param queue: the queue, its one job the move.
    :param host: the host.
    :param mocker: pytest-mock fixture.
    """
    del host
    copy = VerifiedCopy.copy

    def pausing(self: VerifiedCopy, *arguments: Any, **options: Any) -> Any:
        """Ask for the pause, then copy."""
        queue.pause_job(queue.jobs()[0].serial)
        return copy(self, *arguments, **options)

    mocker.patch.object(VerifiedCopy, "copy", autospec=True, side_effect=pausing)


def waiting_for_a_save(queue: TaskQueue, host: MagicMock, mocker: MockerFixture) -> None:
    """Have a save of the record pending, so the move's run ends waiting with the copy staged and checked.

    :param queue: the queue.
    :param host: the host.
    :param mocker: pytest-mock fixture.
    """
    del queue, mocker
    host.save_pending.return_value = True


def stopped_at(job: MoveRecordJob, mocker: MockerFixture, ending: type[Exception], then: Callable[[], Any]) -> None:
    """Do something just as the move's run ends with ``ending``, after its own way out and before the queue writes the
    end down.

    :param job: the move.
    :param mocker: pytest-mock fixture.
    :param ending: how the run ends.
    :param then: what to do then.
    """
    run = job.run

    def running(control: JobControl) -> None:
        """Run the move, and act as it ends."""
        try:
            run(control)
        except ending:
            then()
            raise

    mocker.patch.object(job, "run", side_effect=running)


@mark.parametrize(
    ("stopping", "ending"),
    [param(paused_in_the_copy, JobPaused, id="paused"), param(waiting_for_a_save, JobWaiting, id="waiting")],
)
def test_a_cancel_landing_as_the_run_ends_paused_or_waiting_takes_the_copy_back(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    roots: dict[UUID, Path],
    host: MagicMock,
    queue: TaskQueue,
    listener: RecordingListener,
    mocker: MockerFixture,
    stopping: Callable[[TaskQueue, MagicMock, MockerFixture], None],
    ending: type[Exception],
) -> None:
    """A cancel coming after the run ended paused, or waiting, but before the queue wrote that down, cancels the row,
    and the copy is taken back and its place given back.

    **Test steps:**

    * run a move that ends paused in its copy, or waiting for a save, and cancel its row as its run ends
    * check the row is canceled, the destination holds nothing and the original is whole
    """
    synchronous_threads(mocker)
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    stopping(queue, host, mocker)
    stopped_at(job, mocker, ending, lambda: queue.cancel(queue.jobs()[0].serial))

    serial = queue.enqueue(job)

    assert wait_for_state(listener, serial, JobState.CANCELED)
    assert holds_nothing(roots[DESTINATION_ROOT])
    assert record.is_file()


def test_a_resume_landing_as_a_cancel_unwinds_takes_the_copy_back(
    roots: dict[UUID, Path], host: MagicMock, queue: TaskQueue, listener: RecordingListener, mocker: MockerFixture
) -> None:
    """A Resume coming after the run obeyed its cancel is too late: the row ends canceled, and the copy is taken back
    and its place given back.

    **Test steps:**

    * cancel a move's row as its copy begins, and resume the row as the run raises the cancel
    * check the Resume was refused, the row is canceled, the destination holds nothing and the original is whole
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    copy, checkpoint, resumed = VerifiedCopy.copy, job.checkpoint, list[bool]()

    def canceling(self: VerifiedCopy, *arguments: Any, **options: Any) -> Any:
        """Cancel the row, then copy."""
        queue.cancel(queue.jobs()[0].serial)
        return copy(self, *arguments, **options)

    def resuming() -> None:
        """Yield, and resume the row as the cancel is obeyed."""
        try:
            checkpoint()
        except JobCanceled:
            resumed.append(queue.resume_job(queue.jobs()[0].serial))
            raise

    mocker.patch.object(VerifiedCopy, "copy", autospec=True, side_effect=canceling)
    mocker.patch.object(job, "checkpoint", side_effect=resuming)

    serial = queue.enqueue(job)

    assert wait_for_state(listener, serial, JobState.CANCELED)
    assert resumed == [False]
    assert holds_nothing(roots[DESTINATION_ROOT])
    assert record.is_file()


def test_a_row_told_of_inside_a_failed_step_offers_cancel_again(
    roots: dict[UUID, Path], host: MagicMock, queue: TaskQueue, listener: RecordingListener, mocker: MockerFixture
) -> None:
    """A row the queue told of inside the step says the move cannot be canceled; once the step failed on an original
    that changed, the last row says it can, as the move does, while the original is compared again.

    **Test steps:**

    * pause and resume a move's row inside its step, then have the step find the original changed
    * as the original is compared again, check the last row told of agrees with the move, and says cancelable
    * check the move ends done
    """
    record = make_record(roots[SOURCE_ROOT])
    job = mover(record, host)
    inside: list[bool] = []
    again: list[tuple[bool, bool]] = []

    def changed(*_: Any, **__: Any) -> None:
        """Have the row told of inside the step, then fail the step, once."""
        if not inside:
            serial = queue.jobs()[0].serial
            queue.pause_job(serial)
            queue.resume_job(serial)
            inside.append(listener.updated[-1].cancelable)
            raise SourceChangedError("changed")

    reconcile = VerifiedCopy.reconcile

    def comparing(*arguments: Any, **options: Any) -> Any:
        """Note the last row told of, when the original is compared again."""
        if inside:
            again.append((listener.updated[-1].cancelable, job.cancelable))
        return reconcile(*arguments, **options)

    mocker.patch.object(VerifiedCopy, "check_unchanged", side_effect=changed)
    mocker.patch.object(VerifiedCopy, "reconcile", autospec=True, side_effect=comparing)

    serial = queue.enqueue(job)

    assert wait_for_state(listener, serial, JobState.DONE)
    assert inside == [False]
    assert again == [(True, True)]
