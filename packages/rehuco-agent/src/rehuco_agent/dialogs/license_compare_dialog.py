"""A license's saved text beside the store's current one, read on demand from the License dock ([[assets#licenses]],
#722)."""

import logging
from typing import Final, cast

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QWidget
from rehuco_core import LicenseTerms
from rehuco_core.scraping.library_site import StoreLicenseText

from ..documents.latest_runner import LatestRunner
from ..documents.license_text_reader import LicenseTextReader
from ..rehuco.text_comparison import TextComparison
from ..settings.license_compare_dialog_settings import LicenseCompareDialogSettings
from ..settings.persistent_settings import persistent_settings
from .license_compare_dialog_ui import Ui_LicenseCompareDialog

LOG: Final = logging.getLogger(__name__)

READING_TEXT: Final = "Reading the store's text…"
"""The status line while the store's text is read."""

COMPARING_TEXT: Final = "Comparing the texts…"
"""The status line while the texts are compared, off the GUI thread: two long texts much alike take seconds."""

UNCOMPARED_TEXT: Final = "The texts could not be compared:"
"""What the status line says, before the error, when the comparison failed."""

SAME_TEXT: Final = "The texts are the same."
"""The status line when the store gives the saved text."""

BLANKS_TEXT: Final = "Only blank lines differ."
"""The status line when the texts differ in their blank lines alone, which the views leave out -- in Markdown, where
paragraphs break."""

WHITESPACE_TEXT: Final = "Only whitespace differs."
"""The status line when whitespace is ignored and the texts differ in nothing else."""

TABLE_PAGE: Final = 0
"""The views' page of the table pairing the lines."""

PANES_PAGE: Final = 1
"""The views' page of the two panes."""


