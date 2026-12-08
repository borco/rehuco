"""The License Update: the dialog listing the old texts of the licenses whose store text changed, and the job updating
the ones the user checks ([[assets#licenses]], #724)."""

import dataclasses
import logging
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Final

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import QWidget
from rehuco_core import (
    Catalog,
    CatalogUnreadable,
    ChangedLicenseGroup,
    LicenseTerms,
    LicenseTermsError,
    RenameCoordinator,
    path_key,
    read_license_terms,
)

from ..dialogs.license_update_dialog import LicenseUpdateDialog
from ..scraping.license_refresh_job import LicenseRecordsJobBase, LicenseTextReader
from ..scraping.license_update_job import UpdateLicenseJob
from ..settings.identity_settings import shared_identity_settings
from .license_update_relay import LicenseUpdateRequest

LOG: Final = logging.getLogger(__name__)


class LicenseUpdate(QObject):
    """Opens the License Update dialog, and enqueues the update of what the user checks in it.

    The dialog lists the records the open catalog's cache finds holding a license whose store text changed, every such
    license from a refresh's banner, the one license from a License dock's [Update] -- whose own record is offered too,
    whether or not the catalog lists it. Nothing is written until the user says *Update*, and then only by
    :class:`~rehuco_agent.scraping.license_update_job.UpdateLicenseJob`, on the task queue.

    :param catalog: the open catalog, whose cache finds the records, and which the job reads the records it writes
        into.
    :param enqueue: what puts the job on the task queue, to be heard when it ends
        (:meth:`~.license_refresh.LicenseRefresh.enqueue`).
    :param read_text: what reads the text a license's ``url`` names.
    :param window: the window the dialog is shown over, which owns this.
    :param coordinator: the rename barrier the records' files are read and written inside.
    """

    def __init__(
        self,
        catalog: Catalog,
        enqueue: Callable[[LicenseRecordsJobBase], None],
        read_text: LicenseTextReader,
        window: QWidget,
        coordinator: RenameCoordinator,
    ) -> None:
        super().__init__(window)
        self.__catalog: Final = catalog
        self.__enqueue: Final = enqueue
        self.__read_text: Final = read_text
        self.__window: Final = window
        self.__coordinator: Final = coordinator

    def open(self, request: object = None) -> None:
        """Show the dialog.

        :param request: a License dock's :class:`~.license_update_relay.LicenseUpdateRequest`, as the object-typed
            relay carried it, for its one license; anything else lists every changed license.
        """
        asked = request if isinstance(request, LicenseUpdateRequest) else None
        dialog = LicenseUpdateDialog(partial(self.__groups, asked), self.__sample, self.__window)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.accepted.connect(partial(self.__update, dialog))
        dialog.show()

    def __groups(self, asked: LicenseUpdateRequest | None) -> list[ChangedLicenseGroup]:
        """The groups to offer; on the dialog's loader thread.

        :param asked: a License dock's request, whose license alone is offered and whose record is among them; ``None``
            for every changed license.
        :returns: the groups; the catalog's, none when it cannot be read -- logged -- with the edited texts split by
            text (:meth:`__by_text`).
        """
        try:
            groups = self.__catalog.changed_license_groups(None if asked is None else {asked.license})
        except CatalogUnreadable as error:
            LOG.error("The records holding a changed license could not be found: %s", error)
            groups = []
        if asked is not None:
            groups = LicenseUpdate.__with_record(groups, asked)
        return [split for group in groups for split in self.__by_text(group)]

    def __by_text(self, group: ChangedLicenseGroup) -> list[ChangedLicenseGroup]:
        """A group as the dialog shows it; on its loader thread. A group of one original text is shown as it is. A
        group of edited texts, which no hash tells apart, is split by each record's text, the whitespace collapsed:
        identical texts share a row, and each record is still updated on its own.

        :param group: the group.
        :returns: its rows' groups, in the order their texts first appear; the records whose text cannot be read share
            one.
        """
        if group.original_hash is not None:
            return [group]
        by_text: dict[str | None, list[Path]] = {}
        for record in group.records:
            kept = self.__sample(record, group.license)
            by_text.setdefault(None if kept is None else " ".join(kept.text.split()), []).append(record)
        # each row keeps its text, so the update leaves a record whose text is no longer the one shown
        return [dataclasses.replace(group, records=tuple(records), text=text) for text, records in by_text.items()]

    @staticmethod
    def __with_record(groups: list[ChangedLicenseGroup], asked: LicenseUpdateRequest) -> list[ChangedLicenseGroup]:
        """The groups with a License dock's record among them, in its own group.

        :param groups: the catalog's groups of the asked license.
        :param asked: the request.
        :returns: the groups; the record added to the group of its old text, or a group of its own first.
        """
        key = (asked.license, asked.url, asked.original_hash)
        mine = path_key(asked.record)
        for at, group in enumerate(groups):
            if (group.license, group.url, group.original_hash) == key:
                if any(path_key(record) == mine for record in group.records):
                    return groups
                return [*groups[:at], ChangedLicenseGroup(*key, (asked.record, *group.records)), *groups[at + 1 :]]
        return [ChangedLicenseGroup(*key, (asked.record,)), *groups]

    def __sample(self, record: Path, license_id: str) -> LicenseTerms | None:
        """The text one record keeps of a license; on the dialog's loader thread.

        :param record: the ``.rehu``.
        :param license_id: the license.
        :returns: the text; ``None`` when the record keeps none, or it cannot be read -- logged.
        """
        try:
            with self.__coordinator.holding():
                texts = read_license_terms(record)
        except (OSError, LicenseTermsError) as error:
            LOG.warning("The text of %s kept by %s could not be read: %s", license_id, record, error)
            return None
        return None if texts is None else texts.get(license_id)

    def __update(self, dialog: LicenseUpdateDialog) -> None:
        """Enqueue the update of what the user checked.

        :param dialog: the dialog they answered.
        """
        chosen = dialog.chosen
        LOG.info("Updating %s old license text(s) to the store's.", len(chosen))
        self.__enqueue(
            UpdateLicenseJob(
                chosen,
                self.__read_text,
                username=shared_identity_settings().current_username,
                coordinator=self.__coordinator,
                catalog=self.__catalog,
            )
        )
