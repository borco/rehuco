"""The open Root Catalog: one ``.rehuco``, its cache, the jobs that scan into it (#377, #461,
[[plugins#rehuco-dock]], [[data-model#cache-schema]]).
"""

import logging
from collections.abc import Callable, Collection, Hashable, Iterable, Sequence
from pathlib import Path
from typing import Final, cast
from uuid import UUID

from PySide6.QtCore import QObject, Signal
from rehuco_core import (
    DEFAULT_RENAME_COORDINATOR,
    PRIORITY_BACKGROUND,
    PRIORITY_DEFAULT,
    ROOT_MAPPINGS_FILE_NAME,
    CatalogQuery,
    CatalogRow,
    ClearCatalogRootJob,
    MappedRoot,
    RebalanceBucketsJob,
    RehucoChangedError,
    RehucoFile,
    RehucoFileError,
    RehucoRoot,
    RehurootChangedError,
    RehurootFile,
    RemoveCatalogRootJob,
    RenameCoordinator,
    RootCandidate,
    RootMappings,
    RootMappingsError,
    RootOverlap,
    RootTask,
    ScanCatalogRootJob,
    TaskQueue,
    rehudb_path,
)
from rehuco_core.access import (
    Catalog,
    CatalogSession,
    CatalogUnreadable,
    KeyRelocation,
    ResourceKey,
)
from rehuco_core.notify import RootNotifiers

from ..resource_events import ResourceEvents
from ..settings.catalog_state_store import CatalogStateStore
from ..settings.excluded_files_settings import shared_excluded_files_settings
from ..settings.persistent_settings import cache_folder, config_folder
from ..settings.root_catalog_settings import shared_root_catalog_settings
from .catalog_copies import CatalogCopies
from .catalog_jobs import NO_ROOT_TASK_CHOSEN, CatalogJobs, RootClears, RootTaskAnswer
from .known_roots import map_known_roots
from .record_verify import RecordVerify
from .root_overlaps import RootOverlaps
from .root_relocation import RootRelocation
from .roots_listing import ListedFolder

LOG: Final = logging.getLogger(__name__)


