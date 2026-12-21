"""The jobs one open catalog put on the task queue, and the moment each of them ended (#377, #511, #717); and the tasks
a change of one of its roots takes off the queue (#772)."""

import logging
import threading
from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final
from uuid import UUID

from borco_core.logging import LogScope
from PySide6.QtCore import QObject, Qt, Signal
from rehuco_core import (
    FINISHED_JOB_STATES,
    ClearCatalogRootJob,
    JobStatus,
    RootChange,
    RootTask,
    ScanCatalogRootJob,
    TaskJob,
    TaskQueue,
    tasks_of_root,
)

from ..tasks.already_queued import AlreadyQueued

LOG: Final = logging.getLogger(__name__)


@dataclass(frozen=True)
class RootTaskAnswer:
    """What was chosen for the tasks a change of a root offers a choice about (#772). A task in neither -- one queued
    since -- gets what its job says (:class:`~rehuco_core.RootChange`).

    :param kept: the serials of the tasks chosen to stay.
    :param dropped: the serials of the tasks chosen to go.
    """

    kept: Collection[int] = ()
    dropped: Collection[int] = ()

    def drops(self, task: RootTask) -> bool:
        """Whether a task goes.

        :param task: the task, as the queue has it now.
        :returns: whether it was chosen to go, or, not chosen about, says so itself.
        """
        serial = task.status.serial
        return serial in self.dropped or (serial not in self.kept and task.change is RootChange.CANCEL)


NO_ROOT_TASK_CHOSEN: Final = RootTaskAnswer()
"""Every task gets what its job says."""


class RootClears:
    """How many clears of each root are on the queue: the root is kept out of view until none is left (#717), so a
    second change of location made while the first clear waited never shows the first folder's rows. Iterates over the
    roots being cleared."""

    def __init__(self) -> None:
        self.__counts: Final[dict[UUID, int]] = {}

    def __iter__(self) -> Iterator[UUID]:
        return iter(tuple(self.__counts))

    def began(self, root_id: UUID) -> None:
        """Count a clear about to be queued.

        :param root_id: the root.
        """
        self.__counts[root_id] = self.__counts.get(root_id, 0) + 1  # pylint: disable=unsupported-assignment-operation

    def ended(self, root_id: UUID) -> None:
        """Count one as over.

        :param root_id: the root.
        """
        left = self.__counts.get(root_id, 0) - 1
        if left > 0:
            self.__counts[root_id] = left  # pylint: disable=unsupported-assignment-operation
        else:
            self.__counts.pop(root_id, None)

    def forget(self) -> None:
        """Let go of them all: their catalog is closed."""
        self.__counts.clear()


