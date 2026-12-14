"""pytest fixtures for rehuco-agent, and the one import every one of its tests depends on.

``main_rc`` is imported below for its side effect, not for a name: importing it is what registers the
``:/icons/...`` Qt resources, and any widget carrying a themed icon -- a `LogWidget`, hence every
`DocumentWidget`, hence every `MainWindow` -- raises ``cannot open ':/icons/...' for reading`` without
it. It belongs here rather than in the modules that need it, because "the modules that need it" is not
a knowable set: a widget three levels down acquiring an icon silently adds one. Ten test modules each
carried their own copy of this import and the rest were green only by collection accident -- whichever
module ran first registered the resources for the whole process. That accident does not survive
pytest-xdist, where each worker is its own process with its own subset of modules: running
``test_documents_dock.py`` under ``-n 4`` failed 72 of its 81 tests, and the full parallel suite failed
a different 33 depending on how the scheduler happened to split the work (#262).
"""

import inspect
import json
import logging
import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, Final
from unittest.mock import patch
from uuid import UUID

from borco_core.logging import SharedRotatingFileHandler
from borco_pyside.logging import LogBridge
from borco_pyside.shortcuts import CommandRegistry
from PySide6.QtCore import QMimeData, QObject, qInstallMessageHandler
from PySide6.QtGui import QGuiApplication
from pytest import TempPathFactory, fixture
from pytest_mock import MockerFixture
from rehuco_agent import (  # pylint: disable=unused-import  # main_rc registers :/icons/... resources
    main_rc,  # noqa: F401
    node_host,
)
from rehuco_agent.app_logging import shared_log_bridge, shared_log_link_relay, shared_window_log
from rehuco_agent.commands import shared_command_registry
from rehuco_agent.dialogs import conversion_backups_dialog
from rehuco_agent.fields.widgets.markdown_view import render_markdown
from rehuco_agent.rehuco import browsers_dock, root_catalog, roots_panel
from rehuco_agent.rehuco.license_update_relay import shared_license_update_relay
from rehuco_agent.run_log import shared_run_log
from rehuco_agent.scraping.scraper_executor import ScraperExecutor, shared_scraper_executor
from rehuco_agent.scraping.shared_registry import shared_scraper_registry
from rehuco_agent.settings import (
    checksum_settings,
    deletion_settings,
    description_editor_settings,
    excluded_files_settings,
    identity_settings,
    image_viewer_settings,
    location_replacements_settings,
    location_templates_settings,
    logs_settings,
    markdown_rendering_settings,
    node_settings,
    persistent_settings,
    reference_images_settings,
    root_catalog_settings,
    scrapers_settings,
    screenshot_patterns_settings,
    shortcuts_settings,
    state_file,
    tray_settings,
    videos_settings,
    web_search_settings,
)
from rehuco_agent.settings.catalog_state_store import CatalogState, CatalogStateStore
from rehuco_agent.settings.checksum_settings import shared_checksum_settings
from rehuco_agent.settings.default_layout_settings import shared_default_layout_settings_in
from rehuco_agent.settings.deletion_settings import shared_deletion_settings
from rehuco_agent.settings.description_editor_settings import shared_description_editor_settings
from rehuco_agent.settings.excluded_files_settings import shared_excluded_files_settings
from rehuco_agent.settings.identity_settings import shared_identity_settings
from rehuco_agent.settings.image_viewer_settings import shared_image_viewer_settings
from rehuco_agent.settings.location_replacements_settings import shared_location_replacements_settings
from rehuco_agent.settings.location_templates_settings import shared_location_templates_settings
from rehuco_agent.settings.logs_settings import shared_logs_settings
from rehuco_agent.settings.markdown_rendering_settings import shared_markdown_rendering_settings
from rehuco_agent.settings.node_settings import shared_node_settings
from rehuco_agent.settings.persistent_settings import set_settings_dir
from rehuco_agent.settings.reference_images_settings import shared_reference_images_settings
from rehuco_agent.settings.root_catalog_settings import shared_root_catalog_settings
from rehuco_agent.settings.scrapers_settings import shared_scrapers_settings
from rehuco_agent.settings.screenshot_patterns_settings import shared_screenshot_patterns_settings
from rehuco_agent.settings.shortcuts_settings import shared_shortcuts_settings
from rehuco_agent.settings.tray_settings import shared_tray_settings
from rehuco_agent.settings.ui import (
    checksums_page,
    location_templates_page,
    node_block,
    screenshot_patterns_page,
    settings_dialog,
    shortcuts_page,
    tasks_page,
    tray_block,
)
from rehuco_agent.settings.videos_settings import shared_videos_settings
from rehuco_agent.settings.web_search_settings import shared_web_search_settings
from rehuco_core import DEFAULT_CHECKSUM_TRUST, DEFAULT_DELETER_PROVIDER, AppFolders, RootOverlap

from rehuco_agent_tests.move_settings_isolation import (  # noqa: F401  # pylint: disable=unused-import
    fixture_isolate_shared_move_settings,
)
from rehuco_agent_tests.progress_writes import (  # noqa: F401  # pylint: disable=unused-import
    fixture_held_writes,
    fixture_inline_progress_writes,
)
from rehuco_agent_tests.record_reads import (  # noqa: F401  # pylint: disable=unused-import
    fixture_held_reads,
    fixture_inline_record_reads,
)
from rehuco_agent_tests.record_url_isolation import (  # noqa: F401  # pylint: disable=unused-import
    fixture_isolate_shared_record_url_settings,
)
from rehuco_agent_tests.root_layout_templates_isolation import (  # noqa: F401  # pylint: disable=unused-import
    fixture_isolate_shared_root_layout_templates_settings,
)
from rehuco_agent_tests.settings_page_stubs import (  # noqa: F401  # pylint: disable=unused-import
    fixture_real_settings_pages,
    fixture_stub_settings_pages,
)
from rehuco_agent_tests.sub_docks_stub import (  # noqa: F401  # pylint: disable=unused-import
    fixture_real_sub_docks,
    fixture_stub_sub_docks,
)
from rehuco_agent_tests.tool_isolation import (  # noqa: F401  # pylint: disable=unused-import
    fixture_fake_tool_locator,
    fixture_isolate_shared_tools_settings,
)