# the public surface is the file operations, the reads the two docks make and the queue listener's callbacks
class RootCatalog(QObject):  # pylint: disable=too-many-instance-attributes,too-many-public-methods
    """The one open ``.rehuco`` and its ``.rehudb`` cache, which the **Root Catalog** dock (its roots,
    :class:`~.roots_panel.RootsPanel`) and the **Browsers** dock (the resources the cache lists,
    :class:`~.browsers_dock.BrowsersDock`) both read (#461). Neither dock owns the file: each hears from here
    when it changed and reads what it shows.

    **The ``.rehuco`` is the source of truth for the roots, the cache for everything under them.** An open
    reconciles the cache's roots to the file's, so the two cannot disagree for longer than it takes to save; what
    is *found* under a root only ever arrives from a scan.

    **The cache itself is the catalog's** (#417, [[nodes#access-seam]]): this holds no connection, and reads and keeps
    the cache current through :class:`~rehuco_core.Catalog`, which opens one per call on whichever thread asks
    (SQLite's one connection per thread, [[data-model#cache-schema]]). **A scan is a queue job per root**, never run
    here: each opens its own on the worker. :class:`~.catalog_jobs.CatalogJobs` learns when one of its
    own jobs has finished, and then this says which rows it changed (:attr:`rows_changed`).

    **What changes on disk arrives from the roots' file notifiers** ([[mounts-and-storage#out-of-band]], #511), which
    this starts and stops with the roots: a file changed is checked against its row on the pool and its row brought in
    line, a root gone stale is scanned again, a root's reachability is written into the cache.

    **A root is mapped on each machine, not in the file** (#514): the ``.rehuco`` names a root by its location, and
    this machine's :class:`~rehuco_core.RootMappings` says which folder that is here. Only the mapped roots are
    scanned, watched, listed in the browsers and compared for overlap; an unmapped one stays in the file and in the
    Roots view until it is mapped (:meth:`map_root`) or its skip is taken back.

    **A file newer than this build opens read-only**: its :attr:`~rehuco_core.RehucoFile.lock_reason` says why,
    and no edit of the roots is made. Scanning stays on, since it writes only the disposable cache.

    **Roots that overlap are flagged, not refused** (#498): :attr:`overlaps` describes the open file -- its roots as
    spelled and through their links, what its scans met -- and starts over with every file opened or closed.

    :param queue: the task queue scans and removals are enqueued on.
    :param parent: optional Qt parent.
    :param rename_coordinator: what a scan holds each directory and record read under, so it never blocks a
        rename ([[mounts-and-storage#out-of-band]]).
    :param resource_events: the app's change feed (#376, #511), which keeps the cache current between scans: a rename
        rebases the rows it moved without reading them (:meth:`~rehuco_core.Catalog.follow`), and a file changed is
        checked against its row, which is read again only if the file moved on. Either way only the rows it touched
        are announced, by :attr:`rows_changed`. ``None`` leaves the cache to the scans alone.
    :param catalog: what the open file's cache is attached to (#417); every read of the cache and every change to it
        goes through there. The window's own, when given; a new one otherwise.
    :param notifiers: the open file's roots' file notifiers, kept in step with its roots; ``None`` watches nothing,
        for a catalog with no window around it.
    :param ask_split_copy: asked, with the file being opened and the one it was copied from, before the cache is
        touched, whether to give the copy an id of its own (#730): without one the copy would share its original's
        cache. ``None`` never asks, and a copy opens sharing it.
    :param confirm_switch: asked, before the cache is touched, whether a file may replace the open one (#798).
    """

    rehuco_path_changed: Signal = Signal(object)
    """Emitted with the open ``.rehuco``'s :class:`~pathlib.Path`, or ``None`` once none is open."""

    opened: Signal = Signal(object)
    """Emitted with the :class:`~rehuco_core.RehucoFile` just made current, before :attr:`roots_changed` says what it
    holds."""

    closing: Signal = Signal(object)
    """Emitted with the :class:`~rehuco_core.RehucoFile` about to be let go, while its cache is still open: what a
    dock remembers about a catalog, it remembers now."""

    roots_changed: Signal = Signal()
    """Which roots are shown changed -- a file opened, created or closed, a root added, edited or removed: nothing on
    disk moved, but the set of rows did as a whole, so whatever a dock shows of it is to be read again."""

    rows_changed: Signal = Signal(object)
    """Emitted with the ``set`` of cache row ids a change may have touched -- a rename, a file changed, a scan's
    end; only those are to be read again (#379, #511)."""

    scanned: Signal = Signal()
    """Emitted when scans ended, after :attr:`rows_changed`, whether or not they changed a row (#787)."""

    root_reachable: Signal = Signal(object, bool)
    """Emitted with a root's :class:`~uuid.UUID` and whether its folder can be reached, once the cache holds it
    (#511)."""

    def __init__(  # pylint: disable=too-many-arguments
        self,
        queue: TaskQueue,
        parent: QObject | None = None,
        *,
        rename_coordinator: RenameCoordinator = DEFAULT_RENAME_COORDINATOR,
        resource_events: ResourceEvents | None = None,
        catalog: Catalog | None = None,
        notifiers: RootNotifiers | None = None,
        ask_split_copy: Callable[[Path, Path], bool] | None = None,
        confirm_switch: Callable[[RehucoFile], bool] | None = None,
    ) -> None:
        super().__init__(parent)
        self.__copies: Final = CatalogCopies(CatalogStateStore())
        self.__ask_split_copy: Final = ask_split_copy
        self.__confirm_switch: Final = confirm_switch
        self.__catalog: Final = catalog if catalog is not None else Catalog(rename_coordinator)
        self.__rename_coordinator: Final = rename_coordinator
        self.__events: Final = resource_events
        self.__notifiers: Final = notifiers
        self.__listening_to_events = resource_events is not None
        self.__file: RehucoFile | None = None
        self.__mappings: RootMappings | None = None
        self.__load_error = ""
        self.__save_error = ""

        self.__jobs: Final = CatalogJobs(queue, self)
        self.__jobs.ended.connect(self.__on_jobs_ended)
        self.__clearing: Final = RootClears()

        shared_root_catalog_settings().temporary_folder_changed.connect(self.__announce_roots)
        self.__overlaps: Final = RootOverlaps(self)
        self.__verify: Final = RecordVerify(
            self.__catalog, rename_coordinator, resource_events, self.rows_changed, self
        )
        if resource_events is not None:
            resource_events.moved.connect(self.__on_moved)
            resource_events.changed.connect(self.__verify.on_files_changed)
            resource_events.accessed.connect(self.__verify.on_accessed)
            resource_events.root_stale.connect(self.scan_root)
            resource_events.root_reachable.connect(self.__on_root_reachable)

    # region the open file

    @property
    def file(self) -> RehucoFile | None:
        """The open ``.rehuco``, or ``None`` while none is open."""
        return self.__file

    @property
    def rehuco_path(self) -> Path | None:
        """The open ``.rehuco``'s path, or ``None`` while none is open."""
        return None if self.__file is None else self.__file.path

    @property
    def overlaps(self) -> RootOverlaps:
        """What the open file's roots overlap, for the main window's banner (#498)."""
        return self.__overlaps

    @property
    def cache_path(self) -> Path | None:
        """The open file's cache (``.rehudb``), which a job scanning into it opens itself; ``None`` while none is
        open."""
        return self.__catalog.cache_path

    @property
    def editable(self) -> bool:
        """Whether a file is open and its roots may be edited: not one newer than this build."""
        return self.__file is not None and self.__file.lock_reason is None

    @property
    def load_error(self) -> str:
        """Why the last :meth:`open_rehuco` or :meth:`new_rehuco` failed, in a sentence a reader can act on;
        empty before any failure."""
        return self.__load_error

    @property
    def save_error(self) -> str:
        """Why the last save of an edit of the roots failed, in a sentence a reader can act on; empty before any
        failure."""
        return self.__save_error

    def new_rehuco(self, path: Path) -> bool:
        """Create an empty ``.rehuco`` at ``path`` and open it, replacing the open one.

        :param path: where to write it.
        :returns: whether it was created and opened; ``False`` leaves the open file as it was, with
            :attr:`load_error` saying why, unless the switch was refused.
        """
        mappings = self.__load_mappings()
        if mappings is None:
            return False
        file = RehucoFile.new()
        # the cache first: a file written and then reported as not created would be a stray on disk that
        # the next New prompts to overwrite
        session = self.__open_cache(file, mappings)
        if session is None:
            return False
        try:
            file.save(path)
        except (OSError, ValueError) as error:
            return self.__fail(f"Could not create {path}: {error}")
        self.__copies.remember(file)
        return self.__adopt(file, session, mappings)

    def open_rehuco(self, path: Path) -> bool:
        """Open the ``.rehuco`` at ``path``, replacing the open one, and bring its cache in line with it.

        **A copy of another ``.rehuco`` is offered an id of its own first** (#730), since it would share its original's
        cache: its new id is saved into it, its view state copied from the original's, and its cache starts empty. A
        file moved or renamed is followed without a question. A copy left as it is is asked about at its next open.

        :param path: the file to open.
        :returns: whether it was opened; ``False`` leaves the open file as it was, with :attr:`load_error`
            saying why, unless the switch was refused -- also when a copy's new id could not be saved.
        """
        try:
            file = RehucoFile.load(path)
        except (OSError, RehucoFileError) as error:
            return self.__fail(f"Could not open {path}: {error}")
        if error := self.__copies.offer_split(file, self.__ask_split_copy):
            return self.__fail(error)
        mappings = self.__load_mappings()
        if mappings is None:
            return False
        map_known_roots(file, mappings)
        session = self.__open_cache(file, mappings)
        return session is not None and self.__adopt(file, session, mappings)

    def close_rehuco(self) -> None:
        """Close the open ``.rehuco`` and its cache. A no-op when none is open."""
        if self.__file is None:
            return
        self.__release_session()
        self.roots_changed.emit()
        self.rehuco_path_changed.emit(None)

    def detach(self) -> None:
        """Stop listening to the queue and the file announcements, and let the open file go -- the docks hear
        :attr:`closing` -- before the window goes ([[appendices.task-queue#teardown]]).

        Safe to call again: a window closed twice (the tray's hide, then a quit) detaches twice, and the second time
        there is nothing left to disconnect."""
        self.__jobs.detach()
        if self.__events is not None and self.__listening_to_events:
            self.__listening_to_events = False
            self.__events.moved.disconnect(self.__on_moved)
            self.__events.changed.disconnect(self.__verify.on_files_changed)
            self.__events.accessed.disconnect(self.__verify.on_accessed)
            self.__events.root_stale.disconnect(self.scan_root)
            self.__events.root_reachable.disconnect(self.__on_root_reachable)
        self.__release_session()
        self.__overlaps.stop()

    def __fail(self, message: str) -> bool:
        """Log and keep ``message`` as :attr:`load_error`.

        :param message: why the open or create failed.
        :returns: ``False``, so a caller can ``return self.__fail(...)``.
        """
        LOG.error(message)
        self.__load_error = message
        return False

    def __load_mappings(self) -> RootMappings | None:
        """Read this machine's mappings of every catalog's roots.

        :returns: them, or ``None`` with :attr:`load_error` saying why they could not be read.
        """
        path = config_folder() / ROOT_MAPPINGS_FILE_NAME
        try:
            return RootMappings.load(path)
        except (OSError, RootMappingsError) as error:
            self.__fail(f"Could not read the root mappings {path}: {error}")
            return None

    def __open_cache(self, file: RehucoFile, mappings: RootMappings) -> CatalogSession | None:
        """Open ``file``'s cache, named by its rehuco id, and bring its roots in line with the roots this machine
        reaches -- without making it current, so a file that then fails to open leaves the current one as it was.

        :param file: the file whose cache to open.
        :param mappings: this machine's mappings.
        :returns: what the catalog is to read; ``None`` when it cannot be read, or the file may not be switched to.
        """
        if self.__confirm_switch is not None and not self.__confirm_switch(file):
            return None
        try:
            path = rehudb_path(cache_folder(), file.rehuco_id)
            return self.__catalog.prepare(path, mappings.mapped(file), file.unreadable_files)
        except CatalogUnreadable as error:
            self.__fail(str(error))
            return None

    def __adopt(self, file: RehucoFile, session: CatalogSession, mappings: RootMappings) -> bool:
        """Make ``file`` and its cache's ``session`` the current ones, releasing the previous pair.

        The jobs still tracked are kept when the new file is the same catalog -- the same rehuco id, so the
        same cache -- which is what re-opening the open file from the recents is: its running scans still
        end in the cache now shown, and the rows must still be read again when they do.

        :param file: the file to show.
        :param session: its cache, reconciled.
        :param mappings: this machine's mappings.
        :returns: ``True``, for the callers that return this.
        """
        same_catalog = self.__file is not None and self.__file.rehuco_id == file.rehuco_id
        self.__release_session(keep_jobs=same_catalog)
        self.__file = file
        self.__mappings = mappings
        self.__catalog.attach(session)
        for root_id in self.__clearing:
            self.__catalog.hide(root_id)
        self.__follow_roots()
        self.__follow_overlaps(keep_scans=same_catalog)
        self.opened.emit(file)
        self.roots_changed.emit()
        self.rehuco_path_changed.emit(file.path)
        self.scan_unscanned_roots()
        return True

    def __release_session(self, *, keep_jobs: bool = False) -> None:
        """Say the open file is :attr:`closing`, close its cache, and forget the file.

        :param keep_jobs: whether to go on tracking the jobs this catalog enqueued -- only right when the cache
            about to be shown is the one they write to.
        """
        if self.__file is not None:
            self.closing.emit(self.__file)
        if self.__notifiers is not None:
            self.__notifiers.stop()
        self.__catalog.detach()
        self.__file = None
        self.__mappings = None
        if not keep_jobs:
            self.__jobs.forget()
            self.__clearing.forget()
            self.__overlaps.follow(None, ())

    def __follow_roots(self) -> None:
        """Watch exactly the roots of the open file this machine reaches."""
        cache_path = self.__catalog.cache_path
        if self.__notifiers is not None and self.__file is not None and cache_path is not None:
            self.__notifiers.follow(self.root_paths(), cache_path)

    def __follow_overlaps(self, *, keep_scans: bool) -> None:
        """Describe the overlaps of the roots this machine reaches from now on.

        :param keep_scans: whether what the scans reported still holds -- the same catalog, its roots edited.
        """
        roots = None if self.__file is None else self.mapped_roots()
        self.__overlaps.follow(roots, self.unreachable_roots(), keep_scans=keep_scans)

    # endregion

    # region reading the cache

    def rows(self, query: CatalogQuery, ids: set[int] | None = None) -> list[CatalogRow]:
        """The rows ``query`` matches under the roots the file lists.

        The catalog's calls block, so the agent makes them from workers: the browsers' loader calls this on the
        pool (:class:`~.catalog_rows_loader.CatalogRowsLoader`, #455), which is safe because it touches nothing here
        but the catalog, which any thread may call.

        :param query: a browser's query.
        :param ids: only these rows, for an update in place; every matching row when ``None``.
        :returns: the rows, in the cache's order; none while no catalog is open. A root removed from the file
            keeps its rows until its removal job has run, and they are not returned.
        :raises CatalogUnreadable: when the cache cannot be read.
        """
        return self.__catalog.query(query, ids=ids)

    def unreachable_roots(self) -> frozenset[UUID]:
        """The roots of the open file whose folder could not be reached when last looked at -- by its notifier or a
        scan (#511) -- or whose ``.rehuroot`` cannot be read (#577); none while no file is open, or no cache read."""
        try:
            roots = self.__catalog.roots()
        except CatalogUnreadable as error:
            LOG.error("%s", error)
            return frozenset()
        held = set() if self.__file is None else set(self.__file.unreadable_files)
        return frozenset(root.root_id for root in roots if root.reachable is False or root.root_file in held)

    def mapped_roots(self) -> tuple[MappedRoot, ...]:
        """The roots of the open file this machine reaches, in the file's order; none while none is open."""
        if self.__file is None or self.__mappings is None:
            return ()
        return self.__mappings.mapped(self.__file)

    def unmapped_root_ids(self) -> frozenset[UUID]:
        """The roots of the open file this machine does not reach -- not yet mapped, or skipped."""
        if self.__file is None or self.__mappings is None:
            return frozenset()
        return frozenset(root.root_id for root in self.__mappings.unmapped(self.__file))

    def unmapped_roots(self) -> tuple[RehucoRoot, ...]:
        """The roots of the open file nobody has said where to find on this machine -- what the mapping wizard asks
        about; those the user skipped are left out."""
        if self.__file is None or self.__mappings is None:
            return ()
        file, mappings = self.__file, self.__mappings
        return tuple(root for root in mappings.unmapped(file) if not mappings.skipped(root.root_id))

    def root_paths(self) -> dict[UUID, Path]:
        """Where each root of the open file is on this machine, by id; empty while none is open. A root not mapped
        here is not in it."""
        return {root.root_id: root.path for root in self.mapped_roots()}

    def resource_key(self, root_id: UUID, relative: str) -> ResourceKey | None:
        """What a resource is reached by: the **one place** a catalog row's ``(root_id, relative)`` becomes a
        document's key (#381, #414).

        Both the browsers' rows and the Roots view name a resource this way, and the preview and the browsers' opens
        go through here.

        :param root_id: the root the resource is under.
        :param relative: its path below the root, ``/``-separated, as the cache keeps it.
        :returns: the key, or ``None`` when the root is not one the open file lists -- or its folder is no absolute
            path, which only a hand-edited ``.rehuco`` produces and nothing here can reach.
        """
        root = self.root_paths().get(root_id)
        if root is None:
            return None
        try:
            return ResourceKey(root / relative)
        except ValueError:
            LOG.warning("The root %s of %s is not an absolute path; its resources cannot be reached", root, self.__file)
            return None

    def resource_type(self, record: Path) -> str | None:
        """The type the cache holds for a record, as an indexed lookup -- nothing is read from disk (#456).

        :param record: the ``.rehu`` or ``.tc``, by its absolute path.
        :returns: the type as the record spells it; ``None`` when the record is outside every root, or the cache has
            no row for it yet (it is read by the next scan) or cannot be read.
        """
        row = self.__row(record)
        return None if row is None else row.record.type

    def resource_uuid(self, record: Path) -> str | None:
        """The id the cache holds for a record, as an indexed lookup -- nothing is read from disk (#395).

        :param record: the ``.rehu`` or ``.tc``, by its absolute path.
        :returns: the id, ``""`` for a legacy record; ``None`` when the record is outside every root, or the cache has
            no row for it yet or cannot be read.
        """
        row = self.__row(record)
        return None if row is None else row.record.uuid

    def __row(self, record: Path) -> CatalogRow | None:
        """The cache's row for a record -- an indexed lookup, on the GUI thread until #455.

        :param record: the ``.rehu`` or ``.tc``, by its absolute path.
        :returns: its row, or ``None``.
        """
        try:
            return self.__catalog.row(ResourceKey(record))
        except ValueError:  # a relative path is no record of any root
            return None

    def find_by_uuid(self, uuid: str) -> list[CatalogRow]:
        """The cache's rows carrying ``uuid`` under the roots the file lists, each reached by :meth:`resource_key`.

        :param uuid: the record's id; an empty one finds nothing.
        :returns: the rows, in the cache's order; none while no catalog is open.
        :raises CatalogUnreadable: when the cache cannot be read.
        """
        return self.__catalog.find_by_uuid(uuid)

    def resource_count(self, root: MappedRoot) -> int:
        """How many resources the cache lists under ``root``; ``0`` when that cannot be read.

        :param root: one of the open file's roots.
        :returns: the count.
        """
        return self.__catalog.count(root.root_id)

    # endregion

    # region editing the roots

    def add_roots(self, candidates: Sequence[RootCandidate]) -> tuple[UUID, ...] | None:
        """Add roots to the open file, in order, map each one this machine reaches, and save once (#578).

        Each line is one :meth:`~rehuco_core.RootPlanner.plan` made, which read the files, resolved the locations and
        compared the folders through their links off the GUI thread: an existing ``.rehuroot`` joins as it is,
        mapped to where its location resolved, or unmapped; a folder becomes a new ``.rehuroot`` at the line's root
        file, with the line's label, layouts and fallbacks, mapped to the folder, its storage detected.

        :param candidates: the lines to add, each addable.
        :returns: the new roots' ids, in order; ``None`` with :attr:`save_error` saying why none was added -- no
            editable file open, a line the file refuses now, or the save failed. Either way the file shown is what is
            on disk.
        """
        file, mappings = self.__file, self.__mappings
        if file is None or mappings is None or file.lock_reason is not None:
            return None
        added: list[UUID] = []
        try:
            for line in candidates:
                if line.root is not None:
                    row = file.add_root_file(line.root)
                else:
                    row = file.add_root(
                        line.location,
                        line.label,
                        layouts=line.layouts,
                        fallbacks=line.fallbacks,
                        file=line.root_file,
                        temporary_folder=shared_root_catalog_settings().temporary_folder,
                    )
                added.append(file.roots[row].root_id)
                if line.folder is not None:
                    mappings.map(added[-1], line.folder)
        except ValueError as error:
            self.__save_error = str(error)
            self.__reload_from_disk(file)
            if self.__file is not None:
                self.__after_mapping_change()
            return None
        self.__save_mappings(mappings)
        # the mappings are kept even when the file is not saved: an entry for a root no catalog lists is never read
        return tuple(added) if self.commit_roots() else None

    def map_root(self, root_id: UUID, folder: Path) -> bool:
        """Say where this machine finds a root of the open file, and bring the cache and the watches in line.

        The ``.rehuco`` is not touched, so this works on a file newer than this build too.

        :param root_id: the root.
        :param folder: its folder on this machine.
        :returns: whether it was mapped; ``False`` with :attr:`save_error` saying why -- the root is not in the file
            or its root file cannot be read,
            the folder is inside or contains a mapped root, or the mappings could not be saved.
        """
        file, mappings = self.__file, self.__mappings
        if file is None or mappings is None or all(root.root_id != root_id or not root.readable for root in file.roots):
            return False
        others = tuple(root for root in self.mapped_roots() if root.root_id != root_id)
        overlap = RootOverlap.find(folder, others)
        if overlap is not None:
            self.__save_error = overlap.message
            return False
        mappings.map(root_id, folder)
        if not self.__save_mappings(mappings):
            return False
        self.__after_mapping_change()
        self.scan_root(root_id)
        return True

    def skip_roots(self, root_ids: Iterable[UUID]) -> bool:
        """Remember that the user chose not to map these roots on this machine, so opening the file does not ask again.

        :param root_ids: the roots.
        :returns: whether the mappings were saved; ``False`` with :attr:`save_error` saying why.
        """
        file, mappings = self.__file, self.__mappings
        if file is None or mappings is None:
            return False
        for root_id in root_ids:
            mappings.skip(root_id)
        return self.__save_mappings(mappings)

    def __save_mappings(self, mappings: RootMappings) -> bool:
        """Write this machine's mappings.

        :param mappings: the open file's mappings.
        :returns: whether they were saved; ``False`` with :attr:`save_error` saying why.
        """
        try:
            mappings.save()
        except OSError as error:
            LOG.error("Could not save the root mappings: %s", error)
            self.__save_error = f"Could not save the root mappings: {error}"
            return False
        return True

    def __after_mapping_change(self) -> None:
        """Bring the cache, the watches and the overlaps in line with a changed mapping, and say so."""
        self.__reconcile_cache()
        self.__follow_roots()
        self.__follow_overlaps(keep_scans=True)
        self.roots_changed.emit()

    def commit_roots(self) -> bool:
        """Save an edit made to :attr:`file`'s roots, bring the cache's copy of them in line, watch them, and say the
        :attr:`roots_changed`.

        On a failed save the in-memory edit is not what is on disk, so the file is read back -- or closed, when
        even that cannot be read -- and the edit is gone from the screen too.

        :returns: whether it was saved; ``False`` with :attr:`save_error` saying why.
        """
        saved = self.__save_file()
        self.__announce_roots()
        return saved

    def __announce_roots(self) -> None:
        """Bring the cache, the watches and the overlaps in line with the file as it is now -- after a save, or the
        read back of a failed one -- and say :attr:`roots_changed`. A root the edit made usable is mapped as at an
        open (#735)."""
        if self.__file is not None:
            map_known_roots(self.__file, cast(RootMappings, self.__mappings))
        self.__reconcile_cache()
        if self.__file is not None:
            self.__follow_roots()
            self.__follow_overlaps(keep_scans=True)
            self.roots_changed.emit()

    def adopt_root_file(self, root: RehurootFile) -> None:
        """Take a root's ``.rehuroot`` as the app just wrote it elsewhere -- a copy naming the root's temporary folder,
        or a rename of that -- and say :attr:`roots_changed`; ignored when the open file does not list it (#739).

        :param root: the file, as written.
        """
        if self.__file is not None and self.__file.adopt_root(root):
            self.__announce_roots()

    def tasks_of_root(self, root: MappedRoot | RehucoRoot, *, removal: bool) -> tuple[RootTask, ...]:
        """The tasks a change of a root offers a choice about, in the queue's order (#772).

        :param removal: whether it is to be removed, which concerns this catalog's tasks alone; else its folder changes.
        """
        held = root if isinstance(root, MappedRoot) or root.readable else self.__held_root(root)
        catalog = self.__catalog.cache_path if removal else None
        return () if held is None else self.__jobs.tasks_of_root(held.root_id, catalog)

    def relocate_root(self, row: int, folder: Path, tasks: RootTaskAnswer = NO_ROOT_TASK_CHOSEN) -> bool:
        """Point the root at ``row`` at another folder (#717): its location is rewritten in its ``.rehuroot``, this
        machine's mapping follows, and the cache starts over from the new folder -- what was found under the old one is
        cleared, and a scan of the new one recreates the records still there. The scan is queued as the clear's child
        (#767), so it never runs before the clear has succeeded; the root is kept out of view until the clear ends.

        The location is the root's identity, so every machine and every catalog listing the file hear of it: other
        machines keep their own mapping, keyed by the root's id, and go on using it until they map the root again.

        :param row: the root's place in the file.
        :param folder: its new folder on this machine.
        :param tasks: which of the tasks naming the root go (:meth:`tasks_of_root`), before the clear is queued.
        :returns: whether it was done; ``False`` with :attr:`save_error` saying why -- no editable file, a root that is
            unreadable or not mapped here, a folder that overlaps another root or holds one of the catalog's root files,
            or a file or mappings that could not be saved. The file and the mapping are then as they were.
        """
        file, mappings, cache_path = self.__file, self.__mappings, self.__catalog.cache_path
        if file is None or mappings is None or cache_path is None or file.lock_reason is not None:
            return False
        root = file.roots[row]
        old = mappings.mapping(root.root_id)
        if not root.readable or old is None:
            self.__save_error = f"{root.label or root.location} is not mapped on this machine: map it first."
            return False
        try:
            file.set_root_location(row, RootRelocation.location_for(file, root, folder, self.mapped_roots()))
        except ValueError as error:
            self.__save_error = str(error)
            return False
        mappings.map(root.root_id, folder)
        saved = self.__save_mappings(mappings)
        if saved:
            saved = self.__save_file()
        else:
            self.__reload_from_disk(file)
        if not saved:
            cause = self.__save_error
            mappings.map(root.root_id, old.path)
            self.__save_mappings(mappings)
            self.__save_error = cause
            self.__announce_roots()
            return False
        self.__jobs.drop_root_tasks(root.root_id, tasks)
        self.__clearing.began(root.root_id)
        self.__announce_roots()
        clear = ClearCatalogRootJob(cache_path, root.root_id, root_label=root.label or str(folder))
        self.scan_root(root.root_id, parent=self.__jobs.enqueue(clear, folder))
        return True

    def move_root_file(self, row: int, path: Path) -> bool:
        """Move the ``.rehuroot`` of the root at ``row`` to ``path`` and point the catalog at it (#717), in the order
        :meth:`RehucoFile.move_root_file <rehuco_core.RehucoFile.move_root_file>` keeps a working catalog in. The root
        is the same one, so its cached rows stay and now name the new file; this machine's mapping is not touched, so
        the root need not be mapped.

        :param row: the root's place in the file.
        :param path: where the root file goes; never inside a root this machine maps.
        :returns: whether it was moved; ``False`` with :attr:`save_error` saying why -- no editable file, a path inside
            a root, one already there or listed, an unreadable root, or a save that failed or was refused. The catalog
            is then as it was.
        """
        file = self.__file
        if file is None or file.lock_reason is not None:
            return False
        inside = RootOverlap.find(path, self.mapped_roots())
        if inside is not None:
            self.__save_error = inside.message
            return False
        try:
            saved = self.__save_file(lambda: file.move_root_file(row, path))
        except ValueError as error:
            self.__save_error = str(error)
            return False
        self.__announce_roots()
        return saved

    def remove_root(self, row: int, tasks: RootTaskAnswer = NO_ROOT_TASK_CHOSEN) -> bool:
        """Remove the root at ``row`` from the file, saving it at once, and its rows from the cache on the queue. Its
        ``.rehuroot`` and this machine's mapping of it stay: another catalog may list it (#577).

        :param row: the root's place in the file.
        :param tasks: which of the tasks naming the root go (:meth:`tasks_of_root`), before its rows' removal is queued.
        :returns: whether it was saved; ``False`` with :attr:`save_error` saying why.
        """
        file, mappings, cache_path = self.__file, self.__mappings, self.__catalog.cache_path
        if file is None or mappings is None or cache_path is None or file.lock_reason is not None:
            return False
        removed = file.remove_root(row)
        cached = removed if removed.readable else self.__held_root(removed)
        mapping = None if cached is None else mappings.mapping(cached.root_id)
        saved = self.__save_file()
        if saved and cached is not None:
            self.__catalog.hide(cached.root_id)
            self.__jobs.drop_root_tasks(cached.root_id, tasks, cache_path)
            where = cached.location if mapping is None else str(mapping.path)
            self.__jobs.enqueue(
                RemoveCatalogRootJob(cache_path, cached.root_id, root_label=cached.label or where), Path(where)
            )
        if self.__file is not None:
            self.__follow_roots()
            self.__follow_overlaps(keep_scans=True)
            self.roots_changed.emit()
        return saved

    def __save_file(self, write: Callable[[], None] | None = None) -> bool:
        """Write the edited file, reading it back from disk when that fails.

        :param write: what writes it; ``None`` saves the file. A write that does more than save -- the move of a root
            file -- must leave the file as it was when it raises.
        :returns: whether it was saved.
        :raises ValueError: ``write`` refused before it wrote anything.
        """
        file = self.__file
        if file is None:  # pragma: no cover  (only called with a file open)
            return False
        try:
            (write or file.save)()
        except RehucoChangedError:
            LOG.warning("%s was changed on disk since it was opened; it was read again.", file.path)
            self.__save_error = (
                f"{file.path} was changed on disk since it was opened, by another machine perhaps. "
                "It has been read again: make the edit again."
            )
            self.__reload_from_disk(file)
            return False
        except RehurootChangedError as error:
            LOG.warning("%s; the catalog was read again.", error)
            self.__save_error = (
                f"{error}, by another machine perhaps, since it was opened. It has been read again: "
                "make the edit again."
            )
            self.__reload_from_disk(file)
            return False
        except OSError as error:
            LOG.error("Could not save %s: %s", file.path, error)
            self.__save_error = f"Could not save {file.path}: {error}"
            self.__reload_from_disk(file)
            return False
        return True

    def __reload_from_disk(self, file: RehucoFile) -> None:
        """Replace an edited ``file`` that could not be saved with what is on disk, or close it when even that
        cannot be read.

        :param file: the file whose save failed.
        """
        path = file.path
        try:
            if path is None:  # pragma: no cover  (an open file always has a path)
                raise OSError("The file has no path.")
            self.__file = RehucoFile.load(path)
        except (OSError, RehucoFileError) as error:
            LOG.error("Could not read %s back: %s", path, error)
            self.close_rehuco()
            return
        # an open file always has its mappings
        map_known_roots(self.__file, cast(RootMappings, self.__mappings))

    def __reconcile_cache(self) -> None:
        """Bring the cache's roots in line with the file's after an edit, and show those roots; a failure is
        logged, since the next scan rebuilds the cache anyway."""
        if self.__file is not None:
            self.__catalog.reconcile(self.mapped_roots(), self.__file.unreadable_files)
            for root_id in self.__clearing:
                self.__catalog.hide(root_id)

    def __held_root(self, root: RehucoRoot) -> RehucoRoot | None:
        """A root whose ``.rehuroot`` cannot be read, as the cache's row of it knows it -- its id is in that file, its
        folder standing in for its location (#577).

        :param root: the root.
        :returns: it; ``None`` when the cache holds no row of it, or cannot be read.
        """
        try:
            row = None if root.file is None else self.__catalog.root_read_from(root.file)
        except CatalogUnreadable as error:
            LOG.error("%s", error)
            return None
        return None if row is None else RehucoRoot(row.root_id, row.label, str(row.path))

    # endregion

    # region scanning

    def scan(self) -> None:
        """Enqueue one scan job per root, as the user asks with *Scan*; a root whose scan is already waiting takes its
        priority instead."""
        for root in self.mapped_roots():
            self.scan_root(root.root_id, priority=PRIORITY_DEFAULT)

    def scan_unscanned_roots(self) -> None:
        """Enqueue a scan of every root of the open file whose cache row was never scanned (#541) -- what opening a
        ``.rehuco`` does, so a new or switched-to catalog fills without a click on Scan.

        A root already scanned is left to its notifier and verify-on-access; one that cannot be reached fails its scan
        as any does, and is scanned again when it is back (:class:`~rehuco_core.access.RootStale`). Asked twice is not
        asked again, so re-opening the open file while its scans run queues nothing more.
        """
        try:
            unscanned = [root.root_id for root in self.__catalog.roots() if root.scanned_at is None]
        except CatalogUnreadable as error:
            LOG.error("%s", error)
            return
        for root_id in unscanned:
            self.scan_root(root_id)

    def scan_root(self, root_id: UUID, *, parent: int | None = None, priority: int = PRIORITY_BACKGROUND) -> None:
        """Enqueue a scan of one root of the open file -- what a root whose notifier lost events gets (#511) --
        unless its scan is already waiting, which then takes the lower of the two priorities.

        :param root_id: the root; one the open file does not list, or this machine does not reach, is ignored.
        :param parent: the clear the scan waits for, queued even so: it wipes what a waiting scan finds (#717, #767).
        :param priority: how soon it runs: the app's own scans keep the default, one the user asks for passes
            :data:`~rehuco_core.PRIORITY_DEFAULT` ([[appendices.task-queue#priority]]).
        """
        cache_path = self.__catalog.cache_path
        root = next((root for root in self.mapped_roots() if root.root_id == root_id), None)
        if root is None or cache_path is None:
            return
        job = ScanCatalogRootJob(
            cache_path,
            root.root_id,
            root.path,
            root_label=root.label or str(root.path),
            coordinator=self.__rename_coordinator,
        )
        job.priority = priority
        self.__jobs.enqueue(job, root.path, parent=parent)

    def rebalance(self, root_ids: Collection[UUID], split_limit: int, join_limit: int) -> None:
        """Enqueue a balance of each root's buckets (#681), unless one with the same limits asked for in this session is
        unfinished; none while no file is open, since a root's bucketed folders are found by the records its cache
        holds.

        :param root_ids: the roots; one the open file does not list, or this machine does not reach, is ignored.
        :param split_limit: how many entries a folder holds before it is split.
        :param join_limit: how few entries a split folder's whole subtree holds to be joined.
        """
        cache_path = self.__catalog.cache_path
        if cache_path is None:
            return
        for root in self.mapped_roots():
            if root.root_id not in root_ids:
                continue
            self.__jobs.enqueue(
                RebalanceBucketsJob(
                    cache_path,
                    root.root_id,
                    root.path,
                    root_label=root.label or str(root.path),
                    split_limit=split_limit,
                    join_limit=join_limit,
                    excluded_patterns=shared_excluded_files_settings().excluded_file_patterns,
                    coordinator=self.__rename_coordinator,
                ),
                root.path,
            )

    def __on_jobs_ended(self, jobs: list[ScanCatalogRootJob | ClearCatalogRootJob]) -> None:
        """Say what the scans and clears among this catalog's jobs that ended changed (GUI thread): a scan changed only
        the records it found moved on, or gone, so only those rows are read again -- in place, the selection kept; a
        clear lets its root be shown again, empty until its scan fills it (#717).

        A removal says nothing: its root's rows left every view when it was removed from the file.

        :param jobs: the jobs that ended.
        """
        touched: set[int] = set()
        cleared = False
        for job in jobs:
            if isinstance(job, ScanCatalogRootJob):
                touched |= job.touched_rows
                self.__overlaps.scan_finished(job.required_root_id(), job.met_roots, job.hardlinked)
            else:
                self.__clearing.ended(job.required_root_id())
                cleared = True
        if self.__file is None:
            return
        if cleared:
            self.__reconcile_cache()
            self.roots_changed.emit()
        if touched:
            self.rows_changed.emit(touched)
        if any(isinstance(job, ScanCatalogRootJob) for job in jobs):
            self.scanned.emit()

    # endregion

    # region verify-on-access

    def verify_records(self, paths: Iterable[Path], *, key: Hashable) -> None:
        """Check each record's row against its file and bring the cache in line, off the GUI thread
        (:meth:`RecordVerify.verify_records <.record_verify.RecordVerify.verify_records>`, #487).

        :param paths: records' absolute paths; those that are no record, or under no root, are passed over.
        :param key: what the call is about -- a listed folder, an opened record -- for superseding.
        """
        self.__verify.verify_records(paths, key=key)

    def verify_listing(self, listed: ListedFolder) -> None:
        """Bring the cache in line with a Roots folder's listing, off the GUI thread
        (:meth:`RecordVerify.on_listed <.record_verify.RecordVerify.on_listed>`, #487, #645).

        :param listed: the listing.
        """
        self.__verify.on_listed(listed)

    # endregion

    # region what changed on disk

    def __on_moved(self, moved_keys: KeyRelocation) -> None:
        """Rebase the rows a rename moved, reading no record, and announce them (#376, #379).

        A scan still running under a renamed folder already reads on under the new name (its tracked
        locations were rewritten by the coordinator), so its rows land under the paths this rebased the old
        ones to.

        :param moved_keys: the rename's executed plan.
        """
        # the rows moving, and any stale one at a destination the rebase drops; they keep their ids
        affected = self.__catalog.follow(moved_keys)
        if affected:
            self.rows_changed.emit(affected)

    def __on_root_reachable(self, root_id: UUID, reachable: bool) -> None:
        """Write what a root's notifier says of its folder into the cache (#511).

        :param root_id: the root.
        :param reachable: whether its folder can be reached.
        """
        self.__catalog.mark_reachable(root_id, reachable)
        self.root_reachable.emit(root_id, reachable)

    # endregion
