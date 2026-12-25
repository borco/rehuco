"""Tests for the Root Catalog and its two docks: opening a ``.rehuco``, scanning its roots through the queue, the
Roots view over its roots and the browsers listing and opening what the cache holds (#377, #461).

No file is ever created: ``Path.read_text`` serves the ``.rehuco`` and ``atomic_write_text`` is captured. The cache
is never opened: the catalog's :class:`~rehuco_core.Catalog` is a mock (``catalog``), answering what each test
sets, and :meth:`CatalogCache.open <rehuco_core.CatalogCache.open>` hands the jobs a mock cache (``cache``) (#541).
"""

# the docks have a broad surface (opening, scanning, editing roots, a read-only mode, layout, the queue listener);
# one cohesive module reads better than an arbitrary split, so the module-length cap is lifted here, as it is for
# test_main_window.py and test_rehu_document_model.py
# pylint: disable=too-many-lines

import base64
import json
import logging
import os
import threading
import warnings
from collections.abc import Collection, Generator, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Final, cast
from unittest.mock import MagicMock, Mock
from uuid import UUID, uuid4

import PySide6QtAds as QtAds
from borco_pyside.qtads import tab_close_button, tab_label, tab_maximize_button
from borco_pyside.widgets import MessageBanner, RowBandDelegate
from PySide6.QtCore import QItemSelectionModel, QModelIndex, QPoint, Qt, QUrl
from PySide6.QtGui import QAction, QContextMenuEvent, QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QLabel,
    QListView,
    QMenu,
    QMessageBox,
    QSplitter,
)
from pytest import LogCaptureFixture, MonkeyPatch, fixture, mark, param
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.rehuco import BrowsersDock, RootCatalog, RootsPanel, TableBrowser
from rehuco_agent.rehuco.add_roots_dialog import AddRootsDialog
from rehuco_agent.rehuco.browser_presets import browser_presets
from rehuco_agent.rehuco.catalog_jobs import CatalogJobs
from rehuco_agent.rehuco.catalog_table_model import CatalogColumn
from rehuco_agent.rehuco.root_holds import RootHolds
from rehuco_agent.rehuco.root_properties_editor import RootPropertiesEditor
from rehuco_agent.rehuco.root_storage import ROOT_STORAGE_LABELS
from rehuco_agent.rehuco.roots_adding import RootsAdding
from rehuco_agent.rehuco.roots_item_delegate import RootsItemDelegate
from rehuco_agent.rehuco.roots_management import managing_record
from rehuco_agent.rehuco.roots_node import NodeListing, RootsNodeKind
from rehuco_agent.rehuco.roots_preview import RootsPreview
from rehuco_agent.resource_events import ResourceEvents
from rehuco_agent.settings.catalog_state_store import TABLE_BROWSER_KIND, BrowserState, CatalogState
from rehuco_agent.settings.checksum_settings import shared_checksum_settings
from rehuco_agent.settings.root_catalog_settings import shared_root_catalog_settings
from rehuco_core import (
    FINISHED_JOB_STATES,
    PRIORITY_BACKGROUND,
    PRIORITY_DEFAULT,
    CandidateKind,
    Catalog,
    CatalogCache,
    CatalogField,
    CatalogRecord,
    CatalogRoot,
    CatalogRow,
    CatalogSession,
    CatalogSnapshot,
    CatalogUnreadable,
    ClearCatalogRootJob,
    GenerateChecksumsJob,
    JobControl,
    MappedRoot,
    RecordKind,
    RecordsChecked,
    RehucoFile,
    Relocation,
    RootCandidate,
    RootPick,
    RootScanEffects,
    RootScanOutcome,
    RootScanResult,
    RootStorage,
    TaskJobBase,
    TaskQueue,
    VerifyChecksumsJob,
    sanitize_name,
)
from rehuco_core.access import Changed, FolderChanged, KeyRelocation, ResourceKey
from rehuco_core.notify import RootNotifiers

from rehuco_agent_tests.conftest import MemoryCatalogStateStore
from rehuco_agent_tests.delete_at_teardown import DeleteAtTeardown
from rehuco_agent_tests.mapped_roots import location_at, mapped_root, resolve_test_location

REAL_READ_TEXT: Final = Path.read_text
"""The real :meth:`Path.read_text`, bound before a fixture patches it."""

REHUCO_PATH: Final = Path("/fake/home.rehuco")
OTHER_PATH: Final = Path("/fake/other.rehuco")
REHUCO_ID: Final = "6f1c5e0a-1b2c-4d3e-8f90-a1b2c3d4e5f6"
ROOT_IDS: Final = ("a41b9c3d-0000-4000-8000-000000000001", "a41b9c3d-0000-4000-8000-000000000002")
TUTORIALS: Final = Path.cwd() / "fake" / "tutorials"
PACKS: Final = Path.cwd() / "fake" / "packs"

GATE_TIMEOUT: Final = 120.0
"""How long a gate job blocks before giving up on being released, in seconds -- a deadlock guard, never a wait
anything is meant to reach, and deliberately far longer than :data:`WAIT_TIMEOUT_MS`."""

WAIT_TIMEOUT_MS: Final = 10_000
"""How long a ``waitUntil`` gives the GUI thread to show an effect -- generous, since the first wait in a Qt
test may be the spin that drains a deferred-deletion backlog."""

HOME: Final = {
    "format_version": 4,
    "id": REHUCO_ID,
    "roots": [
        {"id": ROOT_IDS[0], "location": location_at(TUTORIALS), "label": "tutorials"},
        {"id": ROOT_IDS[1], "location": location_at(PACKS), "label": "packs"},
    ],
}


@fixture(name="cached_rows")
def fixture_cached_rows() -> list[CatalogRow]:
    """The rows the mock catalog answers from (:func:`hold`): none, until a scan lands some or the test puts them
    there.

    :returns: the rows, in the cache's order; the test's own list, so changing it changes what the catalog holds.
    """
    return []


def hold(catalog: Mock, cache: MagicMock, rows: list[CatalogRow]) -> None:
    """Make the mock catalog and cache keep to their contracts over ``rows``, as far as the catalog under test acts on
    them:

    * the roots are the ones the catalog was last handed (``prepare``, ``reconcile``), never scanned, each as
      reachable as ``mark_reachable`` last said -- and, as the cache does, any it held before whose ``.rehuroot`` is
      among the held files handed with them (#577);
    * a read, a read by ids, a lookup by key and a root's count answer from ``rows``;
    * a rename moves the rows at or beneath its source (``follow``);
    * a scan's write replaces its root's rows with what it found, each record keeping its id from one scan to the next,
      and reports the rows it touched (``apply_root_scan``).

    :param catalog: the mock catalog.
    :param cache: the mock cache the jobs open.
    :param rows: what the catalog holds, read at each call.
    """
    file_roots: dict[UUID, MappedRoot] = {}
    reachable: dict[UUID, bool] = {}
    ids: dict[tuple[UUID, str], int] = {}

    def take_roots(roots: Sequence[MappedRoot], held_files: Collection[Path] = ()) -> None:
        wanted = {root.root_id for root in roots}
        held = [root for root in file_roots.values() if root.root_id not in wanted and root.file in held_files]
        file_roots.clear()
        file_roots.update((root.root_id, root) for root in [*roots, *held])

    def prepare(cache_path: Path, roots: Sequence[MappedRoot], held_files: Collection[Path] = ()) -> CatalogSession:
        take_roots(roots, held_files)
        return CatalogSession(cache_path, frozenset(file_roots))

    def key_of(row: CatalogRow) -> Path | None:
        root = file_roots.get(row.root_id)
        return None if root is None else root.path.joinpath(*row.record.path.split("/"))

    def follow(relocation: KeyRelocation) -> set[int]:
        moved: set[int] = set()
        for source, destination in relocation.to_local().pairs:
            for index, row in enumerate(rows):
                path = key_of(row)
                if path is not None and path.is_relative_to(source):
                    landed = (destination / path.relative_to(source)).relative_to(file_roots[row.root_id].path)
                    rows[index] = replace(row, record=replace(row.record, path=landed.as_posix()))
                    moved.add(row.resource_id)
        return moved

    def apply_root_scan(
        root_id: UUID, records: Sequence[CatalogRecord], *, effects: RootScanEffects | None = None, **_: object
    ) -> bool:
        label = file_roots[root_id].label
        found = [
            CatalogRow(ids.setdefault((root_id, record.path), len(ids) + 1), root_id, label, record, 0.0)
            for record in records
        ]
        gone = {row.resource_id for row in rows if row.root_id == root_id} - {row.resource_id for row in found}
        order = list(file_roots)
        rows[:] = sorted(
            [row for row in rows if row.root_id != root_id] + found,
            key=lambda row: (order.index(row.root_id), row.record.path),
        )
        if effects is not None:
            effects.touched.update(row.resource_id for row in found)
            effects.touched.update(gone)
        return True

    catalog.prepare.side_effect = prepare
    catalog.reconcile.side_effect = take_roots
    catalog.roots.side_effect = lambda: tuple(
        CatalogRoot(
            root.root_id, root.label, root.path, position, root.removable, reachable.get(root.root_id), None, root.file
        )
        for position, root in enumerate(file_roots.values())
    )
    catalog.root_read_from.side_effect = lambda root_file: next(
        (root for root in catalog.roots() if root.root_file == root_file), None
    )
    catalog.mark_reachable.side_effect = reachable.__setitem__
    catalog.query.side_effect = lambda _query, *, ids=None: [
        row for row in rows if ids is None or row.resource_id in ids
    ]
    catalog.row.side_effect = lambda key: next((row for row in rows if key_of(row) == key.path), None)
    catalog.count.side_effect = lambda root_id: sum(row.root_id == root_id for row in rows)
    catalog.follow.side_effect = follow
    cache.apply_root_scan.side_effect = apply_root_scan


@fixture(name="cache")
def fixture_cache(mocker: MockerFixture) -> MagicMock:
    """Make every :meth:`CatalogCache.open <rehuco_core.CatalogCache.open>` -- a scan's or a removal's, on the
    worker -- hand back one mock cache.

    :param mocker: pytest-mock fixture.
    :returns: the mock, a context manager that hands back itself.
    """
    cache = mocker.MagicMock(spec=CatalogCache)
    cache.__enter__.return_value = cache
    cache.signatures.return_value = {}
    mocker.patch.object(CatalogCache, "open", return_value=cache)
    return cache


def mock_catalog(mocker: MockerFixture) -> Mock:
    """A mock :class:`~rehuco_core.Catalog`: no roots, no rows, nothing to verify, until a test says otherwise. Its
    session is real, so :attr:`~rehuco_core.Catalog.cache_path` follows ``attach`` and ``detach`` as the catalog's
    does.

    :param mocker: pytest-mock fixture.
    :returns: the mock.
    """
    catalog = mocker.Mock(spec=Catalog)
    catalog.cache_path = None
    catalog.prepare.side_effect = lambda cache_path, roots, _held_files=(): CatalogSession(
        cache_path, frozenset(root.root_id for root in roots)
    )
    catalog.attach.side_effect = lambda session: setattr(catalog, "cache_path", session.cache_path)
    catalog.detach.side_effect = lambda: setattr(catalog, "cache_path", None)
    catalog.roots.return_value = ()
    catalog.root_read_from.return_value = None
    catalog.query.return_value = []
    catalog.row.return_value = None
    catalog.count.return_value = 0
    catalog.follow.return_value = set()
    catalog.plan_verify.return_value = []
    catalog.apply_verify.return_value = (set(), set())
    catalog.record_paths.return_value = []
    catalog.records_beneath.return_value = []
    return catalog


@fixture(name="machine")
def fixture_machine(mocker: MockerFixture, tmp_path: Path) -> Path:
    """This machine as a test's locations spell it (#514): the root catalog finds a location's folder by taking the
    ``//test/`` off it, names a folder by putting that back, and reads its mappings from ``tmp_path`` and writes none --
    no mount table is read and the session's real mappings are never touched.

    :param mocker: pytest-mock fixture.
    :param tmp_path: pytest's temporary directory.
    :returns: the folder the mappings are kept in.
    """
    mocker.patch("rehuco_agent.rehuco.root_catalog.config_folder", return_value=tmp_path)
    mocker.patch("rehuco_agent.rehuco.known_roots.resolve_location", side_effect=resolve_test_location)
    mocker.patch("rehuco_core.root_candidates.location_of", side_effect=location_at)
    mocker.patch("rehuco_core.root_candidates.resolve_location", side_effect=resolve_test_location)
    mocker.patch("rehuco_core.root_mappings.atomic_write_text")
    return tmp_path


@fixture(name="catalog")
def fixture_catalog(mocker: MockerFixture, cache: MagicMock, cached_rows: list[CatalogRow], machine: Path) -> Mock:
    """The mock catalog the docks read through (:func:`mock_catalog`), it and the mock cache the jobs open holding
    ``cached_rows`` (:func:`hold`), over this machine as the tests spell it (:func:`fixture_machine`).

    :param mocker: pytest-mock fixture.
    :param cache: the mock cache the jobs open.
    :param cached_rows: the rows it holds.
    :param machine: the machine fixture.
    :returns: the mock catalog.
    """
    del machine
    catalog = mock_catalog(mocker)
    hold(catalog, cache, cached_rows)
    return catalog


def catalog_row(resource_id: int, root_index: int, record: CatalogRecord) -> CatalogRow:
    """A row as the catalog answers it, under one of :data:`HOME`'s roots.

    :param resource_id: its id.
    :param root_index: which root, in :data:`HOME`'s order.
    :param record: its record.
    :returns: the row.
    """
    root = HOME["roots"][root_index]
    return CatalogRow(resource_id, UUID(root["id"]), root["label"], record, 0.0)


@fixture(name="on_disk")
def fixture_on_disk() -> dict[Path, str]:
    """What the tests' writes of a ``.rehuco`` left behind (:func:`mock_rehuco_writes`), by path: what a later read of
    it answers with, so a file the catalog saved is found by its next save as it left it (#514).

    :returns: the written texts, empty at first.
    """
    return {}


def served_rehuco(document: dict[str, Any]) -> dict[str, Any]:
    """The ``.rehuco`` a served catalog reads as: each root a reference to ``<root id>.rehuroot`` beside it (#577).

    :param document: the served catalog, its roots inline.
    :returns: the file's content.
    """
    rest = {key: value for key, value in document.items() if key != "roots"}
    return {**rest, "roots": [{"file": f"{root['id']}.rehuroot"} for root in document.get("roots", [])]}


def served_rehuroot(root: dict[str, Any]) -> dict[str, Any]:
    """The ``.rehuroot`` a served root reads as.

    :param root: the root, as the served catalog holds it inline, its layouts too when a test gave it some.
    :returns: the file's content, in the layout a save writes.
    """
    return {"format_version": 1, **root, "layouts": root.get("layouts", {"*": "*"}), "fallbacks": {}}


def written_root_files(on_disk: dict[Path, str]) -> dict[str, dict[str, Any]]:
    """The root files saves wrote, by root id.

    :param on_disk: what saves left behind.
    :returns: each written ``.rehuroot``'s content.
    """
    written = (json.loads(text) for path, text in on_disk.items() if path.suffix == ".rehuroot")
    return {root["id"]: root for root in written}


@fixture(name="served")
def fixture_served(mocker: MockerFixture, on_disk: dict[Path, str]) -> dict[str, Any]:
    """Serve ``HOME`` as the content of every ``.rehuco`` read, and each of its roots as a ``.rehuroot`` named by its
    id (#577), unless a save wrote one since; the test may edit what is served, its roots inline. **Every other file
    is read for real** -- a record the catalog verifies on access (#487) must not read as the catalog.

    The text is in the layout a save writes, so a save that checks the file is as this machine last read it finds it
    so (#514).

    :param mocker: pytest-mock fixture.
    :param on_disk: what saves left behind.
    :returns: the served document, copied fresh for this test.
    """
    document = json.loads(json.dumps(HOME))

    def read_text(self: Path, *args: Any, **kwargs: Any) -> str:
        if self in on_disk:
            return on_disk[self]
        if self.suffix == ".rehuco":
            return json.dumps(served_rehuco(document), indent=2, ensure_ascii=False) + "\n"
        if self.suffix == ".rehuroot":
            root = next((root for root in document.get("roots", []) if root["id"] == self.stem), None)
            if root is None:
                raise FileNotFoundError(2, "No such file", str(self))
            return json.dumps(served_rehuroot(root), indent=2, ensure_ascii=False) + "\n"
        return REAL_READ_TEXT(self, *args, **kwargs)

    mocker.patch.object(Path, "read_text", read_text)
    return document


def mock_rehuco_writes(mocker: MockerFixture, on_disk: dict[Path, str]) -> MagicMock:
    """Capture every write of a ``.rehuco`` and of a ``.rehuroot``, taking no lock file: the files are ``/fake``, with
    no folder to take one in.

    :param mocker: pytest-mock fixture.
    :param on_disk: where each write is left, for the served file to answer with.
    :returns: the mock standing in for the ``.rehuco``'s ``atomic_write_text``.
    """
    mocker.patch("rehuco_core.rehuroot_file.RecordFileLock")
    mocker.patch("rehuco_core.rehuroot_file.atomic_write_text", side_effect=on_disk.__setitem__)
    mocker.patch("rehuco_core.rehuco_file.RecordFileLock")
    return mocker.patch("rehuco_core.rehuco_file.atomic_write_text", side_effect=on_disk.__setitem__)


@fixture(name="saves")
def fixture_saves(mocker: MockerFixture, on_disk: dict[Path, str]) -> MagicMock:
    """Capture every write of a ``.rehuco``.

    :param mocker: pytest-mock fixture.
    :param on_disk: where each write is left.
    :returns: the mock standing in for ``atomic_write_text``.
    """
    return mock_rehuco_writes(mocker, on_disk)


@fixture(name="queue")
def fixture_queue() -> Generator[TaskQueue]:
    """A real task queue, shut down when the test ends.

    :yields: the queue.
    """
    queue = TaskQueue()
    yield queue
    queue.shutdown()


class GateJob(TaskJobBase):
    """A job that holds the worker until told to finish, so what is enqueued behind it stays waiting."""

    def __init__(self) -> None:
        super().__init__()
        self.label = "gate"
        self.entered: Final = threading.Event()
        self.__proceed: Final = threading.Event()

    def run(self, control: JobControl) -> None:
        """Signal entry, then wait to be released."""
        del control
        self.entered.set()
        # far longer than any wait a test makes, so the gate never opens by itself under an assertion
        self.__proceed.wait(GATE_TIMEOUT)

    def let_finish(self) -> None:
        """Release the worker."""
        self.__proceed.set()


@fixture(name="held")
def fixture_held(queue: TaskQueue) -> Generator[GateJob]:
    """Hold the queue by occupying its worker, so what a test enqueues behind stays unfinished.

    :param queue: the queue to hold.
    :yields: the gate, already running and released at teardown.
    """
    gate = GateJob()
    queue.enqueue(gate)
    assert gate.entered.wait(WAIT_TIMEOUT_MS / 1000), "the gate job never reached the worker"
    yield gate
    gate.let_finish()


@dataclass(frozen=True)
class CatalogDocks:
    """One catalog and the two docks' contents over it, wired as the main window wires them (#461)."""

    catalog: RootCatalog
    """The open file and its cache."""

    roots: RootsPanel
    """The Root Catalog dock's content."""

    browsers: BrowsersDock
    """The Browsers dock's content."""

    def detach(self) -> None:
        """Detach the panel and the catalog, as the window does on close."""
        self.roots.detach()
        self.catalog.detach()


# pylint: disable-next=too-many-arguments
def build_docks(
    qtbot: QtBot,
    queue: TaskQueue,
    events: ResourceEvents | None = None,
    notifiers: RootNotifiers | None = None,
    *,
    catalog: Catalog,
    holds: RootHolds | None = None,
) -> CatalogDocks:
    """A catalog over ``queue`` and both docks' contents over it, the folder filter wired to the browsers.

    :param qtbot: pytest-qt fixture, which deletes the two widgets.
    :param queue: the queue its jobs run on.
    :param events: the file announcements to follow, if any.
    :param notifiers: the roots' file notifiers the catalog keeps in step with its roots, if any.
    :param catalog: what it reads the cache through -- a mock (:func:`mock_catalog`).
    :param holds: what keeps a root where it is, if any (#717).
    :returns: the three.
    """
    root_catalog = RootCatalog(queue, resource_events=events, notifiers=notifiers, catalog=catalog)
    roots = RootsPanel(root_catalog, queue, resource_events=events, holds=holds)
    # the window owns the catalog in the app; here the panel qtbot deletes does, so the collector never has to (#529)
    root_catalog.setParent(roots)
    browsers = BrowsersDock(root_catalog)
    roots.filter_requested.connect(browsers.set_filter_token)
    qtbot.addWidget(roots)
    qtbot.addWidget(browsers)
    return CatalogDocks(root_catalog, roots, browsers)


@fixture(name="dock")
def fixture_dock(qtbot: QtBot, queue: TaskQueue, catalog: Mock, mocker: MockerFixture) -> Generator[CatalogDocks]:
    """A catalog and its docks over the real queue and the mock catalog, detached when the test ends.

    Removing a root asks first, and that question is replaced per instance with a yes -- a test of the question
    itself replaces it again.

    :param qtbot: pytest-qt fixture.
    :param queue: the queue its jobs run on.
    :param catalog: the mock catalog.
    :param mocker: pytest-mock fixture.
    :yields: the docks, with nothing open.
    """
    dock = build_docks(qtbot, queue, catalog=catalog)
    mocker.patch.object(dock.roots, "confirm_remove_root", return_value=True)
    yield dock
    dock.detach()


@fixture(name="no_open_scan", autouse=True)
def fixture_no_open_scan(mocker: MockerFixture) -> None:
    """Make opening a catalog queue no scan of its never-scanned roots (#541), in every test here and in each module
    that imports this fixture: those test the catalog, not that scan, whose jobs would otherwise sit in every queue
    they read. ``test_catalog_open_scan.py``, which tests the scan, does not import it.

    :param mocker: pytest-mock fixture.
    """
    mocker.patch.object(RootCatalog, "scan_unscanned_roots")


def scan_finding(
    mocker: MockerFixture,
    records: dict[Path, tuple[CatalogRecord, ...]],
    outcome: RootScanOutcome = RootScanOutcome.SCANNED,
) -> MagicMock:
    """Make every root scan answer the records ``records`` names for its root, without touching a disk.

    :param mocker: pytest-mock fixture.
    :param records: what each root's scan finds.
    :param outcome: how each scan ends.
    :returns: the scan class's mock.
    """
    scan_class = mocker.patch("rehuco_core.rehudb_jobs.CatalogRootScan")

    def build(root: Path, **_kwargs: object) -> MagicMock:
        scan = MagicMock()
        scan.scan.return_value = RootScanResult(root, outcome, records.get(root, ()))
        return scan

    scan_class.side_effect = build
    return scan_class


def tutorial_record() -> CatalogRecord:
    """A readable ``.rehu`` record, as a scan of the tutorials root finds it."""
    return CatalogRecord(
        "python/info.rehu", RecordKind.REHU, title="Python", type="tutorial", current_size=1536, content_hash="0"
    )


def publish_changed(events: ResourceEvents, keys: tuple[ResourceKey, ...]) -> None:
    """Publish files as changed on the events' feed, as a root's file notifier does (#511).

    :param events: the events whose feed to publish on.
    :param keys: the files that changed.
    """
    events.changes.publish(Changed(keys))


def wait_for_jobs(qtbot: QtBot, queue: TaskQueue) -> None:
    """Wait until every job on the queue has ended."""
    qtbot.waitUntil(
        lambda: all(status.state in FINISHED_JOB_STATES for status in queue.jobs()), timeout=WAIT_TIMEOUT_MS
    )


def wait_for_rows(qtbot: QtBot, dock: CatalogDocks) -> None:
    """Wait until the browsers' rows are read and shown -- the loader reads them on the pool (#455)."""
    qtbot.waitUntil(lambda: not dock.browsers.loading, timeout=WAIT_TIMEOUT_MS)


def select_root(dock: CatalogDocks, row: int) -> None:
    """Make a root row the Roots view's current one.

    :param dock: the catalog's docks.
    :param row: the root's row.
    """
    dock.roots.roots_view.setCurrentIndex(dock.roots.roots_model.index(row, 0))


def folder_candidate(dock: CatalogDocks, folder: str | Path, name: str = "") -> RootCandidate:
    """The line the Add Roots dialog plans for a folder, made here without reading the disk -- the planning has tests
    of its own (``test_root_candidates``).

    :param dock: the catalog's docks, a file open.
    :param folder: the folder.
    :param name: its label as typed; empty takes the folder's name.
    :returns: the line, with the default preset's layouts.
    """
    file = dock.catalog.file
    assert file is not None
    path = Path(folder)
    label = name or RehucoFile.default_label(path)
    root_file = file.free_root_file(sanitize_name(label) or "root")
    return RootCandidate(
        RootPick(path, name or None), CandidateKind.FOLDER, label, location_at(path), root_file, path, {"*": ("*",)}
    )


def answer_add_root(mocker: MockerFixture, dock: CatalogDocks, folder: str | None, name: str = "") -> MagicMock:
    """Make the Add Roots question answer with one folder, instead of opening its dialog.

    :param mocker: pytest-mock fixture.
    :param dock: the catalog's docks.
    :param folder: the folder to answer with; ``None`` cancels.
    :param name: the name to answer with; empty takes the folder's.
    :returns: the mock standing in for the question.
    """
    return mocker.patch.object(
        dock.roots,
        "ask_roots_to_add",
        side_effect=lambda: None if folder is None else (folder_candidate(dock, folder, name),),
    )


def add_root(qtbot: QtBot, dock: CatalogDocks) -> None:
    """Trigger Add Roots, whose question was answered (:func:`answer_add_root`), and let what it set off settle.

    :param qtbot: pytest-qt fixture.
    :param dock: the catalog's docks.
    """
    dock.roots.add_roots_action.trigger()
    qtbot.wait(0)


def shown_labels(dock: CatalogDocks) -> list[str]:
    """The labels of the roots the dock lists, in row order."""
    model = dock.roots.roots_model
    return [model.index(row, 0).data() for row in range(model.rowCount())]