class LicenseCompareDialog(QDialog):
    """One license's text as the record holds it beside the store's, read now, the lines that differ marked: in one
    table pairing the lines (:class:`~rehuco_agent.rehuco.text_comparison_table.TextComparisonTable`), or with *Two
    panes* checked, each text whole in a pane of its own, the two scrolled together
    (:class:`~rehuco_agent.rehuco.text_comparison_panes.TextComparisonPanes`). **Switching keeps the place**: the row
    selected in one view, or the one at its top, is selected and scrolled to in the other. *Ignore whitespace* compares
    the texts again, lines differing in their blanks alone taken as the same, and keeps the place too. Both are
    remembered for the next comparison, as each is toggled
    (:class:`~rehuco_agent.settings.license_compare_dialog_settings.LicenseCompareDialogSettings`).

    **Nothing is stored or replaced**: the store's text is read each time the dialog opens, in the background
    (:class:`~rehuco_agent.documents.license_text_reader.LicenseTextReader`), and one that cannot be read is said in the
    status line, and logged by the reader. **The texts are compared off the GUI thread** too
    (:class:`~rehuco_agent.documents.latest_runner.LatestRunner`): two long texts much alike take seconds. The dialog
    does not block the window, and deletes itself when closed; a text read, or a comparison made, after that is
    dropped.

    :param license_id: the license's short id, for the title.
    :param url: the address the record states for it, where the store's text is read.
    :param saved: the text the record holds, as the License dock shows it.
    :param parent: optional Qt parent.
    """

    def __init__(self, license_id: str, url: str, saved: LicenseTerms, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.__ui: Final = Ui_LicenseCompareDialog()
        self.__ui.setupUi(self)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(f"Compare with Store - {license_id}")
        self.__url: Final = url
        self.__saved: Final = saved
        self.__store: LicenseTerms | None = None
        """The store's text, once read."""
        self.__comparison: TextComparison | None = None
        """The comparison shown, once one is."""
        self.__ui.saved_label.setText(f"Saved, read {saved.read.isoformat()}")
        self.__ui.store_label.setText("Store's")
        self.__ui.status_label.setText(READING_TEXT)
        remembered = LicenseCompareDialogSettings()
        remembered.load(persistent_settings())
        # set before they are listened to: nothing is shown yet, so there is no place to keep
        self.__ui.two_panes_checkbox.setChecked(remembered.two_panes)
        self.__ui.views_stack.setCurrentIndex(PANES_PAGE if remembered.two_panes else TABLE_PAGE)
        self.__ui.two_panes_checkbox.setEnabled(False)
        self.__ui.two_panes_checkbox.toggled.connect(self.__on_two_panes)
        self.__ui.ignore_whitespace_checkbox.setChecked(remembered.ignore_whitespace)
        self.__ui.ignore_whitespace_checkbox.toggled.connect(self.__on_ignore_whitespace)
        self.__reader: Final = LicenseTextReader(self)
        self.__reader.text_read.connect(self.__on_text_read)
        self.__reader.read_failed.connect(self.__on_read_failed)
        self.__comparer: Final = LatestRunner(self)
        self.__comparer.read.connect(self.__on_compared)
        self.__reader.read(license_id, url)

    def __remember(self) -> None:
        """Remember *Two panes* and *Ignore whitespace*, as each is toggled: the dialog does not block the window, and
        quitting the app while it is open closes it by no path of its own."""
        LicenseCompareDialogSettings(
            two_panes=self.__ui.two_panes_checkbox.isChecked(),
            ignore_whitespace=self.__ui.ignore_whitespace_checkbox.isChecked(),
        ).save(persistent_settings())

    @staticmethod
    def describe(comparison: TextComparison) -> str:
        """The status line once the texts are compared: the same only when they are, line for line.

        :param comparison: the two texts compared.
        :returns: the line.
        """
        differing = comparison.differing
        if differing:
            return f"{differing:,} line differs." if differing == 1 else f"{differing:,} lines differ."
        if comparison.saved_lines == comparison.store_lines:
            return SAME_TEXT
        return WHITESPACE_TEXT if comparison.ignore_whitespace else BLANKS_TEXT

    def __on_text_read(self, _license_id: str, url: str, read: StoreLicenseText) -> None:
        """Compare the store's text with the saved one, and show both.

        :param _license_id: the license; this dialog asks for one only.
        :param url: where the text was read.
        :param read: the store's text, with its hash.
        """
        if url != self.__url:
            return
        terms = read.terms
        self.__store = terms
        self.__ui.store_label.setText(f"Store's, read {terms.read.isoformat()} from {url}")
        self.__compare(terms)

    def __on_ignore_whitespace(self, _ignore: bool) -> None:
        """Compare the texts again, the store's once it is read.

        :param _ignore: whether whitespace is to be ignored; :meth:`__compare` reads the checkbox.
        """
        self.__remember()
        if self.__store is not None:
            self.__compare(self.__store)

    def __compare(self, store: LicenseTerms) -> None:
        """Compare the saved text with the store's off the GUI thread, as *Ignore whitespace* says, outdating any
        comparison still running.

        :param store: the store's text.
        """
        self.__ui.status_label.setText(COMPARING_TEXT)
        saved = self.__saved.text
        ignore = self.__ui.ignore_whitespace_checkbox.isChecked()
        self.__comparer.start(self.__url, lambda: TextComparison(saved, store.text, ignore_whitespace=ignore))

    def __on_compared(self, _tag: str, result: object) -> None:
        """Show the comparison, at the place the one before was shown at, or say why there is none.

        :param _tag: the address compared; this dialog compares one text only.
        :param result: the :class:`~rehuco_agent.rehuco.text_comparison.TextComparison`, or the error that stopped it.
        """
        # the runner answers a failure with the exception that stopped the work
        if isinstance(result, Exception):
            LOG.error("The license texts could not be compared.", exc_info=result)
            self.__ui.status_label.setText(f"{UNCOMPARED_TEXT} {result}")
            return
        comparison = cast(TextComparison, result)
        ui = self.__ui
        view = ui.panes_view if ui.views_stack.currentIndex() == PANES_PAGE else ui.table_view
        before = self.__comparison
        row = view.current_row()
        self.__comparison = comparison
        ui.status_label.setText(LicenseCompareDialog.describe(comparison))
        ui.table_view.show_comparison(comparison)
        ui.panes_view.show_comparison(comparison)
        if before is not None:
            view.show_row(LicenseCompareDialog.__same_place(before, row, comparison))
        ui.two_panes_checkbox.setEnabled(True)

    @staticmethod
    def __same_place(before: TextComparison, row: int, after: TextComparison) -> int:
        """Where a row of one comparison of the texts is in another: the row holding its saved line, or for a row of
        the store's side alone, its line of the store's.

        :param before: the comparison the row is of.
        :param row: the row.
        :param after: the other comparison.
        :returns: the row of ``after``.
        """
        if before.rows[row].saved_line is not None:
            return after.row_of_saved_line(before.saved_line_of(row))
        return after.row_of_store_line(before.store_line_of(row))

    def __on_read_failed(self, _license_id: str, url: str, reason: str) -> None:
        """Say the store's text could not be read, and why: the reader's reason is a sentence that says so.

        :param _license_id: the license; this dialog asks for one only.
        :param url: the address asked.
        :param reason: why.
        """
        if url == self.__url:
            self.__ui.status_label.setText(reason)

    def __on_two_panes(self, two_panes: bool) -> None:
        """Show the other view, where the one shown was.

        :param two_panes: whether the panes are to be shown, else the table.
        """
        self.__remember()
        ui = self.__ui
        leaving = ui.table_view if two_panes else ui.panes_view
        row = leaving.current_row()
        ui.views_stack.setCurrentIndex(PANES_PAGE if two_panes else TABLE_PAGE)
        (ui.panes_view if two_panes else ui.table_view).show_row(row)
