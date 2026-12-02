"""`Tools ▸ Manage Caches…`: list the caches the catalogs keep on this machine and remove the ones the owner ticks
(#731, [[data-model#local-file-trio]]).

**Nothing is removed unasked.** Select Orphans ticks the caches no catalog opens any more, but only the owner's Remove
Checked removes anything, after a question that says what goes and where it goes. A cache in use can be ticked too: it
holds nothing a scan cannot build again, and the catalog's own view state -- its browsers, their layout and the Roots
row -- is a second box, so that it is lost only when chosen. **The open catalog's cache cannot be ticked.**

The caches are read on a daemon thread (:class:`~rehuco_agent.rehuco.catalog_caches_reader.CatalogCachesReader`),
since a catalog on a share that does not answer must not hold up the window. Removing runs here, on the GUI thread:
what it moves is local, and a question about a Recycle Bin that cannot take a file has to be put there.
"""

import logging
from collections.abc import Callable
from typing import Final, override
from uuid import UUID

import humanize
from borco_pyside.widgets import RowBandDelegate
from PySide6.QtCore import QByteArray, Signal
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import QDialog, QHeaderView, QMessageBox, QWidget
from rehuco_core import NoTrashBinError

from ..asking_deleter import AskingDeleter
from ..recycle_bin_deleter import configured_deleter
from ..rehuco.catalog_caches import CatalogCacheEntry, CatalogCaches
from ..rehuco.catalog_caches_reader import CatalogCachesReader
from ..rehuco.catalog_caches_table_model import (
    CHECKABLE_COLUMNS,
    READ_FAILED_STATUS,
    READING_STATUS,
    CacheColumn,
    CatalogCachesTableModel,
    catalog_name,
    counted,
)
from ..settings.catalog_caches_dialog_settings import CatalogCachesDialogSettings
from ..settings.deletion_settings import shared_deletion_settings
from ..settings.persistent_settings import persistent_settings
from .catalog_caches_dialog_ui import Ui_CatalogCachesDialog

LOG: Final = logging.getLogger(__name__)

REMOVE_TITLE: Final = "Remove Caches"
FAILED_TITLE: Final = "Could Not Remove"


TO_THE_BIN: Final = "The files go to the Recycle Bin."
PERMANENTLY: Final = "The files are deleted permanently. This cannot be undone."
OFFLINE_ROOTS: Final = (
    "Some of these hold rows of a root that is not reachable now: those rows come back only when it is reachable again."
)
VIEW_STATES_LOST: Final = "Removing a view state loses the catalog's browsers and their layout."


