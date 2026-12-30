"""*Scan Images*, on one document, as a task-queue job ([[reference-images#scan-sidecar]], #323).

The action queues a :class:`~rehuco_core.ScanImagesJob` over the document's record; asked for twice, it is the one row
in the queue that goes on. Its progress and what it found are the Tasks dock's, and its detail the resource's own log.

A record left with images still to extract gets a scan nobody asked for, behind every other job (#804).
"""

from collections.abc import Sequence
from pathlib import Path
from typing import Final

from borco_core.logging import LogScope
from borco_pyside.theming import ActionIconThemeHandler
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QAction
from rehuco_core import (
    PRIORITY_IDLE,
    REHU_SUFFIX,
    SCAN_IMAGES_KIND,
    JobState,
    JobStatus,
    LockReasonKind,
    ScanImagesJob,
    TaskQueue,
    path_key,
)

from ..settings.reference_images_settings import shared_reference_images_settings
from ..tasks.already_queued import AlreadyQueued
from .rehu_document_model import RehuDocumentModel

SCAN_ICON_RESOURCE: Final = ":/icons/document_content_reference_images_scan.svg"
SCAN_TOOLTIP: Final = (
    "Read this resource's content images once and keep their sizes and small working images beside it."
)


class ImageScans(QObject):
    """One document's *Scan Images* action, and word of every scan of its record that stops.

    Attached to the queue as a :class:`~rehuco_core.TaskQueueListener`, marshaled onto the GUI thread as
    :class:`~rehuco_agent.documents.checksum_actions.ChecksumActions` is: the engine calls its listeners on whichever
    thread the change happened on.

    :param model: the document whose images are scanned.
    :param queue: the app-wide queue to scan on.
    :param parent: optional Qt parent.
    """

    scan_stopped = Signal()
    """Fires on the GUI thread when a scan of this record has stopped, for good or for now, whoever asked for it: what
    it wrote so far is in the sidecar."""

    class Marshaler(QObject):
        """Carries "a scan of this record stopped" across the thread boundary, and nothing else."""

        stopped = Signal(object)
        """Fires with the record scanned."""

    def __init__(self, model: RehuDocumentModel, queue: TaskQueue, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.__model: Final = model
        self.__queue: Final = queue
        self.__states: Final[dict[int, JobState]] = {}
        """The state each scan was last heard in: read and written only as a listener, under the queue's lock."""
        self.__marshaler: Final = ImageScans.Marshaler(self)
        self.__marshaler.stopped.connect(self.__on_stopped, Qt.ConnectionType.QueuedConnection)

        self.__scan_action: Final = QAction("&Scan Images", self)
        self.__scan_action.setToolTip(SCAN_TOOLTIP)
        ActionIconThemeHandler(self.__scan_action, SCAN_ICON_RESOURCE)
        self.__scan_action.triggered.connect(self.scan)

        model.path_changed.connect(self.__update_enabled)  # type: ignore[attr-defined]
        # a deferred load (#66) reads the record without moving its path
        model.reloaded.connect(self.__update_enabled)
        model.saved_on_disk_changed.connect(self.__update_enabled)  # type: ignore[attr-defined]
        # a record can become a move's staged copy, or stop being one
        model.lock_reasons_changed.connect(self.__update_enabled)  # type: ignore[attr-defined]
        self.__update_enabled()
        queue.add_listener(self)

    @property
    def scan_action(self) -> QAction:
        """Scans this record's content images, on the queue."""
        return self.__scan_action

    def scan(self) -> None:
        """Queue a scan of this record, unless one is there already, which then goes on; one nobody had asked for is the
        user's from here on."""
        path = self.__scannable()
        if path is None:
            return
        job = self.__job(path, self.__model.document.id)
        serial = AlreadyQueued.find(self.__queue, job)
        queued = None if serial is None else self.__queue.job(serial)
        if isinstance(queued, ScanImagesJob):
            # before it takes the lower number, which may start it
            queued.idle = False
        if AlreadyQueued.join(self.__queue, job) is None:
            self.__enqueue(job, path)

    @property
    def writable(self) -> bool:
        """Whether what a viewer extracts may be kept beside this record: there is one to scan, and it is there."""
        model = self.__model
        missing = bool(model.gone) or any(reason.kind == LockReasonKind.MISSING for reason in model.lock_reasons)
        return not missing and self.__scannable() is not None

    def scan_what_is_left(self, record: Path, resource_id: str) -> None:
        """Queue a scan of a record just left with images still to extract, behind every other job, unless there is one
        already, which keeps its place (#804).

        :param record: the ``.rehu``: this document's, or the one it showed until now.
        :param resource_id: the record's id.
        """
        job = self.__job(record, resource_id, idle=True)
        job.priority = PRIORITY_IDLE
        if AlreadyQueued.find(self.__queue, job) is None:
            self.__enqueue(job, record)

    def __job(self, record: Path, resource_id: str, *, idle: bool = False) -> ScanImagesJob:
        """A scan with the settings as they are now.

        :param record: the ``.rehu``.
        :param resource_id: its id.
        :param idle: whether nobody asked for it.
        :returns: the job, not queued.
        """
        reference_images = shared_reference_images_settings()
        return ScanImagesJob(
            record,
            resource_id=resource_id,
            extensions=reference_images.content_image_extensions,
            working_size=reference_images.working_image_size,
            redaction=reference_images.analysis.redaction_enabled,
            coordinator=self.__model.rename_coordinator,
            idle=idle,
        )

    def __enqueue(self, job: ScanImagesJob, record: Path) -> None:
        """Queue a scan inside its record's scope, so what it logs lands on the document's log surface.

        :param job: the scan.
        :param record: the ``.rehu``.
        """
        with LogScope.open(record):
            self.__queue.enqueue(job)

    def detach(self) -> None:
        """Stop listening, for a document being closed; its scan goes on, in the Tasks dock."""
        self.__queue.remove_listener(self)

    def __scannable(self) -> Path | None:
        """The record to scan.

        :returns: it, or ``None`` when there is none: never saved, not read yet (#66), a legacy ``.tc``, or a move's
            staged copy (#739).
        """
        model = self.__model
        path = model.path
        if path is None or model.pending or not model.saved_on_disk or model.in_transit:
            return None
        return path if path.suffix.lower() == REHU_SUFFIX else None

    def __update_enabled(self) -> None:
        """Offer the action exactly while there is a record to scan. A load in progress is waited for: its
        ``reloaded`` asks again."""
        if not self.__model.loading:
            self.__scan_action.setEnabled(self.__scannable() is not None)

    def __on_stopped(self, record: object) -> None:
        """Say so when it was this document's record.

        :param record: the record scanned.
        """
        path = self.__model.path
        if path is not None and isinstance(record, Path) and path_key(record) == path_key(path):
            self.scan_stopped.emit()

    # region TaskQueueListener

    def job_enqueued(self, status: JobStatus, index: int) -> None:
        """See :class:`~rehuco_core.TaskQueueListener`."""
        del status, index

    def job_updated(self, status: JobStatus) -> None:
        """See :class:`~rehuco_core.TaskQueueListener`: tells of a scan that ran and does not any more."""
        if status.kind != SCAN_IMAGES_KIND:
            return
        previous = self.__states.get(status.serial)
        self.__states[status.serial] = status.state  # pylint: disable=unsupported-assignment-operation
        if previous is JobState.RUNNING and status.state is not JobState.RUNNING:
            self.__marshaler.stopped.emit(status.source)

    def jobs_reordered(self, serials: Sequence[int]) -> None:
        """See :class:`~rehuco_core.TaskQueueListener`."""
        del serials

    def jobs_removed(self, serials: Sequence[int]) -> None:
        """See :class:`~rehuco_core.TaskQueueListener`."""
        for serial in serials:
            self.__states.pop(serial, None)

    def queue_paused_changed(self, paused: bool) -> None:
        """See :class:`~rehuco_core.TaskQueueListener`."""
        del paused

    # endregion
