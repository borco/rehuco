"""The Root Catalog on this machine, over a ``.rehudb`` (#417): its roots, a query over its rows, one row, a root's
size, and the upkeep that keeps it current between scans."""

import logging
import sqlite3
from collections.abc import Collection, Iterable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Final
from uuid import UUID

from ..rehudb import CatalogCache, CatalogQuery, CatalogRoot, CatalogRow, ChangedLicenseGroup, WatchedRow
from ..rehudb_updates import CatalogRecordUpdater, LastWatchedFinding, RecordCheck, RecordFinding
from ..rename_coordination import DEFAULT_RENAME_COORDINATOR, RenameCoordinator
from ..root_mappings import MappedRoot
from .catalog_ops import CatalogSession, CatalogUnreadable
from .key_relocation import KeyRelocation
from .keys import ResourceKey

LOG: Final = logging.getLogger(__name__)


class Catalog:  # pylint: disable=too-many-public-methods  # the reads and upkeep of one cache
    """The catalog read from a cache file on this machine.

    **Every call opens the cache for its own duration, on the calling thread**: a connection is one thread's
    ([[data-model#cache-schema]]), so any thread may call, and nothing is held between calls. Opening is a connect and
    a version check. What it reads -- :class:`CatalogSession` -- is swapped whole, so a call racing a swap sees the
    old session or the new one, never half of each. **The session has one writer**: :meth:`attach`, :meth:`detach`,
    :meth:`reconcile` and :meth:`hide` are read-modify-writes made from one thread -- the agent's GUI thread -- while
    the reads run anywhere.

    While nothing is attached, reads answer empty. Reads that cannot open the cache raise
    :class:`~rehuco_core.access.CatalogUnreadable`; the upkeep below logs and answers nothing, since the next scan
    rebuilds what it missed.

    :param coordinator: what a record read for the cache is held under, so it never blocks a rename
        ([[mounts-and-storage#out-of-band]]).
    """

    def __init__(self, coordinator: RenameCoordinator = DEFAULT_RENAME_COORDINATOR) -> None:
        self.__coordinator: Final = coordinator
        self.__session: CatalogSession | None = None

    # region reading the catalog

    def roots(self) -> tuple[CatalogRoot, ...]:
        """The view's roots, in the ``.rehuco``'s order.

        :returns: the roots; none while nothing is attached.
        :raises CatalogUnreadable: when the cache cannot be read.
        """
        session = self.__session
        if session is None:
            return ()
        try:
            with CatalogCache.open(session.cache_path) as cache:
                return tuple(root for root in cache.roots() if root.root_id in session.root_ids)
        except (OSError, sqlite3.Error) as error:
            raise CatalogUnreadable(f"Could not read the roots of {session.cache_path}: {error}") from error

    def root_read_from(self, root_file: Path) -> CatalogRoot | None:
        """The view's root last read from ``root_file`` -- how a root whose ``.rehuroot`` can no longer be read, its id
        being in it, is still found (#577).

        :param root_file: the ``.rehuroot``.
        :returns: the root; ``None`` when no root of the view was read from it.
        :raises CatalogUnreadable: when the cache cannot be read.
        """
        return next((root for root in self.roots() if root.root_file == root_file), None)

    def query(self, query: CatalogQuery, *, ids: Collection[int] | None = None) -> list[CatalogRow]:
        """The rows ``query`` matches under the view's roots.

        :param query: a browser's query.
        :param ids: only these rows, for an update in place; every matching row when ``None``.
        :returns: the rows, in the cache's order; none while nothing is attached. A root the view dropped keeps its
            rows in the cache until its removal job has run, and they are not returned.
        :raises CatalogUnreadable: when the cache cannot be read.
        """
        session = self.__session
        if session is None:
            return []
        try:
            with CatalogCache.open(session.cache_path) as cache:
                return [row for row in cache.rows(query, ids=ids) if row.root_id in session.root_ids]
        except (OSError, sqlite3.Error) as error:
            raise CatalogUnreadable(f"Could not read the catalog {session.cache_path}: {error}") from error

    def row(self, key: ResourceKey) -> CatalogRow | None:
        """One resource's row, as an indexed lookup -- nothing is read from disk (#456, #395).

        :param key: the record, a ``.rehu`` or a legacy ``.tc``.
        :returns: its row; ``None`` for a key outside every root of the view, a record the cache has no row for yet
            (the next scan reads it), or a cache that cannot be read -- the last logged.
        """
        session = self.__session
        if session is None:
            return None
        try:
            with CatalogCache.open(session.cache_path) as cache:
                location = cache.locate(key.path)
                if location is None or location.root.root_id not in session.root_ids:
                    return None
                # the ids are the rows at or beneath the path under every root holding it: a scan no longer enters
                # another root (#498), but a file opened nesting may hold an outer row a scan before that left, and
                # the one asked for is the innermost root's, which locate chose
                ids = cache.resource_ids([key.path])
                rows = cache.rows(ids=ids) if ids else []
        except (OSError, sqlite3.Error) as error:
            LOG.error("Could not read the row of %s from the cache: %s", key, error)
            return None
        return next((row for row in rows if row.root_id == location.root.root_id), None)

    def find_by_site_id(self, site: str, site_id: str, root_id: UUID) -> CatalogRow | None:
        """The record of a store's item in a root of the view, found by the store's own id ([[assets#site-id]]) -- how
        a library scan's log line finds its record again after the record was moved (#700).

        :param site: the source's site, matched ignoring ASCII case.
        :param site_id: the store's id for the item.
        :param root_id: the root; one the view does not list finds nothing.
        :returns: the row; ``None`` when there is none, or while nothing is attached.
        :raises CatalogUnreadable: when the cache cannot be read.
        """
        session = self.__session
        if session is None or root_id not in session.root_ids:
            return None
        try:
            with CatalogCache.open(session.cache_path) as cache:
                return next(iter(cache.find_by_site_id(site, site_id, root_id)), None)
        except (OSError, sqlite3.Error) as error:
            raise CatalogUnreadable(f"Could not read the catalog {session.cache_path}: {error}") from error

    def find_by_uuid(self, uuid: str) -> list[CatalogRow]:
        """The records carrying ``uuid`` under the view's roots ([[plugins#bookmarks]]).

        :param uuid: the record's id; an empty one finds nothing.
        :returns: the rows, in the cache's order; empty when none matches, or while nothing is attached.
        :raises CatalogUnreadable: when the cache cannot be read.
        """
        session = self.__session
        if session is None or not uuid:
            return []
        try:
            with CatalogCache.open(session.cache_path) as cache:
                return [row for row in cache.find_by_uuid(uuid) if row.root_id in session.root_ids]
        except (OSError, sqlite3.Error) as error:
            raise CatalogUnreadable(f"Could not read the catalog {session.cache_path}: {error}") from error

    def last_watched(self, username: str, limit: int) -> list[WatchedRow]:
        """The tutorials under the view's roots a user watched last (#794, [[nodes#web-pages]]).

        :param username: the user.
        :param limit: how many at most.
        :returns: the tutorials, the most recent first; none while nothing is attached.
        :raises CatalogUnreadable: when the cache cannot be read.
        """
        session = self.__session
        if session is None:
            return []
        try:
            with CatalogCache.open(session.cache_path) as cache:
                return cache.last_watched(username, limit, session.root_ids)
        except (OSError, sqlite3.Error) as error:
            raise CatalogUnreadable(f"Could not read the catalog {session.cache_path}: {error}") from error

    def changed_license_groups(self, licenses: Collection[str] | None = None) -> list[ChangedLicenseGroup]:
        """The records under the view's roots holding a license whose store text changed since they read it, grouped
        by license, address and original text (#724).

        :param licenses: only these license ids; every one when ``None``.
        :returns: the groups (:meth:`~rehuco_core.rehudb.CatalogCache.changed_license_groups`); none while nothing is
            attached.
        :raises CatalogUnreadable: when the cache cannot be read.
        """
        session = self.__session
        if session is None:
            return []
        try:
            with CatalogCache.open(session.cache_path) as cache:
                return cache.changed_license_groups(session.root_ids, licenses)
        except (OSError, sqlite3.Error) as error:
            raise CatalogUnreadable(f"Could not read the catalog {session.cache_path}: {error}") from error

    def count(self, root_id: UUID) -> int:
        """How many resources the cache lists under a root -- what removing it would drop.

        :param root_id: the root.
        :returns: the count, ``.rehu`` and legacy ``.tc`` alike; ``0`` while nothing is attached or when the cache
            cannot be read -- the latter logged.
        """
        session = self.__session
        if session is None:
            return 0
        try:
            with CatalogCache.open(session.cache_path) as cache:
                return cache.resource_count(root_id)
        except (OSError, sqlite3.Error) as error:
            LOG.error("Could not count the cached entries of the root %s: %s", root_id, error)
            return 0

    # endregion

    # region the session

    @property
    def cache_path(self) -> Path | None:
        """The cache file read now, which the jobs scanning into it open themselves (#427); ``None`` while nothing is
        attached."""
        session = self.__session
        return None if session is None else session.cache_path

    @staticmethod
    def prepare(cache_path: Path, roots: Sequence[MappedRoot], held_files: Collection[Path] = ()) -> CatalogSession:
        """Open a cache, bring its roots in line with a ``.rehuco``'s, and describe the session over it -- without
        attaching it, so a file that then fails to open leaves the attached one as it was.

        :param cache_path: the cache file; created when missing.
        :param roots: the ``.rehuco``'s roots this machine reaches, in its order.
        :param held_files: the ``.rehuroot`` files the ``.rehuco`` lists and cannot read, whose roots' rows are kept and
            listed, as an offline root's are (:meth:`~rehuco_core.rehudb.CatalogCache.reconcile_roots`).
        :returns: the session.
        :raises CatalogUnreadable: when the cache could not be opened or reconciled.
        """
        try:
            cache = CatalogCache.open(cache_path)
        except (OSError, sqlite3.Error) as error:
            raise CatalogUnreadable(f"Could not open the cache of {cache_path}: {error}") from error
        try:
            with cache:
                held = cache.reconcile_roots(roots, held_files)
        except sqlite3.Error as error:
            raise CatalogUnreadable(f"Could not read the cache of {cache_path}: {error}") from error
        return CatalogSession(cache_path, frozenset(root.root_id for root in roots) | held)

    def attach(self, session: CatalogSession) -> None:
        """Read through ``session`` from now on, replacing the one attached.

        :param session: what :meth:`prepare` returned.
        """
        self.__session = session

    def detach(self) -> None:
        """Read nothing from now on. A no-op when nothing is attached."""
        self.__session = None

    def reconcile(self, roots: Sequence[MappedRoot], held_files: Collection[Path] = ()) -> None:
        """Bring the cache's roots in line with the ``.rehuco``'s after an edit, and show those roots. A failure is
        logged: the next scan rebuilds the cache anyway.

        :param roots: the ``.rehuco``'s roots this machine reaches, in its order. A no-op while nothing is attached.
        :param held_files: the ``.rehuroot`` files the ``.rehuco`` lists and cannot read (:meth:`prepare`).
        """
        session = self.__session
        if session is None:
            return
        try:
            self.__session = self.prepare(session.cache_path, roots, held_files)
        except CatalogUnreadable as error:
            LOG.error("Could not update the cache %s: %s", session.cache_path, error.__cause__ or error)
            self.__session = replace(session, root_ids=frozenset(root.root_id for root in roots))

    def hide(self, root_id: UUID) -> None:
        """Stop listing a root at once, while the job removing its rows is still to run.

        :param root_id: the root.
        """
        session = self.__session
        if session is not None:
            self.__session = replace(session, root_ids=session.root_ids - {root_id})

    # endregion

    # region keeping the cache current between scans

    def follow(self, relocation: KeyRelocation) -> set[int]:
        """Rebase the rows a rename moved, reading no record (#376, #379).

        :param relocation: the rename's executed plan.
        :returns: the ids of the rows it may have touched -- those moving, and any stale one at a destination the
            rebase drops; empty when nothing moved.
        """
        pairs = relocation.to_local().pairs
        session = self.__session
        if session is None or not pairs:
            return set()
        try:
            with CatalogCache.open(session.cache_path) as cache:
                affected = cache.resource_ids([path for pair in pairs for path in pair])
                moved = cache.apply_relocation(pairs)
        except (OSError, sqlite3.Error) as error:
            LOG.error("Could not follow a rename in the cache %s: %s", session.cache_path, error)
            return set()
        return affected if moved else set()

    def plan_verify(self, keys: Iterable[ResourceKey]) -> list[RecordCheck]:
        """What verify-on-access is to compare with the disk, read from the cache alone (#487).

        :param keys: the records; any that is no record or is under no root is passed over.
        :returns: one check per record; none when the cache cannot be read -- logged.
        """
        paths = [key.path for key in keys]
        session = self.__session
        if session is None or not paths:
            return []
        try:
            with CatalogCache.open(session.cache_path) as cache:
                return CatalogRecordUpdater(cache, coordinator=self.__coordinator).plan(paths)
        except (OSError, sqlite3.Error) as error:
            LOG.error("Could not read the cache %s to verify records: %s", session.cache_path, error)
            return []

    def apply_verify(
        self, findings: Sequence[RecordFinding], last_watched: Sequence[LastWatchedFinding] = ()
    ) -> tuple[set[int], set[Path]]:
        """Write what the disk showed into the cache.

        :param findings: what :func:`~rehuco_core.check_records` found for the checks :meth:`plan_verify` planned.
        :param last_watched: what it found in the records' per-user sidecars (#794). They change nothing a row shows, so
            a record found here alone is in neither answer.
        :returns: the ids of the rows it may have touched and the paths whose rows changed; empty when the cache
            cannot be written -- logged.
        """
        session = self.__session
        if session is None or not (findings or last_watched):
            return set(), set()
        paths = [finding.check.path for finding in findings]
        try:
            with CatalogCache.open(session.cache_path) as cache:
                affected = cache.resource_ids(paths)
                updater = CatalogRecordUpdater(cache, coordinator=self.__coordinator)
                changed = updater.apply(findings)
                updater.apply_last_watched(last_watched)
                affected |= cache.resource_ids(paths)
        except (OSError, sqlite3.Error) as error:
            LOG.error("Could not update the cache %s: %s", session.cache_path, error)
            return set(), set()
        return affected, changed

    def reread(self, paths: Sequence[Path]) -> set[int]:
        """Read records a job of this app just wrote into their rows, on the job's thread, as a scan reads the records
        it writes (#724): what is found through the cache is current once the job ends, not once the file notifier
        catches up.

        :param paths: the records' absolute paths; one under no root is passed over.
        :returns: the ids of the rows read, for the browsers to read again; empty when the cache cannot be written --
            logged, and the notifier's change brings it in line.
        """
        session = self.__session
        if session is None or not paths:
            return set()
        try:
            with CatalogCache.open(session.cache_path) as cache:
                updater = CatalogRecordUpdater(cache, coordinator=self.__coordinator)
                for path in paths:
                    updater.upsert(path)
                return cache.resource_ids(paths)
        except (OSError, sqlite3.Error) as error:
            LOG.error("Could not update the cache %s: %s", session.cache_path, error)
            return set()

    def record_paths(self, keys: Iterable[ResourceKey]) -> list[Path]:
        """The records the cache holds at or beneath each key -- a changed record itself, or what a folder deleted or
        replaced outside the app held -- for :meth:`plan_verify` to check (#511).

        :param keys: files or folders; one under no root adds nothing.
        :returns: the records' absolute paths, each once; none when the cache cannot be read -- logged.
        """
        paths = [key.path for key in keys]
        session = self.__session
        if session is None or not paths:
            return []
        try:
            with CatalogCache.open(session.cache_path) as cache:
                return cache.record_paths(paths)
        except (OSError, sqlite3.Error) as error:
            LOG.error("Could not read the cache %s: %s", session.cache_path, error)
            return []

    def records_beneath(self, folder: ResourceKey) -> list[Path]:
        """The records the cache holds beneath a folder that was just listed, for the listing to be compared with
        (#645). **A root's own folder stands for every record of the root** -- which :meth:`record_paths` passes over,
        since a root a change event names may be away, where a folder that listed is there.

        :param folder: the listed folder; one under no root answers nothing.
        :returns: the records' absolute paths, each once; none when the cache cannot be read -- logged.
        """
        session = self.__session
        if session is None:
            return []
        try:
            with CatalogCache.open(session.cache_path) as cache:
                found = dict.fromkeys(cache.record_paths([folder.path]))
                for root in cache.roots():
                    if ResourceKey(root.path) == folder:
                        relatives = cache.signatures(root.root_id)
                        found.update(dict.fromkeys(root.path.joinpath(*relative.split("/")) for relative in relatives))
                return list(found)
        except (OSError, sqlite3.Error) as error:
            LOG.error("Could not read the cache %s: %s", session.cache_path, error)
            return []

    def mark_reachable(self, root_id: UUID, reachable: bool) -> None:
        """Record whether a root's folder can be reached, as its file notifier says (#511); a failure is logged.

        :param root_id: the root.
        :param reachable: whether it can be reached.
        """
        session = self.__session
        if session is None or root_id not in session.root_ids:
            return
        try:
            with CatalogCache.open(session.cache_path) as cache:
                cache.mark_root_reachable(root_id, reachable)
        except (OSError, sqlite3.Error) as error:
            LOG.error("Could not update the cache %s: %s", session.cache_path, error)

    # endregion