# Mirrors every dedicated settings test's own FakeSettings exactly (see e.g.
# test_markdown_rendering_settings.py) -- kept as a separate copy rather than a shared import,
# matching this codebase's settings-test convention.
# unsupported-assignment-operation/unsupported-delete-operation: false positives on this class's
# plain dict/list attributes, seen only once a PySide6.QtCore import appears anywhere else in this
# module (see isolate_shared_run_log's own note) -- astroid's inference for this file, not a real
# issue with FakeSettings's own (correct) item assignment/deletion.
# pylint: disable=duplicate-code,unsupported-assignment-operation,unsupported-delete-operation
class FakeSettings:  # pylint: disable=invalid-name,missing-function-docstring,redefined-builtin
    """An in-memory stand-in for the ``QSettings`` group, value and array API.

    Groups nest on a prefix stack rather than being replaced, which is what ``QSettings`` itself does
    and what the array support below needs: an array opened inside a group writes under both. Every
    section that uses this opens one group at a time, so nothing existing reads differently for it.

    The array half exists for `ConversionBackupsDialogSettings`, the only section here storing a list
    ([[appendices.code-conventions]]), and follows ``QSettings``' own layout -- ``<prefix>/<n>/<key>``
    numbered from one, alongside a ``<prefix>/size`` written when the array closes. Faithful enough
    that the dialog's save-then-load round trip reads back exactly what it wrote, which is what its
    remembered-geometry and recent-roots tests assert on.
    """

    def __init__(self) -> None:
        self.__data: dict[str, Any] = {}
        self.__prefixes: list[str] = []
        self.__arrays: list[list[Any]] = []

    @property
    def __prefix(self) -> str:
        return "".join(self.__prefixes)

    def beginGroup(self, name: str) -> None:  # noqa: N802
        self.__prefixes.append(f"{name}/")

    def endGroup(self) -> None:  # noqa: N802
        if self.__prefixes:
            self.__prefixes.pop()

    def setValue(self, key: str, value: Any) -> None:  # noqa: N802
        self.__data[self.__prefix + key] = value

    def value(self, key: str, default: Any = None, type: Any = None) -> Any:  # noqa: A002, N802
        del type
        return self.__data.get(self.__prefix + key, default)

    def childGroups(self) -> list[str]:  # noqa: N802
        """The first path segment of every key nested at least one level under the open group -- what
        `DefaultLayoutSettings` enumerates its per-type entries by (#320)."""
        prefix = self.__prefix
        nested = (key[len(prefix) :] for key in self.__data if key.startswith(prefix))
        return sorted({rest.split("/")[0] for rest in nested if "/" in rest})

    def childKeys(self) -> list[str]:  # noqa: N802
        """Every key stored directly in the open group -- what a `Keymap` enumerates its overrides by
        (#343)."""
        prefix = self.__prefix
        nested = (key[len(prefix) :] for key in self.__data if key.startswith(prefix))
        return [rest for rest in nested if "/" not in rest]

    def remove(self, key: str) -> None:
        """Drop ``key`` and everything under it from the open group -- ``""`` empties the whole group,
        as ``QSettings`` does."""
        full = self.__prefix + key
        for stored in list(self.__data):
            if stored == full or stored.startswith(full + "/") or (not key and stored.startswith(full)):
                del self.__data[stored]

    def beginWriteArray(self, prefix: str, size: int = -1) -> None:  # noqa: N802
        del size
        self.__arrays.append([prefix, self.__prefix, 0])
        self.__prefixes.append(f"{prefix}/")

    def beginReadArray(self, prefix: str) -> int:  # noqa: N802
        stored = self.__data.get(f"{self.__prefix}{prefix}/size", 0)
        size = int(stored) if stored else 0
        self.__arrays.append([prefix, self.__prefix, size])
        self.__prefixes.append(f"{prefix}/")
        return size

    def setArrayIndex(self, index: int) -> None:  # noqa: N802
        prefix, _, count = self.__arrays[-1]
        self.__prefixes[-1] = f"{prefix}/{index + 1}/"
        self.__arrays[-1][2] = max(count, index + 1)

    def endArray(self) -> None:  # noqa: N802
        prefix, outer, count = self.__arrays.pop()
        self.__prefixes.pop()
        self.__data[f"{outer}{prefix}/size"] = count


# pylint: enable=duplicate-code,unsupported-assignment-operation,unsupported-delete-operation


REAL_PATH_STAT: Final = Path.stat
"""``Path.stat`` as the standard library has it, bound at import -- before :func:`default_path_stat_size` stands in."""


def drop_shared(shared: Any, release: Callable[[Any], None] | None = None) -> None:
    """Clear a process-wide ``lru_cache`` singleton, deleting the instance it held when that is a `QObject` (#529).

    Most of these instances connect their own signals to bound methods, so dropped they would sit in a reference
    cycle until the cyclic collector destroyed them -- on whichever thread allocates next, a pool thread included,
    where destroying a `QObject` can deadlock against the GUI thread. The delete is handed to ``deleteLater``,
    which the repository conftest drains after every test.

    :param shared: the ``lru_cache``-wrapped getter. One keyed by arguments is only cleared: its instances cannot be
        asked for without knowing the keys.
    :param release: what lets go of an instance that is no `QObject` but owns one -- the scraper executor's
        ``shutdown``, which waits for its pool's jobs before deleting the pool.
    """
    if shared.cache_info().currsize and not inspect.signature(shared).parameters:
        instance = shared()
        if release is not None:
            release(instance)
        elif isinstance(instance, QObject):
            instance.deleteLater()
    shared.cache_clear()