def written_root_contents(saves: MagicMock) -> list[dict[str, Any]]:
    """The roots of the last ``.rehuco`` written, each read from the root file its reference names (#577) --
    what a save wrote there, or what is served.

    :param saves: the mock standing in for the ``.rehuco``'s ``atomic_write_text``.
    :returns: each root file's content, in file order.
    """
    target, text = cast(tuple[Path, str], saves.call_args.args)
    references = json.loads(text)["roots"]
    return [json.loads((target.parent / entry["file"]).read_text(encoding="utf-8")) for entry in references]


def written_roots(saves: MagicMock) -> list[str]:
    """The root labels of the last ``.rehuco`` written."""
    return [root["label"] for root in written_root_contents(saves)]


# region Opening and creating


def test_opening_lists_the_roots_and_reconciles_the_cache(dock: CatalogDocks, catalog: Mock, served: Any) -> None:
    """The file's roots are shown and brought into its cache, so a scan has rows to replace.

    **Test steps:**

    * open a two-root catalog
    * verify the path, both root labels in order, and that the cache named by the file's id was prepared with both
      roots and attached
    """
    del served

    assert dock.catalog.open_rehuco(REHUCO_PATH)

    assert dock.catalog.rehuco_path == REHUCO_PATH
    assert shown_labels(dock) == ["tutorials", "packs"]
    cache_path, roots, held_files = catalog.prepare.call_args.args
    assert cache_path.name == f"{REHUCO_ID}.rehudb"
    assert [root.label for root in roots] == ["tutorials", "packs"]
    assert not held_files
    assert catalog.cache_path == cache_path


def test_opening_announces_the_new_path(qtbot: QtBot, dock: CatalogDocks, served: Any) -> None:
    """Whoever shows the open file's name is told when it changes.

    **Test steps:**

    * open a catalog while waiting on the path signal
    * verify it carried the path
    """
    del served

    with qtbot.waitSignal(dock.catalog.rehuco_path_changed) as opened:
        dock.catalog.open_rehuco(REHUCO_PATH)

    assert opened.args == [REHUCO_PATH]


def test_opening_another_file_replaces_the_open_one(dock: CatalogDocks, served: Any) -> None:
    """One ``.rehuco`` is open at a time.

    **Test steps:**

    * open one catalog, then another
    * verify the second is the open one
    """
    del served
    dock.catalog.open_rehuco(REHUCO_PATH)

    assert dock.catalog.open_rehuco(OTHER_PATH)

    assert dock.catalog.rehuco_path == OTHER_PATH


def test_a_missing_file_does_not_open_and_says_why(mocker: MockerFixture, dock: CatalogDocks, served: Any) -> None:
    """The error is kept for whoever asked, and the file that was open stays open.

    **Test steps:**

    * open a catalog, then make every read fail and open another
    * verify the open failed, the error names the file, and the first stays open
    """
    del served
    dock.catalog.open_rehuco(REHUCO_PATH)
    mocker.patch.object(Path, "read_text", side_effect=FileNotFoundError("gone"))

    assert not dock.catalog.open_rehuco(OTHER_PATH)

    assert str(OTHER_PATH) in dock.catalog.load_error
    assert dock.catalog.rehuco_path == REHUCO_PATH


def test_a_file_that_is_not_a_rehuco_does_not_open(mocker: MockerFixture, dock: CatalogDocks) -> None:
    """A parse failure is an error to report, not an exception for the window.

    **Test steps:**

    * serve a JSON list as the file
    * verify nothing opened and the error says why
    """
    mocker.patch.object(Path, "read_text", return_value="[1, 2]")

    assert not dock.catalog.open_rehuco(REHUCO_PATH)

    assert dock.catalog.rehuco_path is None
    assert "Not a JSON object" in dock.catalog.load_error


def test_a_new_rehuco_is_written_and_opened_empty(dock: CatalogDocks, saves: MagicMock) -> None:
    """Creating writes the file first, then opens what was written.

    **Test steps:**

    * create a catalog at a new path
    * verify it was written there, is open, lists no roots and can be scanned
    """
    assert dock.catalog.new_rehuco(OTHER_PATH)

    saves.assert_called_once()
    assert saves.call_args[0][0] == OTHER_PATH
    assert dock.catalog.rehuco_path == OTHER_PATH
    assert dock.roots.roots_model.rowCount() == 0
    assert dock.roots.scan_action.isEnabled()


def test_a_new_rehuco_that_cannot_be_written_is_not_opened(dock: CatalogDocks, saves: MagicMock) -> None:
    """A failed write leaves nothing open, and says why.

    **Test steps:**

    * make the write fail and create a catalog
    * verify nothing is open and the error names the cause
    """
    saves.side_effect = PermissionError("read-only folder")

    assert not dock.catalog.new_rehuco(OTHER_PATH)

    assert dock.catalog.rehuco_path is None
    assert "read-only folder" in dock.catalog.load_error


def test_a_new_rehuco_whose_cache_cannot_open_is_never_written(
    dock: CatalogDocks, catalog: Mock, saves: MagicMock
) -> None:
    """The cache is opened before the file is written, so a file reported as not created is not on disk either.

    **Test steps:**

    * make the cache refuse to open
    * create a catalog
    * verify it failed, nothing was written, and the reason names the cache
    """
    catalog.prepare.side_effect = CatalogUnreadable("Could not open the cache of x: locked")

    assert not dock.catalog.new_rehuco(OTHER_PATH)

    saves.assert_not_called()
    assert dock.catalog.rehuco_path is None
    assert "cache" in dock.catalog.load_error and "locked" in dock.catalog.load_error


def test_closing_empties_the_dock(qtbot: QtBot, dock: CatalogDocks, served: Any) -> None:
    """Nothing of the closed file stays on screen, and the path change is announced as none.

    **Test steps:**

    * open a catalog and close it while waiting on the path signal
    * verify the signal carried ``None``, nothing is open, the roots are empty, no browser is left and Scan is off
    """
    del served
    dock.catalog.open_rehuco(REHUCO_PATH)

    with qtbot.waitSignal(dock.catalog.rehuco_path_changed) as closed:
        dock.catalog.close_rehuco()

    assert closed.args == [None]
    assert dock.catalog.rehuco_path is None
    assert dock.roots.roots_model.rowCount() == 0
    assert not dock.browsers.browsers
    assert not dock.roots.scan_action.isEnabled()


def test_closing_with_nothing_open_is_a_no_op(qtbot: QtBot, dock: CatalogDocks) -> None:
    """No signal fires for a close that closed nothing.

    **Test steps:**

    * close with nothing open
    * verify no path signal fired
    """
    with qtbot.assertNotEmitted(dock.catalog.rehuco_path_changed):
        dock.catalog.close_rehuco()


# endregion

# region Scanning and listing


def test_a_scan_enqueues_one_job_per_root(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, queue: TaskQueue, served: Any
) -> None:
    """Each root is one job, over the root's folder, so each is online or offline on its own.

    **Test steps:**

    * open a two-root catalog and scan
    * verify one job per root, in root order
    """
    del served
    scan_finding(mocker, {})
    dock.catalog.open_rehuco(REHUCO_PATH)

    dock.roots.scan_action.trigger()

    assert [status.source for status in queue.jobs()] == [TUTORIALS, PACKS]
    wait_for_jobs(qtbot, queue)


def test_scan_root_enqueues_one_job_for_the_selected_root_alone(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, queue: TaskQueue, served: Any
) -> None:
    """**Scan root** scans the root of the row it is asked on, and no other (#644).

    **Test steps:**

    * open a two-root catalog, select the second root and trigger Scan root
    * verify one job, over the second root's folder
    """
    del served
    scan_finding(mocker, {})
    dock.catalog.open_rehuco(REHUCO_PATH)
    select_root(dock, 1)
    assert dock.roots.scan_root_action.isEnabled()

    dock.roots.scan_root_action.trigger()

    assert [status.source for status in queue.jobs()] == [PACKS]
    wait_for_jobs(qtbot, queue)


@mark.usefixtures("served")
def test_a_scan_that_is_already_queued_is_not_queued_again(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, queue: TaskQueue, held: GateJob
) -> None:
    """Scanning twice while the first scans still wait leaves the queue as it was.

    **Test steps:**

    * hold the queue, open a catalog and scan twice
    * verify one job per root, not two
    """
    scan_finding(mocker, {})
    dock.catalog.open_rehuco(REHUCO_PATH)

    dock.roots.scan_action.trigger()
    dock.roots.scan_action.trigger()

    assert [status.source for status in queue.jobs()[1:]] == [TUTORIALS, PACKS]
    held.let_finish()
    wait_for_jobs(qtbot, queue)


@mark.usefixtures("served", "cache", "machine")
def test_a_second_catalog_over_the_same_cache_queues_no_second_scan(
    mocker: MockerFixture, qtbot: QtBot, queue: TaskQueue, held: GateJob
) -> None:
    """A root has one unfinished scan whoever asks: two requests naming the same cache, root and folder are one, a
    catalog closed and opened again among them (#766).

    **Test steps:**

    * hold the queue; scan from one dock, then from a second dock over the same file
    * verify one scan per root is queued
    """
    scan_finding(mocker, {})
    first = build_docks(qtbot, queue, catalog=mock_catalog(mocker))
    first.catalog.open_rehuco(REHUCO_PATH)
    first.roots.scan_action.trigger()
    second = build_docks(qtbot, queue, catalog=mock_catalog(mocker))
    second.catalog.open_rehuco(REHUCO_PATH)

    second.roots.scan_action.trigger()

    assert [status.source for status in queue.jobs()[1:]] == [TUTORIALS, PACKS]
    held.let_finish()
    wait_for_jobs(qtbot, queue)
    first.detach()
    second.detach()


@mark.usefixtures("cache", "machine")
def test_another_catalogs_waiting_scan_does_not_refuse_this_ones(
    mocker: MockerFixture, qtbot: QtBot, queue: TaskQueue, held: GateJob, served: dict[str, Any]
) -> None:
    """Two catalogs whose roots share a label and folder, each with a cache of its own, each get their own scan.

    **Test steps:**

    * hold the queue; scan from one dock, then from a second dock over a catalog with another id
    * verify both scans of each root are queued
    """
    scan_finding(mocker, {})
    first = build_docks(qtbot, queue, catalog=mock_catalog(mocker))
    first.catalog.open_rehuco(REHUCO_PATH)
    first.roots.scan_action.trigger()
    served["id"] = str(uuid4())
    second = build_docks(qtbot, queue, catalog=mock_catalog(mocker))
    second.catalog.open_rehuco(OTHER_PATH)

    second.roots.scan_action.trigger()

    assert [status.source for status in queue.jobs()[1:]] == [TUTORIALS, PACKS, TUTORIALS, PACKS]
    held.let_finish()
    wait_for_jobs(qtbot, queue)
    first.detach()
    second.detach()


@mark.usefixtures("served")
def test_pressing_scan_brings_the_apps_waiting_scan_to_the_default_priority(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, queue: TaskQueue, held: GateJob
) -> None:
    """A scan the app queued by itself runs after everything else; the user asking for it does not add a row, and
    brings the one there up (#766).

    **Test steps:**

    * hold the queue, open a catalog and scan one root as the app does
    * verify its number, then press Scan
    * verify it took the default number, no row added for it
    """
    scan_finding(mocker, {})
    dock.catalog.open_rehuco(REHUCO_PATH)
    dock.catalog.scan_root(UUID(ROOT_IDS[0]))
    assert [status.priority for status in queue.jobs()[1:]] == [PRIORITY_BACKGROUND]

    dock.roots.scan_action.trigger()

    assert [(status.source, status.priority) for status in queue.jobs()[1:]] == [
        (TUTORIALS, PRIORITY_DEFAULT),
        (PACKS, PRIORITY_DEFAULT),
    ]
    held.let_finish()
    wait_for_jobs(qtbot, queue)


@mark.usefixtures("served", "saves")
def test_removing_a_re_added_root_is_queued_again(
    qtbot: QtBot, dock: CatalogDocks, queue: TaskQueue, held: GateJob, mocker: MockerFixture
) -> None:
    """A second removal of a root with the same label is its own job: a removal names no folder, so matching
    on label alone would have refused it.

    **Test steps:**

    * hold the queue; remove a root, add the same folder back, remove it again
    * verify two removal jobs wait
    """
    shared_root_catalog_settings().scan_after_adding = False  # a scan of the re-added root would queue too
    answer_add_root(mocker, dock, str(TUTORIALS))
    dock.catalog.open_rehuco(REHUCO_PATH)
    select_root(dock, 0)
    dock.roots.remove_root_action.trigger()
    add_root(qtbot, dock)
    select_root(dock, 1)

    dock.roots.remove_root_action.trigger()

    assert [status.label for status in queue.jobs()[1:]] == ["Remove root - tutorials", "Remove root - tutorials"]
    held.let_finish()
    wait_for_jobs(qtbot, queue)


@mark.usefixtures("served")
def test_a_scans_end_patches_the_rows_it_touched_in_place(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, queue: TaskQueue
) -> None:
    """Two roots, two jobs: each end says which rows it touched, and the browsers patch just those in -- no reset, no
    read of every row; a scan that touched nothing says nothing (#511).

    **Test steps:**

    * open a two-root catalog and wait for its rows, then spy on ``set_rows``, the touched rows and the resets, and
      scan, only the first root finding a record
    * wait for both jobs to end
    * verify the record's row was patched in, once, with no read of every row and no reset
    """
    scan_finding(mocker, {TUTORIALS: (tutorial_record(),)})
    dock.catalog.open_rehuco(REHUCO_PATH)
    wait_for_rows(qtbot, dock)
    set_rows = mocker.spy(TableBrowser, "set_rows")
    touched = MagicMock()
    dock.catalog.rows_changed.connect(touched)
    model = first_browser(dock).model

    with qtbot.assertNotEmitted(model.modelReset):
        dock.roots.scan_action.trigger()
        qtbot.waitUntil(lambda: model.rowCount() == 1, timeout=WAIT_TIMEOUT_MS)
        wait_for_jobs(qtbot, queue)
        qtbot.wait(50)
        wait_for_rows(qtbot, dock)

    assert set_rows.call_count == 0
    touched.assert_called_once()
    assert len(touched.call_args.args[0]) == 1


@mark.usefixtures("served")
def test_a_scans_end_is_said_after_its_rows_and_with_none_touched(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, queue: TaskQueue
) -> None:
    """The bookmarks take their paths from the cache at a scan's end, whatever the scan itself changed (#787).

    **Test steps:**

    * open a two-root catalog, and scan a root in which a record is found, then the other, in which none is
    * verify the first says its rows and then its end, and the second its end alone
    * have a clear end with no scan beside it, and verify it is no scan's end
    """
    scan_finding(mocker, {TUTORIALS: (tutorial_record(),)})
    dock.catalog.open_rehuco(REHUCO_PATH)
    wait_for_rows(qtbot, dock)
    said: list[str] = []
    dock.catalog.rows_changed.connect(lambda _ids: said.append("rows"))
    dock.catalog.scanned.connect(lambda: said.append("scanned"))
    first, other = dock.catalog.mapped_roots()

    with qtbot.waitSignal(dock.catalog.scanned, timeout=WAIT_TIMEOUT_MS):
        dock.catalog.scan_root(first.root_id)
    assert said == ["rows", "scanned"]

    with qtbot.waitSignal(dock.catalog.scanned, timeout=WAIT_TIMEOUT_MS):
        dock.catalog.scan_root(other.root_id)
    assert said == ["rows", "scanned", "scanned"]
    wait_for_jobs(qtbot, queue)

    jobs = dock.catalog.findChild(CatalogJobs)
    assert jobs is not None
    jobs.ended.emit([ClearCatalogRootJob(Path("cache.rehudb"), other.root_id, root_label="other")])
    assert said == ["rows", "scanned", "scanned"]


@mark.usefixtures("served")
def test_reopening_the_open_catalog_keeps_its_running_scans_tracked(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, queue: TaskQueue, held: GateJob
) -> None:
    """Picking the open file from the recents while its scan waits still refreshes the table when the scan
    ends -- the same cache is shown, so the jobs are still this dock's.

    **Test steps:**

    * hold the queue, open and scan, then open the same file again
    * release the queue
    * verify the scanned rows appear
    """
    scan_finding(mocker, {TUTORIALS: (tutorial_record(),)})
    dock.catalog.open_rehuco(REHUCO_PATH)
    dock.roots.scan_action.trigger()

    assert dock.catalog.open_rehuco(REHUCO_PATH)
    held.let_finish()

    qtbot.waitUntil(lambda: first_browser(dock).model.rowCount() == 1, timeout=WAIT_TIMEOUT_MS)
    wait_for_jobs(qtbot, queue)


# pylint: disable-next=too-many-arguments,too-many-positional-arguments
def test_opening_another_catalog_forgets_the_old_ones_scans(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, queue: TaskQueue, held: GateJob, served: dict[str, Any]
) -> None:
    """A scan of the previous catalog ends in a cache no longer shown, so it reads nothing back.

    **Test steps:**

    * hold the queue, open and scan, then open a file with another rehuco id and wait for its rows
    * release the queue and let the scan end
    * verify the table was filled once, for the second file, and stays empty
    """
    scan_finding(mocker, {TUTORIALS: (tutorial_record(),)})
    dock.catalog.open_rehuco(REHUCO_PATH)
    dock.roots.scan_action.trigger()
    wait_for_rows(qtbot, dock)
    set_rows = mocker.spy(TableBrowser, "set_rows")
    served["id"] = str(uuid4())
    assert dock.catalog.open_rehuco(OTHER_PATH)
    wait_for_rows(qtbot, dock)
    assert set_rows.call_count == 1

    held.let_finish()
    wait_for_jobs(qtbot, queue)

    qtbot.wait(50)
    wait_for_rows(qtbot, dock)
    assert set_rows.call_count == 1
    assert first_browser(dock).model.rowCount() == 0


def test_what_a_scan_finds_is_listed_once_it_ends(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, queue: TaskQueue, served: Any
) -> None:
    """The table is read again when a scan job ends, with authors, title, type and a root-qualified path.

    **Test steps:**

    * open a catalog over a scan that finds one record, and scan
    * wait for the row, then verify its four cells
    """
    del served
    scan_finding(mocker, {TUTORIALS: (tutorial_record(),)})
    dock.catalog.open_rehuco(REHUCO_PATH)
    assert first_browser(dock).model.rowCount() == 0

    dock.roots.scan_action.trigger()

    qtbot.waitUntil(lambda: first_browser(dock).model.rowCount() == 1, timeout=WAIT_TIMEOUT_MS)
    wait_for_jobs(qtbot, queue)
    model = first_browser(dock).model
    assert [model.index(0, column).data() for column in range(4)] == [
        None,
        "Python",
        "tutorial",
        "tutorials/python/info.rehu",
    ]


def test_a_double_click_opens_the_resource_by_its_key(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, queue: TaskQueue, served: Any
) -> None:
    """The row's key resolves, through the catalog, to what its record is reached by, which is what the window's
    ordinary open route takes (#414).

    **Test steps:**

    * scan one record in, then double-click its row
    * verify the open request carried the key of the root's folder joined to the record's path
    """
    del served
    scan_finding(mocker, {TUTORIALS: (tutorial_record(),)})
    dock.catalog.open_rehuco(REHUCO_PATH)
    dock.roots.scan_action.trigger()
    qtbot.waitUntil(lambda: first_browser(dock).model.rowCount() == 1, timeout=WAIT_TIMEOUT_MS)
    wait_for_jobs(qtbot, queue)

    with qtbot.waitSignal(dock.browsers.open_requested) as requested:
        first_browser(dock).view.doubleClicked.emit(first_browser(dock).model.index(0, 0))

    assert requested.args == [ResourceKey(TUTORIALS / "python/info.rehu")]


def test_a_double_click_on_a_row_whose_root_is_gone_opens_nothing(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, queue: TaskQueue, served: Any
) -> None:
    """A row the catalog no longer resolves -- its root gone from the file -- asks for nothing to be opened (#414).

    **Test steps:**

    * scan one record in, then have the catalog list no root
    * double-click the row
    * verify no open was requested
    """
    del served
    scan_finding(mocker, {TUTORIALS: (tutorial_record(),)})
    dock.catalog.open_rehuco(REHUCO_PATH)
    dock.roots.scan_action.trigger()
    qtbot.waitUntil(lambda: first_browser(dock).model.rowCount() == 1, timeout=WAIT_TIMEOUT_MS)
    wait_for_jobs(qtbot, queue)
    mocker.patch.object(dock.catalog, "root_paths", return_value={})

    with qtbot.assertNotEmitted(dock.browsers.open_requested):
        first_browser(dock).view.doubleClicked.emit(first_browser(dock).model.index(0, 0))


# endregion

# region The browser's status bar


@mark.usefixtures("served")
def test_the_status_bar_counts_the_rows_the_table_shows(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, queue: TaskQueue
) -> None:
    """The count follows the rows a scan lands and the rows a close clears, with the singular spelled right.

    **Test steps:**

    * open a catalog and scan one 1.5 KiB record in; verify ``1 resource / 1.5K``
    * scan again, now finding a second 2 KiB record; verify ``2 resources / 3.5K``
    """
    scan_finding(mocker, {TUTORIALS: (tutorial_record(),)})
    dock.catalog.open_rehuco(REHUCO_PATH)
    dock.roots.scan_action.trigger()
    qtbot.waitUntil(lambda: first_browser(dock).model.rowCount() == 1, timeout=WAIT_TIMEOUT_MS)
    wait_for_jobs(qtbot, queue)
    assert first_browser(dock).status_line.full_text == "1 resource / 1.5K"

    second = CatalogRecord(
        "go/info.rehu", RecordKind.REHU, title="Go", type="tutorial", current_size=2048, content_hash="1"
    )
    scan_finding(mocker, {TUTORIALS: (tutorial_record(), second)})
    dock.roots.scan_action.trigger()
    qtbot.waitUntil(lambda: first_browser(dock).model.rowCount() == 2, timeout=WAIT_TIMEOUT_MS)
    wait_for_jobs(qtbot, queue)
    assert first_browser(dock).status_line.full_text == "2 resources / 3.5K"


# endregion

# region Editing the roots


@mark.usefixtures("served")
def test_adding_a_root_saves_the_file_and_the_cache_follows(
    qtbot: QtBot, mocker: MockerFixture, dock: CatalogDocks, catalog: Mock, saves: MagicMock
) -> None:
    """The edit is on disk before the dock says it happened, and the cache is reconciled to it.

    **Test steps:**

    * mock the folder picker and add a root
    * verify the file was written with three roots, the list shows three, and the cache was reconciled to the three
    """
    answer_add_root(mocker, dock, "/fake/refs")
    dock.catalog.open_rehuco(REHUCO_PATH)

    add_root(qtbot, dock)

    assert written_roots(saves) == ["tutorials", "packs", "refs"]
    assert dock.roots.roots_model.rowCount() == 3
    assert [root.label for root in catalog.reconcile.call_args.args[0]] == ["tutorials", "packs", "refs"]


def test_canceling_the_folder_picker_adds_nothing(
    mocker: MockerFixture, dock: CatalogDocks, served: Any, saves: MagicMock
) -> None:
    """No folder chosen, no edit and no write.

    **Test steps:**

    * cancel the folder picker
    * verify nothing was written and the list is unchanged
    """
    del served
    answer_add_root(mocker, dock, None)
    dock.catalog.open_rehuco(REHUCO_PATH)

    dock.roots.add_roots_action.trigger()

    saves.assert_not_called()
    assert dock.roots.roots_model.rowCount() == 2


def test_adding_a_folder_that_is_already_a_root_warns_and_changes_nothing(
    qtbot: QtBot, mocker: MockerFixture, dock: CatalogDocks, served: Any, saves: MagicMock
) -> None:
    """The file's own refusal reaches the person, and nothing is written.

    **Test steps:**

    * pick a folder that is already a root
    * verify a warning was shown, nothing was written and the list is unchanged
    """
    del served
    answer_add_root(mocker, dock, str(PACKS))
    warning = mocker.patch("rehuco_agent.rehuco.roots_panel.QMessageBox.warning")
    dock.catalog.open_rehuco(REHUCO_PATH)

    add_root(qtbot, dock)

    warning.assert_called_once()
    saves.assert_not_called()
    assert dock.roots.roots_model.rowCount() == 2


def test_a_failed_save_drops_the_edit_from_the_screen_too(
    qtbot: QtBot, mocker: MockerFixture, dock: CatalogDocks, served: Any, saves: MagicMock
) -> None:
    """The file is read back, so what is shown is what is on disk.

    **Test steps:**

    * add a root while the write fails
    * verify a warning was shown and the list is back to two roots
    """
    del served
    answer_add_root(mocker, dock, "/fake/refs")
    warning = mocker.patch("rehuco_agent.rehuco.roots_panel.QMessageBox.warning")
    saves.side_effect = PermissionError("read-only folder")
    dock.catalog.open_rehuco(REHUCO_PATH)

    add_root(qtbot, dock)

    warning.assert_called_once()
    assert dock.roots.roots_model.rowCount() == 2


@mark.usefixtures("served")
def test_a_failed_save_scans_nothing(qtbot: QtBot, mocker: MockerFixture, dock: CatalogDocks, saves: MagicMock) -> None:
    """The file read back after a failed save has no new root, so *Scan after adding* has nothing to scan (#542).

    **Test steps:**

    * add a root with *Scan after adding* on while the write fails
    * verify no scan job was built
    """
    answer_add_root(mocker, dock, "/fake/refs")
    mocker.patch("rehuco_agent.rehuco.roots_panel.QMessageBox.warning")
    scan_job = mocker.patch("rehuco_agent.rehuco.root_catalog.ScanCatalogRootJob")
    saves.side_effect = PermissionError("read-only folder")
    dock.catalog.open_rehuco(REHUCO_PATH)
    scan_job.reset_mock()

    add_root(qtbot, dock)

    scan_job.assert_not_called()


def test_a_failed_save_that_cannot_be_read_back_closes_the_file(
    qtbot: QtBot, mocker: MockerFixture, dock: CatalogDocks, served: Any, saves: MagicMock
) -> None:
    """With neither the edit nor the disk to trust, nothing stays open.

    **Test steps:**

    * add a root while the write fails and the file can no longer be read
    * verify nothing is open
    """
    del served
    answer_add_root(mocker, dock, "/fake/refs")
    mocker.patch("rehuco_agent.rehuco.roots_panel.QMessageBox.warning")
    saves.side_effect = PermissionError("read-only folder")
    dock.catalog.open_rehuco(REHUCO_PATH)
    mocker.patch.object(Path, "read_text", side_effect=FileNotFoundError("gone"))

    add_root(qtbot, dock)

    assert dock.catalog.rehuco_path is None


