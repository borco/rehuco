"""Top-level `QtAds` dock-in-dock shell hosting the open-documents area ([[plugins#toolkit-surfaces]])."""

# the window wires together every top-level surface the app has -- docks, actions, dialogs, the task
# queue -- and that is one cohesive job; splitting it to dodge a line-count cap would scatter the wiring
# rather than clarify it (same precedent as test_rehu_document_model.py, [[appendices.code-conventions]])
# pylint: disable=too-many-lines

import logging
import sys
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any, Final, cast, override
from uuid import UUID

import PySide6QtAds as QtAds
from borco_core import absolute_path
from borco_core.logging import LogScope
from borco_pyside.logging import LogWidget
from borco_pyside.qtads import (
    QtAdsFloatingShowGuard,
    QtAdsFocusTracker,
    QtAdsLayout,
    QtAdsLoneTabHider,
    QtAdsPinGuard,
    QtAdsPinSideHandler,
)
from borco_pyside.shortcuts import BindingRole
from borco_pyside.theming import ActionIconThemeHandler, ThemeManager, ThemeMenu, ThemeModel
from borco_pyside.widgets import MessageBannerSeverity, ToolBarStretch
from PySide6.QtCore import QByteArray, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QCloseEvent, QIcon, QShowEvent
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QMainWindow,
    QMenu,
    QMessageBox,
    QSystemTrayIcon,
    QWidget,
    QWidgetAction,
)
from rehuco_core import (
    DEFAULT_CHECKSUM_TRUST,
    DEFAULT_DELETER_PROVIDER,
    DEFAULT_PLUGIN_REGISTRY,
    DEFAULT_RECORD_MOVE_HOST,
    DEFAULT_RENAME_COORDINATOR,
    DEFAULT_TEMPORARY_FOLDER_NAMING,
    REHUCO_SUFFIX,
    SAVE_RECORD_KIND,
    CatalogField,
    JobState,
    PassedOverFolders,
    RehucoRoot,
    SweepChecksumsJob,
    TaskQueue,
    is_directory_scoped,
    path_key,
)
from rehuco_core.access import Catalog, ChangeFeed, KeyRelocation, Records, ResourceKey
from rehuco_core.notify import RootNotifiers
from rehuco_core.scraping.sites.fab_license_texts import FabLicenseTexts, fetch_public_json

from .app_logging import (
    LOG_VIEW_ICON_RESOURCE,
    build_log_widget,
    shared_log_bridge,
    shared_log_link_relay,
    shared_window_log,
)
from .archives import ARCHIVE_EXTENSIONS
from .bookmarks.bookmark_opener import BookmarkOpener
from .bookmarks.bookmark_paths import BookmarkPaths
from .bookmarks.bookmark_records import BookmarkRecords
from .bookmarks.bookmarker import Bookmarker
from .bookmarks.bookmarks_dock import BookmarksDock
from .bookmarks.bookmarks_menu import BookmarksMenu
from .bookmarks.bookmarks_notices import BookmarksNotices
from .bookmarks.bookmarks_store import shared_bookmarks_store
from .bookmarks.bookmarks_toolbar import BookmarksToolBar
from .commands import (
    CLOSE_ALL,
    CLOSE_DOCUMENT,
    CLOSE_MISSING,
    CONNECT_DEVICE,
    CYCLE_THEME,
    IMAGE_PREVIEWS,
    IMPORT_LEGACY_CATALOG,
    NEW_REHUCO,
    OPEN_COMPANION,
    OPEN_FOLDER,
    OPEN_PERSONA_BROWSER,
    OPEN_REHU,
    OPEN_REHUCO,
    QUIT,
    REDACT_IMAGES,
    SAVE_ALL,
    TOGGLE_LOCAL_NODE,
    TOGGLE_WEB_SERVER,
    shared_command_registry,
)
from .connect_device import ConnectDevice
from .dialogs.balance_buckets_dialog import BalanceBucketsDialog
from .dialogs.catalog_caches_dialog import CatalogCachesDialog
from .dialogs.conversion_backups_dialog import ConversionBackupsDialog
from .dialogs.import_legacy_catalog_wizard import ImportLegacyCatalogWizard
from .dialogs.library_wizard_dialog import LibraryWizardDialog
from .dock_maximize import attach_maximize_handler
from .documents.app_move_host import AppMoveHost
from .documents.confirm_and_save_dirty import confirm_and_save_dirty
from .documents.document_command_router import DocumentCommandRouter
from .documents.document_registry import DocumentRegistry
from .documents.document_sessions import (
    PLAYBACK_WRITE_TIMEOUT,
    DocumentSessions,
    DocumentSessionsHost,
    load_first_session,
)
from .documents.document_sub_docks import LOG_DOCK_MIN_HEIGHT
from .documents.document_widget import DocumentWidget
from .documents.documents_dock import DocumentsDock
from .documents.move_landings import MoveLandings
from .documents.pending_move import finish_replaced
from .documents.pending_saves import PendingSaves
from .documents.rehu_document_menu_entry import RehuDocumentMenuEntry
from .documents.rehu_document_model import RehuDocumentModel, key_label
from .documents.save_or_prompt_retry import save_or_prompt_retry
from .documents.unsaved_changes import UnsavedChanges
from .fields.type_field import type_label
from .glyphs import TAB_CLOSE_GLYPH
from .logged_banner import LoggedBanner, Notice
from .main_window_ui import Ui_MainWindow
from .node_host import NodeHost
from .node_network_access import NodeNetworkAccess
from .node_status_indicator import NodeStatusIndicator
from .node_toggle import NodeToggle
from .recycle_bin_deleter import configured_deleter
from .rehuco import BrowsersDock, RootCatalog, RootsPanel
from .rehuco.catalog_table_model import RowKey
from .rehuco.license_refresh import LicenseRefresh
from .rehuco.license_update import LicenseUpdate
from .rehuco.license_update_relay import shared_license_update_relay
from .rehuco.log_link_opener import LogLinkOpener
from .rehuco.map_roots_dialog import MapRootsDialog
from .rehuco.root_holds import RootHolds
from .rehuco.selection_preview import SelectionPreview
from .rehuco.table_browser import TableBrowser
from .remembered_paths import RememberedPaths
from .resource_events import ResourceEvents
from .scraping.library_scan_job import LibraryScanTarget
from .scraping.persona_browser_button import PersonaBrowserButton
from .scraping.scraper_wizard import ScraperWizard
from .scraping.scraper_wizard_registry import register_library_scan_kind, shared_scraper_wizard_registry
from .settings.checksum_settings import shared_checksum_settings
from .settings.checksum_trust_store import checksum_trust_path
from .settings.document_session_settings import DocumentSessionSettings, SessionKey
from .settings.excluded_files_settings import shared_excluded_files_settings
from .settings.identity_settings import shared_identity_settings
from .settings.image_viewer_settings import shared_image_viewer_settings
from .settings.library_wizard_settings import shared_library_wizard_settings
from .settings.logs_settings import shared_logs_settings
from .settings.main_window_settings import TOOLBARS_STATE_VERSION, MainWindowSettings
from .settings.move_settings import shared_move_settings
from .settings.node_settings import shared_node_settings
from .settings.persistent_settings import persistent_settings
from .settings.recent_files_settings import RecentFilesSettings
from .settings.reference_images_settings import shared_reference_images_settings
from .settings.rehuco_settings import RehucoSettings
from .settings.root_catalog_settings import shared_root_catalog_settings
from .settings.session_restore_settings import SessionRestoreSettings
from .settings.tasks_settings import TasksSettings
from .settings.theme_settings import ThemeSettings
from .settings.tool_discovery import shared_tool_discovery
from .settings.tools_settings import shared_tools_settings
from .settings.tray_settings import shared_tray_settings
from .settings.ui.catalog_caches_page import CatalogCachesPage
from .settings.ui.checksums_page import ChecksumsPage
from .settings.ui.descriptions_page import DescriptionsPage
from .settings.ui.files_page import FilesPage
from .settings.ui.identity_page import IdentityPage
from .settings.ui.images_display_page import ImagesDisplayPage
from .settings.ui.images_files_page import ImagesFilesPage
from .settings.ui.local_node_page import LocalNodePage
from .settings.ui.location_replacements_page import LocationReplacementsPage
from .settings.ui.location_templates_page import LocationTemplatesPage
from .settings.ui.logs_page import LogsPage
from .settings.ui.new_root_presets_page import NewRootPresetsPage
from .settings.ui.redaction_page import RedactionPage
from .settings.ui.root_catalog_page import RootCatalogPage
from .settings.ui.root_layout_templates_page import RootLayoutTemplatesPage
from .settings.ui.scrapers_page import ScrapersPage
from .settings.ui.screenshot_patterns_page import ScreenshotPatternsPage
from .settings.ui.session_page import SessionPage
from .settings.ui.settings_dialog import SettingsDialog
from .settings.ui.settings_page import SettingsPage
from .settings.ui.shortcuts_page import ShortcutsPage
from .settings.ui.system_integration_page import SystemIntegrationPage
from .settings.ui.tasks_page import TasksPage
from .settings.ui.tools_page import ToolsPage
from .settings.ui.videos_extensions_page import VideosExtensionsPage
from .settings.ui.videos_player_page import VideosPlayerPage
from .settings.ui.videos_probe_page import VideosProbePage
from .tasks import (
    AlreadyQueued,
    NeedsALookIndicator,
    PendingSavesIndicator,
    QuitChoice,
    QuitQuestion,
    QuitScheduler,
    TaskQueueStatusIndicator,
    TaskQueueStore,
    TaskQueueWidget,
)
from .tasks.task_row_delegate import UNCLEAN_DONE, TaskRowKey, saved_row_key
from .tray_icon import TrayIcon

LOG: Final = logging.getLogger(__name__)

SETTINGS_DIALOG_OBJECT_NAME: Final = "settings_dialog"
"""The Settings dock's ``objectName`` -- its identity in the outer `CDockManager`'s saved layout.

Still spelled *dialog*, and deliberately: the value keys the dock's remembered pin side under
:data:`DOCK_PIN_SIDES_GROUP` (#279), which no version guards, so a rename would silently orphan that --
and it is the name every saved layout carries, so a renamed dock would come back at its built place."""

SETTINGS_DOCK_TITLE: Final = "Settings"

DOCK_PIN_SIDES_GROUP: Final = "dock_pin_sides"
"""Settings group holding one remembered pin side per main dock, keyed by its object name
(#279). Each dock's side is written by its own `QtAdsPinSideHandler`; a dock nobody has pinned
has no key here at all, so `DEFAULT_PIN_SIDE` keeps deciding where its first pin goes."""

SETTINGS_ICON_RESOURCE: Final = ":/icons/app_settings.svg"

DOCUMENTS_DOCK_OBJECT_NAME: Final = "documents_dock"
"""The documents area's own ``objectName`` on the outer `CDockManager` (#268).

A fixed literal, like the log and task queue docks': this dock is the *area* open documents live in, not
one of them, so nothing here derives from a path and nothing resyncs on a rename (#52's dock-identity
resync belongs to the nested docks inside it)."""

DOCUMENTS_DOCK_TITLE: Final = "Documents"

DOCUMENTS_VIEW_ICON_RESOURCE: Final = ":/icons/documents_view.svg"

BOTTOM_DOCK_HEIGHT_SHARE: Final = 0.2
"""How much of a **fresh** layout's height each bottom dock (Log, Tasks) gets, the Documents dock
keeping the rest -- see :meth:`MainWindow.__seed_bottom_dock_heights` for why a default has to be
seeded at all now that there is no central widget to expand.

A fifth each: enough rows to read a log or watch a queue without the thing they are about becoming
the smaller half, and only a starting point -- the splitter is draggable and what the user drags it
to is what the saved layout carries from then on."""

LOG_DOCK_OBJECT_NAME: Final = "log_dock"
"""The app-wide log dock's ``objectName`` -- its identity in the outer `CDockManager`'s saved layout.

A fixed literal, like the settings dock's: this is the one dock on that manager that is not about a
document, so nothing here derives from a path and nothing resyncs on a rename (#52's dock-identity
resync is document-scoped)."""

LOG_DOCK_TITLE: Final = "Log"

TASK_QUEUE_DOCK_OBJECT_NAME: Final = "task_queue_dock"
"""The app-wide task queue dock's ``objectName`` -- a fixed literal, the same reason the log dock's is
(#202): this is not a document either, so nothing here resyncs on a rename."""

TASK_QUEUE_DOCK_TITLE: Final = "Tasks"

TASK_VIEW_ICON_RESOURCE: Final = ":/icons/task_view.svg"

REHUCO_DOCK_OBJECT_NAME: Final = "rehuco_dock"
"""The Root Catalog dock's ``objectName`` -- its identity in the outer `CDockManager`'s saved layout and the key
its remembered pin side is stored under (#377). A fixed literal, like the other docks': it is not a
document, so nothing here derives from a path. Kept from when the dock was the browsers' shell too (#461): a
remembered pin side still finds it."""

REHUCO_DOCK_TITLE: Final = "Root Catalog"

REHUCO_VIEW_ICON_RESOURCE: Final = ":/icons/roots_view.svg"
"""The Root Catalog dock's toggle: the Roots view's own icon from when it was a sub-dock (#461)."""

BROWSERS_DOCK_OBJECT_NAME: Final = "browsers_dock"
"""The Browsers dock's ``objectName`` (#461), a fixed literal for the reason :data:`REHUCO_DOCK_OBJECT_NAME` is."""

BROWSERS_DOCK_TITLE: Final = "Browsers"

BROWSERS_VIEW_ICON_RESOURCE: Final = ":/icons/rehuco_view.svg"

BOOKMARKS_DOCK_OBJECT_NAME: Final = "bookmarks_dock"
"""The Bookmarks dock's ``objectName`` (#781), a fixed literal for the reason :data:`REHUCO_DOCK_OBJECT_NAME` is."""

BOOKMARKS_DOCK_TITLE: Final = "Bookmarks"

BOOKMARKS_VIEW_ICON_RESOURCE: Final = ":/icons/bookmarks.svg"

REHUCO_FILE_FILTER: Final = "Root Catalog Files (*.rehuco);;All Files (*)"

NO_CATALOG_TO_FILTER_MESSAGE: Final = "Open a Root Catalog to filter by this value."
"""What the status bar says when a click-to-filter link has no catalog to filter ([[plugins#filter-urls]])."""

STATUS_MESSAGE_TIMEOUT_MS: Final = 5000
"""How long a one-off status message stays up."""

IMAGE_PREVIEWS_ICON_RESOURCE: Final = ":/icons/image_previews.svg"

TRAY_ICON_RESOURCE: Final = ":/icons/rehuco-agent.svg"
"""qrc path to the tray icon (#205) -- the app's own icon, the same one `Application.__init__` sets
as the window icon; a tray icon distinguishing itself from every other running app is `QSystemTrayIcon`'s
whole point, and no dedicated asset says anything a second icon design would."""

THEME_DEFAULT_ICON: Final = ":/icons/theme_auto.svg"
"""Shown for the follow-system theme mode (``Qt.ColorScheme.Unknown``) -- on the toolbar's
3-state cycling action (:class:`~borco_pyside.theming.ThemeManager`) and the ``View`` menu's
``Default`` entry (:class:`~borco_pyside.theming.ThemeMenu`) alike, #57."""

THEME_LIGHT_ICON: Final = ":/icons/theme_light.svg"
"""Shown for the light theme mode (``Qt.ColorScheme.Light``), same two consumers as
:data:`THEME_DEFAULT_ICON`."""

THEME_DARK_ICON: Final = ":/icons/theme_dark.svg"
"""Shown for the dark theme mode (``Qt.ColorScheme.Dark``), same two consumers as
:data:`THEME_DEFAULT_ICON`."""


def location_group_title(main_key: str) -> str:
    """A Locations settings page's title for ``main_key`` (#322): `type_label`, pluralized.

    `type_label` is singular everywhere else it labels a type -- the type radio group, the toolbar
    badge -- because those name *one document's* type. A Locations page is about every resource of a
    type, so its title reads as a group ("Tutorials", not "Tutorial"). A trailing ``s`` is added unless
    `type_label` already ends in one (``"Reference Images"`` needs none); naive for a type this build
    doesn't know the plural of, but no worse than a fixed enumeration once a new plugin's key doesn't
    pluralize in English at all.

    :param main_key: a plugin main key (e.g. ``"tutorial"``).
    :returns: the plural display title.
    """
    label = type_label(main_key)
    return label if label.endswith("s") else f"{label}s"