@fixture(autouse=True)
def reset_application_display_name() -> None:
    """Start every test with an empty display name -- an application naming nothing.

    Until one is set, Qt answers the application name instead, which pytest-qt sets; and a test that sets one would
    otherwise hand it to every later test in its worker. A test needing a name sets it itself.
    """
    QGuiApplication.setApplicationDisplayName("")


@fixture(autouse=True)
def reset_settings_dir() -> Iterator[None]:
    """Leave no settings dir in effect after a test (#494).

    The override is process-wide state, set by ``main()`` for a run: a test that sets it, directly or by launching
    with ``--settings-dir``, would otherwise move every later test's settings and cache.
    """
    yield
    set_settings_dir(None)


@fixture(autouse=True, scope="session")
def isolate_app_folders(tmp_path_factory: TempPathFactory) -> Iterator[None]:
    """Point the app's settings, data and cache folders at temporary ones for the whole session (#475, #395, #412).

    Everything derived from them -- the ``.ini``, the task queue, the layouts, the staging folder of an image copied
    out, a catalog's ``.rehudb`` -- would otherwise be written to, and deleted from, the developer's own folders.
    Three folders rather than one, so a test reading the wrong one fails. One set for the session, not per test: most
    tests write nothing there, and a write that does lands in pytest's temporary tree.

    :param tmp_path_factory: pytest's session temporary-directory factory.
    """
    folders = AppFolders(
        settings=tmp_path_factory.mktemp("settings"),
        data=tmp_path_factory.mktemp("data"),
        cache=tmp_path_factory.mktemp("cache"),
    )
    with patch("rehuco_agent.settings.persistent_settings.app_folders", return_value=folders):
        yield


@fixture(autouse=True)
def default_path_stat_size(mocker: MockerFixture) -> None:
    """Give ``Path.stat()`` a usable ``st_size`` by default, for every test that mocks ``Path.read_text``
    over a fake path without mocking ``Path.stat`` itself (#88).

    ``RehuDocument.load``/``TcDocument.load`` now read ``Path.stat().st_size`` *before* ``read_text`` --
    the sanity cap has to run before the file is bought into memory, not after. A great many tests here
    mock only ``read_text`` to serve a document's JSON/YAML from a path like ``/fake/info.rehu``, which
    exists nowhere on the real filesystem; without this, ``stat()`` on that path raises for real, and the
    file is refused as unreadable before the mocked content is ever reached.

    Falls back to a small stand-in **only when the real ``stat()`` call itself fails** -- a genuine path
    (``tmp_path``-backed) still reports its real size, and this defers to the real call first rather than
    always substituting one, which is also what keeps this composable with a test that patches ``Path.stat``
    itself with ``autospec=True`` (a per-test scenario needing a specific size, mtime, or failure):
    ``unittest.mock`` refuses to autospec an attribute that is already a ``Mock`` instance, so this default
    must stay a plain function, never a `MagicMock`, for a later autospec patch to compose on top of it.
    """
    original_stat = Path.stat

    def default_stat(self: Path, **kwargs: object) -> object:
        try:
            return original_stat(self, **kwargs)  # type: ignore[arg-type]
        except OSError:
            return mocker.Mock(st_size=0, st_mtime=0.0)

    mocker.patch.object(Path, "stat", default_stat)


@fixture
def real_path_stat(default_path_stat_size: None, mocker: MockerFixture) -> None:
    """Put the real ``Path.stat()`` back, for a test that writes real files under ``tmp_path`` (#395).

    The stand-in of :func:`default_path_stat_size` answers a missing file with a ``Mock``, so an atomic write to a
    new path -- which reads the destination's mode first -- dies in ``stat.S_IMODE``.

    :param default_path_stat_size: the stand-in this replaces, so it is in place first.
    :param mocker: pytest-mock fixture.
    """
    del default_path_stat_size
    mocker.patch.object(Path, "stat", REAL_PATH_STAT)


@fixture(autouse=True)
def no_links_between_roots(mocker: MockerFixture) -> None:
    """Make every comparison of roots through their links find nothing, unless a test patches it again (#498).

    Opening a ``.rehuco`` of two roots or more, and Add Root, start one on a daemon thread; the real one runs
    :func:`os.path.realpath` over the roots, which no test here creates -- and :class:`~rehuco_core.RootOverlap` is
    tested in core. What the agent makes of an answer is the subject of the tests that patch it.

    :param mocker: pytest-mock fixture.
    """
    mocker.patch.object(RootOverlap, "among_resolved", return_value=())
    mocker.patch.object(RootOverlap, "find_resolved", return_value=None)


@fixture(autouse=True, scope="session")
def warm_the_markdown_extension_cache() -> None:
    """Resolve Python-Markdown's extensions once, while the real filesystem is still visible (#262).

    ``markdown`` looks its extensions up through ``importlib.metadata`` entry points and memoizes the
    result in a process-wide ``lru_cache`` -- deliberately, "only load extension entry_points once".
    Reading entry points means reading ``*.dist-info/entry_points.txt`` through ``Path.read_text``,
    and a great many tests here patch exactly that to serve a document's JSON from a fake path. Should
    the *first* render in a process happen under such a patch, the lookup sees a tutorial document
    where an entry-point table should be, caches the empty result forever, and every later render in
    that process dies on ``ModuleNotFoundError: No module named 'fenced_code'`` -- markdown's fallback
    of importing the bare extension name once the entry point is missing.

    Which tests that hits is pure collection order: the serial suite was green only because something
    rendered before anything mocked, while ``test_documents_dock.py`` on its own -- serially or under a
    pytest-xdist worker -- failed 72 of its 81 tests. Warming here happens before the first ``mocker``
    exists, so the cache is always populated from the real filesystem, which is what production does.
    """
    render_markdown("")


