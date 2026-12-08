"""The License Update dialog: which old texts of the licenses whose store text changed take the store's current one
([[assets#licenses]], #724)."""

import html
import logging
import threading
from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from typing import Final, override

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QHeaderView, QLabel, QPushButton, QWidget
from rehuco_core import ChangedLicenseGroup, LicenseTerms

from ..pool_relay import PoolRelay
from ..rehuco.web_pages import is_web_page
from ..scraping.license_update_job import LicenseInstance
from .license_compare_dialog import LicenseCompareDialog
from .license_update_dialog_ui import Ui_LicenseUpdateDialog
from .license_update_table_model import (
    CHECK_COLUMN,
    COMPARE_COLUMN,
    DATE_COLUMN,
    ITEMS_COLUMN,
    LicenseHeaderRow,
    LicenseUpdateTableModel,
)

LOG: Final = logging.getLogger(__name__)

UPDATE_TEXT: Final = "Update"
"""The accepting button's text."""

COMPARE_TEXT: Final = "Compare"
"""Each old text's button, showing it beside the store's."""

type GroupsLoader = Callable[[], Sequence[ChangedLicenseGroup]]
"""What finds the records holding an old text of a changed license, grouped; it may be slow, so it runs off the GUI
thread."""

type SampleReader = Callable[[Path, str], LicenseTerms | None]
"""What reads the text one record keeps of one license: a group's sample, off the GUI thread; ``None`` when it cannot
be read."""


class LicenseUpdateDialog(QDialog):
    """Lists each license whose store text changed, a header row spanning the table with its address as a link, and
    under it each old text the records hold, **all checked**: how many records hold it, the day a sample of it was read,
    and a [Compare] showing that sample beside the store's text. *Update* accepts, for its owner to update what is
    checked (:attr:`chosen`); *Cancel* changes nothing.

    Not modal: the records are looked up, and a sample of each old text read, on a daemon thread, each arriving through
    `~rehuco_agent.pool_relay.PoolRelay`, so a share that does not answer never holds up the window.

    :param load_groups: finds the groups to offer.
    :param read_sample: reads one record's text of a license.
    :param parent: optional Qt parent.
    """

    def __init__(self, load_groups: GroupsLoader, read_sample: SampleReader, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.__ui: Final = Ui_LicenseUpdateDialog()
        self.__ui.setupUi(self)
        self.__model: Final = LicenseUpdateTableModel(self)
        self.__stop: Final = threading.Event()
        self.__compares: Final[dict[ChangedLicenseGroup, tuple[int, QPushButton]]] = {}
        """Each old text's row and its [Compare], by its group, as the samples arrive by group. Its writes carry a
        pylint suppression: the checker infers the dict as empty and reports each write as an error."""
        view = self.__ui.instances_view
        view.setModel(self.__model)
        header = view.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(DATE_COLUMN, QHeaderView.ResizeMode.Stretch)
        self.__update_button().setText(UPDATE_TEXT)
        self.__update_button().setEnabled(False)
        self.__model.dataChanged.connect(self.__on_data_changed)
        threading.Thread(
            target=self.__load,
            args=(PoolRelay.instance(), load_groups, read_sample),
            name="license-update-loader",
            daemon=True,
        ).start()

    @property
    def chosen(self) -> tuple[LicenseInstance, ...]:
        """The old texts checked for an update."""
        return self.__model.chosen

    @override
    def done(self, arg__1: int) -> None:
        """Stop reading samples, however the dialog closes.

        :param arg__1: the result.
        """
        self.__stop.set()
        super().done(arg__1)

    def __update_button(self) -> QPushButton:
        """The accepting button, looked up each time: the box owns it.

        :returns: the button.
        """
        return self.__ui.button_box.button(QDialogButtonBox.StandardButton.Ok)

    def __load(self, relay: PoolRelay, load_groups: GroupsLoader, read_sample: SampleReader) -> None:
        """Find the groups, then read each one's sample; on the loader's thread.

        :param relay: what carries each answer to the GUI thread.
        :param load_groups: finds the groups.
        :param read_sample: reads one record's text of a license.
        """
        # whatever goes wrong is logged and answered as nothing, or the dialog waits for it forever
        try:
            groups = tuple(load_groups())
        except Exception:  # pylint: disable=broad-exception-caught
            LOG.exception("The records holding a changed license could not be found.")
            groups = ()
        relay.post(self, self.__show_groups, groups)
        for group in groups:
            if self.__stop.is_set():
                return
            try:
                sample = read_sample(group.records[0], group.license) if group.records else None
            except Exception:  # pylint: disable=broad-exception-caught
                LOG.exception("The text of %s kept by %s could not be read.", group.license, group.records[0])
                sample = None
            relay.post(self, self.__show_sample, group, sample)

    def __show_groups(self, groups: Sequence[ChangedLicenseGroup]) -> None:
        """Show the groups found, a header above each license's (GUI thread).

        :param groups: the groups.
        """
        self.__model.set_groups(groups)
        view = self.__ui.instances_view
        view.clearSpans()
        self.__compares.clear()
        for row, entry in enumerate(self.__model.rows):
            if isinstance(entry, LicenseHeaderRow):
                view.setSpan(row, CHECK_COLUMN, 1, self.__model.columnCount())
                view.setIndexWidget(self.__model.index(row, CHECK_COLUMN), self.__header_label(entry))
            else:
                button = QPushButton(COMPARE_TEXT)
                button.setEnabled(False)
                self.__compares[entry.group] = (row, button)  # pylint: disable=unsupported-assignment-operation
                view.setIndexWidget(self.__model.index(row, COMPARE_COLUMN), button)
        view.resizeColumnToContents(ITEMS_COLUMN)
        self.__on_data_changed()

    def __header_label(self, row: LicenseHeaderRow) -> QLabel:
        """A license's header: its id, and its address as a link the system's browser opens.

        :param row: the header row.
        :returns: the label.
        """
        address = html.escape(row.url)
        link = f'<a href="{address}">{address}</a>' if is_web_page(row.url) else address
        label = QLabel(f"<b>{html.escape(row.license)}</b>&nbsp;&nbsp;{link}")
        label.setOpenExternalLinks(False)
        label.linkActivated.connect(self.__on_link)
        return label

    def __show_sample(self, group: ChangedLicenseGroup, sample: LicenseTerms | None) -> None:
        """Show a group's sample: its day, and its [Compare] once there is a text to compare (GUI thread).

        :param group: the group.
        :param sample: the text one of its records keeps; ``None`` when it could not be read.
        """
        row, button = self.__compares[group]
        self.__model.set_sample(row, sample)
        if sample is not None and group.url:
            button.clicked.connect(partial(self.__compare, group.license, group.url, sample))
            button.setEnabled(True)

    def __compare(self, license_id: str, url: str, sample: LicenseTerms) -> None:
        """Show an old text's sample beside the store's text.

        :param license_id: the license.
        :param url: where the store states its terms.
        :param sample: the text one of the records keeps.
        """
        LicenseCompareDialog(license_id, url, sample, self).show()

    def __on_data_changed(self, *_args: object) -> None:
        """Offer *Update* while an old text is checked.

        :param _args: the signal's arguments; unused.
        """
        self.__update_button().setEnabled(bool(self.__model.chosen))

    @staticmethod
    def __on_link(href: str) -> None:
        """Open a license's address in the system's browser if it is a web page.

        :param href: the link's target.
        """
        if is_web_page(href):
            QDesktopServices.openUrl(QUrl(href))
