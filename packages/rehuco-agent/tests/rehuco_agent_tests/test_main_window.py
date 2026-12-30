"""Tests for MainWindow: the top-level dock-in-dock shell hosting DocumentsDock."""

# the shell has a broad surface (docks, session restore, geometry, docks menu, close handling);
# its test suite is correspondingly long -- one cohesive module reads better than an arbitrary
# split, so the module-length cap is lifted here rather than fragmenting it.
# pylint: disable=too-many-lines

import base64
import gc
import json
import logging
from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from threading import Event, Thread
from typing import Any, Final
from unittest.mock import MagicMock
from uuid import uuid4

import PySide6QtAds as QtAds
from borco_core import Device, Presence, StorageKind, device_of
from borco_pyside.logging import LogWidget
from borco_pyside.logging.log_model import MESSAGE_COLUMN
from borco_pyside.qtads import QtAdsLayout, tab_close_button, tab_label
from borco_pyside.qtads.qtads_pin_side_handler import DEFAULT_PIN_SIDE, PIN_SIDE_KEY
from borco_pyside.shortcuts import BindingRole
from borco_pyside.widgets import MessageBanner
from PySide6.QtCore import QByteArray, QEvent, QModelIndex, QObject, Qt
from PySide6.QtGui import QAction, QCloseEvent, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFrame,
    QMessageBox,
    QScrollArea,
    QSystemTrayIcon,
    QToolBar,
    QVBoxLayout,
    QWidget,
)
from pytest import LogCaptureFixture, MonkeyPatch, fixture, mark, param
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent import main_window
from rehuco_agent.app_logging import shared_log_bridge
from rehuco_agent.commands import QUIT, SAVE_DOCUMENT, shared_command_registry
from rehuco_agent.documents.document_sub_docks import LOG_DOCK_MIN_HEIGHT
from rehuco_agent.documents.documents_dock import DocumentsDock
from rehuco_agent.documents.pending_saves import PendingSaves
from rehuco_agent.documents.storage_wait import StorageWait
from rehuco_agent.glyphs import TAB_CLOSE_GLYPH
from rehuco_agent.main_window import (
    BOOKMARKS_DOCK_OBJECT_NAME,
    BROWSERS_DOCK_OBJECT_NAME,
    DOCK_PIN_SIDES_GROUP,
    DOCUMENTS_DOCK_OBJECT_NAME,
    LOG_DOCK_OBJECT_NAME,
    LOG_DOCK_TITLE,
    NO_CATALOG_TO_FILTER_MESSAGE,
    REHUCO_DOCK_OBJECT_NAME,
    SETTINGS_DIALOG_OBJECT_NAME,
    TASK_QUEUE_DOCK_OBJECT_NAME,
    MainWindow,
)
from rehuco_agent.recycle_bin_deleter import RecycleBinDeleter
from rehuco_agent.rehuco import BrowsersDock, RootCatalog, RootsPanel, selection_preview
from rehuco_agent.rehuco.license_lookup import LicenseLookup
from rehuco_agent.settings.checksum_settings import shared_checksum_settings
from rehuco_agent.settings.document_session_settings import (
    SESSION_VERSION,
    DocumentSessionSettings,
    SessionKey,
)
from rehuco_agent.settings.identity_settings import shared_identity_settings
from rehuco_agent.settings.image_viewer_settings import PREVIEWS_VISIBLE_KEY, shared_image_viewer_settings
from rehuco_agent.settings.logs_settings import shared_logs_settings
from rehuco_agent.settings.main_window_settings import WINDOW_VERSION, MainWindowSettings, main_window_state_path
from rehuco_agent.settings.maximized_view import PLAYER_KIND, MaximizedView
from rehuco_agent.settings.persistent_settings import folders
from rehuco_agent.settings.recent_files_settings import RecentFilesSettings
from rehuco_agent.settings.reference_images_settings import REDACTION_ENABLED_KEY, shared_reference_images_settings
from rehuco_agent.settings.rehuco_settings import RehucoSettings
from rehuco_agent.settings.root_catalog_settings import shared_root_catalog_settings
from rehuco_agent.settings.session_restore_settings import SessionRestoreSettings
from rehuco_agent.settings.tasks_settings import TasksSettings
from rehuco_agent.settings.tool_discovery import ToolDiscovery
from rehuco_agent.settings.tools_settings import ToolsSettings
from rehuco_agent.settings.tray_settings import shared_tray_settings
from rehuco_agent.settings.ui.category_filter_proxy_model import PAGE_ROLE, TITLE_ROLE
from rehuco_agent.settings.ui.checksums_page import ChecksumsPage
from rehuco_agent.settings.ui.descriptions_page import DescriptionsPage
from rehuco_agent.settings.ui.files_page import FilesPage
from rehuco_agent.settings.ui.identity_page import IdentityPage
from rehuco_agent.settings.ui.images_display_page import ImagesDisplayPage
from rehuco_agent.settings.ui.images_files_page import ImagesFilesPage
from rehuco_agent.settings.ui.local_node_page import LocalNodePage
from rehuco_agent.settings.ui.location_templates_page import LocationTemplatesPage
from rehuco_agent.settings.ui.logs_page import LogsPage
from rehuco_agent.settings.ui.redaction_page import RedactionPage
from rehuco_agent.settings.ui.screenshot_patterns_page import ScreenshotPatternsPage
from rehuco_agent.settings.ui.settings_dialog import SettingsDialog
from rehuco_agent.settings.ui.settings_frame_filter import SettingsFrameFilter
from rehuco_agent.settings.ui.system_integration_page import SystemIntegrationPage
from rehuco_agent.settings.ui.tasks_page import TasksPage
from rehuco_agent.settings.ui.tools_page import ToolsPage
from rehuco_agent.settings.ui.videos_extensions_page import VideosExtensionsPage
from rehuco_agent.settings.ui.videos_player_page import VideosPlayerPage
from rehuco_agent.settings.ui.videos_probe_page import VideosProbePage
from rehuco_agent.tasks import TaskQueueStatusIndicator, TaskQueueWidget
from rehuco_agent.tray_icon import TrayIcon
from rehuco_core import (
    DEFAULT_DELETER_PROVIDER,
    DEFAULT_PLUGIN_REGISTRY,
    FINISHED_JOB_STATES,
    INFO_REHU_FILENAME,
    SAVE_RECORD_KIND,
    AppFolders,
    CatalogField,
    JobControl,
    JobState,
    JobStatus,
    LockReasonKind,
    MappedRoot,
    PassedOverFolders,
    PluginRegistry,
    PluginSpec,
    RehucoFile,
    RehuDocument,
    Relocation,
    SweepChecksumsJob,
    TaskJobBase,
    TaskQueue,
)
from rehuco_core.access import Catalog, Changed, Records, ResourceKey

from rehuco_agent_tests.conftest import MemoryStateFiles

pytestmark = mark.usefixtures("stub_settings_pages", "stub_sub_docks")
"""Every window here is built over stub settings pages, and every document it opens over stub sub-docks (#545), but
where a test asks for the real ones (``real_settings_pages``, ``real_sub_docks``)."""

SWEEP_ROOT: Final = Path("/fake/library")
"""The folder a sweep test points the chooser at -- never read, since no sweep here does real work."""

SWEEP_TIMEOUT: Final = 5.0
"""How long a held sweep waits to be released, in seconds -- generous, since it only ever expires when
something is genuinely wrong."""

GATE_TIMEOUT: Final = 120.0
"""How long a gated job blocks before giving up on ever being released, in seconds -- a deadlock guard,
never a wait anything is meant to reach.

**Deliberately far longer than any assertion window**, unlike :data:`SWEEP_TIMEOUT`, which a job may
legitimately sit inside. A gated job exists to hold the queue in a *running* state while the test looks
at it, so the moment its own gate can expire first, the thing under test has already changed underneath
the assertion. That is not hypothetical: the first event-loop spin in a test can take seconds (draining
the deferred deletions every widget-heavy test above it left behind), so a five-second gate expired
before the very first sample -- the job read ``done``, the status indicator was correctly hidden, and
the failure looked like a lost signal rather than a job nobody was holding any more."""

WAIT_TIMEOUT_MS: Final = 10_000
"""How long a ``waitUntil`` gives the GUI thread to show an effect, in milliseconds.

Generous for the same reason :data:`GATE_TIMEOUT` is: the wait itself may be the spin that drains a
long-accumulated deferred-deletion backlog, so the budget has to cover that before it can honestly
call an effect missing."""

UNSAVED_CHANGES_DIALOG: Final = "rehuco_agent.documents.confirm_and_save_dirty.UnsavedChangesDialog"
"""Where the close guard's batch dialog is looked up -- the shared seam ``closeEvent`` reaches it
through (#176), not this module, so that is where these tests patch it."""


@fixture(autouse=True)
def mock_persistent_settings(mocker: MockerFixture) -> Any:
    """Stand in for ``persistent_settings()`` so session load/save never touch real QSettings storage.

    ``value`` must return whatever default it was called with -- a bare ``MagicMock`` would
    otherwise return a truthy, garbage ``MagicMock`` for calls like ``value(KEY, QByteArray(),
    type=QByteArray)``, since ``bytes(MagicMock())`` doesn't raise -- which would make every
    ``MainWindow()`` in these tests spuriously call ``restoreGeometry`` with junk bytes.
    ``beginReadArray`` must return an int (``RecentFilesSettings.load`` feeds it to ``range()``).

    Patched at **two** import sites: this module's own, and ``rehuco_agent.settings.persistent_settings``'s
    -- the one ``config_folder()`` resolves through, which is where ``task_queue_path()`` and
    ``checksum_trust_path()`` both land (#361). Without it, a window's task queue (#202) and the checksum
    trust cache it attaches at startup (#358) would compute their paths from the real per-user settings
    file.
    """
    settings = mocker.MagicMock()
    settings.value.side_effect = lambda key, default=None, type=None: default  # noqa: A002
    settings.beginReadArray.return_value = 0
    # the data folder under this very test *file*, so its parent is a file on every OS and each store's
    # mkdir/write fails and is logged -- ``/dev/null/…`` is a creatable ``C:\dev\null\…`` on Windows (#361). The cache
    # stays the session's own: a catalog must still open.
    session = folders()
    broken = AppFolders(settings=session.settings, data=Path(__file__) / "app", cache=session.cache)
    mocker.patch("rehuco_agent.settings.persistent_settings.app_folders", return_value=broken)
    mocker.patch("rehuco_agent.settings.persistent_settings.persistent_settings", return_value=settings)
    mocker.patch("rehuco_agent.documents.document_sessions.persistent_settings", return_value=settings)
    return mocker.patch("rehuco_agent.main_window.persistent_settings", return_value=settings)


def discard_unsaved_changes_on_close(mocker: MockerFixture) -> Any:
    """Stand in an unsaved-changes dialog that answers Accepted-with-nothing-selected (discard).

    Call this in a test that dispatches ``closeEvent`` over a mocked ``dirty`` model but isn't itself
    exercising the close guard. ``closeEvent`` pops a **real modal** ``UnsavedChangesDialog`` for any
    dirty open model (:meth:`MainWindow.closeEvent`), and its ``exec()`` would block forever with no one
    to click it; this lets such a test close over the dirty model freely. Tests that *do* exercise the
    guard (accept-and-select, reject, assert-not-constructed) must **not** call this -- they patch
    ``UnsavedChangesDialog`` themselves so the real wiring stays under test.
    """
    dialog = mocker.MagicMock()
    dialog.exec.return_value = QDialog.DialogCode.Accepted
    dialog.selected_models.return_value = []
    return mocker.patch(UNSAVED_CHANGES_DIALOG, return_value=dialog)


@fixture
def dock_entries() -> Callable[[MainWindow], list[Any]]:
    """Factory returning ``window``'s current per-document ``File`` menu entries (#57, #402) -- the
    whole dynamic tail ``__add_open_documents`` rebuilds, excluding the static open and close verbs and
    their trailing separator above it -- so docks-menu tests can assert on the per-document list
    alone. ``Close All``/``Close Missing Files`` used to lead this same tail (#96); they are static
    entries (#247), so the tail is nothing but the per-document list (or its placeholder) now.
    """

    def factory(window: MainWindow) -> list[Any]:
        return list(window._MainWindow__dynamic_documents_menu_actions)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    return factory


def layout_entries(layout: dict[str, Any]) -> list[dict[str, Any]]:
    """Every dock entry of a saved layout tree (#102): the main container's, the floating windows', the
    sidebars' and the unplaced ones.

    :param layout: a tree `QtAdsLayout` saved.
    :returns: the entries, in no promised order.
    """

    def walk(node: dict[str, Any]) -> list[dict[str, Any]]:
        if "area" in node:
            return list(node["area"])
        return [entry for child in node["children"] for entry in walk(child)]

    entries = walk(layout["main"]) if "main" in layout else []
    for window in layout.get("floating", []):
        entries.extend(walk(window["root"]))
    for side in layout.get("pinned", []):
        entries.extend(side["docks"])
    entries.extend(layout.get("unplaced", []))
    return entries


def layout_entry(layout: dict[str, Any], name: str) -> dict[str, Any]:
    """One dock's entry in a saved layout tree (#102).

    :param layout: a tree `QtAdsLayout` saved.
    :param name: the dock's object name.
    :returns: its entry.
    """
    return next(entry for entry in layout_entries(layout) if entry["name"] == name)


def without_dock(node: dict[str, Any], name: str) -> dict[str, Any] | None:
    """A copy of a saved layout node with one dock's entry taken out, and any area or splitter left empty
    dropped with it -- a layout written before that dock existed (#102).

    :param node: a node of a saved tree.
    :param name: the dock's object name.
    :returns: the pruned node, or ``None`` if nothing is left of it.
    """
    if "area" in node:
        docks = [entry for entry in node["area"] if entry["name"] != name]
        return {**node, "area": docks} if docks else None
    children: list[dict[str, Any]] = []
    sizes: list[int] = []
    for child, size in zip(node["children"], node["sizes"], strict=True):
        pruned = without_dock(child, name)
        if pruned is not None:
            children.append(pruned)
            sizes.append(size)
    return {**node, "children": children, "sizes": sizes} if children else None


def strip_dock_states(node: Any) -> Any:
    """A copy of a saved layout tree with every dock entry's ``state`` taken out, leaving the structure alone.

    :param node: a saved tree, or any part of one.
    :returns: the copy.
    """
    if isinstance(node, dict):
        return {key: strip_dock_states(value) for key, value in node.items() if key != "state"}
    if isinstance(node, list):
        return [strip_dock_states(item) for item in node]
    return node


def test_installs_a_dock_manager_under_the_banner_of_the_central_widget(qtbot: QtBot) -> None:
    """The `.ui`'s central widget stays the window's, its banner on top and the `CDockManager` under it, so what
    concerns the whole window shows above every dock (#498).

    **Test steps:**

    * construct a real ``MainWindow`` (real `QtAds` objects, no mocking)
    * find the `.ui`'s ``central_widget`` and its ``banner`` by object name
    * verify the central widget is the window's, and its layout holds the banner first and the dock manager -- its own
      child, stretched -- second
    """
    window = MainWindow()
    qtbot.addWidget(window)

    central = window.findChild(QWidget, "central_widget")
    banner = window.findChild(MessageBanner, "banner")

    assert central is not None
    assert window.centralWidget() is central
    layout = central.layout()
    assert isinstance(layout, QVBoxLayout)
    widgets = [None if item is None else item.widget() for item in map(layout.itemAt, range(layout.count()))]
    assert len(widgets) == 2
    assert widgets[0] is banner
    assert isinstance(widgets[1], QtAds.CDockManager)
    assert widgets[1].parent() is central
    assert layout.stretch(1) == 1


def test_installs_a_settings_dock_on_the_outer_manager(qtbot: QtBot) -> None:
    """The settings dock (#47) is registered on the *outer* manager -- not nested inside
    `DocumentsDock`'s own manager -- so it never gets tangled up with per-document docks.

    **Test steps:**

    * construct a real ``MainWindow``
    * find the outer dock manager's registered dock named :data:`SETTINGS_DIALOG_OBJECT_NAME`
    * verify it exists and is placed somewhere (has its own dock area)
    """
    window = MainWindow()
    qtbot.addWidget(window)

    dock_manager = window._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    settings_dock = dock_manager.findDockWidget(SETTINGS_DIALOG_OBJECT_NAME)

    assert settings_dock is not None
    assert settings_dock.dockAreaWidget() is not None


def test_settings_dock_starts_closed_beside_the_documents_dock(qtbot: QtBot) -> None:
    """With nothing saved yet, the Settings dock is a closed tab in the Documents area -- not a
    floating window of its own, and not a pane of the bottom strip (#307).

    Both halves matter. Closed, because settings are somewhere you go and a first run should open on
    the documents area; in *that* area, because :meth:`MainWindow.__seed_bottom_dock_heights` measures
    a fresh layout's split by toggling the bottom docks, and a tab adds no pane for it to count.

    **Test steps:**

    * construct a real ``MainWindow``
    * verify the Settings dock is closed, and shares the Documents dock's own dock area
    """
    window = MainWindow()
    qtbot.addWidget(window)

    dock_manager = window._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    settings_dock = dock_manager.findDockWidget(SETTINGS_DIALOG_OBJECT_NAME)

    assert settings_dock is not None
    assert settings_dock.isClosed()
    assert settings_dock.dockAreaWidget() is documents_dock_widget(window).dockAreaWidget()


def test_the_outer_manager_alone_carries_the_dock_stylesheet(qtbot: QtBot) -> None:
    """The window's outer manager styles the whole dock nest; the documents dock's carries nothing (#234).

    Pins the shape, not a wall-clock number: QtAds sets its ~10 KB default sheet on every
    ``CDockManager``, and this window nests one inside another (inside one more per open document).
    Since QSS cascades, every copy below the outermost is re-evaluated for nothing -- which is roughly
    half of what activating a document tab used to cost.

    **Test steps:**

    * construct a real ``MainWindow`` and reach both its own manager and the documents dock's
    * verify the outer one carries QtAds' default sheet *and* the tracked-focus rules, and the nested
      one carries nothing at all
    """
    window = MainWindow()
    qtbot.addWidget(window)
    outer = window._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    documents_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    nested = documents_dock._DocumentsDock__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    assert "ads--CDockWidgetTab" in outer.styleSheet()
    assert '[tracked_focus="true"]' in outer.styleSheet()
    assert nested.styleSheet() == ""


def test_a_documents_dock_status_message_shows_on_the_status_bar(qtbot: QtBot) -> None:
    """A field's status message, relayed up by ``DocumentsDock``, lands on this window's real status
    bar; an empty message clears it. This is the genuine top-level window -- the one place safely wired
    to a status bar -- so routing lands here rather than at any embedded ``QMainWindow`` in between (the
    ``.window()`` trap).

    **Test steps:**

    * construct a real ``MainWindow`` and reach its documents dock
    * emit the dock's ``status_message`` with an href and verify the status bar shows it
    * emit an empty message and verify the status bar clears
    """
    window = MainWindow()
    qtbot.addWidget(window)
    documents_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    documents_dock.status_message.emit("https://example.com/alice")
    assert window.statusBar().currentMessage() == "https://example.com/alice"

    documents_dock.status_message.emit("")
    assert window.statusBar().currentMessage() == ""


def test_a_documents_dock_filter_link_reaches_the_root_catalog_and_brings_it_forward(
    mocker: MockerFixture, qtbot: QtBot
) -> None:
    """A clicked ``filter://`` link relayed up by ``DocumentsDock`` is handed to the Root Catalog, which is brought
    forward when it took the filter; with no catalog to take it, the status bar says so ([[plugins#filter-urls]]).

    **Test steps:**

    * construct a real ``MainWindow`` with the Root Catalog's ``apply_filter_url`` standing in, taking the filter
    * emit the documents dock's ``filter_requested``
    * verify the link reached the catalog and its dock was brought forward
    * make the catalog refuse it and emit again
    * verify the status bar says there is no catalog to filter
    """
    window = MainWindow()
    qtbot.addWidget(window)
    documents_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    browsers_dock = window._MainWindow__browsers_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    apply = mocker.patch.object(browsers_dock, "apply_filter_url", return_value=True)
    reveal = mocker.patch.object(window, "_MainWindow__reveal_browsers_dock")

    documents_dock.filter_requested.emit("filter://authors?name=Alice")

    apply.assert_called_once_with("filter://authors?name=Alice")
    reveal.assert_called_once()

    apply.return_value = False
    documents_dock.filter_requested.emit("filter://authors?name=Alice")

    assert window.statusBar().currentMessage() == NO_CATALOG_TO_FILTER_MESSAGE
    reveal.assert_called_once()


def test_settings_dock_toggle_action_is_added_to_the_action_bar(qtbot: QtBot) -> None:
    """The settings dock's ``toggleViewAction`` is added to the new vertical action-bar toolbar.

    **Test steps:**

    * construct a real ``MainWindow``
    * find the settings dock and its own toggle action
    * verify that action is among the action bar's actions
    """
    window = MainWindow()
    qtbot.addWidget(window)

    dock_manager = window._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    settings_dock = dock_manager.findDockWidget(SETTINGS_DIALOG_OBJECT_NAME)
    assert settings_dock is not None

    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert settings_dock.toggleViewAction() in ui.action_bar.actions()


def registered_pages(window: MainWindow, page_class: type[QWidget]) -> list[QWidget]:
    """The pages of one class a window registered.

    :param window: the main window.
    :param page_class: the page's class.
    :returns: the page widgets, read back out of the scroll areas the dialog shows them through (#229).
    """
    settings_dialog = window._MainWindow__settings_dialog  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dialog_ui = settings_dialog._SettingsDialog__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    stacked = [dialog_ui.page_stack.widget(index) for index in range(dialog_ui.page_stack.count())]
    pages = [area.widget() for area in stacked if isinstance(area, QScrollArea)]
    return [page for page in pages if isinstance(page, page_class)]


def system_integration_page(window: MainWindow) -> QWidget:
    """The one System Integration page a window registered.

    :param window: the main window.
    """
    found = registered_pages(window, SystemIntegrationPage)
    assert len(found) == 1, "this platform registers exactly one System Integration page"
    return found[0]


def platform_frame_names(page: QWidget) -> list[str]:
    """The object names of the page's direct frames, in the order the settings filter lists them.

    :param page: the System Integration page.
    :returns: one name per block.
    """
    return [frame.objectName() for frame in SettingsFrameFilter(page, "System Integration").blocks()]


@mark.windows
@mark.usefixtures("real_settings_pages")
def test_registers_the_windows_frames_on_windows(qtbot: QtBot) -> None:
    """On Windows, the System Integration page (#47) leads with the registration and crash-dump frames (#363, #508).

    **Test steps:**

    * construct a real ``MainWindow``
    * verify the System Integration page's blocks are the two Windows frames
    """
    window = MainWindow()
    qtbot.addWidget(window)

    assert platform_frame_names(system_integration_page(window)) == [
        "RegistrationFrameWindows",
        "CrashDumpsFrameWindows",
    ]


@mark.usefixtures("real_settings_pages")
def test_registers_the_linux_frame_on_linux(qtbot: QtBot, mocker: MockerFixture) -> None:
    """On Linux, the System Integration page leads with the desktop-entry frame (#209, #508).

    Faked rather than skipped off Linux: the frame and the `registration_linux` module behind it are
    plain ``pathlib`` code, so they construct anywhere -- unlike the Windows frames, which need ``winreg``.

    **Test steps:**

    * force ``sys.platform`` to Linux, then construct a real ``MainWindow``
    * verify the System Integration page's one block is the Linux frame
    """
    mocker.patch("rehuco_agent.main_window.sys.platform", "linux")
    window = MainWindow()
    qtbot.addWidget(window)

    assert platform_frame_names(system_integration_page(window)) == ["RegistrationFrameLinux"]


@mark.usefixtures("real_settings_pages")
def test_registers_no_platform_frames_on_other_platforms(qtbot: QtBot, mocker: MockerFixture) -> None:
    """Everywhere else there is no System Integration page: neither platform's frames stand in for the other, since
    each is about a desktop the platform does not have (#508).

    Faked rather than skipped, like its Linux sibling above, so the assertion runs the same on every CI
    leg -- and it is the only test that builds the window on a platform that is neither, which is what
    exercises both guards' *other* branch.

    **Test steps:**

    * force ``sys.platform`` to macOS, then construct a real ``MainWindow``
    * verify no System Integration page is registered, and the Local Node page is
    """
    mocker.patch("rehuco_agent.main_window.sys.platform", "darwin")
    window = MainWindow()
    qtbot.addWidget(window)

    assert not registered_pages(window, SystemIntegrationPage)
    assert len(registered_pages(window, LocalNodePage)) == 1


def test_a_window_built_on_a_faked_platform_builds_no_real_platform_frame(qtbot: QtBot, mocker: MockerFixture) -> None:
    """The stub pages stand in for every platform's frames, not only this platform's. A real frame built under a faked
    ``sys.platform`` and handed to a stub page is never parented: a bare widget held only by its own signal
    connections is left to the cyclic collector, which frees it on whichever thread allocates next, and ``~QObject``
    on the tool-discovery thread deadlocks against the GUI thread (#529, #571).

    **Test steps:**

    * force ``sys.platform`` to ``"linux"`` and construct a window over the stub pages, the collector held off so
      a frame it would have to free is still there to be seen
    * verify no top-level widget is the real Linux registration frame
    """
    mocker.patch("rehuco_agent.main_window.sys.platform", "linux")
    gc.disable()
    try:
        window = MainWindow()
        qtbot.addWidget(window)
        bare = [widget.objectName() for widget in QApplication.topLevelWidgets() if isinstance(widget, QFrame)]
    finally:
        gc.enable()

    assert "RegistrationFrameLinux" not in bare


@mark.usefixtures("real_settings_pages")
def test_registers_the_identity_page(qtbot: QtBot) -> None:
    """The Identity settings page (#99) is registered into the settings dialog, on every platform.

    **Test steps:**

    * construct a real ``MainWindow``
    * verify the settings dialog's page stack holds an ``IdentityPage``
    """
    window = MainWindow()
    qtbot.addWidget(window)

    settings_dialog = window._MainWindow__settings_dialog  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dialog_ui = settings_dialog._SettingsDialog__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    # each page is shown through a scroll area of its own (#229), so read it back out of one
    stacked = [dialog_ui.page_stack.widget(index) for index in range(dialog_ui.page_stack.count())]
    pages = [area.widget() for area in stacked if isinstance(area, QScrollArea)]
    assert any(isinstance(page, IdentityPage) for page in pages)


def test_the_window_installs_the_configured_deleter_for_discard_jobs(qtbot: QtBot) -> None:
    """A discard job resolves its deleter when it runs, so the window points the process-wide provider
    at the Recycle Bin setting before the saved queue is restored -- a restored discard then honors
    the setting exactly as a freshly enqueued one does, rather than coming back as a plain unlink (#298).

    **Test steps:**

    * construct a real ``MainWindow`` with the Recycle Bin setting at its default (on)
    * verify the process-wide provider now resolves a `RecycleBinDeleter`, not core's plain unlink
    """
    window = MainWindow()
    qtbot.addWidget(window)

    assert isinstance(DEFAULT_DELETER_PROVIDER.resolve(), RecycleBinDeleter)


@mark.usefixtures("real_settings_pages")
def test_registers_the_files_page(qtbot: QtBot) -> None:
    """The Files page (#226, #291, #298) is registered into the settings dialog.

    **Test steps:**

    * construct a real ``MainWindow``
    * verify the settings dialog's page stack holds a ``FilesPage``
    """
    window = MainWindow()
    qtbot.addWidget(window)

    settings_dialog = window._MainWindow__settings_dialog  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dialog_ui = settings_dialog._SettingsDialog__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    # each page is shown through a scroll area of its own (#229), so read it back out of one
    stacked = [dialog_ui.page_stack.widget(index) for index in range(dialog_ui.page_stack.count())]
    pages = [area.widget() for area in stacked if isinstance(area, QScrollArea)]
    assert any(isinstance(page, FilesPage) for page in pages)


@mark.usefixtures("real_settings_pages")
def test_registers_the_videos_pages(qtbot: QtBot) -> None:
    """The Videos pages (#225, #692) are registered into the settings dialog.

    **Test steps:**

    * construct a real ``MainWindow``
    * verify the settings dialog's page stack holds a ``VideosProbePage``, a ``VideosExtensionsPage`` and a
      ``VideosPlayerPage``
    """
    window = MainWindow()
    qtbot.addWidget(window)

    settings_dialog = window._MainWindow__settings_dialog  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dialog_ui = settings_dialog._SettingsDialog__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    # each page is shown through a scroll area of its own (#229), so read it back out of one
    stacked = [dialog_ui.page_stack.widget(index) for index in range(dialog_ui.page_stack.count())]
    pages = [area.widget() for area in stacked if isinstance(area, QScrollArea)]
    for page_class in (VideosProbePage, VideosExtensionsPage, VideosPlayerPage):
        assert any(isinstance(page, page_class) for page in pages), page_class.__name__


@mark.usefixtures("real_settings_pages")
def test_the_videos_pages_links_show_the_tools_page(qtbot: QtBot) -> None:
    """The link under the duration probe and the one under the player choice both open Tools (#521, #692).

    **Test steps:**

    * construct a real ``MainWindow``
    * make each of the two Videos pages that has a link ask for the Tools page
    * verify the dialog shows the Tools page each time
    """
    window = MainWindow()
    qtbot.addWidget(window)
    settings_dialog = window._MainWindow__settings_dialog  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dialog_ui = settings_dialog._SettingsDialog__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    stacked = [dialog_ui.page_stack.widget(index) for index in range(dialog_ui.page_stack.count())]
    pages = [area.widget() for area in stacked if isinstance(area, QScrollArea)]
    tools_page = next(page for page in pages if isinstance(page, ToolsPage))

    for page_class in (VideosProbePage, VideosPlayerPage):
        settings_dialog.show_page("Videos")
        next(page for page in pages if isinstance(page, page_class)).tools_requested.emit()

        assert dialog_ui.page_stack.currentWidget().widget() is tools_page


def test_the_category_tree_is_one_flat_alphabetical_list(qtbot: QtBot) -> None:
    """Every page is a top-level row, except the ones grouped under "Images" (#277, #294, #298), "Locations" (#322),
    "Roots" (#637) and "Videos" (#692), and the rows are in alphabetical order.

    The pages that used to nest under "Plugins" are among the top-level ones, so a reader looking for
    "Videos" no longer has to know it is a plugin's setting to find it. Order is registration order
    (nothing sorts the tree), which is what the sorted assertion actually guards. This platform's own
    page is left out of the expected set -- that it lands in the right place is covered by that same
    assertion, on whichever platform is running.

    **Test steps:**

    * construct a real ``MainWindow``
    * verify only "Images", "Locations", "Roots" and "Videos" have children, the cross-platform pages are all
      top-level rows, and the whole top-level list is sorted case-insensitively
    * verify "Images" nests exactly Display, Content Extensions, Redaction and Sidecar Names, in that order
    * verify "Locations" nests one page per installed plugin main key and Root Layout Templates, alphabetically by title
    * verify "Roots" nests Catalog Caches, New Root Presets and Root Catalog
    * verify "Videos" nests Duration Probe, Extensions and Player, in that order
    """
    window = MainWindow()
    qtbot.addWidget(window)

    settings_dialog = window._MainWindow__settings_dialog  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    model = settings_dialog._SettingsDialog__model  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    items = [model.item(row) for row in range(model.rowCount())]
    titles = [item.text() for item in items]
    grouped_row_counts = {"Images": 4, "Locations": len(DEFAULT_PLUGIN_REGISTRY.main_keys) + 1, "Roots": 3, "Videos": 3}
    assert [item.rowCount() for item in items] == [grouped_row_counts.get(title, 0) for title in titles]
    assert set(titles) >= {
        "Checksums",
        "Descriptions",
        "Files",
        "Identity",
        "Images",
        "Locations",
        "Logs",
        "Roots",
        "Session",
        "Shortcuts",
        "Tasks",
        "Tools",
        "Videos",
    }
    assert "Excluded Files" not in titles
    assert "Screenshot Patterns" not in titles
    assert titles == sorted(titles, key=str.casefold)

    images_item = items[titles.index("Images")]
    child_titles = [images_item.child(row).text() for row in range(images_item.rowCount())]
    assert child_titles == ["Display", "Content Extensions", "Redaction", "Sidecar Names"]

    locations_item = items[titles.index("Locations")]
    location_child_titles = [locations_item.child(row).text() for row in range(locations_item.rowCount())]
    assert location_child_titles == ["Assets", "Collections", "Reference Images", "Root Layout Templates", "Tutorials"]

    roots_item = items[titles.index("Roots")]
    assert [roots_item.child(row).text() for row in range(roots_item.rowCount())] == [
        "Catalog Caches",
        "New Root Presets",
        "Root Catalog",
    ]

    videos_item = items[titles.index("Videos")]
    assert [videos_item.child(row).text() for row in range(videos_item.rowCount())] == [
        "Duration Probe",
        "Extensions",
        "Player",
    ]


@mark.usefixtures("real_settings_pages")
def test_a_plugin_this_build_does_not_ship_still_gets_its_own_locations_page(
    mocker: MockerFixture, qtbot: QtBot
) -> None:
    """Locations pages come from the installed plugin registry, not a fixed enumeration of today's
    three types (#322): a fourth, made-up plugin gets its own page with no code change beyond
    registering it.

    **Test steps:**

    * swap ``DEFAULT_PLUGIN_REGISTRY`` for one carrying today's three plugins plus a made-up fourth
    * construct a real ``MainWindow``
    * verify the Locations group now nests a page for it, alphabetically placed by its display title
    """
    extra_registry = PluginRegistry((*DEFAULT_PLUGIN_REGISTRY, PluginSpec(("daz3d",), color="#5D4037")))
    mocker.patch.object(main_window, "DEFAULT_PLUGIN_REGISTRY", extra_registry)

    window = MainWindow()
    qtbot.addWidget(window)

    settings_dialog = window._MainWindow__settings_dialog  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    model = settings_dialog._SettingsDialog__model  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    items = [model.item(row) for row in range(model.rowCount())]
    titles = [item.text() for item in items]
    locations_item = items[titles.index("Locations")]
    location_child_titles = [locations_item.child(row).text() for row in range(locations_item.rowCount())]

    assert location_child_titles == [
        "Assets",
        "Collections",
        "Daz3Ds",
        "Reference Images",
        "Root Layout Templates",
        "Tutorials",
    ]

    dialog_ui = settings_dialog._SettingsDialog__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    stacked = [dialog_ui.page_stack.widget(index) for index in range(dialog_ui.page_stack.count())]
    pages = [area.widget() for area in stacked if isinstance(area, QScrollArea)]
    assert any(isinstance(page, LocationTemplatesPage) for page in pages)


@mark.usefixtures("real_settings_pages")
def test_registers_the_checksums_page(qtbot: QtBot) -> None:
    """The Checksums page (#242) is registered into the settings dialog, once.

    **Test steps:**

    * construct a real ``MainWindow``
    * verify the page stack holds a `ChecksumsPage` and the category tree lists it exactly once
    """
    window = MainWindow()
    qtbot.addWidget(window)

    settings_dialog = window._MainWindow__settings_dialog  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dialog_ui = settings_dialog._SettingsDialog__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    stacked = [dialog_ui.page_stack.widget(index) for index in range(dialog_ui.page_stack.count())]
    pages = [area.widget() for area in stacked if isinstance(area, QScrollArea)]
    assert any(isinstance(page, ChecksumsPage) for page in pages)

    model = settings_dialog._SettingsDialog__model  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert [model.item(row).text() for row in range(model.rowCount())].count("Checksums") == 1


@mark.usefixtures("real_settings_pages")
def test_registers_the_screenshot_patterns_page(qtbot: QtBot) -> None:
    """The Screenshot Patterns page (#53, #287) is registered into the settings dialog once, nested
    under the "Images" group as "Sidecar Names" (#294, #298).

    **Test steps:**

    * construct a real ``MainWindow``
    * verify the page stack holds a `ScreenshotPatternsPage` and the "Images" group lists it once
    """
    window = MainWindow()
    qtbot.addWidget(window)

    settings_dialog = window._MainWindow__settings_dialog  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dialog_ui = settings_dialog._SettingsDialog__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    stacked = [dialog_ui.page_stack.widget(index) for index in range(dialog_ui.page_stack.count())]
    pages = [area.widget() for area in stacked if isinstance(area, QScrollArea)]
    assert any(isinstance(page, ScreenshotPatternsPage) for page in pages)

    model = settings_dialog._SettingsDialog__model  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    images_item = next(model.item(row) for row in range(model.rowCount()) if model.item(row).text() == "Images")
    child_titles = [images_item.child(row).text() for row in range(images_item.rowCount())]
    assert child_titles.count("Sidecar Names") == 1


@mark.usefixtures("real_settings_pages")
def test_selecting_the_images_group_stacks_every_block_of_its_pages(qtbot: QtBot) -> None:
    """The "Images" group row shows Display, Content Extensions, Redaction and Sidecar Names together in one column
    (#230, #294, #298, #325) -- so the group behaves exactly as the one flat Images page did before the
    split.

    **Test steps:**

    * construct a real ``MainWindow`` and select the "Images" group row in the settings tree
    * verify the shown column holds every block each of the four pages declared
    """
    window = MainWindow()
    qtbot.addWidget(window)

    settings_dialog = window._MainWindow__settings_dialog  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dialog_ui = settings_dialog._SettingsDialog__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    model = settings_dialog._SettingsDialog__model  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    images_item = next(model.item(row) for row in range(model.rowCount()) if model.item(row).text() == "Images")
    dialog_ui.category_tree.setCurrentIndex(dialog_ui.category_tree.model().mapFromSource(images_item.index()))

    column_layout = dialog_ui.page_stack.currentWidget().widget().layout()
    stacked = {column_layout.itemAt(index).widget() for index in range(column_layout.count())}
    page_blocks = settings_dialog._SettingsDialog__page_blocks  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    for page_type in (ImagesDisplayPage, ImagesFilesPage, RedactionPage, ScreenshotPatternsPage):
        page = next(page for page in page_blocks if isinstance(page, page_type))
        declared = {block for block, _, _ in page_blocks[page]}
        assert declared, page_type.__name__
        assert declared <= stacked, page_type.__name__


@mark.usefixtures("real_settings_pages")
def test_the_filter_finds_each_images_page_under_its_group(qtbot: QtBot) -> None:
    """A term carried only by a grouped page's block finds that page, shown under the "Images" row
    and beside no sibling (#76, #294, #298).

    **Test steps:**

    * construct a real ``MainWindow``
    * filter by a Sidecar Names (screenshot patterns) term, then by a quoted Content Extensions phrase
    * verify each time the visible tree is the "Images" row with exactly that one child
    """
    window = MainWindow()
    qtbot.addWidget(window)

    settings_dialog = window._MainWindow__settings_dialog  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dialog_ui = settings_dialog._SettingsDialog__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    proxy = dialog_ui.category_tree.model()

    def visible_titles(parent: QModelIndex) -> list[str]:
        titles: list[str] = []
        for row in range(proxy.rowCount(parent)):
            index = proxy.index(row, 0, parent)
            titles.append(proxy.data(index))
            titles.extend(visible_titles(index))
        return titles

    dialog_ui.filter_edit.setText("sidecar image name patterns")
    assert visible_titles(QModelIndex()) == ["Images", "Sidecar Names"]

    # quoted: as bare words they are all on the Sidecar Names page too (its help text mentions extensions)
    dialog_ui.filter_edit.setText('"content image extensions"')
    assert visible_titles(QModelIndex()) == ["Images", "Content Extensions"]


@mark.usefixtures("real_settings_pages")
def test_registers_the_descriptions_page(qtbot: QtBot) -> None:
    """The Descriptions settings page (#26, #47) is registered into the settings dialog,
    on every platform (unlike the Windows-only System Integration page).

    **Test steps:**

    * construct a real ``MainWindow``
    * verify the settings dialog's page stack holds a ``DescriptionsPage``
    """
    window = MainWindow()
    qtbot.addWidget(window)

    settings_dialog = window._MainWindow__settings_dialog  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dialog_ui = settings_dialog._SettingsDialog__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    # each page is shown through a scroll area of its own (#229), so read it back out of one
    stacked = [dialog_ui.page_stack.widget(index) for index in range(dialog_ui.page_stack.count())]
    pages = [area.widget() for area in stacked if isinstance(area, QScrollArea)]
    assert any(isinstance(page, DescriptionsPage) for page in pages)


def test_registers_no_reference_images_page_of_its_own(qtbot: QtBot) -> None:
    """The reference-images extension list is a block on Images/Files, not a page (#222, #294).

    **Test steps:**

    * construct a real ``MainWindow``
    * verify no row in the category tree is titled "Reference Images"
    """
    window = MainWindow()
    qtbot.addWidget(window)

    settings_dialog = window._MainWindow__settings_dialog  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    model = settings_dialog._SettingsDialog__model  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert "Reference Images" not in [model.item(row).text() for row in range(model.rowCount())]


def test_the_base_title_is_the_application_display_name(qtbot: QtBot) -> None:
    """The window titles itself after the display name, which a settings dir decorates (#494) -- not after the
    ``.ui``, or the platform would append the name to a title that lacks it, "rehuco - rehuco [dev]".

    **Test steps:**

    * set a display name on the application and construct ``MainWindow``
    * verify the window title is that name
    """
    QApplication.setApplicationDisplayName("rehuco [dev]")
    window = MainWindow()
    qtbot.addWidget(window)

    assert window.windowTitle() == "rehuco [dev]"


def test_the_base_title_is_the_uis_without_a_display_name(qtbot: QtBot) -> None:
    """An application naming nothing leaves the ``.ui``'s own title standing.

    **Test steps:**

    * construct ``MainWindow`` with the empty display name every test starts with
    * verify the window title is the ``.ui``'s
    """
    assert not QApplication.applicationDisplayName()
    window = MainWindow()
    qtbot.addWidget(window)

    assert window.windowTitle() == "rehuco"


def test_on_document_focus_changed_shows_the_label_alongside_the_base_title(
    mocker: MockerFixture, qtbot: QtBot
) -> None:
    """Reporting a focused document's widget sets the window title to "<label> - <base title>".

    **Test steps:**

    * construct ``MainWindow`` and note its base (``.ui``-set) title
    * call the private focus-changed handler with a stand-in widget reporting a label
    * verify the window title includes it
    """
    window = MainWindow()
    qtbot.addWidget(window)
    base_title = window.windowTitle()
    widget = mocker.MagicMock(model=mocker.MagicMock(label="foo"))

    window._MainWindow__on_document_focus_changed(widget)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    assert window.windowTitle() == f"foo - {base_title}"


def test_on_document_focus_changed_reverts_to_the_base_title_for_none(qtbot: QtBot) -> None:
    """Reporting no focused document (``None``) reverts the window title to the base title.

    **Test steps:**

    * construct ``MainWindow``, change its title, then call the handler with ``None``
    * verify the window title reverted to the base title
    """
    window = MainWindow()
    qtbot.addWidget(window)
    base_title = window.windowTitle()
    window.setWindowTitle("something else")

    window._MainWindow__on_document_focus_changed(None)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    assert window.windowTitle() == base_title


def test_document_focus_changed_is_wired_to_the_window_title(mocker: MockerFixture, qtbot: QtBot) -> None:
    """``DocumentsDock.document_focus_changed`` really is connected to the window-title handler.

    **Test steps:**

    * construct ``MainWindow``
    * emit ``document_focus_changed`` directly on its documents dock, with a stand-in widget
    * verify the window title picked up its label
    """
    window = MainWindow()
    qtbot.addWidget(window)
    base_title = window.windowTitle()
    docs_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    widget = mocker.MagicMock(model=mocker.MagicMock(label="bar"))

    docs_dock.document_focus_changed.emit(widget)

    assert window.windowTitle() == f"bar - {base_title}"


def test_close_action_is_disabled_with_no_document_focused(qtbot: QtBot) -> None:
    """``File`` > ``Close`` (``Ctrl+W``, #247) starts disabled -- nothing is focused on construction.

    **Test steps:**

    * construct ``MainWindow``
    * verify ``close_action`` is disabled
    """
    window = MainWindow()
    qtbot.addWidget(window)

    assert not window._MainWindow__ui.close_action.isEnabled()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def test_document_focus_changed_toggles_the_close_action(mocker: MockerFixture, qtbot: QtBot) -> None:
    """``close_action`` is enabled iff a document is focused, read off the same
    ``document_focus_changed`` signal that drives the window title (#247).

    **Test steps:**

    * construct ``MainWindow``
    * emit ``document_focus_changed`` with a stand-in widget
    * verify ``close_action`` is enabled
    * emit it again with ``None``
    * verify ``close_action`` is disabled again
    """
    window = MainWindow()
    qtbot.addWidget(window)
    docs_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    widget = mocker.MagicMock(model=mocker.MagicMock(label="bar"))

    docs_dock.document_focus_changed.emit(widget)

    assert window._MainWindow__ui.close_action.isEnabled()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    docs_dock.document_focus_changed.emit(None)

    assert not window._MainWindow__ui.close_action.isEnabled()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def test_close_action_triggering_delegates_to_the_documents_dock(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Triggering ``close_action`` delegates straight to ``DocumentsDock.close_focused_document`` (#247).

    **Test steps:**

    * construct ``MainWindow``
    * mock ``DocumentsDock.close_focused_document``
    * trigger ``close_action``
    * verify it was called
    """
    window = MainWindow()
    qtbot.addWidget(window)
    documents_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    close_focused_document = mocker.patch.object(documents_dock, "close_focused_document")
    close_action = window._MainWindow__ui.close_action  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    close_action.setEnabled(True)  # a disabled action's trigger() is a no-op; a document is focused in practice

    close_action.trigger()

    close_focused_document.assert_called_once_with()


def test_open_file_resolves_and_delegates_to_the_documents_dock(mocker: MockerFixture, qtbot: QtBot) -> None:
    """``open_file`` resolves its path and hands it to the documents dock.

    **Test steps:**

    * mock only ``DocumentsDock.open_document`` (the dock itself is real -- it's a real
      ``QWidget`` `CDockWidget.setWidget` requires, so mocking the whole class would break
      ``MainWindow``'s docking setup)
    * construct a ``MainWindow`` and call ``open_file`` with a relative path
    * verify ``open_document`` was called with the resolved absolute path
    """
    open_document = mocker.patch("rehuco_agent.main_window.DocumentsDock.open_document")
    window = MainWindow()
    qtbot.addWidget(window)

    window.open_file("a.rehu")

    open_document.assert_called_once_with(ResourceKey(Path("a.rehu").resolve()))


def test_an_open_request_from_a_documents_files_dock_takes_the_ordinary_open_route(
    mocker: MockerFixture, qtbot: QtBot
) -> None:
    """Another resource double-clicked in a document's Files sub-dock arrives here rather than being
    opened where it was clicked (#266), so it gets the same resolve, the same reveal of the documents
    area and the same ``Open recents`` entry as an open from the menu.

    **Test steps:**

    * construct a ``MainWindow`` with the dock's own open mocked
    * emit the documents dock's ``open_requested``
    * verify it went through ``open_path`` and reached the dock's open
    """
    open_document = mocker.patch("rehuco_agent.main_window.DocumentsDock.open_document")
    window = MainWindow()
    qtbot.addWidget(window)
    documents_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    neighbor = Path("a.rehu").resolve()

    documents_dock.open_requested.emit(neighbor)

    open_document.assert_called_once_with(ResourceKey(neighbor))


def test_an_open_request_carrying_anything_else_opens_nothing(mocker: MockerFixture, qtbot: QtBot) -> None:
    """The relay is typed ``object`` so a Python ``Path`` survives the hop from a sub-dock three
    managers down, which leaves the type to be established here -- and opening whatever arrived would
    hand a non-path to a resolve that raises on one.

    **Test steps:**

    * emit the documents dock's ``open_requested`` with something that is not a path
    * verify nothing was opened
    """
    open_document = mocker.patch("rehuco_agent.main_window.DocumentsDock.open_document")
    window = MainWindow()
    qtbot.addWidget(window)
    documents_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    documents_dock.open_requested.emit("a.rehu")

    open_document.assert_not_called()


def test_open_folder_resolves_and_delegates_to_the_documents_dock(mocker: MockerFixture, qtbot: QtBot) -> None:
    """``open_folder`` resolves its path and hands it to the documents dock (#43).

    **Test steps:**

    * mock only ``DocumentsDock.open_folder`` (same reasoning as ``open_file``'s test above)
    * construct a ``MainWindow`` and call ``open_folder`` with a relative path
    * verify ``open_folder`` was called with the resolved absolute path
    """
    open_folder = mocker.patch("rehuco_agent.main_window.DocumentsDock.open_folder")
    window = MainWindow()
    qtbot.addWidget(window)

    window.open_folder("a_folder")

    open_folder.assert_called_once_with(ResourceKey(Path("a_folder").resolve()))


def test_open_archive_resolves_and_delegates_to_the_documents_dock(mocker: MockerFixture, qtbot: QtBot) -> None:
    """``open_archive`` resolves its path and hands it to the documents dock (#43).

    **Test steps:**

    * mock only ``DocumentsDock.open_archive`` (same reasoning as ``open_file``'s test above)
    * construct a ``MainWindow`` and call ``open_archive`` with a relative path
    * verify ``open_archive`` was called with the resolved absolute path
    """
    open_archive = mocker.patch("rehuco_agent.main_window.DocumentsDock.open_archive")
    window = MainWindow()
    qtbot.addWidget(window)

    window.open_archive("a.zip")

    open_archive.assert_called_once_with(ResourceKey(Path("a.zip").resolve()))


def test_open_path_dispatches_a_file_path_to_open_file(mocker: MockerFixture, qtbot: QtBot) -> None:
    """``open_path`` hands a non-directory, non-archive path to ``open_file`` (#43).

    **Test steps:**

    * mock ``Path.is_dir`` to report the path is not a directory
    * call ``open_path``
    * verify ``open_file`` (not ``open_folder``/``open_archive``) was called with the path
    """
    mocker.patch("rehuco_agent.main_window.Path.is_dir", return_value=False)
    window = MainWindow()
    qtbot.addWidget(window)
    open_file = mocker.patch.object(window, "open_file")
    open_folder = mocker.patch.object(window, "open_folder")
    open_archive = mocker.patch.object(window, "open_archive")

    window.open_path("a.rehu")

    open_file.assert_called_once_with("a.rehu")
    open_folder.assert_not_called()
    open_archive.assert_not_called()


def test_open_path_dispatches_a_directory_path_to_open_folder(mocker: MockerFixture, qtbot: QtBot) -> None:
    """``open_path`` hands a directory path to ``open_folder`` instead (#43).

    **Test steps:**

    * mock ``Path.is_dir`` to report the path is a directory
    * call ``open_path``
    * verify ``open_folder`` (not ``open_file``/``open_archive``) was called with the path
    """
    mocker.patch("rehuco_agent.main_window.Path.is_dir", return_value=True)
    window = MainWindow()
    qtbot.addWidget(window)
    open_file = mocker.patch.object(window, "open_file")
    open_folder = mocker.patch.object(window, "open_folder")
    open_archive = mocker.patch.object(window, "open_archive")

    window.open_path("a_folder")

    open_folder.assert_called_once_with("a_folder")
    open_file.assert_not_called()
    open_archive.assert_not_called()


def test_open_path_dispatches_an_archive_path_to_open_archive(mocker: MockerFixture, qtbot: QtBot) -> None:
    """``open_path`` hands a path with an :data:`~rehuco_agent.main_window.ARCHIVE_EXTENSIONS` suffix
    to ``open_archive`` instead (#43).

    **Test steps:**

    * mock ``Path.is_dir`` to report the path is not a directory
    * call ``open_path`` with a ``.zip`` path
    * verify ``open_archive`` (not ``open_file``/``open_folder``) was called with the path
    """
    mocker.patch("rehuco_agent.main_window.Path.is_dir", return_value=False)
    window = MainWindow()
    qtbot.addWidget(window)
    open_file = mocker.patch.object(window, "open_file")
    open_folder = mocker.patch.object(window, "open_folder")
    open_archive = mocker.patch.object(window, "open_archive")

    window.open_path("a.zip")

    open_archive.assert_called_once_with("a.zip")
    open_file.assert_not_called()
    open_folder.assert_not_called()


def test_open_file_records_a_successful_open_into_recents(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A successful ``open_file`` records the resolved path into ``Open recents`` (#64).

    **Test steps:**

    * mock ``DocumentsDock.open_document`` to return a genuinely-loaded widget (``load_failed`` False)
    * call ``open_file``
    * verify the resolved path is now the newest recent entry
    """
    widget = mocker.MagicMock()
    widget.model.document.load_failed = False
    # a document whose file has been read: what the open judges is there
    widget.model.when_read.side_effect = lambda callback: callback()
    mocker.patch("rehuco_agent.main_window.DocumentsDock.open_document", return_value=widget)
    window = MainWindow()
    qtbot.addWidget(window)

    window.open_file("a.rehu")

    recent_files = window._MainWindow__recent_files  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert recent_files.newest_first() == [Path("a.rehu").resolve()]


def test_open_file_does_not_record_a_failed_open(mocker: MockerFixture, qtbot: QtBot) -> None:
    """An ``open_file`` whose file could not be read (a load-failure stub) is not recorded into
    ``Open recents`` (#64) -- the dock still opens (locked), but a missing/unparsable file is not a file
    you opened ([[data-model#write-integrity]]).

    **Test steps:**

    * mock ``DocumentsDock.open_document`` to return a load-failure stub widget (``load_failed`` True)
    * call ``open_file``
    * verify ``Open recents`` stays empty
    """
    widget = mocker.MagicMock()
    widget.model.document.load_failed = True
    # a document whose file has been read: what the open judges is there
    widget.model.when_read.side_effect = lambda callback: callback()
    mocker.patch("rehuco_agent.main_window.DocumentsDock.open_document", return_value=widget)
    window = MainWindow()
    qtbot.addWidget(window)

    window.open_file("missing.rehu")

    recent_files = window._MainWindow__recent_files  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert recent_files.newest_first() == []


def test_open_folder_records_a_successful_open_into_recents(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A successful ``open_folder`` records the resolved path into ``Open recents`` (#64).

    **Test steps:**

    * mock ``DocumentsDock.open_folder`` to return a genuinely-loaded widget (``load_failed`` False)
    * call ``open_folder``
    * verify the resolved path is now the newest recent entry
    """
    widget = mocker.MagicMock()
    widget.model.document.load_failed = False
    # a document whose file has been read: what the open judges is there
    widget.model.when_read.side_effect = lambda callback: callback()
    mocker.patch("rehuco_agent.main_window.DocumentsDock.open_folder", return_value=widget)
    window = MainWindow()
    qtbot.addWidget(window)

    window.open_folder("a_folder")

    recent_files = window._MainWindow__recent_files  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert recent_files.newest_first() == [Path("a_folder").resolve()]


def test_open_folder_does_not_record_a_failed_open(mocker: MockerFixture, qtbot: QtBot) -> None:
    """An ``open_folder`` whose resource could not be read (a load-failure stub) is not recorded into
    ``Open recents`` (#64, [[data-model#write-integrity]]).

    **Test steps:**

    * mock ``DocumentsDock.open_folder`` to return a load-failure stub widget (``load_failed`` True, e.g.
      an unreadable ``info.rehu``)
    * call ``open_folder``
    * verify ``Open recents`` stays empty
    """
    widget = mocker.MagicMock()
    widget.model.document.load_failed = True
    # a document whose file has been read: what the open judges is there
    widget.model.when_read.side_effect = lambda callback: callback()
    mocker.patch("rehuco_agent.main_window.DocumentsDock.open_folder", return_value=widget)
    window = MainWindow()
    qtbot.addWidget(window)

    window.open_folder("missing_folder")

    recent_files = window._MainWindow__recent_files  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert recent_files.newest_first() == []


def test_open_archive_records_a_successful_open_into_recents(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A successful ``open_archive`` records the resolved path into ``Open recents`` (#64).

    **Test steps:**

    * mock ``DocumentsDock.open_archive`` to return a genuinely-loaded widget (``load_failed`` False)
    * call ``open_archive``
    * verify the resolved path is now the newest recent entry
    """
    widget = mocker.MagicMock()
    widget.model.document.load_failed = False
    # a document whose file has been read: what the open judges is there
    widget.model.when_read.side_effect = lambda callback: callback()
    mocker.patch("rehuco_agent.main_window.DocumentsDock.open_archive", return_value=widget)
    window = MainWindow()
    qtbot.addWidget(window)

    window.open_archive("a.zip")

    recent_files = window._MainWindow__recent_files  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert recent_files.newest_first() == [Path("a.zip").resolve()]


def test_open_archive_does_not_record_a_failed_open(mocker: MockerFixture, qtbot: QtBot) -> None:
    """An ``open_archive`` whose companion could not be read (a load-failure stub) is not recorded into
    ``Open recents`` (#64, [[data-model#write-integrity]]).

    **Test steps:**

    * mock ``DocumentsDock.open_archive`` to return a load-failure stub widget (``load_failed`` True, e.g.
      an unreadable companion)
    * call ``open_archive``
    * verify ``Open recents`` stays empty
    """
    widget = mocker.MagicMock()
    widget.model.document.load_failed = True
    # a document whose file has been read: what the open judges is there
    widget.model.when_read.side_effect = lambda callback: callback()
    mocker.patch("rehuco_agent.main_window.DocumentsDock.open_archive", return_value=widget)
    window = MainWindow()
    qtbot.addWidget(window)

    window.open_archive("missing.zip")

    recent_files = window._MainWindow__recent_files  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert recent_files.newest_first() == []


def test_open_rehu_action_opens_the_chosen_file(mocker: MockerFixture, qtbot: QtBot) -> None:
    """``File > Open rehu...`` opens whatever file the user picks (#64).

    **Test steps:**

    * mock the file-open dialog to report a chosen path
    * trigger ``open_rehu_action``
    * verify ``open_file`` was called with that path
    """
    mocker.patch("rehuco_agent.main_window.QFileDialog.getOpenFileName", return_value=("picked.rehu", ""))
    window = MainWindow()
    qtbot.addWidget(window)
    open_file = mocker.patch.object(window, "open_file")

    window._MainWindow__ui.open_rehu_action.trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    open_file.assert_called_once_with("picked.rehu")


def test_open_rehu_action_does_nothing_when_dialog_is_canceled(mocker: MockerFixture, qtbot: QtBot) -> None:
    """``File > Open rehu...`` does nothing when the dialog is canceled (#64).

    **Test steps:**

    * mock the file-open dialog to report no chosen path (canceled)
    * trigger ``open_rehu_action``
    * verify ``open_file`` was never called
    """
    mocker.patch("rehuco_agent.main_window.QFileDialog.getOpenFileName", return_value=("", ""))
    window = MainWindow()
    qtbot.addWidget(window)
    open_file = mocker.patch.object(window, "open_file")

    window._MainWindow__ui.open_rehu_action.trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    open_file.assert_not_called()


def test_open_folder_action_opens_the_chosen_folder(mocker: MockerFixture, qtbot: QtBot) -> None:
    """``File > Open folder...`` opens whatever folder the user picks (#64).

    **Test steps:**

    * mock the folder-picker dialog to report a chosen path
    * trigger ``open_folder_action``
    * verify ``open_folder`` was called with that path
    """
    mocker.patch("rehuco_agent.main_window.QFileDialog.getExistingDirectory", return_value="picked_folder")
    window = MainWindow()
    qtbot.addWidget(window)
    open_folder = mocker.patch.object(window, "open_folder")

    window._MainWindow__ui.open_folder_action.trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    open_folder.assert_called_once_with("picked_folder")


def test_open_folder_action_does_nothing_when_dialog_is_canceled(mocker: MockerFixture, qtbot: QtBot) -> None:
    """``File > Open folder...`` does nothing when the dialog is canceled (#64).

    **Test steps:**

    * mock the folder-picker dialog to report no chosen path (canceled)
    * trigger ``open_folder_action``
    * verify ``open_folder`` was never called
    """
    mocker.patch("rehuco_agent.main_window.QFileDialog.getExistingDirectory", return_value="")
    window = MainWindow()
    qtbot.addWidget(window)
    open_folder = mocker.patch.object(window, "open_folder")

    window._MainWindow__ui.open_folder_action.trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    open_folder.assert_not_called()


def test_open_companion_action_opens_the_chosen_archive(mocker: MockerFixture, qtbot: QtBot) -> None:
    """``File > Open companion...`` opens whatever archive the user picks (#64).

    **Test steps:**

    * mock the file-open dialog to report a chosen path
    * trigger ``open_companion_action``
    * verify ``open_archive`` was called with that path
    """
    mocker.patch("rehuco_agent.main_window.QFileDialog.getOpenFileName", return_value=("picked.zip", ""))
    window = MainWindow()
    qtbot.addWidget(window)
    open_archive = mocker.patch.object(window, "open_archive")

    window._MainWindow__ui.open_companion_action.trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    open_archive.assert_called_once_with("picked.zip")


def test_open_companion_action_does_nothing_when_dialog_is_canceled(mocker: MockerFixture, qtbot: QtBot) -> None:
    """``File > Open companion...`` does nothing when the dialog is canceled (#64).

    **Test steps:**

    * mock the file-open dialog to report no chosen path (canceled)
    * trigger ``open_companion_action``
    * verify ``open_archive`` was never called
    """
    mocker.patch("rehuco_agent.main_window.QFileDialog.getOpenFileName", return_value=("", ""))
    window = MainWindow()
    qtbot.addWidget(window)
    open_archive = mocker.patch.object(window, "open_archive")

    window._MainWindow__ui.open_companion_action.trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    open_archive.assert_not_called()


def test_save_all_action_saves_only_dirty_open_documents(mocker: MockerFixture, qtbot: QtBot) -> None:
    """``File > Save all`` saves every dirty document as a job it waits for, and leaves clean ones alone (#64,
    #497).

    **Test steps:**

    * stand in one dirty and one clean open document model, and mock the save-and-wait
    * mock the unsaved-changes dialog so qtbot's teardown-close doesn't block on a real modal for
      the still-dirty stand-in
    * trigger ``save_all_action``
    * verify only the dirty model was saved and waited for, parented to the window
    """
    window = MainWindow()
    qtbot.addWidget(window)
    dirty, clean = mocker.MagicMock(dirty=True), mocker.MagicMock(dirty=False)
    mocker.patch.object(window._MainWindow__documents_dock, "open_document_models", return_value=[dirty, clean])  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    mocker.patch(UNSAVED_CHANGES_DIALOG)
    save_and_wait = mocker.patch.object(PendingSaves, "save_and_wait", return_value=True)

    window._MainWindow__ui.save_all_action.trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    save_and_wait.assert_called_once_with(window, dirty)


def test_save_all_stops_at_a_save_the_user_cancels(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A ``Save all`` whose save of one document is canceled -- a save that could not land, #146, #497 -- leaves the
    remaining dirty documents untouched.

    **Test steps:**

    * stand in two dirty open documents, and mock the save-and-wait to answer canceled
    * mock the unsaved-changes dialog for teardown
    * trigger ``save_all_action``
    * verify only the first document was saved
    """
    window = MainWindow()
    qtbot.addWidget(window)
    first, second = mocker.MagicMock(dirty=True), mocker.MagicMock(dirty=True)
    mocker.patch.object(window._MainWindow__documents_dock, "open_document_models", return_value=[first, second])  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    mocker.patch(UNSAVED_CHANGES_DIALOG)
    save_and_wait = mocker.patch.object(PendingSaves, "save_and_wait", return_value=False)

    window._MainWindow__ui.save_all_action.trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    save_and_wait.assert_called_once_with(window, first)


def test_sweep_checksums_action_queues_a_sweep_over_the_chosen_folder(mocker: MockerFixture, qtbot: QtBot) -> None:
    """``File > Sweep checksums...`` queues one sweep carrying the settings it resolved (#242).

    **Test steps:**

    * configure the checksum settings and mock the folder picker to report a chosen folder
    * trigger ``sweep_checksums_action``
    * verify one `SweepChecksumsJob` was enqueued carrying every resolved choice
    """
    settings = shared_checksum_settings()
    settings.algorithm = "crc32"
    settings.migrate_on_verify = True
    settings.create_missing_on_verify = True
    settings.stale_days = 30
    mocker.patch("rehuco_agent.main_window.QFileDialog.getExistingDirectory", return_value=str(SWEEP_ROOT))
    built = mocker.patch("rehuco_agent.main_window.SweepChecksumsJob", wraps=SweepChecksumsJob)
    window = MainWindow()
    qtbot.addWidget(window)

    window._MainWindow__ui.sweep_checksums_action.trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    queue = window._MainWindow__task_queue  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert [status.source for status in queue.jobs()] == [SWEEP_ROOT]
    assert built.call_args.args == (SWEEP_ROOT,)
    assert built.call_args.kwargs["algorithm"] == "crc32"
    assert built.call_args.kwargs["migrate_to"] == "crc32"
    assert built.call_args.kwargs["create_if_missing"] is True
    assert built.call_args.kwargs["stale_after"] == timedelta(days=30)


def test_a_sweep_passes_over_the_open_catalogs_temporary_folders(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A sweep never enters a root's temporary folder, wherever the folder picked lies: it is handed every one of the
    open catalog's roots this machine maps (#735).

    **Test steps:**

    * mock the folder picker, and the open catalog to map two roots, one with a temporary folder of its own name
    * trigger ``sweep_checksums_action``
    * verify the `SweepChecksumsJob` was built passing over both roots' temporary folders
    """
    mocker.patch("rehuco_agent.main_window.QFileDialog.getExistingDirectory", return_value=str(SWEEP_ROOT))
    built = mocker.patch("rehuco_agent.main_window.SweepChecksumsJob", wraps=SweepChecksumsJob)
    window = MainWindow()
    qtbot.addWidget(window)
    roots = (
        MappedRoot(uuid4(), "Library", "//nas/library", SWEEP_ROOT),
        MappedRoot(uuid4(), "Archive", "//nas/archive", Path("/fake/archive"), temporary_folder="Staging"),
    )
    catalog = window._MainWindow__root_catalog  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    mocker.patch.object(catalog, "mapped_roots", return_value=roots)

    window._MainWindow__ui.sweep_checksums_action.trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    assert built.call_args.kwargs["passed_over"] == (SWEEP_ROOT / "__TMP", Path("/fake/archive/Staging"))


@mark.parametrize(
    ("picked", "named"),
    [
        param(SWEEP_ROOT, True, id="the root's own folder"),
        param(SWEEP_ROOT / "inside", False, id="a folder inside it"),
        param(SWEEP_ROOT.parent, False, id="the folder above it"),
    ],
)
def test_a_sweep_names_the_root_whose_own_folder_it_is_over(
    mocker: MockerFixture, qtbot: QtBot, picked: Path, named: bool
) -> None:
    """Changing or removing that root is then about the sweep too; a folder inside or above it is no root's (#772).

    **Test steps:**

    * mock the folder picker, and the open catalog to map a root
    * trigger ``sweep_checksums_action``
    * verify the queued sweep names the root only when its own folder was picked
    """
    mocker.patch("rehuco_agent.main_window.QFileDialog.getExistingDirectory", return_value=str(picked))
    window = MainWindow()
    qtbot.addWidget(window)
    root_id = uuid4()
    catalog = window._MainWindow__root_catalog  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    mocker.patch.object(catalog, "root_paths", return_value={root_id: SWEEP_ROOT})

    window._MainWindow__ui.sweep_checksums_action.trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    queue = window._MainWindow__task_queue  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    (status,) = queue.jobs()
    assert queue.job(status.serial).root_id == (root_id if named else None)


def test_sweep_checksums_action_remembers_the_folder_it_was_pointed_at(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A catalog is swept repeatedly, so re-navigating to it every time is the whole friction (#242).

    **Test steps:**

    * record a previously swept folder, then mock the picker and trigger the action
    * verify the dialog was seeded with the remembered folder and the new one replaced it
    """
    shared_checksum_settings().last_sweep_root = "/fake/elsewhere"
    dialog = mocker.patch("rehuco_agent.main_window.QFileDialog.getExistingDirectory", return_value=str(SWEEP_ROOT))
    window = MainWindow()
    qtbot.addWidget(window)

    window._MainWindow__ui.sweep_checksums_action.trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    assert dialog.call_args.args[2] == "/fake/elsewhere"
    assert shared_checksum_settings().last_sweep_root == str(SWEEP_ROOT)
    window._MainWindow__task_queue.pause()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def test_sweep_checksums_action_does_nothing_when_dialog_is_canceled(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A canceled chooser must neither queue work nor overwrite the remembered folder (#242).

    **Test steps:**

    * mock the folder picker to report no chosen path
    * trigger ``sweep_checksums_action``
    * verify nothing was queued and the remembered folder is unchanged
    """
    shared_checksum_settings().last_sweep_root = "/fake/elsewhere"
    mocker.patch("rehuco_agent.main_window.QFileDialog.getExistingDirectory", return_value="")
    window = MainWindow()
    qtbot.addWidget(window)

    window._MainWindow__ui.sweep_checksums_action.trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    assert window._MainWindow__task_queue.jobs() == ()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert shared_checksum_settings().last_sweep_root == "/fake/elsewhere"


def test_sweeping_the_same_folder_twice_does_not_queue_it_twice(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Asking twice is not asking again -- the same rule the document actions follow (#204).

    **Test steps:**

    * hold the first sweep inside its run, then trigger the action twice over the same folder
    * verify only one row was added
    """
    mocker.patch("rehuco_agent.main_window.QFileDialog.getExistingDirectory", return_value=str(SWEEP_ROOT))
    mocker.patch.object(SweepChecksumsJob, "validate", return_value=None)
    release = Event()
    mocker.patch.object(SweepChecksumsJob, "run", side_effect=lambda _control: release.wait(SWEEP_TIMEOUT))
    window = MainWindow()
    qtbot.addWidget(window)

    try:
        window._MainWindow__ui.sweep_checksums_action.trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
        window._MainWindow__ui.sweep_checksums_action.trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    finally:
        release.set()

    queue = window._MainWindow__task_queue  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert len(queue.jobs()) == 1
    # a window closed over a running task asks how to quit (#770), which nothing here would answer
    qtbot.waitUntil(
        lambda: all(status.state in FINISHED_JOB_STATES for status in queue.jobs()), timeout=WAIT_TIMEOUT_MS
    )


def test_import_legacy_catalog_action_opens_the_wizard_over_the_current_identity(
    mocker: MockerFixture, qtbot: QtBot
) -> None:
    """``File > Import Legacy Catalog...`` opens the wizard filed under the current user, not the unknown
    one (#192, #622).

    **Test steps:**

    * mock the wizard class and set distinct current and unknown usernames
    * trigger ``import_legacy_catalog_action``
    * verify the wizard was built over the app-wide queue and the current username, passing no folder over while
      no catalog is open (#735), and shown modally
    """
    shared_identity_settings().current_username = "converter"
    shared_identity_settings().unknown_username = "legacy"
    wizard = mocker.MagicMock()
    built = mocker.patch("rehuco_agent.main_window.ImportLegacyCatalogWizard", return_value=wizard)
    window = MainWindow()
    qtbot.addWidget(window)

    window._MainWindow__ui.import_legacy_catalog_action.trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    built.assert_called_once_with(
        window._MainWindow__task_queue,  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
        username="converter",
        passed_over=PassedOverFolders(),
        parent=window,
    )
    wizard.exec.assert_called_once()


def test_conversion_backups_action_opens_the_manager(mocker: MockerFixture, qtbot: QtBot) -> None:
    """``File > Conversion Backups...`` opens the backups manager over the app-wide queue (#193, #290).

    Takes no identity, unlike the import wizard: discarding deletes files and files them under nobody,
    so there are no per-user flags for an identity to belong to.

    **Test steps:**

    * mock the dialog class
    * trigger ``conversion_backups_action``
    * verify the dialog was built over the app-wide queue, passing no folder over while no catalog is open (#735),
      and shown modally
    """
    dialog = mocker.MagicMock()
    built = mocker.patch("rehuco_agent.main_window.ConversionBackupsDialog", return_value=dialog)
    window = MainWindow()
    qtbot.addWidget(window)

    window._MainWindow__ui.conversion_backups_action.trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    built.assert_called_once_with(
        window._MainWindow__task_queue,  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
        parent=window,
        passed_over=PassedOverFolders(),
    )
    dialog.exec.assert_called_once()


@mark.parametrize(
    "dialog_class, action",
    [
        param("ImportLegacyCatalogWizard", "import_legacy_catalog_action", id="import-legacy-catalog"),
        param("ConversionBackupsDialog", "conversion_backups_action", id="conversion-backups"),
    ],
)
def test_a_scanning_dialog_is_given_the_open_catalogs_temporary_folders(
    mocker: MockerFixture, qtbot: QtBot, dialog_class: str, action: str
) -> None:
    """Neither the legacy import nor the backups manager enters a root's temporary folder, wherever the folder
    picked lies: each is handed every one of the open catalog's roots this machine maps (#735).

    **Test steps:**

    * mock the dialog class, and the open catalog to map two roots, one with a temporary folder of its own name
    * trigger the dialog's action
    * verify the dialog was built passing over both roots' temporary folders, and shown modally
    """
    dialog = mocker.MagicMock()
    built = mocker.patch(f"rehuco_agent.main_window.{dialog_class}", return_value=dialog)
    window = MainWindow()
    qtbot.addWidget(window)
    roots = (
        MappedRoot(uuid4(), "Library", "//nas/library", SWEEP_ROOT),
        MappedRoot(uuid4(), "Archive", "//nas/archive", Path("/fake/archive"), temporary_folder="Staging"),
    )
    catalog = window._MainWindow__root_catalog  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    mocker.patch.object(catalog, "mapped_roots", return_value=roots)

    getattr(window._MainWindow__ui, action).trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    assert built.call_args.kwargs["passed_over"] == PassedOverFolders(
        (SWEEP_ROOT / "__TMP", Path("/fake/archive/Staging"))
    )
    dialog.exec.assert_called_once()


def test_quit_action_closes_the_window(mocker: MockerFixture, qtbot: QtBot) -> None:
    """``File > Quit`` closes the window, letting the existing close guard take over (#64).

    **Test steps:**

    * mock ``close`` on the class, before construction -- the ``triggered`` signal is connected to
      ``self.close`` in ``__init__``, so patching only the already-constructed instance would leave
      that connection pointing at the original, real ``close``
    * trigger ``quit_action``
    * verify ``close`` was called
    """
    close = mocker.patch.object(MainWindow, "close")
    window = MainWindow()
    qtbot.addWidget(window)

    window._MainWindow__ui.quit_action.trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    close.assert_called_once()


def test_settings_action_is_added_to_the_file_menu(qtbot: QtBot) -> None:
    """``File > Settings`` is its own action, distinct from the toolbar's settings-dock toggle (#64):
    sharing that one directly would carry its checked-state icon recoloring (built for a toolbar
    button's highlighted background) into a plain menu row, rendering it unreadable there.

    **Test steps:**

    * construct ``MainWindow``
    * verify ``settings_action`` is among ``file_menu``'s actions
    """
    window = MainWindow()
    qtbot.addWidget(window)

    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert ui.settings_action in ui.file_menu.actions()


def test_settings_action_triggering_toggles_the_settings_dock(qtbot: QtBot) -> None:
    """Triggering ``File > Settings`` forwards to the real settings-dock toggle (#64).

    **Test steps:**

    * construct ``MainWindow`` and note the settings dock's initial visibility
    * trigger ``settings_action``
    * verify the dock's real toggle action's checked state flipped, and ``settings_action`` mirrors it
    """
    window = MainWindow()
    qtbot.addWidget(window)
    dock_manager = window._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    settings_dock = dock_manager.findDockWidget(SETTINGS_DIALOG_OBJECT_NAME)
    assert settings_dock is not None
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    before = settings_dock.toggleViewAction().isChecked()

    ui.settings_action.trigger()

    assert settings_dock.toggleViewAction().isChecked() != before
    assert ui.settings_action.isChecked() == settings_dock.toggleViewAction().isChecked()


def test_settings_action_reflects_the_dock_being_toggled_elsewhere(qtbot: QtBot) -> None:
    """``settings_action``'s checkmark stays in sync even when the dock's real toggle action fires
    some other way (e.g. the toolbar button) -- not just via this menu's own clicks (#64).

    **Test steps:**

    * construct ``MainWindow`` and trigger the settings dock's *real* toggle action directly
    * verify ``settings_action`` picked up the new checked state
    """
    window = MainWindow()
    qtbot.addWidget(window)
    dock_manager = window._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    settings_dock = dock_manager.findDockWidget(SETTINGS_DIALOG_OBJECT_NAME)
    assert settings_dock is not None
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    settings_dock.toggleViewAction().trigger()

    assert ui.settings_action.isChecked() == settings_dock.toggleViewAction().isChecked()


def test_file_menu_about_to_show_resyncs_settings_action_after_a_silent_dock_change(qtbot: QtBot) -> None:
    """``File``'s own ``aboutToShow`` force-corrects ``settings_action``'s checkmark even when the
    settings dock's visibility changed through ``toggleView()`` -- which updates the real toggle
    action's checked state *without* emitting ``toggled`` at all (confirmed empirically), the exact
    gap plain ``toggled``-based mirroring can't catch on its own (#64). A dock closed from its tab's
    ``[x]``, and a layout restore that places it closed, both change visibility this same silent way.

    **Test steps:**

    * construct ``MainWindow`` and find the settings dock
    * flip its visibility directly via ``toggleView()``, not through any action
    * emit ``file_menu.aboutToShow``
    * verify ``settings_action`` now matches the dock's real toggle state
    """
    window = MainWindow()
    qtbot.addWidget(window)
    dock_manager = window._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    settings_dock = dock_manager.findDockWidget(SETTINGS_DIALOG_OBJECT_NAME)
    assert settings_dock is not None
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    before = settings_dock.toggleViewAction().isChecked()

    settings_dock.toggleView(not before)
    ui.file_menu.aboutToShow.emit()

    assert ui.settings_action.isChecked() != before
    assert ui.settings_action.isChecked() == settings_dock.toggleViewAction().isChecked()


def test_quit_action_is_the_last_entry_in_the_file_menu(qtbot: QtBot) -> None:
    """``Quit`` is appended last to ``File``, after ``Settings`` (#64).

    **Test steps:**

    * construct ``MainWindow``
    * verify ``quit_action`` is the final action in ``file_menu``
    """
    window = MainWindow()
    qtbot.addWidget(window)

    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert ui.file_menu.actions()[-1] is ui.quit_action


def test_a_document_path_change_replaces_its_recents_entry_in_place(qtbot: QtBot) -> None:
    """When an open document's path moves (a ``.tc`` -> ``.rehu`` conversion, a completed rename),
    ``Open recents`` (#64) is corrected to the new path in place, not bumped to newest (#295).

    **Test steps:**

    * record an older and a newer path
    * raise ``document_key_changed`` for the older one's key moving to a third path's
    * verify the third path sits where the older one did, and the newer one is still newest
    """
    window = MainWindow()
    qtbot.addWidget(window)
    older = Path("older.tc").resolve()
    newer = Path("newer.rehu").resolve()
    moved_to = Path("older.rehu").resolve()
    recent_files = window._MainWindow__recent_files  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    recent_files.record(older)
    recent_files.record(newer)

    window._MainWindow__documents_dock.document_key_changed.emit(  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
        ResourceKey(older), ResourceKey(moved_to)
    )

    assert recent_files.newest_first() == [newer, moved_to]


def test_a_directory_scoped_rename_replaces_the_folder_recorded_in_recents(qtbot: QtBot) -> None:
    """Renaming a directory-scoped resource that was opened by its folder (#64's ``open_folder``
    route) corrects that folder's recents entry, not just the ``info.rehu`` path it never held (#296).

    **Test steps:**

    * record the resource's folder, as ``open_folder`` would have
    * raise ``document_key_changed`` with the keys of the ``info.rehu`` paths a rename moves between
    * verify the recorded folder became the renamed one, in place
    """
    window = MainWindow()
    qtbot.addWidget(window)
    old_folder = Path("foo").resolve()
    new_folder = Path("bar").resolve()
    recent_files = window._MainWindow__recent_files  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    recent_files.record(old_folder)

    window._MainWindow__documents_dock.document_key_changed.emit(  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
        ResourceKey(old_folder / INFO_REHU_FILENAME), ResourceKey(new_folder / INFO_REHU_FILENAME)
    )

    assert recent_files.newest_first() == [new_folder]


def test_a_file_scoped_rename_replaces_the_archive_recorded_in_recents(qtbot: QtBot) -> None:
    """Renaming a file-scoped resource that was opened by its archive (#64's ``open_archive`` route)
    corrects that archive's recents entry, which shares the ``.rehu``'s stem but never its extension
    (#296).

    **Test steps:**

    * record the resource's archive, as ``open_archive`` would have
    * raise ``document_key_changed`` with the keys of the ``.rehu`` paths a rename moves between
    * verify the recorded archive became the renamed stem under its own extension, in place
    """
    window = MainWindow()
    qtbot.addWidget(window)
    old_archive = Path("foo.zip").resolve()
    recent_files = window._MainWindow__recent_files  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    recent_files.record(old_archive)

    window._MainWindow__documents_dock.document_key_changed.emit(  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
        ResourceKey(Path("foo.rehu").resolve()), ResourceKey(Path("bar.rehu").resolve())
    )

    assert recent_files.newest_first() == [Path("bar.zip").resolve()]


def test_a_rename_corrects_every_recents_entry_the_same_resource_holds(qtbot: QtBot) -> None:
    """A resource opened once by its ``.rehu`` and once by its archive holds two recents entries --
    each route records its own path even when it lands on the already-open dock -- and a rename
    corrects both, each in its own place (#296).

    **Test steps:**

    * record the resource's ``.rehu``, an unrelated path, then the resource's archive
    * raise ``document_key_changed`` with the keys of the ``.rehu`` paths a rename moves between
    * verify both entries moved to the new stem and neither changed position
    """
    window = MainWindow()
    qtbot.addWidget(window)
    unrelated = Path("other.rehu").resolve()
    recent_files = window._MainWindow__recent_files  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    recent_files.record(Path("foo.rehu").resolve())
    recent_files.record(unrelated)
    recent_files.record(Path("foo.zip").resolve())

    window._MainWindow__documents_dock.document_key_changed.emit(  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
        ResourceKey(Path("foo.rehu").resolve()), ResourceKey(Path("bar.rehu").resolve())
    )

    assert recent_files.newest_first() == [Path("bar.zip").resolve(), unrelated, Path("bar.rehu").resolve()]


def test_a_document_gaining_its_first_path_leaves_recents_alone(qtbot: QtBot) -> None:
    """A path change with no path on one side -- a path-less document gaining its first path, or a
    document losing its path -- touches nothing in ``Open recents``: nothing was recorded under
    ``None`` to swap, and a first path is not an open (#295).

    **Test steps:**

    * record one path
    * raise ``document_key_changed`` from ``None`` to a key, then from a key to ``None``
    * verify the recorded path is still the only entry
    """
    window = MainWindow()
    qtbot.addWidget(window)
    recorded = Path("recorded.rehu").resolve()
    recent_files = window._MainWindow__recent_files  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    recent_files.record(recorded)
    documents_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    documents_dock.document_key_changed.emit(None, ResourceKey(Path("first.rehu").resolve()))
    documents_dock.document_key_changed.emit(ResourceKey(recorded), None)

    assert recent_files.newest_first() == [recorded]


def test_a_focused_documents_path_change_updates_the_window_title(mocker: MockerFixture, qtbot: QtBot) -> None:
    """When the *focused* document moves (a completed rename), the window title picks up its new
    label instead of keeping the one it had before the move (#356).

    **Test steps:**

    * stand in the focused document with a label reflecting its new key
    * raise ``document_key_changed`` for that document's old key moving to its new one
    * verify the window title picked up the new label
    """
    window = MainWindow()
    qtbot.addWidget(window)
    base_title = window.windowTitle()
    documents_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    old_key = ResourceKey(Path("old_name/info.rehu").resolve())
    new_key = ResourceKey(Path("new_name/info.rehu").resolve())
    focused_widget = mocker.MagicMock(model=mocker.MagicMock(label="new_name/", key=new_key))
    mocker.patch.object(documents_dock, "focused_document_widget", return_value=focused_widget)

    documents_dock.document_key_changed.emit(old_key, new_key)

    assert window.windowTitle() == f"new_name/ - {base_title}"


def test_an_unfocused_documents_path_change_leaves_the_window_title_alone(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A path change on a document that is not the focused one does not touch the window title --
    it only reflects the *focused* document's label (#356).

    **Test steps:**

    * stand in the focused document, unrelated to the path change
    * raise ``document_key_changed`` for a different, unrelated document's move
    * verify the window title kept the focused document's own label
    """
    window = MainWindow()
    qtbot.addWidget(window)
    base_title = window.windowTitle()
    documents_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    focused_key = ResourceKey(Path("focused/info.rehu").resolve())
    focused_widget = mocker.MagicMock(model=mocker.MagicMock(label="focused/", key=focused_key))
    mocker.patch.object(documents_dock, "focused_document_widget", return_value=focused_widget)
    window._MainWindow__on_document_focus_changed(focused_widget)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    documents_dock.document_key_changed.emit(
        ResourceKey(Path("old.rehu").resolve()), ResourceKey(Path("new.rehu").resolve())
    )

    assert window.windowTitle() == f"focused/ - {base_title}"


def test_recents_menu_lists_remembered_paths_newest_first(qtbot: QtBot) -> None:
    """``Open recents`` lists every remembered path, most-recently-opened first (#64).

    **Test steps:**

    * construct ``MainWindow`` and record two paths, oldest first
    * populate the recents menu
    * verify its entries read back newest first, none of them marked
    """
    window = MainWindow()
    qtbot.addWidget(window)
    recent_files = window._MainWindow__recent_files  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    # short paths under the filesystem root, not the cwd: the menu elides a path that does not fit, so one built from a
    # long checkout path would never read back whole
    older, newer = Path(Path.cwd().anchor, "older.rehu"), Path(Path.cwd().anchor, "newer.rehu")
    recent_files.record(older)
    recent_files.record(newer)

    window._MainWindow__populate_recents_menu()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    menu = window._MainWindow__ui.open_recents_menu  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    paths_shown = [action.defaultWidget().displayed_path() for action in menu.actions()]
    assert paths_shown == [str(newer), str(older)]
    # recents lists paths, not open documents -- no notion of "current" or "dirty", so no entry
    # is ever checked or marked (#79)
    assert not any(action.defaultWidget().checked or action.defaultWidget().dirty for action in menu.actions())


def test_recents_menu_derives_the_title_the_same_way_as_a_document_label(qtbot: QtBot) -> None:
    """A recent ``info.rehu`` path shows its parent folder's name (trailing-slashed) as its title,
    the same ``info.rehu``-aware rule as :attr:`RehuDocumentModel.label` -- not the bare
    ``"info.rehu"`` filename (#64).

    **Test steps:**

    * record a directory-scoped ``info.rehu`` path and a plain ``.rehu`` path
    * populate the recents menu
    * verify each entry's title label reads the folder name / bare filename respectively
    """
    window = MainWindow()
    qtbot.addWidget(window)
    recent_files = window._MainWindow__recent_files  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    folder_path = (Path("some_folder") / "info.rehu").resolve()
    plain_path = Path("plain.rehu").resolve()
    recent_files.record(folder_path)
    recent_files.record(plain_path)

    window._MainWindow__populate_recents_menu()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    menu = window._MainWindow__ui.open_recents_menu  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    titles_shown = [action.defaultWidget().displayed_title() for action in menu.actions()]
    assert titles_shown == ["plain.rehu", "some_folder/"]


def test_recents_menu_shows_a_disabled_placeholder_when_empty(qtbot: QtBot) -> None:
    """With nothing remembered, ``Open recents`` shows a single disabled placeholder entry (#64).

    **Test steps:**

    * construct ``MainWindow`` with nothing recorded
    * populate the recents menu
    * verify exactly one, disabled action is present
    """
    window = MainWindow()
    qtbot.addWidget(window)

    window._MainWindow__populate_recents_menu()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    menu = window._MainWindow__ui.open_recents_menu  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    actions = menu.actions()
    assert len(actions) == 1
    assert not actions[0].isEnabled()


def test_recents_menu_entry_triggering_opens_that_path(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Selecting a remembered path in ``Open recents`` reopens it via ``open_path`` (#64).

    **Test steps:**

    * construct ``MainWindow`` and record one path
    * populate the recents menu and trigger its single entry
    * verify ``open_path`` was called with that path
    """
    window = MainWindow()
    qtbot.addWidget(window)
    path = Path("remembered.rehu").resolve()
    window._MainWindow__recent_files.record(path)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    open_path = mocker.patch.object(window, "open_path")

    window._MainWindow__populate_recents_menu()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    menu = window._MainWindow__ui.open_recents_menu  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    menu.actions()[0].trigger()

    open_path.assert_called_once_with(path)


def test_recents_menu_repopulates_on_every_show(qtbot: QtBot) -> None:
    """The recents menu is rebuilt fresh every time it's about to show, not just once (#64).

    **Test steps:**

    * construct ``MainWindow`` and emit the menu's ``aboutToShow`` with nothing recorded yet
    * record a path, then emit ``aboutToShow`` again
    * verify the menu now reflects the newly-recorded path
    """
    window = MainWindow()
    qtbot.addWidget(window)
    menu = window._MainWindow__ui.open_recents_menu  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    menu.aboutToShow.emit()
    assert len(menu.actions()) == 1
    assert not menu.actions()[0].isEnabled()

    path = Path(Path.cwd().anchor, "fresh.rehu")
    window._MainWindow__recent_files.record(path)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    menu.aboutToShow.emit()

    paths_shown = [action.defaultWidget().displayed_path() for action in menu.actions()]
    assert paths_shown == [str(path)]


def test_close_event_saves_recent_files(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Closing the app persists the recent-files list (#64) -- and the root catalogs' own recents, which are
    a list of the same class (#377).

    **Test steps:**

    * construct ``MainWindow``
    * mock ``RecentFilesSettings.save`` to detect the calls, keeping the instance each is on
    * dispatch a close event
    * verify the window's recent files saved, and so did the root catalogs' recents
    """
    window = MainWindow()
    qtbot.addWidget(window)
    save = mocker.patch.object(RecentFilesSettings, "save", autospec=True)
    event = QCloseEvent()

    window.closeEvent(event)

    saved = [call.args[0] for call in save.call_args_list]
    assert window._MainWindow__recent_files in saved  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert window._MainWindow__rehuco_settings.recent in saved  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def test_close_event_saves_the_settings_dialogs_filter_state(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Closing the app persists the settings dialog's filter text and toggles (#76).

    The dialog lives in a dock and never closes on its own, so this is the only moment its filter
    state is written.

    **Test steps:**

    * construct ``MainWindow``
    * mock ``SettingsDialog.save_filter_state`` to detect the call
    * dispatch a close event
    * verify ``save_filter_state`` was called once
    """
    window = MainWindow()
    qtbot.addWidget(window)
    save_filter_state = mocker.patch.object(SettingsDialog, "save_filter_state")
    event = QCloseEvent()

    window.closeEvent(event)

    save_filter_state.assert_called_once()


def test_the_tools_are_searched_for_when_the_window_starts(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Finding the external tools starts with the window and is the discovery's, on a thread of its own (#521).

    **Test steps:**

    * mock the shared discovery's ``start``
    * construct ``MainWindow``
    * verify it was started once
    """
    start = mocker.patch.object(ToolDiscovery, "start")

    window = MainWindow()
    qtbot.addWidget(window)

    start.assert_called_once_with()


def test_close_event_stops_the_search_and_writes_the_tools_settings(mocker: MockerFixture, qtbot: QtBot) -> None:
    """What a search found is written once, with the other at-shutdown saves, never as each tool is found (#521).

    **Test steps:**

    * construct ``MainWindow`` and mock the discovery's ``stop`` and the tools settings' ``save``
    * dispatch a close event
    * verify the search was stopped and the settings saved, once each
    """
    window = MainWindow()
    qtbot.addWidget(window)
    stop = mocker.patch.object(ToolDiscovery, "stop")
    save = mocker.patch.object(ToolsSettings, "save")

    window.closeEvent(QCloseEvent())

    stop.assert_called_once()
    save.assert_called_once()


def test_close_event_accepts_immediately_with_no_dirty_documents(mocker: MockerFixture, qtbot: QtBot) -> None:
    """With no dirty documents, the close proceeds without showing the unsaved-changes dialog.

    **Test steps:**

    * mock ``open_document_models`` to return a clean model
    * mock the dialog class to detect an unwanted construction
    * dispatch a close event
    * verify the event was accepted and the dialog was never shown
    """
    window = MainWindow()
    qtbot.addWidget(window)
    clean_model = mocker.MagicMock(dirty=False)
    mocker.patch.object(window._MainWindow__documents_dock, "open_document_models", return_value=[clean_model])  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dialog_class = mocker.patch(UNSAVED_CHANGES_DIALOG)
    event = QCloseEvent()

    window.closeEvent(event)

    assert event.isAccepted()
    dialog_class.assert_not_called()


def test_close_event_saves_selected_documents_when_accepted(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Accepting the unsaved-changes dialog saves the models it reports as selected, each a job it waits for (#497).

    **Test steps:**

    * mock ``open_document_models`` to return two dirty models, and the save-and-wait
    * mock the dialog to accept and select only one of them
    * dispatch a close event
    * verify the event was accepted and only the selected model was saved
    """
    window = MainWindow()
    qtbot.addWidget(window)
    save_and_wait = mocker.patch.object(PendingSaves, "save_and_wait", return_value=True)
    kept, discarded = mocker.MagicMock(dirty=True), mocker.MagicMock(dirty=True)
    mocker.patch.object(window._MainWindow__documents_dock, "open_document_models", return_value=[kept, discarded])  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dialog = mocker.MagicMock()
    dialog.exec.return_value = QDialog.DialogCode.Accepted
    dialog.selected_models.return_value = [kept]
    mocker.patch(UNSAVED_CHANGES_DIALOG, return_value=dialog)
    event = QCloseEvent()

    window.closeEvent(event)

    assert event.isAccepted()
    save_and_wait.assert_called_once_with(window, kept)


def test_close_event_ignores_the_close_when_dialog_is_canceled(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Canceling the unsaved-changes dialog aborts the app close; nothing is saved.

    **Test steps:**

    * mock ``open_document_models`` to return a dirty model
    * mock the dialog to be rejected (Cancel)
    * dispatch a close event
    * verify the event was ignored and the model was not saved
    """
    window = MainWindow()
    qtbot.addWidget(window)
    save_and_wait = mocker.patch.object(PendingSaves, "save_and_wait", return_value=True)
    dirty_model = mocker.MagicMock(dirty=True)
    mocker.patch.object(window._MainWindow__documents_dock, "open_document_models", return_value=[dirty_model])  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dialog = mocker.MagicMock()
    dialog.exec.return_value = QDialog.DialogCode.Rejected
    mocker.patch(UNSAVED_CHANGES_DIALOG, return_value=dialog)
    event = QCloseEvent()

    window.closeEvent(event)

    assert not event.isAccepted()
    save_and_wait.assert_not_called()


def test_close_event_still_persists_when_a_save_is_left_pending(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A selected save that could not land and is left pending (a transient offline mount, #146, #497) does
    **not** skip the window-state/session persistence -- the worst-case bug #146 closed.

    **Test steps:**

    * stand in one selected dirty model, and mock the save-and-wait to answer it went ahead (left pending)
    * mock the unsaved-changes dialog to accept and select it
    * mock ``MainWindowSettings.save`` to detect that persistence still ran
    * dispatch a close event
    * verify the save was waited for, the close was accepted, and persistence ran
    """
    window = MainWindow()
    qtbot.addWidget(window)
    model = mocker.MagicMock(dirty=True, label="doc.rehu")
    save_and_wait = mocker.patch.object(PendingSaves, "save_and_wait", return_value=True)
    mocker.patch.object(window._MainWindow__documents_dock, "open_document_models", return_value=[model])  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dialog = mocker.MagicMock()
    dialog.exec.return_value = QDialog.DialogCode.Accepted
    dialog.selected_models.return_value = [model]
    mocker.patch(UNSAVED_CHANGES_DIALOG, return_value=dialog)
    save = mocker.patch.object(MainWindowSettings, "save")
    event = QCloseEvent()

    window.closeEvent(event)

    save_and_wait.assert_called_once_with(window, model)
    assert event.isAccepted()
    save.assert_called_once()


def test_close_event_is_aborted_when_a_failing_save_is_canceled(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Canceling a save that could not land aborts the close: the window stays open, its edits and session intact,
    and persistence does not run (#146, #497).

    **Test steps:**

    * stand in one selected dirty model, and mock the save-and-wait to answer canceled
    * mock the unsaved-changes dialog to accept and select it
    * mock ``MainWindowSettings.save`` to detect whether persistence ran
    * dispatch a close event
    * verify the save was waited for, the close was ignored and persistence never ran
    """
    window = MainWindow()
    qtbot.addWidget(window)
    model = mocker.MagicMock(dirty=True, label="doc.rehu")
    save_and_wait = mocker.patch.object(PendingSaves, "save_and_wait", return_value=False)
    mocker.patch.object(window._MainWindow__documents_dock, "open_document_models", return_value=[model])  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dialog = mocker.MagicMock()
    dialog.exec.return_value = QDialog.DialogCode.Accepted
    dialog.selected_models.return_value = [model]
    mocker.patch(UNSAVED_CHANGES_DIALOG, return_value=dialog)
    save = mocker.patch.object(MainWindowSettings, "save")
    event = QCloseEvent()

    window.closeEvent(event)

    save_and_wait.assert_called_once_with(window, model)
    assert not event.isAccepted()
    save.assert_not_called()


# region tray tests (#205)


def test_no_tray_icon_by_default(qtbot: QtBot) -> None:
    """With tray mode off (the default), a fresh window builds no `TrayIcon`.

    **Test steps:**

    * construct a real ``MainWindow``
    * verify no tray icon was built
    """
    window = MainWindow()
    qtbot.addWidget(window)

    assert window._MainWindow__tray_icon is None  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def test_tray_icon_built_at_startup_when_already_enabled(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A window built while tray mode is already on (and a tray is available) starts with its icon
    already in place, without waiting for the setting to change.

    **Test steps:**

    * mock tray availability as ``True`` and enable tray mode before constructing the window
    * verify a `TrayIcon` was built
    """
    mocker.patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=True)
    shared_tray_settings().enabled = True

    window = MainWindow()
    qtbot.addWidget(window)

    assert isinstance(window._MainWindow__tray_icon, TrayIcon)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def test_a_redundant_enabled_notification_does_not_rebuild_an_existing_tray_icon(
    mocker: MockerFixture, qtbot: QtBot
) -> None:
    """The build guard is idempotent: an already-enabled icon is left exactly as it is, not replaced.

    ``SimpleProperty`` only notifies on an actual value change, so this shouldn't fire from a real
    setting toggle -- but the handler itself makes no such assumption, and this pins that it doesn't
    need to.

    **Test steps:**

    * build a window with tray mode already on (an icon exists)
    * call the handler again with ``enabled=True``
    * verify the same `TrayIcon` instance is still there, untouched
    """
    mocker.patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=True)
    shared_tray_settings().enabled = True
    window = MainWindow()
    qtbot.addWidget(window)
    icon = window._MainWindow__tray_icon  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    window._MainWindow__on_tray_enabled_changed(True)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    assert window._MainWindow__tray_icon is icon  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def test_tray_icon_not_built_when_enabled_but_no_tray_is_available(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Tray mode turned on with no system tray available (bare Linux sessions, chiefly) refuses to
    engage: no `TrayIcon` is built at all.

    **Test steps:**

    * mock tray availability as ``False`` and enable tray mode before constructing the window
    * verify no `TrayIcon` was built
    """
    mocker.patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=False)
    shared_tray_settings().enabled = True

    window = MainWindow()
    qtbot.addWidget(window)

    assert window._MainWindow__tray_icon is None  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def test_tray_icon_created_live_when_the_setting_turns_on(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Turning tray mode on after the window already exists builds the icon immediately -- not just
    on the next launch, the same immediacy `MarkdownRenderingSettings` gives an open viewer.

    **Test steps:**

    * mock tray availability as ``True``
    * construct the window with tray mode off
    * turn tray mode on via the shared settings
    * verify a `TrayIcon` now exists
    """
    mocker.patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=True)
    window = MainWindow()
    qtbot.addWidget(window)
    assert window._MainWindow__tray_icon is None  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    shared_tray_settings().enabled = True

    assert isinstance(window._MainWindow__tray_icon, TrayIcon)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def test_tray_icon_torn_down_live_when_the_setting_turns_off(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Turning tray mode back off tears the icon down immediately.

    **Test steps:**

    * mock tray availability as ``True`` and enable tray mode before constructing the window
    * turn tray mode off via the shared settings
    * verify no `TrayIcon` remains
    """
    mocker.patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=True)
    shared_tray_settings().enabled = True
    window = MainWindow()
    qtbot.addWidget(window)
    assert window._MainWindow__tray_icon is not None  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    shared_tray_settings().enabled = False

    assert window._MainWindow__tray_icon is None  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def test_close_event_hides_to_tray_instead_of_closing(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A plain window close (titlebar/Alt+F4 -- not ``File`` > ``Quit`` or the tray menu's own
    ``Quit``) hides the window to tray instead of running the guarded close, while tray mode is on.

    **Test steps:**

    * mock tray availability as ``True`` and enable tray mode before constructing the window
    * dispatch a close event directly (not through :meth:`MainWindow.request_quit`)
    * verify the event was ignored, the window was hidden, and nothing was persisted
    """
    mocker.patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=True)
    shared_tray_settings().enabled = True
    window = MainWindow()
    qtbot.addWidget(window)
    hide = mocker.patch.object(window, "hide")
    save = mocker.patch.object(MainWindowSettings, "save")
    event = QCloseEvent()

    window.closeEvent(event)

    assert not event.isAccepted()
    hide.assert_called_once_with()
    save.assert_not_called()


def test_close_event_quits_normally_when_no_tray_is_available(mocker: MockerFixture, qtbot: QtBot) -> None:
    """With tray mode on but no system tray available, closing still quits -- tray mode refuses to
    engage rather than leaving an unquittable app.

    **Test steps:**

    * mock tray availability as ``False`` and enable tray mode before constructing the window
    * mock ``open_document_models`` to return no dirty documents
    * dispatch a close event
    * verify the event was accepted (not hidden-to-tray)
    """
    mocker.patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=False)
    shared_tray_settings().enabled = True
    window = MainWindow()
    qtbot.addWidget(window)
    mocker.patch.object(window._MainWindow__documents_dock, "open_document_models", return_value=[])  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    event = QCloseEvent()

    window.closeEvent(event)

    assert event.isAccepted()


def test_request_quit_bypasses_tray_and_runs_the_guarded_close(mocker: MockerFixture, qtbot: QtBot) -> None:
    """``request_quit`` (``File`` > ``Quit``, or the tray menu's own ``Quit``) overrides tray mode's
    close-to-tray routing: the same guarded close a plain window close runs still runs, so
    persistence still happens.

    **Test steps:**

    * mock tray availability as ``True`` and enable tray mode before constructing the window
    * mock ``open_document_models`` to return no dirty documents, and ``QApplication.quit`` so the
      accepted close's explicit quit never reaches the test session's real application
    * call ``request_quit``
    * verify persistence ran (standing in for "the guarded close ran, not the tray hide")
    """
    mocker.patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=True)
    shared_tray_settings().enabled = True
    window = MainWindow()
    qtbot.addWidget(window)
    mocker.patch.object(window._MainWindow__documents_dock, "open_document_models", return_value=[])  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    mocker.patch.object(QApplication, "quit")
    save = mocker.patch.object(MainWindowSettings, "save")

    window.request_quit()

    save.assert_called_once()


def test_an_accepted_quit_tears_down_the_tray_and_quits_the_application(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A quit accepted while the tray icon exists ends with the icon torn down and an **explicit**
    ``QApplication.quit()`` -- a window hidden to tray is no longer a visible primary window, so
    closing it never fires Qt's own last-window-closed quit, and Quit from the tray menu would
    otherwise leave ``exec()`` running forever (#205).

    **Test steps:**

    * mock tray availability as ``True`` and enable tray mode before constructing the window
    * mock ``open_document_models`` to return no dirty documents, and spy on ``QApplication.quit``
    * call ``request_quit``
    * verify the tray icon is gone and the application was told to quit
    """
    mocker.patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=True)
    shared_tray_settings().enabled = True
    window = MainWindow()
    qtbot.addWidget(window)
    mocker.patch.object(window._MainWindow__documents_dock, "open_document_models", return_value=[])  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    quit_call = mocker.patch.object(QApplication, "quit")

    window.request_quit()

    assert window._MainWindow__tray_icon is None  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    quit_call.assert_called_once()


def test_quitting_from_the_tray_with_a_dirty_document_runs_the_save_prompt(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Quitting via ``request_quit`` (the tray menu's Quit) with a dirty document runs the same
    batch save prompt a window close does -- hiding to tray postpones the close guard, it never
    passes it (#205). A refusal leaves the window, its edits, and the tray icon exactly as they
    were, with nothing persisted.

    **Test steps:**

    * mock tray availability as ``True`` and enable tray mode before constructing the window
    * mock ``open_document_models`` to return a dirty model, and the dialog to be rejected (Cancel)
    * call ``request_quit``
    * verify the dialog was shown, nothing was persisted, and the tray icon survived
    """
    mocker.patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=True)
    shared_tray_settings().enabled = True
    window = MainWindow()
    qtbot.addWidget(window)
    dirty_model = mocker.MagicMock(dirty=True)
    mocker.patch.object(window._MainWindow__documents_dock, "open_document_models", return_value=[dirty_model])  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dialog = mocker.MagicMock()
    dialog.exec.return_value = QDialog.DialogCode.Rejected
    dialog_class = mocker.patch(UNSAVED_CHANGES_DIALOG, return_value=dialog)
    save = mocker.patch.object(MainWindowSettings, "save")

    window.request_quit()

    dialog_class.assert_called_once()
    save.assert_not_called()
    assert window._MainWindow__tray_icon is not None  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def float_open_settings_dock(window: MainWindow) -> Any:
    """Tear the Settings dock out into a floating window of its own, open, and return that container.

    Stands in for the user dragging it out, which is the only way any of these docks floats since #307
    -- none of them is placed that way. The behavior under test is about a floating dock window rather
    than about Settings; this is simply the dock whose content is cheapest to build.
    ``addDockWidgetFloating`` reopens the closed dock it moves
    ([[appendices.qt-ads#auto-hide-abandoned-float]]), so no toggle is needed; the container is read
    back through the dock rather than assumed, so a caller fails loudly rather than asserting on ``None``.

    :param window: the window whose Settings dock to float.
    :returns: the floating container now holding it.
    """
    dock_manager = window._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dock = main_dock(window, SETTINGS_DIALOG_OBJECT_NAME)
    dock_manager.addDockWidgetFloating(dock)
    container = dock.floatingDockContainer()
    assert container is not None, "the Settings dock was expected to float out (#307)"
    return container


def test_hide_to_tray_hides_a_floating_dock_with_the_window(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Hiding to tray takes every floating dock window with it: a floating dock is its own
    top-level window, so it does not follow a plain ``hide()`` and would otherwise sit on screen
    with nothing behind it (#205).

    **Test steps:**

    * mock tray availability as ``True`` and enable tray mode before constructing the window
    * float the Settings dock out into a window of its own
    * call ``hide_to_tray``
    * verify the window and the floating dock are both hidden
    """
    mocker.patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=True)
    shared_tray_settings().enabled = True
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    container = float_open_settings_dock(window)
    assert container.isVisible()

    window.hide_to_tray()

    assert window.isHidden()
    assert container.isVisible() is False


def test_hide_to_tray_leaves_the_dock_logically_open(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A dock hidden with the window stays *open* as far as it is concerned -- hidden, not
    closed -- so what gets persisted on a quit from the tray is the user's own choice rather than
    the tray's bookkeeping (#205).

    **Test steps:**

    * mock tray availability as ``True`` and enable tray mode before constructing the window
    * float the Settings dock out, then hide to tray
    * verify it still reports itself open
    """
    mocker.patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=True)
    shared_tray_settings().enabled = True
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    float_open_settings_dock(window)
    dock_manager = window._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    window.hide_to_tray()

    dock = dock_manager.findDockWidget(SETTINGS_DIALOG_OBJECT_NAME)
    assert dock is not None
    assert dock.isClosed() is False


def test_showing_from_the_tray_brings_back_the_dock_hidden_with_the_window(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A floating dock that was on screen when the window went to the tray comes back with it (#205).

    **Test steps:**

    * mock tray availability as ``True`` and enable tray mode before constructing the window
    * float the Settings dock out, hide to tray, then show again
    * verify the window and the floating dock are both back on screen
    """
    mocker.patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=True)
    shared_tray_settings().enabled = True
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    container = float_open_settings_dock(window)
    window.hide_to_tray()

    window.raise_and_activate()

    assert window.isVisible()
    assert container.isVisible()


def test_showing_from_the_tray_leaves_a_closed_dock_closed(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Only what was actually on screen comes back: a dock the user had closed before hiding is
    not opened by returning from the tray (#205).

    **Test steps:**

    * mock tray availability as ``True`` and enable tray mode before constructing the window
    * leave the Settings dock closed, hide to tray, then show again
    * verify it is still closed
    """
    mocker.patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=True)
    shared_tray_settings().enabled = True
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    dock_manager = window._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dock = dock_manager.findDockWidget(SETTINGS_DIALOG_OBJECT_NAME)
    assert dock is not None
    dock.toggleView(False)

    window.hide_to_tray()
    window.raise_and_activate()

    assert dock.isClosed() is True


def test_close_to_tray_hides_a_floating_dock_too(mocker: MockerFixture, qtbot: QtBot) -> None:
    """The window's own close button routes through the same hide, so closing to tray takes the
    floating docks with it -- not only the tray menu's Hide (#205).

    **Test steps:**

    * mock tray availability as ``True`` and enable tray mode before constructing the window
    * float the Settings dock out into a window of its own
    * dispatch a close event (the titlebar close, not an explicit quit)
    * verify the close was ignored and the floating dock went away with the window
    """
    mocker.patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=True)
    shared_tray_settings().enabled = True
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    container = float_open_settings_dock(window)
    event = QCloseEvent()

    window.closeEvent(event)

    assert not event.isAccepted()
    assert window.isHidden()
    assert container.isVisible() is False


@mark.usefixtures("real_settings_pages")
def test_the_tray_setting_lives_on_the_local_node_page(qtbot: QtBot) -> None:
    """The tray checkbox is a block on the Local Node page rather than a category of its own (#205), and the page
    exists on every platform, so the setting is reachable from all of them.

    Asserted by title and by the checkbox's object name. The title is read off the tree row, since a page carries
    none of its own (#277).

    **Test steps:**

    * construct a real ``MainWindow``
    * find the page registered under the title "Local Node"
    * verify it holds the tray checkbox
    """
    window = MainWindow()
    qtbot.addWidget(window)

    settings_dialog = window._MainWindow__settings_dialog  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    model = settings_dialog._SettingsDialog__model  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    rows = [model.item(row) for row in range(model.rowCount())]
    local_node = [item.data(PAGE_ROLE) for item in rows if item.data(TITLE_ROLE) == "Local Node"]

    assert len(local_node) == 1, "every platform registers exactly one Local Node page"
    assert local_node[0].findChild(QCheckBox, "enabled_check_box") is not None


# endregion


def test_restore_session_on_startup_delegates_to_the_documents_dock(mocker: MockerFixture, qtbot: QtBot) -> None:
    """The loaded session is handed to ``DocumentsDock.restore_session`` (#21, #66) with the paths that are
    to be restored with the window (#464) -- ``DocumentsDock`` alone decides how to recreate each dock/tab and
    when each document's file is actually read; see its own test suite for that behavior.

    **Test steps:**

    * mock ``DocumentsDock.restore_session``
    * construct ``MainWindow`` with a session that has nothing open
    * verify it was called once, with the window's own loaded session and no path to restore or to hold
    """
    restore_session = mocker.patch("rehuco_agent.main_window.DocumentsDock.restore_session")

    window = MainWindow()
    qtbot.addWidget(window)

    session = window._MainWindow__session  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    restore_session.assert_called_once_with(session, set(), set())


def test_restore_documents_off_skips_reopening_the_saved_session(
    mocker: MockerFixture, qtbot: QtBot, tmp_path: Path
) -> None:
    """Turning off the Session page's documents toggle (#65, #408) starts with no documents open, even
    though the previous session still has an open item saved underneath -- while the open ``.rehuco``
    still comes back, since that is the other toggle's business.

    **Test steps:**

    * seed ``DocumentSessionSettings.load`` to report one open item, and ``RehucoSettings.load`` one open file
    * seed ``SessionRestoreSettings.load`` to report both document toggles off (#464)
    * mock ``DocumentsDock.restore_session`` and ``RootCatalog.open_rehuco``
    * construct ``MainWindow``
    * verify ``restore_session`` was never called, and ``open_rehuco`` was
    """
    open_path = Path("open.rehu").resolve()
    rehuco_file = tmp_path / "home.rehuco"
    rehuco_file.touch()

    def fake_session_load(self: DocumentSessionSettings, path: object = None) -> None:
        del path
        self.items[open_path] = DocumentSessionSettings.Item(open=True, state=b"state-bytes")  # pylint: disable=unsupported-assignment-operation

    def fake_rehuco_load(self: RehucoSettings, settings: object) -> None:
        del settings
        self.current_path = rehuco_file

    def fake_restore_settings_load(self: SessionRestoreSettings, settings: object) -> None:
        del settings
        self.restore_local_documents = False
        self.restore_remote_documents = False
        self.restore_root_catalog = True

    mocker.patch.object(DocumentSessionSettings, "load", fake_session_load)
    mocker.patch.object(RehucoSettings, "load", fake_rehuco_load)
    mocker.patch.object(SessionRestoreSettings, "load", fake_restore_settings_load)
    restore_session = mocker.patch("rehuco_agent.main_window.DocumentsDock.restore_session")
    open_rehuco = mocker.patch("rehuco_agent.main_window.RootCatalog.open_rehuco", return_value=True)

    window = MainWindow()
    qtbot.addWidget(window)

    restore_session.assert_not_called()
    open_rehuco.assert_called_once_with(rehuco_file)


def test_close_event_snapshots_open_documents_into_the_session(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Closing the app snapshots every open document's dock layout into the session and saves it.

    **Test steps:**

    * construct ``MainWindow`` with one (clean) open document widget
    * dispatch a close event
    * verify the session gained an entry for that document's path, marked open with its saved
      state, and ``DocumentSessionSettings.save`` was called
    """
    window = MainWindow()
    qtbot.addWidget(window)
    path = Path("a.rehu").resolve()
    widget = mocker.MagicMock()
    widget.model = mocker.MagicMock(path=path, dirty=False)
    widget.save_state.return_value = b"snapshot"
    widget.capture_maximized.return_value = None
    mocker.patch.object(
        window._MainWindow__documents_dock,  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
        "open_document_widgets",
        return_value=[widget],
    )
    mocker.patch.object(
        window._MainWindow__documents_dock,  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
        "open_document_models",
        return_value=[widget.model],
    )
    save = mocker.patch.object(DocumentSessionSettings, "save")
    event = QCloseEvent()

    window.closeEvent(event)

    session = window._MainWindow__session  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert session.items[path] == DocumentSessionSettings.Item(open=True, state=b"snapshot")
    save.assert_called_once()


def test_close_event_marks_a_no_longer_open_document_as_closed(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A document the session remembers as open, but that isn't open anymore, is marked closed.

    **Test steps:**

    * seed the session with an item marked open, matching no currently-open document
    * dispatch a close event with no documents open
    * verify the item is now marked closed, its prior state preserved
    """
    window = MainWindow()
    qtbot.addWidget(window)
    stale_path = Path("stale.rehu").resolve()
    session = window._MainWindow__session  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    session.items[stale_path] = DocumentSessionSettings.Item(  # pylint: disable=unsupported-assignment-operation
        open=True, state=b"old"
    )
    docs_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    mocker.patch.object(docs_dock, "open_document_widgets", return_value=[])
    mocker.patch.object(docs_dock, "open_document_models", return_value=[])
    mocker.patch.object(DocumentSessionSettings, "save")
    event = QCloseEvent()

    window.closeEvent(event)

    item = session.items[stale_path]
    assert item.open is False  # pylint: disable=no-member
    assert item.state == b"old"  # pylint: disable=no-member


def test_close_event_skips_a_document_with_no_path_when_snapshotting(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A document widget with no path yet is skipped when snapshotting, not crashed on.

    **Test steps:**

    * dispatch a close event with one open widget reporting ``model.path is None``
    * verify the session gains no entry for it, and save still happens
    """
    window = MainWindow()
    qtbot.addWidget(window)
    widget = mocker.MagicMock()
    widget.model = mocker.MagicMock(path=None, dirty=False)
    docs_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    mocker.patch.object(docs_dock, "open_document_widgets", return_value=[widget])
    mocker.patch.object(docs_dock, "open_document_models", return_value=[widget.model])
    save = mocker.patch.object(DocumentSessionSettings, "save")
    event = QCloseEvent()

    window.closeEvent(event)

    session = window._MainWindow__session  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert not session.items
    save.assert_called_once()


def test_close_event_skips_a_never_saved_document_when_snapshotting(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A brand-new document bound to a path but never written to disk is not snapshotted (#175).

    Restoring it would reopen via the load path and materialize a locked ``MISSING`` stub for a file
    that never existed, resurrecting edits the user discarded at the close guard (#147 semantics).

    **Test steps:**

    * dispatch a close event with one open widget reporting a path but ``model.saved_on_disk is False``
      (dirty, as a never-saved draft always is -- ``discard_unsaved_changes_on_close`` dismisses the
      close guard so the dispatch doesn't block on its modal)
    * verify the session gains no entry for it, and save still happens
    """
    discard_unsaved_changes_on_close(mocker)
    window = MainWindow()
    qtbot.addWidget(window)
    path = Path("never-saved.rehu").resolve()
    widget = mocker.MagicMock()
    widget.model = mocker.MagicMock(path=path, dirty=True, saved_on_disk=False)
    docs_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    mocker.patch.object(docs_dock, "open_document_widgets", return_value=[widget])
    mocker.patch.object(docs_dock, "open_document_models", return_value=[widget.model])
    save = mocker.patch.object(DocumentSessionSettings, "save")
    event = QCloseEvent()

    window.closeEvent(event)

    session = window._MainWindow__session  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert not session.items
    save.assert_called_once()


def test_restores_window_geometry_when_previously_saved(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Previously-saved window geometry is restored on construction.

    **Test steps:**

    * seed ``MainWindowSettings.load`` to report saved geometry bytes
    * mock ``restoreGeometry`` to detect the call
    * construct ``MainWindow``
    * verify ``restoreGeometry`` was called with those bytes
    """

    def fake_load(self: MainWindowSettings, path: object = None) -> None:
        del path
        self.geometry = b"geometry-bytes"

    mocker.patch.object(MainWindowSettings, "load", fake_load)
    restore_geometry = mocker.patch.object(MainWindow, "restoreGeometry")

    window = MainWindow()
    qtbot.addWidget(window)

    restore_geometry.assert_called_once_with(QByteArray(b"geometry-bytes"))


def test_skips_restoring_geometry_when_nothing_was_saved(mocker: MockerFixture, qtbot: QtBot) -> None:
    """With no previously-saved geometry, construction doesn't call ``restoreGeometry`` at all.

    **Test steps:**

    * mock ``restoreGeometry`` to detect an unwanted call
    * construct ``MainWindow`` (the default mocked settings report no saved geometry)
    * verify ``restoreGeometry`` was never called
    """
    restore_geometry = mocker.patch.object(MainWindow, "restoreGeometry")

    window = MainWindow()
    qtbot.addWidget(window)

    restore_geometry.assert_not_called()


def test_close_event_saves_the_window_geometry(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Closing the app saves the window's current geometry.

    **Test steps:**

    * mock ``saveGeometry`` to return known bytes
    * dispatch a close event
    * verify ``MainWindowSettings.save`` was called with those bytes recorded on the instance
    """
    window = MainWindow()
    qtbot.addWidget(window)
    mocker.patch.object(window, "saveGeometry", return_value=QByteArray(b"new-geometry"))
    save = mocker.patch.object(MainWindowSettings, "save")
    event = QCloseEvent()

    window.closeEvent(event)

    window_settings = window._MainWindow__window_settings  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert window_settings.geometry == b"new-geometry"
    save.assert_called_once()


def test_close_event_saves_the_outer_layout(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Closing the app saves the outer dock manager's own layout (#47, #102).

    **Test steps:**

    * construct ``MainWindow``
    * mock ``MainWindowSettings.save`` to detect the call
    * dispatch a close event
    * verify the recorded outer layout is a tree naming the Documents and Settings docks
    """
    window = MainWindow()
    qtbot.addWidget(window)
    save = mocker.patch.object(MainWindowSettings, "save")
    event = QCloseEvent()

    window.closeEvent(event)

    window_settings = window._MainWindow__window_settings  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert window_settings.outer_layout is not None
    names = {entry["name"] for entry in layout_entries(window_settings.outer_layout)}
    assert {DOCUMENTS_DOCK_OBJECT_NAME, SETTINGS_DIALOG_OBJECT_NAME} <= names
    save.assert_called_once()


def test_close_event_saves_an_open_settings_dock_as_open(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A Settings dock left open at close reopens open on the next launch (#307).

    The deliberate behavior change: "Restore on start" used to let the user leave it open now and
    still have it stay shut next time, and a plain dock does not draw that distinction -- open at
    close is open at start, the same deal Documents, Log and Tasks already offer. Pinned here because
    it is the capability that release spent, and a silent regression back to closed would look like a
    bug rather than the trade.

    **Test steps:**

    * construct a window, open its Settings dock, and dispatch a close event
    * construct a second window seeded (via a mocked ``load``) with the saved outer dock state
    * verify the second window's Settings dock came back open
    """
    first = MainWindow()
    qtbot.addWidget(first)
    dock_manager = first._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    settings_dock = dock_manager.findDockWidget(SETTINGS_DIALOG_OBJECT_NAME)
    assert settings_dock is not None
    settings_dock.toggleView(True)

    first.closeEvent(QCloseEvent())

    window_settings = first._MainWindow__window_settings  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    saved_state = window_settings.outer_layout

    def fake_load(self: MainWindowSettings, path: object = None) -> None:
        del path
        self.outer_layout = saved_state

    mocker.patch.object(MainWindowSettings, "load", fake_load)

    second = MainWindow()
    qtbot.addWidget(second)
    second_dock_manager = second._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    second_settings_dock = second_dock_manager.findDockWidget(SETTINGS_DIALOG_OBJECT_NAME)

    assert second_settings_dock is not None
    assert second_settings_dock.isClosed() is False


def test_a_floating_closed_settings_dock_restores_floating_and_closed(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A Settings dock the user floated out and then closed comes back exactly so: closed, in a
    floating container that is rebuilt but not shown, and it opens floating when asked (#307).

    Floated by hand because since #307 nothing else floats it. A docked-and-closed round trip would prove nothing here:
    the dock is *built* closed, so that assertion passes on a window whose restore never ran.

    **Test steps:**

    * float one window's Settings dock out, close it, and capture the layout it saves
    * seed ``MainWindowSettings.load`` with that layout and construct a second window
    * verify the dock is closed, its container exists and is hidden, and opening it floats
    """
    first = MainWindow()
    qtbot.addWidget(first)
    float_open_settings_dock(first)
    main_dock(first, SETTINGS_DIALOG_OBJECT_NAME).toggleView(False)

    first._MainWindow__save_window_state()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    window_settings = first._MainWindow__window_settings  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    saved_state = window_settings.outer_layout

    def fake_load(self: MainWindowSettings, path: object = None) -> None:
        del path
        self.outer_layout = saved_state

    mocker.patch.object(MainWindowSettings, "load", fake_load)

    second = MainWindow()
    qtbot.addWidget(second)
    restored = main_dock(second, SETTINGS_DIALOG_OBJECT_NAME)

    assert restored.isClosed()
    container = restored.floatingDockContainer()
    assert container is not None
    assert container.isVisible() is False
    restored.toggleView(True)
    assert restored.isFloating()


def test_close_event_saves_the_toolbars_state(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Closing the app saves the toolbar's own layout (the ``action_bar`` area).

    **Test steps:**

    * construct ``MainWindow``
    * mock ``MainWindowSettings.save`` to detect the call
    * dispatch a close event
    * verify the recorded toolbars state is real, non-empty ``QMainWindow`` state
    """
    window = MainWindow()
    qtbot.addWidget(window)
    save = mocker.patch.object(MainWindowSettings, "save")
    event = QCloseEvent()

    window.closeEvent(event)

    window_settings = window._MainWindow__window_settings  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert window_settings.toolbars_state != b""
    save.assert_called_once()


def test_closing_the_window_writes_the_window_and_session_files(
    mocker: MockerFixture, qtbot: QtBot, state_files: MemoryStateFiles
) -> None:
    """Closing the app leaves ``main-window.json`` and the user's session file at the paths their settings name
    (#404, #483, #798), with the geometry the window had and a window state a fresh load reads back.

    **Test steps:**

    * construct ``MainWindow`` and make ``saveGeometry`` answer known bytes
    * dispatch a close event, with no settings stand-in
    * verify both files were written at the paths the settings name (beside the preview's layouts file), each
      stamped with its version
    * verify the window file holds the geometry, and a fresh ``MainWindowSettings`` reads it back with the layouts
    """
    window = MainWindow()
    qtbot.addWidget(window)
    mocker.patch.object(window, "saveGeometry", return_value=QByteArray(b"new-geometry"))
    state_files.files.clear()

    window.closeEvent(QCloseEvent())

    session_path = SessionKey(None, shared_identity_settings().current_username).path
    assert {main_window_state_path(), session_path} <= set(state_files.files)
    window_file = json.loads(state_files.files[main_window_state_path()])
    session_file = json.loads(state_files.files[session_path])
    assert window_file["version"] == WINDOW_VERSION
    assert session_file["version"] == SESSION_VERSION
    assert base64.b64decode(window_file["geometry"]) == b"new-geometry"
    restored = MainWindowSettings()
    restored.load()
    assert restored.geometry == b"new-geometry"
    assert restored.outer_layout is not None
    assert restored.toolbars_state != b""


def test_toolbars_state_round_trips_the_action_bar_area(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Moving the action bar to a different toolbar area survives a save/restore round trip.

    **Test steps:**

    * construct a window, move its action bar to the bottom area, then capture the real toolbars
      state it saves
    * construct a second window seeded (via a mocked ``load``) with that saved state
    * verify the second window's action bar is also in the bottom area
    """
    first = MainWindow()
    qtbot.addWidget(first)
    first_ui = first._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    first.addToolBar(Qt.ToolBarArea.BottomToolBarArea, first_ui.action_bar)

    first._MainWindow__save_window_state()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    window_settings = first._MainWindow__window_settings  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    saved_state = window_settings.toolbars_state

    def fake_load(self: MainWindowSettings, path: object = None) -> None:
        del path
        self.toolbars_state = saved_state

    mocker.patch.object(MainWindowSettings, "load", fake_load)

    second = MainWindow()
    qtbot.addWidget(second)
    second_ui = second._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    assert second.toolBarArea(second_ui.action_bar) == Qt.ToolBarArea.BottomToolBarArea


def test_close_event_records_the_focused_document(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Closing the app records the currently-focused document's path into the session.

    **Test steps:**

    * mock ``focused_document_path`` to report a path
    * dispatch a close event
    * verify the session's ``focused_document`` was set to it
    """
    window = MainWindow()
    qtbot.addWidget(window)
    path = Path("focused.rehu").resolve()
    docs_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    mocker.patch.object(docs_dock, "focused_document_path", return_value=path)
    mocker.patch.object(DocumentSessionSettings, "save")
    event = QCloseEvent()

    window.closeEvent(event)

    session = window._MainWindow__session  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert session.focused_path == path


# region the preview dock (#39)


def serve_tutorials(mocker: MockerFixture) -> None:
    """Have every ``.rehu`` read as the same tutorial.

    :param mocker: pytest-mock fixture.
    """
    mocker.patch.object(
        Path, "read_text", return_value='{"format_version": 1, "type": "Tutorial", "sources": [{"title": "Foo"}]}'
    )


def preview_dock_of(window: MainWindow) -> QtAds.CDockWidget:
    """The Documents dock's preview dock, reached through its private map by design.

    :param window: the main window.
    :returns: the preview's dock.
    """
    docs_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    preview = docs_dock.preview_document_widget()
    docks = docs_dock._DocumentsDock__document_docks  # pylint: disable=protected-access
    return next(dock for dock, widget in docks.items() if widget is preview)


def test_a_preview_joins_recents_only_once_promoted(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A document shown in the preview is not a file the reader opened, until they keep it.

    **Test steps:**

    * show a document in the preview: verify ``Open recents`` is empty
    * double-click the preview's title: verify the document is now the newest recent entry
    """
    window = MainWindow()
    qtbot.addWidget(window)
    serve_tutorials(mocker)
    path = Path("a", "info.rehu").resolve()
    recent_files = window._MainWindow__recent_files  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    window.show_in_preview(path)
    assert recent_files.newest_first() == []

    tab_label(preview_dock_of(window)).doubleClicked.emit()
    assert recent_files.newest_first() == [path]


def test_a_promoted_preview_that_failed_to_load_stays_out_of_recents(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A promoted preview whose file could not be read is no more a file opened than any other failed open.

    **Test steps:**

    * show a missing document in the preview and double-click its title
    * verify ``Open recents`` stays empty
    """
    window = MainWindow()
    qtbot.addWidget(window)
    mocker.patch.object(Path, "read_text", side_effect=FileNotFoundError)

    window.show_in_preview(Path("missing", "info.rehu").resolve())
    tab_label(preview_dock_of(window)).doubleClicked.emit()

    recent_files = window._MainWindow__recent_files  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert recent_files.newest_first() == []


def test_a_promotion_carrying_anything_else_records_nothing(qtbot: QtBot) -> None:
    """The promotion relay is object-typed; anything but a key is ignored -- a string or a bare path, which no in-tree
    emitter sends, and ``None``, which a document with no location sends.

    **Test steps:**

    * emit ``preview_promoted`` with a string, a path and ``None``
    * verify ``Open recents`` stays empty
    """
    window = MainWindow()
    qtbot.addWidget(window)
    docs_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    docs_dock.preview_promoted.emit("a.rehu")
    docs_dock.preview_promoted.emit(Path("a.rehu").resolve())
    docs_dock.preview_promoted.emit(None)

    recent_files = window._MainWindow__recent_files  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert recent_files.newest_first() == []


def test_the_session_leaves_the_preview_out(mocker: MockerFixture, qtbot: QtBot) -> None:
    """The preview is transient: the session keeps the documents open in ordinary docks, not the preview, and
    does not remember the preview as the focused one.

    **Test steps:**

    * open one document, then show another in the preview (now the focused one)
    * dispatch a close event
    * verify the session holds only the opened document, and no focused path
    """
    window = MainWindow()
    qtbot.addWidget(window)
    serve_tutorials(mocker)
    mocker.patch.object(DocumentSessionSettings, "save")
    opened = Path("a", "info.rehu").resolve()
    previewed = Path("b", "info.rehu").resolve()
    window.open_file(opened)
    window.show_in_preview(previewed)

    window.closeEvent(QCloseEvent())

    session = window._MainWindow__session  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert list(session.items) == [opened]
    assert session.focused_path is None


def test_close_event_writes_the_preview_layouts(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Closing the app writes each type's preview layout (#39).

    **Test steps:**

    * spy on the Documents dock's ``save_preview_layouts``
    * dispatch a close event
    * verify it was called once
    """
    window = MainWindow()
    qtbot.addWidget(window)
    docs_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    save_preview_layouts = mocker.patch.object(docs_dock, "save_preview_layouts")
    mocker.patch.object(DocumentSessionSettings, "save")

    window.closeEvent(QCloseEvent())

    save_preview_layouts.assert_called_once()


SETTLE_MS: Final = 20
"""A selection settle short enough to wait out in a test; the real one is ``SELECTION_SETTLE_MS``."""


def selecting_window(mocker: MockerFixture, monkeypatch: MonkeyPatch, qtbot: QtBot) -> MainWindow:
    """A window whose catalog resolves every key under one root, over documents that all read as the same tutorial,
    with a short selection settle.

    :param mocker: pytest-mock fixture.
    :param monkeypatch: pytest monkeypatch fixture.
    :param qtbot: pytest-qt fixture.
    :returns: the window.
    """
    monkeypatch.setattr(selection_preview, "SELECTION_SETTLE_MS", SETTLE_MS)
    serve_tutorials(mocker)
    window = MainWindow()
    qtbot.addWidget(window)
    catalog = window._MainWindow__root_catalog  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    mocker.patch.object(
        catalog, "resource_key", side_effect=lambda _root_id, relative: ResourceKey(SELECTED_ROOT / relative)
    )
    return window


SELECTED_ROOT: Final = Path("selected-root").resolve()
SELECTED_KEY: Final = (uuid4(), "a/info.rehu")
OTHER_SELECTED_KEY: Final = (uuid4(), "b/info.rehu")


def drive_from(window: MainWindow, dock: Any) -> None:
    """Make an outer dock the one the reader is in, as clicking inside it does.

    :param window: the window.
    :param dock: the outer dock.
    """
    window._MainWindow__focus_tracker.set_current_dock(dock)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def previewed_path(window: MainWindow) -> Path | None:
    """The path the Documents preview shows, or ``None`` while there is no preview.

    :param window: the window.
    :returns: the path.
    """
    docs_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    widget = docs_dock.preview_document_widget()
    return None if widget is None else widget.model.path


def test_a_selection_in_the_browsers_shows_in_the_preview_once_it_settles(
    mocker: MockerFixture, monkeypatch: MonkeyPatch, qtbot: QtBot
) -> None:
    """A browser's selected resource is shown in the preview, and the next one replaces it in place.

    **Test steps:**

    * make the Browsers dock the one the reader is in and announce a selection from it
    * verify nothing at once, then the resource shown in the preview once it settles, with nothing in recents
    * announce another: verify the preview shows that one, in the same single dock
    """
    window = selecting_window(mocker, monkeypatch, qtbot)
    browsers = open_catalog_stand_in(window)
    drive_from(window, browsers_dock_widget(window))

    browsers.resource_selected.emit(SELECTED_KEY)
    assert previewed_path(window) is None
    qtbot.waitUntil(lambda: previewed_path(window) == SELECTED_ROOT / "a/info.rehu")
    browsers.resource_selected.emit(OTHER_SELECTED_KEY)
    qtbot.waitUntil(lambda: previewed_path(window) == SELECTED_ROOT / "b/info.rehu")

    docs_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert len(docs_dock.open_document_widgets()) == 1
    assert window._MainWindow__recent_files.newest_first() == []  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def test_a_selection_in_the_roots_view_shows_in_the_preview(
    mocker: MockerFixture, monkeypatch: MonkeyPatch, qtbot: QtBot
) -> None:
    """The Roots view's selected record is shown the same way.

    **Test steps:**

    * make the Root Catalog dock the one the reader is in and announce a record from it
    * verify the preview shows it once it settles
    """
    window = selecting_window(mocker, monkeypatch, qtbot)
    drive_from(window, rehuco_dock_widget(window))

    roots_panel(window).record_selected.emit(SELECTED_KEY)

    qtbot.waitUntil(lambda: previewed_path(window) == SELECTED_ROOT / "a/info.rehu")


def auto_preview_entry(window: MainWindow) -> QAction:
    """The ``Root Catalog`` menu's *Automatically preview the current rehu* toggle (#457).

    :param window: the window.
    :returns: the action.
    """
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    return next(action for action in ui.rehuco_menu.actions() if "preview the current rehu" in action.text())


def test_the_roots_view_stops_driving_the_preview_while_automatic_preview_is_off(
    mocker: MockerFixture, monkeypatch: MonkeyPatch, qtbot: QtBot
) -> None:
    """Off, a selection in the Roots view -- and one still waiting to settle -- leaves the preview where it is, while
    the table browsers go on driving it (#457).

    **Test steps:**

    * switch automatic preview off, and announce a record from the Roots view with that dock current
    * verify nothing is previewed after the settle
    * announce a selection from the Browsers dock, now current, and verify it is previewed
    """
    window = selecting_window(mocker, monkeypatch, qtbot)
    browsers = open_catalog_stand_in(window)
    auto_preview_entry(window).setChecked(False)

    drive_from(window, rehuco_dock_widget(window))
    roots_panel(window).record_selected.emit(SELECTED_KEY)
    qtbot.wait(SETTLE_MS * 6)
    assert previewed_path(window) is None

    drive_from(window, browsers_dock_widget(window))
    browsers.resource_selected.emit(SELECTED_KEY)
    qtbot.waitUntil(lambda: previewed_path(window) == SELECTED_ROOT / "a/info.rehu")


def test_the_automatic_preview_toggle_and_the_shared_setting_are_one_choice(
    mocker: MockerFixture, monkeypatch: MonkeyPatch, qtbot: QtBot
) -> None:
    """The menu's click writes the setting and persists it; a change of the setting from anywhere else -- the settings
    page's Apply -- moves the menu without writing it again, and turning it on shows the current record at once.

    **Test steps:**

    * click the entry off, and verify the setting is off and was saved
    * turn the setting on from outside, with the Roots panel's reselect watched
    * verify the entry is checked again, nothing was saved by the follow, and the current record was asked for
    * turn the setting off from outside and verify the entry follows without a reselect
    """
    window = selecting_window(mocker, monkeypatch, qtbot)
    settings = shared_root_catalog_settings()
    entry = auto_preview_entry(window)
    assert entry.isCheckable()
    assert entry.isChecked()
    saved = mocker.patch.object(settings, "save")
    reselect = mocker.patch.object(roots_panel(window), "reselect")

    entry.setChecked(False)
    assert settings.auto_preview is False
    saved.assert_called_once()

    settings.auto_preview = True
    assert entry.isChecked()
    saved.assert_called_once()
    reselect.assert_called_once()

    settings.auto_preview = False
    assert not entry.isChecked()
    reselect.assert_called_once()


def test_only_the_view_the_reader_is_in_drives_the_preview(
    mocker: MockerFixture, monkeypatch: MonkeyPatch, qtbot: QtBot
) -> None:
    """Of the two catalog views, only the one the reader was last in drives the preview: a selection moving in the
    other is not a request. Any other dock becoming current -- the Documents dock, the Log -- changes nothing.

    **Test steps:**

    * with the Root Catalog dock current, announce a selection from the Browsers dock
    * with the Browsers dock current, announce one from the Roots view
    * wait out the settle and verify nothing was previewed
    * make the Documents dock current and announce one from the Browsers dock: verify it is previewed
    """
    window = selecting_window(mocker, monkeypatch, qtbot)
    browsers = open_catalog_stand_in(window)
    docs_dock_widget = window._MainWindow__documents_dock_widget  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    drive_from(window, rehuco_dock_widget(window))
    browsers.resource_selected.emit(SELECTED_KEY)
    drive_from(window, browsers_dock_widget(window))
    roots_panel(window).record_selected.emit(SELECTED_KEY)
    qtbot.wait(SETTLE_MS * 6)
    assert previewed_path(window) is None

    drive_from(window, docs_dock_widget)
    browsers.resource_selected.emit(SELECTED_KEY)
    qtbot.waitUntil(lambda: previewed_path(window) == SELECTED_ROOT / "a/info.rehu")


def test_selecting_nothing_leaves_the_preview_as_it_is(
    mocker: MockerFixture, monkeypatch: MonkeyPatch, qtbot: QtBot
) -> None:
    """No row, several rows, or a table a scan reset: the preview keeps what it shows, and a selection still waiting
    is called off.

    **Test steps:**

    * preview a resource, then announce nothing
    * announce another resource and then nothing before it settles
    * verify the first is still shown
    """
    window = selecting_window(mocker, monkeypatch, qtbot)
    browsers = open_catalog_stand_in(window)
    drive_from(window, browsers_dock_widget(window))
    browsers.resource_selected.emit(SELECTED_KEY)
    qtbot.waitUntil(lambda: previewed_path(window) == SELECTED_ROOT / "a/info.rehu")

    browsers.resource_selected.emit(None)
    browsers.resource_selected.emit(OTHER_SELECTED_KEY)
    browsers.resource_selected.emit(None)
    qtbot.wait(SETTLE_MS * 6)

    assert previewed_path(window) == SELECTED_ROOT / "a/info.rehu"


def test_a_selected_resource_that_is_open_is_focused_not_previewed(
    mocker: MockerFixture, monkeypatch: MonkeyPatch, qtbot: QtBot
) -> None:
    """A document open as a normal one is focused where it is; the preview stays out of it.

    **Test steps:**

    * open a document normally, then announce a selection of it
    * verify it is the focused document and there is no preview
    """
    window = selecting_window(mocker, monkeypatch, qtbot)
    browsers = open_catalog_stand_in(window)
    drive_from(window, browsers_dock_widget(window))
    window.open_file(SELECTED_ROOT / "a/info.rehu")
    docs_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    opened = docs_dock.focused_document_widget()

    browsers.resource_selected.emit(SELECTED_KEY)
    qtbot.wait(SETTLE_MS * 6)

    assert previewed_path(window) is None
    assert docs_dock.open_document_widgets() == [opened]


def test_double_clicking_what_the_preview_shows_keeps_it_as_a_normal_document(
    mocker: MockerFixture, monkeypatch: MonkeyPatch, qtbot: QtBot
) -> None:
    """The double-click's ordinary open promotes the preview showing that document instead of opening it twice, and
    the file is recorded in ``Open recents`` once, by the open.

    **Test steps:**

    * preview a resource, then open it through the ordinary route
    * verify one dock, no preview, and the path recorded once
    """
    window = selecting_window(mocker, monkeypatch, qtbot)
    browsers = open_catalog_stand_in(window)
    drive_from(window, browsers_dock_widget(window))
    browsers.resource_selected.emit(SELECTED_KEY)
    qtbot.waitUntil(lambda: previewed_path(window) == SELECTED_ROOT / "a/info.rehu")

    window.open_file(SELECTED_ROOT / "a/info.rehu")

    docs_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert previewed_path(window) is None
    assert len(docs_dock.open_document_widgets()) == 1
    assert window._MainWindow__recent_files.newest_first() == [SELECTED_ROOT / "a/info.rehu"]  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def test_a_selection_does_not_bring_the_documents_dock_forward(
    mocker: MockerFixture, monkeypatch: MonkeyPatch, qtbot: QtBot
) -> None:
    """The Documents dock can be a tab behind the dock being selected in, and fronting it would take that away: only a
    Documents dock the reader has closed is opened -- and opening it leaves the selection with the view it came from.

    **Test steps:**

    * spy on the window's reveal of the Documents dock, and preview a resource with the dock open
    * close the dock and preview another
    * verify the dock was left alone the first time and revealed the second
    * select the first again: verify the preview follows it
    """
    window = selecting_window(mocker, monkeypatch, qtbot)
    browsers = open_catalog_stand_in(window)
    drive_from(window, browsers_dock_widget(window))
    reveal = mocker.spy(window, "_MainWindow__reveal_documents_dock")

    browsers.resource_selected.emit(SELECTED_KEY)
    qtbot.waitUntil(lambda: previewed_path(window) == SELECTED_ROOT / "a/info.rehu")
    reveal.assert_not_called()

    window._MainWindow__documents_dock_widget.toggleView(False)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    browsers.resource_selected.emit(OTHER_SELECTED_KEY)
    qtbot.waitUntil(lambda: previewed_path(window) == SELECTED_ROOT / "b/info.rehu")

    reveal.assert_called_once()
    browsers.resource_selected.emit(SELECTED_KEY)
    qtbot.waitUntil(lambda: previewed_path(window) == SELECTED_ROOT / "a/info.rehu")


def test_a_selected_local_resource_is_previewed_by_the_key_its_resolved_path_has(
    mocker: MockerFixture, qtbot: QtBot
) -> None:
    """A root's folder as the catalog lists it may be spelled otherwise than the path an open resolves to, so a local
    selection is re-keyed from its resolved path -- the same key an open of that file would reach.

    **Test steps:**

    * mock the Documents dock's preview
    * show a key's selection in the preview
    * verify the preview got the resolved path's key
    """
    window = MainWindow()
    qtbot.addWidget(window)
    docs_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    show_in_preview = mocker.patch.object(docs_dock, "show_in_preview")
    selected = Path.cwd() / "fake" / "selected.rehu"

    window._MainWindow__show_selection_in_preview(ResourceKey(selected))  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    show_in_preview.assert_called_once_with(ResourceKey(selected.resolve()))


# endregion


def test_raise_and_activate_shows_a_normal_window(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A visible, non-minimized window is shown (not restored), raised, and activated.

    Forces ``sys.platform`` to a non-Windows value so this runs identically on every CI leg,
    without touching the real Windows-only foreground helper.

    **Test steps:**

    * force ``sys.platform`` to ``"linux"`` and mock show/showNormal/raise_/activateWindow
    * call ``raise_and_activate``
    * verify ``show`` (not ``showNormal``) was called, plus ``raise_``/``activateWindow``
    """
    mocker.patch("rehuco_agent.main_window.sys.platform", "linux")
    window = MainWindow()
    qtbot.addWidget(window)
    show = mocker.patch.object(window, "show")
    show_normal = mocker.patch.object(window, "showNormal")
    raise_ = mocker.patch.object(window, "raise_")
    activate = mocker.patch.object(window, "activateWindow")

    window.raise_and_activate()

    show.assert_called_once_with()
    show_normal.assert_not_called()
    raise_.assert_called_once_with()
    activate.assert_called_once_with()


def test_raise_and_activate_restores_a_minimized_window(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Off Windows, a minimized window is restored by clearing its minimized state alone, so a maximize
    survives -- not via ``showNormal()``, which un-maximizes (#489).

    **Test steps:**

    * force ``sys.platform`` to ``"linux"``, mark the window minimized and maximized
    * call ``raise_and_activate``
    * verify the window state set keeps the maximize and drops the minimize, ``show`` was called, and
      ``showNormal`` was not
    """
    mocker.patch("rehuco_agent.main_window.sys.platform", "linux")
    window = MainWindow()
    qtbot.addWidget(window)
    mocker.patch.object(window, "isMinimized", return_value=True)
    states = Qt.WindowState
    mocker.patch.object(window, "windowState", return_value=states.WindowMinimized | states.WindowMaximized)
    set_window_state = mocker.patch.object(window, "setWindowState")
    show_normal = mocker.patch.object(window, "showNormal")
    show = mocker.patch.object(window, "show")

    window.raise_and_activate()

    set_window_state.assert_called_once_with(states.WindowMaximized)
    show.assert_called_once_with()
    show_normal.assert_not_called()


def test_raise_and_activate_forces_foreground_on_windows(mocker: MockerFixture, qtbot: QtBot) -> None:
    """On Windows, the process-input-attach foreground helper is invoked with this window.

    Builds the window *before* faking ``sys.platform`` -- ``MainWindow.__init__`` has its own,
    unrelated ``sys.platform == "win32"`` check (``__register_settings_pages``, #47) that would
    otherwise also see the faked value and genuinely try to import the Windows-only
    ``rehuco_agent.registration_windows`` (-> ``winreg``) on whatever OS actually runs this test,
    crashing on macOS/Linux CI instead of being about ``raise_and_activate`` at all.

    **Test steps:**

    * build the window with the real platform still in effect
    * force ``sys.platform`` to ``"win32"`` and mock the Windows-only helpers (the show-at-once pair
      too, #308, so the faked platform never reaches ``ctypes.windll`` off Windows)
    * call ``raise_and_activate``
    * verify the foreground helper was called with this window
    """
    window = MainWindow()
    qtbot.addWidget(window)
    mocker.patch.object(window, "show")
    mocker.patch.object(window, "raise_")
    mocker.patch.object(window, "activateWindow")

    mocker.patch("rehuco_agent.main_window.sys.platform", "win32")
    mocker.patch("borco_pyside.platforms.windows.window_transitions.open_transition_disabled")
    mocker.patch("borco_pyside.platforms.windows.window_painting.paint_now")
    force_foreground = mocker.patch("borco_pyside.platforms.windows.window_activation.force_foreground")

    window.raise_and_activate()

    force_foreground.assert_called_once_with(window)


def test_raise_and_activate_leaves_a_minimized_window_to_the_windows_helper(
    mocker: MockerFixture, qtbot: QtBot
) -> None:
    """On Windows a minimized window is restored natively, in the show itself, not with ``showNormal()``.

    ``showNormal()`` there is ``SW_SHOWNORMAL``, which drops a maximize or a snap to half the screen along
    with the minimize; ``restore_if_minimized`` is the ``SW_RESTORE`` that keeps it. It runs with the
    show, before the floating docks are put back and inside the show-at-once wrapper (#308), rather than
    being left to ``force_foreground`` at the end. Built before faking ``sys.platform``, for the reason
    ``test_raise_and_activate_forces_foreground_on_windows`` gives.

    **Test steps:**

    * build the window with the real platform still in effect, and mark it minimized
    * force ``sys.platform`` to ``"win32"`` and mock the Windows-only helpers, recording the order of the
      restore against the docks' shows and the foreground helper
    * call ``raise_and_activate`` with one floating dock put away
    * verify ``show`` then ``restore_if_minimized`` ran (not ``showNormal``), before the dock's show and
      the foreground helper
    """
    window = MainWindow()
    qtbot.addWidget(window)
    mocker.patch.object(window, "isMinimized", return_value=True)
    show_normal = mocker.patch.object(window, "showNormal")
    mocker.patch.object(window, "raise_")
    mocker.patch.object(window, "activateWindow")
    container = mocker.MagicMock()
    window._MainWindow__floating_docks_hidden_with_window.append(container)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    order: list[str] = []
    mocker.patch.object(window, "show", side_effect=lambda: order.append("show"))
    container.show.side_effect = lambda: order.append("dock")
    mocker.patch("rehuco_agent.main_window.sys.platform", "win32")
    mocker.patch("borco_pyside.platforms.windows.window_transitions.open_transition_disabled")
    mocker.patch("borco_pyside.platforms.windows.window_painting.paint_now")
    restore = mocker.patch(
        "borco_pyside.platforms.windows.window_activation.restore_if_minimized",
        side_effect=lambda w: order.append("restore"),
    )
    mocker.patch(
        "borco_pyside.platforms.windows.window_activation.force_foreground",
        side_effect=lambda w: order.append("foreground"),
    )

    window.raise_and_activate()

    show_normal.assert_not_called()
    restore.assert_called_once_with(window)
    assert order == ["show", "restore", "dock", "foreground"]


def test_raise_and_activate_skips_the_windows_helper_elsewhere(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Off Windows, the platform-specific foreground helper is never invoked.

    **Test steps:**

    * force ``sys.platform`` to ``"linux"`` and mock the Windows-only helper
    * call ``raise_and_activate``
    * verify the helper was never called
    """
    mocker.patch("rehuco_agent.main_window.sys.platform", "linux")
    force_foreground = mocker.patch("borco_pyside.platforms.windows.window_activation.force_foreground")
    window = MainWindow()
    qtbot.addWidget(window)
    mocker.patch.object(window, "show")
    mocker.patch.object(window, "raise_")
    mocker.patch.object(window, "activateWindow")

    window.raise_and_activate()

    force_foreground.assert_not_called()


def test_docks_menu_lists_open_documents_alphabetically_by_title(
    dock_entries: Callable[[MainWindow], list[Any]], mocker: MockerFixture, qtbot: QtBot
) -> None:
    """The ``File`` menu lists every open document, sorted alphabetically (case-insensitively) by title (#61).

    **Test steps:**
    * construct ``MainWindow`` and stand in three open documents with titles out of order/case
    * populate the docks menu
    * verify each entry's title label reads back in alphabetical order
    """
    window = MainWindow()
    qtbot.addWidget(window)
    widgets = [
        mocker.MagicMock(model=mocker.MagicMock(label=label, path=Path(f"/{label}/info.rehu"), dirty=False))
        for label in ("Charlie", "alpha", "Bravo")
    ]
    for widget in widgets:
        widget.save_state.return_value = b"snapshot"  # keeps teardown's implicit close() from choking on a MagicMock
        widget.capture_maximized.return_value = None
    mocker.patch.object(window._MainWindow__documents_dock, "open_document_widgets", return_value=widgets)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    window._MainWindow__add_open_documents(window._MainWindow__ui.file_menu)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    dynamic_actions = dock_entries(window)
    titles = [action.defaultWidget().displayed_title() for action in dynamic_actions]
    assert titles == ["alpha", "Bravo", "Charlie"]


def test_docks_menu_shows_a_disabled_placeholder_when_nothing_is_open(
    dock_entries: Callable[[MainWindow], list[Any]], qtbot: QtBot
) -> None:
    """With no documents open, the ``File`` menu shows a single disabled placeholder entry.

    **Test steps:**
    * construct ``MainWindow`` with nothing open
    * populate the docks menu
    * verify exactly one, disabled action is present
    """
    window = MainWindow()
    qtbot.addWidget(window)

    window._MainWindow__add_open_documents(window._MainWindow__ui.file_menu)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    dynamic_actions = dock_entries(window)
    assert len(dynamic_actions) == 1
    assert not dynamic_actions[0].isEnabled()


def test_docks_menu_repopulates_on_every_show(
    dock_entries: Callable[[MainWindow], list[Any]], mocker: MockerFixture, qtbot: QtBot
) -> None:
    """The docks menu is rebuilt fresh every time it's about to show, not just once.

    **Test steps:**
    * construct ``MainWindow`` with one open document and populate the menu once
    * stand in a second open document and emit the menu's ``aboutToShow`` again
    * verify the menu now reflects both documents
    """
    window = MainWindow()
    qtbot.addWidget(window)
    menu = window._MainWindow__ui.file_menu  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    first_widget = mocker.MagicMock(model=mocker.MagicMock(label="First", path=Path("/first/info.rehu"), dirty=False))
    first_widget.save_state.return_value = b"snapshot"  # keeps teardown's implicit close() from choking on a MagicMock
    first_widget.capture_maximized.return_value = None
    mocker.patch.object(
        window._MainWindow__documents_dock,  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
        "open_document_widgets",
        return_value=[first_widget],
    )
    menu.aboutToShow.emit()
    assert len(dock_entries(window)) == 1

    second_widget = mocker.MagicMock(
        model=mocker.MagicMock(label="Second", path=Path("/second/info.rehu"), dirty=False)
    )
    second_widget.save_state.return_value = b"snapshot"
    second_widget.capture_maximized.return_value = None
    mocker.patch.object(
        window._MainWindow__documents_dock,  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
        "open_document_widgets",
        return_value=[first_widget, second_widget],
    )
    menu.aboutToShow.emit()

    assert len(dock_entries(window)) == 2


def test_docks_menu_entry_triggering_focuses_that_document(
    dock_entries: Callable[[MainWindow], list[Any]], mocker: MockerFixture, qtbot: QtBot
) -> None:
    """Selecting a document's entry in the ``File`` menu focuses/raises its dock (#61).

    **Test steps:**
    * construct ``MainWindow`` and stand in one open document
    * populate the docks menu and trigger its single entry
    * verify ``DocumentsDock.focus_document`` was called with that document's widget
    """
    window = MainWindow()
    qtbot.addWidget(window)
    widget = mocker.MagicMock(model=mocker.MagicMock(label="Solo", path=Path("/solo/info.rehu"), dirty=False))
    widget.save_state.return_value = b"snapshot"  # keeps teardown's implicit close() from choking on a MagicMock
    widget.capture_maximized.return_value = None
    documents_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    mocker.patch.object(documents_dock, "open_document_widgets", return_value=[widget])
    focus_document = mocker.patch.object(documents_dock, "focus_document")

    window._MainWindow__add_open_documents(window._MainWindow__ui.file_menu)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dock_entries(window)[0].trigger()

    focus_document.assert_called_once_with(widget)


def test_docks_menu_marks_the_focused_documents_entry_with_a_checkmark(
    dock_entries: Callable[[MainWindow], list[Any]], mocker: MockerFixture, qtbot: QtBot
) -> None:
    """Only the currently focused document's entry draws the style's checkmark (#79); it is drawn in
    the menu's own check column rather than written into the title, so the title is unaffected.

    **Test steps:**

    * construct ``MainWindow`` and stand in two open documents
    * stand in one of them as the focused widget
    * populate the docks menu
    * verify only the focused document's entry is checked, and no title gained a marker
    """
    window = MainWindow()
    qtbot.addWidget(window)
    documents_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    focused_widget = mocker.MagicMock(
        model=mocker.MagicMock(label="Focused", path=Path("/focused/info.rehu"), dirty=False)
    )
    other_widget = mocker.MagicMock(model=mocker.MagicMock(label="Other", path=Path("/other/info.rehu"), dirty=False))
    for widget in (focused_widget, other_widget):
        widget.save_state.return_value = b"snapshot"  # keeps teardown's implicit close() from choking on a MagicMock
        widget.capture_maximized.return_value = None
    mocker.patch.object(documents_dock, "open_document_widgets", return_value=[focused_widget, other_widget])
    mocker.patch.object(documents_dock, "focused_document_widget", return_value=focused_widget)

    window._MainWindow__add_open_documents(window._MainWindow__ui.file_menu)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    entries = [action.defaultWidget() for action in dock_entries(window)]
    assert {entry.displayed_title(): entry.checked for entry in entries} == {"Focused": True, "Other": False}


def test_docks_menu_marks_a_dirty_documents_entry_with_the_dirty_marker(
    dock_entries: Callable[[MainWindow], list[Any]], mocker: MockerFixture, qtbot: QtBot
) -> None:
    """Only a dirty open document's entry draws the unsaved-changes marker -- the same one its own
    tab title carries, placed in the menu's icon column rather than in the title text (#79).

    **Test steps:**

    * construct ``MainWindow`` and stand in a dirty and a clean open document
    * populate the docks menu
    * verify only the dirty document's entry is marked, and no title text was altered
    """
    # the dirty stand-in below would otherwise pop a real modal close guard at teardown
    discard_unsaved_changes_on_close(mocker)
    window = MainWindow()
    qtbot.addWidget(window)
    dirty_widget = mocker.MagicMock(model=mocker.MagicMock(label="Dirty", path=Path("/dirty/info.rehu"), dirty=True))
    clean_widget = mocker.MagicMock(model=mocker.MagicMock(label="Clean", path=Path("/clean/info.rehu"), dirty=False))
    for widget in (dirty_widget, clean_widget):
        widget.save_state.return_value = b"snapshot"  # keeps teardown's implicit close() from choking on a MagicMock
        widget.capture_maximized.return_value = None
    documents_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    mocker.patch.object(documents_dock, "open_document_widgets", return_value=[dirty_widget, clean_widget])

    window._MainWindow__add_open_documents(window._MainWindow__ui.file_menu)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    entries = [action.defaultWidget() for action in dock_entries(window)]
    assert {entry.displayed_title(): entry.dirty for entry in entries} == {"Dirty": True, "Clean": False}


def test_close_actions_are_grouped_below_close_in_the_file_menu(qtbot: QtBot) -> None:
    """``Close Missing Files`` and ``Close All`` sit right below ``Close`` in ``File``, in that
    order, and precede ``Save all`` (#96, #247, moved from ``File`` by #402).

    **Test steps:**

    * construct ``MainWindow``
    * read ``File``'s actions in order
    * verify Close, Close Missing Files and Close All are adjacent, in that order, before Save all
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    actions = ui.file_menu.actions()

    assert actions.index(ui.close_action) + 1 == actions.index(ui.close_missing_action)
    assert actions.index(ui.close_missing_action) + 1 == actions.index(ui.close_all_action)
    assert actions.index(ui.close_all_action) < actions.index(ui.save_all_action)


def test_close_all_action_shortcut_is_ctrl_shift_w(qtbot: QtBot) -> None:
    """``Close All`` (``File``, #247) carries ``Ctrl+Shift+W``.

    **Test steps:**

    * construct ``MainWindow``
    * verify ``close_all_action``'s shortcut
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    assert ui.close_all_action.shortcut() == QKeySequence("Ctrl+Shift+W")


def test_close_all_action_is_enabled_iff_a_document_is_open(mocker: MockerFixture, qtbot: QtBot) -> None:
    """``Close All`` (``File``) is enabled iff any document is open
    (#96), resynced fresh right before ``File`` shows -- the same laziness its old home in ``View``
    already relied on.

    **Test steps:**

    * construct ``MainWindow`` with nothing open and show ``File``
    * verify Close All is disabled
    * stand in one open document and show ``File`` again
    * verify Close All is now enabled
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    documents_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    mocker.patch.object(documents_dock, "open_document_widgets", return_value=[])

    ui.file_menu.aboutToShow.emit()
    assert not ui.close_all_action.isEnabled()

    widget = mocker.MagicMock(model=mocker.MagicMock(label="Solo", path=Path("/solo/info.rehu"), dirty=False))
    widget.save_state.return_value = b"snapshot"  # keeps teardown's implicit close() from choking on a MagicMock
    widget.capture_maximized.return_value = None
    mocker.patch.object(documents_dock, "open_document_widgets", return_value=[widget])

    ui.file_menu.aboutToShow.emit()
    assert ui.close_all_action.isEnabled()


def test_close_missing_files_action_is_enabled_iff_a_document_is_missing(mocker: MockerFixture, qtbot: QtBot) -> None:
    """``Close Missing Files`` (``File``) is enabled iff
    ``DocumentsDock.has_missing_documents`` reports a missing document (#93, #96).

    **Test steps:**

    * construct ``MainWindow``, stand in no missing documents, and show ``File``
    * verify Close Missing Files is disabled
    * stand in a missing document and show ``File`` again
    * verify Close Missing Files is now enabled
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    documents_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    mocker.patch.object(documents_dock, "has_missing_documents", return_value=False)

    ui.file_menu.aboutToShow.emit()
    assert not ui.close_missing_action.isEnabled()

    mocker.patch.object(documents_dock, "has_missing_documents", return_value=True)

    ui.file_menu.aboutToShow.emit()
    assert ui.close_missing_action.isEnabled()


def test_close_all_action_triggering_delegates_to_the_documents_dock(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Triggering ``Close All`` delegates straight to ``DocumentsDock.close_all`` (#96).

    **Test steps:**

    * construct ``MainWindow``
    * mock ``DocumentsDock.close_all``
    * trigger ``close_all_action``
    * verify it was called
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    documents_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    close_all = mocker.patch.object(documents_dock, "close_all")
    ui.close_all_action.setEnabled(True)  # a disabled action's trigger() is a no-op; a document is open in practice

    ui.close_all_action.trigger()

    close_all.assert_called_once_with()


def test_close_missing_files_action_triggering_delegates_to_the_documents_dock(
    mocker: MockerFixture, qtbot: QtBot
) -> None:
    """Triggering ``Close Missing Files`` delegates straight to ``DocumentsDock.close_missing`` (#96).

    **Test steps:**

    * construct ``MainWindow``
    * mock ``DocumentsDock.close_missing``
    * trigger ``close_missing_action``
    * verify it was called
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    documents_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    close_missing = mocker.patch.object(documents_dock, "close_missing")
    ui.close_missing_action.setEnabled(True)  # a disabled action's trigger() is a no-op; a document would be missing

    ui.close_missing_action.trigger()

    close_missing.assert_called_once_with()


# region the documents dock (#268)


def documents_dock_widget(window: MainWindow) -> Any:
    """Find the documents area's own dock on the outer manager (#268).

    :param window: the window to read.
    :returns: the dock.
    """
    dock_manager = window._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    return dock_manager.findDockWidget(DOCUMENTS_DOCK_OBJECT_NAME)


def test_installs_a_documents_dock_and_no_central_widget(qtbot: QtBot) -> None:
    """The documents area is an ordinary dock on the outer manager, and the manager has no central
    widget at all (#268).

    The area used to be ``CDockManager.setCentralWidget``'s permanent, tabless dock -- the one surface
    the user could not put away. Both halves are asserted here, because the point is not that a
    Documents dock exists but that it is a *peer* of Log and Tasks rather than the fixture they split
    off from.

    **Test steps:**

    * construct a real ``MainWindow``
    * find the outer dock manager's registered dock named :data:`DOCUMENTS_DOCK_OBJECT_NAME`
    * verify it exists, is placed, and hosts the window's ``DocumentsDock``
    * verify no central-widget dock is registered alongside it
    """
    window = MainWindow()
    qtbot.addWidget(window)
    dock_manager = window._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    documents_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    dock = documents_dock_widget(window)

    assert dock is not None
    assert dock.dockAreaWidget() is not None
    assert dock.widget() is documents_dock
    assert set(dock_manager.dockWidgetsMap()) == {
        DOCUMENTS_DOCK_OBJECT_NAME,
        REHUCO_DOCK_OBJECT_NAME,
        BROWSERS_DOCK_OBJECT_NAME,
        BOOKMARKS_DOCK_OBJECT_NAME,
        LOG_DOCK_OBJECT_NAME,
        TASK_QUEUE_DOCK_OBJECT_NAME,
        SETTINGS_DIALOG_OBJECT_NAME,
    }


def test_the_documents_dock_starts_open_and_closable(qtbot: QtBot) -> None:
    """Unlike the Log and Tasks pair, the Documents dock starts **open** -- the documents area is what
    the window is for -- and it is closable, which is what made #268 worth doing (#268).

    **Test steps:**

    * construct a real ``MainWindow`` with nothing persisted
    * verify the dock is open and its toggle checked
    * verify it carries the closable feature
    """
    window = MainWindow()
    qtbot.addWidget(window)

    dock = documents_dock_widget(window)

    assert not dock.isClosed()
    assert dock.toggleViewAction().isChecked()
    dock.toggleView(False)
    assert dock.isClosed()


def test_the_documents_dock_toggle_leads_the_app_dock_toggles_on_the_action_bar(qtbot: QtBot) -> None:
    """The three app-dock toggles lead the action bar, ahead of the theme action, in the order
    Documents, Log, Tasks (#268 added the first one ahead of #200's and #202's; #311 moved the group
    to the top).

    **Test steps:**

    * construct a real ``MainWindow``
    * read the action bar's actions in order
    * verify all three precede theme, documents before log before tasks, and settings stays last
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dock_manager = window._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    settings_dock = dock_manager.findDockWidget(SETTINGS_DIALOG_OBJECT_NAME)

    actions = ui.action_bar.actions()
    documents_toggle = documents_dock_widget(window).toggleViewAction()
    log_toggle = log_dock(window).toggleViewAction()

    assert actions.index(documents_toggle) < actions.index(log_toggle)
    assert actions.index(log_toggle) < actions.index(ui.theme_action)
    assert actions.index(ui.theme_action) < actions.index(settings_dock.toggleViewAction())


def test_the_documents_dock_toggle_carries_a_themed_icon(qtbot: QtBot) -> None:
    """The toggle is themed from the documents icon, so it follows a theme switch like the Log and
    Tasks buttons beside it (#268).

    **Test steps:**

    * construct a real ``MainWindow``
    * verify the documents dock's toggle action carries an icon
    """
    window = MainWindow()
    qtbot.addWidget(window)

    assert not documents_dock_widget(window).toggleViewAction().icon().isNull()


def test_the_documents_dock_toggle_leads_the_app_docks_in_the_view_menu(qtbot: QtBot) -> None:
    """``View`` lists ``documents_action`` after the theme entries and before ``log_action`` (#268).

    A companion, not the dock's own ``toggleViewAction()``, for the same reason the other two are --
    see ``__setup_docking_system``'s companion-wiring comment.

    **Test steps:**

    * construct a real ``MainWindow`` and rebuild the dynamic tail as ``aboutToShow`` would
    * verify ``documents_action`` is in the menu, after the theme entries and before ``log_action``
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    window._MainWindow__add_open_documents(ui.file_menu)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    actions = ui.view_menu.actions()
    theme_titles = {"&Default", "&Light", "Dar&k"}

    assert ui.documents_action in actions
    last_theme = max(actions.index(action) for action in actions if action.text() in theme_titles)
    assert last_theme < actions.index(ui.documents_action) < actions.index(ui.log_action)


def test_the_view_menu_toggle_shows_and_hides_the_documents_dock(qtbot: QtBot) -> None:
    """Triggering the View menu's documents entry closes the (open-by-default) dock; triggering it
    again reopens it (#268).

    The entry is ``documents_action``, the companion -- its ``triggered`` is wired straight to the
    dock's real toggle action by ``ActionIconThemeHandler``, so this pins that the companion actually
    drives visibility, not merely that it sits in the right place.

    **Test steps:**

    * construct a real ``MainWindow`` and find ``documents_action`` in the View menu
    * trigger it and verify the dock closed
    * trigger it again and verify the dock reopened
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    toggle = ui.documents_action
    assert toggle in ui.view_menu.actions()

    toggle.trigger()
    assert documents_dock_widget(window).isClosed()

    toggle.trigger()
    assert not documents_dock_widget(window).isClosed()


@mark.parametrize(
    ("method", "dock_method", "argument"),
    [
        ("open_file", "open_document", "a.rehu"),
        ("open_folder", "open_folder", "a_folder"),
        ("open_archive", "open_archive", "a.zip"),
    ],
)
def test_every_open_funnel_reopens_a_closed_documents_dock(
    method: str, dock_method: str, argument: str, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """Opening anything shows the Documents dock the user had closed (#268).

    The three funnels are covered together because every outside route -- the ``File`` dialogs,
    ``Open recents``, argv, the shell verbs, a ``QFileOpenEvent`` and the single-instance forward --
    reaches the documents area through one of them.

    **Test steps:**

    * mock the ``DocumentsDock`` method this funnel delegates to (the dock itself stays real)
    * construct a ``MainWindow`` and close its Documents dock
    * call the funnel
    * verify the dock is open again
    """
    mocker.patch(f"rehuco_agent.main_window.DocumentsDock.{dock_method}")
    window = MainWindow()
    qtbot.addWidget(window)
    documents_dock_widget(window).toggleView(False)

    getattr(window, method)(argument)

    assert not documents_dock_widget(window).isClosed()


def test_picking_a_document_from_the_file_menu_reopens_a_closed_documents_dock(
    dock_entries: Callable[[MainWindow], list[Any]], mocker: MockerFixture, qtbot: QtBot
) -> None:
    """The ``File`` menu's open list reveals the Documents dock before focusing the picked
    document (#268) -- otherwise the row the user just clicked would appear to do nothing.

    **Test steps:**

    * construct ``MainWindow``, stand in one open document, and close the Documents dock
    * populate the docks menu and trigger its single entry
    * verify the dock is open again and ``DocumentsDock.focus_document`` was called with the widget
    """
    window = MainWindow()
    qtbot.addWidget(window)
    widget = mocker.MagicMock(model=mocker.MagicMock(label="Solo", path=Path("/solo/info.rehu"), dirty=False))
    widget.save_state.return_value = b"snapshot"  # keeps teardown's implicit close() from choking on a MagicMock
    widget.capture_maximized.return_value = None
    documents_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    mocker.patch.object(documents_dock, "open_document_widgets", return_value=[widget])
    focus_document = mocker.patch.object(documents_dock, "focus_document")
    documents_dock_widget(window).toggleView(False)

    window._MainWindow__add_open_documents(window._MainWindow__ui.file_menu)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dock_entries(window)[0].trigger()

    assert not documents_dock_widget(window).isClosed()
    focus_document.assert_called_once_with(widget)


def test_opening_a_file_raises_a_floating_documents_dock(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A Documents dock torn out into its own window is raised and activated by an open, not merely
    fronted as a tab (#268) -- a floating window behind this one is as invisible as a closed dock.

    The binding exposes only ``QWidget.raise_`` on a dock, not ADS's ``CDockWidget::raise()``, so the
    reveal raises the floating container itself; this pins that it does.

    **Test steps:**

    * construct ``MainWindow``, float its Documents dock, and spy on the container's raise/activate
    * ``open_file`` with a mocked ``DocumentsDock.open_document``
    * verify the container was raised and activated, and the dock is open
    """
    mocker.patch("rehuco_agent.main_window.DocumentsDock.open_document")
    window = MainWindow()
    qtbot.addWidget(window)
    dock_manager = window._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    container = dock_manager.addDockWidgetFloating(documents_dock_widget(window))
    raise_ = mocker.patch.object(container, "raise_")
    activate_window = mocker.patch.object(container, "activateWindow")

    window.open_file("a.rehu")

    raise_.assert_called_once_with()
    activate_window.assert_called_once_with()
    assert not documents_dock_widget(window).isClosed()


def test_opening_a_file_makes_its_document_current_in_the_reopened_dock(qtbot: QtBot) -> None:
    """The reveal is not the whole story: the document opened into the reopened dock is the current
    one, so what was just opened is what is on screen (#268).

    Opens a path that does not exist, which yields a real (locked) document dock
    ([[data-model#write-integrity]]) -- the point here is which dock is current, not what was read.

    **Test steps:**

    * construct a ``MainWindow``, close its Documents dock, and open two missing paths
    * verify the dock is open and the *second* path is the focused document
    """
    window = MainWindow()
    qtbot.addWidget(window)
    documents_dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    documents_dock_widget(window).toggleView(False)

    window.open_file("first_missing.rehu")
    window.open_file("second_missing.rehu")

    assert not documents_dock_widget(window).isClosed()
    assert documents_dock.focused_document_path() == Path("second_missing.rehu").resolve()


def test_restoring_the_session_reveals_the_documents_dock(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Session restore reveals the dock before handing the session to ``DocumentsDock`` (#268, #66).

    Asserted by call order rather than by the end state: ``__init__`` restores the outer layout
    *afterward*, which is what actually decides the dock's visibility on a launch (see the test
    below), so "is it open now" cannot tell the reveal from the restore.

    **Test steps:**

    * record the order in which the reveal and ``DocumentsDock.restore_session`` are called
    * construct a ``MainWindow``
    * verify the session was restored, and the reveal came first
    """
    calls: list[str] = []
    mocker.patch.object(
        MainWindow,
        "_MainWindow__reveal_documents_dock",
        side_effect=lambda: calls.append("reveal"),
    )
    mocker.patch(
        "rehuco_agent.main_window.DocumentsDock.restore_session",
        side_effect=lambda _session, _only, _held: calls.append("restore_session"),
    )

    window = MainWindow()
    qtbot.addWidget(window)

    assert calls == ["reveal", "restore_session"]


def test_the_saved_theme_is_applied_before_the_session_is_restored(mocker: MockerFixture, qtbot: QtBot) -> None:
    """The saved theme is applied before any restored document is built (#304).

    The other order built every restored document's chrome against a palette that was about to be
    replaced, leaving each one to catch up through a ``palette_changed`` round-trip afterward -- the
    fragility that #304's stale toolbar glyphs grew out of. Constructing ``ThemeModel`` is what applies
    the theme, so its ``setColorScheme`` call has to land before ``DocumentsDock.restore_session``.

    **Test steps:**

    * record the order in which ``QStyleHints.setColorScheme`` and ``DocumentsDock.restore_session``
      are called
    * construct a ``MainWindow``
    * verify the session was restored, and the theme was applied first
    """
    calls: list[str] = []
    mocker.patch.object(
        QApplication.styleHints(),
        "setColorScheme",
        side_effect=lambda _scheme: calls.append("theme"),
    )
    mocker.patch(
        "rehuco_agent.main_window.DocumentsDock.restore_session",
        side_effect=lambda _session, _only, _held: calls.append("restore_session"),
    )

    window = MainWindow()
    qtbot.addWidget(window)

    assert "restore_session" in calls
    assert calls.index("theme") < calls.index("restore_session")


def test_a_documents_dock_left_closed_stays_closed_after_a_restart(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A Documents dock closed when the window closed is closed again on the next launch -- it rides
    the outer dock layout like every other dock, and the layout restore has the last word over the
    session's own reveal (#268).

    **Test steps:**

    * construct a window, close its Documents dock, and capture the real window state it saves
    * construct a second window seeded (via a mocked ``load``) with that saved state
    * verify the second window's Documents dock starts closed, unlike the open default
    """
    first = MainWindow()
    qtbot.addWidget(first)
    documents_dock_widget(first).toggleView(False)
    first._MainWindow__save_window_state()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    saved = first._MainWindow__window_settings  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    def fake_load(self: MainWindowSettings, path: object = None) -> None:
        del path
        self.outer_layout = saved.outer_layout

    mocker.patch.object(MainWindowSettings, "load", fake_load)

    second = MainWindow()
    qtbot.addWidget(second)

    assert documents_dock_widget(second).isClosed()


def test_an_unusable_saved_layout_leaves_the_documents_dock_open(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A saved layout that cannot be applied leaves the window's own default standing, Documents dock
    open and placed (#268, #102).

    A layout of another format -- one written by an older build, say -- restores nothing, so the window
    keeps the layout it built rather than anything half-applied.

    **Test steps:**

    * seed ``MainWindowSettings.load`` with a layout of an unknown format
    * construct a ``MainWindow``
    * verify the Documents dock is open and placed in an area
    """

    def fake_load(self: MainWindowSettings, path: object = None) -> None:
        del path
        self.outer_layout = {"format": 0, "main": {"area": [{"name": DOCUMENTS_DOCK_OBJECT_NAME, "closed": True}]}}

    mocker.patch.object(MainWindowSettings, "load", fake_load)

    window = MainWindow()
    qtbot.addWidget(window)

    dock = documents_dock_widget(window)
    assert not dock.isClosed()
    assert dock.dockAreaWidget() is not None


def test_an_unusable_saved_layout_leaves_the_settings_dock_as_built(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A saved layout that cannot be applied leaves the Settings dock exactly where the window put it
    -- a closed tab in the Documents area, in no window of its own (#307).

    The startup path that used to float it as a fallback, and the reason that fallback could go: the
    dock is placed once and never re-placed, so a refused layout costs nothing to recover from and
    builds no `CFloatingDockContainer` for QtAds to leave behind
    ([[appendices.qt-ads#auto-hide-abandoned-float]]).

    **Test steps:**

    * seed ``MainWindowSettings.load`` with a layout of an unknown format
    * construct a ``MainWindow``
    * verify the Settings dock is closed, still tabbed beside Documents, and nothing floats
    """

    def fake_load(self: MainWindowSettings, path: object = None) -> None:
        del path
        self.outer_layout = {"format": 0, "main": {"area": [{"name": DOCUMENTS_DOCK_OBJECT_NAME, "closed": True}]}}

    mocker.patch.object(MainWindowSettings, "load", fake_load)

    window = MainWindow()
    qtbot.addWidget(window)

    dock_manager = window._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    settings_dock = dock_manager.findDockWidget(SETTINGS_DIALOG_OBJECT_NAME)
    assert settings_dock is not None
    assert settings_dock.isClosed()
    assert settings_dock.dockAreaWidget() is documents_dock_widget(window).dockAreaWidget()
    assert window.findChildren(QtAds.CFloatingDockContainer) == []


def splitter_sizes(window: MainWindow) -> list[int]:
    """The heights of the Documents dock's own splitter panes -- Documents first, then each bottom
    dock (#268).

    :param window: the window to read.
    :returns: the pane sizes, in splitter order.
    """
    dock_manager = window._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    return list(dock_manager.splitterSizes(documents_dock_widget(window).dockAreaWidget()))


def shown_with_every_app_dock_open(window: MainWindow) -> None:
    """Show ``window`` and open its Log and Tasks docks, so the three-pane split is real and measurable.

    These tests are the deliberate exception to this module's "never ``.show()`` a ``MainWindow``" rule
    (which is about ``isVisible()`` lying under an unshown ancestor): the seeding under test *only*
    happens on a real show, because a splitter that has never been laid out refuses to be sized. The
    suite runs offscreen, so nothing appears.

    :param window: the window to show.
    """
    window.show()
    log_dock(window).toggleView(True)
    task_queue_dock(window).toggleView(True)


def test_the_first_show_gives_the_documents_dock_the_bulk_of_a_fresh_layout(qtbot: QtBot) -> None:
    """With every app dock open on a fresh layout, the Documents dock keeps most of the height and the
    Log and Tasks docks get a strip each (#268).

    Without this, dropping the central widget made the documents area just another splitter pane sized
    from its content's hint -- and an empty one hints small where a ``LogWidget``'s table hints large,
    so the log ended up with the window and the thing it is a log *of* with a sliver.

    **Test steps:**

    * construct a real ``MainWindow`` with nothing persisted, show it, and open both bottom docks
    * verify the Documents pane is larger than both bottom panes put together
    """
    window = MainWindow()
    qtbot.addWidget(window)

    shown_with_every_app_dock_open(window)

    documents, *bottom = splitter_sizes(window)
    assert len(bottom) == 2
    assert documents > sum(bottom)


def test_a_restored_layout_is_not_reseeded_on_show(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A layout that actually restored keeps its own splitter sizes -- the seed is a default for a
    fresh window, not a policy imposed on a remembered one (#268).

    **Test steps:**

    * show a window with every app dock open, drag the split log-heavy, and capture the state it saves
    * construct a second window seeded (via a mocked ``load``) with that saved state, and show it
    * verify the Documents pane is still the smaller one, not re-seeded to the fresh-layout default
    """
    first = MainWindow()
    qtbot.addWidget(first)
    shown_with_every_app_dock_open(first)
    dock_manager = first._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    total = sum(splitter_sizes(first))
    log_heavy = [total // 8, total // 2, total - total // 8 - total // 2]
    dock_manager.setSplitterSizes(documents_dock_widget(first).dockAreaWidget(), log_heavy)
    first._MainWindow__save_window_state()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    saved = first._MainWindow__window_settings  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    def fake_load(self: MainWindowSettings, path: object = None) -> None:
        del path
        self.outer_layout = saved.outer_layout

    mocker.patch.object(MainWindowSettings, "load", fake_load)

    second = MainWindow()
    qtbot.addWidget(second)
    second.show()

    documents, *bottom = splitter_sizes(second)
    assert documents < sum(bottom)


def test_a_later_show_does_not_reseed_a_split_the_user_has_dragged(qtbot: QtBot) -> None:
    """The seed runs once. A window hidden to tray and shown again (:meth:`MainWindow.show`, via
    ``raise_and_activate`` or the tray's own un-hide) keeps the split the user dragged (#268).

    **Test steps:**

    * show a window with every app dock open, then drag the split log-heavy
    * hide and show it again
    * verify the dragged sizes are still in place
    """
    window = MainWindow()
    qtbot.addWidget(window)
    shown_with_every_app_dock_open(window)
    dock_manager = window._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    total = sum(splitter_sizes(window))
    log_heavy = [total // 8, total // 2, total - total // 8 - total // 2]
    dock_manager.setSplitterSizes(documents_dock_widget(window).dockAreaWidget(), log_heavy)

    window.hide()
    window.show()

    documents, *bottom = splitter_sizes(window)
    assert documents < sum(bottom)


# endregion

# region the app-wide log dock (#200)


def log_dock(window: MainWindow) -> Any:
    """Find the app-wide log dock on the outer manager.

    :param window: the window to read.
    :returns: the dock.
    """
    dock_manager = window._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    return dock_manager.findDockWidget(LOG_DOCK_OBJECT_NAME)


def task_queue_dock(window: MainWindow) -> Any:
    """Find the app-wide task queue dock on the outer manager (#202).

    :param window: the window to read.
    :returns: the dock.
    """
    dock_manager = window._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    return dock_manager.findDockWidget(TASK_QUEUE_DOCK_OBJECT_NAME)


def task_queue_status_indicator(window: MainWindow) -> TaskQueueStatusIndicator:
    """The status bar's own view of the task queue (#239).

    :param window: the window to read.
    :returns: the indicator.
    """
    return window._MainWindow__task_queue_status_indicator  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def log_messages(window: MainWindow) -> list[str]:
    """Read every message the app-wide log surface holds.

    :param window: the window to read.
    :returns: the messages, oldest first.
    """
    model = window.log_widget.model
    return [model.data(model.index(row, MESSAGE_COLUMN)) for row in range(model.rowCount())]


def test_installs_a_log_dock_on_the_outer_manager(qtbot: QtBot) -> None:
    """The log dock (#200) is registered on the *outer* manager, and hosts the app-wide log surface.

    Not on ``DocumentsDock``'s nested manager: it is a log of the app, not of any one document.

    **Test steps:**

    * construct a real ``MainWindow``
    * find the outer dock manager's registered dock named :data:`LOG_DOCK_OBJECT_NAME`
    * verify it exists, is placed, and hosts the window's ``log_widget``
    """
    window = MainWindow()
    qtbot.addWidget(window)

    dock = log_dock(window)

    assert dock is not None
    assert dock.dockAreaWidget() is not None
    assert isinstance(dock.widget(), LogWidget)
    assert window.log_widget is dock.widget()


def test_the_log_dock_hosts_its_widget_directly_not_in_a_scroll_area(qtbot: QtBot) -> None:
    """The log dock's own table already manages its header and rows -- an outer scroll area would drag
    that header along with the rows instead (#305).

    **Test steps:**

    * construct a real ``MainWindow``
    * verify the dock's content is parented directly on the dock, with no scroll area between them
    """
    window = MainWindow()
    qtbot.addWidget(window)

    dock = log_dock(window)

    assert dock.widget().parentWidget() is dock


def test_the_log_dock_has_a_minimum_height_a_splitter_drag_cant_cross(qtbot: QtBot) -> None:
    """A squeezed log dock still reads, rather than shrinking to a sliver.

    **Test steps:**

    * construct a real ``MainWindow``
    * verify the dock's own minimum size hint reports the configured floor
    """
    window = MainWindow()
    qtbot.addWidget(window)

    dock = log_dock(window)

    assert dock.minimumSizeHint().height() == LOG_DOCK_MIN_HEIGHT


def test_the_log_dock_starts_hidden(qtbot: QtBot) -> None:
    """A first run shows the resource being edited, not a log of having opened it (#200).

    **Test steps:**

    * construct a real ``MainWindow`` with nothing persisted
    * verify the log dock is closed and its toggle unchecked
    """
    window = MainWindow()
    qtbot.addWidget(window)

    dock = log_dock(window)

    assert dock.isClosed()
    assert not dock.toggleViewAction().isChecked()


def test_the_log_dock_toggle_sits_ahead_of_theme_and_settings_on_the_action_bar(qtbot: QtBot) -> None:
    """The log and task queue toggles are on the action bar ahead of the theme action, and the
    settings dock's toggle closes the bar -- log before tasks (#202 added the second one alongside the
    log's; #311 moved both above theme).

    **Test steps:**

    * construct a real ``MainWindow``
    * read the action bar's actions in order
    * verify both app-dock toggles precede theme, log before tasks, and settings stays last
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dock_manager = window._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    settings_dock = dock_manager.findDockWidget(SETTINGS_DIALOG_OBJECT_NAME)

    actions = ui.action_bar.actions()
    log_toggle = log_dock(window).toggleViewAction()
    tasks_toggle = task_queue_dock(window).toggleViewAction()

    assert actions.index(log_toggle) < actions.index(tasks_toggle)
    assert actions.index(tasks_toggle) < actions.index(ui.theme_action)
    assert actions.index(ui.theme_action) < actions.index(settings_dock.toggleViewAction())


def test_the_log_dock_toggle_carries_a_themed_icon(qtbot: QtBot) -> None:
    """The toggle is themed from the log icon, so it follows a theme switch like every other dock's.

    **Test steps:**

    * construct a real ``MainWindow``
    * verify the log dock's toggle action carries an icon
    """
    window = MainWindow()
    qtbot.addWidget(window)

    assert not log_dock(window).toggleViewAction().icon().isNull()


def test_the_log_dock_toggle_is_in_the_view_menu_between_theme_and_the_image_previews(qtbot: QtBot) -> None:
    """The View menu lists ``log_action``/``tasks_action``, in that order, after the theme entries and
    before the image previews, which close it (#200, #202, #402).

    Companions, not the docks' own ``toggleViewAction()``s: those carry the toolbar's checked-state
    color, unreadable against a menu row with no highlighted backdrop behind it -- see
    ``__add_log_dock``'s and ``__add_task_queue_dock``'s companion-wiring comments.

    **Test steps:**

    * construct a real ``MainWindow`` and read the View menu's actions
    * verify both companions are in the menu, after the theme entries and before the image previews,
      log before tasks
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    actions = ui.view_menu.actions()
    theme_titles = {"&Default", "&Light", "Dar&k"}

    assert ui.log_action in actions
    assert ui.tasks_action in actions
    last_theme = max(actions.index(action) for action in actions if action.text() in theme_titles)
    assert last_theme < actions.index(ui.log_action) < actions.index(ui.tasks_action)
    assert actions.index(ui.tasks_action) < actions.index(ui.image_previews_action)


def test_the_view_menu_toggle_shows_and_hides_the_log_dock(qtbot: QtBot) -> None:
    """Triggering the View menu's log entry opens the dock; triggering it again closes it (#200).

    The entry in the menu is ``log_action``, the companion -- its own ``triggered`` is wired straight
    to the dock's real toggle action's ``trigger()`` by ``ActionIconThemeHandler``, so this pins that
    the companion actually drives visibility, not merely that it sits in the right place.

    **Test steps:**

    * construct a real ``MainWindow`` and find ``log_action`` in the View menu
    * trigger it and verify the dock opened
    * trigger it again and verify the dock closed
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    toggle = ui.log_action
    assert toggle in ui.view_menu.actions()

    toggle.trigger()
    assert not log_dock(window).isClosed()

    toggle.trigger()
    assert log_dock(window).isClosed()


def test_opening_the_log_dock_from_the_action_bar_checks_the_menu_companion_too(qtbot: QtBot) -> None:
    """``log_action`` (the View menu row) follows the real toggle action (the action bar button), not
    just the other way around -- the direction ``ActionIconThemeHandler`` wires via ``toggled``.

    **Test steps:**

    * construct a real ``MainWindow`` and trigger the action bar's own log toggle
    * verify the View menu's ``log_action`` reads checked too
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    log_dock(window).toggleViewAction().trigger()

    assert not log_dock(window).isClosed()
    assert ui.log_action.isChecked()


def test_the_log_docks_visibility_survives_a_restart(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A log dock left open is open again on the next launch -- it rides the outer dock layout (#200).

    The other half of "state survives a restart": the filters have their own test above; this pins
    the visibility, which is the outer layout's to carry.

    **Test steps:**

    * construct a window, open its log dock, and capture the real window state it saves
    * construct a second window seeded (via a mocked ``load``) with that saved state
    * verify the second window's log dock starts open, unlike the hidden default
    """
    first = MainWindow()
    qtbot.addWidget(first)
    log_dock(first).toggleView(True)
    first._MainWindow__save_window_state()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    saved = first._MainWindow__window_settings  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    def fake_load(self: MainWindowSettings, path: object = None) -> None:
        del path
        self.outer_layout = saved.outer_layout

    mocker.patch.object(MainWindowSettings, "load", fake_load)

    second = MainWindow()
    qtbot.addWidget(second)

    assert not log_dock(second).isClosed()


def test_an_outer_dock_the_saved_layout_does_not_name_comes_back_closed_at_its_built_place(
    mocker: MockerFixture, qtbot: QtBot
) -> None:
    """A dock the saved layout does not name -- one added after the layout was written -- comes back closed, in the
    main window rather than in no area at all, and the rest of the layout restores around it (#102).

    **Test steps:**

    * open one window's Log and Tasks docks, save its window state, and take the Log dock's entry out of it
    * seed ``MainWindowSettings.load`` with that layout and construct a second window
    * verify the Log dock is closed and placed in the main container, and the Tasks dock is open as saved
    """
    first = MainWindow()
    qtbot.addWidget(first)
    log_dock(first).toggleView(True)
    task_queue_dock(first).toggleView(True)
    first._MainWindow__save_window_state()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    saved = first._MainWindow__window_settings.outer_layout  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    layout = {**saved, "main": without_dock(saved["main"], LOG_DOCK_OBJECT_NAME)}
    assert all(entry["name"] != LOG_DOCK_OBJECT_NAME for entry in layout_entries(layout))

    def fake_load(self: MainWindowSettings, path: object = None) -> None:
        del path
        self.outer_layout = layout

    mocker.patch.object(MainWindowSettings, "load", fake_load)

    second = MainWindow()
    qtbot.addWidget(second)

    restored = log_dock(second)
    area = restored.dockAreaWidget()
    assert restored.isClosed() is True
    assert area is not None
    assert area.dockContainer() is second._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert task_queue_dock(second).isClosed() is False


def test_the_log_dock_replays_records_logged_before_it_was_ever_shown(qtbot: QtBot) -> None:
    """A record logged before there was a GUI is in the dock the first time it is opened.

    The whole point of the bridge caching: startup, the settings read and an early failure all happen
    before there is anything to show them.

    **Test steps:**

    * log a record through the shared bridge before building the window
    * construct a real ``MainWindow`` and reveal its log dock
    * verify the record is in the surface
    """
    bridge = shared_log_bridge()
    logger = logging.getLogger("rehuco_agent.tests.main_window_log_dock")
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    logger.addHandler(bridge)
    try:
        logger.warning("logged before the window existed")

        window = MainWindow()
        qtbot.addWidget(window)
        log_dock(window).toggleView(True)

        assert "logged before the window existed" in log_messages(window)
    finally:
        logger.removeHandler(bridge)


def test_the_log_surface_takes_its_limit_from_the_settings(qtbot: QtBot) -> None:
    """The app-wide surface is capped at the configured app limit, not the library's default.

    **Test steps:**

    * set the app limit before the window is built
    * construct a real ``MainWindow``
    * verify the surface took it
    """
    shared_logs_settings().app_limit = 42

    window = MainWindow()
    qtbot.addWidget(window)

    assert window.log_widget.limit == 42


def test_changing_the_app_limit_re_caps_the_open_log_surface(qtbot: QtBot) -> None:
    """A limit lowered in the settings dialog reaches a dock already open and scrolled back.

    **Test steps:**

    * construct a real ``MainWindow``
    * change the shared app limit
    * verify the surface and the bridge both re-capped
    """
    window = MainWindow()
    qtbot.addWidget(window)

    shared_logs_settings().app_limit = 17

    assert window.log_widget.limit == 17
    assert shared_log_bridge().limit == 17


def test_close_event_saves_the_log_surfaces_filters(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Closing the app saves which bands the log dock was showing, and what it was searching for -- in the
    log dock's own entry of the outer layout (#102).

    **Test steps:**

    * construct ``MainWindow``
    * mock ``MainWindowSettings.save`` and dispatch a close event
    * verify the log dock's entry carries the log surface's own state
    """
    window = MainWindow()
    qtbot.addWidget(window)
    save = mocker.patch.object(MainWindowSettings, "save")
    event = QCloseEvent()

    window.closeEvent(event)

    window_settings = window._MainWindow__window_settings  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    entry = layout_entry(window_settings.outer_layout, LOG_DOCK_OBJECT_NAME)
    assert base64.b64decode(entry["state"]) == window.log_widget.save_state()
    save.assert_called_once()


def test_the_log_surfaces_filters_are_restored_on_start(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A restart brings the log dock back under the filters it was left with, carried by the outer layout
    (#102).

    **Test steps:**

    * hide the debug band and type a search on one window, and save its window state
    * seed ``MainWindowSettings.load`` with that outer layout and construct a window
    * verify both came back
    """
    source = MainWindow()
    qtbot.addWidget(source)
    source_ui = source.log_widget._LogWidget__ui  # type: ignore[attr-defined]  # pylint: disable=protected-access
    source_ui.show_debugs_action.setChecked(False)
    source_ui.search_edit.setText("a search")
    source._MainWindow__save_window_state()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    saved = source._MainWindow__window_settings.outer_layout  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    def fake_load(self: MainWindowSettings, path: object = None) -> None:
        del path
        self.outer_layout = saved

    mocker.patch.object(MainWindowSettings, "load", fake_load)

    window = MainWindow()
    qtbot.addWidget(window)

    restored_ui = window.log_widget._LogWidget__ui  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert not restored_ui.show_debugs_action.isChecked()
    assert restored_ui.search_edit.text() == "a search"


def test_a_state_on_an_outer_dock_that_carries_none_is_ignored(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Only the Log and Tasks docks carry content state in the outer layout; a state on another dock -- a
    hand-edited file -- reaches no widget, and the layout still restores (#102).

    **Test steps:**

    * save one window's outer layout, then give the Settings dock's entry a state
    * construct a window over that layout
    * verify it built without error and the Settings dock is where the layout put it
    """
    source = MainWindow()
    qtbot.addWidget(source)
    source._MainWindow__save_window_state()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    saved = source._MainWindow__window_settings.outer_layout  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    settings_entry = layout_entry(saved, SETTINGS_DIALOG_OBJECT_NAME)
    settings_entry["state"] = base64.b64encode(b"not for anyone").decode("ascii")

    def fake_load(self: MainWindowSettings, path: object = None) -> None:
        del path
        self.outer_layout = saved

    mocker.patch.object(MainWindowSettings, "load", fake_load)

    window = MainWindow()
    qtbot.addWidget(window)

    dock_manager = window._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    settings_dock = dock_manager.findDockWidget(SETTINGS_DIALOG_OBJECT_NAME)
    assert settings_dock is not None
    assert settings_dock.dockAreaWidget() is not None


@mark.usefixtures("real_settings_pages")
def test_registers_the_logs_page(qtbot: QtBot) -> None:
    """The Logs settings page (#200) is registered top-level, not under "Plugins".

    How much log to keep is about the app itself, and a reader looking for it has no plugin name to
    guess.

    **Test steps:**

    * construct a real ``MainWindow``
    * verify the settings dialog's page stack holds a ``LogsPage``
    """
    window = MainWindow()
    qtbot.addWidget(window)

    settings_dialog = window._MainWindow__settings_dialog  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dialog_ui = settings_dialog._SettingsDialog__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    stacked = [dialog_ui.page_stack.widget(index) for index in range(dialog_ui.page_stack.count())]
    pages = [area.widget() for area in stacked if isinstance(area, QScrollArea)]
    assert any(isinstance(page, LogsPage) for page in pages)


# endregion


# region the app-wide task queue dock (#202)


def test_installs_a_task_queue_dock_on_the_outer_manager(qtbot: QtBot) -> None:
    """The task queue dock is registered on the *outer* manager, hosting the window's task queue widget.

    **Test steps:**

    * construct a real ``MainWindow``
    * find the outer dock manager's registered dock named :data:`TASK_QUEUE_DOCK_OBJECT_NAME`
    * verify it exists, is placed, and hosts a ``TaskQueueWidget``
    """
    window = MainWindow()
    qtbot.addWidget(window)

    dock = task_queue_dock(window)

    assert dock is not None
    assert dock.dockAreaWidget() is not None
    assert isinstance(dock.widget(), TaskQueueWidget)


def test_the_task_queue_dock_starts_hidden(qtbot: QtBot) -> None:
    """A first run does not show an empty queue (#202, mirroring the log dock's #200 default).

    **Test steps:**

    * construct a real ``MainWindow`` with nothing persisted
    * verify the task queue dock is closed and its toggle unchecked
    """
    window = MainWindow()
    qtbot.addWidget(window)

    dock = task_queue_dock(window)

    assert dock.isClosed()
    assert not dock.toggleViewAction().isChecked()


def test_the_task_queue_dock_toggle_carries_a_themed_icon(qtbot: QtBot) -> None:
    """The toggle is themed from the task-view icon, so it follows a theme switch like every dock's.

    **Test steps:**

    * construct a real ``MainWindow``
    * verify the task queue dock's toggle action carries an icon
    """
    window = MainWindow()
    qtbot.addWidget(window)

    assert not task_queue_dock(window).toggleViewAction().icon().isNull()


def test_the_view_menu_toggle_shows_and_hides_the_task_queue_dock(qtbot: QtBot) -> None:
    """Triggering the View menu's task queue entry (``tasks_action``, the companion) opens the dock;
    triggering it again closes it.

    **Test steps:**

    * construct a real ``MainWindow`` and find ``tasks_action`` in the View menu
    * trigger it and verify the dock opened
    * trigger it again and verify the dock closed
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    toggle = ui.tasks_action
    assert toggle in ui.view_menu.actions()

    toggle.trigger()
    assert not task_queue_dock(window).isClosed()

    toggle.trigger()
    assert task_queue_dock(window).isClosed()


def test_opening_the_task_queue_dock_from_the_action_bar_checks_the_menu_companion_too(qtbot: QtBot) -> None:
    """``tasks_action`` follows the real toggle action, the same direction pinned for the log dock.

    **Test steps:**

    * construct a real ``MainWindow`` and trigger the action bar's own task queue toggle
    * verify the View menu's ``tasks_action`` reads checked too
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    task_queue_dock(window).toggleViewAction().trigger()

    assert not task_queue_dock(window).isClosed()
    assert ui.tasks_action.isChecked()


class GatedJob(TaskJobBase):
    """A job that reports once, then blocks until released -- the window's own queue is real here, the same
    discipline ``tests/tasks/test_task_queue_model.py`` uses (#239).

    :param label: the job's label.
    """

    def __init__(self, label: str) -> None:
        super().__init__()
        self.label = label
        self.entered: Final = Event()
        self.__proceed: Final = Event()

    def run(self, control: JobControl) -> None:
        control.report(1, 1)
        self.entered.set()
        self.__proceed.wait(GATE_TIMEOUT)

    def let_finish(self) -> None:
        """Release the block, letting ``run`` return."""
        self.__proceed.set()


def test_the_task_queue_status_indicator_sits_on_the_status_bar_hidden_by_default(qtbot: QtBot) -> None:
    """The queue's status bar surface (#239) exists from construction and starts hidden, mirroring the
    dock's own default: an empty queue is nothing to interrupt a reader for.

    **Test steps:**

    * construct a real ``MainWindow`` with nothing enqueued
    * verify the indicator is a permanent widget on the status bar, and hidden

    Read off :meth:`~PySide6.QtWidgets.QWidget.isHidden`, not ``isVisible()``: none of these tests
    ``show()`` the window, and ``isVisible()`` answers for the whole ancestor chain -- it would read
    ``False`` here regardless of what the indicator itself was told, which is exactly the bit under
    test. ``isHidden()`` is this widget's own explicit shown/hidden state alone.
    """
    window = MainWindow()
    qtbot.addWidget(window)

    indicator = task_queue_status_indicator(window)

    assert indicator in window.statusBar().findChildren(TaskQueueStatusIndicator)
    assert indicator.isHidden()


def test_the_task_queue_status_indicator_follows_the_queue_while_its_dock_stays_closed(
    qtbot: QtBot,
) -> None:
    """A queue running with its dock closed is not mistaken for an idle app (#239) -- the whole point
    of the indicator.

    **Test steps:**

    * construct a real ``MainWindow`` and enqueue a job without opening the task queue dock
    * verify the indicator shows once the job starts running, and names it
    * finish the job and verify the indicator hides again

    The job is run to completion before the test returns -- an unfinished, non-persistable job still
    in the queue when the window closes at teardown pops the real quit-time
    :meth:`~MainWindow._MainWindow__confirm_quit` question (#770), which nothing here would
    ever answer.
    """
    window = MainWindow()
    qtbot.addWidget(window)
    queue = window._MainWindow__task_queue  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    indicator = task_queue_status_indicator(window)
    assert task_queue_dock(window).isClosed()

    job = GatedJob("importing")
    queue.enqueue(job)
    assert job.entered.wait(SWEEP_TIMEOUT)
    # entered.wait only confirms the worker thread reached the job -- the state change still has to
    # cross to the GUI thread through the queue's own marshaling before the indicator reacts, so a
    # fixed sleep races that hop under load; wait for the actual effect instead
    qtbot.waitUntil(lambda: not indicator.isHidden(), timeout=WAIT_TIMEOUT_MS)

    assert task_queue_dock(window).isClosed()
    assert "importing" in indicator.text()

    job.let_finish()
    qtbot.waitUntil(indicator.isHidden, timeout=WAIT_TIMEOUT_MS)


def test_clicking_the_task_queue_status_indicator_opens_the_dock(qtbot: QtBot) -> None:
    """Clicking the indicator reveals the dock it stands in for.

    **Test steps:**

    * construct a real ``MainWindow`` and enqueue a job, so the indicator is visible and clickable
    * click it
    * verify the task queue dock opened

    Finishes the job and pumps once more before returning, the same reason
    :func:`test_the_task_queue_status_indicator_follows_the_queue_while_its_dock_stays_closed` does --
    an unfinished job left behind at teardown pops a real, unanswered warning dialog.
    """
    window = MainWindow()
    qtbot.addWidget(window)
    queue = window._MainWindow__task_queue  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    indicator = task_queue_status_indicator(window)

    job = GatedJob("importing")
    queue.enqueue(job)
    assert job.entered.wait(SWEEP_TIMEOUT)
    # same cross-thread wait as test_the_task_queue_status_indicator_follows_the_queue_while_its_dock_stays_closed --
    # wait for the indicator to actually react rather than a fixed sleep
    qtbot.waitUntil(lambda: not indicator.isHidden(), timeout=WAIT_TIMEOUT_MS)
    assert task_queue_dock(window).isClosed()

    qtbot.mouseClick(indicator, Qt.MouseButton.LeftButton)

    assert not task_queue_dock(window).isClosed()

    job.let_finish()
    qtbot.waitUntil(indicator.isHidden, timeout=WAIT_TIMEOUT_MS)


def test_the_image_previews_toggle_is_in_the_view_menu_checked_by_default(qtbot: QtBot) -> None:
    """``image_previews_action`` sits in the View menu, checked from the start, on ``Ctrl+Shift+``
    (grave accent, #71).

    **Test steps:**

    * construct a real ``MainWindow``
    * verify the action is in the View menu, checked, and bound to ``Ctrl+Shift+`` (grave accent)
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    assert ui.image_previews_action in ui.view_menu.actions()
    assert ui.image_previews_action.isChecked()
    assert ui.image_previews_action.shortcut() == QKeySequence("Ctrl+Shift+`")


def test_redact_images_is_in_the_view_menu_off_by_default(qtbot: QtBot) -> None:
    """``redact_images_action`` follows the image previews in the View menu, and its key works in a torn-out dock too
    (#325).

    **Test steps:**

    * construct a real ``MainWindow``
    * verify the action comes right after the image previews, unchecked, on ``Ctrl+Shift+B``, app-wide
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    actions = ui.view_menu.actions()
    assert actions.index(ui.redact_images_action) == actions.index(ui.image_previews_action) + 1
    assert ui.redact_images_action.isCheckable()
    assert not ui.redact_images_action.isChecked()
    assert ui.redact_images_action.shortcut() == QKeySequence("Ctrl+Shift+B")
    assert ui.redact_images_action.shortcutContext() == Qt.ShortcutContext.ApplicationShortcut


def test_redact_images_writes_its_setting_and_follows_it(mock_persistent_settings: Any, qtbot: QtBot) -> None:
    """The menu and the settings page are two places for one setting (#325).

    **Test steps:**

    * construct a real ``MainWindow`` and click the action; verify the setting is on and written out
    * change the setting, as the page does; verify the action follows and nothing more is written
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    analysis = shared_reference_images_settings().analysis
    stored = mock_persistent_settings.return_value

    ui.redact_images_action.trigger()

    assert analysis.redaction_enabled
    stored.setValue.assert_any_call(REDACTION_ENABLED_KEY, True)

    stored.setValue.reset_mock()
    analysis.redaction_enabled = False

    assert not ui.redact_images_action.isChecked()
    stored.setValue.assert_not_called()


def test_a_launch_with_redaction_on_opens_with_redact_images_ticked(qtbot: QtBot) -> None:
    """The action opens as the setting was stored (#325).

    **Test steps:**

    * turn redaction on before the window exists, then construct a real ``MainWindow``
    * verify the action opens checked
    """
    shared_reference_images_settings().analysis.redaction_enabled = True

    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    assert ui.redact_images_action.isChecked()


def test_the_image_previews_shortcut_is_application_wide(qtbot: QtBot) -> None:
    """The toggle's shortcut fires from anywhere in the app, not only while the main window itself is
    the active window (#71).

    A torn-out QtAds dock is a genuine top-level window of its own, so the default ``WindowShortcut``
    context (scoped to whichever window the action's own widget belongs to) would go deaf to the
    ``Ctrl+Shift+`` grave-accent shortcut the moment a floated dock had the keyboard instead of the
    main window.

    **Test steps:**

    * construct a real ``MainWindow``
    * verify the action's shortcut context is ``ApplicationShortcut``
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    assert ui.image_previews_action.shortcutContext() == Qt.ShortcutContext.ApplicationShortcut


def test_the_ui_actions_carry_the_catalog_keys_and_follow_a_keymap(qtbot: QtBot) -> None:
    """The `.ui` holds no key: every one comes from the catalog, and a new keymap re-keys them live (#343).

    **Test steps:**

    * construct a real ``MainWindow``
    * verify the File actions carry their catalog defaults and name them in their tooltips
    * set a keymap overriding Quit
    * verify the live action follows
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    registry = shared_command_registry()

    for action, keys in (
        (ui.open_rehu_action, "Ctrl+O"),
        (ui.close_action, "Ctrl+W"),
        (ui.close_all_action, "Ctrl+Shift+W"),
        (ui.save_all_action, "Ctrl+Shift+S"),
        (ui.quit_action, "Ctrl+Q"),
    ):
        assert action.shortcuts() == [QKeySequence(keys)]
        assert action.shortcutContext() == Qt.ShortcutContext.WindowShortcut
        assert action.toolTip().endswith(f"({QKeySequence(keys).toString(QKeySequence.SequenceFormat.NativeText)})")
    assert ui.open_folder_action.shortcuts() == []

    keymap = registry.keymap
    keymap.set_keys(QUIT, [QKeySequence("Ctrl+Shift+Q")])
    registry.set_keymap(keymap)

    assert ui.quit_action.shortcuts() == [QKeySequence("Ctrl+Shift+Q")]


def test_the_image_previews_toolbar_toggle_names_the_key_without_carrying_it(qtbot: QtBot) -> None:
    """Only the menu companion carries Ctrl+Shift+` -- two actions on one app-wide key would cancel out --
    but the toolbar button, the one a user hovers, still says it (#343).

    **Test steps:**

    * construct a real ``MainWindow``
    * verify the toggle has no keys and both tooltips end in the key
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    suffix = f"({QKeySequence('Ctrl+Shift+`').toString(QKeySequence.SequenceFormat.NativeText)})"

    assert ui.image_previews_toggle_action.shortcuts() == []
    assert ui.image_previews_toggle_action.toolTip().endswith(suffix)
    assert ui.image_previews_action.toolTip().endswith(suffix)


def test_the_window_routes_document_commands_app_wide(qtbot: QtBot) -> None:
    """The window carries one router action per document command, armed only with a document open (#345).

    **Test steps:**

    * construct a real ``MainWindow`` with no document open
    * verify Save has exactly one router action, on this window, disabled
    """
    window = MainWindow()
    qtbot.addWidget(window)

    routers = shared_command_registry().bound_actions(SAVE_DOCUMENT.id, BindingRole.ROUTER)

    assert len(routers) == 1
    assert routers[0] in window.actions()
    assert not routers[0].isEnabled()


def test_toggling_image_previews_off_hides_every_open_documents_strip(qtbot: QtBot) -> None:
    """Unchecking ``image_previews_action`` hides every open document's preview strip at once (#71).

    Goes through the shared, reactive ``ImageViewerSettings`` singleton rather than a dock of its own,
    so this pins the toggle's real effect rather than merely its own checked state.

    **Test steps:**

    * construct a real ``MainWindow`` and untoggle ``image_previews_action``
    * verify the shared settings' ``previews_visible`` followed
    * toggle it back on and verify it followed again
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    ui.image_previews_action.trigger()
    assert shared_image_viewer_settings().previews_visible is False

    ui.image_previews_action.trigger()
    assert shared_image_viewer_settings().previews_visible is True


def test_the_image_previews_toggle_button_sits_right_below_theme_on_the_action_bar(qtbot: QtBot) -> None:
    """``image_previews_toggle_action`` -- the toolbar primary -- sits directly after ``theme_action``,
    in the bottom group below the log toggle (#71; #311 moved the dock toggles above both).

    **Test steps:**

    * construct a real ``MainWindow``
    * read the action bar's actions in order
    * verify the toggle sits after theme, and the log dock's own toggle precedes both
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    actions = ui.action_bar.actions()

    assert actions.index(log_dock(window).toggleViewAction()) < actions.index(ui.theme_action)
    assert actions.index(ui.theme_action) < actions.index(ui.image_previews_toggle_action)


def test_the_image_previews_toggle_button_carries_a_themed_icon(qtbot: QtBot) -> None:
    """The toolbar toggle is themed from the image-previews icon, so it follows a theme switch like
    every other action bar button (#71).

    **Test steps:**

    * construct a real ``MainWindow``
    * verify the toolbar toggle carries an icon
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    assert not ui.image_previews_toggle_action.icon().isNull()


def test_toggling_the_action_bar_button_drives_the_shared_setting_and_the_menu_companion(qtbot: QtBot) -> None:
    """Clicking the toolbar toggle -- not just the View menu row -- hides every open document's
    preview strip, and the menu row's checked state follows along (#71).

    ``image_previews_toggle_action`` is the primary the setting is actually wired to;
    ``image_previews_action`` is its View-menu companion, kept in sync via
    ``ActionIconThemeHandler``'s own ``toggled`` mirroring.

    **Test steps:**

    * construct a real ``MainWindow`` and untoggle the toolbar button
    * verify the shared settings' ``previews_visible`` followed, and so did the menu companion
    * toggle it back on and verify both followed again
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    ui.image_previews_toggle_action.trigger()
    assert shared_image_viewer_settings().previews_visible is False
    assert not ui.image_previews_action.isChecked()

    ui.image_previews_toggle_action.trigger()
    assert shared_image_viewer_settings().previews_visible is True
    assert ui.image_previews_action.isChecked()


def test_toggling_image_previews_persists_the_choice(mock_persistent_settings: Any, qtbot: QtBot) -> None:
    """The toggle writes itself to storage as it is clicked, so it survives a restart (#71).

    It has no Apply button behind it and no settings page to be saved from, so the click is the only
    moment there is to record it.

    **Test steps:**

    * construct a real ``MainWindow`` and hide previews from the toolbar
    * verify the hidden choice was written out under its own key
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    stored = mock_persistent_settings.return_value

    ui.image_previews_toggle_action.trigger()

    stored.setValue.assert_any_call(PREVIEWS_VISIBLE_KEY, False)


def test_a_launch_with_previews_hidden_opens_with_the_toggle_off(qtbot: QtBot) -> None:
    """A window built while previews are hidden opens with both surfaces already reading off (#71).

    The restore half of persistence: the ``.ui``'s own ``checked`` default says on, so a window that
    merely trusted it would show every strip again on the launch after the user hid them.

    **Test steps:**

    * hide previews before the window exists, then construct a real ``MainWindow``
    * verify the toolbar toggle and its View menu companion both open unchecked
    """
    shared_image_viewer_settings().previews_visible = False

    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    assert not ui.image_previews_toggle_action.isChecked()
    assert not ui.image_previews_action.isChecked()


def test_the_task_queue_docks_visibility_survives_a_restart(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A task queue dock left open is open again on the next launch -- it rides the outer dock layout.

    **Test steps:**

    * construct a window, open its task queue dock, and capture the real window state it saves
    * construct a second window seeded (via a mocked ``load``) with that saved state
    * verify the second window's task queue dock starts open, unlike the hidden default
    """
    first = MainWindow()
    qtbot.addWidget(first)
    task_queue_dock(first).toggleView(True)
    first._MainWindow__save_window_state()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    saved = first._MainWindow__window_settings  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    def fake_load(self: MainWindowSettings, path: object = None) -> None:
        del path
        self.outer_layout = saved.outer_layout

    mocker.patch.object(MainWindowSettings, "load", fake_load)

    second = MainWindow()
    qtbot.addWidget(second)

    assert not task_queue_dock(second).isClosed()


def test_a_rename_makes_the_queue_re_read_its_job_sources(mocker: MockerFixture, qtbot: QtBot) -> None:
    """The window wires the coordinator's notification, through its app-wide announcements (#376), to the
    queue's re-read, so a job's row follows the resource it was working on (#241).

    The two halves are built and tested apart -- core never learns what a coordinator is -- so this is
    the one place the connection between them is a fact rather than an intention.

    **Test steps:**

    * mock the queue's re-read, then construct a real ``MainWindow``
    * rename through the window's coordinator, with the renamer itself mocked out
    * verify the queue was asked to re-read exactly once

    Patched on the **class, before the window exists**: the window hands the coordinator a *bound*
    method, so an instance patched afterward would never be the object the coordinator holds -- and
    the test would fail while the wiring was perfectly correct.

    The **renamer** is mocked rather than ``Path``: patching the filesystem wholesale reaches the
    window's own teardown, where the task queue is written to disk, and a rename test has no business
    breaking a save.
    """
    resync = mocker.patch.object(TaskQueue, "resync_sources", autospec=True)
    renamer = mocker.patch("rehuco_core.rename_coordination.RehuRenamer")
    renamer.return_value.rename.return_value = Path("C:/tutorials/new_name/info.rehu")
    window = MainWindow()
    qtbot.addWidget(window)
    coordinator = window._MainWindow__rename_coordinator  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    coordinator.rename(Path("C:/tutorials/old_folder/info.rehu"), "new_name")

    assert resync.call_count == 1


def test_a_rename_run_on_a_worker_is_landing_until_the_window_has_heard_it(qtbot: QtBot, tmp_path: Path) -> None:
    """A move's step runs on its job's thread: the window carries its renames, so until one has arrived a path read
    off a document is carried across it, and no longer once it has (#635).

    **Test steps:**

    * construct a real ``MainWindow``, and run a step through its coordinator on a worker thread that moves a folder
    * verify, before dispatching, that a path under the folder as it was is tracked where the folder went
    * dispatch until the move is announced; verify the same path is then tracked as given
    """
    window = MainWindow()
    qtbot.addWidget(window)
    coordinator = window._MainWindow__rename_coordinator  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    events = window._MainWindow__resource_events  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    old = tmp_path / "old_folder" / "info.rehu"
    new = tmp_path / "new_name" / "info.rehu"
    worker = Thread(target=coordinator.run, args=(old, lambda: Relocation(((old.parent, new.parent),))))

    with qtbot.waitSignal(events.moved, timeout=5000):
        worker.start()
        worker.join()
        assert coordinator.track_announced(old).path == new
    qtbot.wait(1)

    assert coordinator.track_announced(old).path == old


def test_a_closed_window_hears_no_more_renames(mocker: MockerFixture, qtbot: QtBot) -> None:
    """The coordinator is process-wide and outlives the window, so closing takes its listener back (#376).

    **Test steps:**

    * construct a real ``MainWindow``, close it, then rename through its coordinator with the renamer mocked
    * verify nothing was announced
    """
    renamer = mocker.patch("rehuco_core.rename_coordination.RehuRenamer")
    renamer.return_value.rename.return_value = Path("C:/tutorials/new_name/info.rehu")
    window = MainWindow()
    qtbot.addWidget(window)
    coordinator = window._MainWindow__rename_coordinator  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    events = window._MainWindow__resource_events  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    window.close()

    with qtbot.assertNotEmitted(events.moved):
        coordinator.rename(Path("C:/tutorials/old_folder/info.rehu"), "new_name")


def test_a_closed_window_stops_adapting_the_change_feed(qtbot: QtBot) -> None:
    """The change feed outlives the window's announcements, so closing detaches them from it -- a change published
    afterward must not call into announcements about to be deleted.

    **Test steps:**

    * construct a real ``MainWindow``, then close it
    * publish a change on the feed the window's announcements adapted
    * verify the announcements did not relay it
    """
    window = MainWindow()
    qtbot.addWidget(window)
    events = window._MainWindow__resource_events  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    feed = events.changes
    window.close()

    with qtbot.assertNotEmitted(events.changed):
        feed.publish(Changed((ResourceKey(Path.cwd() / "fake" / "changed.rehu"),)))


def test_the_window_reads_and_writes_through_one_records_and_one_catalog(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Every holder of records and of the catalog cache is handed the window's own, and the roots' notifiers publish on
    the feed the window's announcements adapt, so what changes on disk is heard app-wide (#511).

    **Test steps:**

    * spy on the registry's, the Root Catalog's, the Roots panel's and the root notifiers' construction, and construct a
      real ``MainWindow``
    * verify the registry and the panel got the window's ``Records``, and the Root Catalog its ``Catalog``
    * verify the Root Catalog got the root notifiers, built on the feed the window's announcements adapt
    """
    registry_class = mocker.spy(main_window, "DocumentRegistry")
    catalog_class = mocker.spy(main_window, "RootCatalog")
    panel_class = mocker.spy(main_window, "RootsPanel")
    notifiers_class = mocker.spy(main_window, "RootNotifiers")
    window = MainWindow()
    qtbot.addWidget(window)
    records = window._MainWindow__records  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    catalog = window._MainWindow__catalog  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    events = window._MainWindow__resource_events  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    assert isinstance(records, Records)
    assert isinstance(catalog, Catalog)
    assert registry_class.call_args.kwargs["records"] is records
    assert catalog_class.call_args.kwargs["catalog"] is catalog
    assert panel_class.call_args.kwargs["records"] is records
    assert catalog_class.call_args.kwargs["notifiers"] is notifiers_class.spy_return
    assert notifiers_class.call_args.args[0] is events.changes


@mark.usefixtures("real_settings_pages")
def test_registers_the_tasks_page(qtbot: QtBot) -> None:
    """The Tasks settings page (#202) is registered top-level, not under "Plugins" -- the same
    reasoning as the Logs page: a restart-time choice about the app's own queue, not a plugin's.

    **Test steps:**

    * construct a real ``MainWindow``
    * verify the settings dialog's page stack holds a ``TasksPage``
    """
    window = MainWindow()
    qtbot.addWidget(window)

    settings_dialog = window._MainWindow__settings_dialog  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dialog_ui = settings_dialog._SettingsDialog__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    stacked = [dialog_ui.page_stack.widget(index) for index in range(dialog_ui.page_stack.count())]
    pages = [area.widget() for area in stacked if isinstance(area, QScrollArea)]
    assert any(isinstance(page, TasksPage) for page in pages)


def test_restore_tasks_on_restart_brings_unfinished_work_back_queued(mocker: MockerFixture, qtbot: QtBot) -> None:
    """*Resume tasks on restart* on means unfinished work comes back ``queued``, not ``paused``.

    **Test steps:**

    * turn the setting on, leaving both clears off
    * construct a ``MainWindow``
    * verify ``store.restore`` was asked for ``queued``
    """
    restore_spy = mocker.patch("rehuco_agent.tasks.task_queue_store.TaskQueueStore.restore")

    def fake_load(self: TasksSettings, settings: object) -> None:
        del settings
        self.resume_on_restart = True

    mocker.patch.object(TasksSettings, "load", fake_load)

    window = MainWindow()
    qtbot.addWidget(window)

    restore_spy.assert_called_once()
    assert restore_spy.call_args.kwargs["unfinished_state"].value == "queued"  # pylint: disable=no-member


def test_a_start_finishes_the_replaced_moves_a_quit_stopped(mocker: MockerFixture, qtbot: QtBot) -> None:
    """The moves another place was chosen over are taken up once the queue is back (#743).

    **Test steps:**

    * construct a ``MainWindow``, noting what is restored and taken up
    * check the replaced moves were taken up after the queue was restored, and on that queue
    """
    calls = mocker.Mock()
    mocker.patch("rehuco_agent.tasks.task_queue_store.TaskQueueStore.restore", calls.restore)
    mocker.patch("rehuco_agent.main_window.finish_replaced", calls.finish)

    window = MainWindow()
    qtbot.addWidget(window)

    assert [call[0] for call in calls.mock_calls] == ["restore", "finish"]
    calls.finish.assert_called_once_with(window._MainWindow__task_queue)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def test_closing_the_window_pauses_waits_saves_and_shuts_down_the_task_queue(
    mocker: MockerFixture, qtbot: QtBot
) -> None:
    """The exit sequence runs, in order, before the window actually closes ([[appendices.task-queue#teardown]]).

    **Test steps:**

    * construct a real ``MainWindow`` with nothing dirty to prompt about
    * patch the queue's pause/wait_until_idle/shutdown and the store's save
    * close the window
    * verify all four ran, in order, the pause asked as the app's
    """
    window = MainWindow()
    qtbot.addWidget(window)
    queue = window._MainWindow__task_queue  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    store = window._MainWindow__task_queue_store  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    calls: list[str] = []
    mocker.patch.object(queue, "pause", side_effect=lambda *, by_app=False: calls.append(f"pause by_app={by_app}"))
    mocker.patch.object(queue, "wait_until_idle", side_effect=lambda: calls.append("wait") or True)
    mocker.patch.object(store, "save", side_effect=lambda: calls.append("save"))
    mocker.patch.object(queue, "shutdown", side_effect=lambda: calls.append("shutdown"))

    window.close()

    assert calls == ["pause by_app=True", "wait", "save", "shutdown"]  # the app's hold, not the user's (#763)


def at_risk_status(*, safely_interruptible: bool = True, persistable: bool = True) -> JobStatus:
    """An unfinished job status with the two declarations a quit prompt reads -- paused, so nothing runs and the
    question is the loss one alone (#770).

    :param safely_interruptible: whether stopping it part-way leaves nothing behind.
    :param persistable: whether it survives a restart.
    :returns: the status.
    """
    return JobStatus(
        serial=1,
        label="job",
        state=JobState.PAUSED,
        safely_interruptible=safely_interruptible,
        persistable=persistable,
    )


def stub_queue_jobs(window: MainWindow, mocker: MockerFixture, *statuses: JobStatus) -> None:
    """Make the window's task queue report exactly ``statuses``.

    Crafted statuses rather than real jobs: what the prompt reads is two booleans a job *declares*,
    and driving a real job into each combination would test the fake rather than the decision.

    :param window: the window whose queue to stub.
    :param mocker: the patcher.
    :param statuses: what the queue should report.
    """
    queue = window._MainWindow__task_queue  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    mocker.patch.object(queue, "jobs", return_value=statuses)


def answer_quit_question(mocker: MockerFixture, answer: str) -> list[str]:
    """Answer the quit question (:class:`~rehuco_agent.tasks.QuitQuestion`, #770) with the button reading ``answer``.

    A plain function patched over ``QMessageBox.exec``, which binds as a method: autospec on a Shiboken method is
    handed no box.

    :param mocker: the patcher.
    :param answer: the text of the button to press.
    :returns: the text of every question asked, as it is asked.
    """
    asked: list[str] = []

    def exec_box(box: QMessageBox) -> int:
        asked.append(box.text())
        for button in box.buttons():
            if button.text() == answer:
                button.click()
        return 0

    mocker.patch.object(QMessageBox, "exec", exec_box)
    return asked


def test_quitting_is_silent_when_every_unfinished_job_is_safe_and_saved(mocker: MockerFixture, qtbot: QtBot) -> None:
    """The common case raises no prompt at all -- being asked every time is the friction persistence
    exists to remove ([[appendices.task-queue#lifetime]]).

    **Test steps:**

    * stub the queue with an unfinished job that is both interruptible and persistable
    * close the window
    * verify no dialog appeared and the window closed
    """
    window = MainWindow()
    qtbot.addWidget(window)
    stub_queue_jobs(window, mocker, at_risk_status())
    asked = answer_quit_question(mocker, "Cancel")

    assert window.close()

    assert not asked


def test_quitting_is_silent_when_the_only_at_risk_jobs_have_already_finished(
    mocker: MockerFixture, qtbot: QtBot
) -> None:
    """A finished job is not about to lose anything, whatever it declared while it ran.

    **Test steps:**

    * stub the queue with a done job that is neither interruptible nor persistable
    * close the window
    * verify no dialog appeared
    """
    window = MainWindow()
    qtbot.addWidget(window)
    finished = JobStatus(serial=1, label="job", state=JobState.DONE, safely_interruptible=False, persistable=False)
    stub_queue_jobs(window, mocker, finished)
    asked = answer_quit_question(mocker, "Cancel")

    assert window.close()

    assert not asked


@mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"safely_interruptible": False}, "cannot be stopped part-way"),
        ({"persistable": False}, "will not be saved"),
    ],
)
def test_quitting_names_why_work_would_be_lost(
    mocker: MockerFixture, qtbot: QtBot, kwargs: dict[str, bool], expected: str
) -> None:
    """Each of the two ways work is lost gets its own line, so the prompt says which one applies.

    **Test steps:**

    * stub the queue with one unfinished job carrying the declaration under test
    * accept the prompt and close
    * verify the message named that reason
    """
    window = MainWindow()
    qtbot.addWidget(window)
    stub_queue_jobs(window, mocker, at_risk_status(**kwargs))
    asked = answer_quit_question(mocker, "Quit")

    window.close()

    assert len(asked) == 1
    assert expected in asked[0]


def test_refusing_the_quit_prompt_keeps_the_window_open_and_the_queue_running(
    mocker: MockerFixture, qtbot: QtBot
) -> None:
    """Answering Cancel aborts the close, leaving the queue untouched -- going back is how someone deals with the
    work on their own terms.

    **Test steps:**

    * stub the queue with an unsaveable unfinished job and answer Cancel
    * close the window
    * verify the close was refused and the queue was never shut down
    """
    window = MainWindow()
    qtbot.addWidget(window)
    stub_queue_jobs(window, mocker, at_risk_status(persistable=False))
    answer_quit_question(mocker, "Cancel")
    queue = window._MainWindow__task_queue  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    shutdown = mocker.patch.object(queue, "shutdown")

    assert not window.close()

    shutdown.assert_not_called()


def test_accepting_the_quit_prompt_shuts_the_queue_down_anyway(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Answering Quit goes ahead, losing what was named -- the choice was made knowingly.

    **Test steps:**

    * stub the queue with an uninterruptible unfinished job and answer Quit
    * close the window
    * verify the queue was shut down
    """
    window = MainWindow()
    qtbot.addWidget(window)
    stub_queue_jobs(window, mocker, at_risk_status(safely_interruptible=False))
    answer_quit_question(mocker, "Quit")
    queue = window._MainWindow__task_queue  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    shutdown = mocker.patch.object(queue, "shutdown")

    assert window.close()

    shutdown.assert_called_once()


def test_a_queue_that_will_not_settle_is_logged_rather_than_waited_on(
    mocker: MockerFixture, qtbot: QtBot, caplog: Any
) -> None:
    """A job ignoring its checkpoints must never turn quitting into a window that will not close.

    **Test steps:**

    * make ``wait_until_idle`` report that the queue never settled
    * close the window
    * verify a warning was logged and the window still closed
    """
    window = MainWindow()
    qtbot.addWidget(window)
    queue = window._MainWindow__task_queue  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    mocker.patch.object(queue, "wait_until_idle", return_value=False)

    with caplog.at_level(logging.WARNING, logger="rehuco_agent.main_window"):
        assert window.close()

    assert "did not settle" in caplog.text


@mark.parametrize(
    ("clear_done", "clear_failed", "kept"),
    [
        (False, False, ["done", "unclean", "failed", "canceled", "queued", "failed save"]),
        (True, False, ["unclean", "failed", "canceled", "queued", "failed save"]),
        (False, True, ["done", "canceled", "queued", "failed save"]),
        (True, True, ["canceled", "queued", "failed save"]),
    ],
)
def test_each_clear_on_restart_setting_drops_only_its_own_kind(
    mocker: MockerFixture, qtbot: QtBot, clear_done: bool, clear_failed: bool, kept: list[str]
) -> None:
    """The two clears are independent, and **a canceled job survives every combination** -- it was
    stopped on purpose and is the likeliest of the three to be retried. **So does a failed save** (#497): it still
    holds the edits it could not land.

    **Test steps:**

    * stand in a saved queue holding one job of each finished state, a done one that was not clean (#712, swept
      with the failed ones), plus one queued and one failed save
    * set each combination of the two clear settings
    * verify exactly the expected jobs reached ``restore``
    """
    saved = [
        {"kind": "x", "label": "done", "job_state": "done", "state": {}},
        {"kind": "x", "label": "unclean", "job_state": "done", "state": {}, "clean": False},
        {"kind": "x", "label": "failed", "job_state": "failed", "state": {}},
        {"kind": "x", "label": "canceled", "job_state": "canceled", "state": {}},
        {"kind": "x", "label": "queued", "job_state": "queued", "state": {}},
        {"kind": SAVE_RECORD_KIND, "label": "failed save", "job_state": "failed", "state": {}},
    ]
    mocker.patch("rehuco_agent.tasks.task_queue_store.TaskQueueStore.read_items", return_value=saved)
    restore = mocker.patch("rehuco_agent.tasks.task_queue_store.TaskQueueStore.restore")

    def fake_load(self: TasksSettings, settings: object) -> None:
        del settings
        self.clear_done_on_restart = clear_done
        self.clear_failed_on_restart = clear_failed

    mocker.patch.object(TasksSettings, "load", fake_load)

    window = MainWindow()
    qtbot.addWidget(window)

    restore.assert_called_once()
    assert [item["label"] for item in restore.call_args.args[0]] == kept


def test_the_clear_failed_setting_keeps_a_failed_task_others_wait_for(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A failed parent with a child still saved is not swept, since its child would be dropped with it and nobody is
    there to answer (#767); one with none goes as before.

    **Test steps:**

    * stand in a saved queue holding a failed parent with a queued child, a failed job with none, and junk where a
      hand-edited file has a parent and a uid that are no text
    * turn the clear-failed setting on
    * verify the parent and its child reached ``restore`` and the lone failed job did not
    """
    saved = [
        {"kind": "x", "label": "parent", "job_state": "failed", "state": {}, "uid": "p"},
        {"kind": "x", "label": "child", "job_state": "queued", "state": {}, "uid": "c", "parent": "p"},
        {"kind": "x", "label": "lone", "job_state": "failed", "state": {}, "uid": "l"},
        {"kind": "x", "label": "junk", "job_state": "failed", "state": {}, "uid": [], "parent": []},
    ]
    mocker.patch("rehuco_agent.tasks.task_queue_store.TaskQueueStore.read_items", return_value=saved)
    restore = mocker.patch("rehuco_agent.tasks.task_queue_store.TaskQueueStore.restore")

    def fake_load(self: TasksSettings, settings: object) -> None:
        del settings
        self.clear_failed_on_restart = True

    mocker.patch.object(TasksSettings, "load", fake_load)

    window = MainWindow()
    qtbot.addWidget(window)

    assert [item["label"] for item in restore.call_args.args[0]] == ["parent", "child"]


def test_the_library_scan_kind_is_registered_before_the_saved_queue_is_read(
    mocker: MockerFixture, qtbot: QtBot
) -> None:
    """A saved library scan can only come back if its kind is known when the queue file is read (#683).

    **Test steps:**

    * spy on the registration and on the reading of the queue file, in the order they are called
    * construct a window
    * verify the kind was registered once, before the file was read
    """
    calls: list[str] = []
    mocker.patch("rehuco_agent.main_window.register_library_scan_kind", side_effect=lambda: calls.append("register"))

    def read_items(self: object) -> list[dict[str, object]]:
        del self
        calls.append("read")
        return []

    mocker.patch("rehuco_agent.tasks.task_queue_store.TaskQueueStore.read_items", read_items)

    window = MainWindow()
    qtbot.addWidget(window)

    assert calls == ["register", "read"]


def test_restored_unfinished_work_comes_back_held_unless_resuming_is_asked_for(
    mocker: MockerFixture, qtbot: QtBot
) -> None:
    """Held is the default, so a restarted app comes up with nothing running.

    **Test steps:**

    * construct a window with the resume setting left off
    * verify ``restore`` was asked for the paused state
    """
    restore = mocker.patch("rehuco_agent.tasks.task_queue_store.TaskQueueStore.restore")

    window = MainWindow()
    qtbot.addWidget(window)

    restore.assert_called_once()
    assert restore.call_args.kwargs["unfinished_state"] is JobState.PAUSED


def test_close_event_saves_the_tasks_dock_s_nested_layout(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Closing the app saves the Tasks dock's own sub-dock layout, not just the outer one (#276).

    The outer layout records where the Tasks dock sits, and its entry carries what the *nested* shell looks
    like inside (#102).

    **Test steps:**

    * construct ``MainWindow``
    * mock ``MainWindowSettings.save`` and dispatch a close event
    * verify the Tasks dock's entry carries the shell's own state
    """
    window = MainWindow()
    qtbot.addWidget(window)
    save = mocker.patch.object(MainWindowSettings, "save")
    event = QCloseEvent()

    window.closeEvent(event)

    window_settings = window._MainWindow__window_settings  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    entry = layout_entry(window_settings.outer_layout, TASK_QUEUE_DOCK_OBJECT_NAME)
    assert base64.b64decode(entry["state"]) == task_queue_dock(window).widget().save_state()
    save.assert_called_once()


def test_the_tasks_dock_s_nested_layout_is_restored_on_start(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A restart brings the Tasks dock's Log sub-dock back open if that is how it was left (#276).

    **Test steps:**

    * open the Log sub-dock on one window's Tasks shell and save that window's state
    * seed ``MainWindowSettings.load`` with its outer layout and construct a second window
    * verify the sub-dock came back open
    """
    source = MainWindow()
    qtbot.addWidget(source)
    source_widget = task_queue_dock(source).widget()
    source_log_dock = source_widget._TaskQueueWidget__log_dock  # type: ignore[attr-defined]  # pylint: disable=protected-access
    source_log_dock.toggleView(True)
    source._MainWindow__save_window_state()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    saved = source._MainWindow__window_settings.outer_layout  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    def fake_load(self: MainWindowSettings, path: object = None) -> None:
        del path
        self.outer_layout = saved

    mocker.patch.object(MainWindowSettings, "load", fake_load)

    window = MainWindow()
    qtbot.addWidget(window)

    widget = task_queue_dock(window).widget()
    log_dock = widget._TaskQueueWidget__log_dock  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert log_dock.isClosed() is False


# endregion


# region pinned docks (#279)

MAIN_DOCK_NAMES: Final = (
    DOCUMENTS_DOCK_OBJECT_NAME,
    REHUCO_DOCK_OBJECT_NAME,
    BROWSERS_DOCK_OBJECT_NAME,
    LOG_DOCK_OBJECT_NAME,
    TASK_QUEUE_DOCK_OBJECT_NAME,
    SETTINGS_DIALOG_OBJECT_NAME,
)
"""The window's six own docks -- the set pinning is an affordance of."""

PIN_BUTTON_WAIT: Final = 10_000
"""How long a wait for the pin-button suppressor is given. Generous on purpose: the suppressor's hide
is deferred by one turn of the event loop, and the first wait in a Qt test can spend seconds draining
a backlog of ``deleteLater`` calls left by earlier tests, so the gate has to outlast that rather than
the work it is actually waiting for."""


@fixture(autouse=True)
def auto_hide_flags() -> Iterator[None]:
    """Turn QtAds' pinning on for the duration of one test, and put the flags back afterward.

    The flags are a `CDockManager` **static**, normally set in ``Application.show_main_window`` --
    which these tests never run -- and leaving them on would decide the behavior of every later test
    in the session. New areas honor a flag set after the first manager was built (verified), so this
    needs no session-wide ordering.
    """
    previous = QtAds.CDockManager.autoHideConfigFlags()
    flags = QtAds.CDockManager.eAutoHideFlag
    QtAds.CDockManager.setAutoHideConfigFlags(flags.DefaultAutoHideConfig | flags.AutoHideShowOnMouseOver)
    yield
    QtAds.CDockManager.setAutoHideConfigFlags(previous)


def main_dock(window: MainWindow, name: str) -> Any:
    """Find one of the window's own docks on the outer manager by object name.

    :param window: the window to read.
    :param name: the dock's object name.
    :returns: the dock.
    """
    dock_manager = window._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    return dock_manager.findDockWidget(name)


def test_every_main_dock_is_pinnable(qtbot: QtBot) -> None:
    """All six of the window's own docks can be collapsed into a sidebar (#279).

    One flag, set the same way in all four builders since #307 made the Settings dock a plain
    ``CDockWidget`` like its three siblings -- it used to be the exception, turning pinning on by hand
    after a framework that knew nothing of sidebars had built it.

    **Test steps:**

    * construct a real ``MainWindow``
    * verify each of the four docks carries ``DockWidgetPinnable``
    """
    window = MainWindow()
    qtbot.addWidget(window)

    pinnable = QtAds.CDockWidget.DockWidgetFeature.DockWidgetPinnable

    assert [bool(main_dock(window, name).features() & pinnable) for name in MAIN_DOCK_NAMES] == [True] * 6


def dict_backed_settings(settings: Any) -> dict[str, Any]:
    """Give the mocked ``persistent_settings()`` real, group-aware storage for one test.

    :func:`mock_persistent_settings` hands back a ``MagicMock`` whose ``value`` returns the default it
    was asked for -- right for the windows that must not read anything, and useless for a test about
    something *surviving* a save and a load. This wires the four calls that matter onto one dict,
    honoring ``beginGroup`` so each dock's key stays its own (without it every handler would write the
    same bare ``pin_side`` and the test would pass for the wrong reason).

    :param settings: the ``QSettings`` stand-in to wire up -- ``mock_persistent_settings.return_value``.
    :returns: the backing dict, for asserting on what was written.
    """
    store: dict[str, Any] = {}
    state = {"group": ""}
    settings.beginGroup.side_effect = lambda name: state.__setitem__("group", f"{name}/")
    settings.endGroup.side_effect = lambda: state.__setitem__("group", "")
    settings.setValue.side_effect = lambda key, value: store.__setitem__(state["group"] + key, value)
    settings.remove.side_effect = lambda key: store.pop(state["group"] + key, None)
    settings.value.side_effect = lambda key, default=None, type=None: store.get(  # noqa: A002
        state["group"] + key, default
    )
    return store


def test_every_main_dock_starts_on_the_default_sidebar(qtbot: QtBot) -> None:
    """A dock nobody has pinned yet sends its first pin to :data:`DEFAULT_PIN_SIDE` (#279).

    **Test steps:**

    * construct a real ``MainWindow`` with nothing remembered
    * verify every main dock's preferred sidebar is the default one
    """
    window = MainWindow()
    qtbot.addWidget(window)

    sides = [main_dock(window, name).preferredAutoHideSideBarLocation() for name in MAIN_DOCK_NAMES]

    assert sides == [DEFAULT_PIN_SIDE] * 6


def test_a_dock_dropped_on_a_sidebar_pins_back_there(qtbot: QtBot) -> None:
    """Unpinning and re-pinning returns a dock to where the user last put it, not to the default (#279).

    The bug this memory exists for. Exercised through
    ``CDockManager.addAutoHideDockWidget(location, dock)`` -- the entry point a drop overlay calls with
    the border it was dropped on -- rather than a synthesized mouse drag, which offscreen cannot
    deliver. QtAds writes back none of this itself: the preferred side it would otherwise keep is the
    default, and the button reads only that.

    **Test steps:**

    * construct a real ``MainWindow`` and drop the Log dock on the right-hand sidebar
    * unpin it, then pin it again the way its title-bar button does
    * verify it landed on the right both times
    """
    window = MainWindow()
    qtbot.addWidget(window)
    log = log_dock(window)
    log.toggleView(True)
    dock_manager = window._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dock_manager.addAutoHideDockWidget(QtAds.SideBarRight, log)
    assert log.autoHideLocation() == QtAds.SideBarRight

    log.setAutoHide(False)
    log.setAutoHide(True)

    assert log.autoHideLocation() == QtAds.SideBarRight


def test_the_remembered_side_survives_a_restart(qtbot: QtBot, mock_persistent_settings: Any) -> None:
    """Where a dock was last pinned is written on close and picked up by the next window (#279).

    Asserted with the dock left **unpinned** at close, which is the case the saved layout cannot cover
    on its own: a layout that records no pin says nothing about where the next one should go.

    **Test steps:**

    * back the settings stand-in with real storage
    * pin one window's Log dock to the right, unpin it, and close the window
    * construct a second window against the same storage
    * verify its Log dock pins to the right without being told
    """
    store = dict_backed_settings(mock_persistent_settings.return_value)
    source = MainWindow()
    qtbot.addWidget(source)
    source_log = log_dock(source)
    source_log.toggleView(True)
    source_manager = source._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    source_manager.addAutoHideDockWidget(QtAds.SideBarRight, source_log)
    source_log.setAutoHide(False)
    source.closeEvent(QCloseEvent())
    assert store[f"{DOCK_PIN_SIDES_GROUP}/{LOG_DOCK_OBJECT_NAME}/{PIN_SIDE_KEY}"] == "right"

    window = MainWindow()
    qtbot.addWidget(window)

    assert log_dock(window).preferredAutoHideSideBarLocation() == QtAds.SideBarRight


def test_a_dock_nobody_pinned_stores_no_side(qtbot: QtBot, mock_persistent_settings: Any) -> None:
    """A dock nobody has pinned writes no key at all, rather than today's default (#279).

    What keeps :data:`DEFAULT_PIN_SIDE` the authority for such a dock: a stored ``left`` would read as
    a choice the user made, and a later change to that constant would reach fresh installs only.

    **Test steps:**

    * construct a real ``MainWindow``, pin only the Log dock, and close it
    * verify the Log dock's side was written and the Tasks dock's key was removed
    """
    window = MainWindow()
    qtbot.addWidget(window)
    log = log_dock(window)
    log.toggleView(True)
    log.setAutoHide(True)

    window.closeEvent(QCloseEvent())

    settings = mock_persistent_settings.return_value
    written = {call.args[0] for call in settings.setValue.call_args_list}
    removed = {call.args[0] for call in settings.remove.call_args_list}
    assert PIN_SIDE_KEY in written
    assert PIN_SIDE_KEY in removed


def test_pinning_the_log_dock_puts_it_in_the_sidebar(qtbot: QtBot) -> None:
    """Pinning collapses a dock into a sidebar tab naming it (#279).

    **Test steps:**

    * construct a real ``MainWindow`` and reveal the Log dock
    * pin it
    * verify the configured sidebar holds one tab, titled after the dock
    """
    window = MainWindow()
    qtbot.addWidget(window)
    log = log_dock(window)
    log.toggleView(True)

    log.setAutoHide(True)

    dock_manager = window._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    side_bar = dock_manager.autoHideSideBar(QtAds.SideBarLeft)
    assert log.isAutoHide()
    assert side_bar.count() == 1
    assert side_bar.tab(0).text() == LOG_DOCK_TITLE


def test_a_pinned_dock_still_reads_as_open(qtbot: QtBot) -> None:
    """A pinned dock is put away, not closed -- so the ``View`` menu must still tick it (#279, #79).

    Both readings are asserted, because both are consulted: the dock's own ``isClosed()`` and the
    toggle action's checked state, which is what the menu companion mirrors.

    **Test steps:**

    * construct a real ``MainWindow``, reveal the Log dock and pin it
    * verify it reads as not closed, and its toggle action stays checked
    """
    window = MainWindow()
    qtbot.addWidget(window)
    log = log_dock(window)
    log.toggleView(True)

    log.setAutoHide(True)

    assert log.isClosed() is False
    assert log.toggleViewAction().isChecked() is True


def test_toggling_a_pinned_dock_off_and_on_leaves_it_pinned(qtbot: QtBot) -> None:
    """The toolbar toggle puts a pinned dock away and brings it back **still pinned** (#279).

    Which is what the toggle should do: it answers "is this dock in play", and pinning is where a
    dock in play sits -- so hiding one is not a decision to un-pin it. Asserted rather than assumed,
    because the toggle action is QtAds' own and its reading of a pinned dock is the thing #279 had to
    check ([[appendices.qt-ads#auto-hide-toggle-view]]).

    **Test steps:**

    * construct a real ``MainWindow``, reveal the Log dock and pin it
    * trigger its toggle action twice, letting the queued work between them run
    * verify it is back, still pinned to the same sidebar, and its tab is there again
    """
    window = MainWindow()
    qtbot.addWidget(window)
    log = log_dock(window)
    log.toggleView(True)
    log.setAutoHide(True)
    action = log.toggleViewAction()

    action.trigger()
    QApplication.processEvents()
    action.trigger()
    QApplication.processEvents()

    dock_manager = window._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert log.isClosed() is False
    assert log.isAutoHide() is True
    assert log.autoHideLocation() == QtAds.SideBarLeft
    assert dock_manager.autoHideSideBar(QtAds.SideBarLeft).count() == 1


def test_opening_a_file_slides_a_collapsed_pinned_documents_dock_out(mocker: MockerFixture, qtbot: QtBot) -> None:
    """An open reaches a document even when the Documents dock is pinned and collapsed (#279, #268).

    #268's guarantee is that any open *shows* the dock. A pinned dock collapsed into its sidebar tab
    is as invisible as a closed one, and the reveal's ``toggleView(True)`` is QtAds' own -- so whether
    it expands an auto-hide container, rather than treating a not-closed dock as already shown, is
    exactly what this pins.

    **Test steps:**

    * construct ``MainWindow``, pin its Documents dock and collapse the sidebar container
    * ``open_file`` with a mocked ``DocumentsDock.open_document``
    * verify the dock is still pinned, and its auto-hide container is expanded (no longer hidden)

    ``isHidden()``, not ``isVisible()``: the window is never shown here, like every ``MainWindow``
    test, and under an unshown ancestor ``isVisible()`` is false whatever the container is doing.
    """
    mocker.patch("rehuco_agent.main_window.DocumentsDock.open_document")
    window = MainWindow()
    qtbot.addWidget(window)
    docs = documents_dock_widget(window)
    docs.setAutoHide(True)
    QApplication.processEvents()
    docs.autoHideDockContainer().collapseView(True)
    QApplication.processEvents()
    assert docs.autoHideDockContainer().isHidden() is True

    window.open_file("a.rehu")
    QApplication.processEvents()

    assert docs.isAutoHide() is True
    assert docs.autoHideDockContainer().isHidden() is False


def test_a_pinned_layout_survives_a_restart(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Which docks are pinned, and where, is part of the saved outer layout (#279).

    **Test steps:**

    * pin one window's Log dock and capture its outer layout through ``closeEvent``
    * seed ``MainWindowSettings.load`` with that layout and construct a second window
    * verify the Log dock comes back pinned to the same sidebar
    """
    source = MainWindow()
    qtbot.addWidget(source)
    source_log = log_dock(source)
    source_log.toggleView(True)
    source_log.setAutoHide(True)
    source.closeEvent(QCloseEvent())
    source_settings = source._MainWindow__window_settings  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    saved = source_settings.outer_layout

    def fake_load(self: MainWindowSettings, path: object = None) -> None:
        del path
        self.outer_layout = saved

    mocker.patch.object(MainWindowSettings, "load", fake_load)

    window = MainWindow()
    qtbot.addWidget(window)

    restored = log_dock(window)
    assert restored.isAutoHide() is True
    assert restored.autoHideLocation() == QtAds.SideBarLeft


def test_the_tasks_shells_sub_docks_are_not_pinnable(qtbot: QtBot) -> None:
    """Pinning stays a main-window affordance: a nested shell's sub-docks carry no pin button (#279).

    The nested manager's button comes from the same process-wide flag as the window's own, so this is
    what `QtAdsAutoHideButtonSuppressor` is installed for -- and the main Tasks dock's own button
    staying put is asserted beside it, since a suppressor that reached too far would look identical
    otherwise.

    **Test steps:**

    * construct a real ``MainWindow`` and reveal the Tasks dock and its Log sub-dock
    * verify both sub-dock areas' pin buttons end up hidden
    * verify the Tasks dock's own area still has one
    """
    window = MainWindow()
    qtbot.addWidget(window)
    tasks = task_queue_dock(window)
    tasks.toggleView(True)
    widget = tasks.widget()
    inner = widget._TaskQueueWidget__dock_manager  # type: ignore[attr-defined]  # pylint: disable=protected-access
    widget._TaskQueueWidget__log_dock.toggleView(True)  # type: ignore[attr-defined]  # pylint: disable=protected-access

    qtbot.waitUntil(
        lambda: (
            len(inner.openedDockAreas()) == 2
            and all(area.titleBarButton(QtAds.TitleBarButtonAutoHide).isHidden() for area in inner.openedDockAreas())
        ),
        timeout=PIN_BUTTON_WAIT,
    )

    assert not tasks.dockAreaWidget().titleBarButton(QtAds.TitleBarButtonAutoHide).isHidden()


def pinned_settings_layout(window: MainWindow, open_dock: bool) -> dict[str, Any]:
    """Pin ``window``'s Settings dock into the main container's left sidebar and return the layout
    that saves (#306).

    ``addAutoHideDockWidget``, not ``dock.setAutoHide(True)``: the latter pins into the dock's own
    ``dockContainer()``, which for a floating dock is that floating window's sidebar rather than the
    main window's -- the wrong container entirely, and not the one the bug needs.

    ``__save_window_state()`` rather than ``closeEvent``, which would take the whole window down --
    the task queue included -- for a layout this only needs one method to produce.

    :param window: the window to pin and read.
    :param open_dock: whether the dock is left open (pinned and in play) or closed afterward.
    :returns: the saved outer dock layout.
    """
    dock_manager = window._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dock = main_dock(window, SETTINGS_DIALOG_OBJECT_NAME)
    dock.toggleView(True)
    dock_manager.addAutoHideDockWidget(QtAds.SideBarLeft, dock)
    QApplication.processEvents()
    dock.toggleView(open_dock)
    window._MainWindow__save_window_state()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    return window._MainWindow__window_settings.outer_layout  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def test_restoring_a_sidebar_pinned_settings_dock_creates_no_floating_window(
    mocker: MockerFixture, qtbot: QtBot
) -> None:
    """A launch whose saved layout pins the Settings dock to a sidebar builds no floating container
    at all -- the empty window that used to flash ahead of the main window (#306).

    The dock is placed **docked** and never floated by the window at all (#307), precisely so that
    nothing exists for QtAds' sidebar restore path to abandon: it is the one path
    that does not retire the container it took the dock out of, and the leftover then passes
    ``CDockManager::showEvent``'s own guard because it still holds one stale open area
    ([[appendices.qt-ads#auto-hide-abandoned-float]]).

    Asserted as *never created* rather than *not visible*, which is both stronger and what lets this
    keep the module's never-``show()`` rule. Through ``findChildren`` rather than
    ``dockManager().floatingWidgets()``: the manager has already dropped the container Qt still
    parents, so the manager's own list can be blind to the thing under test.

    **Test steps:**

    * pin one window's Settings dock into the left sidebar and capture the layout it saves
    * seed ``MainWindowSettings.load`` with that layout and construct a second window
    * verify the second window holds no floating container, and its Settings dock is pinned
    """
    first = MainWindow()
    qtbot.addWidget(first)
    saved = pinned_settings_layout(first, open_dock=True)

    def fake_load(self: MainWindowSettings, path: object = None) -> None:
        del path
        self.outer_layout = saved

    mocker.patch.object(MainWindowSettings, "load", fake_load)

    second = MainWindow()
    qtbot.addWidget(second)

    assert second.findChildren(QtAds.CFloatingDockContainer) == []
    assert main_dock(second, SETTINGS_DIALOG_OBJECT_NAME).isAutoHide() is True


def test_a_closed_pinned_settings_dock_restores_closed_and_pinned(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A Settings dock saved pinned *and* put away comes back both -- with still no floating
    container built along the way (#306, #55).

    The intersection of the two: #55's guarantee is that the layout restore has the last word on
    visibility, and #306's is that a sidebar placement leaves no window behind. A fix for one that
    floated the dock whenever it read as closed would satisfy neither.

    **Test steps:**

    * pin one window's Settings dock into the left sidebar, toggle it off, and capture the layout
    * seed ``MainWindowSettings.load`` with that layout and construct a second window
    * verify the second window's dock is closed, still pinned, and built no floating container
    """
    first = MainWindow()
    qtbot.addWidget(first)
    saved = pinned_settings_layout(first, open_dock=False)

    def fake_load(self: MainWindowSettings, path: object = None) -> None:
        del path
        self.outer_layout = saved

    mocker.patch.object(MainWindowSettings, "load", fake_load)

    second = MainWindow()
    qtbot.addWidget(second)

    restored = main_dock(second, SETTINGS_DIALOG_OBJECT_NAME)
    assert restored.isClosed() is True
    assert restored.isAutoHide() is True
    assert second.findChildren(QtAds.CFloatingDockContainer) == []


def test_a_floating_settings_dock_waits_for_the_main_window(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A Settings dock saved *floating and open* does not reach the screen before the window that
    owns it -- it comes up with :meth:`MainWindow.raise_and_activate`, above it (#306).

    The sibling of the sidebar case, and the one no amount of placement fixes: here the layout is
    right and the dock genuinely belongs in a window of its own, but
    the layout restore shows that window the instant it floats the dock, and the restore
    has to run during ``__init__`` for the layout to land at all (#55). So the container is held back
    instead -- by `QtAdsFloatingShowGuard` while it is being created, which is what stops the native
    window ever being mapped, then on the same list ``hide_to_tray`` uses. A lone floated dock may not be
    shown during construction at all (QtAds parks a freshly floated container until its manager is shown),
    and then the guard around ``raise_and_activate``'s own show is what catches it; either way it waits.

    Asserted through ``raise_and_activate`` rather than ``show()`` because that is how the app itself
    comes up (`Application.show_main_window`, `TrayIcon`), and it is what puts the docks back.

    The dock is floated **by hand** here, standing in for the user dragging it out: since #307 the
    window places it docked and never floats it itself, so a floating one in a saved layout is
    always a choice the user made. That it is Settings is incidental -- any dock the user tears out
    can be saved this way.

    **Test steps:**

    * float one window's Settings dock out, open, and capture the layout it saves
    * seed ``MainWindowSettings.load`` with that layout and construct a second window
    * verify its container exists but is not visible
    * ``raise_and_activate`` and verify the floating dock is now up, and nothing is left waiting
    """
    first = MainWindow()
    qtbot.addWidget(first)
    float_open_settings_dock(first)
    first._MainWindow__save_window_state()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    saved = first._MainWindow__window_settings.outer_layout  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    def fake_load(self: MainWindowSettings, path: object = None) -> None:
        del path
        self.outer_layout = saved

    mocker.patch.object(MainWindowSettings, "load", fake_load)

    second = MainWindow()
    qtbot.addWidget(second)

    container = main_dock(second, SETTINGS_DIALOG_OBJECT_NAME).floatingDockContainer()
    deferred = second._MainWindow__floating_docks_hidden_with_window  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert container is not None
    assert container.isVisible() is False

    second.raise_and_activate()

    assert container.isVisible() is True
    assert deferred == []


def test_a_restored_floating_dock_shows_after_the_main_window(mocker: MockerFixture, qtbot: QtBot) -> None:
    """The ordering guarantee, asserted on the events themselves rather than on visibility: the
    container's first *real* show comes after the main window's (#306).

    The sibling assertion to the test above, and the reason the guard is armed around
    ``raise_and_activate``'s show as well as around construction. QtAds can show a floating container
    from ``CDockManager::showEvent``, which fires while the owning window is still showing its
    children -- ahead of its own native window, measured on a real plugin.

    Telling a guarded show (attribute set, nothing mapped) from a real one is what makes this
    assertable at all: offscreen never paints, so the event order is what there is to read.

    **Test steps:**

    * float one window's Settings dock out, open, and capture the layout it saves
    * seed that layout and construct a second ``MainWindow`` under a spy recording every top-level
      ``Show`` and whether it was guarded
    * ``raise_and_activate`` and verify the container's first real show follows the window's
    """
    first = MainWindow()
    qtbot.addWidget(first)
    float_open_settings_dock(first)
    first._MainWindow__save_window_state()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    saved = first._MainWindow__window_settings.outer_layout  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    def fake_load(self: MainWindowSettings, path: object = None) -> None:
        del path
        self.outer_layout = saved

    mocker.patch.object(MainWindowSettings, "load", fake_load)
    shows: list[tuple[str, bool]] = []

    class ShowSpy(QObject):
        """Records each top-level ``Show`` with whether the guard had already marked it off-screen."""

        def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
            if event.type() == QEvent.Type.Show and isinstance(watched, QWidget) and watched.isWindow():
                shows.append((type(watched).__name__, watched.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)))
            return False

    spy = ShowSpy()
    app = QApplication.instance()
    assert app is not None
    app.installEventFilter(spy)
    try:
        window = MainWindow()
        qtbot.addWidget(window)
        window.raise_and_activate()
    finally:
        app.removeEventFilter(spy)

    container = main_dock(window, SETTINGS_DIALOG_OBJECT_NAME).floatingDockContainer()
    assert container is not None
    assert container.isVisible() is True
    real_shows = [name for name, guarded in shows if not guarded]
    assert real_shows.index("MainWindow") < real_shows.index("CFloatingDockContainer")


def test_a_restored_floating_dock_is_shown_at_once_with_the_window_on_windows(
    mocker: MockerFixture, qtbot: QtBot
) -> None:
    """On Windows, the window and each floating container put back by ``raise_and_activate`` are each
    shown with the desktop's open animation off and painted right after -- all before the window is
    raised -- so the dock neither sits empty over the window until the event loop drains nor fades in
    a beat behind it (#308).

    Only the *calls* are assertable here: the deferred paint is a ``WM_PAINT`` scheduling fact of the
    real ``windows`` plugin and the fade is the desktop's, neither of which offscreen reproduces, so
    the frame-by-frame check on a real launch is what confirms the effect and this pins the wiring
    that produces it.

    Same platform trap as ``test_raise_and_activate_forces_foreground_on_windows``: the window is built
    with the real platform still in effect, and ``sys.platform`` is faked only afterward.

    **Test steps:**

    * float one window's Settings dock out, open, and capture the layout it saves
    * seed that layout and construct a second window with the real platform in effect
    * fake ``sys.platform`` to ``"win32"``, mock the three Windows-only helpers plus both ``show``\\ s
      and the window's ``raise_``, all on one recorder
    * ``raise_and_activate`` and verify the order: each show bracketed by the transition context and
      followed by its paint, then raise, then force foreground
    """
    first = MainWindow()
    qtbot.addWidget(first)
    float_open_settings_dock(first)
    first._MainWindow__save_window_state()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    saved = first._MainWindow__window_settings.outer_layout  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    def fake_load(self: MainWindowSettings, path: object = None) -> None:
        del path
        self.outer_layout = saved

    mocker.patch.object(MainWindowSettings, "load", fake_load)
    second = MainWindow()
    qtbot.addWidget(second)
    container = main_dock(second, SETTINGS_DIALOG_OBJECT_NAME).floatingDockContainer()
    assert container is not None

    mocker.patch("rehuco_agent.main_window.sys.platform", "win32")
    recorder = mocker.MagicMock()
    # wrapping the real show: a restored floating container may be parked by QtAds until its manager is
    # shown, and it is then the window's own show that brings it up, for the guard to hand back
    recorder.attach_mock(mocker.patch.object(second, "show", wraps=second.show), "show")
    recorder.attach_mock(mocker.patch.object(container, "show"), "container_show")
    recorder.attach_mock(mocker.patch.object(second, "raise_"), "raise_")
    recorder.attach_mock(mocker.patch("borco_pyside.platforms.windows.window_painting.paint_now"), "paint_now")
    recorder.attach_mock(
        mocker.patch("borco_pyside.platforms.windows.window_activation.force_foreground"), "force_foreground"
    )

    @contextmanager
    def fake_no_fade(window: QWidget) -> Generator[None]:
        recorder.no_fade_enter(window)
        yield
        recorder.no_fade_exit(window)

    mocker.patch("borco_pyside.platforms.windows.window_transitions.open_transition_disabled", fake_no_fade)

    second.raise_and_activate()

    assert recorder.mock_calls == [
        mocker.call.no_fade_enter(second),
        mocker.call.show(),
        mocker.call.paint_now(second),
        mocker.call.no_fade_exit(second),
        mocker.call.no_fade_enter(container),
        mocker.call.container_show(),
        mocker.call.paint_now(container),
        mocker.call.no_fade_exit(container),
        mocker.call.raise_(),
        mocker.call.force_foreground(second),
    ]


def test_a_restored_floating_dock_is_shown_plainly_elsewhere(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Off Windows, neither Windows-only helper is reached for the window or a restored floating dock:
    the deferred first paint and the per-window fade are the Windows desktop's, and both helpers are
    Windows-only calls (#308).

    **Test steps:**

    * float one window's Settings dock out, open, and capture the layout it saves
    * seed that layout, fake ``sys.platform`` to ``"linux"``, construct a second window
    * ``raise_and_activate`` and verify the container came up and neither helper was called
    """
    first = MainWindow()
    qtbot.addWidget(first)
    float_open_settings_dock(first)
    first._MainWindow__save_window_state()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    saved = first._MainWindow__window_settings.outer_layout  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    def fake_load(self: MainWindowSettings, path: object = None) -> None:
        del path
        self.outer_layout = saved

    mocker.patch.object(MainWindowSettings, "load", fake_load)
    mocker.patch("rehuco_agent.main_window.sys.platform", "linux")
    paint_now = mocker.patch("borco_pyside.platforms.windows.window_painting.paint_now")
    no_fade = mocker.patch("borco_pyside.platforms.windows.window_transitions.open_transition_disabled")
    second = MainWindow()
    qtbot.addWidget(second)
    container = main_dock(second, SETTINGS_DIALOG_OBJECT_NAME).floatingDockContainer()
    assert container is not None

    second.raise_and_activate()

    assert container.isVisible() is True
    paint_now.assert_not_called()
    no_fade.assert_not_called()


@mark.parametrize("closed", [False, True], ids=["open", "closed"])
def test_catalog_docks_tabbed_in_one_floating_window_restore_together(
    mocker: MockerFixture, qtbot: QtBot, closed: bool
) -> None:
    """The Browsers and Root Catalog docks tabbed together in a floating window come back in one floating window, held
    back for the main window like any restored floating dock (#102, #488) -- and, every dock in it closed, kept off
    the screen when the main window shows (#624).

    The case the opaque layout lost: a floating window the outer manager had stopped tracking was not saved at all.
    The closed case is the empty floating window a start used to show: the guard handed the container back with the
    open ones, and ``raise_and_activate`` showed it with nothing in it.

    **Test steps:**

    * float one window's Browsers dock, tab the Root Catalog dock into its window, close both when ``closed``, and
      save the window state
    * seed ``MainWindowSettings.load`` with that layout and construct a second window
    * verify both docks are in one floating container, open or closed as saved, held back until
      ``raise_and_activate``, which shows it only while its docks are open
    """
    first = MainWindow()
    qtbot.addWidget(first)
    dock_manager = first._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    browsers = main_dock(first, BROWSERS_DOCK_OBJECT_NAME)
    rehuco = main_dock(first, REHUCO_DOCK_OBJECT_NAME)
    dock_manager.addDockWidgetFloating(browsers)
    rehuco.toggleView(True)
    dock_manager.addDockWidget(QtAds.CenterDockWidgetArea, rehuco, browsers.dockAreaWidget())
    assert rehuco.floatingDockContainer() is browsers.floatingDockContainer() is not None
    if closed:
        browsers.toggleView(False)
        rehuco.toggleView(False)
    first._MainWindow__save_window_state()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    saved = first._MainWindow__window_settings.outer_layout  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    def fake_load(self: MainWindowSettings, path: object = None) -> None:
        del path
        self.outer_layout = saved

    mocker.patch.object(MainWindowSettings, "load", fake_load)

    second = MainWindow()
    qtbot.addWidget(second)

    restored_browsers = main_dock(second, BROWSERS_DOCK_OBJECT_NAME)
    restored_rehuco = main_dock(second, REHUCO_DOCK_OBJECT_NAME)
    container = restored_browsers.floatingDockContainer()
    assert container is not None
    assert restored_rehuco.floatingDockContainer() is container
    assert restored_browsers.isClosed() is closed
    assert restored_rehuco.isClosed() is closed
    assert container.isVisible() is False

    second.raise_and_activate()

    assert container.isVisible() is not closed


# endregion


# region maximizing an outer dock over the window (#341)


def test_the_outer_tabs_draw_their_close_glyph(qtbot: QtBot) -> None:
    """The outer manager's own tabs get the close glyph a tracker draws (#341).

    That manager hosts every nested tracker's stylesheet, whose close-button rule zeroes the icon on
    every tab under it -- its own included -- so without a tracker of its own the outer [x] was an
    empty hit area (measured on screen).

    **Test steps:**

    * build the window, reveal the Log dock
    * verify its tab's close button carries the app's close glyph, squared, with no icon
    """
    window = MainWindow()
    qtbot.addWidget(window)
    log_dock(window).toggleView(True)
    close_button = tab_close_button(log_dock(window))
    assert close_button is not None

    qtbot.waitUntil(lambda: close_button.text() == TAB_CLOSE_GLYPH.codepoint, timeout=10_000)

    assert close_button.iconSize().width() == 0
    assert close_button.width() == close_button.height()


def test_an_outer_dock_maximizes_and_the_close_time_capture_reads_it_undone(
    mocker: MockerFixture, qtbot: QtBot
) -> None:
    """Each outer dock's tab carries the maximize toggle -- the Documents, Log, Tasks and Settings
    docks fill the window -- and the close-time outer-docks capture reads the layout with it undone
    (#341).

    The outermost of the three nested managers.

    **Test steps:**

    * show the window with the Log dock revealed beside the Documents dock, capture the outer layout
    * maximize the Log dock through its tab's button
    * dispatch a close event and verify the recorded outer state equals the un-maximized capture
    """
    window = MainWindow()
    qtbot.addWidget(window)
    window.resize(1000, 700)
    window.show()
    manager = window._MainWindow__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    handler = window._MainWindow__maximize_handler  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    log_dock(window).toggleView(True)
    log_area = log_dock(window).dockAreaWidget()
    assert log_area is not None
    # the baseline must be a settled layout: the window's first show and the reveal both re-divide
    # the strip on a later turn of the event loop, and a capture before that differs from every
    # later one whether or not anything is maximized in between
    qtbot.wait(100)
    unmaximized = QtAdsLayout(manager).save()
    qtbot.waitUntil(lambda: handler.button(log_dock(window)) is not None, timeout=10_000)
    button = handler.button(log_dock(window))
    assert button is not None
    mocker.patch.object(MainWindowSettings, "save")
    button.click()
    assert manager.openedDockAreas() == [log_area]

    window.closeEvent(QCloseEvent())

    window_settings = window._MainWindow__window_settings  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert strip_dock_states(window_settings.outer_layout) == unmaximized


# region the Root Catalog dock (#377)

REHUCO_FILE: Final = Path("/fake/home.rehuco")


def rehuco_dock_widget(window: MainWindow) -> Any:
    """The window's Root Catalog dock, found on the outer manager by object name.

    :param window: the window to read.
    :returns: the ``CDockWidget`` hosting the Roots view.
    """
    return main_dock(window, REHUCO_DOCK_OBJECT_NAME)


def browsers_dock_widget(window: MainWindow) -> Any:
    """The window's Browsers dock, found on the outer manager by object name (#461).

    :param window: the window to read.
    :returns: the ``CDockWidget`` hosting the browsers' shell.
    """
    return main_dock(window, BROWSERS_DOCK_OBJECT_NAME)


def test_the_two_catalog_docks_are_tabbed_with_documents_and_closed(qtbot: QtBot) -> None:
    """Nothing is open on a fresh install, so both docks start closed, in the Documents area, the Root Catalog one
    holding the Roots view and the Browsers one the browsers' shell (#377, #461).

    **Test steps:**

    * construct a real ``MainWindow`` with nothing persisted
    * verify each dock is closed, shares the Documents dock's area, is titled as its menu is and holds its content
    """
    window = MainWindow()
    qtbot.addWidget(window)

    rehuco, browsers = rehuco_dock_widget(window), browsers_dock_widget(window)

    for dock in (rehuco, browsers):
        assert dock.isClosed()
        assert dock.dockAreaWidget() is documents_dock_widget(window).dockAreaWidget()
    assert (rehuco.windowTitle(), browsers.windowTitle()) == ("Root Catalog", "Browsers")
    assert rehuco.widget() is roots_panel(window)
    assert browsers.widget() is window._MainWindow__browsers_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def test_the_two_catalog_docks_toggle_independently_from_view(qtbot: QtBot) -> None:
    """Each dock has its own ``View`` entry; closing one leaves the other as it was (#461).

    **Test steps:**

    * construct a real ``MainWindow`` and open both docks through their toggles
    * close the Root Catalog dock and verify Browsers is still open; reopen it and close Browsers, verify the reverse
    """
    window = MainWindow()
    qtbot.addWidget(window)
    rehuco, browsers = rehuco_dock_widget(window), browsers_dock_widget(window)
    rehuco.toggleViewAction().trigger()
    browsers.toggleViewAction().trigger()
    assert not rehuco.isClosed() and not browsers.isClosed()

    rehuco.toggleViewAction().trigger()
    assert rehuco.isClosed()
    assert not browsers.isClosed()

    rehuco.toggleViewAction().trigger()
    browsers.toggleViewAction().trigger()
    assert browsers.isClosed()
    assert not rehuco.isClosed()


def test_opening_a_catalog_reveals_both_docks_with_root_catalog_in_front(mocker: MockerFixture, qtbot: QtBot) -> None:
    """An opened ``.rehuco`` shows its roots and its browsers, the roots in front where the two share a tab strip
    (#461).

    **Test steps:**

    * make the catalog's open succeed and open a path
    * verify both docks are open and the Root Catalog one is its area's current tab
    """
    window = MainWindow()
    qtbot.addWidget(window)
    mocker.patch.object(window._MainWindow__root_catalog, "open_rehuco", return_value=True)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    assert window.open_rehuco_path(REHUCO_FILE)

    rehuco, browsers = rehuco_dock_widget(window), browsers_dock_widget(window)
    assert not rehuco.isClosed() and not browsers.isClosed()
    assert rehuco.isCurrentTab()


def test_the_roots_views_folder_filter_reaches_the_browsers_and_reveals_their_dock(
    mocker: MockerFixture, qtbot: QtBot
) -> None:
    """The folder filter the Roots view asks for lands on the Browsers dock, which is brought forward (#398, #461).

    **Test steps:**

    * stand a catalog in, close the Browsers dock and emit the panel's ``filter_requested``
    * verify the token reached the browsers and the dock is open
    * close the dock, make the browsers refuse the token and emit again
    * verify the dock stays closed
    """
    window = MainWindow()
    qtbot.addWidget(window)
    browsers = open_catalog_stand_in(window)
    set_token = mocker.patch.object(browsers, "set_filter_token", return_value=True)
    browsers_dock_widget(window).toggleView(False)

    roots_panel(window).filter_requested.emit(CatalogField.FOLDER, "tutorials/python")

    set_token.assert_called_once_with(CatalogField.FOLDER, "tutorials/python")
    assert not browsers_dock_widget(window).isClosed()

    browsers_dock_widget(window).toggleView(False)
    set_token.return_value = False

    roots_panel(window).filter_requested.emit(CatalogField.FOLDER, "tutorials/python")

    assert browsers_dock_widget(window).isClosed()


def test_the_root_catalog_toggle_leads_the_action_bar(qtbot: QtBot) -> None:
    """The Root Catalog toggle is the first action on the bar, Browsers next, then Documents (#377, #461).

    **Test steps:**

    * construct a real ``MainWindow`` and read the action bar's actions
    * verify the Root Catalog toggle is first, then Browsers, then Documents then Log, and that the two carry
      themed icons
    """
    window = MainWindow()
    qtbot.addWidget(window)
    actions = window._MainWindow__ui.action_bar.actions()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    rehuco_toggle = rehuco_dock_widget(window).toggleViewAction()
    browsers_toggle = browsers_dock_widget(window).toggleViewAction()
    documents_toggle = documents_dock_widget(window).toggleViewAction()

    assert actions.index(rehuco_toggle) == 0
    assert actions.index(browsers_toggle) == 1
    assert actions[2].text() == "Bookmarks"
    assert actions.index(documents_toggle) == 3
    assert actions.index(documents_toggle) < actions.index(log_dock(window).toggleViewAction())
    assert not rehuco_toggle.icon().isNull()
    assert not browsers_toggle.icon().isNull()


def test_the_root_catalog_companion_leads_the_dock_entries_in_the_view_menu(qtbot: QtBot) -> None:
    """``View`` lists ``rehuco_action``, ``browsers_action`` and ``bookmarks_action`` right before ``documents_action``
    (#377, #461, #781).

    **Test steps:**

    * construct a real ``MainWindow`` and read the View menu's actions
    * verify the Root Catalog companion, then the Browsers one, immediately precede the Documents one
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    actions = ui.view_menu.actions()

    assert actions.index(ui.rehuco_action) + 1 == actions.index(ui.browsers_action)
    assert actions.index(ui.browsers_action) + 1 == actions.index(ui.bookmarks_action)
    assert actions.index(ui.bookmarks_action) + 1 == actions.index(ui.documents_action)


def test_new_rehuco_creates_the_chosen_file_and_reveals_the_dock(mocker: MockerFixture, qtbot: QtBot) -> None:
    """``File > New Root Catalog...`` creates the file the user names, opens it, shows the dock and remembers it
    (#377).

    **Test steps:**

    * mock the save dialog to name a path and the dock's ``new_rehuco`` to succeed
    * trigger ``new_rehuco_action``
    * verify the dock was asked for that path, is now open, and the path is in the recents
    """
    mocker.patch("rehuco_agent.main_window.QFileDialog.getSaveFileName", return_value=(str(REHUCO_FILE), ""))
    window = MainWindow()
    qtbot.addWidget(window)
    catalog = window._MainWindow__root_catalog  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    new_rehuco = mocker.patch.object(catalog, "new_rehuco", return_value=True)

    window._MainWindow__ui.new_rehuco_action.trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    new_rehuco.assert_called_once_with(REHUCO_FILE.resolve())
    assert not rehuco_dock_widget(window).isClosed()
    assert window._MainWindow__rehuco_settings.newest_first() == [REHUCO_FILE.resolve()]  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def test_new_rehuco_adds_the_suffix_the_user_left_off(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A name typed without ``.rehuco`` gets it, since that is what the open filter looks for (#377).

    **Test steps:**

    * mock the save dialog to name a path with no suffix
    * trigger ``new_rehuco_action``
    * verify the dock was asked for the suffixed path
    """
    mocker.patch("rehuco_agent.main_window.QFileDialog.getSaveFileName", return_value=("/fake/home", ""))
    window = MainWindow()
    qtbot.addWidget(window)
    new_rehuco = mocker.patch.object(window._MainWindow__root_catalog, "new_rehuco", return_value=True)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    window._MainWindow__ui.new_rehuco_action.trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    new_rehuco.assert_called_once_with(Path("/fake/home.rehuco").resolve())


def test_new_rehuco_does_nothing_when_the_dialog_is_canceled(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A canceled save dialog creates nothing and leaves the dock closed (#377).

    **Test steps:**

    * mock the save dialog as canceled
    * trigger ``new_rehuco_action``
    * verify the dock was never asked, and is still closed
    """
    mocker.patch("rehuco_agent.main_window.QFileDialog.getSaveFileName", return_value=("", ""))
    window = MainWindow()
    qtbot.addWidget(window)
    new_rehuco = mocker.patch.object(window._MainWindow__root_catalog, "new_rehuco")  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    window._MainWindow__ui.new_rehuco_action.trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    new_rehuco.assert_not_called()
    assert rehuco_dock_widget(window).isClosed()


def test_new_rehuco_that_fails_tells_the_user_and_remembers_nothing(mocker: MockerFixture, qtbot: QtBot) -> None:
    """The dock's reason reaches a message box, and the file stays out of the recents (#377).

    **Test steps:**

    * mock the save dialog and make the dock refuse with a reason
    * trigger ``new_rehuco_action``
    * verify a critical box carried the reason and nothing was recorded
    """
    mocker.patch("rehuco_agent.main_window.QFileDialog.getSaveFileName", return_value=(str(REHUCO_FILE), ""))
    critical = mocker.patch.object(QMessageBox, "critical")
    window = MainWindow()
    qtbot.addWidget(window)
    catalog = window._MainWindow__root_catalog  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    mocker.patch.object(catalog, "new_rehuco", return_value=False)
    mocker.patch.object(RootCatalog, "load_error", new_callable=mocker.PropertyMock, return_value="disk full")

    window._MainWindow__ui.new_rehuco_action.trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    assert critical.call_args.args[2] == "disk full"
    assert window._MainWindow__rehuco_settings.newest_first() == []  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def test_open_rehuco_action_opens_the_chosen_file(mocker: MockerFixture, qtbot: QtBot) -> None:
    """``File > Open Root Catalog...`` opens whatever ``.rehuco`` the user picks (#377).

    **Test steps:**

    * mock the open dialog to report a chosen path
    * trigger ``open_rehuco_action``
    * verify ``open_rehuco_path`` was called with that path
    """
    mocker.patch("rehuco_agent.main_window.QFileDialog.getOpenFileName", return_value=("picked.rehuco", ""))
    window = MainWindow()
    qtbot.addWidget(window)
    open_rehuco_path = mocker.patch.object(window, "open_rehuco_path", return_value=True)

    window._MainWindow__ui.open_rehuco_action.trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    open_rehuco_path.assert_called_once_with("picked.rehuco")


def test_open_rehuco_action_does_nothing_when_the_dialog_is_canceled(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A canceled open dialog opens nothing (#377).

    **Test steps:**

    * mock the open dialog as canceled
    * trigger ``open_rehuco_action``
    * verify ``open_rehuco_path`` was never called
    """
    mocker.patch("rehuco_agent.main_window.QFileDialog.getOpenFileName", return_value=("", ""))
    window = MainWindow()
    qtbot.addWidget(window)
    open_rehuco_path = mocker.patch.object(window, "open_rehuco_path")

    window._MainWindow__ui.open_rehuco_action.trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    open_rehuco_path.assert_not_called()


def test_open_rehuco_action_reports_a_file_that_would_not_open(mocker: MockerFixture, qtbot: QtBot) -> None:
    """The dock's reason reaches a message box (#377).

    **Test steps:**

    * mock the open dialog and make the open fail
    * trigger ``open_rehuco_action``
    * verify a critical box was shown
    """
    mocker.patch("rehuco_agent.main_window.QFileDialog.getOpenFileName", return_value=("picked.rehuco", ""))
    critical = mocker.patch.object(QMessageBox, "critical")
    window = MainWindow()
    qtbot.addWidget(window)
    mocker.patch.object(window._MainWindow__root_catalog, "open_rehuco", return_value=False)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    window._MainWindow__ui.open_rehuco_action.trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    critical.assert_called_once()


def test_open_rehuco_path_opens_reveals_and_remembers(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A ``.rehuco`` that opened is shown and remembered, by its resolved path (#377).

    **Test steps:**

    * mock the dock's ``open_rehuco`` to succeed
    * call ``open_rehuco_path``
    * verify the dock got the resolved path, is shown, and the path is the newest recent
    """
    window = MainWindow()
    qtbot.addWidget(window)
    open_rehuco = mocker.patch.object(window._MainWindow__root_catalog, "open_rehuco", return_value=True)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    assert window.open_rehuco_path("home.rehuco")

    resolved = Path("home.rehuco").resolve()
    open_rehuco.assert_called_once_with(resolved)
    assert not rehuco_dock_widget(window).isClosed()
    assert window._MainWindow__rehuco_settings.newest_first() == [resolved]  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def test_open_rehuco_path_that_fails_remembers_nothing(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A file that would not open is not one that was opened (#377).

    **Test steps:**

    * mock the dock's ``open_rehuco`` to fail
    * call ``open_rehuco_path``
    * verify it answers ``False``, the dock stays closed, and the recents stay empty
    """
    window = MainWindow()
    qtbot.addWidget(window)
    mocker.patch.object(window._MainWindow__root_catalog, "open_rehuco", return_value=False)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    assert not window.open_rehuco_path("home.rehuco")

    assert rehuco_dock_widget(window).isClosed()
    assert window._MainWindow__rehuco_settings.newest_first() == []  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def test_the_recent_rehuco_menu_lists_files_newest_first(qtbot: QtBot) -> None:
    """``Open recent rehuco`` lists every remembered file, most recent first (#377).

    **Test steps:**

    * record two paths, oldest first, and emit the menu's ``aboutToShow``
    * verify the entries read newest first
    """
    window = MainWindow()
    qtbot.addWidget(window)
    older, newer = Path("older.rehuco").resolve(), Path("newer.rehuco").resolve()
    window._MainWindow__rehuco_settings.record(older)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    window._MainWindow__rehuco_settings.record(newer)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    menu = window._MainWindow__ui.open_recent_rehucos_menu  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    menu.aboutToShow.emit()

    assert [action.text() for action in menu.actions()] == [str(newer), str(older)]


def test_the_recent_rehuco_menu_shows_a_disabled_placeholder_when_empty(qtbot: QtBot) -> None:
    """With nothing remembered the menu shows one disabled entry (#377).

    **Test steps:**

    * emit the menu's ``aboutToShow`` with nothing recorded
    * verify exactly one, disabled action is present
    """
    window = MainWindow()
    qtbot.addWidget(window)
    menu = window._MainWindow__ui.open_recent_rehucos_menu  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    menu.aboutToShow.emit()

    assert len(menu.actions()) == 1
    assert not menu.actions()[0].isEnabled()


def test_a_recent_rehuco_entry_reopens_that_file(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Choosing a remembered file opens it (#377).

    **Test steps:**

    * record one path and open the menu
    * trigger its single entry
    * verify ``open_rehuco_path`` got that path
    """
    window = MainWindow()
    qtbot.addWidget(window)
    path = Path("remembered.rehuco").resolve()
    window._MainWindow__rehuco_settings.record(path)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    open_rehuco_path = mocker.patch.object(window, "open_rehuco_path", return_value=True)
    menu = window._MainWindow__ui.open_recent_rehucos_menu  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    menu.aboutToShow.emit()

    menu.actions()[0].trigger()

    open_rehuco_path.assert_called_once_with(path)


def test_a_recent_rehuco_that_will_not_open_is_reported(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A remembered file that has since gone shows the reason instead of failing silently (#377).

    **Test steps:**

    * record one path whose open fails
    * trigger its menu entry
    * verify a critical box was shown
    """
    critical = mocker.patch.object(QMessageBox, "critical")
    window = MainWindow()
    qtbot.addWidget(window)
    window._MainWindow__rehuco_settings.record(Path("gone.rehuco").resolve())  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    mocker.patch.object(window, "open_rehuco_path", return_value=False)
    menu = window._MainWindow__ui.open_recent_rehucos_menu  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    menu.aboutToShow.emit()

    menu.actions()[0].trigger()

    critical.assert_called_once()


def test_the_rehuco_open_at_the_last_close_is_reopened_on_start(
    mocker: MockerFixture, qtbot: QtBot, tmp_path: Path
) -> None:
    """The file left open is opened again at start, and its dock revealed (#377).

    The file has to be on disk: one that is not is forgotten before it is tried (#464).

    **Test steps:**

    * make a ``.rehuco`` file, seed ``RehucoSettings.load`` to report it open, and mock the dock's ``open_rehuco``
      to succeed
    * construct ``MainWindow``
    * verify the dock was asked for that file and is shown
    """
    rehuco_file = tmp_path / "home.rehuco"
    rehuco_file.touch()

    def fake_load(self: RehucoSettings, settings: object) -> None:
        del settings
        self.current_path = rehuco_file

    mocker.patch.object(RehucoSettings, "load", fake_load)
    open_rehuco = mocker.patch("rehuco_agent.main_window.RootCatalog.open_rehuco", return_value=True)

    window = MainWindow()
    qtbot.addWidget(window)

    open_rehuco.assert_called_once_with(rehuco_file)
    assert not rehuco_dock_widget(window).isClosed()


def test_a_rehuco_that_will_not_reopen_is_forgotten_quietly(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Start asks nothing of the user: the failure is not shown, and the file is not tried again (#377).

    **Test steps:**

    * seed one open file whose reopening fails, and spy on the critical box
    * construct ``MainWindow``
    * verify no box was shown, the dock stays closed and the remembered open file is cleared
    """

    def fake_load(self: RehucoSettings, settings: object) -> None:
        del settings
        self.current_path = REHUCO_FILE

    mocker.patch.object(RehucoSettings, "load", fake_load)
    mocker.patch("rehuco_agent.main_window.RootCatalog.open_rehuco", return_value=False)
    critical = mocker.patch.object(QMessageBox, "critical")

    window = MainWindow()
    qtbot.addWidget(window)

    critical.assert_not_called()
    assert rehuco_dock_widget(window).isClosed()
    assert window._MainWindow__rehuco_settings.current_path is None  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def test_restore_root_catalog_off_skips_reopening_the_rehuco(mocker: MockerFixture, qtbot: QtBot) -> None:
    """The Session page's root catalog toggle governs the open ``.rehuco`` (#377, #408) -- and only
    that: the documents still come back under their own toggle.

    **Test steps:**

    * seed one open file and one open document, with only the root catalog toggle off
    * mock ``RootCatalog.open_rehuco`` and ``DocumentsDock.restore_session``
    * construct ``MainWindow``
    * verify the dock was never asked to open anything, and the documents were restored
    """
    open_path = Path("open.rehu").resolve()

    def fake_load(self: RehucoSettings, settings: object) -> None:
        del settings
        self.current_path = REHUCO_FILE

    def fake_session_load(self: DocumentSessionSettings, path: object = None) -> None:
        del path
        self.items[open_path] = DocumentSessionSettings.Item(open=True, state=b"state-bytes")  # pylint: disable=unsupported-assignment-operation

    def fake_restore_settings_load(self: SessionRestoreSettings, settings: object) -> None:
        del settings
        self.restore_root_catalog = False

    mocker.patch.object(RehucoSettings, "load", fake_load)
    mocker.patch.object(DocumentSessionSettings, "load", fake_session_load)
    mocker.patch.object(SessionRestoreSettings, "load", fake_restore_settings_load)
    open_rehuco = mocker.patch("rehuco_agent.main_window.RootCatalog.open_rehuco", return_value=True)
    restore_session = mocker.patch("rehuco_agent.main_window.DocumentsDock.restore_session")

    window = MainWindow()
    qtbot.addWidget(window)

    open_rehuco.assert_not_called()
    restore_session.assert_called_once()


def test_closing_remembers_the_open_rehuco(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Closing the app persists which ``.rehuco`` was open (#377).

    **Test steps:**

    * make the dock report an open file, and capture what ``RehucoSettings.save`` is given
    * dispatch a close event
    * verify the open path was recorded before the save
    """
    window = MainWindow()
    qtbot.addWidget(window)
    mocker.patch.object(RootCatalog, "rehuco_path", new_callable=mocker.PropertyMock, return_value=REHUCO_FILE)
    saved: list[Path | None] = []
    mocker.patch.object(
        RehucoSettings,
        "save",
        lambda self, settings: saved.append(self.current_path),  # noqa: ARG005
    )

    window.closeEvent(QCloseEvent())

    assert saved == [REHUCO_FILE]


def test_closing_detaches_the_rehuco_dock_from_the_queue(mocker: MockerFixture, qtbot: QtBot) -> None:
    """The dock stops listening and closes its cache before the window goes (#377).

    **Test steps:**

    * spy on the dock's ``detach``
    * dispatch a close event
    * verify it ran once
    """
    window = MainWindow()
    qtbot.addWidget(window)
    detach = mocker.patch.object(window._MainWindow__root_catalog, "detach")  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    window.closeEvent(QCloseEvent())

    detach.assert_called_once()


def test_closing_stops_the_browsers_license_lookup(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A lookup still out on a share delivers nothing into a window that is going (#688).

    **Test steps:**

    * spy on the lookups' ``stop``
    * dispatch a close event
    * verify it ran
    """
    window = MainWindow()
    qtbot.addWidget(window)
    stop = mocker.spy(LicenseLookup, "stop")

    window.closeEvent(QCloseEvent())

    stop.assert_called_once()


def test_a_resource_double_clicked_in_the_rehuco_dock_opens_through_open_path(
    mocker: MockerFixture, qtbot: QtBot
) -> None:
    """The browser's open request takes the window's ordinary route (#377).

    **Test steps:**

    * spy on ``open_path``
    * emit the dock's ``open_requested`` with a key
    * verify ``open_path`` got its path
    """
    window = MainWindow()
    qtbot.addWidget(window)
    open_path = mocker.patch.object(MainWindow, "open_path")
    path = Path.cwd() / "fake" / "tutorials" / "info.rehu"

    window._MainWindow__browsers_dock.open_requested.emit(ResourceKey(path))  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    open_path.assert_called_once_with(path)


def test_the_rehuco_docks_associated_rehu_requests_open_or_start_the_resource(
    mocker: MockerFixture, qtbot: QtBot
) -> None:
    """A folder's request opens its directory-scoped resource and a file's the one named like it, both through the
    window's own routes (#378).

    **Test steps:**

    * spy on ``open_folder`` and ``open_archive``
    * emit the dock's folder request and its file request
    * verify each reached its own route with its path
    """
    window = MainWindow()
    qtbot.addWidget(window)
    open_folder = mocker.patch.object(MainWindow, "open_folder")
    open_archive = mocker.patch.object(MainWindow, "open_archive")
    folder, video = Path("/fake/tutorials/python"), Path("/fake/tutorials/clip.mp4")
    roots = window._MainWindow__roots_panel  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    roots.open_folder_requested.emit(folder)
    roots.open_companion_requested.emit(video)

    open_folder.assert_called_once_with(folder)
    open_archive.assert_called_once_with(video)


@mark.parametrize("dock_name", [REHUCO_DOCK_OBJECT_NAME, BROWSERS_DOCK_OBJECT_NAME])
def test_a_catalog_dock_survives_an_outer_layout_round_trip_open(
    qtbot: QtBot, mocker: MockerFixture, dock_name: str
) -> None:
    """A Root Catalog or Browsers dock left open is open again after a restart (#377, #461).

    **Test steps:**

    * open the dock and save the outer layout
    * build a second window from what the first saved
    * verify the dock is open there
    """
    first = MainWindow()
    qtbot.addWidget(first)
    main_dock(first, dock_name).toggleView(True)
    first._MainWindow__save_window_state()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    saved = first._MainWindow__window_settings  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    def fake_load(self: MainWindowSettings, path: object = None) -> None:
        del path
        self.outer_layout = saved.outer_layout

    mocker.patch.object(MainWindowSettings, "load", fake_load)
    second = MainWindow()
    qtbot.addWidget(second)

    assert not main_dock(second, dock_name).isClosed()


def test_open_path_routes_a_rehuco_to_the_root_catalog_dock(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A ``.rehuco`` arriving by the single outside entry point -- argv, a file manager's double-click, the
    single-instance forward -- opens as a root catalog, not as a document (#377).

    **Test steps:**

    * spy on ``open_rehuco_path`` and ``open_file``
    * call ``open_path`` with a ``.rehuco``
    * verify the catalog route took it and the document route did not
    """
    window = MainWindow()
    qtbot.addWidget(window)
    open_rehuco_path = mocker.patch.object(window, "open_rehuco_path", return_value=True)
    open_file = mocker.patch.object(window, "open_file")

    window.open_path("home.rehuco")

    open_rehuco_path.assert_called_once_with(Path("home.rehuco"))
    open_file.assert_not_called()


def test_open_path_reports_a_rehuco_that_would_not_open(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A double-clicked catalog that fails to open says why, as the File menu's routes do (#377).

    **Test steps:**

    * make the catalog open fail and spy on the critical box
    * call ``open_path`` with a ``.rehuco``
    * verify the box was shown
    """
    critical = mocker.patch.object(QMessageBox, "critical")
    window = MainWindow()
    qtbot.addWidget(window)
    mocker.patch.object(window, "open_rehuco_path", return_value=False)

    window.open_path("home.rehuco")

    critical.assert_called_once()


def test_the_root_catalog_dock_is_detached_before_the_queue_shuts_down(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Shutdown calls every listener still attached, so the dock leaves first, as the Tasks widget does (#377).

    **Test steps:**

    * record the order of the dock's ``detach`` and the queue's ``shutdown``
    * dispatch a close event
    * verify detach came first
    """
    window = MainWindow()
    qtbot.addWidget(window)
    order: list[str] = []
    mocker.patch.object(window._MainWindow__root_catalog, "detach", side_effect=lambda: order.append("detach"))  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    queue = window._MainWindow__task_queue  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    real_shutdown = queue.shutdown
    mocker.patch.object(queue, "shutdown", side_effect=lambda: (order.append("shutdown"), real_shutdown()))

    window.closeEvent(QCloseEvent())

    assert order == ["detach", "shutdown"]


def test_revealing_a_floating_root_catalog_dock_raises_its_window(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A floated Root Catalog dock behind the main window is brought forward on open, as Documents is (#377).

    **Test steps:**

    * float the dock and spy on its container's ``raise_`` and ``activateWindow``
    * open a catalog through ``open_rehuco_path``
    * verify both were called
    """
    window = MainWindow()
    qtbot.addWidget(window)
    mocker.patch.object(window._MainWindow__root_catalog, "open_rehuco", return_value=True)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dock = rehuco_dock_widget(window)
    dock.toggleView(True)
    dock.setFloating()
    container = dock.floatingDockContainer()
    assert container is not None
    raise_ = mocker.patch.object(container, "raise_")
    activate = mocker.patch.object(container, "activateWindow")

    assert window.open_rehuco_path(REHUCO_FILE)

    raise_.assert_called_once()
    activate.assert_called_once()


def test_new_rehuco_records_the_resolved_path(mocker: MockerFixture, qtbot: QtBot) -> None:
    """New and Open remember one file under one spelling: the resolved one (#377).

    **Test steps:**

    * mock the save dialog to name a relative path and the dock's ``new_rehuco`` to succeed
    * trigger ``new_rehuco_action``
    * verify the dock got, and the recents hold, the resolved path
    """
    mocker.patch("rehuco_agent.main_window.QFileDialog.getSaveFileName", return_value=("home.rehuco", ""))
    window = MainWindow()
    qtbot.addWidget(window)
    new_rehuco = mocker.patch.object(window._MainWindow__root_catalog, "new_rehuco", return_value=True)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    window._MainWindow__ui.new_rehuco_action.trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    resolved = Path("home.rehuco").resolve()
    new_rehuco.assert_called_once_with(resolved)
    assert window._MainWindow__rehuco_settings.newest_first() == [resolved]  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def test_new_rehuco_asks_before_replacing_a_file_the_suffix_lands_on(mocker: MockerFixture, qtbot: QtBot) -> None:
    """The save dialog confirmed the name as typed; the name with ``.rehuco`` appended is another file, which
    may already exist and must be asked about (#377).

    **Test steps:**

    * mock the dialog to name a path without the suffix, and the suffixed file to exist
    * answer no, trigger, and verify nothing was created; answer yes, trigger, and verify it was
    """
    mocker.patch("rehuco_agent.main_window.QFileDialog.getSaveFileName", return_value=("/fake/home", ""))
    mocker.patch.object(Path, "exists", autospec=True, side_effect=lambda self: self.name == "home.rehuco")
    window = MainWindow()
    qtbot.addWidget(window)
    new_rehuco = mocker.patch.object(window._MainWindow__root_catalog, "new_rehuco", return_value=True)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    confirm = mocker.patch.object(window, "confirm_overwrite", return_value=False)

    window._MainWindow__ui.new_rehuco_action.trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    new_rehuco.assert_not_called()
    confirm.assert_called_once_with(Path("/fake/home.rehuco").resolve())

    confirm.return_value = True
    window._MainWindow__ui.new_rehuco_action.trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    new_rehuco.assert_called_once_with(Path("/fake/home.rehuco").resolve())


def test_new_rehuco_does_not_ask_when_the_suffixed_file_is_new(mocker: MockerFixture, qtbot: QtBot) -> None:
    """No question for a file that does not exist yet (#377).

    **Test steps:**

    * mock the dialog to name a path without the suffix, nothing existing
    * trigger ``new_rehuco_action``
    * verify no question was asked and the file was created
    """
    mocker.patch("rehuco_agent.main_window.QFileDialog.getSaveFileName", return_value=("/fake/home", ""))
    mocker.patch.object(Path, "exists", autospec=True, return_value=False)
    window = MainWindow()
    qtbot.addWidget(window)
    new_rehuco = mocker.patch.object(window._MainWindow__root_catalog, "new_rehuco", return_value=True)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    confirm = mocker.patch.object(window, "confirm_overwrite")

    window._MainWindow__ui.new_rehuco_action.trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    confirm.assert_not_called()
    new_rehuco.assert_called_once()


@mark.parametrize(
    ("answer", "expected"),
    [(QMessageBox.StandardButton.Yes, True), (QMessageBox.StandardButton.No, False)],
)
def test_confirm_overwrite_is_the_question_boxs_answer(
    mocker: MockerFixture, qtbot: QtBot, answer: QMessageBox.StandardButton, expected: bool
) -> None:
    """The real question box decides, with No as the default button (#377).

    **Test steps:**

    * patch the module's ``QMessageBox.question`` to answer
    * ask ``confirm_overwrite``
    * verify the answer and the default button
    """
    question = mocker.patch("rehuco_agent.main_window.QMessageBox.question", return_value=answer)
    window = MainWindow()
    qtbot.addWidget(window)

    assert window.confirm_overwrite(REHUCO_FILE) is expected

    assert question.call_args.args[-1] == QMessageBox.StandardButton.No


def open_catalog_stand_in(window: MainWindow) -> BrowsersDock:
    """Make the window's catalog think a file is open, without reading or writing any one, and tell both docks.

    :param window: the window to read.
    :returns: the Browsers dock's content, which most callers go on to fill.
    """
    catalog = window._MainWindow__root_catalog  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    catalog._RootCatalog__file = RehucoFile.new()  # pylint: disable=protected-access
    catalog.roots_changed.emit()
    catalog.rehuco_path_changed.emit(None)
    return window._MainWindow__browsers_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def roots_panel(window: MainWindow) -> RootsPanel:
    """The window's Root Catalog dock's content.

    :param window: the window to read.
    :returns: the panel.
    """
    return window._MainWindow__roots_panel  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def add_named_browsers(dock: BrowsersDock, *names: str) -> None:
    """Add one table browser per name, each focused as it is added.

    :param dock: a dock with a catalog open.
    :param names: the browsers' names, in the order they are added.
    """
    for name in names:
        dock.new_browser_action.trigger()
        browser = dock.focused_browser()
        assert browser is not None
        browser.name = name


def menu_titles(window: MainWindow) -> list[str]:
    """The menu bar's menus, left to right, by title.

    :param window: the window to read.
    :returns: their titles, mnemonics included.
    """
    return [action.text() for action in window._MainWindow__ui.menu_bar.actions()]  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def test_the_menu_bar_has_six_menus_in_order(qtbot: QtBot) -> None:
    """The bar is File / Root Catalog / Browsers / Bookmarks / View / Tools, each with its own mnemonic
    (#402, #465, #782).

    **Test steps:**

    * construct a real ``MainWindow``
    * verify the six titles in order, and that no two mnemonics collide
    """
    window = MainWindow()
    qtbot.addWidget(window)

    titles = menu_titles(window)

    assert titles == ["&File", "&Root Catalog", "&Browsers", "Book&marks", "&View", "&Tools"]
    assert len({title[title.index("&") + 1].lower() for title in titles}) == 6


def test_file_holds_the_verbs_the_open_list_and_settings_and_quit(qtbot: QtBot) -> None:
    """``File`` leads with the open verbs, then the close verbs, the open list, then Settings and Quit (#402, #465).

    **Test steps:**

    * construct a real ``MainWindow`` and rebuild the open list as ``aboutToShow`` would
    * verify the entries in order, the separators, the placeholder before Settings, and that ``File`` is shown
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    ui.file_menu.aboutToShow.emit()

    actions = ui.file_menu.actions()

    assert actions[:4] == [
        ui.open_rehu_action,
        ui.open_folder_action,
        ui.open_companion_action,
        ui.open_recents_menu.menuAction(),
    ]
    assert actions[4].isSeparator()
    assert actions[5:9] == [ui.close_action, ui.close_missing_action, ui.close_all_action, ui.save_all_action]
    assert actions[9].isSeparator()
    assert [action.text() for action in actions[10:-4]] == ["No Open Documents"]
    assert actions[-4].isSeparator()
    assert actions[-3] is ui.settings_action
    assert actions[-2].isSeparator()
    assert actions[-1] is ui.quit_action
    assert ui.file_menu.menuAction().isVisible()


def test_root_catalog_holds_the_catalog_files_then_the_docks_own_actions(qtbot: QtBot) -> None:
    """``Root Catalog`` is New, Open, Open Recent, a separator, then the dock's Scan, Add Root, Remove Root and
    Balance Buckets (#402, #681).

    **Test steps:**

    * construct a real ``MainWindow`` and read the menu's actions
    * verify the window's three, the separator, and that each of the last four *is* the dock's action object
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    roots = roots_panel(window)

    actions = ui.rehuco_menu.actions()

    assert actions[:3] == [ui.new_rehuco_action, ui.open_rehuco_action, ui.open_recent_rehucos_menu.menuAction()]
    assert actions[3].isSeparator()
    assert actions[4:8] == [
        roots.scan_action,
        roots.add_roots_action,
        roots.remove_root_action,
        roots.rebalance_root_action,
    ]
    # then the Roots view's own toggle, set apart (#457)
    assert actions[8].isSeparator()
    assert actions[9].isCheckable()
    assert len(actions) == 10


def test_root_catalog_entries_follow_the_dock_and_scan_wakes_once_a_catalog_is_open(qtbot: QtBot) -> None:
    """Nothing the dock owns is enabled with no catalog open; Scan and Add Root are once one is, Remove Root
    waiting for a selected root (#402).

    **Test steps:**

    * construct a real ``MainWindow`` with nothing open and verify all three entries are disabled
    * stand a catalog in for the open one
    * verify Scan and Add Root are enabled and Remove Root is not
    """
    window = MainWindow()
    qtbot.addWidget(window)
    roots = roots_panel(window)
    assert not any(
        action.isEnabled() for action in (roots.scan_action, roots.add_roots_action, roots.remove_root_action)
    )

    open_catalog_stand_in(window)

    assert roots.scan_action.isEnabled()
    assert roots.add_roots_action.isEnabled()
    assert not roots.remove_root_action.isEnabled()


def test_browsers_leads_with_new_table_browser_and_lists_a_placeholder_when_none_is_open(qtbot: QtBot) -> None:
    """``Browsers`` is the dock's New Table Browser and Rename Browser, a separator, then ``No Open Browsers`` --
    disabled (#402, #461).

    **Test steps:**

    * construct a real ``MainWindow`` with no catalog and rebuild the tail as ``aboutToShow`` would
    * verify the entries and that the placeholder is disabled
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dock = window._MainWindow__browsers_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    ui.browsers_menu.aboutToShow.emit()

    actions = ui.browsers_menu.actions()

    assert actions[0] is dock.new_browser_action
    assert actions[1] is dock.rename_browser_action
    assert actions[2].isSeparator()
    assert [action.text() for action in actions[3:]] == ["No Open Browsers"]
    assert not actions[3].isEnabled()


def test_the_browsers_tail_lists_the_open_browsers_a_to_z_and_checks_the_focused_one(
    qtbot: QtBot,
) -> None:
    """One entry per open browser, A-Z whatever the order they were added in, the focused one checked (#402).

    **Test steps:**

    * construct a real ``MainWindow``, stand a catalog in and add two browsers named out of order
    * rebuild the tail as ``aboutToShow`` would, with the second one added the focused one
    * verify the names are alphabetical and only the focused one is checked
    * rebuild again and verify the entries were replaced, not appended to
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dock = open_catalog_stand_in(window)
    add_named_browsers(dock, "Faces", "Blender")

    ui.browsers_menu.aboutToShow.emit()
    ui.browsers_menu.aboutToShow.emit()

    entries = window._MainWindow__dynamic_browsers_menu_actions  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert [(entry.text(), entry.isChecked()) for entry in entries] == [("Blender", True), ("Faces", False)]
    assert len(ui.browsers_menu.actions()) == 3 + 2


def test_triggering_a_browsers_entry_focuses_it_and_shows_the_browsers_dock(qtbot: QtBot) -> None:
    """Picking a browser from the menu raises the Browsers dock and makes that browser the focused one (#402, #461).

    **Test steps:**

    * construct a real ``MainWindow``, stand a catalog in, add two browsers and close the Browsers dock
    * rebuild the tail and trigger the entry of the browser that is not focused
    * verify the Browsers dock is open again and that browser is now the dock's focused one
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dock = open_catalog_stand_in(window)
    add_named_browsers(dock, "Faces", "Blender")
    faces = next(browser for browser in dock.browsers if browser.name == "Faces")
    browsers_dock_widget(window).toggleView(False)
    ui.browsers_menu.aboutToShow.emit()

    next(entry for entry in window._MainWindow__dynamic_browsers_menu_actions if entry.text() == "Faces").trigger()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    assert not browsers_dock_widget(window).isClosed()
    assert dock.focused_browser() is faces


def test_view_no_longer_lists_documents_and_tools_holds_the_library_scan_and_the_maintenance_operations(
    qtbot: QtBot,
) -> None:
    """``View`` ends on the Bookmarks toolbar's toggle, however many documents are open, and ``Tools`` holds the
    library scan (#685), the balance of buckets (#681), the sweep, the legacy import, the conversion backups (#402) and
    the catalog caches' manager (#731).

    **Test steps:**

    * construct a real ``MainWindow`` and show ``View``
    * verify its last three entries are the toggles of the image previews, redaction and the Bookmarks toolbar
    * verify ``Tools``'s six actions in order
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    ui.view_menu.aboutToShow.emit()

    assert ui.view_menu.actions()[-3:-1] == [ui.image_previews_action, ui.redact_images_action]
    assert ui.view_menu.actions()[-1].text() == "Bookmarks Toolbar"
    assert ui.tools_menu.actions() == [
        ui.scan_library_action,
        ui.balance_buckets_action,
        ui.sweep_checksums_action,
        ui.import_legacy_catalog_action,
        ui.conversion_backups_action,
        ui.manage_caches_action,
    ]


def test_neither_catalog_dock_has_a_toolbar_and_each_title_bar_carries_its_own_actions(qtbot: QtBot) -> None:
    """No toolbar is left in either dock (#461): the Root Catalog dock's title bar shows Refresh, the Browsers
    dock's New Table Browser, and every action the old toolbar had is reachable from a menu.

    **Test steps:**

    * construct a real ``MainWindow`` and read both docks' contents for toolbars and both docks' title-bar actions
    * verify no toolbar, the two title bars, and that Scan, Add Root, Remove Root, New Table Browser and Rename
      Browser each sit in a menu and the Root Catalog toggle in ``View``
    """
    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    roots = roots_panel(window)
    browsers = window._MainWindow__browsers_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    assert not roots.findChildren(QToolBar)
    assert not browsers.findChildren(QToolBar)
    assert rehuco_dock_widget(window).titleBarActions() == [roots.refresh_roots_action]
    assert browsers_dock_widget(window).titleBarActions() == [browsers.new_browser_action]
    assert {roots.scan_action, roots.add_roots_action, roots.remove_root_action} <= set(ui.rehuco_menu.actions())
    assert {browsers.new_browser_action, browsers.rename_browser_action} <= set(ui.browsers_menu.actions())
    assert ui.rehuco_action in ui.view_menu.actions()


# endregion


# endregion


# region remembered paths (#464)
# What the last run remembered -- the recents, the root catalogs' and the session's open documents -- is judged at
# start: a file on a fixed local drive that is not there is forgotten at once, a file on a share or a removable drive is
# asked on a thread and arrives late, or stays remembered and disabled while its device does not answer. The judging is
# tested in test_startup_presence.py and test_remembered_paths.py; these tests are the window's side of it.


def seed_remembered(  # pylint: disable=too-many-arguments  # one keyword per list a window remembers
    mocker: MockerFixture,
    *,
    recents: tuple[Path, ...] = (),
    rehuco_recents: tuple[Path, ...] = (),
    rehuco_current: Path | None = None,
    session_open: tuple[Path, ...] = (),
    focused: Path | None = None,
) -> None:
    """Seed what the last run left behind, in place of what the (mocked) persistent settings would load.

    :param mocker: the fixture patching the loaders.
    :param recents: ``File`` > ``Open Recent``, oldest first.
    :param rehuco_recents: ``Root Catalog`` > ``Open Recent``, oldest first.
    :param rehuco_current: the catalog to reopen.
    :param session_open: the documents the session left open.
    :param focused: the focused one.
    """

    def recent_load(self: RecentFilesSettings, settings: object) -> None:
        del settings
        if self.group == "recent_files":
            for path in recents:
                self.record(path)

    def rehuco_load(self: RehucoSettings, settings: object) -> None:
        del settings
        self.current_path = rehuco_current
        for path in rehuco_recents:
            self.record(path)

    def session_load(self: DocumentSessionSettings, path: object = None) -> None:
        del path
        for opened in session_open:
            self.items[opened] = DocumentSessionSettings.Item(open=True, state=b"state-" + opened.name.encode())  # pylint: disable=unsupported-assignment-operation
        self.focused_path = focused

    mocker.patch.object(RecentFilesSettings, "load", recent_load)
    mocker.patch.object(RehucoSettings, "load", rehuco_load)
    mocker.patch.object(DocumentSessionSettings, "load", session_load)


def treat_as_remote(mocker: MockerFixture, *paths: Path) -> MagicMock:
    """Make ``paths`` count as being on a share, and keep the scan from starting a thread or asking a network.

    :param mocker: the fixture doing the patching.
    :param paths: the paths to classify as network storage.
    :returns: the stand-in for the scan class; its ``return_value`` is the scan the window built.
    """
    remote = set(paths)
    real = device_of

    def classify(path: Path, mounts: object = None) -> Device:
        if path in remote:
            return Device(StorageKind.NETWORK, Path("/remote-share"), "nas", 445)
        return real(path, mounts)  # type: ignore[arg-type]

    mocker.patch("rehuco_agent.startup_presence.device_of", classify)
    return mocker.patch("rehuco_agent.startup_presence.PresenceScan")


def remembered_of(window: MainWindow) -> Any:
    """The window's :class:`~rehuco_agent.remembered_paths.RememberedPaths`.

    :param window: the window.
    :returns: it.
    """
    return window._MainWindow__remembered  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def answer(window: MainWindow, path: Path, presence: Presence) -> None:
    """Deliver the scan's answer for a remote ``path`` the way the scan thread does -- through the queued relay --
    and run the event loop so the window hears it.

    :param window: the window.
    :param path: the remote path.
    :param presence: the verdict.
    """
    presence_of_window = remembered_of(window)._RememberedPaths__presence  # pylint: disable=protected-access
    presence_of_window._StartupPresence__relayed.emit(path, presence)  # pylint: disable=protected-access
    QApplication.processEvents()


def test_a_local_document_that_is_there_is_restored_with_the_window(
    mocker: MockerFixture, qtbot: QtBot, tmp_path: Path
) -> None:
    """A session document on a fixed local drive whose file is there is restored at start, as before (#464).

    **Test steps:**

    * seed the session with one open document that exists, and mock ``DocumentsDock.restore_session``
    * construct ``MainWindow``
    * verify the dock was asked to restore exactly that path
    """
    present = tmp_path / "there.rehu"
    present.touch()
    seed_remembered(mocker, session_open=(present,))
    restore_session = mocker.patch("rehuco_agent.main_window.DocumentsDock.restore_session")

    window = MainWindow()
    qtbot.addWidget(window)

    session = window._MainWindow__session  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    restore_session.assert_called_once_with(session, {present}, set())


def test_a_local_file_that_is_gone_is_forgotten_everywhere_at_start(
    mocker: MockerFixture, qtbot: QtBot, tmp_path: Path
) -> None:
    """A rehu deleted since the last run is not restored, not listed in the recents and not remembered (#464).

    **Test steps:**

    * seed a deleted file into the recents, the catalog recents and the session
    * construct ``MainWindow`` with ``DocumentsDock.restore_session`` mocked
    * verify the dock was asked to restore nothing, and the file is in none of the three lists
    """
    gone = tmp_path / "gone.rehu"
    gone_rehuco = tmp_path / "gone.rehuco"
    seed_remembered(
        mocker, recents=(gone,), rehuco_recents=(gone_rehuco,), rehuco_current=gone_rehuco, session_open=(gone,)
    )
    restore_session = mocker.patch("rehuco_agent.main_window.DocumentsDock.restore_session")
    open_rehuco = mocker.patch("rehuco_agent.main_window.RootCatalog.open_rehuco", return_value=True)

    window = MainWindow()
    qtbot.addWidget(window)

    session = window._MainWindow__session  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    restore_session.assert_called_once_with(session, set(), set())
    open_rehuco.assert_not_called()
    assert gone not in window._MainWindow__recent_files.paths  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert not window._MainWindow__rehuco_settings.newest_first()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert gone not in session.items


def test_only_the_storage_the_toggles_allow_is_restored(mocker: MockerFixture, qtbot: QtBot, tmp_path: Path) -> None:
    """With the local-storage box off, a local document that is there is not restored (#464).

    **Test steps:**

    * seed one existing open document and turn only the local toggle off
    * construct ``MainWindow`` with ``DocumentsDock.restore_session`` mocked
    * verify the dock was still called (the remote toggle is on) and asked to restore nothing
    """
    present = tmp_path / "there.rehu"
    present.touch()
    seed_remembered(mocker, session_open=(present,))

    def restore_settings_load(self: SessionRestoreSettings, settings: object) -> None:
        del settings
        self.restore_local_documents = False

    mocker.patch.object(SessionRestoreSettings, "load", restore_settings_load)
    restore_session = mocker.patch("rehuco_agent.main_window.DocumentsDock.restore_session")

    window = MainWindow()
    qtbot.addWidget(window)

    session = window._MainWindow__session  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    restore_session.assert_called_once_with(session, set(), set())


def test_a_remote_document_is_restored_with_the_window_and_held(
    mocker: MockerFixture, qtbot: QtBot, caplog: LogCaptureFixture
) -> None:
    """A document on a share gets its dock with the window, in its place, and is held unread until its server
    answers; the log says how many came back and how many of them wait (#698).

    **Test steps:**

    * seed one remote open document, focused, and mock ``DocumentsDock.restore_session``
    * construct ``MainWindow``
    * verify the dock was asked to restore that path and to hold it, the scan was started, and the log says so
    """
    caplog.set_level("INFO", logger="rehuco_agent.main_window")
    remote = Path("/remote-share/pack/info.rehu")
    seed_remembered(mocker, session_open=(remote,), focused=remote)
    scan_class = treat_as_remote(mocker, remote)
    restore_session = mocker.patch("rehuco_agent.main_window.DocumentsDock.restore_session")

    window = MainWindow()
    qtbot.addWidget(window)

    session = window._MainWindow__session  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    restore_session.assert_called_once_with(session, {remote}, {remote})
    scan_class.return_value.start.assert_called_once_with()
    assert "Session: 1 documents restored, 1 of them waiting for their storage" in caplog.messages


@mark.parametrize("presence", [Presence.PRESENT, Presence.OFFLINE, Presence.GONE])
def test_what_a_held_documents_storage_answers_reaches_the_documents_dock(
    mocker: MockerFixture, qtbot: QtBot, presence: Presence
) -> None:
    """Whatever the server of a held document says is handed to the dock, which lets the document be read or leaves
    it locked (#698).

    **Test steps:**

    * seed one remote open document, and mock ``DocumentsDock.restore_session`` and ``storage_answered``
    * construct ``MainWindow`` and deliver the server's answer
    * verify the dock was told that path and that answer
    """
    remote = Path("/remote-share/pack/info.rehu")
    seed_remembered(mocker, session_open=(remote,))
    treat_as_remote(mocker, remote)
    mocker.patch("rehuco_agent.main_window.DocumentsDock.restore_session")
    storage_answered = mocker.patch("rehuco_agent.main_window.DocumentsDock.storage_answered")

    window = MainWindow()
    qtbot.addWidget(window)
    answer(window, remote, presence)

    storage_answered.assert_called_once_with(remote, presence)


def test_a_held_document_reached_again_has_its_storage_asked_again(mocker: MockerFixture, qtbot: QtBot) -> None:
    """The dock asking for a held document's storage is what has it asked again (#698).

    **Test steps:**

    * mock ``RememberedPaths.recheck`` and construct ``MainWindow``
    * have the documents dock ask for a path's storage
    * verify that path was asked about again
    """
    remote = Path("/remote-share/pack/info.rehu")
    recheck = mocker.patch("rehuco_agent.main_window.RememberedPaths.recheck")

    window = MainWindow()
    qtbot.addWidget(window)
    documents_dock_of(window).storage_wanted.emit(remote)

    recheck.assert_called_once_with(remote)


@mark.usefixtures("real_path_stat")
def test_a_document_whose_server_never_answers_is_saved_open_and_in_its_place(
    mocker: MockerFixture, qtbot: QtBot, tmp_path: Path
) -> None:
    """A run with the share off loses nothing: its document has its dock, locked, between the others, and the session
    saved at the end records it open and where it was (#698).

    **Test steps:**

    * seed a session of a local file, a share's file and another local file, the share's saved between the two
    * construct ``MainWindow``, deliver the answer that the share is offline, and save the session
    * verify the share's document is locked and unread, is still open in the session, and the saved row names all
      three in their order
    """
    first, second = write_record(tmp_path / "first.rehu"), write_record(tmp_path / "second.rehu")
    remote = tmp_path / "remote.rehu"
    seed_remembered(mocker, session_open=(first, remote, second), focused=first)
    treat_as_remote(mocker, remote)

    window = MainWindow()
    qtbot.addWidget(window)
    answer(window, remote, Presence.OFFLINE)
    window._MainWindow__sessions.capture()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    documents = documents_dock_of(window)
    held = next(widget for widget in documents.open_document_widgets() if widget.model.path == remote)
    assert held.model.storage_wait is StorageWait.OFFLINE
    assert held.model.pending
    session = window._MainWindow__session  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert session.items[remote].open  # pylint: disable=no-member,useless-suppression  # a dataclass field
    names = [entry["name"] for entry in session.docks_layout["main"]["area"]]  # type: ignore[index]
    assert names == [str(ResourceKey(path)) for path in (first, remote, second)]


def test_a_rehuco_on_a_share_is_opened_when_its_server_answers(mocker: MockerFixture, qtbot: QtBot) -> None:
    """The catalog to reopen is not opened at start when it is on a share: it waits for the server (#464).

    **Test steps:**

    * seed a remote ``.rehuco`` as the one to reopen, and mock ``RootCatalog.open_rehuco``
    * construct ``MainWindow`` and verify nothing was opened
    * deliver the answer that it is there
    * verify the catalog was opened
    """
    remote = Path("/remote-share/home.rehuco")
    seed_remembered(mocker, rehuco_current=remote)
    treat_as_remote(mocker, remote)
    open_rehuco = mocker.patch("rehuco_agent.main_window.RootCatalog.open_rehuco", return_value=True)

    window = MainWindow()
    qtbot.addWidget(window)
    open_rehuco.assert_not_called()
    answer(window, remote, Presence.PRESENT)

    open_rehuco.assert_called_once_with(remote)


def test_a_catalog_the_user_opened_meanwhile_is_not_replaced_by_the_late_one(
    mocker: MockerFixture, qtbot: QtBot
) -> None:
    """The deferred catalog does not take over from one the user opened themselves (#464).

    **Test steps:**

    * seed a remote ``.rehuco`` to reopen, construct ``MainWindow``, and report another catalog as open
    * deliver the answer that the remote one is there
    * verify the catalog was not asked to open it
    """
    remote = Path("/remote-share/home.rehuco")
    seed_remembered(mocker, rehuco_current=remote)
    treat_as_remote(mocker, remote)
    open_rehuco = mocker.patch("rehuco_agent.main_window.RootCatalog.open_rehuco", return_value=True)

    window = MainWindow()
    qtbot.addWidget(window)
    mocker.patch.object(RootCatalog, "rehuco_path", new_callable=mocker.PropertyMock, return_value=REHUCO_FILE)
    window._MainWindow__on_rehuco_arrived(remote)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    open_rehuco.assert_not_called()


def test_a_catalog_that_will_not_reopen_at_start_is_forgotten(
    mocker: MockerFixture, qtbot: QtBot, tmp_path: Path
) -> None:
    """A catalog that is there but cannot be opened is no longer the one to reopen, so the next run does not trip over
    it again (#377, #464).

    **Test steps:**

    * make a ``.rehuco`` file, seed it as the one to reopen, and make ``open_rehuco`` fail
    * construct ``MainWindow``
    * verify the catalog to reopen was cleared
    """
    rehuco_file = tmp_path / "home.rehuco"
    rehuco_file.touch()
    seed_remembered(mocker, rehuco_current=rehuco_file)
    mocker.patch("rehuco_agent.main_window.RootCatalog.open_rehuco", return_value=False)

    window = MainWindow()
    qtbot.addWidget(window)

    assert window._MainWindow__rehuco_settings.current_path is None  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def test_a_document_the_user_opened_by_hand_is_not_marked_open_a_second_time(
    mocker: MockerFixture, qtbot: QtBot
) -> None:
    """A remote document still awaited when the window closes, but already open as a dock, is saved from its dock
    (#464).

    **Test steps:**

    * seed one remote open document, construct ``MainWindow``, and report a saved document with that path as open
    * save the session
    * verify the entry holds the dock's layout, not the stale one
    """
    remote = Path("/remote-share/pack/info.rehu")
    seed_remembered(mocker, session_open=(remote,))
    treat_as_remote(mocker, remote)
    mocker.patch("rehuco_agent.main_window.DocumentsDock.restore_session")

    window = MainWindow()
    qtbot.addWidget(window)
    widget = mocker.MagicMock()
    widget.model.path = remote
    widget.model.saved_on_disk = True
    widget.model.dirty = False
    widget.save_state.return_value = b"from-the-dock"
    widget.capture_maximized.return_value = None
    mocker.patch("rehuco_agent.main_window.DocumentsDock.open_document_widgets", return_value=[widget])
    window._MainWindow__sessions.capture()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    assert window._MainWindow__session.items[remote].state == b"from-the-dock"  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access,no-member,useless-suppression


def test_a_late_catalog_that_will_not_open_is_forgotten(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A catalog that answers as there but cannot be opened is no longer the one to reopen, as at start (#464).

    **Test steps:**

    * seed a remote ``.rehuco`` to reopen, and make ``open_rehuco`` fail
    * construct ``MainWindow`` and deliver the answer that it is there
    * verify the catalog to reopen was cleared
    """
    remote = Path("/remote-share/home.rehuco")
    seed_remembered(mocker, rehuco_current=remote)
    treat_as_remote(mocker, remote)
    mocker.patch("rehuco_agent.main_window.RootCatalog.open_rehuco", return_value=False)

    window = MainWindow()
    qtbot.addWidget(window)
    answer(window, remote, Presence.PRESENT)

    assert window._MainWindow__rehuco_settings.current_path is None  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


def test_closing_keeps_a_catalog_still_waiting_for_its_server_as_the_one_to_reopen(
    mocker: MockerFixture, qtbot: QtBot
) -> None:
    """A catalog whose server never answered is not lost by closing: it is still the one to reopen (#464).

    **Test steps:**

    * seed a remote ``.rehuco`` to reopen, capture what ``RehucoSettings.save`` is given, and construct ``MainWindow``
    * dispatch a close event without the server having answered
    * verify the remote catalog was recorded
    """
    remote = Path("/remote-share/home.rehuco")
    seed_remembered(mocker, rehuco_current=remote)
    treat_as_remote(mocker, remote)
    saved: list[Path | None] = []
    mocker.patch.object(RehucoSettings, "save", lambda self, settings: saved.append(self.current_path))  # noqa: ARG005

    window = MainWindow()
    qtbot.addWidget(window)
    window.closeEvent(QCloseEvent())

    assert saved == [remote]


def test_a_catalog_the_user_opens_or_closes_ends_the_wait_for_the_deferred_one(
    mocker: MockerFixture, qtbot: QtBot
) -> None:
    """Once the user has opened or closed a catalog, the deferred one is no longer waited for (#464).

    **Test steps:**

    * seed a remote ``.rehuco`` to reopen and construct ``MainWindow``
    * announce a change of the catalog's path
    * verify nothing is deferred any more
    """
    remote = Path("/remote-share/home.rehuco")
    seed_remembered(mocker, rehuco_current=remote)
    treat_as_remote(mocker, remote)

    window = MainWindow()
    qtbot.addWidget(window)
    assert remembered_of(window).deferred_rehuco == remote

    window._MainWindow__root_catalog.rehuco_path_changed.emit(None)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    assert remembered_of(window).deferred_rehuco is None


def test_closing_stops_the_presence_scan_before_anything_else_is_saved(mocker: MockerFixture, qtbot: QtBot) -> None:
    """No answer may reach a window that is going: the scan is stopped as soon as the close guards have passed (#464).

    **Test steps:**

    * construct ``MainWindow`` with the scan faked, and record the order of its ``stop`` and the session save
    * dispatch a close event
    * verify the scan was stopped, and before the session was saved
    """
    treat_as_remote(mocker)
    calls: list[str] = []
    window = MainWindow()
    qtbot.addWidget(window)
    scan = remembered_of(window)._RememberedPaths__presence._StartupPresence__scan  # pylint: disable=protected-access
    scan.stop.side_effect = lambda: calls.append("stop")
    mocker.patch.object(DocumentSessionSettings, "save", lambda self, path: calls.append("save"))  # noqa: ARG005

    window.closeEvent(QCloseEvent())

    assert calls[0] == "stop"
    assert "save" in calls


def test_recents_entries_on_a_share_that_has_not_answered_are_disabled(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A remembered file on a share is not offered until its server has said it is there, and stays disabled if it
    never does; the entries on local drives are untouched (#464).

    **Test steps:**

    * seed one remote and one existing local path into both recents lists, and construct ``MainWindow``
    * populate both menus and verify the remote entry is disabled in each and the local one enabled
    * deliver the answer that the remote one is there, populate again, and verify it is enabled
    """
    # absolute on every OS: the recents menu keys each entry, and a key needs an absolute path
    remote = Path.cwd() / "remote-share" / "pack" / "info.rehu"
    remote_rehuco = Path.cwd() / "remote-share" / "home.rehuco"
    local = Path(__file__)  # exists, and local
    seed_remembered(mocker, recents=(remote, local), rehuco_recents=(remote_rehuco, local))
    treat_as_remote(mocker, remote, remote_rehuco)

    window = MainWindow()
    qtbot.addWidget(window)
    ui = window._MainWindow__ui  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    def enablement() -> tuple[list[bool], list[bool]]:
        window._MainWindow__populate_recents_menu()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
        window._MainWindow__populate_recent_rehucos_menu()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
        return (
            [action.isEnabled() for action in ui.open_recents_menu.actions()],
            [action.isEnabled() for action in ui.open_recent_rehucos_menu.actions()],
        )

    # newest first: the local one, then the remote one
    assert enablement() == ([True, False], [True, False])

    answer(window, remote, Presence.PRESENT)
    answer(window, remote_rehuco, Presence.PRESENT)

    assert enablement() == ([True, True], [True, True])


def write_record(path: Path) -> Path:
    """Save a real, readable record.

    :param path: where.
    :returns: ``path``.
    """
    RehuDocument.new(path).save()
    return path


def documents_dock_of(window: MainWindow) -> DocumentsDock:
    """The window's Documents dock.

    :param window: the window.
    :returns: the dock.
    """
    return window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


@mark.usefixtures("real_path_stat")
def test_a_file_deleted_between_sessions_makes_no_missing_dock_at_start(
    mocker: MockerFixture, qtbot: QtBot, tmp_path: Path
) -> None:
    """The delete is forgotten, not shown as an empty locked dock, and *Close Missing Files* has nothing to count
    (#464).

    The real :class:`DocumentsDock` restores the session; only the settings it is handed are seeded.

    **Test steps:**

    * seed a session with a deleted file and a file that is there, the deleted one focused
    * construct ``MainWindow``, and load every restored document
    * verify the dock holds only the present file, none is missing, and the deleted one is out of the session
    """
    gone = tmp_path / "gone.rehu"
    there = write_record(tmp_path / "there.rehu")
    seed_remembered(mocker, session_open=(gone, there), focused=gone)

    window = MainWindow()
    qtbot.addWidget(window)

    documents = documents_dock_of(window)
    for widget in documents.open_document_widgets():
        widget.model.load_pending()
    assert [widget.model.path for widget in documents.open_document_widgets()] == [there]
    assert not documents.has_missing_documents()
    assert gone not in window._MainWindow__session.items  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access


@mark.usefixtures("real_path_stat")
@mark.parametrize(
    ("focused", "expected"),
    [("first", "second"), ("second", "second"), ("third", "third")],
    ids=[
        "the focused file is gone: the next one is focused",
        "a surviving focus stays",
        "a surviving last focus stays",
    ],
)
def test_the_focus_survives_a_deleted_file_on_a_real_documents_dock(
    mocker: MockerFixture, qtbot: QtBot, tmp_path: Path, focused: str, expected: str
) -> None:
    """The session's focused document keeps the focus when it is there, and passes it to the next open one when it is
    not -- end to end, through the real dock and its focus tracker (#464).

    **Test steps:**

    * seed a session of three files, the first deleted, and focus one of them
    * construct ``MainWindow``
    * verify the dock's focused document is the expected one
    """
    paths = {"first": tmp_path / "first.rehu", "second": write_record(tmp_path / "second.rehu")}
    paths["third"] = write_record(tmp_path / "third.rehu")
    seed_remembered(mocker, session_open=tuple(paths.values()), focused=paths[focused])

    window = MainWindow()
    qtbot.addWidget(window)

    assert documents_dock_of(window).focused_document_path() == paths[expected]


@mark.usefixtures("real_path_stat")
def test_the_focus_is_left_alone_when_the_next_open_document_is_on_a_share(
    mocker: MockerFixture, qtbot: QtBot, tmp_path: Path
) -> None:
    """When the focused file is gone and the next one in the session is on a share that has not answered, that one
    is focused all the same: it has its dock, locked and unread, until its share answers (#464, #698).

    **Test steps:**

    * seed a session of a deleted file, a share's file and a local file, the deleted one focused
    * construct ``MainWindow``
    * verify the session's focus moved to the share's file, which is the dock's current document, waiting for its
      storage with nothing read of it
    """
    gone = tmp_path / "gone.rehu"
    remote = tmp_path / "remote.rehu"
    there = write_record(tmp_path / "there.rehu")
    seed_remembered(mocker, session_open=(gone, remote, there), focused=gone)
    treat_as_remote(mocker, remote)

    window = MainWindow()
    qtbot.addWidget(window)

    documents = documents_dock_of(window)
    assert window._MainWindow__session.focused_path == remote  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert documents.focused_document_path() == remote
    focused = documents.focused_document_widget()
    assert focused is not None
    assert focused.model.storage_wait is StorageWait.ASKING
    assert focused.model.pending
    assert focused.model.reading is None


@mark.usefixtures("real_path_stat")
def test_a_document_open_when_its_file_is_deleted_locks_as_missing_and_stays_in_the_session(
    mocker: MockerFixture, qtbot: QtBot, tmp_path: Path
) -> None:
    """The one case #464 leaves alone: a file that goes while its dock is open still shows an empty locked dock, and
    the session still records it as open (#464).

    Nothing in the app re-reads a file that has gone on its own (the open documents' re-check skips one that will not
    stat, #511), so the user's own revert is the read that finds it missing.

    **Test steps:**

    * open a real file in a window, delete it, and revert the document, which reads the file again
    * verify the dock is locked as missing and *Close Missing Files* counts it
    * save the session, and verify the file is still recorded open
    """
    del mocker
    path = write_record(tmp_path / "open.rehu")
    window = MainWindow()
    qtbot.addWidget(window)
    window.open_file(path)
    documents = documents_dock_of(window)
    (widget,) = documents.open_document_widgets()
    assert not documents.has_missing_documents()

    path.unlink()
    widget.model.revert()
    window._MainWindow__sessions.capture()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    assert [reason.kind for reason in widget.model.lock_reasons] == [LockReasonKind.MISSING]
    assert documents.has_missing_documents()
    session = window._MainWindow__session  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert session.items[path].open  # pylint: disable=no-member,useless-suppression  # a dataclass field


# endregion


# region Restoring everything (#576)


def test_the_session_is_captured_before_the_players_are_stopped(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Stopping a player puts it back in its dock and lets go of its video, so a capture after it would find neither.

    **Test steps:**

    * open a mocked document, and record the order of its capture and of the stop
    * close the window
    * verify the capture came first, and that what was captured is what the session holds
    """
    window = MainWindow()
    qtbot.addWidget(window)
    calls: list[str] = []
    view = MaximizedView(PLAYER_KIND, "a.mp4", "full_screen")
    widget = mocker.MagicMock()
    widget.model = mocker.MagicMock(path=Path("a.rehu").resolve(), dirty=False)
    widget.save_state.return_value = b"snapshot"

    def capture() -> MaximizedView:
        """Note the capture.

        :returns: the view the mocked document has maximized.
        """
        calls.append("capture")
        return view

    widget.capture_maximized.side_effect = capture
    dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    mocker.patch.object(dock, "open_document_widgets", return_value=[widget])
    mocker.patch.object(dock, "open_document_models", return_value=[widget.model])
    mocker.patch.object(dock, "stop_playback", side_effect=lambda _timeout: calls.append("stop"))

    window.closeEvent(QCloseEvent())

    assert calls == ["capture", "stop"]
    session = window._MainWindow__session  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert session.items[widget.model.path] == DocumentSessionSettings.Item(
        open=True, state=b"snapshot", maximized=view
    )


def test_what_a_document_has_maximized_is_put_back_before_its_state_is_taken(
    mocker: MockerFixture, qtbot: QtBot
) -> None:
    """The state walk finds a player's stage only back in its dock, and the docks are to be measured under it.

    **Test steps:**

    * open a mocked document, and record the order of its capture and its state
    * close the window
    * verify the capture came first
    """
    window = MainWindow()
    qtbot.addWidget(window)
    widget = mocker.MagicMock()
    widget.model = mocker.MagicMock(path=Path("a.rehu").resolve(), dirty=False)
    manager = mocker.MagicMock()
    manager.attach_mock(widget.capture_maximized, "capture")
    manager.attach_mock(widget.save_state, "state")
    widget.capture_maximized.return_value = None
    widget.save_state.return_value = b""
    dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    mocker.patch.object(dock, "open_document_widgets", return_value=[widget])
    mocker.patch.object(dock, "open_document_models", return_value=[widget.model])

    window.closeEvent(QCloseEvent())

    assert [call[0] for call in manager.mock_calls] == ["capture", "state"]


def test_the_preview_is_saved_as_its_own_entry_and_out_of_the_items(mocker: MockerFixture, qtbot: QtBot) -> None:
    """The preview joins the session under the name its layout knows it by, and stays out of what ``Open recents`` is.

    **Test steps:**

    * report a preview, clean and on disk, and close the window
    * verify the session's entry names it, and its items do not
    """
    window = MainWindow()
    qtbot.addWidget(window)
    path = Path("previewed.rehu").resolve()
    widget = mocker.MagicMock()
    widget.model = mocker.MagicMock(path=path, dirty=False, saved_on_disk=True)
    widget.save_state.return_value = b"layout"
    widget.capture_maximized.return_value = None
    dock = window._MainWindow__documents_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    mocker.patch.object(dock, "preview_document_widget", return_value=widget)
    mocker.patch.object(dock, "open_document_widgets", return_value=[widget])
    mocker.patch.object(dock, "open_document_models", return_value=[widget.model])
    mocker.patch.object(dock, "preview_dock_name", return_value="Preview-3")

    window.closeEvent(QCloseEvent())

    session = window._MainWindow__session  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert session.preview == DocumentSessionSettings.Preview(
        path, "Preview-3", DocumentSessionSettings.Item(open=True, state=b"layout")
    )
    assert path not in session.items


def test_a_preview_still_waiting_for_its_device_stays_in_the_session(
    mocker: MockerFixture, qtbot: QtBot, tmp_path: Path
) -> None:
    """Like a document on a server that is off, a preview whose share never answered is not forgotten by quitting:
    it has its dock, locked, and is saved from it (#698).

    **Test steps:**

    * seed a preview on a share that does not answer, and close the window
    * verify the entry is still there, under its name, for that file
    """
    remote = tmp_path / "remote.rehu"
    treat_as_remote(mocker, remote)
    preview = DocumentSessionSettings.Preview(remote, "Preview-1", DocumentSessionSettings.Item(open=True))

    def load(self: DocumentSessionSettings, path: Path) -> None:
        """Answer with the preview.

        :param self: the session.
        :param path: its file.
        """
        del path
        self.preview = preview

    mocker.patch.object(DocumentSessionSettings, "load", load)
    window = MainWindow()
    qtbot.addWidget(window)

    window.closeEvent(QCloseEvent())

    saved = window._MainWindow__session.preview  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert saved is not None
    assert (saved.path, saved.name) == (remote, "Preview-1")


def test_a_preview_the_reader_closed_is_not_brought_back(mocker: MockerFixture, qtbot: QtBot) -> None:
    """**Test steps:**

    * leave an entry in the session of a preview that has arrived and is gone since, and close the window with none
    * verify the entry is gone
    """
    window = MainWindow()
    qtbot.addWidget(window)
    session = window._MainWindow__session  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    session.preview = DocumentSessionSettings.Preview(
        Path("closed.rehu").resolve(), "Preview-1", DocumentSessionSettings.Item(open=True)
    )
    del mocker

    window.closeEvent(QCloseEvent())

    assert session.preview is None


def test_the_maximized_outer_dock_comes_back(qtbot: QtBot) -> None:
    """The dock filling the window is named beside the outer layout, and fills a window restored from them.

    **Test steps:**

    * maximize an outer dock on a shown window, and close it
    * build another window, verify the name reads as saved, and show it
    * verify that dock fills it
    """
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    handler = window._MainWindow__maximize_handler  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dock = window._MainWindow__log_dock  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    dock.toggleView(True)
    handler.maximize(dock)
    name = dock.objectName()
    window._MainWindow__save_window_state()  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    window.hide()

    restored = MainWindow()
    qtbot.addWidget(restored)
    restored_handler = restored._MainWindow__maximize_handler  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert restored_handler.maximized_name == name

    restored.show()

    qtbot.waitUntil(lambda: restored_handler.maximized_dock is not None, timeout=10_000)
    assert restored_handler.maximized_dock.objectName() == name


# endregion
