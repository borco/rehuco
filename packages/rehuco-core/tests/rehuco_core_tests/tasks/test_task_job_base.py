"""Tests for the stop protocol written once -- the request slot, the checkpoint, and who may take a
stop back (#237).

These are the job's half of the contract, tested with no queue in sight: everything below is a direct
call, on one thread, because what is being pinned is the state machine rather than any interleaving.
The engine's use of it is :mod:`test_task_queue`.
"""

import pytest
from pytest import fixture, mark, raises
from rehuco_core import JobCanceled, JobControl, JobPaused, StopRequest, TaskJobBase

# region Sample classes


class CountingJob(TaskJobBase):
    """A job that counts its checkpoints, so a test can see how far it got before it unwound."""

    def __init__(self) -> None:
        super().__init__()
        self.label = "counting"
        self.reached = 0

    def run(self, control: JobControl) -> None:
        """Checkpoint three times, counting each one that returned.

        :param control: unused.
        """
        del control
        for _ in range(3):
            self.checkpoint()
            self.reached += 1


# not overriding ``run`` is the whole point of this fake -- it is what the NotImplementedError guards
# pylint: disable-next=abstract-method
class BareJob(TaskJobBase):
    """A job that implements nothing beyond the base -- what the ``NotImplementedError`` guards."""


class DetachedJob(CountingJob):
    """A job that stays past its point of no return once it says it is."""

    def __init__(self) -> None:
        super().__init__()
        self.detached = False

    @property
    def cancelable(self) -> bool:
        """Whether a cancel can still take anything back."""
        return super().cancelable and not self.detached


# endregion

# region Fixtures


@fixture(name="job")
def job_fixture() -> CountingJob:
    """A job with a clean request slot.

    :returns: the job under test.
    """
    return CountingJob()


# endregion

# region The request slot


def test_a_job_with_nothing_asked_of_it_runs_through(job: CountingJob) -> None:
    """A checkpoint costs nothing when nothing is pending, which is why it can be called often.

    **Test steps:**

    * run the job with no request against it
    * verify every checkpoint returned
    """
    job.run(NoControl())

    assert job.reached == 3


@mark.parametrize(
    ("ask", "expected"),
    [("pause", JobPaused), ("cancel", JobCanceled)],
)
def test_a_pending_request_unwinds_the_job_at_its_next_checkpoint(
    job: CountingJob, ask: str, expected: type[Exception]
) -> None:
    """Both stops leave by the same door, and differ only in which exception the engine reads.

    **Test steps:**

    * ask the job to stop, then run it
    * verify it raised the matching exception at the first checkpoint, having done nothing
    """
    getattr(job, ask)()

    with pytest.raises(expected):
        job.run(NoControl())

    assert job.reached == 0


def test_the_latest_instruction_replaces_the_one_before_it(job: CountingJob) -> None:
    """One slot, not two flags: *cancel and pause* is not a state a checkpoint could act on.

    **Test steps:**

    * ask for a cancel, then ask for a pause
    * run the job and verify it paused rather than canceled
    """
    job.cancel()
    job.pause()

    with pytest.raises(JobPaused):
        job.run(NoControl())


def test_a_request_survives_the_run_that_obeyed_it_until_something_clears_it(job: CountingJob) -> None:
    """The slot is not cleared on entry to ``run``, deliberately -- doing that discards a request made
    before the job first started, which is legal. Clearing is :meth:`resume`'s job, and the engine
    calls it on every job it puts back in line.

    **Test steps:**

    * pause the job and run it, so it unwinds with the request still set
    * run it again with nothing having cleared it
    * verify it stopped again at once, rather than silently forgetting what was asked
    """
    job.pause()
    with pytest.raises(JobPaused):
        job.run(NoControl())

    with pytest.raises(JobPaused):
        job.run(NoControl())

    assert job.reached == 0


# endregion

# region Taking a stop back


def test_a_request_nothing_has_looked_at_is_taken_back_cleanly(job: CountingJob) -> None:
    """The whole point of asking the job rather than guessing: it knows nothing has begun.

    **Test steps:**

    * ask the job to cancel, then tell it to carry on before it ever runs
    * verify it said the stop was taken back, and then ran through
    """
    job.cancel()

    assert job.resume()

    job.run(NoControl())
    assert job.reached == 3


