"""Tests for MoveLandings: a record's move ending is announced app-wide, with no document open (#633).

The queue is a ``Mock(spec=TaskQueue)`` and the announcements a ``Mock(spec=ResourceEvents)``: what the engine tells
its listeners and when is its own tests' subject, and so is where an announcement goes. A test plays the engine,
calling the listener as it would, and the job behind a row is a ``Mock(spec=MoveRecordJob)`` saying where its record
is now.
"""

from pathlib import Path
from typing import Final, cast
from unittest.mock import Mock

from PySide6.QtWidgets import QApplication
from pytest import fixture, mark
from rehuco_agent.documents.move_landings import MoveLandings
from rehuco_agent.resource_events import ResourceEvents
from rehuco_core import FINISHED_JOB_STATES, RECORD_MOVE_KIND, JobState, JobStatus, MoveRecordJob, TaskJob, TaskQueue
from rehuco_core.access import ResourceKey

SERIAL: Final = 7
"""The move's serial."""

LEFT: Final = Path(Path.cwd().anchor) / "inbox" / "Foo" / "Foo.rehu"
"""Where the record was, which the queue's row may still name."""

NOW: Final = Path(Path.cwd().anchor) / "archive" / "Foo" / "Foo.rehu"
"""Where the record is, as its job says."""


def row(state: JobState, *, kind: str | None = RECORD_MOVE_KIND, clean: bool = True) -> JobStatus:
    """A row in ``state``, naming the place the record left.

    :param state: its state.
    :param kind: its persistable kind.
    :param clean: whether its outcome left nothing to act on.
    :returns: the status.
    """
    return JobStatus(SERIAL, "Move", state, kind=kind, source=LEFT, clean=clean)


@fixture(name="queue")
def fixture_queue() -> Mock:
    """A mocked queue whose one job is a move saying its record is at :data:`NOW`.

    :returns: the queue.
    """
    built = Mock(spec=TaskQueue)
    job = Mock(spec=MoveRecordJob)
    job.source = NOW
    built.job.return_value = job
    return built


@fixture(name="events")
def fixture_events() -> Mock:
    """The mocked announcements.

    :returns: the events.
    """
    return Mock(spec=ResourceEvents)


@fixture(name="landings")
def fixture_landings(queue: Mock, events: Mock, qapp: QApplication) -> MoveLandings:
    """The object under test, listening to ``queue``.

    :param queue: the mocked queue.
    :param events: the mocked announcements.
    :param qapp: the application the queued wake-up needs.
    :returns: the landings.
    """
    del qapp
    return MoveLandings(cast(TaskQueue, queue), cast(ResourceEvents, events))


def test_it_listens_to_the_queue_until_detached(queue: Mock, landings: MoveLandings) -> None:
    """It attaches itself as a listener, and detaching takes it back.

    **Test steps:**

    * build it over a queue, and verify it was added as a listener
    * detach it, and verify it was removed
    """
    queue.add_listener.assert_called_once_with(landings)

    landings.detach()

    queue.remove_listener.assert_called_once_with(landings)


@mark.parametrize("clean", [True, False])
def test_a_move_that_lands_is_announced_where_its_job_says_it_is(
    queue: Mock, events: Mock, landings: MoveLandings, qapp: QApplication, clean: bool
) -> None:
    """A move that is done is announced as accessed, clean or leaving part of its original behind, at the place its
    job names now rather than the one its row still holds; while it is unfinished nothing is.

    **Test steps:**

    * enqueue a move and run it, and verify nothing was announced
    * finish it as done, its row still naming the place it left, and let the GUI thread hear of it
    * verify the record was announced once, at the place the job names
    """
    landings.job_enqueued(row(JobState.QUEUED), 0)
    landings.job_updated(row(JobState.RUNNING))
    qapp.sendPostedEvents()
    events.announce_accessed.assert_not_called()

    landings.job_updated(row(JobState.DONE, clean=clean))
    qapp.sendPostedEvents()

    queue.job.assert_called_once_with(SERIAL)
    events.announce_accessed.assert_called_once_with((ResourceKey(NOW),))


@mark.parametrize("state", [JobState.FAILED, JobState.CANCELED])
def test_a_move_that_ended_badly_is_announced_too(
    events: Mock, landings: MoveLandings, qapp: QApplication, state: JobState
) -> None:
    """A failed or canceled move may have moved its record all the same -- a rename whose check refused, a cleanup
    that failed -- so its record is announced where the job says it is.

    **Test steps:**

    * finish a move as failed, or canceled
    * verify the record was announced at the place the job names
    """
    landings.job_updated(row(state))
    qapp.sendPostedEvents()

    events.announce_accessed.assert_called_once_with((ResourceKey(NOW),))


@mark.parametrize("state", [state for state in JobState if state not in FINISHED_JOB_STATES])
def test_an_unfinished_move_is_not_announced(
    events: Mock, landings: MoveLandings, qapp: QApplication, state: JobState
) -> None:
    """A move still queued, running, paused or waiting has not ended.

    **Test steps:**

    * report a move in each unfinished state
    * verify nothing was announced
    """
    landings.job_updated(row(state))
    qapp.sendPostedEvents()

    events.announce_accessed.assert_not_called()


def test_a_job_that_is_not_a_move_is_not_announced(events: Mock, landings: MoveLandings, qapp: QApplication) -> None:
    """Only a record's move is announced, however another job finished.

    **Test steps:**

    * finish a job of another kind as done
    * verify nothing was announced
    """
    landings.job_updated(row(JobState.DONE, kind="checksum-verify"))
    qapp.sendPostedEvents()

    events.announce_accessed.assert_not_called()


@mark.parametrize("job", [None, Mock(spec=TaskJob), Mock(spec=MoveRecordJob, source=None)])
def test_a_move_with_no_place_to_name_is_passed_over(
    queue: Mock, events: Mock, landings: MoveLandings, qapp: QApplication, job: Mock | None
) -> None:
    """A row cleared before the GUI thread heard of its end, one whose job is not a move, and a move that cannot say
    where its record is, announce nothing.

    **Test steps:**

    * have the queue answer no job, another kind of job, or a move with no place, for the serial
    * finish a move as done
    * verify nothing was announced
    """
    queue.job.return_value = job

    landings.job_updated(row(JobState.DONE))
    qapp.sendPostedEvents()

    events.announce_accessed.assert_not_called()


def test_the_other_listener_calls_are_not_news(events: Mock, landings: MoveLandings, qapp: QApplication) -> None:
    """A row enqueued, a reorder, a removal and a pause of the queue announce nothing.

    **Test steps:**

    * report a done move enqueued, a reorder, a removal and the queue paused
    * verify nothing was announced
    """
    landings.job_enqueued(row(JobState.DONE), 0)
    landings.jobs_reordered([SERIAL])
    landings.jobs_removed([SERIAL])
    landings.queue_paused_changed(True)
    qapp.sendPostedEvents()

    events.announce_accessed.assert_not_called()
