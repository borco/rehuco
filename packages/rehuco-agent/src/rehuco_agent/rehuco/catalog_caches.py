"""The catalog caches this machine keeps, the ones no catalog opens any more, and removing those the owner chooses
(#731, [[data-model#local-file-trio]]).

A ``.rehudb`` is named by its ``.rehuco``'s id, so it outlives the file it was built for: a deleted ``.rehuco``, or one
given another id (#730), leaves its cache in the cache folder with nothing to say so. The path an id was last opened
from is remembered in the catalog's state (:attr:`~rehuco_agent.settings.catalog_state_store.CatalogState.rehuco_path`),
and whether that file is still there, and still holds the id, is what tells an orphan from a cache in use.
"""

import logging
import os
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final
from uuid import UUID

from borco_core import Presence, device_of, presence_of
from rehuco_core import (
    REHUDB_SUFFIX,
    SIDECAR_SUFFIXES,
    Deleter,
    RehucoFile,
    RehucoFileError,
    count_unreachable_roots,
    rehudb_path,
)

from ..settings.catalog_state_store import CATALOG_STATE_FOLDER, CatalogStateStore
from ..settings.persistent_settings import cache_folder, config_folder

LOG: Final = logging.getLogger(__name__)

VIEW_STATE_SUFFIX: Final = ".json"
"""What a catalog's view-state file is named after its id, in the state folder."""


class CacheStatus(StrEnum):
    """What a cache's ``.rehuco`` is found to be; the value is what the page says."""

    OPEN = "Open"
    """The catalog open now. Never read from disk: it is whichever row the open catalog's id names."""

    IN_USE = "In use"
    """The ``.rehuco`` it was last opened from is there and still holds the id."""

    NOT_RECORDED = "Orphan: not recorded"
    """No ``.rehuco`` was ever remembered for the id, so none can open it."""

    FILE_GONE = "Orphan: file gone"
    """The drive or share answered and the ``.rehuco`` is not on it."""

    ANOTHER_ID = "Orphan: another id"
    """The ``.rehuco`` is there and holds another id now, so it opens another cache."""

    CANNOT_CHECK = "Can't check"
    """The ``.rehuco``'s drive or share does not answer, or the file cannot be read: nothing is known."""

    @property
    def is_orphan(self) -> bool:
        """Whether no ``.rehuco`` can open this cache any more, which is known only for these three."""
        return self in (CacheStatus.NOT_RECORDED, CacheStatus.FILE_GONE, CacheStatus.ANOTHER_ID)


@dataclass(frozen=True, slots=True)
class CatalogCacheEntry:  # pylint: disable=too-many-instance-attributes  # one cache, as a read found it
    """One cache as a read of the cache folder found it."""

    rehuco_id: UUID
    """The id naming the cache."""

    size: int
    """The ``.rehudb`` and its ``-wal`` and ``-shm``, in bytes."""

    last_used: float
    """The newest modification time of those files and the view-state file, as a timestamp."""

    rehuco_path: Path | None
    """The ``.rehuco`` the id was last opened from; ``None`` when none was remembered."""

    status: CacheStatus
    """What became of that file; never :attr:`CacheStatus.OPEN`."""

    reason: str
    """Why the file cannot be checked, for :attr:`CacheStatus.CANNOT_CHECK`; empty otherwise."""

    has_view_state: bool
    """Whether the catalog's view-state file (browsers, layout, the Roots row) exists."""

    offline_roots: int
    """The roots the cache holds rows for that were not reachable at the last scan, whose rows come back only when
    they are reachable again; ``0`` for the open catalog's, which is not asked."""

    @property
    def status_text(self) -> str:
        """The status as the page says it, with the reason a file cannot be checked."""
        return f"{self.status}: {self.reason}" if self.reason else str(self.status)