class CatalogCachesDialog(QDialog):
    """The caches' manager: read them, tick them, remove them.

    Shown with :meth:`~PySide6.QtWidgets.QDialog.exec`, and read again each time it is shown. Geometry is persisted in
    :meth:`done`, the one hook every exit path funnels through.

    :param open_catalog: asked for the open catalog's id, or ``None`` for none, whenever the caches are read or
        removed: its cache is never removed.
    :param parent: optional Qt parent.
    :param caches: what to read and remove; the caches of this run's folders when omitted.
    """

    caches_removed = Signal()
    """At least one cache was removed, for whatever shows the caches elsewhere to read them again."""

    def __init__(
        self,
        open_catalog: Callable[[], UUID | None],
        parent: QWidget | None = None,
        *,
        caches: CatalogCaches | None = None,
    ) -> None:
        super().__init__(parent)
        self.__open_catalog: Final = open_catalog
        self.__caches: Final = CatalogCaches.for_this_app() if caches is None else caches
        self.__settings: Final = CatalogCachesDialogSettings()
        self.__settings.load(persistent_settings())

        self.__ui: Final = Ui_CatalogCachesDialog()
        self.__ui.setupUi(self)

        self.__model: Final = CatalogCachesTableModel(checkable=True, parent=self)
        table = self.__ui.caches_table_view
        table.setModel(self.__model)
        table.setItemDelegate(RowBandDelegate(self))
        header = table.horizontalHeader()
        for position, column in enumerate(CHECKABLE_COLUMNS):
            header.setSectionResizeMode(
                position,
                QHeaderView.ResizeMode.Stretch
                if column is CacheColumn.OPENED_FROM
                else QHeaderView.ResizeMode.ResizeToContents,
            )

        self.__reader: Final = CatalogCachesReader(self.__caches, self)
        self.__reader.entries_read.connect(self.__on_entries_read)
        self.__reader.read_failed.connect(self.__on_read_failed)
        self.__reading = False

        self.__ui.select_orphans_button.clicked.connect(self.__model.check_orphans)
        self.__ui.refresh_button.clicked.connect(self.__refresh)
        self.__ui.remove_button.clicked.connect(self.__on_remove)
        self.__ui.close_button.clicked.connect(self.accept)
        self.__model.dataChanged.connect(self.__update_controls)
        self.__model.modelReset.connect(self.__update_controls)

        self.__update_controls()
        if self.__settings.geometry:
            self.restoreGeometry(QByteArray(self.__settings.geometry))

    @property
    def model(self) -> CatalogCachesTableModel:
        """The table's model, for a caller (or a test) that wants to read its rows."""
        return self.__model

    @override
    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802  (Qt API name)
        """Read the caches as the dialog comes up.

        :param event: the show event; passed through to the base implementation.
        """
        super().showEvent(event)
        self.__refresh()

    @override
    def done(self, result: int) -> None:
        """Persist the geometry on every exit path -- Close, the title bar's button and Escape alike.

        :param result: the dialog's result code, passed straight through to :meth:`QDialog.done`.
        """
        self.__settings.geometry = bytes(self.saveGeometry().data())
        self.__settings.save(persistent_settings())
        super().done(result)

    def __refresh(self) -> None:
        """Read the caches again, off the GUI thread."""
        self.__reading = True
        self.__ui.summary_label.setText(READING_STATUS)
        self.__update_controls()
        self.__reader.read(self.__open_catalog())

    def __on_entries_read(self, entries: tuple[CatalogCacheEntry, ...]) -> None:
        """Show the caches a read found.

        :param entries: them.
        """
        self.__reading = False
        # the open catalog first, so that a row ticked before it was opened is not carried over ticked
        self.__model.set_open_catalog(self.__open_catalog())
        self.__model.set_entries(entries)
        self.__ui.summary_label.setText(self.__model.summary())
        self.__update_controls()

    def __on_read_failed(self, message: str) -> None:
        """Say that the caches could not be read.

        :param message: why.
        """
        self.__reading = False
        self.__ui.summary_label.setText(READ_FAILED_STATUS.format(message=message))
        self.__update_controls()

    def __update_controls(self) -> None:
        """Enable the buttons that have something to do."""
        idle = not self.__reading
        self.__ui.refresh_button.setEnabled(idle)
        self.__ui.select_orphans_button.setEnabled(idle and self.__model.rowCount() > 0)
        self.__ui.remove_button.setEnabled(idle and bool(self.__model.checked()))

    def __on_remove(self) -> None:
        """Ask, then remove the ticked caches, and report the ones that could not be removed. A cache the Recycle Bin
        cannot take is asked about once more, and a No there ends the removal with nothing reported."""
        checked = self.__model.checked()
        if (
            QMessageBox.question(
                self,
                REMOVE_TITLE,
                self.__question(checked),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        files = [
            file
            for entry, view_state in checked
            for file in self.__caches.files_of(entry.rehuco_id, view_state=view_state)
            if file.exists()
        ]
        deleter = AskingDeleter(configured_deleter(), None, self, files=files)
        open_id = self.__open_catalog()
        failures: list[str] = []
        removed = 0
        for entry, view_state in checked:
            try:
                self.__caches.remove(entry, deleter, open_id, view_state=view_state)
            except NoTrashBinError:
                # the Recycle Bin cannot take the files and the owner answered No to deleting them permanently:
                # their own choice, which holds for the rest, so nothing more is tried and nothing is reported
                break
            except (OSError, ValueError) as error:
                LOG.error("The cache of %s could not be removed: %s", entry.rehuco_id, error)
                failures.append(f"{catalog_name(entry)}: {error}")
            else:
                removed += 1
        if removed:
            self.caches_removed.emit()
        if failures:
            QMessageBox.warning(self, FAILED_TITLE, "\n".join(failures))
        self.__refresh()

    def __question(self, checked: tuple[tuple[CatalogCacheEntry, bool], ...]) -> str:
        """What the question before a removal says: what goes, where it goes, and what is lost with it.

        :param checked: the caches ticked, each with whether its view state goes too.
        :returns: the question.
        """
        size = humanize.naturalsize(sum(entry.size for entry, _ in checked))
        states = sum(1 for _, view_state in checked if view_state)
        what = f"{counted(len(checked), 'cache')} ({size})"
        if states:
            what += f" and {counted(states, 'view state')}"
        paragraphs = [f"Remove {what}?", TO_THE_BIN if shared_deletion_settings().use_recycle_bin else PERMANENTLY]
        if any(entry.offline_roots for entry, _ in checked):
            paragraphs.append(OFFLINE_ROOTS)
        if states:
            paragraphs.append(VIEW_STATES_LOST)
        return "\n\n".join(paragraphs)
