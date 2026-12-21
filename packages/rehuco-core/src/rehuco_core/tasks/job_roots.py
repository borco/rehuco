"""What a changed or removed root means for the jobs that name it (#772, [[appendices.task-queue#root-change]]).

**Each kind of job says so itself**, so whoever changes a root knows no kind: it asks for the root's tasks
(:func:`tasks_of_root`) and reads off each what becomes of it unless someone says otherwise.
"""

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol, runtime_checkable
from uuid import UUID

from .task_job import FINISHED_JOB_STATES, JobState, JobStatus, TaskJob
from .task_queue import TaskQueue


class RootChange(StrEnum):
    """What a job says becomes of it when a root it names is pointed at another folder, or removed."""

    CANCEL = "cancel"
    """It goes, unless it is chosen to stay: what it was to read is no longer the root's."""

    KEEP = "keep"
    """It stays, unless it is chosen to go."""

    CONTINUE = "continue"
    """It goes on whatever is chosen, so it is not offered: stopping it could lose work, or it does not mind."""


@dataclass(frozen=True)
class JobRoot:
    """One root a job names, and what a change of it means for the job.

    :param root_id: the root's identity, which a saved job comes back with.
    :param change: what the job says of a change.
    :param catalog: the cache file of the one catalog the job works for; ``None`` for a job of no catalog's.
    :param until_started: whether :attr:`change` holds only while the job is not running; it goes on once it runs.
    """

    root_id: UUID
    change: RootChange
    catalog: Path | None = None
    until_started: bool = False


@runtime_checkable
class RootedTaskJob(TaskJob, Protocol):
    """A job that names roots.

    A second protocol rather than a wider one, as :class:`~rehuco_core.tasks.PartialOutputJob` is: a job about one
    record, or about nothing on the disk, is unchanged, and no change of a root touches it.
    """

    @property
    def roots(self) -> tuple[JobRoot, ...]:  # pyright: ignore[reportReturnType]
        """The roots it names, with what a change of each means now. Read from any thread, so answered from memory."""


@dataclass(frozen=True)
class RootTask:
    """An unfinished job a change of a root offers a choice about.

    :param status: its row.
    :param change: what becomes of it when nobody chooses: :attr:`RootChange.CANCEL` or :attr:`RootChange.KEEP`.
    """

    status: JobStatus
    change: RootChange


def tasks_of_root(queue: TaskQueue, root_id: UUID, catalog: Path | None = None) -> tuple[RootTask, ...]:
    """The unfinished jobs a change of a root offers a choice about, in the queue's order.

    :param queue: the queue, asked as it is now.
    :param root_id: the root.
    :param catalog: the cache file of the catalog the root is removed from, which leaves out the jobs of another catalog
        listing it; ``None`` for a change of the root itself, which every catalog's jobs meet.
    :returns: them; a job that goes on whatever is chosen is left out.
    """
    found: list[RootTask] = []
    for status in queue.jobs():
        job = None if status.state in FINISHED_JOB_STATES else queue.job(status.serial)
        if not isinstance(job, RootedTaskJob):
            continue
        change = next(
            (
                root.change
                for root in job.roots
                if root.root_id == root_id
                and root.change is not RootChange.CONTINUE
                and not (root.until_started and status.state is JobState.RUNNING)
                and (catalog is None or root.catalog is None or root.catalog == catalog)
            ),
            None,
        )
        if change is not None:
            found.append(RootTask(status, change))
    return tuple(found)