class CatalogJobs(QObject):
    """What a catalog enqueued -- its scans, its clears, its removals -- and when each ended.

    This is a queue listener only to learn that one of its own jobs may have ended, and then says which: the scans and
    the clears, whose end the catalog acts on (:attr:`ended`). The same marshaling the checksum actions use
    ([[appendices.task-queue#observation]]): the listener's callbacks arrive on the worker thread, under the queue's
    lock, and only emit a signal that is read on the GUI thread.

    :param queue: the task queue the jobs go on.
    :param parent: optional Qt parent.
    """

    ended = Signal(object)
    """Emitted, on the GUI thread, with the ``list`` of this catalog's scans and clears that ended since it was last
    emitted -- finished, failed or canceled, or cleared from the queue by the user."""

    class Marshaler(QObject):
        """Carries "one of our jobs may have finished" across the thread boundary, and nothing else."""

        queue_changed = Signal()
        """Carries nothing: the payload is whatever the queue says by the time the slot runs."""

    def __init__(self, queue: TaskQueue, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.__queue: Final = queue
        self.__lock: Final = threading.Lock()
        self.__serials: Final[set[int]] = set()
        """The jobs enqueued that have not been read back yet. Written under :attr:`__lock` from both the GUI thread
        and the worker's listener callbacks; the lock is never held while calling the queue, whose own lock the
        listener callbacks arrive under."""
        self.__watched: Final[dict[int, ScanCatalogRootJob | ClearCatalogRootJob]] = {}
        """The scans and clears among them, by serial, so their end can be said (GUI thread only)."""
        self.__marshaler: Final = CatalogJobs.Marshaler(self)
        self.__marshaler.queue_changed.connect(self.__on_queue_changed, Qt.ConnectionType.QueuedConnection)
        queue.add_listener(self)

    def detach(self) -> None:
        """Stop listening to the queue. Safe to call again."""
        self.__queue.remove_listener(self)

    def forget(self) -> None:
        """Let go of every job tracked: the file they were for is closed, and nothing more is said of them."""
        with self.__lock:
            self.__serials.clear()
        self.__watched.clear()

    def enqueue(self, job: TaskJob, scope: Path, *, parent: int | None = None) -> int:
        """Put ``job`` on the queue inside ``scope``'s log scope, and remember its serial so its end can be read back.

        **Asked twice is not asked again** ([[data-model#checksums]]'s rule for the checksum jobs): the row already
        there takes the lower of the two priorities (:meth:`~rehuco_core.TaskQueue.lower_priority`, #766). A root has
        one unfinished scan whoever asked for it, so a scan is looked for across the whole queue
        (:meth:`~..tasks.already_queued.AlreadyQueued.find`), and the one found is tracked, so its end is heard here.
        Anything else is compared only among the jobs this catalog itself enqueued and still tracks: a queue-wide match
        on label and folder would also refuse another catalog's job over a root with the same label and folder. A job
        naming no folder -- a removal, a clear -- is never refused: its label is all a row shows, and two of them for
        roots that happened to share a label would read alike, while running one twice is a cascade over nothing. Nor
        is a job queued with a parent: the scan that follows a clear, which a scan of the same folder queued before that
        clear does not stand for (#717), and which never starts before the clear has succeeded (#767).

        :param job: the job.
        :param scope: the folder the job is about, which its log records are attributed to.
        :param parent: the row it waits for, or ``None``.
        :returns: the serial of the row that stands for the job.
        """
        waiting = None if parent is not None else self.__waiting_like(job)
        if waiting is not None and self.__queue.lower_priority(waiting, job.priority):
            LOG.info("%s is already in the task queue; it was not queued again.", job.label)
            if isinstance(job, ScanCatalogRootJob) and isinstance(
                found := self.__queue.job(waiting), ScanCatalogRootJob
            ):
                self.__track(waiting, found)
            return waiting
        with LogScope.open(scope):
            serial = self.__queue.enqueue(job, parent=parent)
        self.__track(serial, job)
        return serial

    def tasks_of_root(self, root_id: UUID, catalog: Path | None = None) -> tuple[RootTask, ...]:
        """The tasks a change of a root offers a choice about (:func:`~rehuco_core.tasks_of_root`), whoever queued them.

        :param root_id: the root.
        :param catalog: the cache of the catalog the root is removed from; ``None`` for a change of the root itself.
        :returns: them, in the queue's order.
        """
        return tasks_of_root(self.__queue, root_id, catalog)

    def drop_root_tasks(self, root_id: UUID, answer: RootTaskAnswer, catalog: Path | None = None) -> None:
        """Take the tasks of a root that is changing off the queue, a running one stopped first (#772).

        The queue is read again here, so a task that finished since it was asked about stays, and one queued since gets
        what its job says. A move chosen to go that started since goes on, as any started move does, and so does a job
        past the point a cancel can take anything back.

        :param root_id: the root.
        :param answer: what was chosen.
        :param catalog: the cache of the catalog the root is removed from; ``None`` for a change of the root itself.
        """
        going = {task.status.serial for task in self.tasks_of_root(root_id, catalog) if answer.drops(task)}
        for status in self.__queue.jobs():
            if status.state in FINISHED_JOB_STATES or not status.cancelable:
                continue
            if status.serial in going:
                LOG.info("%s was canceled: its root was changed or removed.", status.label)
                self.__queue.remove(status.serial)

    def __waiting_like(self, job: TaskJob) -> int | None:
        """The unfinished row that stands for ``job``, or ``None``."""
        if isinstance(job, ScanCatalogRootJob):
            return AlreadyQueued.find(self.__queue, job)
        if job.source is None:
            return None
        with self.__lock:
            tracked = set(self.__serials)
        return next(
            (
                status.serial
                for status in self.__queue.jobs()
                if status.serial in tracked
                and status.state not in FINISHED_JOB_STATES
                and status.label == job.label
                and status.source == job.source
            ),
            None,
        )

    def __track(self, serial: int, job: TaskJob) -> None:
        """Remember a row, so its end is read back."""
        with self.__lock:
            self.__serials.add(serial)
        if isinstance(job, ScanCatalogRootJob | ClearCatalogRootJob):
            self.__watched[serial] = job  # pylint: disable=unsupported-assignment-operation
        # the job may have finished before its serial was remembered, in which case no callback is left to say so: ask
        # once now
        self.__marshaler.queue_changed.emit()

    def __on_queue_changed(self) -> None:
        """Say which of the scans and clears that ended (GUI thread)."""
        with self.__lock:
            tracked = set(self.__serials)
        if not tracked:
            return
        present = {status.serial: status for status in self.__queue.jobs()}
        # a serial the queue no longer lists was cleared by the user: nothing more will be said about it
        ended = {serial for serial in tracked if serial not in present or present[serial].state in FINISHED_JOB_STATES}
        if not ended:
            return
        with self.__lock:
            self.__serials.difference_update(ended)
        jobs = [job for serial in sorted(ended) if (job := self.__watched.pop(serial, None)) is not None]
        if jobs:
            self.ended.emit(jobs)

    # region TaskQueueListener -- called on the worker thread, under the queue's lock

    def job_enqueued(self, status: JobStatus, index: int) -> None:
        """See :class:`~rehuco_core.TaskQueueListener`."""
        del status, index

    def job_updated(self, status: JobStatus) -> None:
        """See :class:`~rehuco_core.TaskQueueListener`."""
        if status.state not in FINISHED_JOB_STATES:
            return
        with self.__lock:
            tracked = status.serial in self.__serials
        if tracked:
            self.__marshaler.queue_changed.emit()

    def jobs_reordered(self, serials: Sequence[int]) -> None:
        """See :class:`~rehuco_core.TaskQueueListener`."""
        del serials

    def jobs_removed(self, serials: Sequence[int]) -> None:
        """See :class:`~rehuco_core.TaskQueueListener`."""
        with self.__lock:
            tracked = any(serial in self.__serials for serial in serials)
        if tracked:
            self.__marshaler.queue_changed.emit()

    def queue_paused_changed(self, paused: bool) -> None:
        """See :class:`~rehuco_core.TaskQueueListener`."""
        del paused

    # endregion