class MemoryCatalogStateStore(CatalogStateStore):
    """A :class:`~rehuco_agent.settings.catalog_state_store.CatalogStateStore` that keeps every catalog's state in
    memory, so no test reads or writes the developer's real config folder."""

    def __init__(self) -> None:
        self.states: dict[UUID, CatalogState] = {}
        """What each catalog was last saved as, by its rehuco id."""

    def load(self, rehuco_id: UUID) -> CatalogState:
        return self.states.get(rehuco_id, CatalogState())

    def save(self, rehuco_id: UUID, state: CatalogState) -> None:
        self.states[rehuco_id] = state  # pylint: disable=unsupported-assignment-operation


@fixture(name="catalog_store", autouse=True)
def isolate_catalog_state_store(mocker: MockerFixture) -> MemoryCatalogStateStore:
    """Give every Browsers dock built without a store of its own one in-memory store, shared by the docks of a
    test -- so a catalog closed in one and reopened in another finds its browsers, and nothing touches disk.

    :param mocker: pytest-mock fixture.
    :returns: the store, for a test that wants to look inside.
    """
    store = MemoryCatalogStateStore()
    for module in (browsers_dock, roots_panel, root_catalog):
        mocker.patch.object(module, "CatalogStateStore", return_value=store)
    return store


@fixture(autouse=True)
def isolate_shared_markdown_rendering_settings(mocker: MockerFixture) -> Iterator[None]:
    """Isolate every test from the process-wide `MarkdownRenderingSettings` singleton.

    Without this, whichever test first calls ``shared_markdown_rendering_settings()`` (directly,
    or indirectly via ``DescriptionField.make_viewer``, which every test building a document's
    fields touches) would pin its instance -- and whatever it loaded from real persistent storage
    -- for the rest of the whole test session: leaking state between tests, and reading the
    developer's actual on-disk settings file rather than a hermetic fake. A test that specifically
    exercises this settings object (e.g. ``test_markdown_rendering_settings.py``,
    ``test_descriptions_page.py``) patches ``persistent_settings`` itself, which simply
    overrides this default for its own module.
    """
    drop_shared(shared_markdown_rendering_settings)
    mocker.patch.object(markdown_rendering_settings, "persistent_settings", return_value=FakeSettings())
    yield
    drop_shared(shared_markdown_rendering_settings)


@fixture(autouse=True)
def isolate_shared_description_editor_settings(mocker: MockerFixture) -> Iterator[None]:
    """Isolate every test from the process-wide `DescriptionEditorSettings` singleton (#69).

    Same rationale as :func:`isolate_shared_markdown_rendering_settings`, and reached the same
    indirect way: whichever test first builds a document's fields (``DescriptionField.make_editor``)
    would otherwise pin an instance loaded from the developer's real on-disk settings for the rest
    of the session. Tests that specifically exercise these settings patch ``persistent_settings``
    themselves.
    """
    drop_shared(shared_description_editor_settings)
    mocker.patch.object(description_editor_settings, "persistent_settings", return_value=FakeSettings())
    yield
    drop_shared(shared_description_editor_settings)


@fixture(autouse=True)
def isolate_shared_shortcuts_settings(mocker: MockerFixture) -> Iterator[None]:
    """Isolate every test from the process-wide `ShortcutsSettings` singleton (#343).

    Same rationale as :func:`isolate_shared_markdown_rendering_settings`, reached through
    :func:`isolate_shared_command_registry`: the registry applies this keymap to every action it binds, so
    a keymap loaded from the developer's real settings would re-key the whole suite.
    """
    drop_shared(shared_shortcuts_settings)
    mocker.patch.object(shortcuts_settings, "persistent_settings", return_value=FakeSettings())
    yield
    drop_shared(shared_shortcuts_settings)


@fixture(autouse=True)
def isolate_shared_command_registry(isolate_shared_shortcuts_settings: None) -> Iterator[None]:
    """Give every test a fresh command registry, and leave none installed behind it (#343).

    The registry is installed for generic widgets to bind through, so one left over from an earlier test
    would hand that test's keymap -- and its bindings -- to every widget built later on the worker.

    :param isolate_shared_shortcuts_settings: the keymap the fresh registry is built from, isolated first.
    """
    del isolate_shared_shortcuts_settings
    drop_shared(shared_command_registry)
    CommandRegistry.uninstall()
    yield
    drop_shared(shared_command_registry)
    CommandRegistry.uninstall()


@fixture(autouse=True)
def isolate_shared_identity_settings(mocker: MockerFixture) -> Iterator[None]:
    """Isolate every test from the process-wide `IdentitySettings` singleton (#99).

    Same rationale as :func:`isolate_shared_markdown_rendering_settings`: whichever test first
    calls ``shared_identity_settings()`` (directly, or indirectly via ``DocumentsDock``'s open
    paths or ``MainWindow``'s `IdentityPage`) would otherwise pin an instance loaded from the
    developer's real on-disk settings for the rest of the session. Tests that specifically
    exercise the identity settings patch ``persistent_settings`` themselves.
    """
    drop_shared(shared_identity_settings)
    mocker.patch.object(identity_settings, "persistent_settings", return_value=FakeSettings())
    yield
    drop_shared(shared_identity_settings)


@fixture(autouse=True)
def isolate_shared_image_viewer_settings(mocker: MockerFixture) -> Iterator[None]:
    """Isolate every test from the process-wide `ImageViewerSettings` singleton (#160).

    Same rationale as :func:`isolate_shared_markdown_rendering_settings`: whichever test first
    clicks a thumbnail (or builds an `ImagesDisplayPage`) would otherwise pin an instance loaded from
    the developer's real on-disk settings for the rest of the session -- and decide, from that file,
    which surface every later test's viewer opens on.

    Tests that specifically exercise the image-viewer settings patch ``persistent_settings``
    themselves.
    """
    drop_shared(shared_image_viewer_settings)
    mocker.patch.object(image_viewer_settings, "persistent_settings", return_value=FakeSettings())
    yield
    drop_shared(shared_image_viewer_settings)