@mark.usefixtures("served")
def test_removing_a_root_saves_the_file_and_queues_the_removal(
    qtbot: QtBot, dock: CatalogDocks, queue: TaskQueue, cache: MagicMock, saves: MagicMock
) -> None:
    """The file loses the root at once; its rows leave the cache on the worker.

    **Test steps:**

    * select the first root and remove it
    * verify the file was written without it, the list shrank, and a removal job ran, removing the root from the cache
    """
    dock.catalog.open_rehuco(REHUCO_PATH)
    assert not dock.roots.remove_root_action.isEnabled()
    select_root(dock, 0)
    assert dock.roots.remove_root_action.isEnabled()

    dock.roots.remove_root_action.trigger()

    assert written_roots(saves) == ["packs"]
    assert dock.roots.roots_model.rowCount() == 1
    assert [status.label for status in queue.jobs()] == ["Remove root - tutorials"]
    wait_for_jobs(qtbot, queue)
    cache.remove_root.assert_called_once_with(UUID(ROOT_IDS[0]))


@mark.usefixtures("served", "saves")
# pylint: disable-next=too-many-arguments,too-many-positional-arguments
def test_a_removed_roots_rows_leave_the_table_before_its_removal_runs(
    qtbot: QtBot, dock: CatalogDocks, queue: TaskQueue, catalog: Mock, cache: MagicMock, cached_rows: list[CatalogRow]
) -> None:
    """A removed root is hidden from the catalog at once and the browsers read again, while its rows leave the cache
    only when the removal job runs.

    **Test steps:**

    * open a catalog whose one row is under the first root, hold the queue, then remove that root
    * verify the root was hidden and the table emptied before the cache was asked to remove anything
    * release the queue and verify the removal reached the cache
    """
    cached_rows.append(catalog_row(1, 0, tutorial_record()))
    dock.catalog.open_rehuco(REHUCO_PATH)
    qtbot.waitUntil(lambda: first_browser(dock).model.rowCount() == 1, timeout=WAIT_TIMEOUT_MS)
    catalog.hide.side_effect = lambda _root_id: cached_rows.clear()
    gate = GateJob()
    queue.enqueue(gate)
    assert gate.entered.wait(WAIT_TIMEOUT_MS / 1000), "the gate job never reached the worker"
    select_root(dock, 0)

    dock.roots.remove_root_action.trigger()

    qtbot.waitUntil(lambda: first_browser(dock).model.rowCount() == 0, timeout=WAIT_TIMEOUT_MS)
    catalog.hide.assert_called_once_with(UUID(ROOT_IDS[0]))
    cache.remove_root.assert_not_called()
    gate.let_finish()
    wait_for_jobs(qtbot, queue)
    cache.remove_root.assert_called_once_with(UUID(ROOT_IDS[0]))


# endregion

# region A file newer than this build


def test_a_newer_file_opens_read_only_with_a_banner(dock: CatalogDocks, served: Any) -> None:
    """Every edit of the roots is off and the reason is shown; scanning writes only the cache, so stays on.

    **Test steps:**

    * serve a file stamped with a newer format version
    * verify it opened, the banner shows, Add and Remove are off, and Scan is on
    """
    served["format_version"] = 99

    assert dock.catalog.open_rehuco(REHUCO_PATH)

    banner = dock.roots.findChild(MessageBanner)
    assert banner is not None
    assert not banner.isHidden()
    assert not dock.roots.add_roots_action.isEnabled()
    select_root(dock, 0)
    assert not dock.roots.remove_root_action.isEnabled()
    assert dock.roots.scan_action.isEnabled()


def test_an_editable_file_shows_no_banner(dock: CatalogDocks, served: Any) -> None:
    """Nothing is said about a file nothing is wrong with.

    **Test steps:**

    * open an ordinary file
    * verify the banner is hidden
    """
    del served

    dock.catalog.open_rehuco(REHUCO_PATH)

    banner = dock.roots.findChild(MessageBanner)
    assert banner is not None
    assert banner.isHidden()


# endregion

# region Layout


def first_browser(dock: CatalogDocks) -> TableBrowser:
    """The first browser, taken through a local: ``pylint_qt`` reads ``dock.browsers.browsers[0]`` as a
    subscripted signal.

    :param dock: the catalog's docks, with a catalog open.
    :returns: its first browser.
    """
    browsers = dock.browsers.browsers
    return browsers[0]


def sub_docks(dock: CatalogDocks) -> dict[str, QtAds.CDockWidget]:
    """Every sub-dock the shell holds, by object name: ``roots`` and each browser's id.

    :param dock: the catalog's docks.
    :returns: the sub-docks.
    """
    return {widget.objectName(): widget for widget in dock.browsers.findChildren(QtAds.CDockWidget)}


def make_current(qtbot: QtBot, widget: QtAds.CDockWidget) -> None:
    """Make ``widget`` the focus tracker's current sub-dock the way a user does, by clicking its tab title.

    :param qtbot: the Qt test driver.
    :param widget: the sub-dock to make current.
    """
    qtbot.mouseClick(tab_label(widget), Qt.MouseButton.LeftButton)


@mark.usefixtures("served")
def test_the_sub_dock_tabs_keep_their_buttons_small_before_the_dock_is_ever_shown(
    qtbot: QtBot, dock: CatalogDocks
) -> None:
    """Built inside a closed outer dock, the sub-docks' tabs have never been laid out, and their buttons used to be
    fixed at the tab's 480 px default -- each tab a 600 px box, the tab strip half the window (#377).

    **Test steps:**

    * open a catalog without showing the dock
    * wait for the browser sub-dock's maximize button to appear
    * verify neither it nor the close button is taller than a couple of text lines
    """
    dock.catalog.open_rehuco(REHUCO_PATH)
    sub_dock = dock.browsers.browser_dock(first_browser(dock))
    qtbot.waitUntil(lambda: tab_maximize_button(sub_dock) is not None, timeout=WAIT_TIMEOUT_MS)
    maximize = tab_maximize_button(sub_dock)
    close = tab_close_button(sub_dock)
    assert maximize is not None
    assert close is not None
    limit = 2 * maximize.fontMetrics().height()
    qtbot.waitUntil(lambda: close.minimumHeight() == close.maximumHeight(), timeout=WAIT_TIMEOUT_MS)
    assert maximize.height() <= limit
    assert close.height() <= limit


@mark.usefixtures("served")
def test_the_browser_paints_bands_and_the_roots_columns_their_own_rows(dock: CatalogDocks) -> None:
    """The browser looks like every other table in the app: one band per selected row, no grid. Each Roots column is
    drawn by the delegate that adds the glyph and the arrow -- the column view's own delegate would draw neither
    the glyph nor a grayed row.

    **Test steps:**

    * open a catalog and read the browser's delegate, grid and word wrap
    * verify the row band delegate, no grid, no wrapping
    * verify every column the Roots view made uses the roots delegate
    """
    dock.catalog.open_rehuco(REHUCO_PATH)

    view = first_browser(dock).view
    assert isinstance(view.itemDelegate(), RowBandDelegate)
    assert not view.showGrid()
    assert not view.wordWrap()
    columns = dock.roots.roots_view.findChildren(QListView)
    assert columns
    assert all(isinstance(column.itemDelegate(), RootsItemDelegate) for column in columns)


@mark.usefixtures("served")
def test_a_browser_starts_unsorted_but_sortable(dock: CatalogDocks) -> None:
    """No arrow on a column until one is clicked, because the rows start in the cache's order.

    **Test steps:**

    * open a catalog and read the browser's sorting switch and sort indicator
    * verify sorting is on and no column is marked
    """
    dock.catalog.open_rehuco(REHUCO_PATH)

    assert first_browser(dock).view.isSortingEnabled()
    assert first_browser(dock).view.horizontalHeader().sortIndicatorSection() == -1


@mark.usefixtures("served")
def test_column_widths_and_the_sort_survive_closing_and_reopening(dock: CatalogDocks) -> None:
    """What a reader set on the browser comes back the next time the catalog is opened: its column width and
    sort.

    **Test steps:**

    * widen a column of the browser, sort it by title descending, then close the catalog
    * open it again
    * verify the width and the sort indicator
    """
    dock.catalog.open_rehuco(REHUCO_PATH)
    first_browser(dock).view.horizontalHeader().resizeSection(0, 233)
    first_browser(dock).view.sortByColumn(CatalogColumn.TITLE, Qt.SortOrder.DescendingOrder)
    dock.catalog.close_rehuco()

    dock.catalog.open_rehuco(REHUCO_PATH)

    header = first_browser(dock).view.horizontalHeader()
    assert header.sectionSize(0) == 233
    assert (header.sortIndicatorSection(), header.sortIndicatorOrder()) == (
        CatalogColumn.TITLE,
        Qt.SortOrder.DescendingOrder,
    )


@mark.usefixtures("served")
def test_the_layout_comes_back_with_the_catalog(dock: CatalogDocks) -> None:
    """Where the browsers' sub-docks sit is remembered per catalog: two browsers side by side stay side by side.

    **Test steps:**

    * open a catalog, add a second browser and move it beside the first
    * close the catalog and open it again
    * verify both browsers are shown, each in an area of its own
    """
    dock.catalog.open_rehuco(REHUCO_PATH)
    dock.browsers.new_browser_action.trigger()
    manager = dock.browsers.findChild(QtAds.CDockManager)
    assert manager is not None
    _, second_browser = dock.browsers.browsers
    manager.addDockWidget(QtAds.RightDockWidgetArea, dock.browsers.browser_dock(second_browser))
    dock.catalog.close_rehuco()

    dock.catalog.open_rehuco(REHUCO_PATH)

    first, second = (dock.browsers.browser_dock(browser) for browser in dock.browsers.browsers)
    assert not first.isClosed()
    assert not second.isClosed()
    assert first.dockAreaWidget() is not second.dockAreaWidget()


def browser_entry(state: BrowserState, *, name: str | None = None, data: bytes | None = None) -> dict[str, Any]:
    """A browser's sub-dock entry, as the layout stores it.

    :param state: the browser the entry carries.
    :param name: the sub-dock name, if not the browser's id.
    :param data: the entry's state bytes, if not ``state``'s own.
    :returns: the entry.
    """
    raw = state.to_bytes() if data is None else data
    return {
        "name": str(state.browser_id) if name is None else name,
        "closed": False,
        "state": base64.b64encode(raw).decode("ascii"),
    }


def remember(catalog_store: MemoryCatalogStateStore, main: dict[str, Any]) -> None:
    """Remember a layout whose main container is ``main`` for the served catalog.

    :param catalog_store: the in-memory store.
    :param main: the main container's node.
    """
    states = catalog_store.states
    states[UUID(REHUCO_ID)] = CatalogState({"format": 1, "main": main})


def remembered_browsers(catalog_store: MemoryCatalogStateStore) -> list[BrowserState]:
    """The browsers the served catalog's remembered layout carries, in tree order.

    :param catalog_store: the in-memory store.
    :returns: every entry's browser.
    """
    states = catalog_store.states
    layout = states[UUID(REHUCO_ID)].layout
    assert layout is not None
    browsers: list[BrowserState] = []
    nodes: list[Any] = [layout["main"]]
    while nodes:
        node = nodes.pop(0)
        if "area" in node:
            for entry in node["area"]:
                browser = BrowserState.from_bytes(base64.b64decode(entry["state"]))
                assert browser is not None
                browsers.append(browser)
        else:
            nodes[:0] = node["children"]
    return browsers


TUTORIALS_BROWSER: Final = BrowserState(uuid4(), TABLE_BROWSER_KIND, "Tutorials", "type:tutorial")
PACKS_BROWSER: Final = BrowserState(uuid4(), TABLE_BROWSER_KIND, "Packs")
SPLIT_BROWSERS: Final = {
    "split": "h",
    "sizes": [],
    "children": [{"area": [browser_entry(TUTORIALS_BROWSER)]}, {"area": [browser_entry(PACKS_BROWSER)]}],
}
"""A main container splitting the two browsers side by side."""


@mark.usefixtures("served")
def test_a_remembered_layout_builds_its_browsers_tabbed_together(
    dock: CatalogDocks, catalog_store: MemoryCatalogStateStore
) -> None:
    """The layout is the browser set (#102): each entry builds its browser, with its name and filter, where the
    layout put it -- here two tabs of one area, the second current.

    **Test steps:**

    * remember a layout with one area holding two browser entries, the second current
    * open the catalog
    * verify both browsers by id, name and filter, both shown, sharing one area, the second its current tab
    """
    remember(
        catalog_store,
        {
            "area": [browser_entry(TUTORIALS_BROWSER), browser_entry(PACKS_BROWSER)],
            "current": str(PACKS_BROWSER.browser_id),
        },
    )

    dock.catalog.open_rehuco(REHUCO_PATH)

    tutorials, packs = dock.browsers.browsers
    assert (tutorials.browser_id, packs.browser_id) == (TUTORIALS_BROWSER.browser_id, PACKS_BROWSER.browser_id)
    assert (tutorials.name, packs.name) == ("Tutorials", "Packs")
    assert tutorials.filter_text == "type:tutorial"
    assert is_on_screen(dock, tutorials)
    assert is_on_screen(dock, packs)
    area = dock.browsers.browser_dock(tutorials).dockAreaWidget()
    assert area is not None
    assert area is dock.browsers.browser_dock(packs).dockAreaWidget()
    assert area.currentDockWidget() is dock.browsers.browser_dock(packs)


@mark.usefixtures("served")
def test_a_remembered_layout_splits_its_browsers_side_by_side(
    dock: CatalogDocks, catalog_store: MemoryCatalogStateStore
) -> None:
    """A split in the layout is a split on screen: two browsers in areas of their own, side by side.

    **Test steps:**

    * remember a layout splitting two browser areas horizontally
    * open the catalog
    * verify both browsers shown, each in its own area, in one horizontal splitter
    """
    remember(catalog_store, SPLIT_BROWSERS)

    dock.catalog.open_rehuco(REHUCO_PATH)

    tutorials, packs = dock.browsers.browsers
    assert is_on_screen(dock, tutorials)
    assert is_on_screen(dock, packs)
    first_area = dock.browsers.browser_dock(tutorials).dockAreaWidget()
    second_area = dock.browsers.browser_dock(packs).dockAreaWidget()
    assert first_area is not None
    assert second_area is not None
    assert first_area is not second_area
    splitter = first_area.parentWidget()
    assert isinstance(splitter, QSplitter)
    assert splitter is second_area.parentWidget()
    assert splitter.orientation() == Qt.Orientation.Horizontal


@mark.usefixtures("served")
def test_a_browser_added_to_a_restored_layout_is_placed_beside_the_others(
    dock: CatalogDocks, catalog_store: MemoryCatalogStateStore
) -> None:
    """A browser the layout does not name -- one added after it was saved -- joins a restored browser's area.

    **Test steps:**

    * remember a layout splitting two browsers, and open the catalog
    * trigger New Table Browser
    * verify the three browsers are shown, the new one tabbed beside one of the others
    """
    remember(catalog_store, SPLIT_BROWSERS)
    dock.catalog.open_rehuco(REHUCO_PATH)

    dock.browsers.new_browser_action.trigger()

    tutorials, packs, added = dock.browsers.browsers
    assert all(is_on_screen(dock, browser) for browser in (tutorials, packs, added))
    assert dock.browsers.browser_dock(added).dockAreaWidget() in (
        dock.browsers.browser_dock(tutorials).dockAreaWidget(),
        dock.browsers.browser_dock(packs).dockAreaWidget(),
    )


@mark.usefixtures("served")
@mark.parametrize(
    "packs_entry",
    [
        param({"name": str(PACKS_BROWSER.browser_id), "closed": False}, id="no state"),
        param(browser_entry(PACKS_BROWSER, data=b"junk"), id="a state that is not a browser"),
        param(browser_entry(PACKS_BROWSER, name=str(uuid4())), id="a browser of another id"),
    ],
)
def test_a_layout_entry_that_carries_no_browser_of_its_name_is_dropped(
    dock: CatalogDocks, catalog_store: MemoryCatalogStateStore, packs_entry: dict[str, Any]
) -> None:
    """An entry the restore cannot build its browser from costs only itself: the rest of the layout restores.

    **Test steps:**

    * remember a layout splitting a good browser entry and a damaged one
    * open the catalog
    * verify only the good browser exists, shown
    """
    remember(
        catalog_store,
        {
            "split": "h",
            "sizes": [],
            "children": [{"area": [browser_entry(TUTORIALS_BROWSER)]}, {"area": [packs_entry]}],
        },
    )

    dock.catalog.open_rehuco(REHUCO_PATH)

    assert [browser.browser_id for browser in dock.browsers.browsers] == [TUTORIALS_BROWSER.browser_id]
    assert is_on_screen(dock, first_browser(dock))


@mark.usefixtures("served")
@mark.parametrize(
    "layout",
    [
        param({"format": 1, "main": {"area": [browser_entry(PACKS_BROWSER, data=b"junk")]}}, id="no entry builds"),
        param({"format": 99, "main": {"area": [browser_entry(PACKS_BROWSER)]}}, id="another format"),
        param({"format": 1}, id="an empty tree"),
    ],
)
def test_a_layout_that_builds_no_browser_opens_one_default_browser(
    dock: CatalogDocks, catalog_store: MemoryCatalogStateStore, layout: dict[str, Any]
) -> None:
    """A layout that restores no browser leaves the catalog as it is the first time: one default browser.

    **Test steps:**

    * remember a layout none of whose entries builds a browser, or one of another format
    * open the catalog
    * verify one browser named "Browser", shown
    """
    states = catalog_store.states
    states[UUID(REHUCO_ID)] = CatalogState(layout)

    dock.catalog.open_rehuco(REHUCO_PATH)

    assert [browser.name for browser in dock.browsers.browsers] == ["Browser"]
    assert is_on_screen(dock, first_browser(dock))


# endregion

# region Browsers (#396)


def test_there_is_no_browser_until_a_catalog_is_open(dock: CatalogDocks) -> None:
    """Browsers belong to a catalog, so none exists -- and none can be added -- without one.

    **Test steps:**

    * read the browsers and the New Browser action of a dock with nothing open
    * verify there are none and the action is disabled
    """
    assert not dock.browsers.browsers
    assert not dock.browsers.new_browser_action.isEnabled()


@mark.usefixtures("served")
def test_a_catalog_with_no_remembered_browsers_opens_one_default_browser(dock: CatalogDocks) -> None:
    """The first time a catalog is opened it shows one browser, named as a new one is.

    **Test steps:**

    * open a catalog the store knows nothing about
    * verify one browser named "Browser", whose sub-dock is named by its id
    """
    dock.catalog.open_rehuco(REHUCO_PATH)

    assert [browser.name for browser in dock.browsers.browsers] == ["Browser"]
    assert str(first_browser(dock).browser_id) in sub_docks(dock)
    assert dock.browsers.new_browser_action.isEnabled()


def test_the_browsers_title_bar_carries_new_table_browser_only(dock: CatalogDocks) -> None:
    """Rename Browser stays off the Browsers dock's title bar: the current browser's own title bar has its Rename,
    and the ``Browsers`` menu has Rename Browser (#461).

    **Test steps:**

    * read the title bar actions the Browsers dock offers its holder
    * verify they are New Table Browser alone
    """
    assert dock.browsers.title_bar_actions == [dock.browsers.new_browser_action]


@mark.usefixtures("served")
def test_new_browser_adds_a_browser_with_the_rows_and_makes_it_current(dock: CatalogDocks) -> None:
    """A new browser is tabbed beside the first, shows the same rows and is the current one.

    **Test steps:**

    * open a catalog and trigger New Table Browser
    * verify two browsers, the new one current, and both areas the same
    """
    dock.catalog.open_rehuco(REHUCO_PATH)

    dock.browsers.new_browser_action.trigger()

    first, second = dock.browsers.browsers
    assert dock.browsers.current_browser is second
    assert dock.browsers.browser_dock(second).dockAreaWidget() is dock.browsers.browser_dock(first).dockAreaWidget()
    assert second.model.rowCount() == first.model.rowCount()


@mark.usefixtures("served")
def test_new_table_browser_offers_the_presets_and_one_starts_a_browser_as_it_says(dock: CatalogDocks) -> None:
    """New Table Browser carries a menu of the presets; an entry adds a browser named, filtered and with the columns
    the preset gives, and makes it current (#400).

    **Test steps:**

    * verify the action's menu lists the presets
    * open a catalog and trigger Reference Images Columns
    * verify the new browser is current, with the preset's name, line and hidden columns
    """
    menu = dock.browsers.presets_menu
    assert dock.browsers.new_browser_action.menu() is menu
    assert [action.text() for action in menu.actions()] == [preset.label for preset in browser_presets()]
    dock.catalog.open_rehuco(REHUCO_PATH)

    entry = next(action for action in menu.actions() if action.text() == "Reference Images Columns")
    entry.trigger()

    _, added = dock.browsers.browsers
    header = added.view.horizontalHeader()
    preset = next(preset for preset in browser_presets() if preset.label == entry.text())
    assert dock.browsers.current_browser is added
    assert added.name == "Reference Images"
    assert added.filter_text == "type:reference_images"
    assert {column for column in CatalogColumn if header.isSectionHidden(column)} == preset.hidden


@mark.usefixtures("served")
def test_open_browsers_and_the_focused_one_follow_the_sub_docks(qtbot: QtBot, dock: CatalogDocks) -> None:
    """The Browsers menu's two reads: every browser with an open sub-dock, and the current one (#402).

    **Test steps:**

    * open a catalog, add a second browser, and verify both are open with the new one focused
    * make the first current and verify it is the focused one
    """
    dock.catalog.open_rehuco(REHUCO_PATH)
    dock.browsers.new_browser_action.trigger()
    first, second = dock.browsers.browsers

    assert dock.browsers.open_browsers() == (first, second)
    assert dock.browsers.focused_browser() is second

    make_current(qtbot, dock.browsers.browser_dock(first))

    assert dock.browsers.focused_browser() is first


@mark.usefixtures("served")
def test_focus_browser_brings_a_background_tab_to_the_front_and_makes_it_current(dock: CatalogDocks) -> None:
    """Focusing a browser fronts its tab and makes it the current sub-dock (#402).

    **Test steps:**

    * open a catalog, add a second browser and verify the first tab is behind it
    * focus the first browser
    * verify its tab is current in its area and the dock reports it focused
    """
    dock.catalog.open_rehuco(REHUCO_PATH)
    dock.browsers.new_browser_action.trigger()
    first, second = dock.browsers.browsers
    area = dock.browsers.browser_dock(first).dockAreaWidget()
    assert area is not None
    assert area.dockWidget(area.currentIndex()) is dock.browsers.browser_dock(second)

    dock.browsers.focus_browser(first)

    assert area.dockWidget(area.currentIndex()) is dock.browsers.browser_dock(first)
    assert dock.browsers.focused_browser() is first


@mark.usefixtures("served")
def test_a_root_row_menu_leads_with_the_folder_actions_then_the_moves_then_remove(dock: CatalogDocks) -> None:
    """A root's right-click menu offers the folder filter, Open in file explorer and Copy path, then the four moves,
    then Remove Root -- the action the title bar and the Root Catalog menu hold (#402) -- last and apart, since it is
    the one that cannot be undone; the view asks for it itself.

    **Test steps:**

    * open a catalog and read the view's context menu policy
    * ask for the actions of the first root's row
    * verify the policy is custom, and the actions are in that order, in three groups,
      Copy path under Open in file explorer (#759), Refresh under it (#644)
    """
    dock.catalog.open_rehuco(REHUCO_PATH)

    actions = dock.roots.roots_context_actions(dock.roots.roots_model.index(0, 0))

    assert dock.roots.roots_view.contextMenuPolicy() == Qt.ContextMenuPolicy.CustomContextMenu
    assert [action.isSeparator() for action in actions] == [
        *[False] * 6,
        True,
        *[False] * 4,
        True,
        False,
    ]
    roots = dock.roots
    assert actions[0] is roots.filter_folder_action
    assert actions[1] is roots.open_explorer_action
    assert actions[2] is roots.copy_path_action
    assert actions[3:6] == [roots.scan_root_action, roots.rebalance_root_action, roots.refresh_roots_action]
    assert actions[7:11] == list(roots.move_root_actions)
    assert actions[12] is roots.remove_root_action


@mark.usefixtures("served")
def test_rename_browser_sets_only_the_window_title(mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks) -> None:
    """A real new name becomes the tab's title; the object name the registry keys on is never touched.

    **Test steps:**

    * open a catalog, make the browser current and answer the name box with a new name
    * trigger Rename Browser
    * verify the browser's and the dock's title, and that the dock's object name is still its id
    """
    dock.catalog.open_rehuco(REHUCO_PATH)
    browser = first_browser(dock)
    sub_dock = dock.browsers.browser_dock(browser)
    ask = mocker.patch.object(dock.browsers, "ask_browser_name", return_value="  Renamed ")
    make_current(qtbot, sub_dock)

    dock.browsers.rename_browser_action.trigger()

    ask.assert_called_once_with("Browser")
    assert browser.name == "Renamed"
    assert sub_dock.windowTitle() == "Renamed"
    assert sub_dock.objectName() == str(browser.browser_id)


@mark.parametrize("answer", [None, "   ", "Browser"])
@mark.usefixtures("served")
def test_a_canceled_blank_or_unchanged_name_renames_nothing(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, answer: str | None
) -> None:
    """Only a real, different name is a rename.

    **Test steps:**

    * open a catalog and answer the name box with a cancel, blanks or the same name
    * trigger Rename Browser
    * verify the title is unchanged
    """
    dock.catalog.open_rehuco(REHUCO_PATH)
    mocker.patch.object(dock.browsers, "ask_browser_name", return_value=answer)
    make_current(qtbot, dock.browsers.browser_dock(first_browser(dock)))

    dock.browsers.rename_browser_action.trigger()

    assert first_browser(dock).name == "Browser"
    assert dock.browsers.browser_dock(first_browser(dock)).windowTitle() == "Browser"


