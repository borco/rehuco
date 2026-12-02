"""A record's move ending, heard whether or not a document is open (#633).

A verified move runs as a task ([[mounts-and-storage#safe-move-rename]]), and once it ended the record is read again
where it now is, so a record that was under no root joins the catalog. That used to be a document's doing
(:class:`~rehuco_agent.documents.record_moves.RecordMoves`), so a move whose document was closed landed unread. It is
the app's now: this listens to the queue, not to a document.
"""

from collections.abc import Sequence
from typing import Final

from PySide6.QtCore import QObject, Qt, Signal
from rehuco_core import FINISHED_JOB_STATES, RECORD_MOVE_KIND, JobStatus, MoveRecordJob, TaskQueue
from rehuco_core.access import ResourceKey

from ..resource_events import ResourceEvents


class MoveLandings(QObject):
    """Announces the record of each move the queue reports finished as accessed, for the catalog cache to check it
    where it now is (:meth:`~rehuco_agent.resource_events.ResourceEvents.announce_accessed`, #487).

    **However the move ended.** A failed or canceled move may have landed all the same -- a rename whose check
    afterwards refused, a copy whose cleanup failed or was canceled once the original was detached -- and only the job
    knows where its record is. So nothing is judged here: the record is announced at the place its job names, and one
    that never left is checked where it was, which changes nothing. For the same reason this remembers no row: a
    finished move the queue reports again, its record renamed since, is one more check of that record.

    Attached to the queue as a :class:`~rehuco_core.TaskQueueListener`, marshaled onto the GUI thread as
    :class:`~rehuco_agent.documents.record_moves.RecordMoves` is. **The wake-up is queued when the job finishes**, so
    it arrives behind the move's own announcement (:attr:`~rehuco_agent.resource_events.ResourceEvents.moved`), which
    the job's last step queued before: the catalog has followed the record by the time it is read, and where the
    record is now is asked of the job itself, never of a row that may still name the place it left.

    :param queue: the app-wide queue the moves run on.
    :param resource_events: where a move's end is announced.
    :param parent: optional Qt parent.
    """

    class Marshaler(QObject):
        """Carries "a move finished" across the thread boundary, and nothing else."""

        finished = Signal(int)
        """Fires with the serial of a move the queue reported in a finished state."""

    def __init__(self, queue: TaskQueue, resource_events: ResourceEvents, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.__queue: Final = queue
        self.__events: Final = resource_events
        self.__marshaler: Final = MoveLandings.Marshaler(self)
        self.__marshaler.finished.connect(self.__on_finished, Qt.ConnectionType.QueuedConnection)
        queue.add_listener(self)

    def detach(self) -> None:
        """Stop listening, before the queue is shut down; a second call does nothing, as the queue's own
        ``remove_listener``."""
        self.__queue.remove_listener(self)

    # region TaskQueueListener -- only a move finishing is news here

    def job_enqueued(self, status: JobStatus, index: int) -> None:
        """See :class:`~rehuco_core.TaskQueueListener`."""
        del status, index

    def job_updated(self, status: JobStatus) -> None:
        """See :class:`~rehuco_core.TaskQueueListener`; called on the engine's thread, so it only wakes the GUI's."""
        if status.kind == RECORD_MOVE_KIND and status.state in FINISHED_JOB_STATES:
            self.__marshaler.finished.emit(status.serial)

    def jobs_reordered(self, serials: Sequence[int]) -> None:
        """See :class:`~rehuco_core.TaskQueueListener`."""
        del serials

    def jobs_removed(self, serials: Sequence[int]) -> None:
        """See :class:`~rehuco_core.TaskQueueListener`."""
        del serials

    def queue_paused_changed(self, paused: bool) -> None:
        """See :class:`~rehuco_core.TaskQueueListener`."""
        del paused

    # endregion

    def __on_finished(self, serial: int) -> None:
        """Announce the record of a move that finished, where its job says it is now (GUI thread). A row cleared
        meanwhile has no job to ask, and a move whose root is unmapped no place to name: both are passed over.

        :param serial: the move's serial.
        """
        job = self.__queue.job(serial)
        if isinstance(job, MoveRecordJob) and (path := job.source) is not None:
            self.__events.announce_accessed((ResourceKey(path),))