def test_a_request_the_job_has_acted_on_cannot_be_taken_back(job: CountingJob) -> None:
    """Once the job has unwound, a resume is a re-entry rather than a retraction, and it says so.

    **Test steps:**

    * pause the job and run it so it acts on the request
    * tell it to carry on
    * verify it reported the stop as already under way
    """
    job.pause()
    with pytest.raises(JobPaused):
        job.run(NoControl())

    assert not job.resume()


def test_reading_the_request_is_an_acknowledgment(job: CountingJob) -> None:
    """A job that looks in order to tidy up has been told, and the engine can no longer promise that
    nothing has begun -- so looking costs the retraction.

    **Test steps:**

    * ask the job to cancel and read the pending request
    * verify it read back, and that a resume then reports it as under way
    """
    job.cancel()

    assert job.stop_requested is StopRequest.CANCEL

    assert not job.resume()


def test_reading_an_empty_request_acknowledges_nothing(job: CountingJob) -> None:
    """A job that polls and finds nothing has not been told anything, so it keeps its retraction.

    **Test steps:**

    * read the request with nothing pending
    * ask for a cancel and verify it can still be taken back cleanly
    """
    assert job.stop_requested is None

    job.cancel()

    assert job.resume()


def test_a_resume_clears_the_slot_even_when_it_is_too_late_to_help(job: CountingJob) -> None:
    """It is also how a stopped job is made ready to run again, so the clearing is unconditional and
    only the *answer* is about what already happened.

    **Test steps:**

    * pause the job, run it so it unwinds, then resume it
    * run it again and verify it went through rather than pausing at once
    """
    job.pause()
    with pytest.raises(JobPaused):
        job.run(NoControl())

    assert not job.resume()

    job.run(NoControl())
    assert job.reached == 3


def test_reset_drops_a_request_nobody_asked_of_the_retried_job(job: CountingJob) -> None:
    """A retried job inherits the work, never the instruction that stopped the last attempt.

    **Test steps:**

    * cancel the job and run it so it unwinds
    * reset it, then run it again
    * verify it ran through
    """
    job.cancel()
    with pytest.raises(JobCanceled):
        job.run(NoControl())

    job.reset()

    job.run(NoControl())
    assert job.reached == 3


# endregion

# region The point of no return


def test_a_cancel_is_refused_inside_a_step_no_cancel_can_undo_and_taken_after(job: CountingJob) -> None:
    """Inside the step a cancel is refused and nothing is recorded; once it is over the job is cancelable again.

    **Test steps:**

    * ask for a pause, take the step, and cancel inside it
    * check the cancel was refused and the pause still stands
    * cancel after the step and check it was taken
    """
    job.pause()

    with job.point_of_no_return(NoControl().changed):
        assert not job.cancelable
        assert job.cancel() is False

    with raises(JobPaused):
        job.checkpoint()
    assert job.cancelable
    assert job.cancel() is True


def test_the_engine_is_told_as_the_step_begins_and_as_it_ends(job: CountingJob) -> None:
    """Whether a cancel can take the job back changes on both sides of the step, so the engine is told each time,
    reading what the job says then (#769).

    **Test steps:**

    * take a step that fails, noting what the job says each time the engine is told
    * check it was told twice: not cancelable inside, cancelable after
    """
    told: list[bool] = []

    with raises(OSError), job.point_of_no_return(lambda: told.append(job.cancelable)):
        raise OSError("the original changed")

    assert told == [False, True]


def test_a_step_that_fails_leaves_the_job_cancelable(job: CountingJob) -> None:
    """A step that raised changed nothing for good, so a cancel is taken again.

    **Test steps:**

    * take the step and raise inside it
    * check a cancel is taken
    """
    with raises(OSError), job.point_of_no_return(NoControl().changed):
        raise OSError("the place is taken")

    assert job.cancel() is True


def test_a_cancel_already_asked_for_stops_the_step_before_it_begins(job: CountingJob) -> None:
    """A cancel taken before the step is obeyed there: the step never begins, and the cancel cannot be taken back.

    **Test steps:**

    * cancel, then take the step
    * check it raised before its body, and a resume says it came too late
    """
    job.cancel()
    begun: list[bool] = []

    with raises(JobCanceled), job.point_of_no_return(NoControl().changed):
        begun.append(True)

    assert not begun
    assert job.resume() is False