@mark.usefixtures("served")
def test_rename_browser_is_enabled_only_while_a_browser_is_current(qtbot: QtBot, dock: CatalogDocks) -> None:
    """Rename needs a current browser: off with no catalog, on once one is current, off again once it is closed.

    **Test steps:**

    * verify Rename is disabled with nothing open
    * open a catalog, make the browser current and verify it is enabled
    * close the browser and verify it is disabled
    """
    assert not dock.browsers.rename_browser_action.isEnabled()
    dock.catalog.open_rehuco(REHUCO_PATH)

    make_current(qtbot, dock.browsers.browser_dock(first_browser(dock)))
    assert dock.browsers.rename_browser_action.isEnabled()

    dock.browsers.browser_dock(first_browser(dock)).closeRequested.emit()
    assert not dock.browsers.rename_browser_action.isEnabled()


@mark.usefixtures("served")
def test_clone_copies_the_columns_under_a_new_id_and_name(mocker: MockerFixture, dock: CatalogDocks) -> None:
    """A clone starts with the source's header state, beside it, with a name asked for.

    **Test steps:**

    * open a catalog, widen a column and trigger the browser's Clone with a name answered
    * verify the clone's name, column width and id, that the box was offered "<name> copy", and that it is current
    """
    dock.catalog.open_rehuco(REHUCO_PATH)
    source = first_browser(dock)
    source.view.horizontalHeader().resizeSection(0, 233)
    ask = mocker.patch.object(dock.browsers, "ask_browser_name", return_value="Tutorials")

    dock.browsers.browser_dock(source).titleBarActions()[1].trigger()

    ask.assert_called_once_with("Browser copy", "Clone Browser")
    _, clone = dock.browsers.browsers
    assert clone.name == "Tutorials"
    assert clone.view.horizontalHeader().sectionSize(0) == 233
    assert clone.browser_id != source.browser_id
    assert dock.browsers.current_browser is clone


@mark.usefixtures("served")
def test_a_canceled_clone_adds_nothing(mocker: MockerFixture, dock: CatalogDocks) -> None:
    """Canceling the name box makes no copy.

    **Test steps:**

    * open a catalog and trigger Clone with the box canceled
    * verify there is still one browser
    """
    dock.catalog.open_rehuco(REHUCO_PATH)
    mocker.patch.object(dock.browsers, "ask_browser_name", return_value=None)

    dock.browsers.browser_dock(first_browser(dock)).titleBarActions()[1].trigger()

    assert len(dock.browsers.browsers) == 1


@mark.usefixtures("served")
def test_closing_a_browser_deletes_it_and_its_registry_entry(dock: CatalogDocks) -> None:
    """Its [x] deletes it without asking -- a browser is only a view -- and takes the dock off the manager *and*
    out of its registry: no dangling name (#364).

    **Test steps:**

    * open a catalog, add a second browser, and request the first one's close
    * verify the first is gone from the browsers and the manager's registry
    """
    dock.catalog.open_rehuco(REHUCO_PATH)
    dock.browsers.new_browser_action.trigger()
    first, second = dock.browsers.browsers
    first_name = str(first.browser_id)
    manager = dock.browsers.findChild(QtAds.CDockManager)
    assert manager is not None

    dock.browsers.browser_dock(first).closeRequested.emit()

    assert dock.browsers.browsers == (second,)
    assert first_name not in manager.dockWidgetsMap()


@mark.usefixtures("served")
def test_a_browsers_tab_menu_lists_its_actions_above_detach(mocker: MockerFixture, dock: CatalogDocks) -> None:
    """Right-clicking a browser's tab offers Rename and Clone, a separator, then QtAds' own entries.

    **Test steps:**

    * open a catalog and right-click the browser's tab, with the popup captured
    * verify the two actions, a separator and Detach, in that order
    """
    dock.catalog.open_rehuco(REHUCO_PATH)
    mocker.patch.object(QMenu, "popup")
    event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(5, 5), QPoint(5, 5))
    sub_dock = dock.browsers.browser_dock(first_browser(dock))

    QApplication.sendEvent(sub_dock.tabWidget(), event)

    entries = sub_dock.tabWidget().findChildren(QMenu)[0].actions()
    assert [entry.text() for entry in entries[:2]] == ["Rename...", "Clone..."]
    assert entries[2].isSeparator()
    assert entries[3].text() == "Detach"


@mark.usefixtures("served")
def test_browsers_their_order_and_names_come_back_with_the_catalog(mocker: MockerFixture, dock: CatalogDocks) -> None:
    """What the catalog is closed with is what it opens with: the browsers, in order, with their names, ids and
    columns.

    **Test steps:**

    * open a catalog, rename the first browser, widen its column and add a second
    * close the catalog and open it again
    * verify both browsers with the same ids, names and column width, in the same order
    """
    dock.catalog.open_rehuco(REHUCO_PATH)
    first = first_browser(dock)
    mocker.patch.object(dock.browsers, "ask_browser_name", return_value="Everything")
    dock.browsers.browser_dock(first).titleBarActions()[0].trigger()
    first.view.horizontalHeader().resizeSection(0, 233)
    dock.browsers.new_browser_action.trigger()
    ids = [browser.browser_id for browser in dock.browsers.browsers]

    dock.catalog.close_rehuco()
    assert not dock.browsers.browsers
    dock.catalog.open_rehuco(REHUCO_PATH)

    assert [browser.browser_id for browser in dock.browsers.browsers] == ids
    assert [browser.name for browser in dock.browsers.browsers] == ["Everything", "Browser"]
    assert first_browser(dock).view.horizontalHeader().sectionSize(0) == 233


def test_two_catalogs_keep_their_own_browsers(mocker: MockerFixture, served: Any, dock: CatalogDocks) -> None:
    """Browsers are remembered by rehuco id, so another catalog neither shows nor disturbs them.

    **Test steps:**

    * open a catalog and rename its browser
    * open a catalog with another id, and verify it has a default browser
    * open the first again and verify its rename came back
    """
    dock.catalog.open_rehuco(REHUCO_PATH)
    mocker.patch.object(dock.browsers, "ask_browser_name", return_value="Mine")
    dock.browsers.browser_dock(first_browser(dock)).titleBarActions()[0].trigger()

    served["id"] = str(uuid4())
    dock.catalog.open_rehuco(OTHER_PATH)
    assert [browser.name for browser in dock.browsers.browsers] == ["Browser"]

    served["id"] = REHUCO_ID
    dock.catalog.open_rehuco(REHUCO_PATH)
    assert [browser.name for browser in dock.browsers.browsers] == ["Mine"]


def test_a_read_only_catalogs_browsers_are_remembered_too(
    served: Any, dock: CatalogDocks, catalog_store: MemoryCatalogStateStore
) -> None:
    """Browsers are the agent's state, not the file's, so a catalog from a newer build keeps them like any other.

    **Test steps:**

    * open a catalog stamped by a newer build and add a browser
    * close it
    * verify the remembered layout carries both browsers
    """
    served["format_version"] = 999
    dock.catalog.open_rehuco(REHUCO_PATH)
    assert dock.browsers.new_browser_action.isEnabled()
    dock.browsers.new_browser_action.trigger()
    ids = [browser.browser_id for browser in dock.browsers.browsers]

    dock.catalog.close_rehuco()

    assert [browser.browser_id for browser in remembered_browsers(catalog_store)] == ids


@mark.usefixtures("served")
def test_a_closed_catalogs_layout_carries_each_browsers_filter_and_columns(
    dock: CatalogDocks, catalog_store: MemoryCatalogStateStore
) -> None:
    """Each browser rides in its own sub-dock's entry: closing writes its name, filter and header state there.

    **Test steps:**

    * open a catalog, filter its browser and widen a column
    * close it
    * verify the layout's one entry carries that browser, with the filter and a header state
    """
    dock.catalog.open_rehuco(REHUCO_PATH)
    browser = first_browser(dock)
    browser.set_filter_text("type:tutorial")
    browser.view.horizontalHeader().resizeSection(0, 233)
    expected = browser.state()

    dock.catalog.close_rehuco()

    assert remembered_browsers(catalog_store) == [expected]
    assert expected.filter == "type:tutorial"
    assert expected.columns


# endregion

# region Guards and failures the views never reach on their own


@mark.usefixtures("served")
def test_a_cache_whose_roots_cannot_be_reconciled_does_not_open(dock: CatalogDocks, catalog: Mock) -> None:
    """A cache the catalog cannot prepare fails the open, with the reason.

    **Test steps:**

    * make preparing the cache fail
    * open a catalog
    * verify it failed naming the cache, and nothing is open
    """
    catalog.prepare.side_effect = CatalogUnreadable("Could not read the cache of x: locked")

    assert not dock.catalog.open_rehuco(REHUCO_PATH)

    assert "Could not read the cache" in dock.catalog.load_error
    assert dock.catalog.rehuco_path is None


@mark.usefixtures("served", "saves")
def test_a_cache_that_cannot_be_read_keeps_what_is_shown(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, catalog: Mock, caplog: LogCaptureFixture
) -> None:
    """A failed read is logged and the browsers are left as they were -- the next scan rebuilds the cache. The Roots
    view reads the file, not the cache, so it still shows the edit (#461).

    **Test steps:**

    * open a catalog and wait for its rows, then make ``rows`` raise and spy on the browsers
    * add a root through the picker, which re-reads, and wait for the read
    * verify an error was logged, no browser was refilled, and the Roots view lists the new root
    """
    dock.catalog.open_rehuco(REHUCO_PATH)
    wait_for_rows(qtbot, dock)
    catalog.query.side_effect = CatalogUnreadable("locked")
    set_rows = mocker.spy(TableBrowser, "set_rows")
    answer_add_root(mocker, dock, "/fake/refs")

    with caplog.at_level(logging.ERROR):
        add_root(qtbot, dock)
        wait_for_rows(qtbot, dock)

    assert "Could not read the catalog's rows" in caplog.text
    set_rows.assert_not_called()
    assert shown_labels(dock) == ["tutorials", "packs", "refs"]


@mark.usefixtures("served")
def test_a_double_click_on_no_row_opens_nothing(qtbot: QtBot, dock: CatalogDocks) -> None:
    """An invalid index -- a double-click on the empty area -- asks for nothing.

    **Test steps:**

    * open a catalog and emit a double-click with an invalid index
    * verify no open was requested
    """
    dock.catalog.open_rehuco(REHUCO_PATH)
    with qtbot.assertNotEmitted(dock.browsers.open_requested):
        first_browser(dock).view.doubleClicked.emit(QModelIndex())


def test_the_root_edits_do_nothing_with_no_catalog_open(
    mocker: MockerFixture, dock: CatalogDocks, on_disk: dict[Path, str]
) -> None:
    """The slots behind the disabled actions refuse on their own too, so a stray trigger cannot edit nothing.

    **Test steps:**

    * spy on the Add Root question, then call the add and remove slots with nothing open
    * verify the question never opened and nothing was written
    """
    picker = answer_add_root(mocker, dock, "/fake/refs")
    saves = mock_rehuco_writes(mocker, on_disk)

    cast(RootsAdding, dock.roots.findChild(RootsAdding)).start()
    dock.roots._RootsPanel__on_remove_root()  # type: ignore[attr-defined]  # pylint: disable=protected-access
    dock.catalog.scan()

    picker.assert_not_called()
    saves.assert_not_called()


def test_the_browser_slots_do_nothing_with_nothing_to_act_on(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks
) -> None:
    """The slots behind the disabled New and Rename actions refuse on their own too.

    **Test steps:**

    * call the new, rename, close and fill slots with no catalog open, and with a dock that holds no browser
    * verify no browser appeared, the name box never opened, the unfilled browser has no rows and nothing raised
    """
    ask = mocker.patch.object(dock.browsers, "ask_browser_name")
    manager = dock.browsers.findChild(QtAds.CDockManager)
    assert manager is not None
    stranger = QtAds.CDockWidget(manager, "stranger")
    qtbot.addWidget(stranger)
    stray = TableBrowser()
    qtbot.addWidget(stray)

    dock.browsers._BrowsersDock__on_new_browser()  # type: ignore[attr-defined]  # pylint: disable=protected-access
    dock.browsers._BrowsersDock__on_rename_current_browser()  # type: ignore[attr-defined]  # pylint: disable=protected-access
    dock.browsers._BrowsersDock__close_browser(stranger)  # type: ignore[attr-defined]  # pylint: disable=protected-access
    dock.browsers._BrowsersDock__fill(stray)  # type: ignore[attr-defined]  # pylint: disable=protected-access

    assert not dock.browsers.browsers
    ask.assert_not_called()
    assert stray.model.rowCount() == 0


@mark.parametrize(("accepted", "expected"), [(True, "Typed"), (False, None)])
def test_ask_browser_name_returns_the_typed_name_or_none(
    mocker: MockerFixture, dock: CatalogDocks, accepted: bool, expected: str | None
) -> None:
    """The real name box yields its text when accepted and ``None`` when canceled, opened on the offered name.

    **Test steps:**

    * patch ``QInputDialog.getText`` to accept, then to cancel
    * verify the name or ``None``, and that the box was given the title and the current name
    """
    get_text = mocker.patch("rehuco_agent.rehuco.browsers_dock.QInputDialog.getText", return_value=("Typed", accepted))

    assert dock.browsers.ask_browser_name("Current", "Clone Browser") == expected
    assert get_text.call_args.args[1] == "Clone Browser"
    assert get_text.call_args.kwargs["text"] == "Current"


@mark.usefixtures("served")
def test_removing_with_no_root_selected_does_nothing(dock: CatalogDocks, saves: MagicMock) -> None:
    """The remove slot with no selection writes nothing.

    **Test steps:**

    * open a catalog without selecting a root, call the remove slot
    * verify nothing was written and both roots remain
    """
    dock.catalog.open_rehuco(REHUCO_PATH)

    dock.roots._RootsPanel__on_remove_root()  # type: ignore[attr-defined]  # pylint: disable=protected-access

    saves.assert_not_called()
    assert dock.roots.roots_model.rowCount() == 2


@mark.usefixtures("served")
def test_a_removal_whose_save_fails_queues_no_job(
    mocker: MockerFixture, dock: CatalogDocks, queue: TaskQueue, saves: MagicMock
) -> None:
    """The cache keeps the root the file still has.

    **Test steps:**

    * open a catalog, select a root, make the write fail and remove
    * verify no job was queued and the list is back to two roots
    """
    mocker.patch("rehuco_agent.rehuco.roots_panel.QMessageBox.warning")
    saves.side_effect = PermissionError("read-only folder")
    dock.catalog.open_rehuco(REHUCO_PATH)
    select_root(dock, 0)

    dock.roots.remove_root_action.trigger()

    assert not queue.jobs()
    assert dock.roots.roots_model.rowCount() == 2


@mark.usefixtures("served")
def test_a_tracked_job_cleared_from_the_queue_is_forgotten_and_reads_nothing(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, queue: TaskQueue, held: GateJob
) -> None:
    """A job the user cleared before it ran will say nothing more and touched nothing, so its removal forgets it and
    reads no row (#511); a reorder, a pause and the removal of a job that is not this dock's say nothing at all.

    **Test steps:**

    * hold the queue, open and scan, spy on ``set_rows`` and the touched rows
    * tell the dock the jobs were reordered, the queue paused, and a stranger removed: verify its jobs are still
      tracked
    * remove the jobs
    * verify they are no longer tracked, and no row was read or announced
    """
    scan_finding(mocker, {})
    dock.catalog.open_rehuco(REHUCO_PATH)
    dock.roots.scan_action.trigger()
    serials = [status.serial for status in queue.jobs()[1:]]
    wait_for_rows(qtbot, dock)
    set_rows = mocker.spy(TableBrowser, "set_rows")
    touched = MagicMock()
    dock.catalog.rows_changed.connect(touched)
    jobs = dock.catalog._RootCatalog__jobs  # type: ignore[attr-defined]  # pylint: disable=protected-access
    tracked = jobs._CatalogJobs__serials  # pylint: disable=protected-access

    jobs.jobs_reordered(serials)
    jobs.queue_paused_changed(True)
    jobs.jobs_removed([999])
    qtbot.wait(50)
    assert tracked == set(serials)

    for serial in serials:
        queue.remove(serial)
    qtbot.waitUntil(lambda: not tracked, timeout=WAIT_TIMEOUT_MS)
    held.let_finish()

    assert set_rows.call_count == 0
    touched.assert_not_called()


# endregion


# region Following the app's own file changes (#376)


@fixture(name="followed")
# pylint: disable-next=too-many-arguments,too-many-positional-arguments
def fixture_followed(
    qtbot: QtBot,
    mocker: MockerFixture,
    queue: TaskQueue,
    catalog: Mock,
    cached_rows: list[CatalogRow],
    served: Any,
    delete_at_teardown: DeleteAtTeardown,
) -> Generator[tuple[CatalogDocks, ResourceEvents]]:
    """A dock following the app's file announcements, its catalog open and holding one tutorial's row.

    :param qtbot: pytest-qt fixture.
    :param mocker: pytest-mock fixture.
    :param queue: the queue its jobs run on.
    :param catalog: the mock catalog.
    :param cached_rows: what the mock catalog holds: the tutorial's row.
    :param served: the served ``.rehuco``.
    :param delete_at_teardown: deletes the `ResourceEvents` when the test ends.
    :yields: the dock and the events it follows.
    """
    del mocker, served
    events = delete_at_teardown(ResourceEvents())
    dock = build_docks(qtbot, queue, events, catalog=catalog)
    cached_rows.append(catalog_row(1, 0, tutorial_record()))
    dock.catalog.open_rehuco(REHUCO_PATH)
    qtbot.waitUntil(lambda: first_browser(dock).model.rowCount() == 1, timeout=WAIT_TIMEOUT_MS)
    wait_for_rows(qtbot, dock)
    yield dock, events
    dock.detach()


def shown_path(dock: CatalogDocks) -> str:
    """The root-qualified path the one row shows."""
    return first_browser(dock).model.index(0, CatalogColumn.PATH).data()


def verified(
    mocker: MockerFixture, catalog: Mock, cached_rows: list[CatalogRow], record: CatalogRecord | None
) -> MagicMock:
    """Make verify-on-access find the held tutorial changed on disk: ``record`` read back, or ``None`` for a record
    gone. The plan, the check on the pool and the write-back are each the mock's -- core tests them; what is left is the
    catalog's routing between them and the threads it runs them on.

    :param mocker: pytest-mock fixture.
    :param catalog: the mock catalog.
    :param cached_rows: what it holds: the tutorial's row.
    :param record: what the record reads as now, or ``None``.
    :returns: the mock of the check, which ran on the pool.
    """
    catalog.plan_verify.return_value = [MagicMock()]
    check = mocker.patch(
        "rehuco_agent.rehuco.record_verify.check_records", return_value=RecordsChecked([MagicMock()], {})
    )

    def apply(_findings: object, _last_watched: object) -> tuple[set[int], set[Path]]:
        if record is None:
            cached_rows.clear()
        else:
            cached_rows[0] = replace(cached_rows[0], record=record)
        return {1}, {TUTORIALS / "python" / "info.rehu"}

    catalog.apply_verify.side_effect = apply
    return check


def test_a_rename_rebases_its_row_without_a_scan(qtbot: QtBot, followed: tuple[CatalogDocks, ResourceEvents]) -> None:
    """A renamed folder's record keeps its row, under the new path, with no record read.

    **Test steps:**

    * announce the rename of the scanned tutorial's folder, and wait for its row to be read back
    * verify the row now shows the new path
    """
    dock, events = followed

    events.announce_moved(Relocation(((TUTORIALS / "python", TUTORIALS / "py"),)))
    wait_for_rows(qtbot, dock)

    assert shown_path(dock) == "tutorials/py/info.rehu"


def test_a_rename_elsewhere_reads_the_cache_not_again(
    mocker: MockerFixture, followed: tuple[CatalogDocks, ResourceEvents]
) -> None:
    """A rename that moved no row leaves the table alone, and an empty one is not even looked at.

    **Test steps:**

    * announce an unrelated rename and an empty one
    * verify the table was not read again
    """
    _, events = followed
    set_rows = mocker.spy(TableBrowser, "set_rows")

    elsewhere = Path.cwd() / "fake" / "elsewhere"
    events.announce_moved(Relocation(((elsewhere / "a", elsewhere / "b"),)))
    events.announce_moved(Relocation())

    assert set_rows.call_count == 0


def test_a_written_record_is_read_back_into_its_row(
    mocker: MockerFixture,
    qtbot: QtBot,
    followed: tuple[CatalogDocks, ResourceEvents],
    catalog: Mock,
    cached_rows: list[CatalogRow],
) -> None:
    """A save the notifier reports is planned against the cache on the GUI thread, checked against the disk on the
    pool, and written back on the GUI thread, and the table follows (#487, #511).

    **Test steps:**

    * make the check find the record retitled, noting the thread it runs on; publish it and a screenshot as changed
    * verify the plan was asked about both files, the check ran off the GUI thread, and the row shows the new title
    """
    dock, events = followed
    retitled = CatalogRecord("python/info.rehu", RecordKind.REHU, title="Python 3", type="tutorial")
    check = verified(mocker, catalog, cached_rows, retitled)
    checked_on: list[threading.Thread] = []
    check.side_effect = lambda *_args: (
        checked_on.append(threading.current_thread()) or RecordsChecked([MagicMock()], {})
    )
    record, screenshot = TUTORIALS / "python" / "info.rehu", TUTORIALS / "python" / "info00.jpg"

    publish_changed(events, (ResourceKey(record), ResourceKey(screenshot)))

    qtbot.waitUntil(
        lambda: first_browser(dock).model.index(0, CatalogColumn.TITLE).data() == "Python 3", timeout=WAIT_TIMEOUT_MS
    )
    assert [key.path for key in catalog.plan_verify.call_args.args[0]] == [record, screenshot]
    assert len(checked_on) == 1
    assert checked_on[0] is not threading.main_thread()


def test_a_rename_moves_the_row_in_place_and_keeps_it_selected(
    qtbot: QtBot, followed: tuple[CatalogDocks, ResourceEvents]
) -> None:
    """A rename changes the row where it stands: no reset, the selection kept, the current resource renamed (#379).

    **Test steps:**

    * select the one row, then announce its folder renamed
    * verify no reset, the row still selected, and the new key announced as current
    """
    dock, events = followed
    browser = first_browser(dock)
    browser.view.selectRow(0)

    with qtbot.assertNotEmitted(browser.model.modelReset), qtbot.waitSignal(browser.current_changed) as changed:
        events.announce_moved(Relocation(((TUTORIALS / "python", TUTORIALS / "py"),)))

    assert changed.args is not None
    (current,) = changed.args
    assert current is not None
    root_id, relative = current
    assert relative == "py/info.rehu"
    assert browser.current_resource == (root_id, "py/info.rehu")
    assert browser.view.selectionModel().isRowSelected(0, QModelIndex())


def test_a_written_record_changes_its_row_without_a_reset(
    qtbot: QtBot,
    mocker: MockerFixture,
    followed: tuple[CatalogDocks, ResourceEvents],
    catalog: Mock,
    cached_rows: list[CatalogRow],
) -> None:
    """A reported save reads back just its own row, and the table changes it in place (#379, #511).

    **Test steps:**

    * make the record read as retitled, publish it changed, and wait for the new title
    * verify no reset on the way
    """
    dock, events = followed
    model = first_browser(dock).model
    verified(
        mocker,
        catalog,
        cached_rows,
        CatalogRecord("python/info.rehu", RecordKind.REHU, title="Python 3", type="tutorial"),
    )

    with qtbot.assertNotEmitted(model.modelReset):
        publish_changed(events, (ResourceKey(TUTORIALS / "python" / "info.rehu"),))
        qtbot.waitUntil(lambda: model.index(0, CatalogColumn.TITLE).data() == "Python 3", timeout=WAIT_TIMEOUT_MS)
        wait_for_rows(qtbot, dock)


def test_a_deleted_record_leaves_the_table_in_place(
    qtbot: QtBot,
    mocker: MockerFixture,
    followed: tuple[CatalogDocks, ResourceEvents],
    catalog: Mock,
    cached_rows: list[CatalogRow],
) -> None:
    """A record gone from a root that is there loses its row, and only that row goes (#379).

    **Test steps:**

    * make the check find the record gone, and publish it changed
    * verify the row was removed without a reset
    """
    dock, events = followed
    model = first_browser(dock).model
    verified(mocker, catalog, cached_rows, None)

    with (
        qtbot.assertNotEmitted(model.modelReset),
        qtbot.waitSignal(model.rowsRemoved, timeout=WAIT_TIMEOUT_MS),
    ):
        publish_changed(events, (ResourceKey(TUTORIALS / "python" / "info.rehu"),))

    assert model.rowCount() == 0


def test_a_rename_out_of_a_folder_filter_removes_the_row(
    qtbot: QtBot, followed: tuple[CatalogDocks, ResourceEvents]
) -> None:
    """Each browser reads the touched rows with its own query, so a row renamed out of what it filters leaves it.

    **Test steps:**

    * filter the browser to the tutorial's folder, then rename that folder and wait for the row
    * verify the row was removed without a reset
    """
    dock, events = followed
    browser = first_browser(dock)
    browser.set_filter_text('folder:"tutorials/python"')
    qtbot.waitUntil(lambda: browser.model.rowCount() == 1, timeout=WAIT_TIMEOUT_MS)

    with qtbot.assertNotEmitted(browser.model.modelReset):
        events.announce_moved(Relocation(((TUTORIALS / "python", TUTORIALS / "py"),)))
        wait_for_rows(qtbot, dock)

    assert browser.model.rowCount() == 0


def test_every_browser_shares_one_read_of_the_touched_rows(
    qtbot: QtBot, followed: tuple[CatalogDocks, ResourceEvents], catalog: Mock
) -> None:
    """Browsers are updated from one read of the rows a rename touched, whatever each filters by (#455).

    **Test steps:**

    * add a second browser filtering by a word in the path, then announce the tutorial's folder renamed
    * verify both show the new path, read once
    """
    dock, events = followed
    dock.browsers.new_browser_action.trigger()
    _, second = dock.browsers.browsers
    second.set_filter_text("info")
    wait_for_rows(qtbot, dock)
    catalog.query.reset_mock()

    events.announce_moved(Relocation(((TUTORIALS / "python", TUTORIALS / "py"),)))
    wait_for_rows(qtbot, dock)

    assert {browser.model.index(0, CatalogColumn.PATH).data() for browser in dock.browsers.browsers} == {
        "tutorials/py/info.rehu"
    }
    assert catalog.query.call_count == 1


