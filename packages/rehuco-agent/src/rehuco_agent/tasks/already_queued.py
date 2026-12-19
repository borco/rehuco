"""Whether the work about to be enqueued is in the queue already, and asking that row again when it is
([[appendices.task-queue#priority]], [[data-model#checksums]], #204, #766).

**Asking twice adds no row.** Clicking Verify on a document whose verify is still queued, or sweeping a folder that is
already being swept, leaves one row in the queue, which takes the lower of the two priorities
(:meth:`~rehuco_core.TaskQueue.ask_again`). The rule has to hold for a job restored from the last session too, which
is why it is asked of the queue's own rows rather than of anything this process remembers.

One module rather than a copy per surface: every surface must agree on what *the same work* means, and two
implementations of that are two chances to disagree.
"""

import logging
from typing import Final

from rehuco_core import (
    FINISHED_JOB_STATES,
    ChecksumJob,
    JobStatus,
    ScanCatalogRootJob,
    TaskJob,
    TaskQueue,
    path_key,
)

LOG: Final = logging.getLogger(__name__)


class AlreadyQueued:
    """Finds the unfinished row already doing a job's work, and asks it again."""

    @staticmethod
    def find(queue: TaskQueue, job: TaskJob) -> int | None:
        """The unfinished row already doing the work ``job`` would do.

        What makes two jobs the same work depends on the job:

        - a root scan: the same cache, root and folder, **never** the row's label, so a scan restored after a restart,
          or queued before its catalog was closed and opened again, is found too;
        - a checksum run over a whole record: the same kind of run over the same record. Not the label, which the
          import wizard and a document spell differently. **A run that checks every file is not the same work as
          one that leaves the recently checked alone**: it gets a row of its own, so a full verify is always a full
          verify, while a request to check only the old ones is met by a full run already there;
        - a run over a selection: nothing is the same work, since its label carries a count rather than an identity,
          and refusing *Verify b.mp4* because *Verify a.mp4* is queued would lose real work (#244);
        - anything else: the same label and resource.

        :param queue: the queue to look in.
        :param job: the job about to be enqueued.
        :returns: the serial of the newest such row -- a root's scan queued after a clear is the one later requests
            join (#717) -- or ``None``.
        """
        if isinstance(job, ChecksumJob) and job.only is not None:
            return None
        unfinished = (status for status in queue.jobs() if status.state not in FINISHED_JOB_STATES)
        for status in sorted(unfinished, key=lambda status: status.serial, reverse=True):
            if AlreadyQueued.__same_work(queue, status, job):
                return status.serial
        return None

    @staticmethod
    def ask_again(queue: TaskQueue, job: TaskJob) -> bool:
        """Ask again for the row already doing ``job``'s work, instead of adding one.

        :param queue: the queue to look in.
        :param job: the job about to be enqueued.
        :returns: whether such a row took the request; ``False`` means the caller enqueues ``job``.
        """
        return AlreadyQueued.join(queue, job) is not None

    @staticmethod
    def join(queue: TaskQueue, job: TaskJob) -> TaskJob | None:
        """Ask again for the row already doing ``job``'s work, and say whose it is: a surface that shows what its
        runs found follows the job it joined as it would its own (#766).

        :param queue: the queue to look in.
        :param job: the job about to be enqueued.
        :returns: the job that took the request, or ``None``, when the caller enqueues ``job``.
        """
        serial = AlreadyQueued.find(queue, job)
        joined = None if serial is None else queue.job(serial)
        if serial is None or joined is None or not queue.ask_again(serial, job.priority):
            return None
        LOG.info("%s is already in the task queue; it was not queued again.", job.label)
        return joined

    @staticmethod
    def __same_work(queue: TaskQueue, status: JobStatus, job: TaskJob) -> bool:
        if isinstance(job, ScanCatalogRootJob):
            other = queue.job(status.serial)
            return (
                isinstance(other, ScanCatalogRootJob)
                and other.root_id == job.root_id
                and other.cache_path is not None
                and job.cache_path is not None
                and other.source is not None
                and job.source is not None
                and path_key(other.cache_path) == path_key(job.cache_path)
                and path_key(other.source) == path_key(job.source)
            )
        if isinstance(job, ChecksumJob):
            other = queue.job(status.serial)
            return (
                isinstance(other, ChecksumJob)
                and type(other) is type(job)
                and other.only is None
                and status.source == job.source
                and (other.stale_after is None or job.stale_after is not None)
            )
        return status.label == job.label and status.source == job.source