@fixture(autouse=True)
def isolate_shared_root_catalog_settings(mocker: MockerFixture) -> Iterator[None]:
    """Isolate every test from the process-wide `RootCatalogSettings` singleton (#457).

    Same rationale as :func:`isolate_shared_image_viewer_settings`: a test that builds a `MainWindow` would otherwise
    pin an instance loaded from the developer's real on-disk settings, and a menu toggle would write back to it.
    """
    drop_shared(shared_root_catalog_settings)
    mocker.patch.object(root_catalog_settings, "persistent_settings", return_value=FakeSettings())
    yield
    drop_shared(shared_root_catalog_settings)


@fixture(autouse=True)
def isolate_shared_reference_images_settings(mocker: MockerFixture) -> Iterator[None]:
    """Isolate every test from the process-wide `ReferenceImagesSettings` singleton (#222).

    Same rationale as :func:`isolate_shared_markdown_rendering_settings`: whichever test first builds an
    `ImagesFilesPage` (directly, or via ``MainWindow``) would otherwise pin an instance loaded from
    the developer's real on-disk settings for the rest of the session -- and decide, from that file, which
    archive entries every later test's enumeration counts.

    Tests that specifically exercise the reference-images settings patch ``persistent_settings``
    themselves.
    """
    drop_shared(shared_reference_images_settings)
    mocker.patch.object(reference_images_settings, "persistent_settings", return_value=FakeSettings())
    yield
    drop_shared(shared_reference_images_settings)


@fixture(autouse=True)
def isolate_shared_scrapers_settings(mocker: MockerFixture) -> Iterator[None]:
    """Isolate every test from the process-wide `ScrapersSettings` singleton, and the shared
    `ScraperRegistry`/`ScraperExecutor` that read it (#269).

    Same rationale as :func:`isolate_shared_markdown_rendering_settings`: whichever test first opens
    the Scrapers settings page, or builds a `ScrapeJob` through the shared registry, would otherwise
    pin an instance loaded from the developer's real on-disk settings -- and scan whatever real folder
    that names -- for the rest of the session. The registry and the executor are cleared alongside the
    settings they are built from, for the same reason `isolate_shared_log_bridge` clears what depends
    on `shared_logs_settings`.

    Tests that specifically exercise the scrapers settings patch ``persistent_settings`` themselves.

    Also patched where :func:`~rehuco_agent.settings.persistent_settings.config_folder` resolves it, which
    is what the scripts and persona folders -- and every other app-owned file -- are derived from (#361).
    """
    drop_shared(shared_scrapers_settings)
    drop_shared(shared_scraper_registry)
    drop_shared(shared_scraper_executor, ScraperExecutor.shutdown)
    mocker.patch.object(scrapers_settings, "persistent_settings", return_value=FakeSettings())
    mocker.patch.object(persistent_settings, "persistent_settings", return_value=FakeSettings())
    yield
    drop_shared(shared_scrapers_settings)
    drop_shared(shared_scraper_registry)
    drop_shared(shared_scraper_executor, ScraperExecutor.shutdown)


@fixture(autouse=True)
def isolate_shared_deletion_settings(mocker: MockerFixture) -> Iterator[None]:
    """Isolate every test from the process-wide `DeletionSettings` singleton (#291, #312).

    Same rationale as :func:`isolate_shared_markdown_rendering_settings`: whichever test first calls
    ``RehuDocumentImageOrganizer.remove`` with no explicit deleter (directly, or via `ImageSelector`)
    would otherwise pin an instance loaded from the developer's real on-disk settings for the rest of
    the session -- and decide, from that file, whether every later test's delete tries the Recycle Bin.

    Tests that specifically exercise the deletion settings patch ``persistent_settings``
    themselves.
    """
    drop_shared(shared_deletion_settings)
    mocker.patch.object(deletion_settings, "persistent_settings", return_value=FakeSettings())
    yield
    drop_shared(shared_deletion_settings)


@fixture(autouse=True)
def reset_deleter_provider() -> Iterator[None]:
    """Put the process-wide `DeleterProvider` back to core's plain unlink after every test (#298).

    `MainWindow` installs the agent's Recycle Bin accessor on it when it wires up the queue, and the
    singleton outlives the window -- so without this, every test built after a ``MainWindow`` test
    (rehuco-core's own job tests included, when the packages run in one session) would find a
    `RecycleBinDeleter` where it asserts the default.
    """
    yield
    DEFAULT_DELETER_PROVIDER.reset()


@fixture(autouse=True)
def reset_checksum_trust() -> Iterator[None]:
    """Detach the process-wide `ChecksumTrust` after every test (#358).

    `MainWindow` attaches it to a real cache file when it wires up the queue, and the singleton outlives
    the window -- so without this, every test built after a ``MainWindow`` test (rehuco-core's own job
    tests included, when the packages run in one session) would find a location this machine has
    supposedly already verified, rather than the untracked default a checksum-state test assumes.
    """
    yield
    DEFAULT_CHECKSUM_TRUST.attach(None)


@fixture(autouse=True)
def isolate_shared_excluded_files_settings(mocker: MockerFixture) -> Iterator[None]:
    """Isolate every test from the process-wide `ExcludedFilesSettings` singleton (#226).

    Same rationale as :func:`isolate_shared_markdown_rendering_settings`: whichever test first builds an
    `ExcludedFilesPage` (directly, or via ``MainWindow``) would otherwise pin an instance loaded from the
    developer's real on-disk settings for the rest of the session -- and decide, from that file, which
    files every later test's size scan and checksum run leave out.

    Tests that specifically exercise the excluded-files settings patch ``persistent_settings``
    themselves.
    """
    drop_shared(shared_excluded_files_settings)
    mocker.patch.object(excluded_files_settings, "persistent_settings", return_value=FakeSettings())
    yield
    drop_shared(shared_excluded_files_settings)