def test_a_keystroke_during_a_refresh_filters_the_old_rows_then_the_new(
    mocker: MockerFixture, qtbot: QtBot, followed: tuple[CatalogDocks, ResourceEvents]
) -> None:
    """The filter line never waits for a read: it filters the rows shown, and the read's rows once they land (#455).

    **Test steps:**

    * hold the rows a read patches in on the pool, and scan a second tutorial in
    * once the read is out, filter by a word both tutorials' paths hold
    * verify the one row shown before the read; let the read through
    * verify both rows, the filter kept
    """
    dock, _ = followed
    browser = first_browser(dock)
    gate = threading.Event()
    patched = CatalogSnapshot.patched

    def held_patched(snapshot: CatalogSnapshot, affected: Any, fresh: Any) -> CatalogSnapshot:
        """Patch the snapshot, held at the gate when on the pool.

        :param snapshot: the snapshot patched.
        :param affected: the ids of the rows read again.
        :param fresh: the rows read.
        :returns: the new snapshot.
        """
        if threading.current_thread() is not threading.main_thread():
            assert gate.wait(GATE_TIMEOUT), "the gate was never opened"
        return patched(snapshot, affected, fresh)

    mocker.patch.object(CatalogSnapshot, "patched", held_patched)
    second = CatalogRecord("python 2/info.rehu", RecordKind.REHU, title="Python 2", type="tutorial")
    scan_finding(mocker, {TUTORIALS: (tutorial_record(), second)})
    try:
        dock.roots.scan_action.trigger()
        qtbot.waitUntil(lambda: dock.browsers.loading, timeout=WAIT_TIMEOUT_MS)

        browser.set_filter_text("python")
        assert [browser.model.index(row, CatalogColumn.PATH).data() for row in range(browser.model.rowCount())] == [
            "tutorials/python/info.rehu"
        ]
    finally:
        gate.set()
    wait_for_rows(qtbot, dock)

    assert browser.filter_text == "python"
    assert browser.model.rowCount() == 2


def test_a_failed_read_of_the_touched_rows_is_logged_and_the_table_kept(
    qtbot: QtBot, followed: tuple[CatalogDocks, ResourceEvents], catalog: Mock, caplog: LogCaptureFixture
) -> None:
    """The rename is in the cache; a failure to read its rows back leaves the table as it was, logged.

    **Test steps:**

    * make the cache refuse to read rows, and announce a rename
    * verify the error was logged and the row still shows its old path
    """
    dock, events = followed
    catalog.follow.side_effect = None
    catalog.follow.return_value = {1}
    catalog.query.side_effect = CatalogUnreadable("locked")
    caplog.set_level(logging.ERROR, logger="rehuco_agent.rehuco.catalog_rows_loader")

    events.announce_moved(Relocation(((TUTORIALS / "python", TUTORIALS / "py"),)))
    wait_for_rows(qtbot, dock)

    assert "locked" in caplog.text
    assert shown_path(dock) == "tutorials/python/info.rehu"


def test_with_nothing_open_an_announcement_is_nothing(
    qtbot: QtBot, queue: TaskQueue, catalog: Mock, delete_at_teardown: DeleteAtTeardown
) -> None:
    """A dock with no catalog open has no cache to follow anything into.

    **Test steps:**

    * announce a rename and a write to a dock with nothing open, then detach it
    * verify nothing failed and no browser appeared
    """
    events = delete_at_teardown(ResourceEvents())
    dock = build_docks(qtbot, queue, events, catalog=catalog)

    events.announce_moved(Relocation(((TUTORIALS, PACKS),)))
    publish_changed(events, (ResourceKey(TUTORIALS / "info.rehu"),))
    dock.detach()
    publish_changed(events, (ResourceKey(TUTORIALS / "info.rehu"),))

    assert not dock.browsers.browsers


def test_detaching_twice_disconnects_once_and_says_nothing(
    qtbot: QtBot, queue: TaskQueue, catalog: Mock, delete_at_teardown: DeleteAtTeardown
) -> None:
    """A window closed twice (the tray's hide, then a quit) detaches its catalog and Roots view twice; the second time
    there is nothing left to disconnect, and Qt must not warn about it (#475).

    **Test steps:**

    * build the docks over real announcements and detach them twice, with warnings raised as errors
    * verify nothing was raised, and a later announcement still reaches nobody
    """
    events = delete_at_teardown(ResourceEvents())
    dock = build_docks(qtbot, queue, events, catalog=catalog)

    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        dock.detach()
        dock.detach()
    events.announce_moved(Relocation(((TUTORIALS, PACKS),)))

    assert not dock.browsers.browsers


def is_on_screen(dock: CatalogDocks, browser: TableBrowser) -> bool:
    """Whether ``browser``'s sub-dock is open in an area its manager shows.

    :param dock: the catalog's docks.
    :param browser: one of its browsers.
    :returns: whether a reader can see it.
    """
    sub_dock = dock.browsers.browser_dock(browser)
    manager = dock.browsers.findChild(QtAds.CDockManager)
    assert manager is not None
    return not sub_dock.isClosed() and sub_dock.dockAreaWidget() in manager.openedDockAreas()


@mark.usefixtures("served")
def test_after_every_browser_was_closed_a_reopen_and_new_browser_show_on_screen(dock: CatalogDocks) -> None:
    """A layout saved with no browser left must not swallow the browsers built after it: the restore used to leave
    the default browser in an area off the manager, and every New Table Browser joined that invisible area.

    **Test steps:**

    * open a catalog, close its only browser, close the catalog and open it again
    * verify the default browser is on screen
    * trigger New Table Browser and verify both browsers are on screen
    """
    dock.catalog.open_rehuco(REHUCO_PATH)
    dock.browsers.browser_dock(first_browser(dock)).closeRequested.emit()
    dock.catalog.close_rehuco()

    dock.catalog.open_rehuco(REHUCO_PATH)
    assert is_on_screen(dock, first_browser(dock))

    dock.browsers.new_browser_action.trigger()
    assert all(is_on_screen(dock, browser) for browser in dock.browsers.browsers)


@mark.usefixtures("served")
def test_new_browser_after_closing_every_browser_shows_on_screen(dock: CatalogDocks) -> None:
    """With no browser left, a new one is placed beside the Roots view.

    **Test steps:**

    * open a catalog and close its only browser
    * trigger New Table Browser
    * verify one browser, on screen
    """
    dock.catalog.open_rehuco(REHUCO_PATH)
    dock.browsers.browser_dock(first_browser(dock)).closeRequested.emit()

    dock.browsers.new_browser_action.trigger()

    assert len(dock.browsers.browsers) == 1
    assert is_on_screen(dock, first_browser(dock))


# endregion

# region The filter line


def authored_record(path: str, author: str) -> CatalogRecord:
    """A readable ``.rehu`` record by one author, as a scan of the tutorials root finds it.

    :param path: its path under the root.
    :param author: its author.
    :returns: the record.
    """
    return CatalogRecord(
        path, RecordKind.REHU, title=path, type="tutorial", authors=(author,), current_size=1, content_hash=path
    )


@mark.usefixtures("served")
def test_each_browser_shows_the_rows_its_own_filter_matches(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, queue: TaskQueue
) -> None:
    """A filter narrows its own browser only, at once, and is kept when the rows are read again (#398).

    **Test steps:**

    * open a catalog with a second browser and scan in two records by different authors
    * filter the first browser on one author
    * verify it shows one row while the second still shows both
    * scan again, now finding a third record by the filtered author
    * verify the first shows its two rows and the second all three
    """
    scan_finding(
        mocker, {TUTORIALS: (authored_record("a/info.rehu", "Foo Bar"), authored_record("b/info.rehu", "Baz"))}
    )
    dock.catalog.open_rehuco(REHUCO_PATH)
    dock.browsers.new_browser_action.trigger()
    first, second = dock.browsers.browsers
    dock.roots.scan_action.trigger()
    qtbot.waitUntil(lambda: second.model.rowCount() == 2, timeout=WAIT_TIMEOUT_MS)
    wait_for_jobs(qtbot, queue)

    first.set_filter_text('authors:"Foo Bar"')

    assert (first.model.rowCount(), second.model.rowCount()) == (1, 2)

    scan_finding(
        mocker,
        {
            TUTORIALS: (
                authored_record("a/info.rehu", "Foo Bar"),
                authored_record("b/info.rehu", "Baz"),
                authored_record("c/info.rehu", "Foo Bar"),
            )
        },
    )
    dock.roots.scan_action.trigger()
    qtbot.waitUntil(lambda: second.model.rowCount() == 3, timeout=WAIT_TIMEOUT_MS)
    wait_for_jobs(qtbot, queue)

    assert first.model.rowCount() == 2


@mark.usefixtures("served")
def test_a_filter_link_lands_on_the_current_browser(dock: CatalogDocks) -> None:
    """``filter://authors?name=Foo%20Bar`` sets ``authors:"Foo Bar"`` on the current browser, which stays current
    ([[plugins#filter-urls]]).

    **Test steps:**

    * open a catalog and add a second browser, which is then current
    * apply an authors link; verify the second browser's line carries it and the first's does not
    * apply a tags link
    * verify the second browser carries both tokens and is still current
    """
    dock.catalog.open_rehuco(REHUCO_PATH)
    dock.browsers.new_browser_action.trigger()
    first, second = dock.browsers.browsers

    assert dock.browsers.apply_filter_url("filter://authors?name=Foo%20Bar")
    assert (first.filter_text, second.filter_text) == ("", 'authors:"Foo Bar"')

    assert dock.browsers.apply_filter_url("filter://tags?name=python")

    assert second.filter_text == 'authors:"Foo Bar" tags:python'
    assert dock.browsers.current_browser is second


@mark.usefixtures("served")
def test_a_filter_link_with_every_browser_closed_opens_a_default_browser_carrying_it(dock: CatalogDocks) -> None:
    """With nothing to filter, a link opens a browser to filter instead of doing nothing.

    **Test steps:**

    * open a catalog and close its only browser
    * apply an authors link
    * verify one new default browser, current and on screen, carrying the token
    """
    dock.catalog.open_rehuco(REHUCO_PATH)
    dock.browsers.browser_dock(first_browser(dock)).closeRequested.emit()

    assert dock.browsers.apply_filter_url("filter://authors?name=Foo%20Bar")

    browser = first_browser(dock)
    assert len(dock.browsers.browsers) == 1
    assert (browser.name, browser.filter_text) == (TableBrowser.DEFAULT_NAME, 'authors:"Foo Bar"')
    assert dock.browsers.current_browser is browser
    assert is_on_screen(dock, browser)


def test_a_filter_link_with_no_catalog_open_or_naming_no_filter_sets_nothing(
    served: Any, dock: CatalogDocks, caplog: LogCaptureFixture
) -> None:
    """Nothing is set with no catalog to filter, nor for a link that is not a filter, which is logged.

    **Test steps:**

    * apply an authors link with nothing open; verify it was not set
    * open a catalog and apply a link naming a field no link filters on
    * verify it was not set, its browser's line is empty, and the link was logged
    """
    del served
    assert not dock.browsers.apply_filter_url("filter://authors?name=Foo")

    dock.catalog.open_rehuco(REHUCO_PATH)
    with caplog.at_level(logging.WARNING, logger="rehuco_agent.rehuco.rehuco_dock"):
        assert not dock.browsers.apply_filter_url("filter://color?name=red")

    assert first_browser(dock).filter_text == ""
    assert "filter://color?name=red" in caplog.text


@mark.usefixtures("served")
def test_a_filter_set_from_the_dock_replaces_that_fields_token(dock: CatalogDocks) -> None:
    """The Roots view's folder filter, through the same seam: one folder at a time, the rest of the line kept.

    **Test steps:**

    * open a catalog and type free text and a folder on its browser
    * set another folder from the dock
    * verify the line keeps the text and carries only the new folder
    """
    dock.catalog.open_rehuco(REHUCO_PATH)
    browser = first_browser(dock)
    browser.set_filter_text("intro folder:packs")

    assert dock.browsers.set_filter_token(CatalogField.FOLDER, "tutorials/python")

    assert browser.filter_text == "intro folder:tutorials/python"


# endregion


# region The Roots view


@fixture(name="folders")
def fixture_folders(served: dict[str, Any], tmp_path: Path) -> Path:
    """Point both served roots at real folders under ``tmp_path``: ``tutorials`` holds ``alpha`` (with ``sub`` and a
    note) and a folder with a space in its name; ``packs`` is empty.

    :param served: the served ``.rehuco``.
    :param tmp_path: pytest's temporary folder, which it keeps and clears later -- nothing here is deleted while a
        reader of the dock or the queue may still hold a file in it.
    :returns: the ``tutorials`` folder.
    """
    tutorials, packs = tmp_path / "tutorials", tmp_path / "packs"
    (tutorials / "alpha" / "sub").mkdir(parents=True)
    (tutorials / "my folder").mkdir()
    packs.mkdir()
    (tutorials / "alpha" / "note.txt").write_text("n", encoding="utf-8")
    served["roots"][0]["location"] = location_at(tutorials)
    served["roots"][1]["location"] = location_at(packs)
    return tutorials


def child_names(dock: CatalogDocks, parent: QModelIndex) -> list[str]:
    """The names of the rows under a row of the Roots view.

    :param dock: the catalog's docks.
    :param parent: the row.
    :returns: the names, in order.
    """
    model = dock.roots.roots_model
    return [model.index(row, 0, parent).data() for row in range(model.rowCount(parent))]


def wait_for_root_listing(qtbot: QtBot, dock: CatalogDocks, index: QModelIndex) -> None:
    """Wait until a root or folder of the Roots view has been listed.

    :param qtbot: pytest-qt fixture.
    :param dock: the catalog's docks.
    :param index: the root or folder.
    """
    qtbot.waitUntil(
        lambda: dock.roots.roots_model.listing_state(index) in (NodeListing.LISTED, NodeListing.UNREACHABLE),
        timeout=WAIT_TIMEOUT_MS,
    )


def open_root_folder(qtbot: QtBot, dock: CatalogDocks, *names: str) -> QModelIndex:
    """Make a folder of the first root the Roots view's current row, listing each folder on the way as a column does.

    :param qtbot: pytest-qt fixture.
    :param dock: the Root Catalog dock, with a catalog open.
    :param names: the folder names down from the first root.
    :returns: the folder's index.
    """
    model = dock.roots.roots_model
    index = model.index(0, 0)
    for name in names:
        wait_for_root_listing(qtbot, dock, index)
        rows = [model.index(row, 0, index) for row in range(model.rowCount(index))]
        index = next(row for row in rows if row.data() == name)
        dock.roots.roots_view.setCurrentIndex(index)
    if dock.roots.roots_model.node_kind(index) in (RootsNodeKind.ROOT, RootsNodeKind.FOLDER):
        wait_for_root_listing(qtbot, dock, index)
    return index


@mark.usefixtures("served")
def test_the_roots_view_lists_folders_when_a_column_opens(qtbot: QtBot, dock: CatalogDocks, folders: Path) -> None:
    """Selecting a root opens its folders, and a folder opens its own: the view fetches them itself.

    **Test steps:**

    * open a catalog over real folders and select the first root
    * verify its folders are listed, then select ``alpha`` and verify its subfolder and note
    """
    del folders
    dock.catalog.open_rehuco(REHUCO_PATH)

    select_root(dock, 0)
    root = dock.roots.roots_model.index(0, 0)
    wait_for_root_listing(qtbot, dock, root)
    alpha = open_root_folder(qtbot, dock, "alpha")

    assert [dock.roots.roots_model.index(row, 0, root).data() for row in range(2)] == ["alpha", "my folder"]
    assert [dock.roots.roots_model.index(row, 0, alpha).data() for row in range(2)] == ["sub", "note.txt"]


@mark.usefixtures("served")
def test_an_unreachable_root_is_a_state_the_view_shows_unclicked(qtbot: QtBot, dock: CatalogDocks) -> None:
    """The served roots point at folders that do not exist: both list as away at once, without being selected.

    **Test steps:**

    * open the catalog whose roots' folders are missing
    * verify both roots become unreachable
    """
    dock.catalog.open_rehuco(REHUCO_PATH)

    for row in range(2):
        index = dock.roots.roots_model.index(row, 0)
        qtbot.waitUntil(
            lambda index=index: dock.roots.roots_model.listing_state(index) is NodeListing.UNREACHABLE,
            timeout=WAIT_TIMEOUT_MS,
        )


@mark.usefixtures("served")
def test_the_root_actions_follow_the_current_row(qtbot: QtBot, dock: CatalogDocks, folders: Path) -> None:
    """Remove and the moves act on a **root row** only, the moves not at the end they move toward; the folder filter
    takes a root or a folder; nothing is enabled with no current row.

    **Test steps:**

    * open a catalog and read the actions with no current row
    * select the first root, the second, then a folder, reading them each time
    * verify each state
    """
    del folders
    to_top, up, down, to_bottom = dock.roots.move_root_actions
    dock.catalog.open_rehuco(REHUCO_PATH)
    assert not any(
        a.isEnabled()
        for a in (dock.roots.remove_root_action, to_top, up, down, to_bottom, dock.roots.filter_folder_action)
    )
    assert dock.roots.refresh_roots_action.isEnabled()

    select_root(dock, 0)
    assert [a.isEnabled() for a in (dock.roots.remove_root_action, to_top, up, down, to_bottom)] == [
        True,
        False,
        False,
        True,
        True,
    ]
    assert dock.roots.filter_folder_action.isEnabled()

    select_root(dock, 1)
    assert [a.isEnabled() for a in (to_top, up, down, to_bottom)] == [True, True, False, False]

    open_root_folder(qtbot, dock, "alpha")
    assert not any(a.isEnabled() for a in (dock.roots.remove_root_action, to_top, up, down, to_bottom))
    assert dock.roots.filter_folder_action.isEnabled()


def test_a_read_only_file_turns_the_root_edits_off_but_not_refresh_or_the_filter(
    dock: CatalogDocks, served: Any, folders: Path
) -> None:
    """Nothing that would write the file is on for a newer one; browsing and filtering still are.

    **Test steps:**

    * open a newer file and select the first root
    * verify the edits, the moves and the card are off, and Refresh and the folder filter are on
    """
    del folders
    served["format_version"] = 99
    dock.catalog.open_rehuco(REHUCO_PATH)

    select_root(dock, 0)

    assert not any(
        a.isEnabled()
        for a in (dock.roots.add_roots_action, dock.roots.remove_root_action, *dock.roots.move_root_actions)
    )
    assert dock.roots.refresh_roots_action.isEnabled()
    assert dock.roots.filter_folder_action.isEnabled()
    assert not dock.roots.root_name_edit.isEnabled()


def written_locations(saves: MagicMock) -> list[str]:
    """The root locations of the last ``.rehuco`` written.

    :param saves: the mock standing in for ``atomic_write_text``.
    :returns: each root's location, in file order.
    """
    return [root["location"] for root in written_root_contents(saves)]


@mark.usefixtures("served")
def test_a_move_is_saved_and_the_moved_root_stays_current(dock: CatalogDocks, saves: MagicMock) -> None:
    """The file is reordered at once and the root the reader moved is still the one selected.

    **Test steps:**

    * select the second root and move it to the top, then down, then to the bottom, then up
    * verify the saved order after each, and that the same root is current throughout
    """
    to_top, up, down, to_bottom = dock.roots.move_root_actions
    dock.catalog.open_rehuco(REHUCO_PATH)
    select_root(dock, 1)

    for action, expected in ((to_top, ["packs", "tutorials"]), (down, ["tutorials", "packs"])):
        action.trigger()
        assert written_roots(saves) == expected
        assert shown_labels(dock) == expected
        assert getattr(dock.roots.roots_model.root_at(dock.roots.roots_view.currentIndex()), "label", "") == "packs"
    to_top.trigger()
    to_bottom.trigger()
    up.trigger()
    assert written_roots(saves) == ["packs", "tutorials"]
    assert getattr(dock.roots.roots_model.root_at(dock.roots.roots_view.currentIndex()), "label", "") == "packs"


@mark.usefixtures("served")
def test_a_move_whose_save_fails_is_undone_on_screen(
    mocker: MockerFixture, dock: CatalogDocks, saves: MagicMock
) -> None:
    """The file is read back, so what is shown is what is on disk.

    **Test steps:**

    * select the second root and move it up while the write fails
    * verify a warning and the roots back in their saved order
    """
    warning = mocker.patch("rehuco_agent.rehuco.roots_panel.QMessageBox.warning")
    saves.side_effect = PermissionError("read-only folder")
    dock.catalog.open_rehuco(REHUCO_PATH)
    select_root(dock, 1)

    _to_top, up, _down, _to_bottom = dock.roots.move_root_actions
    up.trigger()

    warning.assert_called_once()
    assert shown_labels(dock) == ["tutorials", "packs"]


def test_a_move_with_no_root_selected_does_nothing(dock: CatalogDocks, served: Any, saves: MagicMock) -> None:
    """The slot behind a disabled move refuses on its own too.

    **Test steps:**

    * open a catalog selecting nothing, and trigger the moves anyway
    * verify nothing was written
    """
    del served
    dock.catalog.open_rehuco(REHUCO_PATH)

    for action in dock.roots.move_root_actions:
        action.trigger()

    saves.assert_not_called()


@mark.usefixtures("served")
def test_the_root_editors_show_for_a_root_row_only(qtbot: QtBot, dock: CatalogDocks, folders: Path) -> None:
    """The details pane edits a root, in its edit mode, when the root itself is current: the name shows with its value
    beside the detected storage, and both are hidden for a folder, a file and no row (#578).

    **Test steps:**

    * open a catalog, turn the edit mode on, and read the editors with no row current
    * select the second root, then a folder of the first
    * verify the editors are hidden, shown with the root's label and storage, and hidden again
    """
    del folders
    dock.catalog.open_rehuco(REHUCO_PATH)
    dock.roots.show()
    dock.roots.edit_root_action.setChecked(True)
    assert not dock.roots.root_name_edit.isVisibleTo(dock.roots)
    assert not dock.roots.root_storage_value.isVisibleTo(dock.roots)

    select_root(dock, 1)
    assert dock.roots.root_name_edit.isVisibleTo(dock.roots)
    assert dock.roots.root_name_edit.text() == "packs"
    assert dock.roots.root_name_edit.isEnabled()
    assert dock.roots.root_storage_value.text() == ROOT_STORAGE_LABELS[RootStorage.LOCAL]

    open_root_folder(qtbot, dock, "alpha", "sub")
    assert not dock.roots.root_name_edit.isVisibleTo(dock.roots)
    assert not dock.roots.root_storage_value.isVisibleTo(dock.roots)


@mark.usefixtures("served")
def test_filling_the_card_never_saves(dock: CatalogDocks, saves: MagicMock) -> None:
    """Moving about the view only shows roots on the card; an edit is what saves.

    **Test steps:**

    * open a catalog and select each root in turn
    * verify nothing was written
    """
    dock.catalog.open_rehuco(REHUCO_PATH)

    select_root(dock, 0)
    select_root(dock, 1)

    saves.assert_not_called()


@mark.usefixtures("served")
def test_renaming_on_the_card_saves_the_label_and_updates_the_row(
    dock: CatalogDocks, saves: MagicMock, on_disk: dict[Path, str], catalog: Mock
) -> None:
    """A new name is the root's label in its root file (#577), the cache and the view; the ``.rehuco`` and the
    folder are untouched and the row stays current.

    **Test steps:**

    * select the second root, type a name into the card and finish editing
    * verify the label saved in the root's file and no ``.rehuco`` written, the shown labels, the labels the cache
      was reconciled to and the current row
    """
    dock.catalog.open_rehuco(REHUCO_PATH)
    select_root(dock, 1)

    dock.roots.root_name_edit.setText("  Packs & Co  ")
    dock.roots.root_name_edit.editingFinished.emit()

    assert written_root_files(on_disk)[ROOT_IDS[1]]["label"] == "Packs & Co"
    saves.assert_not_called()
    assert shown_labels(dock) == ["tutorials", "Packs & Co"]
    assert [root.label for root in catalog.reconcile.call_args.args[0]] == ["tutorials", "Packs & Co"]
    assert dock.roots.roots_view.currentIndex().row() == 1
    assert dock.roots.root_name_edit.text() == "Packs & Co"


@mark.usefixtures("served")
@mark.parametrize("typed", ["tutorials", "TUTORIALS"])
def test_a_name_another_root_has_is_refused_and_reverted(
    mocker: MockerFixture, dock: CatalogDocks, saves: MagicMock, typed: str
) -> None:
    """The file's own refusal reaches the person, nothing is written, and the field goes back to the label.

    **Test steps:**

    * select the second root and type another root's label, in another case
    * verify a warning, no write, the old label shown in the field and in the view
    """
    warning = mocker.patch("rehuco_agent.rehuco.roots_panel.QMessageBox.warning")
    dock.catalog.open_rehuco(REHUCO_PATH)
    select_root(dock, 1)

    dock.roots.root_name_edit.setText(typed)
    dock.roots.root_name_edit.editingFinished.emit()

    warning.assert_called_once()
    saves.assert_not_called()
    assert dock.roots.root_name_edit.text() == "packs"
    assert shown_labels(dock) == ["tutorials", "packs"]


@mark.usefixtures("served")
def test_leaving_the_name_as_it_was_writes_nothing(mocker: MockerFixture, dock: CatalogDocks, saves: MagicMock) -> None:
    """Finishing an edit that changed nothing is not an edit.

    **Test steps:**

    * select a root and finish editing its name untouched
    * verify nothing was written and no warning shown
    """
    warning = mocker.patch("rehuco_agent.rehuco.roots_panel.QMessageBox.warning")
    dock.catalog.open_rehuco(REHUCO_PATH)
    select_root(dock, 0)

    dock.roots.root_name_edit.editingFinished.emit()

    saves.assert_not_called()
    warning.assert_not_called()


