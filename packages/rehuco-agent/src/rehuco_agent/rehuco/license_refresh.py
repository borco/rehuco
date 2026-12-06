"""*Refresh License* on the browser's selection: the job, and the window banner a refresh that found a changed text
leaves ([[assets#licenses]], #688, #724)."""

import logging
from collections.abc import Sequence
from pathlib import Path
from typing import Final, cast

from borco_pyside.widgets import MessageBannerSeverity
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QAction
from rehuco_core import JobState, RenameCoordinator, TaskQueue

from ..logged_banner import Notice
from ..scraping.license_refresh_job import LicenseTextReader, RefreshLicenseJob
from ..settings.identity_settings import shared_identity_settings
from ..tasks import TaskQueueModel

LOG: Final = logging.getLogger(__name__)

UPDATE_ACTION_TEXT: Final = "Update…"
"""The banner's button, opening the License Update."""


class LicenseRefresh(QObject):
    """Refreshes the licenses of a selection of records, and says on the window's banner when a store changed a text.

    A refresh is a job on the queue (:class:`~rehuco_agent.scraping.license_refresh_job.RefreshLicenseJob`): it reads
    each distinct license address once, writes the text of every license that has none and flags every one whose store
    text changed since it was read; the text kept is never replaced. **When it ends with records holding a changed
    text, one banner says how many**, with *Update…*, which asks for the License Update (:attr:`update_requested`),
    and an ``[x]`` sending it away; the next refresh's says it anew. Each record's line is in the job's log.

    Follows the queue through the Tasks dock's rows, on the GUI thread, as the saves do.

    :param queue: the app's task queue.
    :param rows: the Tasks dock's model of it.
    :param read_text: what reads the text a license's ``url`` names.
    :param coordinator: the rename barrier the job reads and writes the records' files inside.
    :param parent: optional Qt parent.
    """

    notices_changed = Signal()
    """The banner's notices changed: :attr:`notices` says what they are now."""

    update_requested = Signal()
    """The banner's *Update…* was clicked."""

    def __init__(
        self,
        queue: TaskQueue,
        rows: TaskQueueModel,
        read_text: LicenseTextReader,
        coordinator: RenameCoordinator,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.__queue: Final = queue
        self.__read_text: Final = read_text
        self.__coordinator: Final = coordinator
        self.__refreshes: Final[dict[int, JobState | None]] = {}
        """Each refresh still in the queue, with its state as last heard: a row retried from the Tasks dock runs again
        under its serial, and is heard again when it ends."""
        self.__changed: tuple[Path, ...] = ()
        """The records the last refresh to end left holding a changed text."""
        self.__update_action: Final = QAction(UPDATE_ACTION_TEXT, self)
        self.__update_action.triggered.connect(self.update_requested)
        rows.snapshot_taken.connect(self.__on_snapshot)

    @property
    def notices(self) -> list[Notice]:
        """What the window's banner says of the last refresh: one notice while it left records holding a changed
        text, none after it is dismissed."""
        count = len(self.__changed)
        if not count:
            return []
        text = (
            f"Refresh License: {count:,} record{'' if count == 1 else 's'} hold{'s' if count == 1 else ''} licenses "
            "whose text changed at the store."
        )
        return [Notice(MessageBannerSeverity.WARNING, text, action=self.__update_action, dismiss=self.__dismiss)]

    def refresh(self, records: object) -> None:
        """Enqueue a refresh of the licenses of ``records``.

        :param records: the ``.rehu`` of each selected record, as the object-typed relay carried them.
        """
        paths = cast(Sequence[Path], records)
        job = RefreshLicenseJob(
            paths,
            self.__read_text,
            username=shared_identity_settings().current_username,
            coordinator=self.__coordinator,
        )
        self.__refreshes[self.__queue.enqueue(job)] = None  # pylint: disable=unsupported-assignment-operation

    def __on_snapshot(self) -> None:
        """Hear the refreshes that ended, and say on the banner what the last of them found (GUI thread)."""
        statuses = {status.serial: status for status in self.__queue.jobs()}
        for serial, heard in sorted(self.__refreshes.items()):
            status = statuses.get(serial)
            if status is None:
                del self.__refreshes[serial]  # pylint: disable=unsupported-delete-operation
                continue
            self.__refreshes[serial] = status.state  # pylint: disable=unsupported-assignment-operation
            job = self.__queue.job(serial)
            if status.state is JobState.DONE and heard is not JobState.DONE and isinstance(job, RefreshLicenseJob):
                self.__changed = job.changed_records
                self.notices_changed.emit()

    def __dismiss(self) -> None:
        """Send the banner away."""
        self.__changed = ()
        self.notices_changed.emit()