class MainWindow(QMainWindow):  # pylint: disable=too-many-instance-attributes
    """The single top-level window: a `CDockManager` holding a **Documents** dock around
    :class:`DocumentsDock`, with a **Settings** dock (#47) registered on the same outer manager -- not
    merged into `DocumentsDock`'s own nested one. Six peer docks in all, each placed once and each
    leaving its own visibility to the manager's saved layout, the Settings one included since #307
    (see :meth:`__add_settings_dock`). The **Root Catalog** dock (#377) and the **Browsers** dock (#461) are tabbed
    beside Documents the same way.

    Dock-in-dock (a `CDockManager` inside the Documents dock's `DocumentsDock`, itself inside this
    window's own `CDockManager`) leaves room for a future resource browser to dock alongside the
    open documents ([[packaging-deployment#qml-regression]]) without restructuring this shell -- the
    settings dock is the first thing to actually use that room.
    """

    def __init__(self) -> None:  # pylint: disable=too-many-statements
        super().__init__()
        # first, so every widget built below -- generic ones included, through the installed registry --
        # binds its keys under the user's keymap (#343)
        self.__command_registry: Final = shared_command_registry()

        self.__ui: Final = Ui_MainWindow()
        self.__ui.setupUi(self)
        self.__bind_ui_actions()
        # the display name, not the .ui's "rehuco": a settings dir decorates the name (#494), and the platform
        # appends it to any top-level title that lacks it -- "rehuco - rehuco [dev]" otherwise. A bare
        # QApplication (the tests') sets none, and the .ui's title stands
        self.setWindowTitle(QApplication.applicationDisplayName() or self.windowTitle())
        self.__base_window_title: Final = self.windowTitle()
        # every action __add_open_documents itself added on the last rebuild -- removed and
        # rebuilt from scratch each time, so the rebuild never has to know or guess what's
        # "static" above it (the open and close verbs, their separators, or anything added there later)
        self.__dynamic_documents_menu_actions: Final[list[QAction]] = []
        # the same, for the Browsers menu's open list; its entries are exclusive, and the group is this one for
        # the window's life -- a deleted action leaves it on its own, so a rebuild needs no second group
        self.__dynamic_browsers_menu_actions: Final[list[QAction]] = []
        self.__browsers_menu_group: Final = QActionGroup(self.__ui.browsers_menu)

        # not Final: request_quit sets this before close(), and closeEvent clears it right back --
        # the one thing that overrides tray mode's close-to-tray routing (#205)
        self.__quit_requested = False
        # not Final: set as a scheduled quit's countdown ends, and read and cleared by closeEvent like the flag above,
        # so the close it asks for asks nothing more about the tasks (#770)
        self.__scheduled_quit_due = False
        # not Final: __on_tray_enabled_changed creates/tears it down live as the setting changes
        self.__tray_icon: TrayIcon | None = None
        # the floating dock windows hidden alongside this one by hide_to_tray, waiting for
        # raise_and_activate to put them back -- either hidden by hide_to_tray, or held back by
        # __init__ so a restored floating dock does not reach the screen before this window does
        # (#306). Empty at every other time.
        self.__floating_docks_hidden_with_window: Final[list[QtAds.CFloatingDockContainer]] = []
        # armed for the whole of __init__ and released at the end of it, so nothing this window owns
        # can put a top-level window on screen while the window itself is not up: the layout restore
        # below shows a dock saved as floating-and-open the moment it applies the blob, and merely
        # hiding it again afterward leaves a real, painted flash (#306)
        floating_show_guard = QtAdsFloatingShowGuard()
        shared_tray_settings().enabled_changed.connect(self.__on_tray_enabled_changed)  # type: ignore[attr-defined]
        self.__on_tray_enabled_changed(shared_tray_settings().enabled)
        # the local node (#506): started on a timer once the event loop runs, so the window and the first
        # document never wait for it; stopped first thing in closeEvent once the guards have passed
        self.__node_host: Final = NodeHost(shared_node_settings(), parent=self)
        self.__node_host.start_later()
        self.__node_network_access: Final = self.__make_node_network_access()

        # under the window's banner rather than the window's own central widget, so what concerns the whole window
        # -- roots that overlap (#498) -- shows whichever docks are open, floating or pinned
        self.__dock_manager: Final = QtAds.CDockManager(self.__ui.central_widget)
        self.__ui.central_layout.addWidget(self.__dock_manager, 1)
        # this manager is every nested tracker's stylesheet host, and their sheet zeroes the close
        # icon on *every* tab under it -- its own included -- on the promise that a tracker draws the
        # close glyph in its place. Without a tracker of its own, the outer tabs' [x] was an empty
        # 4 px hit area (measured on screen, #341). It parents itself to the manager it tracks; it is kept (#381)
        # to read which dock is current, since the Browsers dock and the Root Catalog dock may each drive the
        # preview only while the reader is in them
        self.__focus_tracker: Final = QtAdsFocusTracker(self.__dock_manager, close_glyph=TAB_CLOSE_GLYPH)
        # a floating window dropped onto a sidebar pins the nested docks inside it too -- a browser out of
        # Browsers -- and this sends each straight back to its own manager (#491). Parents itself to the manager
        QtAdsPinGuard(self.__dock_manager)
        # the maximize toggle on each outer dock tab (#341): the handler parents itself to
        # the manager, and is kept only so the close-time layout capture can read it un-maximized
        self.__maximize_handler: Final = attach_maximize_handler(self.__dock_manager)
        # the Root Catalog and Browsers docks carry title-bar actions, which keeps their title bar -- tab included --
        # when floated alone; this hides that lone tab (#488, [[appendices.qt-ads#floating-titles]]). Parents itself
        QtAdsLoneTabHider(self.__dock_manager)
        self.__settings_dialog: Final = SettingsDialog()
        # the open catalog is asked of when the page reads, long after the window has built its catalog
        self.__catalog_caches_page: Final = CatalogCachesPage(self.__open_catalog_id)
        self.__catalog_caches_page.manage_requested.connect(self.__on_manage_caches)
        self.__register_settings_pages()
        # after the pages, which follow it: the tools are found once, on a thread of their own, and only verified after
        # (#521)
        shared_tool_discovery().start()
        # after registration, not folded into SettingsDialog.__init__: add_page's own "first page
        # added becomes current" side effect needs every page registered first, or there'd be nothing
        # yet to correct (#228)
        self.__settings_dialog.restore_selected_page()

        # the window's outermost manager styles the whole dock nest: every manager below it -- this
        # dock's own, and one per open document -- would otherwise carry its own copy of QtAds'
        # ~10 KB default stylesheet, re-evaluated per level on every tab switch
        # ([[appendices.qt-ads#per-manager-stylesheet]], #234)
        # the app-wide log surface, built before the docking system that hosts it: the dock is placed in
        # __setup_docking_system, but the widget is this window's for its whole life (#200)
        self.__log_widget: Final = build_log_widget(limit=shared_logs_settings().app_limit)
        # the log the strips outside a document keep their banners' records in, and open on a double-click
        # (#709): the window's own strip, the Roots panel's and every player's
        shared_window_log().attach(self.__log_widget, self.__reveal_log_dock)
        self.__logged_banner: Final = LoggedBanner.for_window(self.__ui.banner)

        # same shape, for the task queue (#202): the engine and its store exist for the window's whole
        # life, restored here -- before the dock that shows them is built -- so the widget's own model
        # seeds itself from an already-restored queue rather than an empty one it would have to be told
        # to re-seed from a moment later
        self.__task_queue: Final = TaskQueue()
        self.__task_queue_store: Final = TaskQueueStore(self.__task_queue)
        # the process-wide trust cache every checksum job and rename already falls back to when built
        # with no `trust=` of its own (#358) -- attaching it here is the whole of the agent's wiring
        DEFAULT_CHECKSUM_TRUST.attach(checksum_trust_path())
        # the discard job resolves its deleter when it runs, through this process-wide provider (#298):
        # installed before the queue is restored, so a discard rebuilt from the saved queue honors the
        # Recycle Bin setting exactly as one enqueued from the dialog does -- a job the registry rebuilt
        # has no window to be handed a deleter through, and coming back to a plain unlink is no restore
        DEFAULT_DELETER_PROVIDER.install(configured_deleter)
        # a record's move finds its roots and its saves through this process-wide host (#339), installed before the
        # queue is restored for the same reason: a move rebuilt from the saved queue has no window to be handed one
        self.__move_host: Final = AppMoveHost(parent=self)
        self.__move_host.follow_queue(self.__task_queue)
        DEFAULT_RECORD_MOVE_HOST.install(self.__move_host)
        # the name of a root's temporary folder when its file has none (#739), installed as early for the same reason;
        # the settings are taken here, on the GUI thread, so a worker asking never builds the shared object
        root_settings = shared_root_catalog_settings()
        DEFAULT_TEMPORARY_FOLDER_NAMING.install(lambda: root_settings.temporary_folder)
        self.__restore_task_queue()
        self.__task_queue_widget: Final = TaskQueueWidget(self.__task_queue, stylesheet_host=self.__dock_manager)
        self.__task_queue_widget.attach()
        # Finish and Quit, Finish All and Quit: the quit waits in Tasks as a row of its own (#770)
        self.__quit_scheduler: Final = QuitScheduler(
            self.__task_queue, self.__task_queue_widget.model, self, bring_forward=self.raise_and_activate
        )
        self.__quit_scheduler.quit_now.connect(self.__on_scheduled_quit)

        # the app's one rename coordinator: every document renames through it and every job that reads
        # files tracks its locations in it, so a rename asks the running work to stand aside for one
        # chunk instead of waiting for it to finish (#241). Its notification is announced app-wide (#376):
        # every view of the moved files follows it in place, and the queue re-reads its jobs' sources, which
        # is how a moved job's row stops naming a folder that no longer exists.
        # The process-wide one rather than this window's own (#204): a job the registry rebuilt from
        # the saved queue has no window to be handed anything, and a job reading through a coordinator
        # nobody renames through would hold a directory open against the rename it must stand aside for.
        self.__rename_coordinator: Final = DEFAULT_RENAME_COORDINATOR
        # how every record and the catalog cache are read and written ([[nodes#access-seam]]); what changes on disk is
        # published on the one feed the app-wide announcements adapt, by the roots' file notifiers (#511)
        changes = ChangeFeed()
        self.__records: Final = Records(self.__rename_coordinator)
        self.__catalog: Final = Catalog(self.__rename_coordinator)
        self.__resource_events: Final = ResourceEvents(changes, self)
        self.__resource_events.moved.connect(self.__on_resources_moved)
        self.__resource_events.carry_renames(self.__rename_coordinator)
        # the open .rehuco and its cache, which the Root Catalog dock's roots and the Browsers dock's browsers both
        # read (#461) -- and every open document, for its path row's root place (#579)
        self.__root_catalog: Final = RootCatalog(
            self.__task_queue,
            self,
            rename_coordinator=self.__rename_coordinator,
            resource_events=self.__resource_events,
            catalog=self.__catalog,
            notifiers=RootNotifiers(changes, self.__rename_coordinator),
            ask_split_copy=self.__may_split_copy,
            # asked long after the window has built what answers
            confirm_switch=lambda file: self.__sessions.may_switch(file),  # pylint: disable=unnecessary-lambda
        )
        # the bookmarks are the open catalog's, in a file of their own (#780)
        self.__root_catalog.opened.connect(shared_bookmarks_store().open_catalog)

        # one view-model per open document whoever shows it (#375): every holder acquires through this,
        # so a resource open in two places is one model, edited live in both
        self.__document_registry: Final = DocumentRegistry(
            self,
            rename_coordinator=self.__rename_coordinator,
            resource_events=self.__resource_events,
            records=self.__records,
            # a document under no root has its folder watched; a class-level Signal reads as `Signal`, not the
            # protocol's `SignalInstance`, to the type checker
            catalog_roots=self.__root_catalog,  # type: ignore[arg-type]
        )
        # every Save is a job on the queue (#497): this owns them, and hands each landed or failed one back to its
        # document
        self.__pending_saves: Final = PendingSaves(
            self.__task_queue,
            self.__task_queue_widget.model,
            self.__document_registry,
            self.__records,
            self.__resource_events,
            self.__rename_coordinator,
            self,
        )
        self.__task_queue_widget.inspect_save_requested.connect(self.__on_inspect_save)
        self.__task_queue_widget.open_record_requested.connect(self.open_path)
        self.__task_queue_widget.discard_saves_requested.connect(
            lambda serials: self.__pending_saves.discard(self, serials)
        )
        # a move that landed is read where the record now is, with no document open (#633)
        self.__move_landings: Final = MoveLandings(self.__task_queue, self.__resource_events, self)
        self.__documents_dock: Final = DocumentsDock(
            self,
            stylesheet_host=self.__dock_manager,
            registry=self.__document_registry,
            task_queue=self.__task_queue,
            pending_saves=self.__pending_saves,
        )
        # edits kept across a quit (#497), reopened once the session is
        self.__unsaved_changes: Final = UnsavedChanges(
            self.__documents_dock, self.__document_registry.reader, parent=self
        )
        self.__documents_dock.document_focus_changed.connect(self.__on_document_focus_changed)
        self.__documents_dock.status_message.connect(self.__on_status_message)
        self.__documents_dock.filter_requested.connect(self.__on_filter_requested)
        self.__documents_dock.task_requested.connect(self.__show_task)
        self.__documents_dock.task_menu_requested.connect(
            lambda serial, position: self.__task_queue_widget.show_job_menu(serial, position, self, self.__show_task)
        )
        self.__documents_dock.tools_requested.connect(lambda: self.__settings_dialog.show_page("Tools"))
        self.__documents_dock.document_key_changed.connect(self.__on_document_key_changed)
        self.__documents_dock.open_requested.connect(self.__on_open_requested)
        self.__documents_dock.preview_promoted.connect(self.__on_preview_promoted)
        # a document command set app-wide fires on the focused document from anywhere (#345); nothing
        # holds onto the router -- it parents itself to this window, which its actions are added to
        DocumentCommandRouter(self.__documents_dock, self.__command_registry, self)
        # a root added or removed changes which documents are under no root
        self.__root_catalog.roots_changed.connect(self.__document_registry.watch_loose_folders)
        self.__move_host.follow_catalog(self.__root_catalog)  # type: ignore[arg-type]
        # **Open Persona Browser** on the toolbar (#792), its failure one more notice on the window's banner
        self.__persona_browser: Final = PersonaBrowserButton(self.__ui.open_persona_browser_action, parent=self)
        self.__persona_browser.changed.connect(self.__show_window_banners)
        # the node's and its web server's toggles on the toolbar (#795), which parent themselves to this window
        NodeToggle(self.__ui.node_toggle_action, self.__ui.web_toggle_action, shared_node_settings(), parent=self)
        self.__connect_device: Final = self.__make_connect_device()
        self.__root_catalog.overlaps.changed.connect(self.__show_window_banners)
        self.__roots_panel: Final = RootsPanel(
            self.__root_catalog,
            self.__task_queue,
            self,
            rename_coordinator=self.__rename_coordinator,
            resource_events=self.__resource_events,
            records=self.__records,
            holds=RootHolds(self.__document_registry, self.__move_host),
        )
        self.__browsers_dock: Final = self.__make_browsers_dock()
        # after the browsers' own: one filtered by its bookmarks is saved with the rows and the selection it has (#786)
        self.__root_catalog.closing.connect(shared_bookmarks_store().close_catalog)
        self.__browsers_dock.open_refused.connect(
            lambda reason: self.statusBar().showMessage(reason, STATUS_MESSAGE_TIMEOUT_MS)
        )
        # a link clicked in any log surface: a store's page in the browser, a scanned item's record in the documents
        # dock as a double-click on its row opens it (#700)
        self.__log_link_opener: Final = LogLinkOpener(self.__catalog, self.__browsers_dock.open_row, self)
        self.__log_link_opener.refused.connect(
            lambda reason: self.statusBar().showMessage(reason, STATUS_MESSAGE_TIMEOUT_MS)
        )
        shared_log_link_relay().activated.connect(self.__log_link_opener.open)
        # a resource double-clicked in a browser or opened from the Roots view opens through the ordinary route (#377)
        self.__browsers_dock.open_requested.connect(self.__open_key)
        # Refresh License on a browser's selection (#688), and the License Update its banner and a License dock's
        # [Update] open (#724)
        read_license_url = FabLicenseTexts(fetch_public_json).read_url
        self.__license_refresh: Final = LicenseRefresh(
            self.__task_queue,
            self.__task_queue_widget.model,
            read_license_url,
            self.__rename_coordinator,
            self.__catalog,
            self,
        )
        self.__browsers_dock.refresh_license_requested.connect(self.__license_refresh.refresh)
        self.__license_refresh.notices_changed.connect(self.__show_window_banners)
        self.__bookmarks_notices: Final = BookmarksNotices(shared_bookmarks_store(), self)
        self.__bookmarks_notices.notices_changed.connect(self.__show_window_banners)
        # what the Bookmarks dock and menu both read and open through (#781, #782)
        self.__bookmark_records: Final = BookmarkRecords(shared_bookmarks_store(), self.__root_catalog, self)
        # nothing holds onto it: it parents itself to this window and only listens (#787)
        BookmarkPaths(
            shared_bookmarks_store(), self.__bookmark_records, self.__root_catalog, self.__resource_events, self
        )
        # the documents' reader, which is stopped with the documents before the window goes
        self.__bookmark_opener: Final = BookmarkOpener(
            shared_bookmarks_store(), self.__root_catalog, self.__document_registry.reader, self
        )
        self.__bookmark_opener.open_requested.connect(self.open_path)
        self.__bookmark_opener.preview_requested.connect(self.show_in_preview)
        self.__bookmark_opener.refused.connect(
            lambda reason: self.statusBar().showMessage(reason, STATUS_MESSAGE_TIMEOUT_MS)
        )
        self.__bookmarks_dock: Final = self.__make_bookmarks_dock()
        # the rows a license job wrote are read again as a scan's are
        self.__license_refresh.rows_touched.connect(self.__root_catalog.rows_changed)
        self.__license_update: Final = LicenseUpdate(
            self.__catalog, self.__license_refresh.enqueue, read_license_url, self, self.__rename_coordinator
        )
        self.__license_refresh.update_requested.connect(self.__license_update.open)
        shared_license_update_relay().requested.connect(self.__license_update.open)
        self.__roots_panel.open_requested.connect(self.open_path)
        self.__roots_panel.open_folder_requested.connect(self.open_folder)
        # open_archive derives the companion from any file's name, an archive's or not
        self.__roots_panel.open_companion_requested.connect(self.open_archive)
        self.__roots_panel.filter_requested.connect(self.__on_folder_filter_requested)
        # selecting a resource -- a browser's row, a Roots node with a record -- shows it in the Documents preview
        # once the selection settles (#381); the catalog resolves its key, in the one place that does
        self.__selection_preview: Final = SelectionPreview(self.__root_catalog, self.__show_selection_in_preview, self)
        self.__browsers_dock.resource_selected.connect(self.__on_browser_selection)
        self.__roots_panel.record_selected.connect(self.__on_roots_selection)
        self.__selecting_dock: QtAds.CDockWidget | None = None
        """Which of the Browsers and the Root Catalog docks the reader was last in -- the one whose selection the
        preview follows (#381). Any other dock becoming current leaves it as it is: a Documents dock the preview
        itself opened, or the Log, would otherwise take the arrow keys' selection away from the table they move."""
        self.__setup_docking_system()
        self.__focus_tracker.current_dock_changed.connect(self.__on_current_dock_changed)
        self.__ui.file_menu.aboutToShow.connect(lambda: self.__add_open_documents(self.__ui.file_menu))
        self.__ui.browsers_menu.aboutToShow.connect(lambda: self.__add_open_browsers(self.__ui.browsers_menu))
        self.__setup_file_menu()
        self.__setup_root_catalog_menu()
        # before the toolbars' state is restored, which places only the toolbars there are
        self.__bookmarks_toolbar: Final = BookmarksToolBar(
            shared_bookmarks_store(), self.__bookmark_records, self.__bookmark_opener, self
        )
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.__bookmarks_toolbar)

        self.__window_settings: Final = MainWindowSettings()
        self.__window_settings.load()
        if self.__window_settings.geometry:
            self.restoreGeometry(QByteArray(self.__window_settings.geometry))
        self.restoreState(QByteArray(self.__window_settings.toolbars_state), TOOLBARS_STATE_VERSION)

        self.__recent_files: Final = RecentFilesSettings()
        self.__recent_files.load(persistent_settings())
        self.__rehuco_settings: Final = RehucoSettings()
        self.__rehuco_settings.load(persistent_settings())

        self.__theme_settings: Final = ThemeSettings()
        self.__theme_settings.load(persistent_settings())

        # the shared source of truth for both views below (#57) -- neither ever reads
        # QApplication.styleHints().colorScheme() itself, which reports the *resolved* appearance
        # and can't distinguish "explicitly Light" from "Default, currently resolving to Light".
        # Constructed *before* the session is restored below because constructing it is what applies
        # the saved theme: restoring first would build every restored document's chrome against a
        # palette about to be replaced, leaving it to catch up afterward (#304).
        self.__theme_model: Final = ThemeModel(self.__theme_settings.mode)

        self.__session: Final = DocumentSessionSettings()
        first_session = self.__first_session_key()
        load_first_session(self.__session, first_session)
        # which remembered files are still there (#464): a fixed local drive is judged right here, anything else
        # is asked on daemon threads and reaches the handlers below once it answers -- the start waits for nothing
        self.__remembered: Final = RememberedPaths(self.__recent_files, self.__rehuco_settings, self.__session, self)
        self.__remembered.storage_answered.connect(self.__documents_dock.storage_answered)
        self.__documents_dock.storage_wanted.connect(self.__remembered.recheck)
        self.__remembered.rehuco_arrived.connect(self.__on_rehuco_arrived)
        self.__sessions: Final = self.__make_document_sessions(first_session)
        self.__root_catalog.rehuco_path_changed.connect(self.__remembered.clear_deferred_rehuco)
        self.__root_catalog.rehuco_path_changed.connect(self.__on_rehuco_path_changed)
        # a catalog reopened at start is asked about once the event loop runs, never from inside the start
        self.__mapping_timer: Final = QTimer(self)
        self.__mapping_timer.setSingleShot(True)
        self.__mapping_timer.timeout.connect(self.__ask_unmapped_roots)
        self.__asking_mappings = False
        self.__restore_session_if_enabled()
        self.__remembered.start()

        self.__setup_view_menu()
        self.__setup_bookmarks_menu()

        # must be called after restoring the geometry and the session (open documents) so
        # the outer dock layout can be restored to the right place, and any floating
        # dock's own window is already created and ready to be restored to its prior
        # visibility (#55).
        # A layout that actually restored already carries the user's own splitter sizes, so seeding a
        # default over it is exactly what must not happen -- the restore's own verdict is what decides, not
        # merely whether a layout was present (a malformed one is refused, and then there *is* nothing but the
        # as-built layout).
        restored = QtAdsLayout(self.__dock_manager).restore(
            self.__window_settings.outer_layout,
            place_unnamed=self.__place_unnamed_outer_dock,
            restore_dock_state=self.__restore_outer_dock_state,
        )
        if restored:
            self.__maximize_handler.maximize_named(self.__window_settings.maximized_dock)
        # not Final: showEvent sets it the first time it seeds
        self.__bottom_dock_heights_seeded = restored
        # a layout describing a floating window can have it shown there and then, before this window exists on screen
        # -- QtAds holds back a window holding one dock until its manager shows, but tabbing a second dock into it
        # shows it at once (#102) -- the guard kept that off the screen; released here, it hands the container back
        # hidden, to wait for raise_and_activate, which shows it above this window instead of ahead of it (#306) --
        # and only while one of its docks is open, a window of closed docks being an empty one (#624)
        self.__floating_docks_hidden_with_window.extend(floating_show_guard.release())
        # and anything else already on screen as construction ends waits the same way -- nothing
        # should be, every show during __init__ having been guarded, so this is belt over braces
        self.__defer_visible_floating_docks()

    def __on_document_focus_changed(self, widget: DocumentWidget | None) -> None:
        """Reflect the newly-focused document's label in the window title, or the base title if none,
        and enable ``File`` > ``Close`` (``Ctrl+W``, #247) only while a document is actually focused --
        the same condition, read off the same signal, so the two never disagree about whether one is.

        :param widget: the newly-focused document's widget, or ``None`` when no document is focused.
        """
        self.__update_window_title(widget)
        self.__ui.close_action.setEnabled(widget is not None)

    def __update_window_title(self, widget: DocumentWidget | None) -> None:
        """Set this window's title from ``widget``'s document label, or the base title if ``widget`` is
        ``None``.

        :param widget: the document whose label drives the title, or ``None`` for the base title.
        """
        label = widget.model.label if widget is not None else ""
        self.setWindowTitle(f"{label} - {self.__base_window_title}" if label else self.__base_window_title)

    def __show_window_banners(self) -> None:
        """Say on the window's banner which roots of the open ``.rehuco`` overlap, and which records a scan found
        under two names -- whether or not the Root Catalog dock is showing (#498) -- then what the last *Refresh
        License* found changed at the store (#724), that a newer version saved the bookmarks (#780), why **Open
        Persona Browser** could not open it (#792), and what kept **Connect a Device…** from its code (#796); nothing
        once all is clean."""
        self.__logged_banner.show(
            [Notice(MessageBannerSeverity.WARNING, line) for line in self.__root_catalog.overlaps.messages]
            + self.__license_refresh.notices
            + self.__bookmarks_notices.notices
            + self.__persona_browser.notices
            + self.__connect_device.notices
        )

    def __on_status_message(self, text: str) -> None:
        """Show a document field's transient status message on this window's status bar, or clear it for
        an empty ``text`` -- the landing point of the ``authors`` viewer's hovered-link URL, bubbled up
        through ``DocumentWidget`` -> ``DocumentsDock`` (`StatusReporter`, [[plugins#field-toolkit]]).

        This is the one place the message is actually shown, because this is the **genuine top-level
        window** -- the only one safely wired to a real status bar. Neither the field nor the
        ``DocumentWidget``/``DocumentsDock`` between it and here may drive a status bar of its own, and
        the trap is subtle: ``QMainWindow`` keeps the ``Qt.WindowType.Window`` flag even when constructed
        with a parent, so each embedded ``QMainWindow`` reads as its *own* top-level window to
        ``QWidget.window()``. Walking up from the field with ``.window()`` therefore stops at the nearest
        embedded ``DocumentWidget``, not here; and ``QMainWindow.statusBar()`` lazily creates a bar on
        first call, so a stray ``statusBar()`` there would silently grow a status bar nobody can see and
        swallow every future status tip meant for this real one. Routing the message up as a signal --
        each owner re-emitting to the next -- sidesteps that walk entirely and lands it here, at the
        window whose ``status_bar`` was wired up at construction (``main_window_ui.py``).

        :param text: the message to show; an empty string clears it.
        """
        self.statusBar().showMessage(text)

    def __on_filter_requested(self, url: str) -> None:
        """Set the filter a clicked ``filter://`` link stands for on the current browser and bring the Browsers dock
        forward ([[plugins#filter-urls]]); with no catalog open there is nothing to filter, and the status bar says
        so.

        :param url: the clicked link, bubbled up from a document's field (`FilterRequester`).
        """
        if self.__browsers_dock.apply_filter_url(url):
            self.__reveal_browsers_dock()
        else:
            self.statusBar().showMessage(NO_CATALOG_TO_FILTER_MESSAGE, STATUS_MESSAGE_TIMEOUT_MS)

    def __on_folder_filter_requested(self, field: CatalogField, value: str) -> None:
        """Filter the current browser to what the Roots view's folder filter names, and bring the Browsers dock
        forward (#398, #461).

        :param field: the field to filter on.
        :param value: the value.
        """
        if self.__browsers_dock.set_filter_token(field, value):
            self.__reveal_browsers_dock()

    def __add_open_documents(self, menu: QMenu) -> None:
        """Rebuild ``menu`` with every currently open document, alphabetically by title (#61).

        Listed in ``File``, below the open and close verbs and their trailing separator, above
        ``Settings`` and ``Quit`` (#402, #465) -- not mixed into them. It lived under ``View`` until then (#57), and
        ``Close All``/``Close Missing Files`` used to lead it (#96): they are static entries, grouped below ``Close``
        (#247), because a menu rebuilt from scratch on every show is not where a shortcut-bearing action
        wants to live. Rebuilt fresh on every ``aboutToShow`` rather than
        kept in sync incrementally -- the open set, titles, paths, and lock reasons all change
        independently (open/close/rename/save-as/revert), and a menu only actually needs to be
        correct while it's showing. Only :attr:`__dynamic_documents_menu_actions` -- this method's own
        additions from the last rebuild -- is removed first, unlike a plain ``menu.clear()``, which
        would wipe whatever's above them too.

        The currently focused document's entry draws the style's checkmark, and a dirty one draws
        the same :data:`~.document_dock.DIRTY_DOCK_MARKER` its tab title already carries in the
        menu's icon column (#79, both are the entry's own concern --
        :class:`RehuDocumentMenuEntry`); focus and dirtiness are read fresh at build time here, the
        same as everything else this rebuild reads.

        :param menu: the menu to (re)populate (``File``).
        """
        for action in self.__dynamic_documents_menu_actions:
            menu.removeAction(action)
            action.deleteLater()
        self.__dynamic_documents_menu_actions.clear()

        widgets = sorted(
            self.__documents_dock.open_document_widgets(), key=lambda widget: widget.model.label.casefold()
        )

        if not widgets:
            placeholder = QAction("No Open Documents", menu)
            placeholder.setEnabled(False)
            menu.insertAction(self.__file_menu_tail_separator, placeholder)
            self.__dynamic_documents_menu_actions.append(placeholder)
            return
        focused_widget = self.__documents_dock.focused_document_widget()
        for widget in widgets:
            action = QWidgetAction(menu)
            action.setDefaultWidget(
                RehuDocumentMenuEntry(
                    widget.model.label,
                    widget.model.key,
                    menu,
                    checked=widget is focused_widget,
                    dirty=widget.model.dirty,
                )
            )
            action.triggered.connect(lambda _checked=False, widget=widget: self.__focus_document(widget))
            menu.insertAction(self.__file_menu_tail_separator, action)
            self.__dynamic_documents_menu_actions.append(action)

    def __focus_document(self, widget: DocumentWidget) -> None:
        """Jump to an already-open document from the ``File`` menu (#61), revealing the Documents dock
        first (#268).

        Not an open funnel, but the same failure without the reveal: a document picked from the menu
        while the Documents dock is closed would be made current somewhere invisible, and the menu row
        the user just clicked would look as though it did nothing.

        :param widget: the picked document's widget.
        """
        self.__reveal_documents_dock()
        self.__documents_dock.focus_document(widget)

    def __add_open_browsers(self, menu: QMenu) -> None:
        """Rebuild ``menu`` with every open table browser, alphabetically by name, the focused one checked (#402).

        The twin of :meth:`__add_open_documents`, and rebuilt the same way -- fresh on every ``aboutToShow``,
        removing only :attr:`__dynamic_browsers_menu_actions` -- because the open set, the names and the focus
        all change independently. The entries form one exclusive group, so the style draws a radio mark: a
        browser is *the one in front*, not one of several that are on. There is no kind icon yet, the table
        browser being the only kind.

        :param menu: the menu to (re)populate (``Browsers``).
        """
        for action in self.__dynamic_browsers_menu_actions:
            menu.removeAction(action)
            action.deleteLater()
        self.__dynamic_browsers_menu_actions.clear()

        browsers = sorted(self.__browsers_dock.open_browsers(), key=lambda browser: browser.name.casefold())
        if not browsers:
            placeholder = menu.addAction("No Open Browsers")
            placeholder.setEnabled(False)
            self.__dynamic_browsers_menu_actions.append(placeholder)
            return
        focused = self.__browsers_dock.focused_browser()
        for browser in browsers:
            action = menu.addAction(browser.name)
            action.setCheckable(True)
            action.setChecked(browser is focused)
            self.__browsers_menu_group.addAction(action)
            action.triggered.connect(lambda _checked=False, browser=browser: self.__focus_browser(browser))
            self.__dynamic_browsers_menu_actions.append(action)

    def __focus_browser(self, browser: TableBrowser) -> None:
        """Jump to an open browser from the ``Browsers`` menu: the Browsers dock first, as
        :meth:`__focus_document` does for the Documents one, then the browser's own sub-dock.

        :param browser: the picked browser.
        """
        self.__reveal_browsers_dock()
        self.__browsers_dock.focus_browser(browser)

    def __setup_view_menu(self) -> None:
        """Build the theme controls and fill ``View`` -- the theme entries, then the app-wide docks (#57, #200,
        #202, #268). It lists what is *visible* and no longer the open documents, which moved to ``File``
        (#402).

        The toolbar's 3-state cycling action and the menu's three explicit entries are two views of the
        one :class:`~borco_pyside.theming.ThemeModel` built in ``__init__``; neither reads
        ``QApplication.styleHints().colorScheme()``, which reports the *resolved* appearance and cannot
        tell "explicitly Light" from "Default, currently resolving to Light".

        ``documents_action``/``log_action``/``tasks_action`` stand in for those docks' own
        ``toggleViewAction()``s here (see
        :meth:`__setup_docking_system`'s companion-wiring comment) -- a plain menu row, unlike the
        toolbar buttons those were built for. They follow the theme entries because all three are views of
        the *app* rather than of a resource.

        ``image_previews_action`` (``Ctrl+Shift+``, grave accent, #71) joins them for the same reason:
        it too is a view of the app rather than of one resource. It is the *companion* to the toolbar's
        own ``image_previews_toggle_action`` -- see :meth:`__setup_docking_system`'s companion-wiring
        comment for both that pairing and the shortcut-context reasoning.
        """
        ThemeManager(
            self.__theme_model,
            self.__ui.theme_action,
            default_icon=THEME_DEFAULT_ICON,
            light_icon=THEME_LIGHT_ICON,
            dark_icon=THEME_DARK_ICON,
        )
        theme_menu = ThemeMenu(
            self.__theme_model,
            default_icon=THEME_DEFAULT_ICON,
            light_icon=THEME_LIGHT_ICON,
            dark_icon=THEME_DARK_ICON,
        )
        self.__ui.view_menu.addAction(theme_menu.default_action)
        self.__ui.view_menu.addAction(theme_menu.light_action)
        self.__ui.view_menu.addAction(theme_menu.dark_action)
        self.__ui.view_menu.addSeparator()  # between the static theme entries above and the app docks below
        self.__ui.view_menu.addAction(self.__ui.rehuco_action)
        self.__ui.view_menu.addAction(self.__ui.browsers_action)
        self.__ui.view_menu.addAction(self.__ui.bookmarks_action)
        self.__ui.view_menu.addAction(self.__ui.documents_action)
        self.__ui.view_menu.addAction(self.__ui.log_action)
        self.__ui.view_menu.addAction(self.__ui.tasks_action)
        self.__ui.view_menu.addAction(self.__ui.image_previews_action)
        self.__setup_redact_images_action()
        self.__ui.view_menu.addAction(self.__ui.redact_images_action)
        self.__ui.view_menu.addAction(self.__bookmarks_toolbar.toggleViewAction())

    def __setup_redact_images_action(self) -> None:
        """Have ``View`` > ``Redact Images`` show the setting and write it as it is clicked (#325), as
        :meth:`__make_auto_preview_action`'s toggle does its own: a change here is one on the settings page too, and
        the other way round."""
        section = shared_reference_images_settings()
        # the signal is what `SimpleProperty` synthesizes; the checker cannot see it
        analysis: Any = section.analysis
        action = self.__ui.redact_images_action
        action.setChecked(analysis.redaction_enabled)

        def write(checked: bool) -> None:
            if checked != analysis.redaction_enabled:
                analysis.redaction_enabled = checked
                section.save(persistent_settings())

        action.toggled.connect(write)
        analysis.redaction_enabled_changed.connect(action.setChecked)

    def __bind_ui_actions(self) -> None:
        """Bind the `.ui`'s actions to their commands (#343): the catalog, not the `.ui`, holds their keys.

        The toolbar's image previews toggle only *names* its key: the menu companion carries it, and two
        actions carrying one app-wide key would cancel each other out.
        """
        ui = self.__ui
        for action, command in (
            (ui.open_rehu_action, OPEN_REHU),
            (ui.open_folder_action, OPEN_FOLDER),
            (ui.open_companion_action, OPEN_COMPANION),
            (ui.new_rehuco_action, NEW_REHUCO),
            (ui.open_rehuco_action, OPEN_REHUCO),
            (ui.close_action, CLOSE_DOCUMENT),
            (ui.close_missing_action, CLOSE_MISSING),
            (ui.close_all_action, CLOSE_ALL),
            (ui.save_all_action, SAVE_ALL),
            (ui.import_legacy_catalog_action, IMPORT_LEGACY_CATALOG),
            (ui.open_persona_browser_action, OPEN_PERSONA_BROWSER),
            (ui.node_toggle_action, TOGGLE_LOCAL_NODE),
            (ui.web_toggle_action, TOGGLE_WEB_SERVER),
            (ui.connect_device_action, CONNECT_DEVICE),
            (ui.quit_action, QUIT),
            (ui.theme_action, CYCLE_THEME),
            (ui.image_previews_action, IMAGE_PREVIEWS),
            (ui.redact_images_action, REDACT_IMAGES),
        ):
            self.__command_registry.bind(action, command.id)
        self.__command_registry.bind(ui.image_previews_toggle_action, IMAGE_PREVIEWS.id, role=BindingRole.LABEL)

    def __setup_file_menu(self) -> None:
        """Wire the menus' static actions -- the open dialogs, close, save all, the maintenance tools, quit -- and
        the ``Open recents`` submenu's on-demand population (#64). ``Settings`` and the trailing ``Quit`` are
        appended later, in :meth:`__setup_docking_system`, once the settings dock exists for ``settings_action``'s
        icon handler to mirror.

        ``File`` holds the verbs that open and close documents, the open list, then ``Settings`` and ``Quit`` (#465);
        the ``.rehuco`` verbs are in ``Root Catalog``, and the three maintenance operations --
        ``Sweep checksums...`` (#242) and ``Import Legacy Catalog...`` (#192) joined by the cache scan as the
        second catalog-wide walk ([[data-model#scan-and-staleness]]) -- in ``Tools``.
        """
        self.__ui.open_rehu_action.triggered.connect(self.__on_open_rehu)
        self.__ui.open_folder_action.triggered.connect(self.__on_open_folder)
        self.__ui.open_companion_action.triggered.connect(self.__on_open_companion)
        self.__ui.new_rehuco_action.triggered.connect(self.__on_new_rehuco)
        self.__ui.open_rehuco_action.triggered.connect(self.__on_open_rehuco)
        self.__ui.open_recent_rehucos_menu.aboutToShow.connect(self.__populate_recent_rehucos_menu)
        self.__ui.close_action.triggered.connect(self.__documents_dock.close_focused_document)
        self.__ui.close_missing_action.triggered.connect(self.__documents_dock.close_missing)
        self.__ui.close_all_action.triggered.connect(self.__documents_dock.close_all)
        self.__ui.save_all_action.triggered.connect(self.__on_save_all)
        self.__ui.scan_library_action.triggered.connect(self.__on_scan_library)
        self.__ui.balance_buckets_action.triggered.connect(self.__on_balance_buckets)
        self.__roots_panel.rebalance_requested.connect(self.__on_balance_root)
        self.__ui.sweep_checksums_action.triggered.connect(self.__on_sweep_checksums)
        self.__ui.import_legacy_catalog_action.triggered.connect(self.__on_import_legacy_catalog)
        self.__ui.conversion_backups_action.triggered.connect(self.__on_conversion_backups)
        self.__ui.manage_caches_action.triggered.connect(self.__on_manage_caches)
        self.__ui.quit_action.triggered.connect(self.request_quit)
        self.__ui.open_recents_menu.aboutToShow.connect(self.__populate_recents_menu)
        # settings_action's checked state can go stale without emitting toggled (see
        # ActionIconThemeHandler's companion parameter docstring) -- force it correct right before
        # it's seen, same as __populate_docks_menu/__populate_recents_menu rebuild fresh on every
        # aboutToShow (#64)
        self.__ui.file_menu.aboutToShow.connect(self.__settings_action_icon_handler.resync_companion_checked_state)
        # close_missing_action/close_all_action are resynced the same lazy way the open list below them is:
        # fresh right before the menu holding them shows, since the open set and which of it is missing both
        # change independently of any signal narrower than that
        self.__ui.file_menu.aboutToShow.connect(self.__resync_close_actions_enabled)

    def __setup_root_catalog_menu(self) -> None:
        """Append the Root Catalog dock's actions to ``Root Catalog``, and the Browsers dock's to ``Browsers`` (#402,
        #461).

        The docks' ``QAction`` objects themselves, not copies, so an entry's enabled state is the dock's: nothing
        is enabled with no catalog open, the root edits are off on a read-only file, ``Remove Root`` needs a
        selected root and ``Rename Browser`` a current browser. Added in code, after the ``.ui``'s own
        ``New``/``Open``/``Open Recent``, because the actions belong to widgets built at run time. Neither dock has
        a toolbar (#461): these menus are the home of the catalog-wide actions, and each dock's title bar carries
        only what is used often (:meth:`__add_rehuco_dock`, :meth:`__add_browsers_dock`).
        """
        roots = self.__roots_panel
        menu = self.__ui.rehuco_menu
        menu.addAction(roots.scan_action)
        menu.addAction(roots.add_roots_action)
        menu.addAction(roots.remove_root_action)
        menu.addAction(roots.rebalance_root_action)
        menu.addSeparator()
        menu.addAction(self.__make_auto_preview_action())
        browsers_menu = self.__ui.browsers_menu
        browsers_menu.addAction(self.__browsers_dock.new_browser_action)
        browsers_menu.addAction(self.__browsers_dock.rename_browser_action)
        browsers_menu.addSeparator()

    def __make_auto_preview_action(self) -> QAction:
        """Make the ``Root Catalog`` menu's **Automatically preview the current rehu** toggle (#457).

        One setting, several views of it: the toggle writes the shared setting as it is clicked -- it has no Apply
        behind it -- and follows the setting when the settings page applies it, so a change in either place is a
        change in both. Turning it on shows the Roots view's current record at once, since the reader just asked for
        it.

        :returns: the action, checked as the setting is.
        """
        settings = shared_root_catalog_settings()
        action = QAction("Automatically &preview the current rehu", self)
        action.setCheckable(True)
        action.setChecked(settings.auto_preview)
        action.setToolTip(
            "Show the record of the current row of the Roots view in the Documents preview as it is reached. "
            "When off, the preview stays as it is."
        )

        def write(checked: bool) -> None:
            settings.auto_preview = checked
            settings.save(persistent_settings())

        action.toggled.connect(write)

        def follow(value: object) -> None:
            blocked = action.blockSignals(True)
            action.setChecked(bool(value))
            action.blockSignals(blocked)
            if value:
                self.__roots_panel.reselect()

        settings.auto_preview_changed.connect(follow)
        return action

    def __resync_close_actions_enabled(self) -> None:
        """Recompute ``Close Missing Files``/``Close All``'s enabled state (#96, #247).

        Read fresh off the documents dock every time, mirroring :meth:`__add_open_documents`'s own
        reasoning for its dynamic tail: the open set and which of it is missing both change
        independently (open/close/rename/revert), and a menu only actually needs to be correct while
        it's showing.
        """
        self.__ui.close_missing_action.setEnabled(self.__documents_dock.has_missing_documents())
        self.__ui.close_all_action.setEnabled(bool(self.__documents_dock.open_document_widgets()))

    def __on_image_previews_toggled(self, visible: bool) -> None:
        """Apply the previews toggle app-wide, and persist it as it is clicked (#71).

        Written through here rather than at shutdown, the same shape ``Sweep checksums...``'s
        remembered root uses: this toggle has no Apply button behind it and no settings page to be
        saved from, so the click is the only moment there is to record it. Assigning the property is
        what reaches the open documents; the save is only about the next launch.

        :param visible: whether previews are now shown.
        """
        settings = shared_image_viewer_settings()
        settings.previews_visible = visible
        settings.save(persistent_settings())

    def __on_open_rehu(self) -> None:
        """Prompt for a ``.rehu`` file and open it (``File`` > ``Open rehu...``, #64)."""
        path, _ = QFileDialog.getOpenFileName(self, "Open rehu", "", "Rehu Files (*.rehu);;All Files (*)")
        if path:
            self.open_file(path)

    def __on_open_folder(self) -> None:
        """Prompt for a directory-scoped resource's folder and open it (``File`` > ``Open folder...``,
        [[data-model#resource-scoping]], #64)."""
        path = QFileDialog.getExistingDirectory(self, "Open Folder")
        if path:
            self.open_folder(path)

    def __on_open_companion(self) -> None:
        """Prompt for an archive file and open its ``.rehu`` companion (``File`` > ``Open companion...``,
        [[data-model#resource-scoping]], #64)."""
        filters = " ".join(f"*{extension}" for extension in ARCHIVE_EXTENSIONS)
        path, _ = QFileDialog.getOpenFileName(self, "Open Companion", "", f"Archives ({filters});;All Files (*)")
        if path:
            self.open_archive(path)

    def __on_new_rehuco(self) -> None:
        """Prompt for where to create a ``.rehuco`` and open it (``Root Catalog`` > ``New...``, #377)."""
        chosen, _ = QFileDialog.getSaveFileName(self, "New Root Catalog", "", REHUCO_FILE_FILTER)
        if not chosen:
            return
        path = absolute_path(chosen)
        if path.suffix.lower() != REHUCO_SUFFIX:
            # the dialog asked about overwriting the name as typed; the name with the suffix is a different
            # file, which it has not asked about
            path = path.with_name(path.name + REHUCO_SUFFIX)
            if path.exists() and not self.confirm_overwrite(path):
                return
        if self.__root_catalog.new_rehuco(path):
            self.__rehuco_opened(path)
        elif not self.__sessions.take_refusal():
            QMessageBox.critical(self, "New Root Catalog", self.__root_catalog.load_error)

    def confirm_overwrite(self, path: Path) -> bool:
        """Ask whether an existing root catalog may be replaced by an empty one.

        A public method rather than an inline box, the way ``ShortcutsPage.confirm_reassign`` is, so a test
        replaces the question on the instance rather than the module's ``QMessageBox``.

        :param path: the file that would be replaced.
        :returns: whether the user said yes.
        """
        answer = QMessageBox.question(
            self,
            "New Root Catalog",
            f"{path.name} already exists. Replace it with an empty root catalog? Its roots will be forgotten.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def __on_open_rehuco(self) -> None:
        """Prompt for a ``.rehuco`` and open it (``Root Catalog`` > ``Open...``, #377)."""
        chosen, _ = QFileDialog.getOpenFileName(self, "Open Root Catalog", "", REHUCO_FILE_FILTER)
        if chosen:
            self.__open_rehuco_or_report(chosen)

    def __open_rehuco_or_report(self, path: Path | str) -> None:
        """Open a root catalog the user asked for by name, and say why when it would not open -- the one
        shape every interactive route shares (the dialog, the recents, a file manager's double-click).

        :param path: the ``.rehuco`` file.
        """
        if not self.open_rehuco_path(path) and not self.__sessions.take_refusal():
            QMessageBox.critical(self, "Open Root Catalog", self.__root_catalog.load_error)

    def open_rehuco_path(self, path: Path | str) -> bool:
        """Open the ``.rehuco`` at ``path`` in the catalog, replacing the one open (#377).

        Recorded into ``Root Catalog`` > ``Open Recent`` once opened -- and only then: a file that would not open is
        not one that was opened. Says nothing about a failure itself, since a caller knows whether a person
        is there to be told; the reason is the catalog's :attr:`~rehuco_agent.rehuco.RootCatalog.load_error`.

        :param path: the ``.rehuco`` file.
        :returns: whether it was opened.
        """
        resolved = absolute_path(path)
        if not self.__root_catalog.open_rehuco(resolved):
            return False
        self.__rehuco_opened(resolved)
        return True

    def __rehuco_opened(self, path: Path) -> None:
        """What an open ``.rehuco`` leaves behind: both its docks shown, the file remembered."""
        self.__reveal_catalog_docks()
        self.__rehuco_settings.record(path)
        self.__ask_unmapped_roots()

    def ask_root_mappings(self, roots: tuple[RehucoRoot, ...]) -> tuple[dict[UUID, Path], list[UUID]] | None:
        """Ask where this machine finds roots of the open catalog it has no mapping for (#514).

        A public method rather than an inline dialog, so a test replaces the question on the instance.

        :param roots: the roots to ask about.
        :returns: the folder given to each root and the roots skipped; ``None`` when the dialog was canceled.
        """
        dialog = MapRootsDialog(roots, self)
        if dialog.exec() != MapRootsDialog.DialogCode.Accepted:
            return None
        return dialog.mapped, dialog.skipped

    def ask_split_catalog_copy(self, copy: Path, original: Path) -> bool:
        """Ask whether a ``.rehuco`` that is a copy of another is to get an id of its own (#730), before its cache is
        opened: the two would share one, and rescan each other's roots on every switch.

        A public method rather than an inline dialog, so a test replaces the question on the instance.

        :param copy: the file being opened.
        :param original: the file it was copied from, which still holds the same id.
        :returns: whether to give the copy an id of its own.
        """
        answer = QMessageBox.question(
            self,
            "Open Root Catalog",
            f"{copy.name} has the same id as {original}, so the two share one cache and rescan each other's roots.\n\n"
            f"Give {copy.name} an id of its own? Its browsers are copied, and its roots are scanned once into a new "
            "cache.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        return answer == QMessageBox.StandardButton.Yes

    def __may_split_copy(self, copy: Path, original: Path) -> bool:
        """Ask whether to give a copied ``.rehuco`` an id of its own (:meth:`ask_split_catalog_copy`); a copy of the
        open one starts with the documents open now (#798).

        :param copy: the file being opened.
        :param original: the file it was copied from.
        :returns: whether to give it one.
        """
        if not self.ask_split_catalog_copy(copy, original):
            return False
        current = self.__root_catalog.rehuco_path
        if current is not None and path_key(current) == path_key(original):
            self.__sessions.expect_copy(copy)
        return True

    def __ask_unmapped_roots(self) -> None:
        """Ask about the open catalog's unmapped roots, if it has any, and apply the answer (#514).

        Nothing is asked while an earlier question is still open: its dialog runs an event loop of its own.
        """
        if self.__asking_mappings:
            return
        roots = self.__root_catalog.unmapped_roots()
        if not roots:
            return
        self.__asking_mappings = True
        try:
            answer = self.ask_root_mappings(roots)
        finally:
            self.__asking_mappings = False
        if answer is None:
            return
        mapped, skipped = answer
        self.__root_catalog.skip_roots(skipped)
        for root_id, folder in mapped.items():
            if not self.__root_catalog.map_root(root_id, folder):
                QMessageBox.warning(self, "Map Roots", self.__root_catalog.save_error)

    def __reveal_log_dock(self) -> None:
        """Show the window's Log dock as :meth:`__reveal_rehuco_dock` shows the Root Catalog one, for a double-clicked
        banner outside a document (#709)."""
        self.__reveal_dock(self.__log_dock)

    def __reveal_catalog_docks(self) -> None:
        """Show both docks of a catalog just opened (#461): the Browsers dock, then the Root Catalog dock, which
        ends up in front where the two share a tab strip -- the roots are what an opened catalog is about."""
        self.__reveal_browsers_dock()
        self.__reveal_rehuco_dock()

    def __reveal_rehuco_dock(self) -> None:
        """Show the Root Catalog dock if it is hidden, bring its tab to the front and, when it floats, its window
        too -- the same reasons, and the same calls, as :meth:`__reveal_documents_dock`."""
        self.__reveal_dock(self.__rehuco_dock_widget)

    def __reveal_browsers_dock(self) -> None:
        """Show the Browsers dock as :meth:`__reveal_rehuco_dock` shows the Root Catalog one (#461)."""
        self.__reveal_dock(self.__browsers_dock_widget)

    @staticmethod
    def __reveal_dock(dock: QtAds.CDockWidget) -> None:
        """Show ``dock`` if it is hidden, bring its tab to the front and, when it floats, its window too.

        :param dock: one of the outer docks.
        """
        dock.toggleView(True)
        dock.setAsCurrentTab()
        container = dock.floatingDockContainer()
        if container is not None:
            container.raise_()
            container.activateWindow()

    def __populate_recent_rehucos_menu(self) -> None:
        """Rebuild ``Root Catalog`` > ``Open Recent`` with the most recently opened files, newest first (#377)."""
        menu = self.__ui.open_recent_rehucos_menu
        menu.clear()
        paths = self.__rehuco_settings.newest_first()
        if not paths:
            menu.addAction("No Recent Root Catalogs").setEnabled(False)
            return
        for path in paths:
            action = menu.addAction(str(path))
            action.setEnabled(not self.__remembered.unavailable(path))
            action.triggered.connect(lambda _checked=False, path=path: self.__open_rehuco_or_report(path))

    def __on_save_all(self) -> None:
        """Save every currently dirty open document (``File`` > ``Save all``, reusing #41's
        per-document ``RehuDocumentModel.save``, #64).

        Each save is guarded (:func:`~rehuco_agent.documents.save_or_prompt_retry.save_or_prompt_retry`,
        #146): an I/O failure raises a retry/cancel dialog rather than aborting the whole sweep with a
        traceback. Canceling one stops the sweep -- the user chose not to keep saving -- leaving the
        remaining dirty documents untouched.
        """
        for model in self.__documents_dock.open_document_models():
            if model.dirty and not save_or_prompt_retry(self, model, self.__pending_saves):
                return

    def __add_task_queue_indicators(
        self,
    ) -> tuple[TaskQueueStatusIndicator, NeedsALookIndicator, PendingSavesIndicator]:
        """Put the queue's own surfaces in the status bar, for while its dock is closed (#239, #497, #633).

        They follow the model the dock's widget already exposes rather than becoming a second listener on the queue
        itself: what is running, what failed or finished with something to act on, and the saves not yet landed.

        :returns: the three indicators, left to right.
        """
        model = self.__task_queue_widget.model
        running = TaskQueueStatusIndicator(model)
        running.clicked.connect(lambda: self.__task_queue_dock.toggleView(True))
        needs_a_look = NeedsALookIndicator(model)
        needs_a_look.clicked.connect(self.__show_needs_a_look)
        pending = PendingSavesIndicator(model)
        pending.clicked.connect(self.__show_pending_saves)
        for indicator in (running, needs_a_look, pending):
            self.statusBar().addPermanentWidget(indicator)
        return running, needs_a_look, pending

    def __show_pending_saves(self) -> None:
        """Open the Tasks dock on the saves that have not landed (the status bar's pending-saves count, #497)."""
        self.__task_queue_dock.toggleView(True)
        self.__task_queue_widget.show_pending_saves()

    def __show_needs_a_look(self) -> None:
        """Open the Tasks dock on the tasks that failed or finished not clean (the status bar's count, #633)."""
        self.__task_queue_dock.toggleView(True)
        self.__task_queue_widget.show_needs_a_look()

    def __show_task(self, serial: int) -> None:
        """Open the Tasks dock in front, on one task (a path row's task button, #741).

        :param serial: the task's serial.
        """
        # over an open dock a maximized one stays where it is, the dock opening nothing to undo it
        if self.__maximize_handler.maximized_dock not in (None, self.__task_queue_dock):
            self.__maximize_handler.restore()
        self.__reveal_dock(self.__task_queue_dock)
        self.__task_queue_widget.reveal_job(serial)

    def __on_inspect_save(self, serial: int) -> None:
        """Open the document of a save that has not landed and look at it there (the Tasks dock's *Inspect*, #497).

        :param serial: the save row.
        """
        key = self.__pending_saves.key_of(serial)
        if key is None:
            return
        self.__open_key(key)
        model = self.__document_registry.find(key)
        if model is not None:
            self.__pending_saves.inspect(self, serial, model)

    def __on_sweep_checksums(self) -> None:
        """Prompt for a folder and queue a sweep over it (``Tools`` > ``Sweep checksums...``, #242).

        **A folder per run, not a configured library.** Where a machine's folder roots live is
        [[mounts-and-storage#rehuco-scope]]'s `.rehuco` question and nothing writes one yet, so a sweep
        is pointed at a folder the way ``Open folder...`` is -- with the last one remembered, since a
        catalog is swept repeatedly and re-navigating to it every time would be the whole friction.

        The settings are resolved here, at enqueue, and captured into the job: core never reads a
        setting, and a restored sweep is meant to be *the sweep that was queued*
        ([[appendices.task-queue#lifetime]]).

        Enqueued inside the folder's own log scope, so the sweep's records are attributable to what it
        was over ([[appendices.task-queue#scopes]]) -- no document is open on that scope, so the detail
        reads in the app-wide Log dock.
        """
        settings = shared_checksum_settings()
        chosen = QFileDialog.getExistingDirectory(self, "Sweep Checksums", settings.last_sweep_root)
        if not chosen:
            return
        root = Path(chosen)
        settings.last_sweep_root = str(root)
        settings.save(persistent_settings())
        job = SweepChecksumsJob(
            root,
            algorithm=settings.algorithm,
            stale_after=settings.stale_after,
            create_if_missing=settings.create_missing_on_verify,
            migrate_to=settings.migrate_target,
            excluded_patterns=shared_excluded_files_settings().excluded_file_patterns,
            # the open catalog's temporary folders, whichever the folder picked lies in or holds (#735)
            passed_over=self.__temporary_folders().folders,
            root_id=next(
                (key for key, folder in self.__root_catalog.root_paths().items() if path_key(folder) == path_key(root)),
                None,
            ),
        )
        if AlreadyQueued.join(self.__task_queue, job) is not None:
            return
        with LogScope.open(root):
            self.__task_queue.enqueue(job)

    def __on_rehuco_path_changed(self, path: Path | None) -> None:
        """Offer ``Scan Library...`` and ``Balance Buckets...`` only while a catalog is open: their roots are the
        catalog's (#685, #681).

        :param path: the open ``.rehuco``, or ``None`` once none is open.
        """
        self.__ui.scan_library_action.setEnabled(path is not None)
        self.__ui.balance_buckets_action.setEnabled(path is not None)
        self.__catalog_caches_page.on_catalog_changed()
        # saved now rather than at close: the node reads which catalog is open from the settings file (#515)
        self.__rehuco_settings.current_path = path
        file = self.__root_catalog.file
        self.__rehuco_settings.current_id = None if file is None else file.rehuco_id
        self.__rehuco_settings.save(persistent_settings())
        if path is None:
            self.__sessions.on_catalog_lost()

    def ask_library_scan(self) -> tuple[ScraperWizard, LibraryScanTarget] | None:
        """Ask which store to scan into which root of the open catalog (#685).

        A public method rather than an inline dialog, so a test replaces the question on the instance.

        :returns: the wizard and what it scans; ``None`` when the dialog was canceled or no catalog is open.
        """
        cache_path = self.__root_catalog.cache_path
        if cache_path is None:
            return None
        dialog = LibraryWizardDialog(
            shared_scraper_wizard_registry().wizards,
            self.__root_catalog.mapped_roots(),
            cache_path,
            shared_library_wizard_settings(),
            self,
        )
        if dialog.exec() != LibraryWizardDialog.DialogCode.Accepted:
            return None
        wizard, target = dialog.wizard, dialog.target
        return None if wizard is None or target is None else (wizard, target)

    def __on_scan_library(self) -> None:
        """Ask which library to scan and enqueue its scan, inside the root's own log scope so the scan's item lines
        read there (``Tools`` > ``Scan Library...``, #685).
        """
        answer = self.ask_library_scan()
        if answer is None:
            return
        wizard, target = answer
        job = wizard.create_job(target)
        if AlreadyQueued.join(self.__task_queue, job) is not None:
            return
        with LogScope.open(self.__root_catalog.root_paths()[target.root_id]):
            self.__task_queue.enqueue(job)

    def ask_balance_buckets(self, only: UUID | None = None) -> tuple[tuple[UUID, ...], int, int] | None:
        """Ask which roots of the open catalog to balance, and with which limits (#681).

        A public method rather than an inline dialog, so a test replaces the question on the instance.

        :param only: the root it is asked for; ``None`` from the menu.
        :returns: the roots, the split limit and the join limit; ``None`` when the dialog was canceled.
        """
        dialog = BalanceBucketsDialog(self.__root_catalog.mapped_roots(), shared_move_settings(), only, self)
        if dialog.exec() != BalanceBucketsDialog.DialogCode.Accepted:
            return None
        return (dialog.root_ids, *dialog.limits)

    def __on_balance_buckets(self) -> None:
        """Ask which roots to balance and enqueue one job for each (``Tools`` > ``Balance Buckets...``, #681)."""
        self.__balance_buckets(None)

    def __on_balance_root(self, root_id: UUID) -> None:
        """Ask the same for one root (the Roots view's own entry, #681).

        :param root_id: the root.
        """
        self.__balance_buckets(root_id)

    def __balance_buckets(self, only: UUID | None) -> None:
        """Ask which roots to balance and enqueue one job for each.

        :param only: the root it is asked for; ``None`` for the open catalog's.
        """
        answer = self.ask_balance_buckets(only)
        if answer is not None:
            self.__root_catalog.rebalance(*answer)

    def __on_import_legacy_catalog(self) -> None:
        """Open the bulk `.tc` import wizard (``Tools`` > ``Import Legacy Catalog...``, #192).

        Filed under the **current** user (#622), as the dock's own *Convert* is: a legacy file's per-user
        values that differ from a new record's go to the one converting, and values at their defaults
        write nothing, so no sidecar lands under the unknown user ([[field-schema#per-user-shared]]). Only
        a `.tc` *opened* in-app, read-only, is still shown under the unknown identity (#109).
        """
        wizard = ImportLegacyCatalogWizard(
            self.__task_queue,
            username=shared_identity_settings().current_username,
            passed_over=self.__temporary_folders(),
            parent=self,
        )
        wizard.exec()

    def __on_conversion_backups(self) -> None:
        """Open the conversion-backups manager (``Tools`` > ``Conversion Backups...``, #193).

        Takes no identity, unlike :meth:`__on_import_legacy_catalog`: discarding deletes files, and files
        them under nobody -- there are no per-user flags being read or written here for an identity to
        belong to.
        """
        dialog = ConversionBackupsDialog(self.__task_queue, parent=self, passed_over=self.__temporary_folders())
        dialog.exec()

    def __temporary_folders(self) -> PassedOverFolders:
        """The open catalog's temporary folders, which no walk over a folder picked by hand enters (#735): the
        checksum sweep's, the legacy import's and the conversion backups'.

        :returns: the folders; none while no catalog is open.
        """
        return PassedOverFolders(tuple(root.temporary_path for root in self.__root_catalog.mapped_roots()))

    def __open_catalog_id(self) -> UUID | None:
        """The open catalog's id, or ``None`` while none is open: its cache is the one the caches' manager never
        removes (#731).

        :returns: the id.
        """
        file = self.__root_catalog.file
        return None if file is None else file.rehuco_id

    def __on_manage_caches(self) -> None:
        """Open the caches' manager (``Tools`` > ``Manage Caches...``, or the button of Roots > Catalog Caches, #731),
        and have that page read the caches again once something was removed.

        Built for each opening and deleted after it, so a closed one is not left listening for the catalogs.
        """
        dialog = CatalogCachesDialog(self.__open_catalog_id, parent=self)
        dialog.caches_removed.connect(self.__catalog_caches_page.refresh)
        dialog.exec()
        dialog.deleteLater()

    def __populate_recents_menu(self) -> None:
        """Rebuild ``Open recents`` with the most-recently-opened paths, newest first (#64).

        Rebuilt fresh on every ``aboutToShow`` rather than kept in sync incrementally, mirroring
        :meth:`__populate_docks_menu` -- including reusing the same :class:`RehuDocumentMenuEntry`
        title/path row, title derived via
        :func:`~rehuco_agent.documents.rehu_document_model.key_label` (#117), the same rule
        :attr:`~rehuco_agent.documents.rehu_document_model.RehuDocumentModel.label` uses.
        """
        menu = self.__ui.open_recents_menu
        menu.clear()
        paths = self.__recent_files.newest_first()
        if not paths:
            placeholder = menu.addAction("No Recent Files")
            placeholder.setEnabled(False)
            return
        for path in paths:
            key = ResourceKey(path)
            action = QWidgetAction(menu)
            action.setDefaultWidget(RehuDocumentMenuEntry(key_label(key), key, menu))
            # a file on a share or a removable drive stays disabled until its device has answered, and for good
            # if it never does (#464): it is not known to be there, so it is not offered
            action.setEnabled(not self.__remembered.unavailable(path))
            action.triggered.connect(lambda _checked=False, path=path: self.open_path(path))
            menu.addAction(action)

    def __register_settings_pages(self) -> None:
        """Register every settings category page this platform supports (#47).

        **Registration order is the tree's order** ([[appendices.settings-pages#category-groups]]): the
        dialog appends each row where it is told to, so what the reader sees is decided here, in one
        readable list, rather than by a sorting rule buried in the shell. These calls are therefore in
        alphabetical order of title, platform pages included -- the three ``if sys.platform`` blocks sit
        between Session and Tasks, where the title all three of them share ("System Integration") sorts,
        rather than after everything else. Checksums, first alphabetically, is registered first and so
        is the page the dialog initially shows before `SettingsDialog.restore_selected_page` corrects
        that guess.

        **Locations is the one group generated rather than spelled out** (#322): every other row here
        names a fixed page, but a `LocationTemplatesPage` exists per *installed* plugin main key
        (`rehuco_core.DEFAULT_PLUGIN_REGISTRY.main_keys`), sorted by `type_label` so the group still
        reads alphabetically. A plugin declared after this build ships gets its own Locations page with
        no further edit here -- the one place in this method where "one line per page" would mean
        editing this file for every future resource type.

        **"Location Replacements" sorts just ahead of "Locations"** (a space precedes ``s`` in ASCII),
        which is also right by subject: `LocationReplacementsPage` is one global rule table, not a page
        per resource type, so it reads as its own row beside the group rather than inside it (#350).

        **The titles are here, not on the pages** (#277). A page used to name itself through a
        ``title`` property, which put the tree's labels in a dozen classes that each knew only
        themselves -- so no one place could be read, or sorted, to see the tree. `add_page` takes the
        title instead, and its second overload takes a group before it
        (``add_page("Images", "Display", ImagesDisplayPage())``), which is what makes each of these one
        sortable line.

        There is no **Plugins** group any more (#277): the four pages a resource type owns --
        Descriptions, Files, Images, Videos -- are rows of their own like the rest, because
        "Videos" is findable by its own name while "Plugins" only hides it behind a word the reader has
        to know first. The reference-images extension list is a block on Images/Content Extensions rather than a
        page of its own (#222): a page holding one list, whose subject was images, is what a reader
        looking for images had to know a plugin name to find.

        **Roots groups the two pages about roots** (#637): New Root Presets, the layouts a root made from a
        folder can start with, and Root Catalog, how the Roots view behaves.

        **Images was the first group in use** (#294): the grouping overload `add_page` has kept since
        #277 for "the next tree that wants a tier" finally has one. "Images" groups four children --
        Display, Content Extensions, Redaction, Sidecar Names -- the first named for how an image is
        *shown*, the second for which files count as a resource's content images, inside its archives
        and loose in its folder (#650 renamed it from "Sidecar Extensions": the list never governed the sidecars), the
        third for what is drawn over them (#325), the last for a resource's **sidecar images**, the files
        kept beside it that its thumbnail strip curates from and its description references with
        ``![]()``. "Files"/"Screenshots" and
        "File Extensions"/"File Names" were tried and dropped -- the first pair read as though the
        pages covered every file or the screenshots themselves, the second lost that they are about
        images at all. "Sidecar" is the vocabulary the specs already use, kept over a plainer word
        because it names where these images live.

        **Videos is a group too** (#692), as Images is: Duration Probe, Extensions and Player, the last holding the
        four frames about playing a video, which had pushed the probe and the extensions out of sight on one page.

        **"Files" is a flat page, not a group** (#298): the deletion policy
        (`DeletionSettings`) used to sit on Images/File Extensions, but now also decides a
        `.tc` conversion's discarded backup and a discarded conversion-backups set, not only a
        screenshot's delete -- so it moved to its own top-level "Files" (`FilesPage`), its frame first
        on the page, alongside the excluded-file-patterns editor (formerly the standalone "Excluded
        Files", #226) it shares that top-level subject with.

        "Local Node" (`LocalNodePage`) holds the tray block (#205), which decides what the window's close
        button does and so must be reachable wherever there is a window, and the local node block (#506).

        The "System Integration" page is one `SystemIntegrationPage` (#508) of the platform's own frames:
        Windows has `RegistrationFrameWindows` (``winreg``-backed HKCU registration, #47) and
        `CrashDumpsFrameWindows` (HKLM-backed crash-dump retention, #363), Linux has
        `RegistrationFrameLinux` (the XDG desktop entry / MIME type / icon, #209), and macOS has none,
        since there the association comes from the app bundle itself ([[packaging-deployment#app-identity]]),
        and so no such page.

        The platform frames are imported lazily, only here: the Windows ones *must* be, mirroring the gate
        ``rehuco_agent.registration_windows`` (and the ``borco_core.platforms.windows.*`` modules
        it wraps) already requires, and the Linux one follows for symmetry. Separate ``if``s rather
        than an ``if``/``elif`` chain: coverage excludes the whole construct when its first guard
        line is excluded off Windows, which would silently drop the other branch from the report
        there.
        """
        self.__settings_dialog.add_page("Checksums", ChecksumsPage())
        self.__settings_dialog.add_page("Descriptions", DescriptionsPage())
        self.__settings_dialog.add_page("Files", FilesPage())
        self.__settings_dialog.add_page("Identity", IdentityPage(self.__confirm_user_change))
        # a group's pages keep the order they are added in: Display stays first, ahead of the alphabet
        self.__settings_dialog.add_page("Images", "Display", ImagesDisplayPage())
        self.__settings_dialog.add_page("Images", "Content Extensions", ImagesFilesPage())
        self.__settings_dialog.add_page("Images", "Redaction", RedactionPage())
        self.__settings_dialog.add_page("Images", "Sidecar Names", ScreenshotPatternsPage())
        self.__settings_dialog.add_page(
            "Local Node",
            LocalNodePage(
                self.__node_host,
                network_access=self.__node_network_access,
                connect_action=self.__ui.connect_device_action,
            ),
        )
        self.__settings_dialog.add_page("Location Replacements", LocationReplacementsPage())
        # one page per *installed* plugin main key, not a fixed enumeration (#322): a plugin declared
        # later needs no edit here, unlike every other group above. The group holds pages, so each
        # title is plural -- `type_label` is singular everywhere else it's used (the type radio group,
        # the toolbar badge), which is right there but wrong here ("Tutorial" names a document; a
        # Locations page is about every "Tutorials" resource) -- and sorted by that plural title so the
        # group reads alphabetically regardless of plugin declaration order.
        # Root Layout Templates (#637) is the one page of the group that is no type's: it sorts among them by title
        location_pages: dict[str, SettingsPage] = {
            location_group_title(main_key): LocationTemplatesPage(main_key)
            for main_key in DEFAULT_PLUGIN_REGISTRY.main_keys
        }
        location_pages["Root Layout Templates"] = RootLayoutTemplatesPage()
        for title, page in sorted(location_pages.items()):
            self.__settings_dialog.add_page("Locations", title, page)
        self.__settings_dialog.add_page("Logs", LogsPage())
        self.__settings_dialog.add_page("Roots", "Catalog Caches", self.__catalog_caches_page)
        self.__settings_dialog.add_page("Roots", "New Root Presets", NewRootPresetsPage())
        self.__settings_dialog.add_page("Roots", "Root Catalog", RootCatalogPage())
        self.__settings_dialog.add_page("Scrapers", ScrapersPage())
        self.__settings_dialog.add_page("Session", SessionPage())
        self.__settings_dialog.add_page("Shortcuts", ShortcutsPage(self.__command_registry))

        # the System Integration page, registered here, between Session and Tasks, where its title sorts
        platform_frames: list[QFrame] = []
        if sys.platform == "win32":
            # pylint: disable-next=import-outside-toplevel
            from .settings.ui.crash_dumps_frame_windows import CrashDumpsFrameWindows

            # pylint: disable-next=import-outside-toplevel
            from .settings.ui.registration_frame_windows import RegistrationFrameWindows

            platform_frames.append(RegistrationFrameWindows(ARCHIVE_EXTENSIONS).frame)
            platform_frames.append(CrashDumpsFrameWindows().frame)

        if sys.platform == "linux":
            # pylint: disable-next=import-outside-toplevel
            from .settings.ui.registration_frame_linux import RegistrationFrameLinux

            platform_frames.append(RegistrationFrameLinux().frame)

        if platform_frames:
            self.__settings_dialog.add_page("System Integration", SystemIntegrationPage(platform_frames))
        self.__settings_dialog.add_page("Tasks", TasksPage())
        self.__settings_dialog.add_page("Tools", ToolsPage())
        # a group's pages keep the order they are added in: the probe first, the page with the most on it last
        probe_page = VideosProbePage()
        probe_page.tools_requested.connect(lambda: self.__settings_dialog.show_page("Tools"))
        self.__settings_dialog.add_page("Videos", "Duration Probe", probe_page)
        self.__settings_dialog.add_page("Videos", "Extensions", VideosExtensionsPage())
        player_page = VideosPlayerPage()
        player_page.tools_requested.connect(lambda: self.__settings_dialog.show_page("Tools"))
        self.__settings_dialog.add_page("Videos", "Player", player_page)

    def __setup_docking_system(self) -> None:
        # not Final: this runs from __setup_docking_system rather than __init__, matching
        # __settings_action_icon_handler below
        self.__documents_dock_widget = self.__add_documents_dock()
        self.__log_dock = self.__add_log_dock()
        self.__task_queue_dock = self.__add_task_queue_dock()
        self.__rehuco_dock_widget = self.__add_rehuco_dock()
        self.__browsers_dock_widget = self.__add_browsers_dock()
        self.__bookmarks_dock_widget = self.__add_bookmarks_dock()
        # a local rather than an attribute, unlike the three above: nothing outside this method needs
        # the dock itself, and __main_docks below is what carries it for the rest of the window's life
        settings_dock = self.__add_settings_dock()
        # documents_action/log_action/tasks_action stand in for the docks' own toggleViewAction()s in
        # the View menu, the same reason settings_action stands in for the Settings dock's in File
        # below: the toolbar button sits on a highlighted checked-button background, where
        # ActionIconThemeHandler's checked-state color reads well, but a menu row has no such
        # background behind its icon -- only the native checkmark -- so that same color would be
        # unreadable there whenever a dock is open. Kept (unlike every other ActionIconThemeHandler
        # call site here) since view_menu's own aboutToShow needs them to resync the companions right
        # before View shows -- connected here rather than where the actions are actually added to
        # view_menu (__init__, once the theme entries ahead of them exist) because all three handlers
        # already exist by this point and view_menu itself does too, declared in the .ui.
        self.__documents_view_icon_handler = ActionIconThemeHandler(
            self.__documents_dock_widget.toggleViewAction(),
            DOCUMENTS_VIEW_ICON_RESOURCE,
            companion=self.__ui.documents_action,
        )
        self.__log_view_icon_handler = ActionIconThemeHandler(
            self.__log_dock.toggleViewAction(), LOG_VIEW_ICON_RESOURCE, companion=self.__ui.log_action
        )
        self.__task_view_icon_handler = ActionIconThemeHandler(
            self.__task_queue_dock.toggleViewAction(), TASK_VIEW_ICON_RESOURCE, companion=self.__ui.tasks_action
        )
        self.__rehuco_view_icon_handler = ActionIconThemeHandler(
            self.__rehuco_dock_widget.toggleViewAction(), REHUCO_VIEW_ICON_RESOURCE, companion=self.__ui.rehuco_action
        )
        self.__browsers_view_icon_handler = ActionIconThemeHandler(
            self.__browsers_dock_widget.toggleViewAction(),
            BROWSERS_VIEW_ICON_RESOURCE,
            companion=self.__ui.browsers_action,
        )
        self.__bookmarks_view_icon_handler = ActionIconThemeHandler(
            self.__bookmarks_dock_widget.toggleViewAction(),
            BOOKMARKS_VIEW_ICON_RESOURCE,
            companion=self.__ui.bookmarks_action,
        )
        self.__ui.view_menu.aboutToShow.connect(self.__bookmarks_view_icon_handler.resync_companion_checked_state)
        self.__ui.view_menu.aboutToShow.connect(self.__rehuco_view_icon_handler.resync_companion_checked_state)
        self.__ui.view_menu.aboutToShow.connect(self.__browsers_view_icon_handler.resync_companion_checked_state)
        self.__ui.view_menu.aboutToShow.connect(self.__documents_view_icon_handler.resync_companion_checked_state)
        self.__ui.view_menu.aboutToShow.connect(self.__log_view_icon_handler.resync_companion_checked_state)
        self.__ui.view_menu.aboutToShow.connect(self.__task_view_icon_handler.resync_companion_checked_state)

        # kept by name for the tests that reach them, as the node's indicator below is
        # pylint: disable=unused-private-member
        (
            self.__task_queue_status_indicator,
            self.__needs_a_look_indicator,
            self.__pending_saves_indicator,
        ) = self.__add_task_queue_indicators()
        # pylint: enable=unused-private-member
        # the local node's word, rightmost (#506): "Local Node: Running", or "Local Node: Stopped" grayed out
        self.__node_status_indicator = NodeStatusIndicator(self.__node_host, self.__node_network_access)
        self.statusBar().addPermanentWidget(self.__node_status_indicator)

        # image_previews_toggle_action/image_previews_action follow the same primary/companion split
        # as the two pairs above, but neither wraps a dock: both are declared in main_window.ui, and
        # the app-wide ImageViewerSettings singleton -- not a dock's own visibility -- is what the
        # *toggle* (the primary, on the toolbar) drives and is driven by (#71). The companion carries
        # the key, app-wide by default (`IMAGE_PREVIEWS`); the toggle only names it (__bind_ui_actions).
        self.__image_previews_icon_handler = ActionIconThemeHandler(
            self.__ui.image_previews_toggle_action,
            IMAGE_PREVIEWS_ICON_RESOURCE,
            companion=self.__ui.image_previews_action,
        )
        self.__ui.view_menu.aboutToShow.connect(self.__image_previews_icon_handler.resync_companion_checked_state)
        # seeded from the stored setting rather than left on the .ui's own `checked` default, and
        # seeded *before* the connection below so restoring a hidden-previews launch is not itself
        # written back as a fresh toggle
        self.__ui.image_previews_toggle_action.setChecked(shared_image_viewer_settings().previews_visible)
        self.__ui.image_previews_toggle_action.toggled.connect(self.__on_image_previews_toggled)

        # not Final, for the same reason the three docks above are not: assigned from
        # __setup_docking_system rather than __init__
        self.__main_docks = (
            self.__documents_dock_widget,
            self.__rehuco_dock_widget,
            self.__browsers_dock_widget,
            self.__bookmarks_dock_widget,
            self.__log_dock,
            self.__task_queue_dock,
            settings_dock,
        )
        # one per dock, each remembering where that dock was last pinned -- QtAds updates none of
        # this itself, so a dock dropped on the right sidebar would otherwise pin back to the default
        # forever (#279). Built here, before __init__'s restoreState, so a restored pin is caught too;
        # loaded immediately, so a dock left *unpinned* at quit still knows its side.
        self.__pin_side_handlers = tuple(
            QtAdsPinSideHandler(dock, f"{DOCK_PIN_SIDES_GROUP}/{dock.objectName()}") for dock in self.__main_docks
        )
        for handler in self.__pin_side_handlers:
            handler.load(persistent_settings())
        # settings_action stands in for the dock's own toggleViewAction() in File (a plain menu row,
        # unlike the toolbar button that action is shown as) -- see the companion parameter's docstring
        # for why that needs a second, differently-themed action rather than reusing the toggle
        # outright (#64). Kept (unlike every other ActionIconThemeHandler call site here) since
        # __setup_file_menu needs it to resync settings_action right before File shows.
        self.__settings_action_icon_handler = ActionIconThemeHandler(
            settings_dock.toggleViewAction(), SETTINGS_ICON_RESOURCE, companion=self.__ui.settings_action
        )

        # the menu's tail -- Settings, a separator, Quit -- is appended in code rather than declared in
        # the .ui, so it closes the menu after every row the .ui declares and Quit stays last (#64)
        # the separator ahead of Settings is also where the open-document list is inserted (__add_open_documents)
        # made here, not by `addSeparator()`: the wrapper of a Qt-made action was seen "already deleted" at the next
        # `aboutToShow` while the menu lived (the open finding of #459/#461), and a Python-made one is not
        self.__file_menu_tail_separator = QAction(self.__ui.file_menu)
        self.__file_menu_tail_separator.setSeparator(True)
        self.__ui.file_menu.addAction(self.__file_menu_tail_separator)
        self.__ui.file_menu.addAction(self.__ui.settings_action)
        self.__ui.file_menu.addSeparator()
        self.__ui.file_menu.addAction(self.__ui.quit_action)

        # the dock toggles lead the vertical action_bar, so the surfaces of the current work are the
        # first thing on it (#311). Settings is a dock too (#307) but reads as the app's preferences
        # rather than a surface of the current work, so it stays with the bottom group. The Root Catalog and the
        # Browsers lead the group, with the Bookmarks: they are where a resource is found, ahead of Documents, where it
        # is then worked on (#377, #461, #781).
        self.__ui.action_bar.addAction(self.__rehuco_dock_widget.toggleViewAction())
        self.__ui.action_bar.addAction(self.__browsers_dock_widget.toggleViewAction())
        self.__ui.action_bar.addAction(self.__bookmarks_dock_widget.toggleViewAction())
        self.__ui.action_bar.addAction(self.__documents_dock_widget.toggleViewAction())
        self.__ui.action_bar.addAction(self.__log_dock.toggleViewAction())
        self.__ui.action_bar.addAction(self.__task_queue_dock.toggleViewAction())
        # pushes theme/settings to the bottom of the vertical action_bar (#59)
        self.__ui.action_bar.addWidget(ToolBarStretch())
        self.__ui.action_bar.addAction(self.__ui.theme_action)
        self.__ui.action_bar.addActions(
            [self.__ui.node_toggle_action, self.__ui.web_toggle_action, self.__ui.connect_device_action]
        )
        self.__ui.action_bar.addAction(self.__ui.open_persona_browser_action)
        self.__ui.action_bar.addAction(self.__ui.image_previews_toggle_action)
        self.__ui.action_bar.addAction(settings_dock.toggleViewAction())

    def __add_documents_dock(self) -> QtAds.CDockWidget:
        """Build the documents area's own dock on the outer manager, open and filling the window (#268).

        **An ordinary dock, and the manager has no central widget at all.** The area used to be
        ``CDockManager.setCentralWidget``'s permanent, tabless dock, which is precisely what made it the
        one surface the user could not put away -- so a window whose documents were all closed still
        gave the whole of itself to an empty area, and the Log or Tasks dock could only ever be a strip
        under it. Dropping the central widget is what lets the three be peers
        ([[plugins#dock-shell]]): this one is added first, and with nothing else placed yet it takes the
        whole container, so a fresh layout still opens with documents filling the window and the two
        bottom docks (hidden) splitting off below it.

        Closable, movable, floatable, focusable and pinnable -- the same feature set the Log and Tasks pair
        carries, and the reason :meth:`__reveal_documents_dock` exists: a dock the user can put away is
        a dock an open has to bring back.

        **Open by default**, unlike those two: the documents area is what the window is *for*, and a
        first run that showed nothing but chrome would leave nowhere for an opened file to land until the
        user found a toggle.

        :returns: the dock, open.
        """
        dock = QtAds.CDockWidget(self.__dock_manager, DOCUMENTS_DOCK_TITLE)
        dock.setObjectName(DOCUMENTS_DOCK_OBJECT_NAME)
        features = QtAds.CDockWidget.DockWidgetFeature
        dock.setFeatures(
            features.DockWidgetClosable
            | features.DockWidgetMovable
            | features.DockWidgetFloatable
            | features.DockWidgetFocusable
            | features.DockWidgetPinnable
        )
        dock.setWidget(self.__documents_dock)
        self.__dock_manager.addDockWidget(QtAds.CenterDockWidgetArea, dock)
        return dock

    @override
    def showEvent(self, event: QShowEvent) -> None:
        """Seed the fresh layout's Documents/Log/Tasks split the first time this window is shown
        (#268).

        Here rather than in ``__init__`` because a splitter that has never been laid out refuses to be
        sized: before the first show its panes read as three equal thirds and ``setSplitterSizes`` on
        them does not take (measured offscreen). Once, and only for a layout that did not restore -- see
        :meth:`__seed_bottom_dock_heights` and :attr:`__bottom_dock_heights_seeded`; the flag is also
        what keeps every *later* ``show()`` (the tray's un-hide, :meth:`raise_and_activate`) from
        re-seeding a layout the user has since dragged.

        :param event: the show event, passed on to ``QMainWindow`` first so the layout this reads has
            actually happened.
        """
        super().showEvent(event)
        if not self.__bottom_dock_heights_seeded:
            self.__bottom_dock_heights_seeded = True
            self.__seed_bottom_dock_heights()

    def __seed_bottom_dock_heights(self) -> None:
        """Give the Documents dock the bulk of a fresh layout's height, and each bottom dock a strip
        (#268).

        **Only needed because there is no central widget any more.** A `CDockManager`'s central area
        expands and the areas around it keep their own size hints, which is what used to leave the
        documents area with the window whatever the Log and Tasks docks asked for. As a peer of theirs
        it is just another splitter pane, sized from its content's hint -- and an *empty* documents area
        hints small while a `LogWidget`'s table hints large, so revealing both bottom docks on a fresh
        install squeezed the documents down to under a sixth of the window (measured offscreen). Which
        is backward: the strip under the thing it is about is exactly what :meth:`__add_log_dock` says
        a log dock is.

        The split is applied while the two docks are **briefly open** -- a hidden pane has no size to
        set -- and survives them being hidden again, so it is what the *first* reveal of either one
        lands on. The round trip is invisible despite running on a window already on screen: no event
        loop spins between the two toggles, so nothing is ever repainted with a dock open, and the
        companion actions `ActionIconThemeHandler` mirrors end up back where they started.

        Sized off the splitter's own current total, so the *arithmetic* is generic in the number of
        bottom docks (every pane after the first, the Documents dock being the one added before them)
        -- but the two toggles name the Log and Tasks docks, so a third bottom dock would have to join
        both pairs or be hidden while the split is measured. Which is one reason the Settings dock is a
        tab in the Documents area instead (:meth:`__add_settings_dock`).
        """
        area = self.__documents_dock_widget.dockAreaWidget()
        if area is None:  # pragma: no cover  (the dock is placed at construction and never removed)
            return
        self.__log_dock.toggleView(True)
        self.__task_queue_dock.toggleView(True)
        sizes = self.__dock_manager.splitterSizes(area)
        total = sum(sizes)
        bottom = round(total * BOTTOM_DOCK_HEIGHT_SHARE)
        self.__dock_manager.setSplitterSizes(area, [total - bottom * (len(sizes) - 1), *[bottom] * (len(sizes) - 1)])
        self.__log_dock.toggleView(False)
        self.__task_queue_dock.toggleView(False)

    def __reveal_documents_dock(self) -> None:
        """Show the Documents dock if it is hidden, and bring its tab to the front (#268).

        Every open funnel runs this first -- :meth:`open_file`, :meth:`open_folder`,
        :meth:`open_archive` (so the ``File`` dialogs, ``Open recents``, argv, the shell verbs and the
        single-instance forward are all covered, since each reaches the documents area through one of
        the three) and :meth:`__restore_session`. A file opened into a dock the user has closed, or that
        sits behind the Log dock's tab, would otherwise be added, made current and focused somewhere
        invisible: the window would look exactly as it did before, and ``File`` > ``Close`` would
        suddenly be enabled for a document nobody can see.

        ``toggleView(True)`` on an already-open dock is a no-op, and so is ``setAsCurrentTab()`` on one
        already at the front, so this costs nothing in the overwhelmingly common case. Focus is
        deliberately *not* taken here: which document gets it is `DocumentsDock`'s own to decide, which
        it does for the dock it is about to make current.

        A **floating** Documents dock is its own top-level window, and "raised" means something more
        for it: fronting its tab does nothing about the window sitting behind this one, so the container
        itself is raised and activated. Done by hand because the binding exposes only ``QWidget``'s
        ``raise_`` on a dock, not ADS's own ``CDockWidget::raise()`` that does exactly this (checked:
        the bound one does not even reopen a closed dock). Ordered after the main window's own
        ``raise_and_activate`` on a forwarded open (`Application.open_path`), so the floating window
        ends up on top of the window that was just activated rather than under it.

        Session restore runs this too, but does not get the last word on visibility: ``__init__``
        restores the outer layout *after* the session, so a window closed with the Documents dock hidden
        opens with it hidden again -- with the session's documents waiting inside it, unread (#66).
        """
        self.__documents_dock_widget.toggleView(True)
        self.__documents_dock_widget.setAsCurrentTab()
        container = self.__documents_dock_widget.floatingDockContainer()
        if container is not None:
            container.raise_()
            container.activateWindow()

    def __add_log_dock(self) -> QtAds.CDockWidget:
        """Build the app-wide log dock on the outer manager, hidden by default (#200).

        A plain ``CDockWidget``, not a `DockableDialog`: that framework's whole addition over a dock is
        the "Restore on start" checkbox, which belongs to a modeless dialog and not to a log -- whether
        this reopens with the window is simply whether it was open when the window closed, which the
        outer manager's saved layout already records.

        **Hidden by default**, and the dock area is the bottom one: a log is read across the width of the
        window, under the thing it is about, and a first run should show the resource being edited rather
        than a log of having opened it.

        The widget is attached to the bridge here, at construction, rather than on first reveal: the
        replay is what makes a dock opened later worth opening, and it costs one batch of rows in a model
        that is not on screen.

        :returns: the dock, hidden.
        """
        self.__log_widget.attach_to(shared_log_bridge())
        shared_logs_settings().app_limit_changed.connect(self.__on_app_log_limit_changed)  # type: ignore[attr-defined]

        dock = QtAds.CDockWidget(self.__dock_manager, LOG_DOCK_TITLE)
        dock.setObjectName(LOG_DOCK_OBJECT_NAME)
        features = QtAds.CDockWidget.DockWidgetFeature
        dock.setFeatures(
            features.DockWidgetClosable
            | features.DockWidgetMovable
            | features.DockWidgetFloatable
            | features.DockWidgetFocusable
            | features.DockWidgetPinnable
        )
        dock.setWidget(self.__log_widget, QtAds.CDockWidget.eInsertMode.ForceNoScrollArea)
        self.__log_widget.setMinimumHeight(LOG_DOCK_MIN_HEIGHT)
        dock.setMinimumSizeHintMode(QtAds.CDockWidget.eMinimumSizeHintMode.MinimumSizeHintFromContentMinimumSize)
        self.__dock_manager.addDockWidget(QtAds.BottomDockWidgetArea, dock)
        dock.toggleView(False)
        return dock

    def __restore_task_queue(self) -> None:
        """Read the saved queue, drop what the two "clear on restart" settings say to, and restore
        the rest -- before anything else touches :attr:`__task_queue` (#202,
        [[appendices.task-queue#lifetime]]).

        **Applied at load, before ``restore()``.** A clear-on-restart setting turned on after the app
        was last closed is then honored on the very next start rather than the one after, and the
        dropped jobs never enter the queue at all -- no ``jobs_removed`` churn, no flash of rows
        vanishing as the window opens. Which of the two held-back states unfinished work restarts in is
        *resume tasks on restart*'s to decide, not this method's: eligibility is per-job, so a newly
        enqueued job runs immediately regardless.
        """
        register_library_scan_kind()
        settings = TasksSettings()
        settings.load(persistent_settings())
        items = self.__task_queue_store.read_items()
        dropped_states: set[TaskRowKey] = set()
        if settings.clear_done_on_restart:
            dropped_states.add(JobState.DONE)
        if settings.clear_failed_on_restart:
            # a done task that was not clean is swept with the failed ones, not the done ones (#712)
            dropped_states.update((JobState.FAILED, UNCLEAN_DONE))
        if dropped_states:
            # a failed save still holds the edits it could not land (#497): never swept, whatever the setting says.
            # Nor is a task others wait for (#767): they would go with it, and nobody is there to be asked
            waited_for = {parent for item in items if isinstance(parent := item.get("parent"), str)}
            items = [
                item
                for item in items
                if saved_row_key(item) not in dropped_states
                or (item.get("job_state") == JobState.FAILED and item.get("kind") == SAVE_RECORD_KIND)
                or (isinstance(uid := item.get("uid"), str) and uid in waited_for)
            ]
        unfinished_state = JobState.QUEUED if settings.resume_on_restart else JobState.PAUSED
        self.__task_queue_store.restore(items, unfinished_state=unfinished_state)
        finish_replaced(self.__task_queue)

    def __add_task_queue_dock(self) -> QtAds.CDockWidget:
        """Build the app-wide task queue dock on the outer manager, hidden by default (#202).

        The same shape as :meth:`__add_log_dock`, and for the same reasons: a plain ``CDockWidget``
        rather than a `DockableDialog` (whose only addition, the "Restore on start" checkbox, belongs
        to a modeless dialog and not to a queue whose visibility the outer manager's saved layout
        already records), placed beside it in the bottom area, hidden until asked for.

        :returns: the dock, hidden.
        """
        dock = QtAds.CDockWidget(self.__dock_manager, TASK_QUEUE_DOCK_TITLE)
        dock.setObjectName(TASK_QUEUE_DOCK_OBJECT_NAME)
        features = QtAds.CDockWidget.DockWidgetFeature
        dock.setFeatures(
            features.DockWidgetClosable
            | features.DockWidgetMovable
            | features.DockWidgetFloatable
            | features.DockWidgetFocusable
            | features.DockWidgetPinnable
        )
        dock.setWidget(self.__task_queue_widget)
        self.__dock_manager.addDockWidget(QtAds.BottomDockWidgetArea, dock)
        dock.toggleView(False)
        return dock

    def __add_rehuco_dock(self) -> QtAds.CDockWidget:
        """Build the Root Catalog dock on the outer manager, closed by default (#377): the open ``.rehuco``'s roots,
        with Refresh on its title bar (#461).

        **Tabbed into the Documents area**, exactly as the Settings dock is
        (:meth:`__add_settings_dock`) and for the same reason: a third named dock in the bottom area would
        have to join :meth:`__seed_bottom_dock_heights`'s measuring pair, while a tab adds no pane. The
        area is non-None here -- ``__add_documents_dock`` runs first and its dock is never removed.

        **Closed by default**, like Log, Tasks and Settings: no ``.rehuco`` is open on a fresh install, so
        nothing is there to show until one is opened, which reveals it
        (:meth:`__reveal_rehuco_dock`). Closing it here also puts Documents back in front, QtAds having
        made this the area's current tab as the last one added.

        :returns: the dock, closed.
        """
        dock = QtAds.CDockWidget(self.__dock_manager, REHUCO_DOCK_TITLE)
        dock.setObjectName(REHUCO_DOCK_OBJECT_NAME)
        features = QtAds.CDockWidget.DockWidgetFeature
        dock.setFeatures(
            features.DockWidgetClosable
            | features.DockWidgetMovable
            | features.DockWidgetFloatable
            | features.DockWidgetFocusable
            | features.DockWidgetPinnable
        )
        dock.setWidget(self.__roots_panel)
        dock.setTitleBarActions(self.__roots_panel.title_bar_actions)
        self.__dock_manager.addDockWidget(
            QtAds.CenterDockWidgetArea, dock, self.__documents_dock_widget.dockAreaWidget()
        )
        dock.toggleView(False)
        return dock

    def __add_browsers_dock(self) -> QtAds.CDockWidget:
        """Build the Browsers dock on the outer manager, closed by default (#461): every browser over the open
        catalog's cache, with New Table Browser on its title bar.

        Tabbed into the Documents area and closed, for the reasons the Root Catalog dock is
        (:meth:`__add_rehuco_dock`); an open catalog reveals both (:meth:`__reveal_catalog_docks`), and either can
        be dragged beside the other from there.

        :returns: the dock, closed.
        """
        dock = QtAds.CDockWidget(self.__dock_manager, BROWSERS_DOCK_TITLE)
        dock.setObjectName(BROWSERS_DOCK_OBJECT_NAME)
        features = QtAds.CDockWidget.DockWidgetFeature
        dock.setFeatures(
            features.DockWidgetClosable
            | features.DockWidgetMovable
            | features.DockWidgetFloatable
            | features.DockWidgetFocusable
            | features.DockWidgetPinnable
        )
        dock.setWidget(self.__browsers_dock)
        dock.setTitleBarActions(self.__browsers_dock.title_bar_actions)
        self.__dock_manager.addDockWidget(
            QtAds.CenterDockWidgetArea, dock, self.__documents_dock_widget.dockAreaWidget()
        )
        dock.toggleView(False)
        return dock

    def __setup_bookmarks_menu(self) -> None:
        """Put ``Bookmarks`` between ``Browsers`` and ``View`` (#782): its commands, then the open catalog's tree, a
        click on a bookmark showing its record in the preview."""
        store = shared_bookmarks_store()
        bookmarker = Bookmarker(store, self.__documents_dock, shared_root_catalog_settings(), self)
        menu = BookmarksMenu(
            store,
            self.__bookmark_records,
            self.__bookmark_opener,
            bookmarker.action,
            self.__bookmarks_dock_widget,
            self,
        )
        menu.failed.connect(self.__bookmarks_notices.report)
        self.__ui.menu_bar.insertMenu(self.__ui.view_menu.menuAction(), menu)

    def __make_node_network_access(self) -> NodeNetworkAccess:
        """The firewall side of the local node (#515), with a first check of what the settings ask for."""
        access = NodeNetworkAccess(shared_node_settings(), self.__node_host, self, parent=self)
        access.check_later()
        return access

    def __make_connect_device(self) -> ConnectDevice:
        """**Connect a Device…** (#796), a failure of its one more notice on the window's banner."""
        connect_device = ConnectDevice(
            self.__ui.connect_device_action, self.__node_host, shared_node_settings(), self, parent=self
        )
        connect_device.changed.connect(self.__show_window_banners)
        return connect_device

    def __make_browsers_dock(self) -> BrowsersDock:
        """Build what the Browsers dock shows, over the open catalog, its bookmarked records marked (#785).

        :returns: the dock's content.
        """
        shared_bookmarks_store().changed.connect(self.__on_bookmarks_changed)
        return BrowsersDock(self.__root_catalog, self, stylesheet_host=self.__dock_manager)

    def __on_bookmarks_changed(self) -> None:
        """Mark in the browsers the records bookmarked now, and filter by them."""
        self.__browsers_dock.set_bookmarked(shared_bookmarks_store().uids())

    def __make_bookmarks_dock(self) -> BookmarksDock:
        """Build what the Bookmarks dock shows, over the open catalog's bookmarks (#781): a bookmark opens through the
        ordinary route, and one that opens nothing says why on the status bar.

        :returns: the dock's content.
        """
        store = shared_bookmarks_store()
        return BookmarksDock(store, self.__bookmark_records, self.__bookmark_opener, self)

    def __add_bookmarks_dock(self) -> QtAds.CDockWidget:
        """Build the Bookmarks dock on the outer manager (#781): tabbed into the Documents area and closed, as the
        Browsers dock is (:meth:`__add_browsers_dock`), but revealed by its toggle alone.

        :returns: the dock, closed.
        """
        dock = QtAds.CDockWidget(self.__dock_manager, BOOKMARKS_DOCK_TITLE)
        dock.setObjectName(BOOKMARKS_DOCK_OBJECT_NAME)
        features = QtAds.CDockWidget.DockWidgetFeature
        dock.setFeatures(
            features.DockWidgetClosable
            | features.DockWidgetMovable
            | features.DockWidgetFloatable
            | features.DockWidgetFocusable
            | features.DockWidgetPinnable
        )
        dock.setWidget(self.__bookmarks_dock)
        self.__dock_manager.addDockWidget(
            QtAds.CenterDockWidgetArea, dock, self.__documents_dock_widget.dockAreaWidget()
        )
        dock.toggleView(False)
        return dock

    def __add_settings_dock(self) -> QtAds.CDockWidget:
        """Build the Settings dock on the outer manager, closed by default (#47, #307).

        **The same plain ``CDockWidget`` the two above are**, which is the whole of #307: this was the
        app's last `DockableDialog`, and that framework's only addition over a dock -- a "Restore on
        start" checkbox, with a second copy of the dock's visibility persisted beside the layout to
        feed it -- is the thing those two docstrings each explain not wanting. The cost is the
        capability that checkbox was: leaving Settings open now and still having it stay shut next
        launch. Open at close is open at start from here on, exactly as it is for the other three.

        **Tabbed into the Documents area, not the bottom one.** :meth:`__seed_bottom_dock_heights`
        toggles the Log and Tasks docks open and closed to measure a fresh layout's split, and a third
        named dock down there would have to join both of those pairs and take a share of the height
        the settings pages are far too tall to live in. A tab inside the Documents area adds no pane,
        so that method's "pane 0 is Documents" still holds and it needs nothing. The area is non-None
        here -- ``__add_documents_dock`` runs first and its dock is never removed -- and passing
        ``None`` instead would fall back to "add to the container", which is exactly the fourth pane
        this avoids.

        **Closed by default**, like Log and Tasks: settings are somewhere you go, and a first run
        should open on the documents area rather than on its own preferences. Closing it here is also
        what puts Documents back in front, QtAds having made this the area's current tab as the
        last one added.

        :returns: the dock, closed.
        """
        dock = QtAds.CDockWidget(self.__dock_manager, SETTINGS_DOCK_TITLE)
        dock.setObjectName(SETTINGS_DIALOG_OBJECT_NAME)
        features = QtAds.CDockWidget.DockWidgetFeature
        dock.setFeatures(
            features.DockWidgetClosable
            | features.DockWidgetMovable
            | features.DockWidgetFloatable
            | features.DockWidgetFocusable
            | features.DockWidgetPinnable
        )
        dock.setWidget(self.__settings_dialog)
        self.__dock_manager.addDockWidget(
            QtAds.CenterDockWidgetArea, dock, self.__documents_dock_widget.dockAreaWidget()
        )
        dock.toggleView(False)
        return dock

    def __confirm_quit(self) -> bool:
        """Ask how to quit while a task runs, or when quitting would lose work (#770, #202,
        [[appendices.task-queue#teardown]]).

        **Silent in the common case**: nothing running, and every unfinished job one that can be stopped part-way
        leaving nothing behind and is written to the queue file, so the app quits with no prompt at all
        ([[appendices.task-queue#lifetime]]). Otherwise :class:`~.tasks.QuitQuestion` asks, and asks again while a
        quit is scheduled: *Finish and Quit* and *Finish All and Quit* schedule it, or change what the one scheduled
        waits for, and the window stays open; *Quit* takes the scheduled quit's row away and goes on; *Cancel* changes
        nothing.

        :returns: whether the close may proceed now.
        """
        scheduler = self.__quit_scheduler
        choice = QuitQuestion.ask(self.__task_queue, self, ask_always=scheduler.active, ignore=scheduler.serial)
        if choice is QuitChoice.QUIT:
            scheduler.stop()
            return True
        if choice is not QuitChoice.CANCEL:
            scheduler.schedule(choice)
            self.__reveal_dock(self.__task_queue_dock)  # the Quit row is the scheduled quit's handle
        return False

    def __close_guards_pass(self, session_restore: SessionRestoreSettings, *, scheduled: bool) -> bool:
        """Ask what a close must ask before it goes: the dirty documents, then the tasks (#176, #770).

        A close while a scheduled quit counts down is that quit, as is the one its countdown asks for: the tasks are
        not asked about again, and a refusal over the dirty documents calls the quit off, so the jobs start again.
        **Through the questions the countdown is held back**, since their event loops would show it and run it out
        into a close Qt ignores as re-entrant. A save asked for starts though the quit holds every other start, as
        every save does.

        :param session_restore: the session settings, read for this close.
        :param scheduled: whether the close is the one a scheduled quit's countdown asked for.
        :returns: whether the close may go on.
        """
        scheduler = self.__quit_scheduler
        if scheduler.counting_down:
            scheduler.stop()  # a close while the countdown is shown is the quit it counts down to
            scheduled = True
        with scheduler.holding_due():
            # with the edits kept across the quit (#497) there is nothing to ask about them
            if not session_restore.keep_unsaved_changes:
                dirty_models = [model for model in self.__documents_dock.open_document_models() if model.dirty]
                if not confirm_and_save_dirty(self, dirty_models, self.__pending_saves):
                    if scheduled:
                        scheduler.call_off()  # the quit it scheduled is over, and the jobs start again
                    return False
            return scheduled or self.__confirm_quit()

    def __on_scheduled_quit(self) -> None:
        """Quit as a scheduled quit's countdown ends or is answered Quit (#770): the close asks nothing about tasks."""
        self.__scheduled_quit_due = True
        self.request_quit()

    def __shutdown_task_queue(self) -> None:
        """Pause, wait, save, then shut the task queue down ([[appendices.task-queue#teardown]]).

        Silent in the common case: pausing and waiting settle every unfinished job that is
        interruptible without losing anything, so the queue is written and torn down with no prompt.
        ``wait_until_idle`` **reports** rather than hangs -- a job ignoring its checkpoints must never
        turn "quit" into a window that will not close -- so a job left running is logged, not blocked
        on.

        Shutting down leaves every job as the pause left it, so what was saved stays true (#497). The task queue
        dock's widget is detached **before** ``shutdown()`` all the same: a job still running is asked to pause
        again, and the ``job_updated`` that says so would otherwise schedule a wake-up whose dispatch runs against a
        widget already being torn down.
        """
        # the coordinator is process-wide and outlives this window (#204), so its listener has to be
        # taken back rather than left pointing at a queue that is about to be shut down
        self.__resource_events.stop_carrying_renames()
        self.__resource_events.detach()
        self.__task_queue.pause(by_app=True)  # the app's hold, so a row asked for again goes back in line (#763)
        if not self.__task_queue.wait_until_idle():
            LOG.warning("The task queue did not settle before quitting; the unfinished job may be lost.")
        self.__task_queue_store.save()
        self.__pending_saves.detach()
        self.__move_landings.detach()
        self.__task_queue_widget.detach()
        self.__task_queue.shutdown()
        # the host is this window's, and the process-wide hosting outlives it
        DEFAULT_RECORD_MOVE_HOST.install(None)
        DEFAULT_TEMPORARY_FOLDER_NAMING.install(None)

    def __on_app_log_limit_changed(self, limit: int) -> None:
        """Re-cap the app-wide log surface as the setting changes.

        The bridge re-caps itself (:func:`~rehuco_agent.app_logging.shared_log_bridge`); this is the
        surface's half, so a limit lowered in the settings dialog reaches a dock that is open and
        scrolled back rather than waiting for a restart ([[appendices.logging#buffers]]).

        :param limit: the newly-configured limit.
        """
        self.__log_widget.limit = limit

    @property
    def log_widget(self) -> LogWidget:
        """The app-wide log surface hosted by the log dock (#200)."""
        return self.__log_widget

    @override
    def closeEvent(self, event: QCloseEvent) -> None:
        """Route to tray (#205), or guard the app close: prompt for dirty documents, saving the
        checked ones.

        **Tray routing comes first.** While the tray icon exists and this close was not requested
        through :meth:`request_quit` (a window close via the titlebar/Alt+F4, not File > Quit or the
        tray menu's own Quit), the event is ignored and the window is hidden instead -- nothing below
        runs, so a document's edits and the task queue are left exactly as they were. The quit flag is
        read and cleared right away, before either branch: a refused guard below must not leave a
        stale "this was a real quit" reading that would skip tray routing on the *next*, unrelated
        close.

        Otherwise, the prompt itself, and the guarded save of each checked document, are the shared
        batch guard
        (:func:`~rehuco_agent.documents.confirm_and_save_dirty.confirm_and_save_dirty`, #176) --
        the same one :meth:`~rehuco_agent.documents.documents_dock.DocumentsDock.close_all` uses. Then the tasks
        (:meth:`__confirm_quit`, #770): a quit scheduled to wait for them leaves the window open, and the close its
        countdown asks for asks nothing more about them. What
        is specific here is the follow-on: a refusal (the prompt canceled, or a failed save's
        retry/cancel dialog canceled, #146) aborts the app close, so the window stays open with its
        edits and the session intact. Crucially, that keeps a failure from skipping the persistence
        steps below (window state, session, recents, theme) while the window closes anyway -- once the
        guard has passed, they always run.

        An accepted close always ends with an **explicit** application quit -- see the comment on that
        block for why Qt's own last-window-closed quit cannot be relied on, with a window hidden to tray
        (#205) or a floating dock window still on screen (#507).

        :param event: the close event to accept or ignore.
        """
        quit_requested = self.__quit_requested
        self.__quit_requested = False
        scheduled, self.__scheduled_quit_due = self.__scheduled_quit_due, False
        if self.__tray_icon is not None and not quit_requested:
            event.ignore()
            self.hide_to_tray()
            return

        session_restore = SessionRestoreSettings()
        session_restore.load(persistent_settings())
        if not self.__close_guards_pass(session_restore, scheduled=scheduled):
            event.ignore()
            return

        # every guard has passed, so the session is captured while the players still hold their videos and stages (#576)
        self.__sessions.capture()
        # and a video still playing is stopped where it is and what it recorded is written before the process goes:
        # the thread that writes it is a daemon (#317)
        self.__documents_dock.stop_playback(PLAYBACK_WRITE_TIMEOUT)

        if session_restore.keep_unsaved_changes:
            self.__unsaved_changes.keep(self.__documents_dock.open_document_widgets())
        else:
            self.__unsaved_changes.forget()

        # the node goes first, and fast: a node still starting is killed outright, a running one gets a short grace
        # (#506), so quitting never waits on it
        self.__node_host.stop()
        # a search still going is left behind, and what it found so far is written with the rest below (#521)
        shared_tool_discovery().stop()

        # the guards have passed, so the window is going: no answer from the presence scan may reach it from here on.
        # A call still blocked on a switched-off server is left where it is -- its thread is a daemon, and the process
        # does not wait for it (borco_core.path_presence, #464)
        self.__remembered.stop()
        self.__unsaved_changes.stop()
        # nor from the open documents' folder notifiers; the roots' stop with the catalog, below (#511)
        self.__document_registry.stop_watching()

        # the open catalog is remembered and detached before the queue is shut down, for the reason the Tasks
        # widget is detached first (__shutdown_task_queue): shutdown calls every listener still attached, and a
        # listener whose cache is closing has nothing left to say (#377). Detaching it lets the file go, which is
        # when the Browsers dock remembers its browsers. A catalog still waiting for its device (#464) is still the
        # one to reopen
        self.__rehuco_settings.current_path = self.__root_catalog.rehuco_path or self.__remembered.deferred_rehuco
        self.__rehuco_settings.save(persistent_settings())
        self.__roots_panel.detach()
        self.__browsers_dock.detach()
        self.__root_catalog.detach()
        # pause, wait, save, shut down (#202, [[appendices.task-queue#teardown]]) -- before the outer
        # dock layout is captured below
        self.__shutdown_task_queue()

        self.__save_window_state()
        # same moment, same shape: where each main dock was last pinned, so the next launch
        # sends its pin button back there rather than to the default (#279)
        for handler in self.__pin_side_handlers:
            handler.save(persistent_settings())
        self.__sessions.save()
        self.__documents_dock.save_preview_layouts()
        self.__settings_dialog.save_filter_state()
        shared_tools_settings().save(persistent_settings())
        self.__recent_files.save(persistent_settings())
        self.__theme_settings.mode = self.__theme_model.mode
        self.__theme_settings.save(persistent_settings())
        if self.__tray_icon is not None:
            # the icon is taken down first so it never outlives the window it controls
            self.__tray_icon.hide()
            self.__tray_icon.deleteLater()
            self.__tray_icon = None
        # An explicit quit, never left to Qt's last-window-closed machinery, which fails to come in two ways. A
        # window hidden to tray is no longer a *visible* primary window, so closing it never fires that quit:
        # Quit from the tray menu while hidden would run this whole teardown and then leave ``exec()`` running
        # forever (#205, confirmed empirically offscreen). And a floating dock window -- a torn-out Settings, a
        # Browsers window -- is a top-level window of its own with no transient parent, so while one is on screen
        # this window is not the last one either; closing it afterward is a close QtAds ignores (it hides
        # instead), and the process lives on with nothing on screen (#507, measured on the real display). Nothing
        # is freed here: quit() only ends the event loop once this event has been handled
        if (app := QApplication.instance()) is not None:  # pragma: no branch  (always exists here)
            app.quit()
        super().closeEvent(event)

    def __first_session_key(self) -> SessionKey:
        """Whose documents this start opens (#798): the current user's, in the catalog about to be reopened. Its id is
        the remembered one, since a catalog on a share is opened only once its device answers."""
        restore = SessionRestoreSettings()
        restore.load(persistent_settings())
        reopened = restore.restore_root_catalog and self.__rehuco_settings.current_path is not None
        catalog_id = self.__rehuco_settings.current_id if reopened else None
        return SessionKey(catalog_id, shared_identity_settings().current_username)

    def __make_document_sessions(self, first: SessionKey) -> DocumentSessions:
        """What keeps the open documents apart for each catalog and user (#798), following both.

        :param first: whose session was loaded.
        :returns: it, before any catalog is opened.
        """
        host = DocumentSessionsHost(
            self,
            self.__documents_dock,
            self.__session,
            self.__remembered,
            self.__unsaved_changes,
            self.__pending_saves,
            self.__reveal_documents_dock,
        )
        sessions = DocumentSessions(host, first, self)
        self.__root_catalog.opened.connect(sessions.on_catalog_opened)
        self.__remembered.rehuco_gone.connect(sessions.on_catalog_lost)
        shared_identity_settings().current_username_changed.connect(sessions.on_username_changed)
        return sessions

    def __confirm_user_change(self) -> bool:
        """Whether the current user may become another, asking about the unsaved documents first (#798).

        :returns: ``False`` when the user canceled.
        """
        return self.__sessions.may_change_user()

    def __restore_session_if_enabled(self) -> None:
        """Apply the loaded session (#65) and reopen the ``.rehuco`` (#377), each unless its own toggle on
        the Session page has turned that off (#408).

        Only the *apply* step is gated: the session is still loaded, and ``DocumentSessions.capture`` still
        runs on every close, so a run with the toggle off ends by recording its own open set -- the
        skipped session's documents survive only as closed entries under the LRU cap, and
        re-enabling the toggle restores the most recent close, not the pre-toggle session.
        """
        session_restore_settings = SessionRestoreSettings()
        session_restore_settings.load(persistent_settings())
        self.__restore_session(session_restore_settings)
        # whether or not the documents were restored: the setting that kept the edits is about quitting. Before the
        # catalog, so that edits kept with one that does not open are not left behind with it (#798)
        self.__unsaved_changes.reopen(self.__sessions.key.path.name)
        if self.__rehuco_settings.current_path is None:
            self.__sessions.on_catalog_lost()  # the one to reopen was found gone
        if session_restore_settings.restore_root_catalog:
            self.__restore_rehuco()

    def __restore_rehuco(self) -> None:
        """Reopen the ``.rehuco`` the last run left open (#377), quietly.

        Nothing is asked of the user at start: a file that is gone or unreadable is logged by the dock and
        forgotten here, so the next run does not trip over it again. Revealed like a session restore is --
        the outer layout restored afterward still has the last word on whether the dock ends up visible.

        One on a share or a removable drive is **not opened here** (#464): whether its device is there is not known
        until it has been asked, and the start does not wait for that. :meth:`__on_rehuco_arrived` opens it when it
        answers; until then it stays the one to reopen, so a device that never answers loses nothing.
        """
        path = self.__rehuco_settings.current_path
        if path is None or self.__remembered.defer_rehuco(path):
            return
        self.__reopen_rehuco(path)

    def __on_rehuco_arrived(self, path: Path) -> None:
        """The deferred ``.rehuco`` is there (#464): open it, unless the user opened another catalog meanwhile."""
        if self.__root_catalog.rehuco_path is None:
            self.__reopen_rehuco(path)

    def __reopen_rehuco(self, path: Path) -> None:
        """Open the last run's ``.rehuco``, or forget it when it does not open: the documents restored for it stay open
        with no catalog (#798).

        :param path: the catalog.
        """
        if self.__root_catalog.open_rehuco(path):
            self.__reveal_catalog_docks()
            self.__mapping_timer.start(0)
        else:
            self.__rehuco_settings.current_path = None
            self.__sessions.take_refusal()
            self.__sessions.on_catalog_lost()

    def __restore_session(self, restore: SessionRestoreSettings) -> None:
        """Reopen the documents the last session left open that are there, restoring their dock layout and focus --
        without reading any of their files up front (#66); see ``DocumentsDock.restore_session``.

        **Every one of them gets its dock here, in its place** (#698). A document on a fixed local drive whose file is
        gone was forgotten already (#464), instead of made into an empty locked ``missing`` dock. A document on a
        share or a removable drive is **held**: its dock is there, locked and unread, until its device answers
        (``DocumentsDock.storage_answered``), and is asked again each time its tab is shown while it does not.

        Reveals the Documents dock first, like every other open funnel (#268) -- see
        :meth:`__reveal_documents_dock` for why the outer layout restored afterward still has the last
        word on whether it ends up visible.

        :param restore: the Session page's choices: which kinds of storage to restore documents from. Both off is
            the old single toggle off (#408): nothing is restored and the Documents dock is left as the layout has it.
        """
        if not restore.restore_local_documents and not restore.restore_remote_documents:
            return
        now, held = self.__remembered.documents_to_restore(restore)
        LOG.info("Session: %d documents restored, %d of them waiting for their storage", len(now), len(held))
        self.__reveal_documents_dock()
        self.__documents_dock.restore_session(self.__session, now, held)

    def __save_window_state(self) -> None:
        """Persist this window's current size/position, toolbar layout, outer dock layout, and the
        app-wide log surface's own filters (#200)."""
        self.__window_settings.geometry = bytes(self.saveGeometry().data())
        self.__window_settings.toolbars_state = bytes(self.saveState(TOOLBARS_STATE_VERSION).data())
        with self.__maximize_handler.unmaximized():
            self.__window_settings.outer_layout = QtAdsLayout(self.__dock_manager).save(self.__outer_dock_state)
        self.__window_settings.maximized_dock = self.__maximize_handler.maximized_name
        self.__window_settings.save()

    def __outer_dock_state(self, dock: QtAds.CDockWidget) -> bytes | None:
        """The content state an outer dock's layout entry carries (#102): the Log dock's filters, the Tasks dock's
        nested layout, and the Bookmarks dock's split and columns (#781). The other docks restore their content at
        moments of their own -- the session, a catalog.

        :param dock: an outer dock.
        :returns: its content's state, or ``None``.
        """
        if dock is self.__log_dock:
            return self.__log_widget.save_state()
        if dock is self.__task_queue_dock:
            return self.__task_queue_widget.save_state()
        if dock is self.__bookmarks_dock_widget:
            return self.__bookmarks_dock.save_state()
        return None

    def __restore_outer_dock_state(self, dock: QtAds.CDockWidget, state: bytes) -> None:
        """Hand an outer dock the content state :meth:`__outer_dock_state` saved for it.

        :param dock: an outer dock.
        :param state: what its layout entry carried.
        """
        if dock is self.__log_dock:
            self.__log_widget.restore_state(state)
        elif dock is self.__task_queue_dock:
            self.__task_queue_widget.restore_state(state)
        elif dock is self.__bookmarks_dock_widget:
            self.__bookmarks_dock.restore_state(state)

    def __place_unnamed_outer_dock(self, dock: QtAds.CDockWidget) -> None:
        """Leave an outer dock the saved layout does not name where the window built it (#102) -- Log and Tasks in
        the bottom area, the rest tabbed beside Documents -- closed, but Documents itself, which stays open.

        :param dock: the dock the layout left out.
        """
        dock.toggleView(dock is self.__documents_dock_widget)

    def open_path(self, path: Path | str) -> None:
        """Open ``path``, dispatching to :meth:`open_file`, :meth:`open_folder`, or
        :meth:`open_archive` by its kind.

        The single entry point for anything an outside caller (argv, Windows ProgID/shell-verb
        forwarding, a ``QFileOpenEvent``, #43) hands in without already knowing which kind it is.

        :param path: filesystem path to a ``.rehu`` file, to a directory-scoped resource's
            directory, to an archive file ([[data-model#resource-scoping]]), or to a ``.rehuco`` root catalog.
        """
        resolved = Path(path)
        if resolved.is_dir():
            self.open_folder(path)
        elif resolved.suffix.lower() == REHUCO_SUFFIX:
            # a root catalog is not a resource: it opens in its own dock, and a failure is reported here
            # because this is the one route a double-click in a file manager arrives by (#377)
            self.__open_rehuco_or_report(resolved)
        elif resolved.suffix.lower() in ARCHIVE_EXTENSIONS:
            self.open_archive(path)
        else:
            self.open_file(path)

    def open_file(self, path: Path | str) -> None:
        """Open ``path`` in its document dock, focusing it if already open ([[nodes#single-instance]]).

        Recorded into ``Open recents`` (#64) once opened, alongside :meth:`open_folder`/:meth:`open_archive`
        -- **unless** the file could not be read at all and opened as a load-failure stub
        (:attr:`~RehuDocument.load_failed`): a missing or unparsable file is not a file you opened, so it
        stays out of recents even though it still yields a (locked) dock ([[data-model#write-integrity]]).

        The Documents dock is shown and raised first (:meth:`__reveal_documents_dock`, #268), so the
        dock this adds is somewhere the user can actually see.

        :param path: filesystem path to a ``.rehu`` file.
        """
        self.__reveal_documents_dock()
        resolved = absolute_path(path)
        self.__opened(resolved, self.__documents_dock.open_document(ResourceKey(resolved)))

    def open_folder(self, path: Path | str) -> None:
        """Open the directory-scoped resource at ``path`` ([[data-model#resource-scoping]]), focusing
        it if already open ([[nodes#single-instance]]).

        Recorded into ``Open recents`` (#64) once opened, alongside :meth:`open_file`/:meth:`open_archive`
        -- unless the resource could not be read and opened as a load-failure stub
        (:attr:`~RehuDocument.load_failed`, [[data-model#write-integrity]]).

        The Documents dock is shown and raised first, the same as :meth:`open_file` (#268).

        :param path: filesystem path to the directory.
        """
        self.__reveal_documents_dock()
        resolved = absolute_path(path)
        self.__opened(resolved, self.__documents_dock.open_folder(ResourceKey(resolved)))

    def open_archive(self, path: Path | str) -> None:
        """Open the file-scoped resource for the archive at ``path`` ([[data-model#resource-scoping]]),
        focusing it if already open ([[nodes#single-instance]]).

        Recorded into ``Open recents`` (#64) once opened, alongside :meth:`open_file`/:meth:`open_folder`
        -- unless the companion could not be read and opened as a load-failure stub
        (:attr:`~RehuDocument.load_failed`, [[data-model#write-integrity]]).

        :param path: filesystem path to the archive file (e.g. ``foo.zip``); its ``.rehu`` companion
            (e.g. ``foo.rehu``) is what actually gets opened or created.

        The Documents dock is shown and raised first, the same as :meth:`open_file` (#268).
        """
        self.__reveal_documents_dock()
        resolved = absolute_path(path)
        self.__opened(resolved, self.__documents_dock.open_archive(ResourceKey(resolved)))

    def __opened(self, path: Path, widget: DocumentWidget) -> None:
        """Note an open the user asked for by a path: the remembered paths hear it was reached, and ``Open recents``
        records the path once the file is read (#564) -- not for a load-failure stub
        (:attr:`~RehuDocument.load_failed`), which is no file you opened.

        :param path: the path the open was asked for, resolved -- a record, a folder or an archive.
        :param widget: the document the open showed.
        """
        model = widget.model
        model.when_read(partial(self.__record_recent, path, model))

    def __record_recent(self, path: Path, model: RehuDocumentModel) -> None:
        """Record ``path`` in ``Open recents`` unless ``model``, the document it opened, could not be read.

        :param path: the path the open was asked for.
        :param model: the document, its file read.
        """
        if not model.document.load_failed:
            self.__recent_files.record(path)

    def __open_key(self, key: object) -> None:
        """Open a resource a browser row asked for, by the key the catalog resolved it to, through :meth:`open_path`,
        the ordinary route.

        :param key: the record's key, as the object-typed relay carried it.
        """
        self.open_path(cast(ResourceKey, key).path)

    def show_in_preview(self, path: Path | str) -> None:
        """Show the ``.rehu`` at ``path`` in the Documents dock's preview (#39), focusing it instead if it is
        already open.

        Unlike :meth:`open_file`, nothing joins ``Open recents``: a preview is transient, and is recorded only
        once promoted (:meth:`__on_preview_promoted`). The Documents dock is shown and raised first, as for
        every open (#268).

        :param path: filesystem path to a ``.rehu`` file.
        """
        self.__reveal_documents_dock()
        self.__documents_dock.show_in_preview(ResourceKey(absolute_path(path)))

    def __on_current_dock_changed(self, dock: object) -> None:
        """Remember the Browsers or the Root Catalog dock as the one the preview follows, once the reader is in it.

        :param dock: the outer dock now current, or ``None``.
        """
        if dock is self.__browsers_dock_widget or dock is self.__rehuco_dock_widget:
            self.__selecting_dock = cast(QtAds.CDockWidget, dock)

    def __on_browser_selection(self, key: object) -> None:
        """Hand the Browsers dock's selection to the preview -- only while it is the catalog view the reader was last
        in (#381): the other view's selection moving meanwhile is not a request.

        :param key: the one selected row's ``(root_id, relative)``, or ``None``.
        """
        if self.__selecting_dock is self.__browsers_dock_widget:
            self.__selection_preview.select(cast(RowKey | None, key))

    def __on_roots_selection(self, key: object) -> None:
        """Hand the Root Catalog dock's selection to the preview, on the same terms as :meth:`__on_browser_selection`.

        :param key: the selected row's record as ``(root_id, relative)``, or ``None``.
        """
        if self.__selecting_dock is self.__rehuco_dock_widget:
            # switched off, the preview stays where it is: a selection still waiting is called off too (#457)
            allowed = shared_root_catalog_settings().auto_preview
            self.__selection_preview.select(cast(RowKey | None, key) if allowed else None)

    def __show_selection_in_preview(self, key: ResourceKey) -> None:
        """Show a selected resource in the preview (#381). Unlike :meth:`show_in_preview` this does not bring the
        Documents dock forward: it can be a tab behind the very dock the reader is selecting in, and fronting it
        would take that dock away mid-selection. Only a Documents dock the reader has closed is opened.

        :param key: the resource's key, as the catalog resolved it.
        """
        if self.__documents_dock_widget.isClosed():
            self.__reveal_documents_dock()
        self.__documents_dock.show_in_preview(ResourceKey(absolute_path(key.path)))

    def __on_preview_promoted(self, key: object) -> None:
        """Record a promoted preview in ``Open recents`` (#39) -- it is a file the reader opened now -- unless
        it could not be read, as :meth:`open_file` decides, or it has no location.

        :param key: the promoted document's key, as the object-typed relay carried it; ``None`` for no location.
        """
        if not isinstance(key, ResourceKey):
            return
        model = self.__document_registry.find(key)
        if model is not None:
            model.when_read(partial(self.__record_recent, key.path, model))

    def __on_open_requested(self, path: object) -> None:
        """Open a record an already-open document asked for -- another resource double-clicked in its
        Files sub-dock (#266).

        Straight through :meth:`open_path`, which is the point of routing it up here at all: the request
        gets the same resolve, the same reveal of the documents area and the same ``Open recents`` entry
        as an open from the menu, and an already-open record is focused rather than opened twice
        (:meth:`~rehuco_agent.documents.documents_dock.DocumentsDock.open_document`).

        :param path: the record's path, as the object-typed relay carried it; anything else is ignored,
            which no in-tree emitter produces.
        """
        if isinstance(path, Path):
            self.open_path(path)

    def __on_resources_moved(self, _relocation: KeyRelocation) -> None:
        """Have the task queue re-read its jobs' sources once a rename lands (#241) -- every job's own tracked
        locations were already rewritten by the coordinator, so a source is all that can still be stale.

        :param _relocation: the rename's executed plan; unused -- the queue re-reads every job's source.
        """
        self.__task_queue.resync_sources()

    def __on_document_key_changed(self, old_key: ResourceKey | None, new_key: ResourceKey | None) -> None:
        """Re-read the window title when the moved document is the focused one (#356), and keep
        ``Open recents`` (#64) pointed at a document's current path when it moves -- a
        :meth:`~RehuDocumentModel.convert` in place, or a completed rename (#241).

        The moved document is the same resource, not a fresh open, so each candidate swap is in place
        (:meth:`RecentFilesSettings.replace`) rather than jumping to the newest end; each is a no-op
        when the path it names was never actually recorded (e.g. a load-failure stub, #295).

        The exact ``.rehu`` swap covers a document opened directly by that path. Two more candidates
        cover the other open routes (:meth:`open_folder`, :meth:`open_archive`), which record a
        different path than the one that moves -- a rename is the one move that changes those too,
        unlike a :meth:`~RehuDocumentModel.convert` (#296): a directory-scoped resource
        (:func:`~rehuco_core.is_directory_scoped`) may have been recorded by its folder, which the
        rename moves in step with ``info.rehu``; a file-scoped one may have been recorded by an
        archive sharing its stem, which the rename retargets in step with the ``.rehu``.

        All candidates are tried, not just the first that matches: the routes each record their own
        path even when they land on an already-open dock, so one resource can hold two recents entries
        at once (its ``.rehu`` and its folder or archive), and a rename has to correct both.

        The archive match compares stems **exactly**, where :mod:`rehuco_core.rehu_rename` compares
        them case-folded (:func:`~rehuco_core.path_key`). The renamer reads sibling names off the disk, which a
        case-insensitive filesystem may report in a casing other than the one the record was opened
        with, so it has to fold case to recognize its own siblings. Here both sides are paths this
        window resolved itself and handed on -- the recorded entry and the model's path -- so they
        agree on casing by construction, and folding it would only risk matching a recorded entry
        that is a different file on a case-sensitive filesystem.

        ``Open recents`` keeps paths, so a document gaining or losing its file is nothing to it.

        :param old_key: the key the document moved from.
        :param new_key: the key it moved to.
        """
        focused = self.__documents_dock.focused_document_widget()
        if focused is not None and focused.model.key == new_key:
            self.__update_window_title(focused)
        if old_key is None or new_key is None:
            return
        old_path, new_path = old_key.path, new_key.path

        self.__recent_files.replace(old_path, new_path)
        if is_directory_scoped(old_path):
            self.__recent_files.replace(old_path.parent, new_path.parent)
        else:
            for recorded in list(self.__recent_files.paths):
                if (
                    recorded != old_path
                    and recorded.parent == old_path.parent
                    and recorded.stem == old_path.stem
                    and recorded.suffix.lower() in ARCHIVE_EXTENSIONS
                ):
                    self.__recent_files.replace(recorded, recorded.with_stem(new_path.stem))

    def raise_and_activate(self) -> None:
        """Bring this window to the foreground, restoring it first if minimized ([[nodes#single-instance]])
        -- to where it was minimized from, snap or maximize included (:meth:`__show_restored`, #489).

        Called whenever a path is opened -- including a forwarded open from a second process via
        the single-instance guard -- so the running app visibly comes forward rather than silently
        gaining a new dock behind other windows. ``show()`` alone is what makes this also the tray
        icon's own "Show"/un-hide action (#205): a window hidden to tray is still not minimized, so
        the plain ``show()`` branch is what a forwarded open lands on, exactly like `TrayIcon` itself
        raising it from its menu.

        Every floating dock window put away for it comes back with
        it, before this window takes the foreground -- so the main window ends up the active one, with
        the docks it owns restored above it rather than stealing the activation on the way up. That
        covers what :meth:`hide_to_tray` took down, what the startup layout restore brought up too
        early, and what QtAds shows from inside the ``show()`` itself: a container it parked while the
        window was unshown, which ``CDockManager::showEvent`` brings up while the window is still
        showing its *children* -- ahead of its own native window, measured on a real plugin (#306).
        Which is why **this, not a plain ``show()``, is the app's way onto the screen**:
        `Application.show_main_window` and `TrayIcon` both come through here.

        Every show here goes through :meth:`__show_at_once`, so that on Windows this window and the
        docks put back after it reach the screen **together, painted** (#308). A floating container
        is a window this one *owns*, so it always stacks above it -- the raise and the foreground
        forcing below never get between the two, measured on the real plugin. Two other things did,
        both the desktop's: a top-level's first paint waits for a ``WM_PAINT`` the queue generates only
        once nothing else is pending, so a restored dock sat empty over this window until startup's
        posted events had drained; and the desktop fades each top-level in from its own ``ShowWindow``,
        so even a painted dock was a translucent ghost over this already-opaque window for the frames
        between the two shows. Painted on the spot and shown without the fade, both are in the first
        frame either reaches.
        """
        # armed around the show only, so a floating window legitimately on screen already (a forwarded
        # open while the app is up) is not touched -- only what this show itself brings up too early
        floating_show_guard = QtAdsFloatingShowGuard()
        self.__show_at_once(self, self.__show_restored if self.isMinimized() else self.show)
        self.__floating_docks_hidden_with_window.extend(floating_show_guard.release())
        for container in self.__floating_docks_hidden_with_window:
            # a restored floating window whose docks were all saved closed comes back held too, the guard holding
            # whatever was shown while the layout was rebuilt; shown, it is an empty window (#624)
            if container.dockContainer().hasOpenDockAreas():
                self.__show_at_once(container, container.show)
        self.__floating_docks_hidden_with_window.clear()
        self.raise_()
        self.activateWindow()

        if sys.platform == "win32":
            from borco_pyside.platforms.windows import window_activation  # pylint: disable=import-outside-toplevel

            window_activation.force_foreground(self)

    def __show_restored(self) -> None:
        """Show this window out of a minimize, where it was minimized from (#489): a maximize, or a
        snap/tile to part of the screen, as readily as a normal rectangle.

        Not ``showNormal()``, which asks for the *normal* state outright and so un-maximizes on every
        platform. A maximize is a Qt window state, so clearing the minimized bit alone keeps it
        everywhere; a snap is not one anywhere -- the window manager owns it -- and on macOS and Linux
        the manager puts a tiled window back where it was on its own. On Windows, Qt's own un-minimize
        is ``SW_SHOWNORMAL``, which drops a snap, so there the native restore does it instead. The
        ``show()`` is for a window hidden to the tray while minimized, which has to come back under Qt's
        own visibility bookkeeping; on a window merely minimized it is a no-op (Qt returns early from a
        show on a widget that is not hidden).
        """
        if sys.platform == "win32":
            from borco_pyside.platforms.windows import window_activation  # pylint: disable=import-outside-toplevel

            self.show()
            window_activation.restore_if_minimized(self)
            return
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()

    @staticmethod
    def __show_at_once(window: QWidget, show: Callable[[], None]) -> None:
        """Run ``show`` on ``window`` so that it is on screen, painted, when this returns (#308).

        On Windows that takes two things a plain ``show()`` leaves to the desktop: the window's first
        paint, which otherwise waits for a ``WM_PAINT`` the queue generates only once nothing else is
        pending, and the desktop's open animation, which otherwise fades each top-level in on its own
        clock. Elsewhere it is the plain ``show``.

        :param window: the top-level widget ``show`` puts on screen.
        :param show: the show to run -- ``show`` or :meth:`__show_restored`, whichever the caller means.
        """
        if sys.platform != "win32":
            show()
            return
        # pylint: disable-next=import-outside-toplevel
        from borco_pyside.platforms.windows import window_painting, window_transitions

        with window_transitions.open_transition_disabled(window):
            show()
            window_painting.paint_now(window)

    def hide_to_tray(self) -> None:
        """Hide this window to the tray, taking every floating dock window with it (#205).

        **A floating dock is its own top-level window**, parented to its `CDockManager` rather than
        to this one, so it does not follow a plain ``hide()`` -- a floated-out Settings dock would sit
        on screen with nothing behind it, offering Apply on a window the user has just put away
        (confirmed empirically offscreen). Every floating container is found from this window, which
        covers the documents dock's own nested manager as well as the outer one, so a torn-out
        document window follows too.

        Each is hidden rather than closed (``toggleView(False)``), which is what keeps the round trip
        honest in both directions: the dock stays *open* as far as `CDockWidget.isClosed` is
        concerned, so :meth:`raise_and_activate` puts back exactly what was on screen, and a Quit
        from the tray while hidden still persists the dock as open for the next launch (the outer
        manager's saved layout reads that same flag) rather than recording the tray's own
        bookkeeping as the user's choice.
        """
        self.__defer_visible_floating_docks()
        self.hide()

    def __defer_visible_floating_docks(self) -> None:
        """Put every currently-visible floating dock window away, for :meth:`raise_and_activate` to
        bring back once this window itself is up.

        Two callers: :meth:`hide_to_tray` on the way down, and ``__init__`` on the way up, where it
        runs after `QtAdsFloatingShowGuard` has already handed back everything shown during
        construction -- so there it should find nothing, and is the belt over those braces: whatever
        is on screen as construction ends waits for the window the same way (#306). Not called
        from :meth:`raise_and_activate`, which defers only what its own guard caught: a floating window
        legitimately on screen when a forwarded open raises this one must not blink.

        Found from this window rather than from one manager, so the documents dock's own nested
        manager is covered too, and hidden rather than closed -- see :meth:`hide_to_tray` for why that
        distinction is what keeps the round trip honest.
        """
        for container in self.findChildren(QtAds.CFloatingDockContainer):
            if container.isVisible():
                self.__floating_docks_hidden_with_window.append(container)
                container.hide()

    def request_quit(self) -> None:
        """Ask this window to close as an explicit quit (#205) -- the one thing that overrides tray
        mode's close-to-tray routing, from either ``File`` > ``Quit`` or the tray menu's own
        ``Quit``.

        Sets the flag :meth:`closeEvent` reads (and clears) before calling :meth:`close`, so the
        guarded close path -- the same one a plain window close runs -- decides whether the app can
        actually quit; a canceled dirty-document prompt or task-queue warning leaves the window
        (and, while tray mode is on, the tray icon) exactly as they were.
        """
        self.__quit_requested = True
        self.close()

    def __on_tray_enabled_changed(self, enabled: bool) -> None:
        """Create or tear down the tray icon as `TraySettings.enabled` changes (#205) -- live, not
        just on the next launch, the same immediacy `MarkdownRenderingSettings` gives an open
        description viewer.

        **Refuses to engage without a real tray to show in.** A tray-only app with no visible window
        and no icon would be unquittable, so this leaves :attr:`__tray_icon` ``None`` -- and
        :meth:`closeEvent` closing exactly as if the setting were off -- whenever
        ``QSystemTrayIcon.isSystemTrayAvailable()`` is false (bare Linux sessions, chiefly).

        :param enabled: the newly-set value of `TraySettings.enabled`.
        """
        if enabled and QSystemTrayIcon.isSystemTrayAvailable():
            if self.__tray_icon is None:
                self.__tray_icon = TrayIcon(self, QIcon(TRAY_ICON_RESOURCE), self)
                self.__tray_icon.show()
        elif self.__tray_icon is not None:
            self.__tray_icon.hide()
            self.__tray_icon.deleteLater()
            self.__tray_icon = None
