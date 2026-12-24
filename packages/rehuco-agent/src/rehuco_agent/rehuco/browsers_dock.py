"""The Browsers dock: every browser over the open Root Catalog's cache, each in a sub-dock of its own (#396, #461,
[[plugins#rehuco-dock]]).
"""

import logging
from pathlib import Path
from typing import Final, cast
from uuid import UUID

import PySide6QtAds as QtAds
from borco_pyside.qtads import (
    QtAdsAutoHideButtonSuppressor,
    QtAdsEmptyingGuard,
    QtAdsFocusTracker,
    QtAdsLayout,
    QtAdsPinGuard,
    QtAdsTabContextActions,
    remove_dock_widget,
)
from borco_pyside.theming import ActionIconThemeHandler
from PySide6.QtCore import Signal
from PySide6.QtGui import QAction, QGuiApplication
from PySide6.QtWidgets import QInputDialog, QMainWindow, QMenu, QWidget
from rehuco_core import (
    CatalogField,
    CatalogQuery,
    CatalogRow,
    CatalogUidCondition,
    RehucoFile,
    license_terms_path,
    resource_path,
    server_of,
)

from ..copied_paths import CopiedPath, CopyFormat
from ..dock_maximize import attach_maximize_handler
from ..filter_urls import filter_url_token
from ..glyphs import TAB_CLOSE_GLYPH
from ..settings.catalog_state_store import BrowserState, CatalogStateStore
from .browser_presets import DEFAULT_PRESET, BrowserPreset, browser_presets
from .catalog_rows_loader import CatalogRowsLoad, CatalogRowsLoader
from .catalog_table_model import RowKey
from .file_reveals import reveal_places
from .license_lookup import LicenseLookup
from .root_catalog import RootCatalog
from .root_storage import ROOT_STORAGE_OFFLINE_TOOLTIPS
from .table_browser import TableBrowser

LOG: Final = logging.getLogger(__name__)

NEW_BROWSER_ICON: Final = ":/icons/browser_add.svg"
RENAME_BROWSER_ICON: Final = ":/icons/browser_rename.svg"
CLONE_BROWSER_ICON: Final = ":/icons/browser_clone.svg"

IN_PLACE_LIMIT: Final = 2000
"""The most rows a change may touch and still be read in place; past it, every row is read again. One parameter per
row goes into the query, and a first scan of a big root touches every row it has."""