@fixture(autouse=True)
def isolate_shared_screenshot_patterns_settings(mocker: MockerFixture) -> Iterator[None]:
    """Isolate every test from the process-wide `ScreenshotPatternsSettings` singleton (#53, #287).

    Same rationale as :func:`isolate_shared_excluded_files_settings`: whichever test first builds a
    `ScreenshotPatternsPage` (directly, or via ``MainWindow``) would otherwise pin an instance loaded
    from the developer's real on-disk settings for the rest of the session -- and decide, from that
    file, which images every later test's conversion and content walk treat as legacy screenshots.

    `ScreenshotPatternsPage` is patched too, with the same stand-in: it saves through its own import of
    ``persistent_settings``, so a test committing it -- directly, or through ``MainWindow``'s settings
    dialog under "Apply changes as they're made" -- would otherwise reach the developer's real file.

    Tests that specifically exercise the screenshot-pattern settings patch ``persistent_settings``
    themselves.
    """
    drop_shared(shared_screenshot_patterns_settings)
    fake = FakeSettings()
    mocker.patch.object(screenshot_patterns_settings, "persistent_settings", return_value=fake)
    mocker.patch.object(screenshot_patterns_page, "persistent_settings", return_value=fake)
    yield
    drop_shared(shared_screenshot_patterns_settings)


@fixture(autouse=True)
def isolate_shared_location_templates_settings(mocker: MockerFixture) -> Iterator[None]:
    """Isolate every test from the process-wide `LocationTemplatesSettings` singleton (#322).

    Same rationale as :func:`isolate_shared_screenshot_patterns_settings`: whichever test first builds a
    `NameSuggestionModel` or a `LocationTemplatesPage` (directly, or via ``MainWindow``) would otherwise
    pin an instance loaded from the developer's real on-disk settings for the rest of the session -- and
    decide, from that file, which rename suggestions every later test's `PathField` offers.

    `LocationTemplatesPage` is patched too, with the same stand-in, for the reason
    :func:`isolate_shared_screenshot_patterns_settings` gives.

    Tests that specifically exercise the location-templates settings patch ``persistent_settings``
    themselves.
    """
    drop_shared(shared_location_templates_settings)
    fake = FakeSettings()
    mocker.patch.object(location_templates_settings, "persistent_settings", return_value=fake)
    mocker.patch.object(location_templates_page, "persistent_settings", return_value=fake)
    yield
    drop_shared(shared_location_templates_settings)


@fixture(autouse=True)
def isolate_shared_location_replacements_settings(mocker: MockerFixture) -> Iterator[None]:
    """Isolate every test from the process-wide `LocationReplacementsSettings` singleton (#350).

    Same rationale as :func:`isolate_shared_location_templates_settings`: whichever test first builds a
    `NameSuggestionModel` or a `LocationTemplatesPage`/`LocationReplacementsPage` (directly, or via
    ``MainWindow``) would otherwise pin an instance loaded from the developer's real on-disk settings for
    the rest of the session.

    Tests that specifically exercise the location-replacements settings patch ``persistent_settings``
    themselves.
    """
    drop_shared(shared_location_replacements_settings)
    mocker.patch.object(location_replacements_settings, "persistent_settings", return_value=FakeSettings())
    yield
    drop_shared(shared_location_replacements_settings)


@fixture(autouse=True)
def isolate_shared_web_search_settings(mocker: MockerFixture) -> Iterator[None]:
    """Isolate every test from the process-wide `WebSearchSettings` singleton (#388).

    Same rationale as :func:`isolate_shared_location_replacements_settings`: whichever test first builds a
    `DocumentWidget` or the Scrapers page would otherwise pin an instance loaded from the developer's real
    on-disk settings for the rest of the session.

    Tests that specifically exercise the web search settings patch ``persistent_settings`` themselves.
    """
    drop_shared(shared_web_search_settings)
    mocker.patch.object(web_search_settings, "persistent_settings", return_value=FakeSettings())
    yield
    drop_shared(shared_web_search_settings)


@fixture(autouse=True)
def isolate_shared_checksum_settings(mocker: MockerFixture) -> Iterator[None]:
    """Isolate every test from the process-wide `ChecksumSettings` singleton (#242).

    Same rationale as :func:`isolate_shared_excluded_files_settings`, with one more reason to insist:
    this singleton decides which algorithm a run records under, whether a verify may create a record,
    and -- through ``last_sweep_root`` -- writes back to storage. A test that reached the developer's
    real ``.ini`` would both read their catalog's settings and overwrite the folder they last swept.
    """
    drop_shared(shared_checksum_settings)
    fake = FakeSettings()
    mocker.patch.object(checksum_settings, "persistent_settings", return_value=fake)
    # `ChecksumsPage` reaches storage through its own import of `persistent_settings` rather than
    # through the shared instance, so patching the section alone left it on the real one. The settings
    # dialog asks every page whether it is dirty on each edit, and `is_dirty` builds a `QSettings` and
    # re-parses the developer's actual .ini every time it is asked: 2036 real reads of a real file in
    # one profiled run of the window and dock suites (#262). It shares this fixture's fake rather than
    # taking its own, so a Save made through the page is what the shared instance then reads.
    mocker.patch.object(checksums_page, "persistent_settings", return_value=fake)
    yield
    drop_shared(shared_checksum_settings)


@fixture(autouse=True)
def isolate_conversion_backups_dialog_settings(mocker: MockerFixture) -> FakeSettings:
    """Isolate every test building a `ConversionBackupsDialog` from real persistent storage (#262).

    The sharpest of these, because this one **wrote**. The dialog saves on close and again whenever a
    scan finishes, so a suite run appended the tests' own fake roots -- ``/fake/library`` and friends --
    to the developer's real recent-roots list and overwrote the geometry they had left the dialog at.
    Under ``make cov-parallel`` that became several worker processes writing one .ini at once, which is
    where a worker died mid-``load`` with a fatal fault rather than a test failure.

    Nothing patched it before: unlike its neighbors the dialog has no settings *page*, so it fell
    outside the section-by-section isolation above and was reached only through the dialog's own tests.

    :returns: the in-memory stand-in the dialog loads from and saves to -- the same object across one
        test, so its close-then-reopen geometry round trip still reads back what it wrote.
    """
    fake = FakeSettings()
    mocker.patch.object(conversion_backups_dialog, "persistent_settings", return_value=fake)
    return fake


