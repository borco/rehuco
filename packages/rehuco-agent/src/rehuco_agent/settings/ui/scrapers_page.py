"""Scrapers settings page: the scripts folder, what loaded from it, and the browser persona (#269,
[[acquisition-tooling#browser-persona]])."""

import logging
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Final

from borco_pyside.file_browser import reveal_in_file_browser
from borco_pyside.widgets import ElidedLabel, RowBandDelegate
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QFileDialog, QMessageBox, QWidget
from rehuco_core.scraping.browser_fetcher import shared_persona_browser
from rehuco_core.scraping.scrapers_settings import Browser

from ...scraping.persona_action import PersonaAction
from ...scraping.scraper_wizard_registry import shared_scraper_wizard_registry
from ...scraping.shared_registry import shared_scraper_registry
from ..persistent_settings import persistent_settings
from ..scrapers_settings import ScrapersSettings, shared_scrapers_settings
from ..web_search_settings import WebSearchSettings, shared_web_search_settings
from .scrapers_checkbox_delegate import ScrapersCheckboxDelegate
from .scrapers_page_ui import Ui_ScrapersPage
from .scrapers_role_delegate import ScrapersRoleDelegate
from .scrapers_scraper_column_delegate import ScrapersScraperColumnDelegate
from .scrapers_table_model import (
    SCRAPER_NAME_COLUMN,
    SCRAPER_ROLE_COLUMN,
    USE_BROWSER_COLUMN,
    WIZARD_ROLE_COLUMN,
    ScrapersTableModel,
)

LOG: Final = logging.getLogger(__name__)

REVEAL_HINT: Final = {"win32": "Show in Explorer", "darwin": "Reveal in Finder"}.get(
    sys.platform, "Show in file manager"
)
"""What a click on a path link does, named for its tooltip -- the same wording
`rehuco_agent.fields.path_field.REVEAL_HINT` uses."""

BROWSER_LABELS: Final[tuple[tuple[Browser, str], ...]] = (
    (Browser.FIREFOX, "Firefox"),
    (Browser.CHROME, "Chrome"),
    (Browser.EDGE, "Edge"),
)
"""The combo box's entries, in the order they are added -- `Browser`'s own declaration order."""

RESET_PERSONA_QUESTION: Final = (
    "This deletes the {browser} persona's browser profile, logging it out of every site. "
    "A fresh, empty profile is created the next time it is used. Continue?"
)