@mark.usefixtures("served")
def test_a_card_edit_whose_save_fails_is_undone_on_screen(
    mocker: MockerFixture, dock: CatalogDocks, saves: MagicMock
) -> None:
    """The file is read back, so the card and the view show what is on disk.

    **Test steps:**

    * select a root and rename it while every write fails -- the root file's, where the label is, first
    * verify a warning, and the old label in the view and on the card
    """
    mocker.patch("rehuco_agent.rehuco.roots_panel.QMessageBox.warning")
    mocker.patch("rehuco_core.rehuroot_file.atomic_write_text", side_effect=PermissionError("read-only folder"))
    saves.side_effect = PermissionError("read-only folder")
    dock.catalog.open_rehuco(REHUCO_PATH)
    select_root(dock, 0)

    dock.roots.root_name_edit.setText("renamed")
    dock.roots.root_name_edit.editingFinished.emit()

    assert shown_labels(dock) == ["tutorials", "packs"]
    assert dock.roots.root_name_edit.text() == "tutorials"


@mark.usefixtures("served")
def test_adding_a_root_saves_its_location_and_makes_it_current(
    qtbot: QtBot, mocker: MockerFixture, dock: CatalogDocks, saves: MagicMock
) -> None:
    """The file holds the folder's location, not its path; the new root is the one selected, and shown with the
    storage this machine detected for it.

    **Test steps:**

    * answer the Add Root question with a folder
    * verify the saved location, the third row, and that it is current and on the card with a storage line
    """
    answer_add_root(mocker, dock, "/fake/refs")
    dock.catalog.open_rehuco(REHUCO_PATH)

    add_root(qtbot, dock)

    assert written_locations(saves)[2] == location_at("/fake/refs")
    assert all("path" not in root and "storage" not in root for root in written_root_contents(saves))
    assert dock.roots.roots_view.currentIndex().row() == 2
    assert dock.roots.root_name_edit.text() == "refs"
    assert dock.roots.root_storage_value.text() in ROOT_STORAGE_LABELS.values()


@mark.usefixtures("served", "saves")
def test_declining_the_removal_keeps_the_root(
    mocker: MockerFixture, dock: CatalogDocks, queue: TaskQueue, on_disk: dict[Path, str]
) -> None:
    """Remove asks first, and a no leaves the file, the view and the queue alone.

    **Test steps:**

    * select a root and remove it, answering no
    * verify the question named the root, nothing was written or queued, and both roots remain
    """
    confirm = mocker.patch.object(dock.roots, "confirm_remove_root", return_value=False)
    saved = mock_rehuco_writes(mocker, on_disk)
    dock.catalog.open_rehuco(REHUCO_PATH)
    select_root(dock, 0)

    dock.roots.remove_root_action.trigger()

    confirm.assert_called_once()
    asked = confirm.call_args.args
    assert asked[0].label == "tutorials"
    saved.assert_not_called()
    assert not queue.jobs()
    assert shown_labels(dock) == ["tutorials", "packs"]


@mark.usefixtures("served", "saves")
def test_the_removal_question_is_told_how_many_cached_entries_go(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, queue: TaskQueue
) -> None:
    """The count the confirmation states is the root's rows in the cache.

    **Test steps:**

    * scan a record into the first root, select it and remove it
    * verify the question was asked with the root and a count of one
    """
    scan_finding(mocker, {TUTORIALS: (tutorial_record(),)})
    dock.catalog.open_rehuco(REHUCO_PATH)
    dock.roots.scan_action.trigger()
    qtbot.waitUntil(lambda: first_browser(dock).model.rowCount() == 1, timeout=WAIT_TIMEOUT_MS)
    wait_for_jobs(qtbot, queue)
    select_root(dock, 0)

    dock.roots.remove_root_action.trigger()

    confirm: Any = dock.roots.confirm_remove_root
    assert confirm.call_args.args[1] == 1
    wait_for_jobs(qtbot, queue)


@mark.parametrize(
    ("cached", "stated"),
    [param(0, "0 cached entries are"), param(1, "1 cached entry is"), param(12, "12 cached entries are")],
)
def test_the_removal_question_says_what_goes_and_what_stays(
    mocker: MockerFixture, dock: CatalogDocks, cached: int, stated: str
) -> None:
    """The wording: the files stay on disk, where; the cached entries go, how many; and the answer is Yes only for Yes.

    **Test steps:**

    * ask the real question with the box patched to answer Yes, then No
    * verify the text names the root and its folder and counts the entries, and the answers map to booleans
    """
    root = mapped_root(TUTORIALS, "tutorials", root_id=UUID(ROOT_IDS[0]))
    box = mocker.patch(
        "rehuco_agent.rehuco.roots_panel.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes
    )

    assert RootsPanel.confirm_remove_root(dock.roots, root, cached) is True

    text = box.call_args.args[2]
    assert "tutorials" in text
    assert str(TUTORIALS) in text
    assert "stay where they are" in text
    assert stated in text
    box.return_value = QMessageBox.StandardButton.No
    assert RootsPanel.confirm_remove_root(dock.roots, root, cached) is False


@mark.usefixtures("served")
def test_the_real_add_roots_question_returns_what_the_dialog_would_add(
    mocker: MockerFixture, dock: CatalogDocks
) -> None:
    """The dock opens its dialog over the open file and answers what OK adds; a canceled dialog, or no file open,
    answers nothing.

    **Test steps:**

    * ask with no file open; open one, then ask with the dialog accepted holding one line, then canceled
    * verify nothing, the line, and nothing
    """
    assert dock.roots.ask_roots_to_add() is None
    dock.catalog.open_rehuco(REHUCO_PATH)
    line = folder_candidate(dock, "/fake/refs")
    mocker.patch.object(AddRootsDialog, "candidates", new=(line,))
    mocker.patch.object(AddRootsDialog, "exec", return_value=QDialog.DialogCode.Accepted)
    assert dock.roots.ask_roots_to_add() == (line,)

    mocker.patch.object(AddRootsDialog, "exec", return_value=QDialog.DialogCode.Rejected)
    assert dock.roots.ask_roots_to_add() is None


@mark.usefixtures("served")
def test_the_folder_filter_sets_the_current_browsers_folder_token(
    qtbot: QtBot, dock: CatalogDocks, folders: Path
) -> None:
    """*Show only rehu in this folder* filters the current browser on ``folder:<label>/<relative path>`` -- a root
    by its label, a nested folder with its path, and a name with a space quoted -- keeping the rest of the line.

    **Test steps:**

    * type free text on the browser, then trigger the filter on the first root, on ``alpha/sub`` and on ``my folder``
    * verify the line each time
    """
    del folders
    dock.catalog.open_rehuco(REHUCO_PATH)
    browser = first_browser(dock)
    browser.set_filter_text("intro")

    select_root(dock, 0)
    dock.roots.filter_folder_action.trigger()
    assert browser.filter_text == "intro folder:tutorials"

    open_root_folder(qtbot, dock, "alpha", "sub")
    dock.roots.filter_folder_action.trigger()
    assert browser.filter_text == "intro folder:tutorials/alpha/sub"

    open_root_folder(qtbot, dock, "my folder")
    dock.roots.filter_folder_action.trigger()
    assert browser.filter_text == 'intro folder:"tutorials/my folder"'


@mark.usefixtures("served")
def test_the_folder_filter_does_nothing_on_a_file_or_with_no_row(
    qtbot: QtBot, dock: CatalogDocks, folders: Path
) -> None:
    """Only a root or a folder names a folder.

    **Test steps:**

    * trigger the filter with no current row, then with a file current
    * verify the browser's filter is untouched
    """
    del folders
    dock.catalog.open_rehuco(REHUCO_PATH)
    browser = first_browser(dock)

    dock.roots.filter_folder_action.trigger()
    open_root_folder(qtbot, dock, "alpha", "note.txt")
    dock.roots.filter_folder_action.trigger()

    assert browser.filter_text == ""


def add_files_to_a_folder(folders: Path) -> None:
    """Give two folders what the Open and Create tests need, before any of them is opened.

    ``my folder`` holds a rehu record, a video with no rehu of its own (``y.mp4``) and one with (``w.mp4``,
    ``w.rehu``); ``alpha`` gets an ``info.rehu``, so it has an associated rehu and ``my folder`` has none.

    :param folders: the first root's folder.
    """
    inside = folders / "my folder"
    (inside / "x.rehu").write_text("{}", encoding="utf-8")
    (inside / "y.mp4").write_bytes(b"y")
    (inside / "w.mp4").write_bytes(b"w")
    (inside / "w.rehu").write_text("{}", encoding="utf-8")
    (folders / "alpha" / "info.rehu").write_text("{}", encoding="utf-8")


def without_separators(actions: list[QAction]) -> list[QAction]:
    """A menu's entries, the separators left out.

    :param actions: the menu's actions.
    :returns: the others, in order.
    """
    return [action for action in actions if not action.isSeparator()]


@mark.usefixtures("served")
def test_the_context_menu_of_each_kind_of_row(qtbot: QtBot, dock: CatalogDocks, folders: Path) -> None:
    """A root offers Remove, the moves, the filter and the file manager. A folder offers **Open associated rehu** if
    it has one and **Create a rehu** if nothing manages it, then the filter and the file manager; a rehu record Open
    and the file manager; any other file Open and then Open associated rehu or Create likewise, then the file manager.
    What manages a row (#469) ends the list under a separator with the checksum verb for it. The default -- bold, what
    a double-click runs -- is Open in every case, and a folder with no rehu has none.

    **Test steps:**

    * ask for the actions of a root row, a folder with and one without a rehu, a record, a video with and one
      without a rehu, and no row
    * verify each list, which action is bold after each, and what Create is called
    """
    add_files_to_a_folder(folders)
    dock.catalog.open_rehuco(REHUCO_PATH)
    alpha = open_root_folder(qtbot, dock, "alpha")
    no_rehu = open_root_folder(qtbot, dock, "my folder")
    record = open_root_folder(qtbot, dock, "my folder", "x.rehu")
    bare = open_root_folder(qtbot, dock, "my folder", "y.mp4")
    paired = open_root_folder(qtbot, dock, "my folder", "w.mp4")
    row_actions = (
        dock.roots.open_record_action,
        dock.roots.open_file_action,
        dock.roots.open_companion_action,
        dock.roots.create_companion_action,
        dock.roots.filter_folder_action,
        dock.roots.open_explorer_action,
    )

    def bold() -> list[bool]:
        return [action.font().bold() for action in row_actions]

    assert dock.roots.roots_context_actions(dock.roots.roots_model.index(0, 0))[0] is dock.roots.filter_folder_action
    assert not any(bold())
    assert without_separators(dock.roots.roots_context_actions(alpha)) == [
        dock.roots.open_companion_action,
        dock.roots.filter_folder_action,
        dock.roots.open_explorer_action,
        dock.roots.copy_path_action,
        dock.roots.refresh_roots_action,
        dock.roots.generate_record_action,
    ]
    assert bold() == [False, False, True, False, False, False]
    assert without_separators(dock.roots.roots_context_actions(no_rehu)) == [
        dock.roots.create_companion_action,
        dock.roots.filter_folder_action,
        dock.roots.open_explorer_action,
        dock.roots.copy_path_action,
        dock.roots.refresh_roots_action,
    ]
    assert dock.roots.create_companion_action.text() == "Create a rehu for this folder"
    assert not any(bold())
    assert without_separators(dock.roots.roots_context_actions(record)) == [
        dock.roots.open_record_action,
        dock.roots.open_explorer_action,
        dock.roots.copy_path_action,
        dock.roots.refresh_roots_action,
        dock.roots.generate_record_action,
    ]
    assert dock.roots.generate_record_action.text() == "Generate checksums for all x.* files"
    assert bold() == [True, False, False, False, False, False]
    assert dock.roots.roots_context_actions(bare) == [
        dock.roots.open_file_action,
        dock.roots.create_companion_action,
        dock.roots.open_explorer_action,
        dock.roots.copy_path_action,
        dock.roots.refresh_roots_action,
    ]
    assert dock.roots.create_companion_action.text() == "Create a rehu for this file"
    assert bold() == [False, True, False, False, False, False]
    assert without_separators(dock.roots.roots_context_actions(paired)) == [
        dock.roots.open_file_action,
        dock.roots.open_companion_action,
        dock.roots.open_explorer_action,
        dock.roots.copy_path_action,
        dock.roots.refresh_roots_action,
        dock.roots.generate_record_action,
    ]
    assert bold() == [False, True, False, False, False, False]
    assert not dock.roots.roots_context_actions(QModelIndex())


@mark.usefixtures("served", "clipboard")
def test_copy_path_puts_the_rows_full_path_on_the_clipboard_in_quotes(
    qtbot: QtBot, dock: CatalogDocks, folders: Path
) -> None:
    """*Copy path* writes the current row's full path in double quotes, as a browser's *Copy paths* does (#759, #646).

    **Test steps:**

    * select a root, then a folder in it, and trigger Copy path each time
    * verify the clipboard holds the row's path in double quotes, replaced by the second
    * clear the current row and trigger it again
    * verify a row with no path leaves the clipboard as it was
    """
    add_files_to_a_folder(folders)
    dock.catalog.open_rehuco(REHUCO_PATH)
    dock.roots.show()
    board = QGuiApplication.clipboard()

    select_root(dock, 0)
    root_path = dock.roots.roots_model.path_of(dock.roots.roots_view.currentIndex())
    dock.roots.copy_path_action.trigger()
    assert root_path is not None
    assert board.text() == f'"{root_path}"'

    folder = open_root_folder(qtbot, dock, "my folder")
    dock.roots.copy_path_action.trigger()
    assert board.text() == f'"{dock.roots.roots_model.path_of(folder)}"'
    assert board.text() != f'"{root_path}"'

    held = board.text()
    dock.roots.roots_view.setCurrentIndex(QModelIndex())
    dock.roots.copy_path_action.trigger()
    assert board.text() == held


@mark.usefixtures("served")
def test_double_clicking_runs_the_rows_default_action_and_never_creates(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, folders: Path
) -> None:
    """A record opens in Documents, a folder opens its rehu there when it has one, any other file opens with the
    application the system associates with it; a root, and a folder with no rehu, only navigate -- a rehu is never
    created by a double-click.

    **Test steps:**

    * double-click a root, a folder with no rehu, a record, a folder with one and a video in turn, watching the
      requests
    * verify each asked for what it should, and the folder with no rehu and the root for nothing
    """
    add_files_to_a_folder(folders)
    dock.catalog.open_rehuco(REHUCO_PATH)
    opener = mocker.patch("rehuco_agent.rehuco.roots_panel.QDesktopServices.openUrl")
    alpha = open_root_folder(qtbot, dock, "alpha")
    no_rehu = open_root_folder(qtbot, dock, "my folder")
    record = open_root_folder(qtbot, dock, "my folder", "x.rehu")
    video = open_root_folder(qtbot, dock, "my folder", "y.mp4")
    records: list[object] = []
    folders_asked: list[object] = []
    files_asked: list[object] = []
    dock.roots.open_requested.connect(records.append)
    dock.roots.open_folder_requested.connect(folders_asked.append)
    dock.roots.open_companion_requested.connect(files_asked.append)

    for ignored in (dock.roots.roots_model.index(0, 0), no_rehu):
        dock.roots.roots_view.doubleClicked.emit(ignored)
    assert not records and not folders_asked and not files_asked
    opener.assert_not_called()

    dock.roots.roots_view.doubleClicked.emit(record)
    assert records == [folders / "my folder" / "x.rehu"]
    dock.roots.roots_view.doubleClicked.emit(alpha)
    assert folders_asked == [folders / "alpha"]
    dock.roots.roots_view.doubleClicked.emit(video)
    opener.assert_called_once_with(QUrl.fromLocalFile(str(folders / "my folder" / "y.mp4")))
    assert len(records) == 1 and not files_asked


@mark.usefixtures("served")
def test_open_acts_on_the_current_row_by_what_it_is(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, folders: Path
) -> None:
    """Open on a record opens it in Documents and does nothing for a file that is not one; Open on a file runs the
    system's application.

    **Test steps:**

    * trigger Open (record) with a record current, then with a video current, then Open (file) with the video current
    * verify one Documents request, for the record, and one system open, for the video
    """
    add_files_to_a_folder(folders)
    dock.catalog.open_rehuco(REHUCO_PATH)
    opener = mocker.patch("rehuco_agent.rehuco.roots_panel.QDesktopServices.openUrl")
    open_root_folder(qtbot, dock, "my folder", "x.rehu")
    asked: list[object] = []
    dock.roots.open_requested.connect(asked.append)

    dock.roots.open_record_action.trigger()
    open_root_folder(qtbot, dock, "my folder", "y.mp4")
    dock.roots.open_record_action.trigger()
    opener.assert_not_called()
    dock.roots.open_file_action.trigger()

    assert asked == [folders / "my folder" / "x.rehu"]
    opener.assert_called_once_with(QUrl.fromLocalFile(str(folders / "my folder" / "y.mp4")))


@mark.usefixtures("served")
def test_opening_and_creating_an_associated_rehu_ask_by_what_the_row_is(
    qtbot: QtBot, dock: CatalogDocks, folders: Path
) -> None:
    """A folder's is its ``info.rehu``, a file's the one named like it; the window opens or starts either, so Open
    and Create send the same request and differ only in which the menu offers.

    **Test steps:**

    * trigger Open and Create with no row, with folders and with files current
    * verify nothing for no row, and the folder request and the file request otherwise
    """
    add_files_to_a_folder(folders)
    dock.catalog.open_rehuco(REHUCO_PATH)
    for_folders: list[object] = []
    for_files: list[object] = []
    dock.roots.open_folder_requested.connect(for_folders.append)
    dock.roots.open_companion_requested.connect(for_files.append)
    dock.roots.create_companion_action.trigger()
    dock.roots.open_companion_action.trigger()
    assert not for_folders and not for_files

    open_root_folder(qtbot, dock, "my folder")
    dock.roots.create_companion_action.trigger()
    open_root_folder(qtbot, dock, "alpha")
    dock.roots.open_companion_action.trigger()
    open_root_folder(qtbot, dock, "my folder", "y.mp4")
    dock.roots.create_companion_action.trigger()
    open_root_folder(qtbot, dock, "my folder", "w.mp4")
    dock.roots.open_companion_action.trigger()

    assert for_folders == [folders / "my folder", folders / "alpha"]
    assert for_files == [folders / "my folder" / "y.mp4", folders / "my folder" / "w.mp4"]


@mark.usefixtures("served")
# one walk over every kind of row, each step reading what the last one left, is the test
# pylint: disable-next=too-many-locals
def test_the_details_pane_follows_the_current_row_and_has_a_button_for_each_menu_entry(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, folders: Path
) -> None:
    """The pane beside the columns names the current row and offers a button for the common and the harmless of its
    context menu, in order, the default in bold (#469); clicking one does what the entry does. Create, the filter and
    Remove Root are never buttons.

    **Test steps:**

    * select a root, a folder with no rehu, a folder with one, a record and a video in turn
    * verify the buttons' actions, which one is bold, and what clicking the default asks for
    """
    add_files_to_a_folder(folders)
    dock.catalog.open_rehuco(REHUCO_PATH)
    dock.roots.show()
    opener = mocker.patch("rehuco_agent.rehuco.roots_panel.QDesktopServices.openUrl")
    reveal = mocker.patch("rehuco_agent.rehuco.roots_panel.reveal_in_file_browser")
    preview = dock.roots.findChild(RootsPreview)
    assert preview is not None
    name = preview.findChild(QLabel, "name_label")
    assert name is not None
    folder_requests: list[object] = []
    record_requests: list[object] = []
    dock.roots.open_folder_requested.connect(folder_requests.append)
    dock.roots.open_requested.connect(record_requests.append)

    def shown() -> list[tuple[QAction | None, bool]]:
        return [(button.defaultAction(), button.font().bold()) for button in preview.buttons]

    select_root(dock, 0)
    assert [action for action, _bold in shown() if action is not None and not action.isSeparator()] == [
        dock.roots.open_explorer_action,
    ]
    assert not any(bold for _action, bold in shown())

    open_root_folder(qtbot, dock, "my folder")
    assert preview.title == "my folder"
    assert shown() == [(dock.roots.open_explorer_action, False)]

    open_root_folder(qtbot, dock, "alpha")
    assert shown()[0] == (dock.roots.open_companion_action, True)
    open_rehu, explorer, generate = preview.buttons
    assert generate.defaultAction() is dock.roots.generate_record_action
    open_rehu.click()
    assert folder_requests == [folders / "alpha"]
    reveal.reset_mock()
    explorer.click()
    reveal.assert_called_once_with(folders / "alpha")

    open_root_folder(qtbot, dock, "my folder", "x.rehu")
    assert shown() == [
        (dock.roots.open_record_action, True),
        (dock.roots.open_explorer_action, False),
        (dock.roots.generate_record_action, False),
    ]
    open_record, *_others = preview.buttons
    open_record.click()
    assert record_requests == [folders / "my folder" / "x.rehu"]

    open_root_folder(qtbot, dock, "my folder", "y.mp4")
    assert shown() == [(dock.roots.open_file_action, True), (dock.roots.open_explorer_action, False)]
    open_external, _explorer = preview.buttons
    opener.reset_mock()
    open_external.click()
    opener.assert_called_once_with(QUrl.fromLocalFile(str(folders / "my folder" / "y.mp4")))


@mark.usefixtures("served")
def test_the_details_pane_sits_beside_the_columns_in_a_splitter(dock: CatalogDocks) -> None:
    """The view and the pane share a splitter, the columns first.

    **Test steps:**

    * open a catalog and find the panel's splitter
    * verify it holds the view and then the pane, and that neither can be collapsed away
    """
    dock.catalog.open_rehuco(REHUCO_PATH)

    splitter = dock.roots.findChild(QSplitter, "roots_splitter")
    assert splitter is not None
    assert splitter.widget(0) is dock.roots.roots_view
    assert isinstance(splitter.widget(1), RootsPreview)
    assert not splitter.childrenCollapsible()


@mark.usefixtures("served")
def test_refresh_lists_a_deleted_folder_away_and_falls_back_to_its_parent(
    qtbot: QtBot, dock: CatalogDocks, folders: Path
) -> None:
    """F5 re-lists the open columns: a folder deleted outside the app disappears in place, and the selection falls
    back to the nearest folder that survives -- not to a neighbor of the one that went.

    **Test steps:**

    * select ``alpha/sub``, delete it on disk and trigger Refresh
    * verify it left ``alpha``, ``alpha`` is current rather than the note beside it, and nothing was reset
    """
    dock.catalog.open_rehuco(REHUCO_PATH)
    open_root_folder(qtbot, dock, "alpha", "sub")
    resets: list[int] = []
    dock.roots.roots_model.modelReset.connect(lambda: resets.append(1))
    os.rmdir(folders / "alpha" / "sub")

    dock.roots.refresh_roots_action.trigger()

    qtbot.waitUntil(
        lambda: dock.roots.roots_model.key(dock.roots.roots_view.currentIndex()) == (UUID(ROOT_IDS[0]), ("alpha",)),
        timeout=WAIT_TIMEOUT_MS,
    )
    alpha = dock.roots.roots_model.index_for(UUID(ROOT_IDS[0]), ("alpha",))
    assert [
        dock.roots.roots_model.index(row, 0, alpha).data() for row in range(dock.roots.roots_model.rowCount(alpha))
    ] == ["note.txt"]
    assert not resets


@mark.usefixtures("served")
def test_refresh_with_no_current_row_lists_every_root_again(qtbot: QtBot, dock: CatalogDocks, folders: Path) -> None:
    """With nothing selected the open column is the roots, so each is listed again.

    **Test steps:**

    * add a folder on disk under the first root and trigger Refresh with no current row
    * verify the root lists it
    """
    dock.catalog.open_rehuco(REHUCO_PATH)
    root = dock.roots.roots_model.index(0, 0)
    wait_for_root_listing(qtbot, dock, root)
    os.makedirs(folders / "added")

    dock.roots.refresh_roots_action.trigger()

    qtbot.waitUntil(
        lambda: (
            "added"
            in [
                dock.roots.roots_model.index(row, 0, root).data()
                for row in range(dock.roots.roots_model.rowCount(root))
            ]
        ),
        timeout=WAIT_TIMEOUT_MS,
    )


def test_refresh_is_on_the_roots_title_bar_and_bound_to_f5(dock: CatalogDocks, served: Any) -> None:
    """The refresh action carries F5 and works from any column of the view, and it is the one title bar action the
    Root Catalog dock shows -- Scan and the root edits stay in the menu (#461).

    **Test steps:**

    * read the refresh action's shortcut, its context, the panel's title bar actions and its own actions
    * verify F5, children of the panel, Refresh alone on the title bar, and that the panel carries it
    """
    del served

    assert dock.roots.refresh_roots_action.shortcut().toString() == "F5"
    assert dock.roots.refresh_roots_action.shortcutContext() == Qt.ShortcutContext.WidgetWithChildrenShortcut
    assert dock.roots.title_bar_actions == [dock.roots.refresh_roots_action]
    assert dock.roots.refresh_roots_action in dock.roots.actions()


@fixture(name="listening")
# pylint: disable-next=too-many-arguments,too-many-positional-arguments
def fixture_listening(
    qtbot: QtBot,
    queue: TaskQueue,
    catalog: Mock,
    served: dict[str, Any],
    folders: Path,
    delete_at_teardown: DeleteAtTeardown,
) -> Generator[tuple[CatalogDocks, ResourceEvents, Path]]:
    """A dock over real folders that follows an announcer, with the catalog open.

    :param qtbot: pytest-qt fixture.
    :param queue: the queue its jobs run on.
    :param catalog: the mock catalog.
    :param served: the served ``.rehuco``.
    :param folders: the first root's folder.
    :param delete_at_teardown: deletes the `ResourceEvents` when the test ends.
    :yields: the dock, its events and the first root's folder.
    """
    del served
    events = delete_at_teardown(ResourceEvents())
    dock = build_docks(qtbot, queue, events, catalog=catalog)
    dock.catalog.open_rehuco(REHUCO_PATH)
    yield dock, events, folders
    dock.detach()  # a test may have detached it already: that does no harm