@fixture(autouse=True)
def isolate_tasks_page_settings(mocker: MockerFixture) -> FakeSettings:
    """Isolate every test building a `TasksPage` from real persistent storage (#262).

    `TasksSettings` is read where it is needed rather than held as a process-wide singleton, so unlike
    its neighbors above there is no cache to clear -- but the page still reaches storage through its
    own import of ``persistent_settings``, and the settings dialog asks it whether it is dirty on every
    edit. Each ask built a ``QSettings`` over the developer's real ``.ini`` and re-parsed it: 2372 real
    reads in one profiled run, and the second-largest such leak after `ChecksumsPage`.

    :returns: the in-memory stand-in the page loads from and saves to, for a test that wants to seed it
        or assert on what was written.
    """
    fake = FakeSettings()
    mocker.patch.object(tasks_page, "persistent_settings", return_value=fake)
    return fake


class MemoryStateFiles:
    """An in-memory stand-in for the state files (#404): what :mod:`rehuco_agent.settings.state_file` would keep on
    disk, held by path, so no test ever touches a real config folder."""

    def __init__(self) -> None:
        self.files: dict[Path, str] = {}
        """Each written file's JSON text, by path."""

    def read(self, path: Path, version: int) -> dict[str, Any] | None:
        """Answer as ``read_state_file`` does for the file held at ``path``."""
        text = self.files.get(path)
        values = json.loads(text) if text is not None else None
        return values if isinstance(values, dict) and values.get("version") == version else None

    def write(self, path: Path, version: int, values: dict[str, Any]) -> None:
        """Keep the JSON ``write_state_file`` would write."""
        self.files[path] = json.dumps({"version": version, **values})  # pylint: disable=unsupported-assignment-operation


@fixture(autouse=True, name="state_files")
def isolate_state_files(mocker: MockerFixture) -> MemoryStateFiles:
    """Keep the settings that live in JSON files (#404) off the developer's real config folder.

    Patched on :mod:`~rehuco_agent.settings.state_file` itself, which the session, window and layout settings call
    through the module, so one patch covers every consumer.

    :returns: the in-memory files, for a test that wants to seed them or assert on what was written.
    """
    files = MemoryStateFiles()
    mocker.patch.object(state_file, "read_state_file", side_effect=files.read)
    mocker.patch.object(state_file, "write_state_file", side_effect=files.write)
    # the stores that read JSON through the module directly remember a file that failed to read (#478),
    # process-wide; a test's damaged file must not have a later test's save set it aside
    state_file.UNREAD.clear()
    return files


@fixture(autouse=True)
def isolate_shared_default_layout_settings() -> Iterator[None]:
    """Isolate every test from the process-wide `DefaultLayoutSettings` singleton (#62).

    Same rationale as :func:`isolate_shared_markdown_rendering_settings`: every `DocumentsDock` reads
    this when it builds a new document dock, and every `DocumentWidget`'s "Save current layout as
    default"/"Reset default layout" actions write it. Without this, whichever test first opened a
    document would pin an instance loaded from the developer's real on-disk settings for the rest of
    the session. (The layouts are saved to a file, which :func:`isolate_state_files` keeps in memory.)
    """
    drop_shared(shared_default_layout_settings_in)
    yield
    drop_shared(shared_default_layout_settings_in)


@fixture(autouse=True)
def isolate_shared_videos_settings(mocker: MockerFixture) -> Iterator[None]:
    """Isolate every test from the process-wide `VideosSettings` singleton (#225).

    Same rationale as :func:`isolate_shared_markdown_rendering_settings`: whichever test first builds a
    Videos page (directly, or via ``MainWindow``) would otherwise pin an instance loaded from the
    developer's real on-disk settings for the rest of the session -- and decide, from that file, which
    backend every later test's duration scan would probe with.

    Tests that specifically exercise the videos settings patch ``persistent_settings`` themselves.
    """
    drop_shared(shared_videos_settings)
    mocker.patch.object(videos_settings, "persistent_settings", return_value=FakeSettings())
    yield
    drop_shared(shared_videos_settings)


@fixture(autouse=True)
def isolate_shared_logs_settings(mocker: MockerFixture) -> Iterator[None]:
    """Isolate every test from the process-wide `LogsSettings` singleton (#200).

    Same rationale as :func:`isolate_shared_markdown_rendering_settings`: whichever test first builds a
    log surface (directly, or via ``MainWindow`` or any ``DocumentWidget``) would otherwise pin an
    instance loaded from the developer's real on-disk settings for the rest of the session -- and decide,
    from that file, how many records every later test's log docks keep.

    Tests that specifically exercise the log settings patch ``persistent_settings`` themselves.
    """
    drop_shared(shared_logs_settings)
    mocker.patch.object(logs_settings, "persistent_settings", return_value=FakeSettings())
    yield
    drop_shared(shared_logs_settings)


@fixture(autouse=True)
def isolate_shared_tray_settings(mocker: MockerFixture) -> Iterator[None]:
    """Isolate every test from the process-wide `TraySettings` singleton (#205).

    Same rationale as :func:`isolate_shared_markdown_rendering_settings`: every `MainWindow` reads
    this at construction to decide whether to build a tray icon, so without this whichever test
    first built one would pin an instance loaded from the developer's real on-disk settings -- and a
    tray icon left enabled there would build (and never tear down) a real `QSystemTrayIcon` in every
    later test's window.

    Tests that specifically exercise the tray settings patch ``persistent_settings`` themselves.
    """
    drop_shared(shared_tray_settings)
    fake = FakeSettings()
    mocker.patch.object(tray_settings, "persistent_settings", return_value=fake)
    # the block's own import site too, unlike the other sections here: its Save is reachable from
    # the System Integration page (#205), so an unpatched one would write the
    # developer's real settings file from any test that applies a settings page
    mocker.patch.object(tray_block, "persistent_settings", return_value=fake)
    yield
    drop_shared(shared_tray_settings)


