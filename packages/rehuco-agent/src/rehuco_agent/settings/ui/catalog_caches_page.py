"""Roots › Catalog Caches settings page: the caches the catalogs keep on this machine, as a table to read (#731)."""

from collections.abc import Callable
from pathlib import Path
from typing import Final, override
from uuid import UUID

from borco_pyside.file_browser import reveal_in_file_browser
from borco_pyside.widgets import RowBandDelegate
from PySide6.QtCore import QEvent, QObject, QTimer, QUrl, Signal
from PySide6.QtWidgets import QHeaderView, QWidget

from ...fields.path_field import REVEAL_HINT
from ...rehuco.catalog_caches import CatalogCacheEntry, CatalogCaches
from ...rehuco.catalog_caches_reader import CatalogCachesReader
from ...rehuco.catalog_caches_table_model import (
    READ_FAILED_STATUS,
    READ_ONLY_COLUMNS,
    READING_STATUS,
    CacheColumn,
    CatalogCachesTableModel,
)
from ..persistent_settings import cache_folder
from .catalog_caches_page_ui import Ui_CatalogCachesPage


class CatalogCachesPage(QWidget):
    """Show the catalog caches and what became of the catalog each was built for -- and nothing to change.

    **Read-only**: the page holds no setting, and removing a cache is the Manage Caches dialog's, reached by the button
    or from the Tools menu. The caches are read, off the GUI thread, each time the page's frame is shown: the
    frame, not the page, since the settings dialog shows a group's pages by borrowing their frames into one column,
    and the page itself is then never shown.

    :param open_catalog: asked for the open catalog's id, or ``None`` for none, whenever the caches are read.
    :param parent: optional Qt parent.
    :param caches: what to read; the caches of this run's folders when omitted.
    """

    manage_requested = Signal()
    """The Manage Caches button was clicked."""

    def __init__(
        self,
        open_catalog: Callable[[], UUID | None],
        parent: QWidget | None = None,
        *,
        caches: CatalogCaches | None = None,
    ) -> None:
        super().__init__(parent)
        self.__open_catalog: Final = open_catalog
        self.__ui: Final = Ui_CatalogCachesPage()
        self.__ui.setupUi(self)

        self.__model: Final = CatalogCachesTableModel(checkable=False, parent=self)
        table = self.__ui.caches_table
        table.setModel(self.__model)
        table.setItemDelegate(RowBandDelegate(self))
        header = table.horizontalHeader()
        for position, column in enumerate(READ_ONLY_COLUMNS):
            # the page is narrower than a path and a status are long: the three text columns share what the two
            # measured ones leave, each eliding in the middle, and nothing scrolls sideways
            header.setSectionResizeMode(
                position,
                QHeaderView.ResizeMode.ResizeToContents
                if column in (CacheColumn.SIZE, CacheColumn.LAST_USED)
                else QHeaderView.ResizeMode.Stretch,
            )

        self.__reader: Final = CatalogCachesReader(caches, self)
        self.__reader.entries_read.connect(self.__on_entries_read)
        self.__reader.read_failed.connect(self.__on_read_failed)
        self.__reading = False

        self.__ui.folder_link.linkActivated.connect(self.__on_folder_activated)
        self.__ui.manage_button.clicked.connect(self.manage_requested)
        self.__show_folder()
        self.__ui.caches_frame.installEventFilter(self)

    @override
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802  (Qt API name)
        """Read the caches as the frame comes up, on the page or in its group's column, unless a read is already
        out.

        :param watched: the object the event was sent to.
        :param event: the event.
        :returns: ``False`` -- the event is never consumed.
        """
        if watched is self.__ui.caches_frame and event.type() == QEvent.Type.Show and not self.__reading:
            self.refresh()
        return super().eventFilter(watched, event)

    def refresh(self) -> None:
        """Read the caches again, off the GUI thread."""
        self.__reading = True
        self.__ui.summary_label.setText(READING_STATUS)
        self.__show_folder()
        self.__reader.read(self.__open_catalog())

    def on_catalog_changed(self) -> None:
        """Read the caches again once the catalog open now has changed, if the frame is on screen -- the next time it is
        shown reads them anyway. Deferred, so that a catalog being closed is not read as still open."""
        if self.__ui.caches_frame.isVisible():
            QTimer.singleShot(0, self, self.refresh)

    def is_dirty(self) -> bool:
        """Whether the page has unsaved changes: it holds none."""
        return False

    def save_changes(self) -> None:
        """Nothing is staged, so nothing is saved."""

    def drop_changes(self) -> None:
        """Nothing is staged, so nothing is dropped."""

    def seed_defaults(self) -> None:
        """Nothing is staged, so there is nothing to stage the factory values of."""

    def __show_folder(self) -> None:
        """Show the cache folder as a link once it exists, as plain text before the first cache makes it."""
        folder = cache_folder()
        text = str(folder)
        if folder.exists():
            self.__ui.folder_link.set_text(text, href=QUrl.fromLocalFile(text).toString(), hint=REVEAL_HINT)
        else:
            self.__ui.folder_link.set_text(text)

    def __on_folder_activated(self, href: str) -> None:
        """Reveal the cache folder in the OS file browser.

        :param href: the ``file://`` URL the link carried.
        """
        reveal_in_file_browser(Path(QUrl(href).toLocalFile()))

    def __on_entries_read(self, entries: tuple[CatalogCacheEntry, ...]) -> None:
        """Show the caches a read found.

        :param entries: them.
        """
        self.__reading = False
        self.__model.set_open_catalog(self.__open_catalog())
        self.__model.set_entries(entries)
        self.__ui.summary_label.setText(self.__model.summary())

    def __on_read_failed(self, message: str) -> None:
        """Say that the caches could not be read.

        :param message: why.
        """
        self.__reading = False
        self.__ui.summary_label.setText(READ_FAILED_STATUS.format(message=message))