def test_an_announced_rename_renames_the_row_in_place(
    qtbot: QtBot, listening: tuple[CatalogDocks, ResourceEvents, Path]
) -> None:
    """A rename the app carries out changes the row of a loaded folder without a reset, and its subtree follows.

    **Test steps:**

    * load ``alpha`` and its ``sub``, rename ``alpha`` on disk and announce the rename
    * verify the row has the new name, ``sub`` is still loaded under it, and the model was not reset
    """
    dock, events, folder = listening
    open_root_folder(qtbot, dock, "alpha", "sub")
    resets: list[int] = []
    dock.roots.roots_model.modelReset.connect(lambda: resets.append(1))
    os.rename(folder / "alpha", folder / "omega")

    events.announce_moved(Relocation(((folder / "alpha", folder / "omega"),)))

    root_id = UUID(ROOT_IDS[0])
    assert (
        dock.roots.roots_model.path_of(dock.roots.roots_model.index_for(root_id, ("omega", "sub")))
        == folder / "omega" / "sub"
    )
    assert not resets


def test_a_reported_folder_change_lists_a_loaded_folder_again(
    qtbot: QtBot, listening: tuple[CatalogDocks, ResourceEvents, Path]
) -> None:
    """A folder whose listing changed is read again if the view has it loaded.

    **Test steps:**

    * load ``alpha``, add a file to it on disk and publish the folder changed, as its notifier does
    * verify the file appears
    """
    dock, events, folder = listening
    alpha = open_root_folder(qtbot, dock, "alpha")
    (folder / "alpha" / "added.txt").write_text("a", encoding="utf-8")

    events.changes.publish(FolderChanged(ResourceKey(folder / "alpha")))

    qtbot.waitUntil(
        lambda: (
            "added.txt"
            in [
                dock.roots.roots_model.index(row, 0, alpha).data()
                for row in range(dock.roots.roots_model.rowCount(alpha))
            ]
        ),
        timeout=WAIT_TIMEOUT_MS,
    )


def test_a_detached_dock_stops_following_folder_changes(
    qtbot: QtBot, listening: tuple[CatalogDocks, ResourceEvents, Path]
) -> None:
    """After detach nothing is connected to the announcer any more, so a late announcement is harmless.

    **Test steps:**

    * detach the dock and publish a folder change
    * verify nothing failed
    """
    dock, events, folder = listening
    dock.detach()

    events.changes.publish(FolderChanged(ResourceKey(folder / "alpha")))
    qtbot.wait(20)

    assert dock.catalog.rehuco_path is None


# endregion


# region Dragging roots


@mark.usefixtures("served")
def test_dropping_a_root_reorders_the_file_saves_it_and_keeps_it_current(
    qtbot: QtBot, dock: CatalogDocks, saves: MagicMock
) -> None:
    """A root dragged by its grip to another place is moved in the file at once, as the move buttons do, and stays the
    one selected.

    **Test steps:**

    * open a catalog and drop the second root before the first
    * verify the saved order, the shown order and that the dropped root is current
    """
    dock.catalog.open_rehuco(REHUCO_PATH)
    model = dock.roots.roots_model
    assert model.flags(model.index(1, 0)) & Qt.ItemFlag.ItemIsDragEnabled

    model.dropMimeData(model.mimeData([model.index(1, 0)]), Qt.DropAction.MoveAction, 0, 0, QModelIndex())

    qtbot.waitUntil(lambda: saves.call_count == 1, timeout=WAIT_TIMEOUT_MS)
    assert written_roots(saves) == ["packs", "tutorials"]
    assert shown_labels(dock) == ["packs", "tutorials"]
    assert getattr(dock.roots.roots_model.root_at(dock.roots.roots_view.currentIndex()), "label", "") == "packs"


@mark.usefixtures("served")
def test_a_read_only_file_takes_no_drag_and_no_drop(dock: CatalogDocks, served: Any, saves: MagicMock) -> None:
    """The grip is for a catalog that can be saved: a newer file shows none, and a drop is refused.

    **Test steps:**

    * open a newer file and read the drag flag of a root
    * try to drop a root
    * verify no drag flag, a refused drop and nothing written
    """
    served["format_version"] = 99
    dock.catalog.open_rehuco(REHUCO_PATH)
    model = dock.roots.roots_model

    assert not model.flags(model.index(1, 0)) & Qt.ItemFlag.ItemIsDragEnabled
    taken = model.dropMimeData(model.mimeData([model.index(1, 0)]), Qt.DropAction.MoveAction, 0, 0, QModelIndex())

    assert not taken
    saves.assert_not_called()


@mark.usefixtures("served")
def test_a_drop_for_a_root_that_is_not_in_the_file_changes_nothing(dock: CatalogDocks, saves: MagicMock) -> None:
    """The slot behind the drop refuses a root it cannot find, and a catalog it cannot write.

    **Test steps:**

    * call the slot with a root id the file does not have
    * verify nothing was written
    """
    dock.catalog.open_rehuco(REHUCO_PATH)

    dock.roots._RootsPanel__on_root_dropped(uuid4(), 0)  # type: ignore[attr-defined]  # pylint: disable=protected-access

    saves.assert_not_called()
    assert shown_labels(dock) == ["tutorials", "packs"]


# endregion


# region Verifying a checksum file


def add_checksum_files(folders: Path) -> None:
    """Put a checksum record beside a rehu record in ``alpha``, and a lone one in ``my folder``.

    :param folders: the first root's folder.
    """
    (folders / "alpha" / "info.rehu").write_text("{}", encoding="utf-8")
    (folders / "alpha" / "info.checksum").write_text("{}", encoding="utf-8")
    (folders / "my folder" / "lonely.checksum").write_text("{}", encoding="utf-8")


@mark.usefixtures("served")
def test_a_checksum_file_offers_verify_and_it_needs_its_rehu(qtbot: QtBot, dock: CatalogDocks, folders: Path) -> None:
    """The menu of a checksum file holds its associated rehu and Open in file explorer, then under a separator Verify
    old checksums, its default, and Verify checksums; both verifies are on only when the ``.rehu`` it records is
    beside it (#457, #469).

    **Test steps:**

    * ask for the actions of a checksum file with its rehu beside it, and of one without
    * verify the order, and that Verify is enabled for the first and disabled, with its own tooltip, for the second
    """
    add_checksum_files(folders)
    dock.catalog.open_rehuco(REHUCO_PATH)
    paired = open_root_folder(qtbot, dock, "alpha", "info.checksum")
    lonely = open_root_folder(qtbot, dock, "my folder", "lonely.checksum")

    with_rehu = dock.roots.roots_context_actions(paired)
    assert without_separators(with_rehu) == [
        dock.roots.open_companion_action,
        dock.roots.open_explorer_action,
        dock.roots.copy_path_action,
        dock.roots.refresh_roots_action,
        dock.roots.verify_old_checksums_action,
        dock.roots.verify_checksums_action,
    ]
    assert with_rehu[4].isSeparator()
    assert dock.roots.verify_old_checksums_action.isEnabled()
    assert dock.roots.verify_checksums_action.isEnabled()
    enabled_tip = dock.roots.verify_checksums_action.toolTip()

    without = dock.roots.roots_context_actions(lonely)
    assert without_separators(without) == [
        dock.roots.create_companion_action,
        dock.roots.open_explorer_action,
        dock.roots.copy_path_action,
        dock.roots.refresh_roots_action,
        dock.roots.verify_old_checksums_action,
        dock.roots.verify_checksums_action,
    ]
    assert not dock.roots.verify_old_checksums_action.isEnabled()
    assert not dock.roots.verify_checksums_action.isEnabled()
    assert dock.roots.verify_checksums_action.toolTip() != enabled_tip


@mark.usefixtures("served")
def test_verifying_a_checksum_file_queues_a_verify_of_its_resource(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, queue: TaskQueue, folders: Path
) -> None:
    """Verify queues the job the Checksums dock queues, for the ``.rehu`` that shares the file's name, and does nothing
    for a checksum file with no rehu beside it.

    **Test steps:**

    * trigger Verify on a lone checksum file, then on one with its rehu
    * verify nothing queued, then one verify job whose resource is that rehu
    """
    add_checksum_files(folders)
    dock.catalog.open_rehuco(REHUCO_PATH)
    enqueue = mocker.patch.object(queue, "enqueue")
    open_root_folder(qtbot, dock, "my folder", "lonely.checksum")
    dock.roots.roots_context_actions(
        dock.roots.roots_model.index_for(UUID(ROOT_IDS[0]), ("my folder", "lonely.checksum"))
    )

    dock.roots.verify_checksums_action.trigger()
    enqueue.assert_not_called()

    paired = open_root_folder(qtbot, dock, "alpha", "info.checksum")
    dock.roots.roots_context_actions(paired)
    dock.roots.verify_checksums_action.trigger()

    enqueue.assert_called_once()
    (job,) = enqueue.call_args.args
    assert isinstance(job, VerifyChecksumsJob)
    assert job.source == folders / "alpha" / "info.rehu"


@mark.usefixtures("served")
def test_verifying_twice_is_not_asking_twice(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, queue: TaskQueue, folders: Path
) -> None:
    """A verify already waiting for the same resource is not queued again.

    **Test steps:**

    * say the queue already holds the job, and trigger Verify
    * verify nothing was queued
    """
    add_checksum_files(folders)
    dock.catalog.open_rehuco(REHUCO_PATH)
    enqueue = mocker.patch.object(queue, "enqueue")
    mocker.patch("rehuco_agent.rehuco.roots_checksum_verbs.AlreadyQueued.join", return_value=mocker.Mock())
    paired = open_root_folder(qtbot, dock, "alpha", "info.checksum")
    dock.roots.roots_context_actions(paired)

    dock.roots.verify_checksums_action.trigger()

    enqueue.assert_not_called()


# endregion


# region Guards the actions never reach, because a disabled action does not fire (#461)


@mark.usefixtures("served")
def test_the_root_slots_refuse_without_a_current_root_and_a_move_that_goes_nowhere_writes_nothing(
    qtbot: QtBot, dock: CatalogDocks, queue: TaskQueue, saves: MagicMock
) -> None:
    """Called directly, the slots behind the root editors, the moves, Verify and the folder filter each refuse on
    their own, since a disabled action never reaches them.

    **Test steps:**

    * open a catalog with no row current and call the name, move, verify and folder-filter slots
    * select the first root and call the move slot with a move that leaves it where it is
    * verify nothing was written or queued, no filter was asked for, and the file is as it was
    """
    dock.catalog.open_rehuco(REHUCO_PATH)
    panel = dock.roots

    with qtbot.assertNotEmitted(panel.filter_requested):
        panel.findChild(RootPropertiesEditor)._RootPropertiesEditor__on_finished()  # type: ignore[attr-defined,union-attr]  # pylint: disable=protected-access
        panel._RootsPanel__move_root(lambda _file, row: row)  # type: ignore[attr-defined]  # pylint: disable=protected-access
        verbs = panel._RootsPanel__verbs  # type: ignore[attr-defined]  # pylint: disable=protected-access
        verbs._RootsChecksumVerbs__on_verify_checksums(old=False)  # pylint: disable=protected-access
        panel._RootsPanel__on_filter_folder()  # type: ignore[attr-defined]  # pylint: disable=protected-access
        select_root(dock, 0)
        panel._RootsPanel__move_root(lambda _file, row: row)  # type: ignore[attr-defined]  # pylint: disable=protected-access

    saves.assert_not_called()
    assert not queue.jobs()
    assert shown_labels(dock) == ["tutorials", "packs"]


class RecordingMenu(QMenu):
    """A menu that records what it was asked to show instead of running a modal loop."""

    shown: list[list[QAction]] = []

    def exec(self, *_args: object) -> None:  # type: ignore[override]
        """Record the menu's actions."""
        RecordingMenu.shown.append(self.actions())


@mark.usefixtures("served")
def test_the_roots_context_menu_shows_the_rows_actions_and_makes_it_current(
    mocker: MockerFixture, monkeypatch: MonkeyPatch, dock: CatalogDocks
) -> None:
    """Right-clicking a row opens a menu of that row's actions and makes the row current first; right-clicking
    nothing opens none.

    **Test steps:**

    * open a catalog and ask for the menu where the pointer is over the second root
    * verify the menu held that root's actions and the root became current
    * ask for it where there is no row and verify no menu was shown
    """
    dock.catalog.open_rehuco(REHUCO_PATH)
    monkeypatch.setattr("rehuco_agent.rehuco.roots_panel.QMenu", RecordingMenu)
    RecordingMenu.shown = []
    view = dock.roots.roots_view
    second = dock.roots.roots_model.index(1, 0)
    answers = mocker.patch.object(view, "index_at_global", return_value=second)

    dock.roots._RootsPanel__on_roots_context_menu(QPoint(1, 1))  # type: ignore[attr-defined]  # pylint: disable=protected-access

    assert RecordingMenu.shown[0][: len(dock.roots.roots_context_actions(second))] == dock.roots.roots_context_actions(
        second
    )
    assert view.currentIndex() == second

    answers.return_value = QModelIndex()
    dock.roots._RootsPanel__on_roots_context_menu(QPoint(1, 1))  # type: ignore[attr-defined]  # pylint: disable=protected-access

    assert len(RecordingMenu.shown) == 1


@mark.usefixtures("served")
def test_a_catalog_with_no_roots_has_a_background_menu(
    qtbot: QtBot, monkeypatch: MonkeyPatch, dock: CatalogDocks
) -> None:
    """The Roots panel of a catalog with no roots opens the catalog menu from its background (#570): its column held
    no model, so the lookup of the column under the pointer found none.

    **Test steps:**

    * show the Roots panel with no catalog open
    * ask for the menu at the middle of the view
    * verify it shows Scan, Add Root and Refresh
    """
    monkeypatch.setattr("rehuco_agent.rehuco.roots_panel.QMenu", RecordingMenu)
    RecordingMenu.shown = []
    roots = dock.roots
    qtbot.addWidget(roots)
    roots.resize(600, 300)
    roots.show()
    qtbot.waitExposed(roots)
    assert roots.roots_model.rowCount() == 0
    view = roots.roots_view

    roots._RootsPanel__on_roots_context_menu(view.rect().center())  # type: ignore[attr-defined]  # pylint: disable=protected-access

    assert RecordingMenu.shown == [[roots.scan_action, roots.add_roots_action, roots.refresh_roots_action]]


@mark.parametrize(
    ("format_version", "add_root_enabled"),
    [param(4, True, id="editable"), param(99, False, id="newer, read-only")],
)
def test_a_root_rows_menu_ends_with_scan_all_roots_and_add_roots_under_a_separator(
    mocker: MockerFixture,
    dock: CatalogDocks,
    served: Any,
    format_version: int,
    add_root_enabled: bool,
) -> None:
    """A root row's menu ends with a separator, Scan all roots and Add Roots (#543), so they are at hand when the roots
    fill the column and leave no background to click; its Refresh is up under Open in file explorer (#644). They are
    enabled as the background menu enables them.

    **Test steps:**

    * open an editable catalog, or one newer than this build, and ask for the menu over the first root
    * verify the row's own actions come first, then a separator, then the two in order
    * ask for the menu below the roots and verify the same two, then Refresh, enabled as there: Add Roots only when
      editable
    """
    served["format_version"] = format_version
    roots = dock.roots
    mocker.patch("rehuco_agent.rehuco.roots_panel.QMenu", RecordingMenu)
    RecordingMenu.shown = []
    assert dock.catalog.open_rehuco(REHUCO_PATH)
    first = roots.roots_model.index(0, 0)
    answers = mocker.patch.object(roots.roots_view, "index_at_global", return_value=first)

    roots._RootsPanel__on_roots_context_menu(QPoint(1, 1))  # type: ignore[attr-defined]  # pylint: disable=protected-access
    own = roots.roots_context_actions(first)
    shown = RecordingMenu.shown[-1]
    assert shown[: len(own)] == own
    tail = shown[len(own) :]
    assert [action.isSeparator() for action in tail] == [True, False, False]
    assert tail[1:] == [roots.scan_action, roots.add_roots_action]
    on_the_row = [action.isEnabled() for action in tail[1:]]

    answers.return_value = QModelIndex()
    mocker.patch.object(roots.roots_view, "column_root_at_global", return_value=QModelIndex())
    roots._RootsPanel__on_roots_context_menu(QPoint(1, 1))  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert RecordingMenu.shown[-1] == [*tail[1:], roots.refresh_roots_action]
    on_the_background = [action.isEnabled() for action in RecordingMenu.shown[-1]]

    assert on_the_row == on_the_background[:2] == [True, add_root_enabled]
    assert on_the_background[2]


@mark.usefixtures("served")
def test_a_folder_rows_and_a_file_rows_menu_do_not_end_with_the_catalog_actions(
    qtbot: QtBot, mocker: MockerFixture, monkeypatch: MonkeyPatch, dock: CatalogDocks, folders: Path
) -> None:
    """Folder and file rows get their own actions only: Scan all roots and Add Roots are for root rows (#543).

    **Test steps:**

    * ask for the menu where the pointer is over a folder and then over a file
    * verify each is exactly the row's own actions
    """
    add_files_to_a_folder(folders)
    dock.catalog.open_rehuco(REHUCO_PATH)
    monkeypatch.setattr("rehuco_agent.rehuco.roots_panel.QMenu", RecordingMenu)
    RecordingMenu.shown = []
    folder = open_root_folder(qtbot, dock, "my folder")
    record = open_root_folder(qtbot, dock, "my folder", "x.rehu")
    answers = mocker.patch.object(dock.roots.roots_view, "index_at_global", return_value=folder)

    dock.roots._RootsPanel__on_roots_context_menu(QPoint(1, 1))  # type: ignore[attr-defined]  # pylint: disable=protected-access
    answers.return_value = record
    dock.roots._RootsPanel__on_roots_context_menu(QPoint(1, 1))  # type: ignore[attr-defined]  # pylint: disable=protected-access

    assert RecordingMenu.shown == [dock.roots.roots_context_actions(folder), dock.roots.roots_context_actions(record)]
    for shown in RecordingMenu.shown:
        assert dock.roots.scan_action not in shown


def test_removing_a_root_with_no_catalog_open_does_nothing_and_a_save_that_closes_the_file_is_not_announced(
    mocker: MockerFixture, dock: CatalogDocks, served: Any, saves: MagicMock
) -> None:
    """The catalog refuses a removal it has no file for, and says nothing more when a failed save left it closed.

    **Test steps:**

    * remove a root with nothing open
    * open a catalog, make the file vanish from under it, and remove the first root
    * verify both removals report failure, the second closed the file because the file could not be read again, and no
      change of roots was announced after the close's own
    """
    del served
    assert not dock.catalog.remove_root(0)
    dock.catalog.open_rehuco(REHUCO_PATH)
    mocker.patch.object(Path, "read_text", side_effect=FileNotFoundError("gone"))
    roots_changed = mocker.MagicMock()
    dock.catalog.roots_changed.connect(roots_changed)

    assert not dock.catalog.remove_root(0)

    assert dock.catalog.rehuco_path is None
    roots_changed.assert_called_once_with()
    assert "changed on disk" in dock.catalog.save_error
    saves.assert_not_called()


# endregion


# region Selecting a resource shows it in the preview (#381)


def select_rows(browser: TableBrowser, *rows: int) -> None:
    """Make exactly these rows of a browser the selected ones, as a click or the arrow keys do.

    :param browser: the browser.
    :param rows: the rows to select; none clears the selection.
    """
    selection = browser.view.selectionModel()
    flags = QItemSelectionModel.SelectionFlag
    if not rows:
        selection.clearSelection()
    # the first row replaces the selection in one step, as a click does -- a clear and then a select would pass
    # through a state of its own
    for position, row in enumerate(rows):
        selection.select(
            browser.model.index(row, 0),
            (flags.ClearAndSelect if position == 0 else flags.Select) | flags.Rows,
        )


def scan_two_records(mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, queue: TaskQueue) -> None:
    """Open the catalog and scan the tutorials root, which finds two records, into the first browser.

    :param mocker: pytest-mock fixture.
    :param qtbot: pytest-qt fixture.
    :param dock: the catalog's docks.
    :param queue: the queue the scan runs on.
    """
    ruby = CatalogRecord(
        "ruby/info.rehu", RecordKind.REHU, title="Ruby", type="tutorial", current_size=1, content_hash="1"
    )
    scan_finding(mocker, {TUTORIALS: (tutorial_record(), ruby)})
    dock.catalog.open_rehuco(REHUCO_PATH)
    dock.roots.scan_action.trigger()
    qtbot.waitUntil(lambda: first_browser(dock).model.rowCount() == 2, timeout=WAIT_TIMEOUT_MS)
    wait_for_jobs(qtbot, queue)


@mark.usefixtures("served")
def test_a_resource_key_resolves_to_its_path_in_one_place(dock: CatalogDocks) -> None:
    """A ``(root_id, relative)`` row key becomes a resource key through the catalog alone -- a local one, for a root
    of this machine's file; a root the file does not list, or no file at all, has none (#414).

    **Test steps:**

    * resolve a key with nothing open, then with the catalog open: a listed root, and one the file lacks
    * verify nothing, the key of the root's folder joined to the relative path, and nothing
    """
    listed, unknown = UUID(ROOT_IDS[0]), uuid4()
    assert dock.catalog.resource_key(listed, "python/info.rehu") is None

    dock.catalog.open_rehuco(REHUCO_PATH)

    assert dock.catalog.resource_key(listed, "python/info.rehu") == ResourceKey(TUTORIALS / "python/info.rehu")
    assert dock.catalog.resource_key(unknown, "python/info.rehu") is None


@mark.usefixtures("served")
def test_a_root_that_is_no_absolute_path_keys_nothing(
    mocker: MockerFixture, dock: CatalogDocks, caplog: LogCaptureFixture
) -> None:
    """A hand-edited ``.rehuco`` can list a relative root; a key cannot name it, so its resources resolve to nothing,
    said once in the log, rather than failing whichever view asked (#414).

    **Test steps:**

    * open the catalog, then make a listed root read as a relative folder
    * verify the row resolves to nothing and the log says why
    """
    listed = UUID(ROOT_IDS[0])
    dock.catalog.open_rehuco(REHUCO_PATH)
    mocker.patch.object(dock.catalog, "root_paths", return_value={listed: Path("relative") / "tutorials"})

    with caplog.at_level(logging.WARNING, logger="rehuco_agent.rehuco.root_catalog"):
        assert dock.catalog.resource_key(listed, "python/info.rehu") is None

    assert "not an absolute path" in caplog.text


@mark.usefixtures("served")
def test_the_current_browsers_one_selected_row_is_announced_and_nothing_else_is(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, queue: TaskQueue
) -> None:
    """One selected row names its resource; several name nothing -- and the next row names the next.

    **Test steps:**

    * scan two records in, make the browser current and spy on the dock's ``resource_selected``
    * select the first row, then both, then none, then the second
    * verify the first's key, ``None``, then the second's key -- a selection that stays empty says nothing again
    """
    scan_two_records(mocker, qtbot, dock, queue)
    browser = first_browser(dock)
    dock.browsers.focus_browser(browser)
    announced: list[object] = []
    dock.browsers.resource_selected.connect(announced.append)

    select_rows(browser, 0)
    select_rows(browser, 0, 1)
    select_rows(browser)
    select_rows(browser, 1)

    assert announced == [browser.model.row_key(0), None, browser.model.row_key(1)]


@mark.usefixtures("served")
def test_a_browser_behind_the_current_one_announces_nothing(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, queue: TaskQueue
) -> None:
    """A browser the reader is not in is not being read: what its selection does says nothing about them.

    **Test steps:**

    * scan two records in, add a second browser, which becomes the current one
    * select a row of the first browser
    * verify nothing was announced, then select one of the second and verify that was
    """
    scan_two_records(mocker, qtbot, dock, queue)
    first = first_browser(dock)
    new_browser_action = dock.browsers.new_browser_action
    new_browser_action.trigger()
    browsers = dock.browsers.browsers
    second = browsers[1]
    assert dock.browsers.current_browser is second
    qtbot.waitUntil(lambda: second.model.rowCount() == 2, timeout=WAIT_TIMEOUT_MS)
    announced: list[object] = []
    dock.browsers.resource_selected.connect(announced.append)

    select_rows(first, 0)
    assert not announced

    select_rows(second, 0)
    assert announced == [second.model.row_key(0)]


def add_records_around_the_folders(folders: Path) -> None:
    """Give the first root what the Roots selection tests need: records of each shape the Open action knows.

    ``my folder`` holds a record (``x.rehu``), a video with no record (``y.mp4``), one with a ``.rehu`` (``w.mp4``) and
    one with only a ``.tc`` (``t.mp4``); ``alpha`` has an ``info.rehu``; ``legacy`` has only an ``info.tc``.

    :param folders: the first root's folder.
    """
    add_files_to_a_folder(folders)
    inside = folders / "my folder"
    (inside / "t.mp4").write_bytes(b"t")
    (inside / "t.tc").write_text("type: Tutorial", encoding="utf-8")
    os.makedirs(folders / "legacy")
    (folders / "legacy" / "info.tc").write_text("type: Tutorial", encoding="utf-8")


def announced_on_selecting(qtbot: QtBot, dock: CatalogDocks, *names: str) -> object:
    """What the Roots view announces once the row at ``names`` is its current one.

    :param qtbot: pytest-qt fixture.
    :param dock: the Root Catalog dock, with a catalog open.
    :param names: the names down from the first root.
    :returns: the last thing announced, which is the row's own: the rows on the way were announced first.
    """
    announced: list[object] = []
    dock.roots.record_selected.connect(announced.append)
    try:
        open_root_folder(qtbot, dock, *names)
    finally:
        dock.roots.record_selected.disconnect(announced.append)
    return announced[-1]


@mark.usefixtures("served")
def test_a_roots_row_announces_the_record_opening_it_would_open(
    qtbot: QtBot, dock: CatalogDocks, folders: Path
) -> None:
    """A record names itself, a folder its ``info.rehu``, a file its same-name ``.rehu``, and the ``.tc`` of either
    stands in when that is all there is -- the same record the Open action finds.

    **Test steps:**

    * make each kind of row current in turn
    * verify the record each announced, as a root id and a ``/``-joined path
    """
    add_records_around_the_folders(folders)
    dock.catalog.open_rehuco(REHUCO_PATH)
    root_id = UUID(ROOT_IDS[0])

    assert announced_on_selecting(qtbot, dock, "my folder", "x.rehu") == (root_id, "my folder/x.rehu")
    assert announced_on_selecting(qtbot, dock, "alpha") == (root_id, "alpha/info.rehu")
    assert announced_on_selecting(qtbot, dock, "my folder", "w.mp4") == (root_id, "my folder/w.rehu")
    assert announced_on_selecting(qtbot, dock, "my folder", "t.mp4") == (root_id, "my folder/t.tc")
    assert announced_on_selecting(qtbot, dock, "legacy") == (root_id, "legacy/info.tc")