class BrowsersDock(QMainWindow):  # pylint: disable=too-many-instance-attributes
    """A nested dock shell holding any number of **table browsers** over the resources the open
    :class:`~.root_catalog.RootCatalog`'s ``.rehudb`` cache lists -- and nothing else (#461): the roots are the
    Root Catalog dock's, and this shell has no toolbar. New Table Browser is an action the ``Browsers`` menu and
    this dock's title bar carry; Rename Browser only the menu, since each browser's own Rename and Clone sit on its
    sub-dock's title bar and tab menu.

    **Browsers are the agent's, not the catalog's.** Each is a closable sub-dock named by a stable id, with a name,
    a filter and a header state. They are remembered per catalog, with where every sub-dock sits, in a
    :class:`~rehuco_agent.settings.catalog_state_store.CatalogStateStore` keyed by the rehuco id: read when the
    catalog opens a file and written when it lets one go (:attr:`~.root_catalog.RootCatalog.closing`).
    ``rehuco-core`` and the ``.rehuco`` know nothing of them. A catalog with none saved opens with one default
    browser.

    **The rows are read off the GUI thread and filtered in memory** (#455): a
    :class:`~.catalog_rows_loader.CatalogRowsLoader` reads every row when the catalog's roots changed
    (:attr:`~.root_catalog.RootCatalog.roots_changed`) and the few a change touched when it says which
    (:attr:`~.root_catalog.RootCatalog.rows_changed`) -- every row again when that is more than
    :data:`IN_PLACE_LIMIT` -- and each browser picks what its query matches from the one snapshot -- at once when its
    filter changes, and when a read lands. Until one lands, every browser keeps the rows it shows.

    **A root that cannot be reached keeps its rows, grayed** (#511): each says why when hovered, and is not opened --
    :attr:`open_refused` says why instead. Browsing what the cache retains of such a root is #452.

    :param catalog: the open catalog, whose rows every browser reads.
    :param parent: optional Qt parent.
    :param stylesheet_host: the widget carrying the dock styling for the whole nest -- normally the window's
        outermost ``CDockManager``.
    :param catalog_store: where each catalog's browsers and layout are remembered; the app's own by default.
    """

    open_requested: Signal = Signal(object)
    """Emitted with the key of a resource whose row is double-clicked, as the catalog resolves it
    (:meth:`~rehuco_agent.rehuco.root_catalog.RootCatalog.resource_key`). Typed as plain ``object`` for the reason
    ``DocumentsDock.open_requested`` is."""

    open_refused: Signal = Signal(str)
    """Emitted with why a double-clicked row's resource was not opened: its root cannot be reached (#511)."""

    resource_selected: Signal = Signal(object)
    """Emitted with the ``(root_id, relative)`` key of the **current** browser's one selected row, or ``None`` when
    its selection is not one row (#381) -- the browser's own :attr:`TableBrowser.current_changed`, passed on while
    that browser is the current one. A browser behind another is not being read, so what happens to its rows (a
    rename, a rescan) says nothing about what the reader is looking at. Typed as plain ``object``, as above."""

    refresh_license_requested: Signal = Signal(object)
    """Emitted when *Refresh License* is chosen on a browser's selection (#688), with the ``.rehu`` of each selected row
    the catalog resolves, in the table's order. Typed as plain ``object``, as above."""

    def __init__(
        self,
        catalog: RootCatalog,
        parent: QWidget | None = None,
        *,
        stylesheet_host: QWidget | None = None,
        catalog_store: CatalogStateStore | None = None,
    ) -> None:
        super().__init__(parent)
        self.__catalog: Final = catalog
        self.__catalog_store: Final = catalog_store if catalog_store is not None else CatalogStateStore()

        self.__browsers: Final[dict[QtAds.CDockWidget, TableBrowser]] = {}
        """Every browser's dock, in the order the browsers were added."""
        self.__loader: Final = CatalogRowsLoader(catalog.rows, self)
        self.__loader.loaded.connect(self.__on_loaded)
        self.__license_lookup: Final = LicenseLookup(self)
        """What looks for the license texts a *Copy paths as JSON* names, off the GUI thread (#688)."""
        self.__license_lookup.written.connect(self.__put_on_clipboard)
        self.__offline: dict[UUID, str] = {}
        """Why each root that cannot be reached cannot, by its id."""
        self.__servers: dict[UUID, str] = {}
        """The server each root's files are on, by its id."""
        self.__bookmarked: frozenset[str] = frozenset()
        """The ids of the records bookmarked in the open catalog (:meth:`set_bookmarked`)."""

        self.__dock_manager: Final = QtAds.CDockManager(self)
        self.__focus_tracker: Final = QtAdsFocusTracker(
            self.__dock_manager, close_glyph=TAB_CLOSE_GLYPH, stylesheet_host=stylesheet_host
        )
        # pinning belongs to the window's own docks, and this shell's sub-docks live inside one of them
        QtAdsAutoHideButtonSuppressor(self.__dock_manager)
        # and a pin the button never offered is undone as it happens (#491)
        QtAdsPinGuard(self.__dock_manager, pins=False)
        # never emptied under a floating window, which QtAds would delete with everything in it (#493)
        QtAdsEmptyingGuard(self.__dock_manager)
        self.__maximize_handler: Final = attach_maximize_handler(self.__dock_manager)
        self.__tab_menus: Final = QtAdsTabContextActions(self.__dock_manager)

        self.__new_browser_action: Final = QAction("New Table Browser", self)
        self.__new_browser_action.setToolTip(
            "Add a table browser over this catalog's resources; its menu starts one from a preset."
        )
        self.__presets_menu: Final = self.__make_presets_menu()
        self.__rename_browser_action: Final = QAction("Rename Browser...", self)
        self.__rename_browser_action.setToolTip("Rename the current browser.")
        for action, icon in (
            (self.__new_browser_action, NEW_BROWSER_ICON),
            (self.__rename_browser_action, RENAME_BROWSER_ICON),
        ):
            ActionIconThemeHandler(action, icon)
        self.__new_browser_action.triggered.connect(lambda _checked=False: self.__on_new_browser())
        self.__rename_browser_action.triggered.connect(self.__on_rename_current_browser)

        self.__focus_tracker.current_dock_changed.connect(self.__update_enablement)
        catalog.opened.connect(self.__open_browsers)
        catalog.closing.connect(self.__on_closing)
        catalog.roots_changed.connect(self.__refresh)
        catalog.rows_changed.connect(self.__update_in_place)
        catalog.root_reachable.connect(self.__on_root_reachable)
        catalog.rehuco_path_changed.connect(self.__update_enablement)
        self.__update_enablement()

    # region the browsers

    @property
    def title_bar_actions(self) -> list[QAction]:
        """What the dock holding this shell shows on its title bar: New Table Browser. Not Rename Browser -- the
        current browser's own title bar already carries its Rename."""
        return [self.__new_browser_action]

    @property
    def browsers(self) -> tuple[TableBrowser, ...]:
        """Every browser, in the order they were added."""
        return tuple(self.__browsers.values())

    @property
    def loading(self) -> bool:
        """Whether a read of the rows is out, its answer not shown yet."""
        return self.__loader.busy

    def open_browsers(self) -> tuple[TableBrowser, ...]:
        """Every browser whose sub-dock is open, in the order they were added -- the set the Browsers menu lists."""
        return tuple(browser for dock, browser in self.__browsers.items() if not dock.isClosed())

    def focused_browser(self) -> TableBrowser | None:
        """The browser the Browsers menu checks: :attr:`current_browser`, under the name its menu reads it by."""
        return self.current_browser

    def focus_browser(self, browser: TableBrowser) -> None:
        """Show ``browser``'s sub-dock, bring its tab to the front and make it the current one.

        :param browser: one of :attr:`browsers`.
        """
        dock = self.browser_dock(browser)
        dock.toggleView(True)
        dock.setAsCurrentTab()
        self.__focus_tracker.set_current_dock(dock)

    @property
    def current_browser(self) -> TableBrowser | None:
        """The browser whose sub-dock is the focus tracker's current one, or ``None`` while none is. The preview
        shows this browser's selection (:attr:`resource_selected`, #381)."""
        current = self.__focus_tracker.current_dock
        return None if current is None else self.__browsers.get(current)

    def browser_dock(self, browser: TableBrowser) -> QtAds.CDockWidget:
        """The sub-dock holding ``browser``.

        :param browser: one of :attr:`browsers`.
        :returns: its dock.
        """
        return next(dock for dock, held in self.__browsers.items() if held is browser)

    def set_filter_token(self, field: CatalogField, value: str) -> bool:
        """Filter the current browser on ``value`` in ``field``, replacing any filter on that field it had
        ([[plugins#rehuco-dock]]): what a click-to-filter link and the Roots view's folder filter do.

        The current browser is the focused one, else the first one open -- every sub-dock of this shell is a browser,
        so none is current only while none is on screen or focus never settled on one. With none open, a default
        browser is opened to carry the filter.

        :param field: the field to filter on.
        :param value: the value, as its resource spells it.
        :returns: whether it was set; never while no catalog is open.
        """
        if self.__catalog.file is None:
            return False
        browser = self.__filter_target()
        if browser is None:
            browser = self.__new_browser()
        else:
            self.focus_browser(browser)
        browser.set_token(field.value, value)
        return True

    def apply_filter_url(self, url: str) -> bool:
        """Set the filter a click-to-filter link stands for on the current browser (:meth:`set_filter_token`).

        :param url: a ``filter://`` link ([[plugins#filter-urls]]).
        :returns: whether a filter was set; not for a link that names none, nor while no catalog is open.
        """
        token = filter_url_token(url)
        if token is None:
            LOG.warning("Not a filter link: %s", url)
            return False
        return self.set_filter_token(*token)

    @property
    def new_browser_action(self) -> QAction:
        """Adds a table browser."""
        return self.__new_browser_action

    @property
    def presets_menu(self) -> QMenu:
        """New Table Browser's menu: one entry per :func:`~.browser_presets.browser_presets`."""
        return self.__presets_menu

    @property
    def rename_browser_action(self) -> QAction:
        """Renames the current browser."""
        return self.__rename_browser_action

    def ask_browser_name(self, current: str, title: str = "Rename Browser") -> str | None:
        """Ask for a browser's name; the one modal behind a rename and a clone, so a test replaces it per instance.

        :param current: the name the box opens on.
        :param title: the box's title.
        :returns: the typed name, or ``None`` if the box was canceled.
        """
        name, accepted = QInputDialog.getText(self, title, "Name:", text=current)
        return name if accepted else None

    def __filter_target(self) -> TableBrowser | None:
        """The browser a filter set from outside lands on; see :meth:`set_filter_token`.

        :returns: the browser, or ``None`` while none is open.
        """
        if self.current_browser is not None:
            return self.current_browser
        opened = self.open_browsers()
        return opened[0] if opened else None

    def __update_enablement(self) -> None:
        """Enable New Browser while a catalog is open to hold it, and Rename Browser while a browser is the current
        sub-dock."""
        self.__new_browser_action.setEnabled(self.__catalog.file is not None)
        self.__rename_browser_action.setEnabled(self.current_browser is not None)

    # endregion

    # region reading the rows

    def __refresh(self) -> None:
        """Read every row again, on the loader, and which roots cannot be reached."""
        self.__set_offline(self.__catalog.unreachable_roots())
        if self.__catalog.file is not None:
            self.__loader.refresh(list(self.__catalog.root_paths()))

    def __update_in_place(self, affected: set[int]) -> None:
        """Read again the rows a change touched, on the loader -- or every row, when it touched more than an update in
        place is worth (:data:`IN_PLACE_LIMIT`): a first scan of a big root.

        :param affected: the ids of every row the change may have touched.
        """
        if self.__catalog.file is None:  # pragma: no cover  (only announced with a file open)
            return
        if len(affected) > IN_PLACE_LIMIT:
            self.__loader.refresh(list(self.__catalog.root_paths()))
        else:
            self.__loader.update(affected)

    def __on_root_reachable(self, root_id: UUID, reachable: bool) -> None:
        """Gray a root's rows, or draw them as usual again, as its notifier says (#511).

        :param root_id: the root.
        :param reachable: whether its folder can be reached.
        """
        offline = set(self.__offline)
        if reachable:
            offline.discard(root_id)
        else:
            offline.add(root_id)
        self.__set_offline(frozenset(offline))

    def __set_offline(self, root_ids: frozenset[UUID]) -> None:
        """Remember which roots cannot be reached, with why, and gray their rows in every browser.

        :param root_ids: the roots that cannot be reached.
        """
        mapped = self.__catalog.mapped_roots()
        storages = {root.root_id: root.storage for root in mapped}
        self.__servers = {root.root_id: server_of(root.location) for root in mapped}
        self.__offline = {
            root_id: ROOT_STORAGE_OFFLINE_TOOLTIPS[storages[root_id]] for root_id in root_ids if root_id in storages
        }
        for browser in self.__browsers.values():
            self.__show_rows_state(browser)

    def set_bookmarked(self, uids: frozenset[str]) -> None:
        """Mark the bookmarked records in every browser, those opened later included ([[plugins#bookmarks]], #785), and
        bring those filtered by it up to date (#786): only the rows whose record was bookmarked or let go change, where
        they stand, so a selection survives.

        :param uids: the ids of every record in the open catalog's bookmarks.
        """
        changed = CatalogUidCondition(self.__bookmarked ^ uids, True)
        self.__bookmarked = uids
        outdated = [browser for browser in self.__browsers.values() if browser.set_bookmarked(uids)]
        if not outdated:
            return
        snapshot = self.__loader.snapshot
        affected = {row.resource_id for row in snapshot.select(CatalogQuery(uid_conditions=(changed,)))}
        for browser in outdated:
            if len(affected) > IN_PLACE_LIMIT:
                self.__fill(browser)
            else:
                browser.update_rows(affected, snapshot.select(browser.query, affected))

    def __show_rows_state(self, browser: TableBrowser) -> None:
        """Tell a browser's model what its rows alone do not say: which roots cannot be reached, which server each is on
        and which records are bookmarked.

        :param browser: the browser.
        """
        browser.model.set_offline_roots(self.__offline)
        browser.model.set_servers(self.__servers)
        browser.set_bookmarked(self.__bookmarked)

    def __on_loaded(self, load: CatalogRowsLoad) -> None:
        """Show what a read brought in every browser: all its rows anew after a read of every row; after a read of a
        few, those rows changed, moved, inserted or removed where they stand -- never a reset (#379).

        :param load: the read's answer.
        """
        snapshot, affected = load.snapshot, load.affected
        # one pick per distinct query, browsers filtering alike sharing it
        matching: dict[CatalogQuery, list[CatalogRow]] = {}
        for browser in self.__browsers.values():
            self.__show_rows_state(browser)
            if browser.query not in matching:
                matching[browser.query] = snapshot.select(browser.query, affected)
            if affected is None:
                browser.set_rows(matching[browser.query], snapshot.root_ids, catalog=snapshot.ids)
            else:
                browser.update_rows(affected, matching[browser.query])

    def __fill(self, browser: TableBrowser) -> None:
        """Show one browser the rows its query picks from the last read: after that read, or for a browser added
        since or whose filter changed.

        :param browser: the browser.
        """
        snapshot = self.__loader.snapshot
        self.__show_rows_state(browser)
        browser.set_rows(snapshot.select(browser.query), snapshot.root_ids)

    # endregion

    def detach(self) -> None:
        """Hear no more from a license lookup still out on a share, before the window goes (#688)."""
        self.__license_lookup.stop()

    # region opening and closing a catalog's browsers

    def __open_browsers(self, file: RehucoFile) -> None:
        """Build ``file``'s browsers as the catalog remembered them -- one default one if it remembered none --
        and put every sub-dock back where it sat. Their rows are read when the catalog says its
        :attr:`~.root_catalog.RootCatalog.roots_changed`, right after.

        The layout defines the browsers (#102): each sub-dock's entry carries its browser, which is built as the
        restore reaches it.

        :param file: the catalog just opened.
        """
        state = self.__catalog_store.load(file.rehuco_id)
        # every browser of the catalog is built from the layout and placed as it is added, so none is unnamed
        QtAdsLayout(self.__dock_manager, pins=False).restore(
            state.layout, place_unnamed=lambda dock: None, create_dock=self.__create_browser_dock
        )
        if not self.__browsers:
            self.__add_browser(TableBrowser())
        self.__maximize_handler.maximize_named(state.maximized_dock)
        self.__update_enablement()

    def __create_browser_dock(self, name: str, state: bytes | None) -> QtAds.CDockWidget | None:
        """Build the browser a restored layout names, from what its entry carries.

        :param name: the sub-dock's object name -- the browser's id.
        :param state: the entry's :class:`BrowserState`, as bytes.
        :returns: the browser's sub-dock, or ``None`` if the entry carries no browser of that id.
        """
        saved = BrowserState.from_bytes(state) if state is not None else None
        if saved is None or str(saved.browser_id) != name:
            return None
        return self.__add_browser(TableBrowser(saved))

    def __on_closing(self, file: RehucoFile) -> None:
        """Remember ``file``'s browsers and layout, then close every browser.

        :param file: the catalog being let go.
        """
        self.__remember_catalog(file)
        self.__loader.cancel()
        for dock in list(self.__browsers):
            self.__remove_browser(dock)
        self.__update_enablement()

    def __remember_catalog(self, file: RehucoFile) -> None:
        """Write ``file``'s browsers, and where every sub-dock sits, to the catalog store.

        :param file: the catalog being left.
        """
        with self.__maximize_handler.unmaximized():
            layout = QtAdsLayout(self.__dock_manager).save(self.__browser_state)
        self.__catalog_store.save_browsers(file.rehuco_id, layout, self.__maximize_handler.maximized_name)

    def __browser_state(self, dock: QtAds.CDockWidget) -> bytes | None:
        """What a browser's sub-dock entry carries: the browser itself.

        :param dock: one of this shell's sub-docks.
        :returns: its browser's :class:`BrowserState`, as bytes.
        """
        browser = self.__browsers.get(dock)
        return browser.state().to_bytes() if browser is not None else None

    # endregion

    # region one browser

    def __add_browser(self, browser: TableBrowser, *, beside: QtAds.CDockWidget | None = None) -> QtAds.CDockWidget:
        """Put ``browser`` in a closable sub-dock named by its id, with its own actions on the dock's title bar and
        tab menu.

        :param browser: the browser to show.
        :param beside: the sub-dock whose tab strip to join; see :meth:`__place`.
        :returns: its sub-dock.
        """
        features = QtAds.CDockWidget.DockWidgetFeature
        dock = QtAds.CDockWidget(self.__dock_manager, browser.name)
        dock.setObjectName(str(browser.browser_id))
        # [x] deletes the browser, which is this shell's to do: QtAds would only hide it
        dock.setFeatures(
            features.CustomCloseHandling
            | features.DockWidgetClosable
            | features.DockWidgetFocusable
            | features.DockWidgetMovable
        )
        dock.setWidget(browser)
        dock.setTitleBarActions(self.__browser_actions(dock))
        # registered before it is placed: placing it can make it the current sub-dock, and whoever hears that asks
        # which browser it is
        self.__browsers[dock] = browser  # pylint: disable=unsupported-assignment-operation
        self.__place(dock, beside)
        browser.row_activated.connect(self.__on_row_activated)
        browser.copy_paths_requested.connect(self.__copy_paths)
        browser.refresh_license_requested.connect(self.__refresh_license)
        browser.reveal_requested.connect(self.__reveal)

        browser.query_changed.connect(lambda: self.__fill(browser))
        browser.current_changed.connect(lambda key: self.__on_current_changed(browser, key))
        dock.closeRequested.connect(lambda: self.__close_browser(dock))
        return dock

    def __on_current_changed(self, browser: TableBrowser, key: object) -> None:
        """Pass a browser's selection on as :attr:`resource_selected`, when it is the current browser's (#381).

        :param browser: the browser whose selection changed.
        :param key: its one selected row's ``(root_id, relative)``, or ``None``.
        """
        if browser is self.current_browser:
            self.resource_selected.emit(key)

    def __on_row_activated(self, row: object) -> None:
        """Ask for a double-clicked row's resource to be opened, by the key the catalog resolves it to.

        :param row: the row's ``(root_id, relative)``, as the object-typed relay carried it.
        """
        self.open_row(cast(RowKey, row))

    def open_row(self, row: RowKey) -> None:
        """Ask for a catalog row's resource to be opened, as a double-click on it does -- by the key the catalog
        resolves it to, or refused with why when its root cannot be reached (#700: a log link opens its record so).

        :param row: the row's ``(root_id, relative)``.
        """
        root_id, relative = row
        reason = self.__offline.get(root_id)
        if reason is not None:
            self.open_refused.emit(reason)
            return
        key = self.__catalog.resource_key(root_id, relative)
        if key is not None:
            self.open_requested.emit(key)

    def __copy_paths(self, rows: object, copy_format: object, assets: object) -> None:
        """Put the paths of a browser's selected resources on the clipboard as plain text (#646), never as a file list:
        a directory-scoped record's folder, a standalone record's file. A row the catalog no longer resolves -- its
        root gone from the file -- is left out; an offline root's is not, since its path needs no read.

        **A format that names licenses waits for a worker** (#688): whether an asset has a ``.rehuterms`` is a question
        for its disk, which may be a share, so the clipboard is set once it answers; a later copy of either format
        outdates one still out. An asset under a root that cannot be reached is not asked about -- every question would
        wait for the share to time out -- and is listed by its path alone. Any other format is put down at once.

        :param rows: the rows' ``(root_id, relative)`` keys, in the table's order, as the object-typed relay carried
            them.
        :param copy_format: the :class:`~rehuco_agent.copied_paths.CopyFormat` turning the paths into the text.
        :param assets: which of the rows are assets, for a format that names licenses.
        """
        chosen = cast(CopyFormat, copy_format)
        found = cast(frozenset[RowKey], assets)
        copied: list[CopiedPath] = []
        for row in cast(tuple[RowKey, ...], rows):
            key = self.__catalog.resource_key(*row)
            if key is not None:
                asked = row in found and row[0] not in self.__offline
                copied.append(CopiedPath(resource_path(key.path), license_terms_path(key.path) if asked else None))
        if not copied:
            return
        if chosen.names_licenses:
            self.__license_lookup.start(copied, chosen.write)
        else:
            self.__license_lookup.discard()
            self.__put_on_clipboard(chosen.write(copied))

    @staticmethod
    def __put_on_clipboard(text: str) -> None:
        """Put plain text on the clipboard.

        :param text: the text.
        """
        clipboard = QGuiApplication.clipboard()
        # optional in the binding, never absent in a running GUI application
        if clipboard is not None:  # pragma: no branch
            clipboard.setText(text)

    def __reveal(self, rows: object) -> None:
        """Open a browser's selected resources in the system's file browser (#720): a directory-scoped record's folder
        opened, a standalone record's file selected (``resource_path``). A row whose place this machine does not reach
        -- its root gone from the file, or offline -- opens nothing and is named in the log at INFO.

        :param rows: the rows' ``(root_id, relative)`` keys, in the table's order, as the object-typed relay carried
            them.
        """
        places: list[Path] = []
        for row in cast(tuple[RowKey, ...], rows):
            key = self.__catalog.resource_key(*row)
            if key is None:
                LOG.info("%s is not opened in the file browser: its root is not in the catalog", row[1])
            elif row[0] in self.__offline:
                LOG.info("%s is not opened in the file browser: its root cannot be reached", key.path)
            else:
                places.append(resource_path(key.path))
        reveal_places(self, places)

    def __refresh_license(self, rows: object) -> None:
        """Hand the ``.rehu`` of a browser's selected rows to *Refresh License* (#688): a row the catalog no longer
        resolves -- its root gone from the file -- is left out.

        :param rows: the rows' ``(root_id, relative)`` keys, in the table's order, as the object-typed relay carried
            them.
        """
        keys = (self.__catalog.resource_key(*row) for row in cast(tuple[RowKey, ...], rows))
        records: tuple[Path, ...] = tuple(key.path for key in keys if key is not None)
        if records:
            self.refresh_license_requested.emit(records)

    def __place(self, dock: QtAds.CDockWidget, beside: QtAds.CDockWidget | None = None) -> None:
        """Add a browser's sub-dock to the manager: into the tab strip of ``beside``, else of the first browser that
        is on screen, else as the manager's first area; and give its tab its actions.

        :param dock: the browser's sub-dock, not on the manager.
        :param beside: the sub-dock whose tab strip to join.
        """
        anchor = (
            beside
            if beside is not None
            else next((other for other in self.__browsers if other.dockAreaWidget() is not None), None)
        )
        area = None if anchor is None else anchor.dockAreaWidget()
        if area is not None:
            self.__dock_manager.addDockWidget(QtAds.CenterDockWidgetArea, dock, area)
        else:
            self.__dock_manager.addDockWidget(QtAds.CenterDockWidgetArea, dock)
        self.__tab_menus.add(dock, dock.titleBarActions(), lambda: self.__focus_tracker.set_current_dock(dock))

    def __browser_actions(self, dock: QtAds.CDockWidget) -> list[QAction]:
        """Rename and Clone for ``dock``'s browser, bound to that dock whichever one is current. Deleting is its [x].

        :param dock: the browser's sub-dock.
        :returns: the actions, in menu order.
        """
        rename = QAction("Rename...", dock)
        rename.triggered.connect(lambda: self.__rename_browser(dock))
        clone = QAction("Clone...", dock)
        clone.triggered.connect(lambda: self.__clone_browser(dock))
        for action, icon in ((rename, RENAME_BROWSER_ICON), (clone, CLONE_BROWSER_ICON)):
            ActionIconThemeHandler(action, icon)
        return [rename, clone]

    def __remove_browser(self, dock: QtAds.CDockWidget) -> None:
        """Take ``dock`` off the manager and delete it, with its browser.

        :param dock: the browser's sub-dock.
        """
        self.__browsers.pop(dock, None)
        remove_dock_widget(self.__dock_manager, dock)
        dock.deleteLater()

    def __make_presets_menu(self) -> QMenu:
        """Give New Table Browser its menu of presets (#400): a click on the action is still a default browser, and
        the action carries the menu wherever it sits -- a title bar's drop-down, a submenu of ``Browsers``.

        :returns: the menu.
        """
        menu = QMenu(self)
        for preset in browser_presets():
            action = menu.addAction(preset.label)
            action.triggered.connect(lambda _checked=False, preset=preset: self.__on_new_browser(preset))
        self.__new_browser_action.setMenu(menu)
        return menu

    def __on_new_browser(self, preset: BrowserPreset = DEFAULT_PRESET) -> None:
        """Add a table browser as ``preset`` starts one and make it current.

        :param preset: what it starts as.
        """
        if self.__catalog.file is not None:
            self.__new_browser(preset)

    def __new_browser(self, preset: BrowserPreset = DEFAULT_PRESET) -> TableBrowser:
        """Add a table browser as ``preset`` starts one, filled, and make it current.

        :param preset: what it starts as.
        :returns: the new browser.
        """
        browser = TableBrowser(preset=preset)
        dock = self.__add_browser(browser)
        self.__fill(browser)
        self.__focus_tracker.set_current_dock(dock)
        return browser

    def __on_rename_current_browser(self) -> None:
        """Rename the current browser, if one is."""
        current = self.__focus_tracker.current_dock
        if current in self.__browsers:
            self.__rename_browser(cast(QtAds.CDockWidget, current))

    def __rename_browser(self, dock: QtAds.CDockWidget) -> None:
        """Ask for a new name for ``dock``'s browser and set it: on the dock's ``windowTitle`` and the browser.
        Never the dock's ``objectName`` -- ``CDockManager`` keys its registry by the name a dock was added under,
        and a changed one dangles (#364). An empty or unchanged name is a cancel.

        :param dock: the browser's sub-dock.
        """
        browser = self.__browsers[dock]
        name = self.ask_browser_name(browser.name)
        name = name.strip() if name is not None else ""
        if name and name != browser.name:
            browser.name = name
            dock.setWindowTitle(name)

    def __clone_browser(self, dock: QtAds.CDockWidget) -> None:
        """Ask for a name and add a copy of ``dock``'s browser -- the same filter and columns -- beside it.

        :param dock: the sub-dock of the browser to copy.
        """
        source = self.__browsers[dock]
        name = self.ask_browser_name(f"{source.name} copy", "Clone Browser")
        name = name.strip() if name is not None else ""
        if not name:
            return
        clone = TableBrowser(source.clone_state(name))
        clone_dock = self.__add_browser(clone, beside=dock)
        self.__fill(clone)
        self.__focus_tracker.set_current_dock(clone_dock)

    def __close_browser(self, dock: QtAds.CDockWidget) -> None:
        """Delete ``dock``'s browser, as its [x] asks: a browser is only a view, so nothing is asked first.

        :param dock: the browser's sub-dock.
        """
        if dock in self.__browsers:
            self.__remove_browser(dock)
            self.__update_enablement()

    # endregion