class ScrapersPage(QWidget):
    """Configure the folder `rehuco_core.scraping.registry.ScraperRegistry` loads user scripts from,
    and the browser persona `~rehuco_core.scraping.browser_fetcher.BrowserPageFetcher` fetches through. Its
    table lists what the folder's scripts and this build declare, scrapers and scraper wizards alike, with a
    glyph for each role and what is wrong with one that cannot be used (#683).

    Edits are staged until :meth:`save_changes` pushes them into the shared
    `rehuco_agent.settings.scrapers_settings.ScrapersSettings`, persists them, and reloads the shared
    registry -- so Save is what makes a new folder or a newly-ticked scraper take effect, the same as
    every other settings page. **Open the browser** and **Reset persona…** are the two exceptions: they
    act on the persona immediately, against whichever browser is currently staged in the combo, rather
    than being staged settings of their own.

    **Reload always scans the saved folder, never the one currently typed**: the table's header names
    that folder, so a path being edited is never confused with what the table already shows.

    :param parent: optional Qt parent.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.__ui: Final = Ui_ScrapersPage()
        self.__ui.setupUi(self)
        for _browser, label in BROWSER_LABELS:
            self.__ui.browser_combo.addItem(label)
        self.__model: Final = ScrapersTableModel(self)
        self.__ui.scrapers_table.setModel(self.__model)
        self.__ui.scrapers_table.setItemDelegate(RowBandDelegate(self))
        self.__ui.scrapers_table.setItemDelegateForColumn(USE_BROWSER_COLUMN, ScrapersCheckboxDelegate(self))
        role_delegate = ScrapersRoleDelegate(self)
        self.__ui.scrapers_table.setItemDelegateForColumn(SCRAPER_ROLE_COLUMN, role_delegate)
        self.__ui.scrapers_table.setItemDelegateForColumn(WIZARD_ROLE_COLUMN, role_delegate)
        scraper_column_delegate = ScrapersScraperColumnDelegate(self)
        scraper_column_delegate.link_activated.connect(self.__on_site_link_activated)
        self.__ui.scrapers_table.setItemDelegateForColumn(SCRAPER_NAME_COLUMN, scraper_column_delegate)
        self.__ui.persona_path_link.linkActivated.connect(self.__on_path_link_activated)
        self.__ui.scanned_path_link.linkActivated.connect(self.__on_path_link_activated)
        self.__ui.browse_button.clicked.connect(self.__on_browse_clicked)
        self.__ui.reload_button.clicked.connect(self.__on_reload_clicked)
        self.__ui.browser_combo.currentIndexChanged.connect(self.__update_persona_path_link)
        self.__ui.open_browser_button.clicked.connect(self.__on_open_browser_clicked)
        self.__ui.reset_persona_button.clicked.connect(self.__on_reset_persona_clicked)
        # one for the page's lifetime, reused by every click rather than one QObject per click (#529); a bound
        # method of this page, so its worker-thread finished is queued onto the GUI thread
        self.__persona_action: Final = PersonaAction(self)
        self.__persona_action.finished.connect(self.__on_persona_action_finished)
        self.__persona_finished: Callable[[object], None] = lambda _error: None
        self.__persona_running = False
        self.drop_changes()

    def is_dirty(self) -> bool:
        """Whether any staged value differs from what the shared settings currently hold."""
        settings = shared_scrapers_settings()
        return (
            self.__ui.folder_edit.text() != settings.scripts_folder
            or self.__staged_browser() != settings.browser
            or self.__ui.show_browser_check.isChecked() != settings.show_browser
            or self.__model.browser_scrapers() != settings.browser_scrapers
            or self.__ui.web_search_engines_editor.values != shared_web_search_settings().engines
        )

    def save_changes(self) -> None:
        """Persist every staged value and reload the shared registry from the folder."""
        settings = shared_scrapers_settings()
        settings.scripts_folder = self.__ui.folder_edit.text()
        settings.browser = self.__staged_browser()
        settings.show_browser = self.__ui.show_browser_check.isChecked()
        settings.browser_scrapers = self.__model.browser_scrapers()
        settings.save(persistent_settings())
        search_settings = shared_web_search_settings()
        search_settings.engines = self.__ui.web_search_engines_editor.values
        search_settings.save(persistent_settings())
        shared_scraper_registry().reload()
        self.__refresh_table()

    def drop_changes(self) -> None:
        """Discard every staged edit, re-seeding the fields from the shared settings."""
        settings = shared_scrapers_settings()
        self.__ui.folder_edit.setText(settings.scripts_folder)
        self.__set_staged_browser(settings.browser)
        self.__ui.show_browser_check.setChecked(settings.show_browser)
        self.__refresh_table()
        self.__model.set_browser_scrapers(settings.browser_scrapers)
        self.__show_web_search(shared_web_search_settings())

    def seed_defaults(self) -> None:
        """Stage every factory value: what an unloaded `ScrapersSettings` holds (#342). The table's
        rows are left alone: they always show the *saved* folder's scan, never the one being typed."""
        defaults = ScrapersSettings()
        self.__ui.folder_edit.setText(defaults.scripts_folder)
        self.__set_staged_browser(defaults.browser)
        self.__ui.show_browser_check.setChecked(defaults.show_browser)
        self.__model.set_browser_scrapers(defaults.browser_scrapers)
        self.__show_web_search(WebSearchSettings())

    def __show_web_search(self, settings: WebSearchSettings) -> None:
        """Fill the engine list -- the active radio included -- from ``settings``.

        :param settings: the values to show -- the shared object's saved ones, or a fresh one's defaults.
        """
        self.__ui.web_search_engines_editor.values = settings.engines

    def __refresh_table(self) -> None:
        """Show the scrapers' and the scraper wizards' current rows, and name the folder they came from.

        The wizards' registry looks through the scripts again by itself once the scrapers' has reloaded, so a
        Reload or a Save reaches both (#683)."""
        rows = shared_scraper_wizard_registry().merged_rows(shared_scraper_registry().rows)
        self.__model.set_rows(rows)
        folder = shared_scrapers_settings().effective_scripts_folder
        self.__set_path_link(self.__ui.scanned_path_link, folder)

    def __on_site_link_activated(self, href: str) -> None:
        """Open a clicked Name-cell link in the persona browser -- a new tab if it is already open,
        a fresh window otherwise, both `~.browser_fetcher.PersonaBrowser.open_for_login`'s own doing.

        :param href: the site URL `~.scrapers_scraper_column_delegate.ScrapersScraperColumnDelegate`
            reported as clicked.
        """
        browser = self.__staged_browser()
        folder = shared_scrapers_settings().persona_folder(browser)
        self.__run_persona_action(
            lambda: shared_persona_browser().open_for_login(browser, folder, href), self.__on_open_finished
        )

    def __staged_browser(self) -> Browser:
        """Which `Browser` the combo box currently shows, by its position among :data:`BROWSER_LABELS`."""
        return BROWSER_LABELS[self.__ui.browser_combo.currentIndex()][0]

    def __set_staged_browser(self, browser: Browser) -> None:
        """Select ``browser``'s entry in the combo box."""
        index = next(position for position, (candidate, _label) in enumerate(BROWSER_LABELS) if candidate is browser)
        self.__ui.browser_combo.setCurrentIndex(index)
        self.__update_persona_path_link()

    def __update_persona_path_link(self) -> None:
        """Show the staged browser's own persona folder, so **Reset persona…** never surprises."""
        self.__set_path_link(
            self.__ui.persona_path_link, shared_scrapers_settings().persona_folder(self.__staged_browser())
        )

    @staticmethod
    def __set_path_link(label: ElidedLabel, folder: object) -> None:
        """Show ``folder`` elided, as a link that reveals it in the OS file browser (#278).

        :param label: the `~borco_pyside.widgets.ElidedLabel` to fill.
        :param folder: the path to show -- a `pathlib.Path` or anything `str`-able the same way.
        """
        text = str(folder)
        label.set_text(text, href=QUrl.fromLocalFile(text).toString(), hint=REVEAL_HINT)

    def __on_path_link_activated(self, href: str) -> None:
        """Reveal a clicked path link's folder in the OS file browser -- not opened *into*, since
        neither the persona nor the scripts folder is meant to be browsed as a document (#278).

        :param href: the ``file://`` URL an `~borco_pyside.widgets.ElidedLabel` link carried.
        """
        reveal_in_file_browser(Path(QUrl(href).toLocalFile()))

    def __on_browse_clicked(self) -> None:
        """Pick the scripts folder with a file dialog, leaving a canceled pick untouched."""
        folder = QFileDialog.getExistingDirectory(self, "Locate scraper scripts folder", self.__ui.folder_edit.text())
        if folder:
            self.__ui.folder_edit.setText(folder)

    def __on_reload_clicked(self) -> None:
        """Re-scan the saved folder and refresh the table."""
        shared_scraper_registry().reload()
        self.__refresh_table()

    def __on_open_browser_clicked(self) -> None:
        """Bring up the staged browser's persona, for the user to log in to any site by hand.

        Runs off the GUI thread (#278): starting a browser, especially on a brand-new persona Selenium
        Manager must still fetch a driver for, can take several seconds, and the settings dialog must
        not freeze for them.
        """
        browser = self.__staged_browser()
        folder = shared_scrapers_settings().persona_folder(browser)
        self.__run_persona_action(
            lambda: shared_persona_browser().open_for_login(browser, folder), self.__on_open_finished
        )

    def __on_open_finished(self, error: object) -> None:
        """Report Open the browser's outcome -- see :meth:`__run_persona_action`."""
        self.__set_persona_controls_enabled(True)
        if error is not None:
            QMessageBox.warning(self, "Open the browser", str(error))

    def __on_reset_persona_clicked(self) -> None:
        """Confirm, then delete the staged browser's persona folder -- logging out of every site.

        Also runs off the GUI thread: quitting a live session can itself hang, exactly when the browser
        process it is quitting has stopped responding -- the state a reset is often reached for.
        """
        browser = self.__staged_browser()
        folder = shared_scrapers_settings().persona_folder(browser)
        label = next(name for candidate, name in BROWSER_LABELS if candidate is browser)
        answer = QMessageBox.question(self, "Reset persona", RESET_PERSONA_QUESTION.format(browser=label))
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.__run_persona_action(lambda: shared_persona_browser().reset(browser, folder), self.__on_reset_finished)

    def __on_reset_finished(self, error: object) -> None:
        """Report Reset persona's outcome -- see :meth:`__run_persona_action`."""
        self.__set_persona_controls_enabled(True)
        if error is not None:
            QMessageBox.warning(self, "Reset persona", str(error))

    def __run_persona_action(self, action: Callable[[], None], finished: Callable[[object], None]) -> None:
        """Run ``action`` on the page's `~rehuco_agent.scraping.persona_action.PersonaAction`, on its pool
        thread, disabling the controls it could race with meanwhile -- so one action runs at a time, and
        ``finished`` is the only one waiting. A site link in the table, which stays enabled, asks while one
        runs and is refused: the one action's outcome would otherwise be reported as the other's.

        :param action: the persona call to make.
        :param finished: what to report the outcome to, on the GUI thread.
        """
        if self.__persona_running:
            LOG.info("A browser action is already running; try again once it has finished.")
            return
        self.__persona_running = True
        self.__set_persona_controls_enabled(False)
        self.__persona_finished = finished
        self.__persona_action.start(action)

    def __on_persona_action_finished(self, error: object) -> None:
        """Hand the persona action's outcome to the report :meth:`__run_persona_action` was given last -- the one
        action running, since its controls stay disabled until this.

        :param error: `None` on success, or the failure's message.
        """
        self.__persona_running = False
        self.__persona_finished(error)

    def __set_persona_controls_enabled(self, enabled: bool) -> None:
        """Enable or disable every control an in-flight persona action could race with.

        :param enabled: whether the controls should accept input.
        """
        self.__ui.open_browser_button.setEnabled(enabled)
        self.__ui.reset_persona_button.setEnabled(enabled)
        self.__ui.browser_combo.setEnabled(enabled)