@mark.usefixtures("served")
def test_a_roots_row_with_no_record_announces_nothing_and_creates_none(
    qtbot: QtBot, dock: CatalogDocks, folders: Path
) -> None:
    """A root, a folder with no rehu, a file with none, a file that is not a record -- each leaves the preview
    alone, and none of them is a request to create one.

    **Test steps:**

    * make a root, a folder with no rehu, a video with none and a note current in turn, then no row at all
    * verify each announced ``None``, and the folders hold exactly the files they did
    """
    add_records_around_the_folders(folders)
    dock.catalog.open_rehuco(REHUCO_PATH)
    before = sorted(str(path) for path in folders.rglob("*"))
    announced: list[object] = []
    dock.roots.record_selected.connect(announced.append)

    select_root(dock, 0)
    assert announced == [None]
    assert announced_on_selecting(qtbot, dock, "my folder") is None
    assert announced_on_selecting(qtbot, dock, "my folder", "y.mp4") is None
    assert announced_on_selecting(qtbot, dock, "alpha", "note.txt") is None
    announced.clear()
    dock.roots.roots_view.setCurrentIndex(QModelIndex())
    assert announced == [None]

    assert sorted(str(path) for path in folders.rglob("*")) == before


@mark.usefixtures("served")
def test_a_folder_not_yet_listed_is_asked_of_the_disk(qtbot: QtBot, dock: CatalogDocks, folders: Path) -> None:
    """A folder the view has not listed yet has no names to ask, so its rehu is looked for on the disk.

    **Test steps:**

    * list the root, then make ``alpha`` current before its own listing is there
    * verify it announced its ``info.rehu``
    """
    add_records_around_the_folders(folders)
    dock.catalog.open_rehuco(REHUCO_PATH)
    model = dock.roots.roots_model
    root = model.index(0, 0)
    wait_for_root_listing(qtbot, dock, root)
    alpha = next(
        index for index in (model.index(row, 0, root) for row in range(model.rowCount(root))) if index.data() == "alpha"
    )
    assert model.child_names(alpha) is None
    announced: list[object] = []
    dock.roots.record_selected.connect(announced.append)

    dock.roots.roots_view.setCurrentIndex(alpha)

    assert announced[0] == (UUID(ROOT_IDS[0]), "alpha/info.rehu")


# endregion


# region A checksum file's two verbs, and what follows a verify (#457)


@mark.usefixtures("served")
def test_verify_old_leaves_a_valid_check_alone_and_verify_checksums_checks_everything(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, queue: TaskQueue, folders: Path
) -> None:
    """The checksum file's two verbs differ in one thing: whether a check still valid is skipped.

    **Test steps:**

    * trigger Verify old checksums, then Verify checksums, on a checksum file with its rehu beside it
    * verify both queue a verify of the resource, the first with the settings' window and the second with none
    """
    add_checksum_files(folders)
    dock.catalog.open_rehuco(REHUCO_PATH)
    enqueue = mocker.patch.object(queue, "enqueue")
    paired = open_root_folder(qtbot, dock, "alpha", "info.checksum")
    dock.roots.roots_context_actions(paired)

    dock.roots.verify_old_checksums_action.trigger()
    dock.roots.verify_checksums_action.trigger()

    old, everything = (call.args[0] for call in enqueue.call_args_list)
    assert isinstance(old, VerifyChecksumsJob)
    assert isinstance(everything, VerifyChecksumsJob)
    assert old.stale_after == shared_checksum_settings().stale_after
    assert everything.stale_after is None


@mark.usefixtures("served")
def test_a_double_click_on_a_checksum_file_verifies_what_is_old_and_only_where_it_can(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, queue: TaskQueue, folders: Path
) -> None:
    """The bold entry is what a double-click runs: Verify old checksums, when the rehu it records is beside it.

    **Test steps:**

    * double-click a checksum file with its rehu, and one without
    * verify the default of each is Verify old, one verify of the resource was queued, and the lone file queued none
    """
    add_checksum_files(folders)
    dock.catalog.open_rehuco(REHUCO_PATH)
    enqueue = mocker.patch.object(queue, "enqueue")
    lonely = open_root_folder(qtbot, dock, "my folder", "lonely.checksum")
    paired = open_root_folder(qtbot, dock, "alpha", "info.checksum")

    dock.roots.roots_context_actions(lonely)
    dock.roots.roots_view.doubleClicked.emit(lonely)
    enqueue.assert_not_called()

    dock.roots.roots_context_actions(paired)
    assert dock.roots.verify_old_checksums_action.font().bold()
    assert not dock.roots.verify_checksums_action.font().bold()
    dock.roots.roots_view.doubleClicked.emit(paired)

    enqueue.assert_called_once()
    (job,) = enqueue.call_args.args
    assert job.stale_after == shared_checksum_settings().stale_after


@mark.usefixtures("served")
def test_a_screenshot_never_offers_to_create_a_rehu_and_opens_the_record_it_belongs_to(
    qtbot: QtBot, dock: CatalogDocks, folders: Path
) -> None:
    """``info00.jpg`` beside ``info.rehu`` is that record's own file: its associated rehu is the record, and a rehu of
    its own would be a second resource inside the first.

    **Test steps:**

    * list a folder holding ``info.rehu`` and its ``info00.jpg``, and a picture no record numbers
    * verify the screenshot's menu is Open (the lightbox), Open in external app and Open associated rehu, and the
      stranger's offers Create
    """
    add_files_to_a_folder(folders)
    (folders / "alpha" / "info00.jpg").write_bytes(b"x")
    (folders / "my folder" / "poster.jpg").write_bytes(b"x")
    dock.catalog.open_rehuco(REHUCO_PATH)
    screenshot = open_root_folder(qtbot, dock, "alpha", "info00.jpg")
    stranger = open_root_folder(qtbot, dock, "my folder", "poster.jpg")

    assert without_separators(dock.roots.roots_context_actions(screenshot)) == [
        dock.roots.open_lightbox_action,
        dock.roots.open_file_action,
        dock.roots.open_companion_action,
        dock.roots.open_explorer_action,
        dock.roots.copy_path_action,
        dock.roots.refresh_roots_action,
        dock.roots.generate_record_action,
    ]
    assert dock.roots.roots_context_actions(stranger) == [
        dock.roots.open_lightbox_action,
        dock.roots.open_file_action,
        dock.roots.create_companion_action,
        dock.roots.open_explorer_action,
        dock.roots.copy_path_action,
        dock.roots.refresh_roots_action,
    ]
    assert dock.roots.create_companion_action.text() == "Create a rehu for this file"


@mark.usefixtures("served")
def test_reselecting_says_again_which_record_the_current_row_stands_for(
    qtbot: QtBot, dock: CatalogDocks, folders: Path
) -> None:
    """A listener that has just started to care -- the preview, switched back on -- asks for the current record.

    **Test steps:**

    * make a folder with an ``info.rehu`` current
    * reselect, and verify the record's key is announced
    """
    add_files_to_a_folder(folders)
    dock.catalog.open_rehuco(REHUCO_PATH)
    open_root_folder(qtbot, dock, "alpha")

    with qtbot.waitSignal(dock.roots.record_selected, timeout=WAIT_TIMEOUT_MS) as announced:
        dock.roots.reselect()

    assert announced.args == [(UUID(ROOT_IDS[0]), "alpha/info.rehu")]


def test_a_finished_verify_announces_nothing_itself(
    mocker: MockerFixture, qtbot: QtBot, queue: TaskQueue, listening: tuple[CatalogDocks, ResourceEvents, Path]
) -> None:
    """The checksum record a run rewrites reaches every view through its folder's file notifier, like any other file
    written (#511): the run's end announces nothing and lists nothing again itself.

    **Test steps:**

    * a checksum record beside its rehu; Verify it from the Roots view, over a panel that follows the app's events
    * wait for the run to end
    * verify the run was queued, its checksum record was not announced as changed, and no folder was listed again
    """
    dock, events, folder = listening
    add_checksum_files(folder)
    heard = MagicMock()
    events.changed.connect(heard)
    relist = mocker.patch.object(dock.roots.roots_model, "relist_under")
    paired = open_root_folder(qtbot, dock, "alpha", "info.checksum")
    dock.roots.roots_context_actions(paired)

    dock.roots.verify_checksums_action.trigger()
    assert [status.label for status in queue.jobs()]
    wait_for_jobs(qtbot, queue)
    qtbot.wait(50)

    # the listing's own verify may publish the rehu it gave a row; the run says nothing of the record it rewrote
    assert ResourceKey(folder / "alpha" / "info.checksum") not in {
        key for call in heard.call_args_list for key in call.args[0]
    }
    relist.assert_not_called()


@mark.usefixtures("served")
def test_a_rewritten_checksum_record_lists_its_folder_again_and_nothing_else_does(
    mocker: MockerFixture, qtbot: QtBot, followed: tuple[CatalogDocks, ResourceEvents]
) -> None:
    """Files reported changed move the Roots view only for a checksum record: it is the one file whose change alters
    what the rows under it show.

    **Test steps:**

    * publish a checksum record and a rehu as changed
    * verify the folder of the checksum record, and only that one, is listed again
    """
    dock, events = followed
    relist = mocker.patch.object(dock.roots.roots_model, "relist_under")
    pack = Path.cwd() / "fake" / "pack"

    publish_changed(
        events,
        (
            ResourceKey(pack / "other.rehu"),
            ResourceKey(pack / "INFO.CHECKSUM"),
        ),
    )

    qtbot.waitUntil(lambda: relist.called, timeout=WAIT_TIMEOUT_MS)
    relist.assert_called_once_with(pack)


# endregion


# region The checksum verbs of the Roots view, and what manages a row (#469)


def checksum_entry(name: str, status: str = "matched", **extra: str) -> dict[str, str]:
    """One entry of a ``.checksum`` record, as a verify writes it.

    :param name: the entry's name under the record's folder.
    :param status: what the last check found.
    :param extra: keys to add or replace.
    :returns: the entry.
    """
    return {"name": name, "xxh3": "e6c632b61e964e1f", "verified": "2099-01-01T00:00:00Z", "status": status} | extra


def write_checksum_record(path: Path, *entries: dict[str, str]) -> None:
    """Write a ``.checksum`` record.

    :param path: where.
    :param entries: its entries.
    """
    path.write_text(json.dumps({"version": 1, "files": list(entries)}), encoding="utf-8")


@fixture(name="records")
def fixture_records(served: dict[str, Any], folders: Path, mocker: MockerFixture) -> Path:
    """Folders of every shape a record can manage, with checksum records the lister reads.

    ``res`` is an ``info.rehu`` with its ``info.checksum`` (a good, a bad and an unreadable entry, a file the record
    does not list, a subfolder, a nested resource and a junk file); ``pair`` a file-scoped ``foo.rehu`` with its
    ``foo.checksum``; ``bare`` an ``info.rehu`` with no checksum file; ``legacy`` an ``info.tc``; ``plain`` nothing.

    :param served: the served ``.rehuco``.
    :param folders: the first root's folder.
    :param mocker: pytest-mock fixture.
    :returns: the first root's folder.
    """
    del served, mocker
    for folder in ("res/sub", "res/nested", "pair", "bare", "legacy", "plain"):
        os.makedirs(folders / folder)
    files = {
        "res/info.rehu": "{}",
        "res/ok.mp4": "o",
        "res/bad.mp4": "b",
        "res/weird.mp4": "w",
        "res/new.mp4": "n",
        "res/Thumbs.db": "t",
        "res/sub/a.mp4": "a",
        "res/nested/info.rehu": "{}",
        "pair/foo.rehu": "{}",
        "pair/foo.mp4": "f",
        "pair/bar.mp4": "r",
        "bare/info.rehu": "{}",
        "bare/b.mp4": "b",
        "legacy/info.tc": "{}",
        "legacy/l.mp4": "l",
        "plain/c.mp4": "c",
    }
    for name, text in files.items():
        (folders / name).write_text(text, encoding="utf-8")
    write_checksum_record(
        folders / "res" / "info.checksum",
        checksum_entry("ok.mp4"),
        checksum_entry("bad.mp4", "mismatched"),
        {"name": "weird.mp4", "xxh3": "zz"},
        checksum_entry("sub/a.mp4"),
    )
    write_checksum_record(folders / "res" / "nested" / "info.checksum")
    write_checksum_record(folders / "pair" / "foo.checksum", checksum_entry("foo.mp4"))
    return folders


def verbs_of(actions: list[QAction], dock: CatalogDocks) -> list[QAction]:
    """The checksum verbs among a list of actions.

    :param actions: a menu's or a pane's actions.
    :param dock: the catalog's docks.
    :returns: the verbs, in order.
    """
    roots = dock.roots
    verbs = (
        roots.verify_record_action,
        roots.generate_record_action,
        roots.verify_file_action,
        roots.add_file_checksum_action,
        roots.update_file_checksum_action,
    )
    return [action for action in actions if action in verbs]


def pane_buttons(dock: CatalogDocks, index: QModelIndex) -> list[QAction]:
    """What the details pane makes buttons of for a row.

    :param dock: the catalog's docks.
    :param index: the row.
    :returns: the actions, the separators left out.
    """
    actions, _default = dock.roots._RootsPanel__rows.buttons(index)  # type: ignore[attr-defined]  # pylint: disable=protected-access
    return without_separators(actions)


def test_a_file_gets_the_verbs_its_checksum_state_calls_for(qtbot: QtBot, dock: CatalogDocks, records: Path) -> None:
    """A file with a stored result can be verified now; one the record lacks can be added, one that no longer matches
    or cannot be read can be updated -- and only verifying is ever a button, as the other two hash a file at once.

    **Test steps:**

    * open a good, a bad, an unreadable and an unlisted file of a resource that has its checksum file
    * verify the checksum verbs of each file's menu and of its buttons
    """
    del records
    dock.catalog.open_rehuco(REHUCO_PATH)
    roots = dock.roots
    bulk = roots.verify_record_action
    for name, in_menu, as_buttons in (
        ("ok.mp4", [roots.verify_file_action], [roots.verify_file_action]),
        ("bad.mp4", [roots.verify_file_action, roots.update_file_checksum_action], [roots.verify_file_action]),
        ("weird.mp4", [roots.update_file_checksum_action], []),
        ("new.mp4", [roots.add_file_checksum_action], []),
    ):
        index = open_root_folder(qtbot, dock, "res", name)
        assert verbs_of(roots.roots_context_actions(index), dock) == [bulk, *in_menu], name
        assert verbs_of(pane_buttons(dock, index), dock) == [bulk, *as_buttons], name
    assert bulk.text() == "Verify all files in the folder"


def test_every_checksum_verb_queues_its_job_over_the_record_that_manages_the_row(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, queue: TaskQueue, records: Path
) -> None:
    """Each verb queues the job for the scope it names: a bulk verify with the settings' window, a bulk generate where
    there is no checksum file yet, and a single file's verify or re-baseline with no window and only its own name --
    for a file of a ``foo.rehu``, a file and a subfolder under an ``info.rehu``.

    **Test steps:**

    * trigger each verb on the row it belongs to, with the queue's enqueue replaced
    * verify the job's class, the record it works over, its ``only`` and its ``stale_after``
    """
    dock.catalog.open_rehuco(REHUCO_PATH)
    enqueue = mocker.patch.object(queue, "enqueue")
    roots = dock.roots
    window = shared_checksum_settings().stale_after

    def queued(action: QAction, *names: str) -> tuple[type[object], Path, tuple[str, ...] | None, object]:
        index = open_root_folder(qtbot, dock, *names)
        roots.roots_context_actions(index)
        enqueue.reset_mock()
        action.trigger()
        enqueue.assert_called_once()
        (job,) = enqueue.call_args.args
        return type(job), job.source, job.only, job.stale_after

    res, pair = records / "res" / "info.rehu", records / "pair" / "foo.rehu"
    assert queued(roots.verify_record_action, "res", "ok.mp4") == (VerifyChecksumsJob, res, None, window)
    assert queued(roots.verify_record_action, "res", "sub") == (VerifyChecksumsJob, res, None, window)
    assert queued(roots.verify_record_action, "res", "sub", "a.mp4") == (VerifyChecksumsJob, res, None, window)
    assert roots.verify_record_action.text() == "Verify all files of the parent resource"
    assert queued(roots.verify_file_action, "res", "sub", "a.mp4") == (
        VerifyChecksumsJob,
        res,
        ("sub/a.mp4",),
        None,
    )
    assert queued(roots.update_file_checksum_action, "res", "bad.mp4") == (
        GenerateChecksumsJob,
        res,
        ("bad.mp4",),
        None,
    )
    assert queued(roots.add_file_checksum_action, "res", "new.mp4") == (GenerateChecksumsJob, res, ("new.mp4",), None)
    assert queued(roots.verify_record_action, "pair", "foo.mp4") == (VerifyChecksumsJob, pair, None, window)
    assert roots.verify_record_action.text() == "Verify all foo.* files"
    assert queued(roots.verify_file_action, "pair", "foo.mp4") == (VerifyChecksumsJob, pair, ("foo.mp4",), None)
    assert queued(roots.generate_record_action, "bare", "b.mp4") == (
        GenerateChecksumsJob,
        records / "bare" / "info.rehu",
        None,
        None,
    )
    assert roots.generate_record_action.text() == "Generate checksums for all files in the folder"


def test_what_manages_a_row_decides_where_create_and_the_checksum_group_are_offered(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, queue: TaskQueue, records: Path
) -> None:
    """Create is offered only where no record manages the row; the checksum group only where a ``.rehu`` does.

    **Test steps:**

    * ask for the menu of a stranger beside a record, a file and a folder a record manages, junk it leaves out, a
      nested resource, a folder with a legacy ``.tc`` and a root
    * verify Create and the checksum group in each, and that a verb triggered on a row nothing manages queues nothing
    """
    del records
    dock.catalog.open_rehuco(REHUCO_PATH)
    roots = dock.roots
    create, generate = roots.create_companion_action, roots.generate_record_action

    def menu(*names: str) -> list[QAction]:
        return without_separators(roots.roots_context_actions(open_root_folder(qtbot, dock, *names)))

    assert create in menu("pair", "bar.mp4") and not verbs_of(menu("pair", "bar.mp4"), dock)
    assert create in menu("plain", "c.mp4") and create in menu("plain")
    assert create in menu("res", "Thumbs.db") and not verbs_of(menu("res", "Thumbs.db"), dock)
    assert create not in menu("res", "sub") and roots.verify_record_action in menu("res", "sub")
    assert create not in menu("res", "weird.mp4")
    assert create not in menu("res", "nested") and roots.open_companion_action in menu("res", "nested")
    assert generate in menu("bare") and generate in menu("bare", "b.mp4")
    # a legacy .tc is a record, so nothing else offers to start one -- but it is not checksummed
    assert create not in menu("legacy", "l.mp4") and not verbs_of(menu("legacy", "l.mp4"), dock)
    assert not verbs_of(menu("legacy"), dock) and roots.open_companion_action in menu("legacy")
    # a root, and the pane's buttons for a folder this record manages by a record above it
    root = roots.roots_model.index(0, 0)
    assert roots.verify_record_action not in roots.roots_context_actions(root)
    assert managing_record(roots.roots_model, root) is None
    enqueue = mocker.patch.object(queue, "enqueue")
    open_root_folder(qtbot, dock, "plain", "c.mp4")
    for verb in (roots.verify_record_action, roots.verify_file_action):
        verb.trigger()
    enqueue.assert_not_called()
    assert pane_buttons(dock, open_root_folder(qtbot, dock, "res", "sub")) == [
        roots.open_explorer_action,
        roots.verify_record_action,
    ]


def test_a_placeholder_row_has_no_menu_and_no_buttons(
    mocker: MockerFixture,
    qtbot: QtBot,
    dock: CatalogDocks,
    served: dict[str, Any],
    folders: Path,
) -> None:
    """The row an unreachable root shows in place of its folders offers nothing, and a right-click there opens no
    menu.

    **Test steps:**

    * point a root at a folder that is not there and open the catalog
    * verify the row's actions and buttons are empty, and that a right-click on it shows no menu
    """
    served["roots"][1]["location"] = location_at(folders.parent / "gone")
    dock.catalog.open_rehuco(REHUCO_PATH)
    packs = dock.roots.roots_model.index(1, 0)
    wait_for_root_listing(qtbot, dock, packs)
    placeholder = dock.roots.roots_model.index(0, 0, packs)
    assert dock.roots.roots_model.node_kind(placeholder) is RootsNodeKind.UNREACHABLE
    mocker.patch("rehuco_agent.rehuco.roots_panel.QMenu", RecordingMenu)
    RecordingMenu.shown = []
    mocker.patch.object(dock.roots.roots_view, "index_at_global", return_value=placeholder)

    assert not dock.roots.roots_context_actions(placeholder)
    assert dock.roots._RootsPanel__rows.buttons(placeholder) == ([], None)  # type: ignore[attr-defined]  # pylint: disable=protected-access
    dock.roots._RootsPanel__on_roots_context_menu(QPoint(1, 1))  # type: ignore[attr-defined]  # pylint: disable=protected-access

    assert not RecordingMenu.shown


def test_the_empty_part_of_a_column_opens_its_folders_menu_and_leaves_the_selection(
    mocker: MockerFixture, qtbot: QtBot, dock: CatalogDocks, records: Path
) -> None:
    """A right-click below the last row of a column opens the menu of the folder that column lists, acting on that
    folder while it is open, with the selection where it was and the verbs put back for it afterward; on the column of
    roots it offers Scan, Add Root and Refresh; off every column it opens nothing.

    **Test steps:**

    * select a file in a subfolder and show the panel
    * right-click below the rows of the folder's column, then of the roots column, then off the panel
    * verify each menu, that Open in file explorer acted on the folder, and that nothing moved
    """
    dock.catalog.open_rehuco(REHUCO_PATH)
    roots, view = dock.roots, dock.roots.roots_view
    reveal = mocker.patch("rehuco_agent.rehuco.roots_panel.reveal_in_file_browser")

    class ChoosingMenu(QMenu):
        """A menu that records its entries and, when asked, runs the one with this text."""

        shown: list[list[str]] = []
        chosen = ""

        def exec(self, *_args: object) -> None:  # type: ignore[override]
            """Record the entries and run the chosen one."""
            ChoosingMenu.shown.append([action.text() for action in self.actions()])
            for action in self.actions():
                if action.text() == ChoosingMenu.chosen:
                    action.trigger()

    mocker.patch("rehuco_agent.rehuco.roots_panel.QMenu", ChoosingMenu)
    ChoosingMenu.shown, ChoosingMenu.chosen = [], "Open in file explorer"
    roots.show()
    roots.resize(1400, 700)
    qtbot.waitExposed(roots)
    current = open_root_folder(qtbot, dock, "res", "sub", "a.mp4")
    res = roots.roots_model.index_for(UUID(ROOT_IDS[0]), ("res",))
    columns = {
        c.rootIndex(): c for c in view.findChildren(QAbstractItemView) if c is not view and c.model() is not None
    }

    def below_the_rows(column: QAbstractItemView) -> QPoint:
        viewport = column.viewport()
        point = QPoint(5, viewport.height() - 5)
        assert not column.indexAt(point).isValid()
        return view.mapFromGlobal(viewport.mapToGlobal(point))

    assert roots.verify_record_action.text() == "Verify all files of the parent resource"
    roots._RootsPanel__on_roots_context_menu(below_the_rows(columns[res]))  # type: ignore[attr-defined]  # pylint: disable=protected-access

    assert [entry for entry in ChoosingMenu.shown[-1] if entry] == [
        "Open associated rehu",
        "Show only rehu in this folder",
        "Open in file explorer",
        "Copy path",
        "Refresh",
        "Verify all files in the folder",
    ]
    reveal.assert_called_once_with(records / "res")
    assert view.currentIndex() == current
    assert roots.verify_record_action.text() == "Verify all files of the parent resource"
    assert pane_buttons(dock, current)[-2:] == [roots.verify_record_action, roots.verify_file_action]

    ChoosingMenu.chosen = ""
    roots._RootsPanel__on_roots_context_menu(below_the_rows(columns[QModelIndex()]))  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert ChoosingMenu.shown[-1] == ["Scan all roots", "Add Roots...", "Refresh"]
    assert view.currentIndex() == current

    ChoosingMenu.shown = []
    roots._RootsPanel__on_roots_context_menu(QPoint(-500, -500))  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert not ChoosingMenu.shown


# endregion


@mark.usefixtures("served", "saves")
@mark.parametrize(("scan_after_adding", "scans"), [(True, 1), (False, 0)])
def test_adding_a_root_scans_it_only_when_scan_after_adding_is_on(
    qtbot: QtBot, mocker: MockerFixture, dock: CatalogDocks, scan_after_adding: bool, scans: int
) -> None:
    """The new root, and only it, is scanned after the file is saved -- when the setting says so (#542).

    **Test steps:**

    * set *Scan after adding*, spy on the catalog's single-root scan, and add a root
    * verify one scan of the new root's id, or none
    """
    shared_root_catalog_settings().scan_after_adding = scan_after_adding
    scan = mocker.patch.object(dock.catalog, "scan_root")
    answer_add_root(mocker, dock, "/fake/refs")
    dock.catalog.open_rehuco(REHUCO_PATH)
    scan.reset_mock()

    add_root(qtbot, dock)

    assert scan.call_count == scans
    if scans:
        assert dock.catalog.file is not None
        added = dock.catalog.file.roots[-1]
        # pylint-qt reads the subscript above as a signal
        assert scan.call_args.args == (added.root_id,)  # pylint: disable=no-member


def test_canceling_the_add_scans_nothing(mocker: MockerFixture, dock: CatalogDocks, served: Any) -> None:
    """No root added, nothing to scan.

    **Test steps:**

    * cancel the add with *Scan after adding* on
    * verify no scan was asked for
    """
    del served
    answer_add_root(mocker, dock, None)
    dock.catalog.open_rehuco(REHUCO_PATH)
    scan = mocker.patch.object(dock.catalog, "scan_root")

    dock.roots.add_roots_action.trigger()

    scan.assert_not_called()
