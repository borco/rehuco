"""*Scan Images*, on one document, as a task-queue job ([[reference-images#scan-sidecar]], #323).

The action queues a :class:`~rehuco_core.ScanImagesJob` over the document's record; asked for twice, it is the one row
in the queue that goes on. Its progress and what it found are the Tasks dock's, and its detail the resource's own log.
"""

from collections.abc import Sequence
from pathlib import Path
from typing import Final

from borco_core.logging import LogScope
from borco_pyside.theming import ActionIconThemeHandler
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QAction
from rehuco_core import (
    REHU_SUFFIX,
    SCAN_IMAGES_KIND,
    JobState,
    JobStatus,
    ScanImagesJob,
    TaskQueue,
    path_key,
)

from ..settings.excluded_files_settings import shared_excluded_files_settings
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
        """Queue a scan of this record, unless one is there already, which then goes on."""
        path = self.__scannable()
        if path is None:
            return
        reference_images = shared_reference_images_settings()
        job = ScanImagesJob(
            path,
            resource_id=self.__model.document.id,
            extensions=reference_images.content_image_extensions,
            excluded_patterns=shared_excluded_files_settings().excluded_file_patterns,
            working_size=reference_images.working_image_size,
            coordinator=self.__model.rename_coordinator,
        )
        if AlreadyQueued.join(self.__queue, job) is None:
            # inside this document's scope, so what the scan logs lands on its log surface
            with LogScope.open(path):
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
