"""What can be done to the rows of the task queue, one rule for the Tasks dock's controls and for a job's menu shown
elsewhere (#741, [[appendices.task-queue#dock]]).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Self

from rehuco_core import FINISHED_JOB_STATES, JobState, JobStatus

from .task_row_delegate import UNCLEAN_DONE, TaskRowKey, status_key
from .task_rows_filter import is_pending_save

RETRIABLE_KEYS: Final[frozenset[TaskRowKey]] = frozenset({JobState.FAILED, JobState.CANCELED, UNCLEAN_DONE})
"""The rows Retry is offered on -- a finished job that can be run again.

A clean ``DONE`` is deliberately absent: retrying it is not *wrong*, but offering it as a control invites
re-running work that succeeded ([[appendices.task-queue#kept]] frames retry as the recovery for a
failure or a cancelation). A done job that is not clean is offered (#712): it left something to act on, and the job
decides what running it again does -- a move removes only what its cleanup left. **A job may say it is not to be run
again** (#743, :attr:`~rehuco_core.JobStatus.retryable`), whatever its row: a move another place was chosen over."""

PAUSABLE_STATES: Final = frozenset({JobState.QUEUED, JobState.RUNNING, JobState.WAITING})
"""The states Pause acts on: anything not yet finished that is not already held.

``WAITING`` is among them (#497): the engine's own bulk pause leaves a waiting job alone, but pointing at one
and pausing it is how a reader stops a save from retrying by itself."""

TRY_NOW_TEXT: Final = "Try Now"
TRY_NOW_TOOLTIP: Final = "Try the selected waiting jobs again now, rather than when their wait ends."
"""What Resume says when everything it would act on is waiting (#497): a waiting job was never held, so
*resuming* it reads as undoing a pause nobody asked for; what the engine does is try it at once."""


@dataclass(frozen=True, slots=True)
class JobVerbs:
    """Which controls have something to act on over some rows.

    :param pause: whether Pause does.
    :param resume: whether Resume does.
    :param try_now: whether all Resume would act on is waiting, so it reads :data:`TRY_NOW_TEXT`.
    :param cancel: whether Cancel does.
    :param retry: whether Retry does.
    :param clear: whether Clear does.
    """

    pause: bool
    resume: bool
    try_now: bool
    cancel: bool
    retry: bool
    clear: bool

    @classmethod
    def over(cls, statuses: Sequence[JobStatus]) -> Self:
        """The controls for ``statuses``.

        :param statuses: the rows.
        :returns: what applies; nothing over no rows.
        """
        states = {status.state for status in statuses}
        resumable = [
            status
            for status in statuses
            if status.state in {JobState.PAUSED, JobState.WAITING}
            or (status.state is JobState.RUNNING and status.stop_requested is not None)
        ]
        return cls(
            pause=bool(states & PAUSABLE_STATES),
            resume=bool(resumable),
            try_now=bool(resumable) and all(status.state is JobState.WAITING for status in resumable),
            cancel=bool(states - FINISHED_JOB_STATES),
            retry=bool(statuses)
            and all(status.retryable and status_key(status) in RETRIABLE_KEYS for status in statuses),
            # an unfinished job leaves by Cancel, which asks what it asks (#634); a save not landed goes to its owner
            clear=bool(statuses)
            and all(status.state in FINISHED_JOB_STATES or is_pending_save(status) for status in statuses),
        )