def test_a_cancel_taken_before_the_job_knew_it_was_past_the_point_is_passed_over() -> None:
    """A job past the point has nothing a cancel could undo, so its checkpoints go on over one it took earlier.

    **Test steps:**

    * cancel a job, then have it say it is past the point
    * check a checkpoint returns, and a pause is still obeyed
    """
    job = DetachedJob()
    assert job.cancel() is True
    job.detached = True

    job.checkpoint()

    job.pause()
    with raises(JobPaused):
        job.checkpoint()


# endregion

# region Giving way (#763)


@fixture(name="resuming")
def resuming_fixture() -> CountingJob:
    """A job that resumes where it stopped, so it can give way.

    :returns: the job.
    """
    job = CountingJob()
    job.resumes_where_it_stopped = True
    return job


def test_a_job_asked_to_give_way_unwinds_once_at_its_next_checkpoint(resuming: CountingJob) -> None:
    """Acting on the request uses it up, and it is no acknowledgment of a stop the user asked.

    **Test steps:**

    * ask a job that resumes to give way
    * verify its checkpoint raises a pause with no reason, then returns: the request is used up
    * verify a resume still says nothing had been acted on
    """
    resuming.give_way()

    with raises(JobPaused) as paused:
        resuming.checkpoint()

    assert paused.value.reason is None
    resuming.checkpoint()
    assert resuming.resume()


def test_a_job_that_cannot_give_way_now_passes_the_request_over_and_keeps_it(job: CountingJob) -> None:
    """A job that would start over is never stopped for another; one that resumes later acts on it then.

    **Test steps:**

    * ask a job that starts over to give way: verify its checkpoints return
    * let it say it can give way now: verify the next checkpoint unwinds
    """
    job.give_way()
    job.checkpoint()

    job.resumes_where_it_stopped = True

    with raises(JobPaused):
        job.checkpoint()


@mark.parametrize(("asked", "raised"), [(StopRequest.PAUSE, JobPaused), (StopRequest.CANCEL, JobCanceled)])
def test_what_the_user_asks_is_looked_at_first(
    resuming: CountingJob, asked: StopRequest, raised: type[Exception]
) -> None:
    """A pause or a cancel wins over giving way, and is acknowledged as the user's.

    **Test steps:**

    * ask a job to give way, then pause or cancel it
    * verify the checkpoint obeys the user, and a resume says it was too late
    """
    resuming.give_way()
    if asked is StopRequest.PAUSE:
        resuming.pause()
    else:
        resuming.cancel()

    with raises(raised):
        resuming.checkpoint()

    assert not resuming.resume()


@mark.parametrize("clear", ["go_on", "reset"])
def test_a_request_to_give_way_is_taken_back_by_go_on_and_by_reset(resuming: CountingJob, clear: str) -> None:
    """The engine takes the request back when the job it was for leaves the line, and a retry starts clean.

    **Test steps:**

    * ask a job to give way, then take it back by ``go_on`` or ``reset``
    * verify the job runs through
    """
    resuming.give_way()

    getattr(resuming, clear)()

    resuming.run(NoControl())
    assert resuming.reached == 3


# endregion

# region What a subclass owes


def test_a_job_that_supplies_no_work_refuses_rather_than_succeeds_at_nothing() -> None:
    """``run`` is the one thing the base cannot guess at, so it says so rather than pass silently --
    which would report ``done`` on a job that did nothing.

    **Test steps:**

    * build a job that implements nothing beyond the base
    * verify running it refuses
    """
    bare = BareJob()

    with pytest.raises(NotImplementedError):
        bare.run(NoControl())


def test_the_declarations_default_to_the_cautious_answers() -> None:
    """A job that says nothing is about no resource, leaves nothing behind, and promises no resumption.

    **Test steps:**

    * read the three declarations off a job that overrides none of them
    * verify the defaults
    """
    bare = BareJob()

    assert (bare.source, bare.safely_interruptible, bare.resumes_where_it_stopped) == (None, True, False)


# endregion


class NoControl:
    """A :class:`~rehuco_core.JobControl` that discards progress -- these tests are about stopping."""

    def report(self, done: int, total: int | None = None) -> None:
        """Discard a progress report."""
        del done, total

    def begin(self, step: str | None) -> None:
        """Ignore a step: these tests are not about one."""
        del step

    def pace(self, rate: float | None, remaining: float | None) -> None:
        """Ignore a speed: these tests are not about one."""
        del rate, remaining

    def capture(self) -> bool:
        """Ignore a state handed over: these tests are not about writing the queue down."""
        return True

    def changed(self) -> None:
        """Ignore a job's say changing: these tests are not about a row."""