@fixture(autouse=True)
def isolate_shared_node_settings(mocker: MockerFixture) -> Iterator[None]:
    """Isolate every test from the process-wide `NodeSettings` singleton, and keep every `MainWindow` from
    starting a real node process (#506).

    Same rationale as :func:`isolate_shared_tray_settings` for the settings. On top of it, `NodeHost.start_later`
    is made a no-op: the window arms it at construction, and a test whose event loop runs past the delay would
    otherwise spawn ``rehuco-agent --node`` as a real child of the test process. Tests of the host itself start
    the node explicitly, with their own command.
    """
    drop_shared(shared_node_settings)
    fake = FakeSettings()
    mocker.patch.object(node_settings, "persistent_settings", return_value=fake)
    mocker.patch.object(node_block, "persistent_settings", return_value=fake)
    mocker.patch.object(node_host.NodeHost, "start_later")
    yield
    drop_shared(shared_node_settings)


@fixture(autouse=True)
def isolate_shared_log_bridge() -> Iterator[None]:
    """Isolate every test from the process-wide `LogBridge` (#200), the link relay (#700), the window's log
    holder the strips outside a document keep their banners' records in (#709) and the License Update relay (#724).

    Two reasons, and the second is the sharp one. The bridge subscribes to
    :func:`~rehuco_agent.settings.logs_settings.shared_logs_settings` for its limit, so a bridge built in
    one test would stay wired to the settings object that test's own isolation has already replaced.
    And it **installs itself on the root logger**: without this teardown every test that builds a window
    would leave another handler there, so by the end of a session one record would be cached dozens of
    times over by bridges nothing can reach.

    Any bridge is removed from the root logger and closed, not merely forgotten -- dropping the cached
    reference alone would leave the handler attached and `logging`'s own module-level handler list
    holding it.
    """
    shared = (shared_log_bridge, shared_log_link_relay, shared_window_log, shared_license_update_relay)
    for each in shared:
        drop_shared(each)
    yield
    root = logging.getLogger()
    for handler in [handler for handler in root.handlers if isinstance(handler, LogBridge)]:
        root.removeHandler(handler)
        handler.close()
    for each in shared:
        drop_shared(each)


@fixture(autouse=True)
def isolate_shared_run_log() -> Iterator[None]:
    """Isolate every test from the process-wide `RunLog` singleton (#362).

    Same rationale as :func:`isolate_shared_log_bridge`, plus more to undo: whichever test first
    starts one installs real ``sys.excepthook``/``threading.excepthook``/``sys.unraisablehook`` and a
    Qt message handler, and attaches a `SharedRotatingFileHandler` pointed at the developer's real
    config folder -- all of that would otherwise survive into every later test in the session.
    """
    drop_shared(shared_run_log)
    yield
    root = logging.getLogger()
    for handler in [handler for handler in root.handlers if isinstance(handler, SharedRotatingFileHandler)]:
        root.removeHandler(handler)
        handler.close()
    sys.excepthook = sys.__excepthook__
    threading.excepthook = threading.__excepthook__
    sys.unraisablehook = sys.__unraisablehook__
    qInstallMessageHandler(None)
    drop_shared(shared_run_log)


@fixture(autouse=True)
def isolate_shortcuts_page_settings(mocker: MockerFixture) -> FakeSettings:
    """Isolate every test building a `ShortcutsPage` from real persistent storage (#344).

    The page restores its search text and sort on construction and saves them on every change, and saves
    the keymap through the same import -- so any test building one, directly or via ``MainWindow``, would
    otherwise read and write the developer's own settings.

    :returns: the in-memory stand-in the page loads from and saves to.
    """
    fake = FakeSettings()
    mocker.patch.object(shortcuts_page, "persistent_settings", return_value=fake)
    return fake


@fixture(autouse=True)
def isolate_settings_dialog_settings(mocker: MockerFixture) -> FakeSettings:
    """Isolate every test building a `SettingsDialog` from real persistent storage (#76).

    The dialog restores its filter toggles on construction and saves them on every change, so
    without this any test constructing one (directly, or via ``MainWindow``) would read -- and
    overwrite -- the developer's own on-disk settings, and leak toggle state into later tests.

    :returns: the in-memory stand-in the dialog loads from and saves to, for a test that wants to
        seed it or assert on what was written.
    """
    fake = FakeSettings()
    mocker.patch.object(settings_dialog, "persistent_settings", return_value=fake)
    return fake


@fixture
def clipboard(qapp: object) -> Iterator[None]:
    """Hand a test the system clipboard and put back what the developer had on it (#485).

    A test that copies an image writes the real clipboard when the platform is not offscreen; clearing it afterward
    would still lose what was there, and a clear after an assertion is skipped by a failure. This restores every format
    held at the start, in a ``finally``, whatever the test did -- or clears it when nothing was held, which is every
    test under the offscreen platform: a process that exits with a Python-made ``QMimeData`` on the clipboard
    segfaults in Qt's teardown (measured; CI's serial run, exit 139). A run on a real platform that restores data
    still ends that way.

    :param qapp: the application, which the clipboard needs.
    """
    del qapp
    board = QGuiApplication.clipboard()
    saved = QMimeData()
    held = board.mimeData()
    if held is not None:
        for mime_format in held.formats():
            saved.setData(mime_format, held.data(mime_format))
    try:
        yield
    finally:
        if saved.formats():
            board.setMimeData(saved)
        else:
            board.clear()