class CatalogCaches:
    """The ``.rehudb`` files of one cache folder, read and removed.

    :param cache_dir: the folder the ``.rehudb`` files are in.
    :param state_dir: the folder each catalog's view-state file is in.
    :param store: where the path each id was last opened from is remembered.
    """

    def __init__(self, cache_dir: Path, state_dir: Path, store: CatalogStateStore) -> None:
        self.__cache_dir: Final = cache_dir
        self.__state_dir: Final = state_dir
        self.__store: Final = store

    @classmethod
    def for_this_app(cls) -> CatalogCaches:
        """The caches of this run, in the folders the app keeps them in.

        :returns: them.
        """
        return cls(cache_folder(), config_folder() / CATALOG_STATE_FOLDER, CatalogStateStore())

    def read(self, open_id: UUID | None = None) -> tuple[CatalogCacheEntry, ...]:
        """Find every cache and what became of the ``.rehuco`` it was built for. Blocks on a drive or share that does
        not answer, so it is called off the GUI thread.

        :param open_id: the open catalog's id, whose cache is not opened to count its offline roots.
        :returns: the caches, newest first; a file whose name is not an id is not one of them.
        :raises OSError: the cache folder could not be listed.
        """
        entries = [
            self.__entry_of(path, rehuco_id, open_id)
            for path in self.__cache_dir.glob(f"*{REHUDB_SUFFIX}")
            if (rehuco_id := self.__id_of(path)) is not None
        ]
        return tuple(sorted(entries, key=lambda entry: entry.last_used, reverse=True))

    def remove(self, entry: CatalogCacheEntry, deleter: Deleter, open_id: UUID | None, *, view_state: bool) -> None:
        """Remove a cache, its ``-wal`` and ``-shm`` first and the ``.rehudb`` after them: a ``-wal`` left beside a
        removed ``.rehudb`` would be replayed into the next cache made under that name.

        The first file that cannot be removed stops this cache, which is left as far as it got; a file already gone is
        skipped.

        :param entry: the cache.
        :param deleter: how a file is made to go: the Recycle Bin or a plain delete.
        :param open_id: the open catalog's id, whose cache is never removed.
        :param view_state: whether to remove the catalog's view-state file too: its browsers, their layout and the
            Roots row.
        :raises ValueError: ``entry`` is the open catalog's cache.
        :raises NoTrashBinError: ``deleter`` has no bin for a file and the permanent delete was refused.
        :raises OSError: a file could not be removed.
        """
        if entry.rehuco_id == open_id:
            raise ValueError(f"The cache of the open catalog {entry.rehuco_id} is not removed.")
        for path in self.files_of(entry.rehuco_id, view_state=view_state):
            if path.exists():
                deleter.delete(path)

    def files_of(self, rehuco_id: UUID, *, view_state: bool) -> tuple[Path, ...]:
        """The files a removal takes, in the order it takes them.

        :param rehuco_id: the catalog's id.
        :param view_state: whether its view-state file is among them.
        :returns: the ``-wal``, the ``-shm``, the ``.rehudb`` and, if asked, the view-state file.
        """
        database = rehudb_path(self.__cache_dir, rehuco_id)
        files = [database.with_name(database.name + suffix) for suffix in SIDECAR_SUFFIXES]
        files.append(database)
        if view_state:
            files.append(self.__view_state_of(rehuco_id))
        return tuple(files)

    def __view_state_of(self, rehuco_id: UUID) -> Path:
        """Where a catalog's view-state file is.

        :param rehuco_id: the catalog's id.
        :returns: its path, whether or not it exists.
        """
        return self.__state_dir / f"{rehuco_id}{VIEW_STATE_SUFFIX}"

    @staticmethod
    def __id_of(path: Path) -> UUID | None:
        """The id a ``.rehudb`` is named by.

        :param path: a file of the cache folder.
        :returns: the id; ``None`` when the name is not one :func:`~rehuco_core.rehudb_path` makes.
        """
        try:
            rehuco_id = UUID(path.stem)
        except ValueError:
            return None
        return rehuco_id if str(rehuco_id) == path.stem else None

    def __entry_of(self, path: Path, rehuco_id: UUID, open_id: UUID | None) -> CatalogCacheEntry:
        """Describe one cache.

        :param path: its ``.rehudb``.
        :param rehuco_id: the id naming it.
        :param open_id: the open catalog's id.
        :returns: the entry.
        """
        remembered = self.__store.load(rehuco_id).rehuco_path
        status, reason = self.__status_of(rehuco_id, remembered)
        state_file = self.__view_state_of(rehuco_id)
        found = {
            file: stat
            for file in (*self.files_of(rehuco_id, view_state=False), state_file)
            if (stat := self.__stat(file)) is not None
        }
        return CatalogCacheEntry(
            rehuco_id,
            sum(stat.st_size for file, stat in found.items() if file != state_file),
            max((stat.st_mtime for stat in found.values()), default=0.0),
            remembered,
            status,
            reason,
            has_view_state=state_file in found,
            offline_roots=0 if rehuco_id == open_id else count_unreachable_roots(path),
        )

    @staticmethod
    def __stat(path: Path) -> os.stat_result | None:
        """Look at one file of a cache.

        :param path: the file.
        :returns: what is known of it; ``None`` when it is not there, as a ``-wal`` is not once the cache is closed, or
            cannot be looked at.
        """
        try:
            return path.stat()
        except OSError as error:
            if not isinstance(error, FileNotFoundError):
                LOG.debug("The cache file %s cannot be looked at: %s", path, error)
            return None

    @staticmethod
    def __status_of(rehuco_id: UUID, remembered: Path | None) -> tuple[CacheStatus, str]:
        """What became of the ``.rehuco`` an id was last opened from.

        :param rehuco_id: the id.
        :param remembered: the file it was last opened from.
        :returns: the status, and why the file cannot be checked when that is the status.
        """
        if remembered is None:
            return CacheStatus.NOT_RECORDED, ""
        presence = presence_of(remembered)
        if presence is Presence.GONE:
            return CacheStatus.FILE_GONE, ""
        if presence is Presence.OFFLINE:
            device = device_of(remembered)
            return CacheStatus.CANNOT_CHECK, f"{device.host or device.root} does not answer"
        try:
            holds = RehucoFile.load(remembered).rehuco_id
        except (OSError, RehucoFileError) as error:
            LOG.debug("The remembered catalog %s cannot be read: %s", remembered, error)
            return CacheStatus.CANNOT_CHECK, f"{remembered.name} cannot be read"
        return (CacheStatus.IN_USE if holds == rehuco_id else CacheStatus.ANOTHER_ID), ""
