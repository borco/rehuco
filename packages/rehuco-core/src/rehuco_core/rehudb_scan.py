"""A scan of one ``.rehuco`` root: every record under it, read for the catalog cache
([[data-model#scan-and-staleness]], [[data-model#cache-schema]], #372).

**Incremental by default** (#373): given the root's cached rows, a record whose stat signature (modification
time and size) still matches is not opened, and only what changed is read. Without them, which is a first scan,
every record is. Either way the result is the root's whole content, so what was not found is swept.

**Parse on find.** Each directory's records are read as soon as its listing closes, so progress is a running
count rather than a percentage over a total nobody has yet -- a first scan cannot know one, and a walk that
collected before it read would only exist to invent it. A later scan reports against the previous one's total
instead (:class:`~rehuco_core.ScanCatalogRootJob`), an estimate that is right when little changed.

**A root is wholly online or wholly offline** ([[mounts-and-storage#offline-mounts]], #245). One that does not
list is *offline* and the scan says so without reading anything, so its cached rows survive rather than being
read as an empty folder. One that lists is *online*, and then what the scan did not find is gone -- including
the contents of a branch that would not list, which is named in the result but not kept. The root is probed
once more when the walk ends; if it went away meanwhile, the whole result is marked as such and is not
applied, since a scan cannot tell a mount dropping mid-walk from folders that really are gone.

**It never blocks a rename** ([[data-model#cache-schema]]). Each listing, and each record read, is one chunk
inside the rename coordinator's hold, closed before the next; the directories still to visit and the records
already read are tracked locations, so a folder renamed mid-scan lands in the result under its new name.

**An unreadable record is reported, not fatal**: it gets a row carrying the reason, and the scan goes on.

**A record has one row** (#498). The scan never enters another root of the catalog
(:class:`~rehuco_core.root_fence.RootFence`), so the inner root keeps its records however a nesting arose, and the
roots it met are named in the result. A record whose file has more than one name -- a hardlink -- is read for its
identity, and a second name of a file already found is dropped, the smaller path kept
(:class:`~rehuco_core.HardlinkedRecord`); the identities go to the cache, which keeps one row across roots too.
"""

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path
from typing import Any, Final
from uuid import UUID

import xxhash

from .rehu_catalog import CatalogCheckpoint, CatalogScanner
from .rehu_document import SITE_ID_KEY, RehuDocument, author_name
from .rehu_locks import coerced_str, coerced_str_list
from .rehu_parse_limits import oversized_file_reason
from .rehudb import (
    CatalogLicenseCheck,
    CatalogRecord,
    CatalogRoot,
    LastWatched,
    RecordKind,
    RecordSignature,
    catalog_path_key,
    catalog_type_fields,
)
from .rehudb_last_watched import LastWatchedReader
from .rename_coordination import DEFAULT_RENAME_COORDINATOR, RenameCoordinator, ResourceLocation
from .resource_scoping import is_legacy_record_name
from .root_fence import RootFence
from .tc_document import load_tc
from .temporary_folders import PassedOverFolders

LOG: Final = logging.getLogger(__name__)

ScanProgress = Callable[[int], None]
"""What a scan calls after each record it reads, with how many it has read so far."""


class RootScanOutcome(StrEnum):
    """How a root scan ended."""

    SCANNED = "scanned"
    """The root listed, and was still there at the end: the result replaces the root's rows."""

    OFFLINE = "offline"
    """The root did not list: nothing was read, and its rows stay as they were."""

    WENT_OFFLINE = "went offline"
    """The root listed but was gone by the end: the result is discarded, and the rows stay as they were."""


@dataclass(frozen=True, slots=True)
class RootScanResult:  # pylint: disable=too-many-instance-attributes
    """What one root scan found.

    :param root: the root's folder, as it was at the end of the scan.
    :param outcome: how the scan ended.
    :param records: every record read, paths relative to :attr:`root`; empty unless :attr:`outcome` is
        :attr:`RootScanOutcome.SCANNED`.
    :param unreadable_branches: directories under the root that would not list.
    :param unchanged: the root-relative paths, as spelled now, of the records found unchanged and not read (#373);
        empty, like :attr:`records`, unless the scan applies.
    :param identities: the file identity of each record kept, read or unchanged, whose file has more than one name, by
        its root-relative path (#498).
    :param hardlinked: ``(kept, dropped)`` root-relative paths, for each second name of a file the scan dropped.
    :param met_roots: the other roots found inside this one, and not entered (#498).
    :param last_watched: what the per-user sidecars of each record kept whose sidecars are not the ones its row was read
        from hold, the record itself read or unchanged, by its root-relative path (#794).
    """

    root: Path
    outcome: RootScanOutcome
    records: tuple[CatalogRecord, ...] = ()
    unreadable_branches: tuple[Path, ...] = ()
    unchanged: tuple[str, ...] = ()
    identities: Mapping[str, str] = field(default_factory=dict)
    hardlinked: tuple[tuple[str, str], ...] = ()
    met_roots: frozenset[UUID] = frozenset()
    last_watched: Mapping[str, LastWatched] = field(default_factory=dict)

    @property
    def applicable(self) -> bool:
        """Whether :attr:`records` and :attr:`unchanged` are the root's whole content, fit to replace its rows."""
        return self.outcome is RootScanOutcome.SCANNED

    @property
    def unreadable_records(self) -> int:
        """How many records were found but could not be read."""
        return sum(1 for record in self.records if record.error is not None)

    @property
    def legacy_records(self) -> int:
        """How many records are legacy ``.tc`` files no ``.rehu`` covers."""
        return sum(1 for record in self.records if record.kind is RecordKind.TC)


class CatalogRootScan:  # pylint: disable=too-few-public-methods
    """Reads every changed record under one root ([[data-model#cache-schema]], #372, #373).

    **Incremental, given what the cache knows** ([[data-model#scan-and-staleness]]): a record whose stat
    signature still matches its row is not opened at all -- it is reported unchanged, and its row stays as it is.
    Without ``known`` every record is read, which is what a first scan is. A record's per-user sidecars are judged by a
    signature of their own (:class:`~rehuco_core.rehudb_last_watched.LastWatchedReader`, #794): a user's progress
    changes them and never the record, so they are read whether or not it is.

    **It descends everywhere**, whatever a record's type ([[data-model#scan-and-staleness]], #373): a record nested
    inside a tutorial is a resource of its own, as the content walk already treats it (#254), so a scan that stopped
    at the tutorial would lose it from the catalog while the tutorial no longer counted it either.

    :param root: the root's folder.
    :param coordinator: the rename barrier every read goes through.
    :param checkpoint: called once per directory and once per record, so a cancel bites within one read;
        whatever it raises leaves the scan.
    :param progress: called with the running count after each record, read or not.
    :param known: the root's cached rows (:meth:`~rehuco_core.CatalogCache.signatures`), or ``None`` to read every
        record.
    :param others: the catalog's other roots, never entered; their identities are read when the scan starts.
    :param temporary_folder: the name of the root's temporary folder, never entered (#735), or ``None`` for a root
        that has none recorded.
    """

    def __init__(  # pylint: disable=too-many-arguments
        self,
        root: Path,
        *,
        coordinator: RenameCoordinator = DEFAULT_RENAME_COORDINATOR,
        checkpoint: CatalogCheckpoint | None = None,
        progress: ScanProgress | None = None,
        known: Mapping[str, RecordSignature] | None = None,
        others: Sequence[CatalogRoot] = (),
        temporary_folder: str | None = None,
    ) -> None:
        self.__coordinator: Final = coordinator
        self.__root: Final = coordinator.track(root)
        self.__checkpoint: Final = checkpoint
        self.__progress: Final = progress
        self.__known: Final[Mapping[str, RecordSignature]] = known if known is not None else {}
        self.__others: Final = tuple(others)
        self.__temporary_folder: Final = temporary_folder

    def scan(self) -> RootScanResult:  # pylint: disable=too-many-locals  # one walk, with a list per kind of finding
        """Walk the root and read each record found that changed.

        :returns: what was found, and how the scan ended.
        """
        fence = RootFence.read(self.__others) if self.__others else None
        # the root itself may be another root under a second spelling -- a subst drive, a mapped letter beside its
        # share -- which nothing but identity can tell; flagged, and scanned, since neither spelling is more right
        same = fence.match(self.__root.path, by_name=False) if fence is not None else None
        if same is not None:
            LOG.warning("The root %s is another root of this catalog under a second spelling.", self.__root.path)
        scanner = CatalogScanner(
            self.__root.path,
            checkpoint=self.__checkpoint,
            coordinator=self.__coordinator,
            include_legacy=True,
            fence=fence,
            passed_over=PassedOverFolders.at(self.__root.path, self.__temporary_folder),
        )
        found: list[tuple[ResourceLocation, CatalogRecord | None, str | None]] = []
        watched: list[tuple[ResourceLocation, LastWatched]] = []
        unreadable: list[Path] = []
        for listed, directory in enumerate(scanner.walk()):
            if not directory.listed:
                if listed == 0:  # the walk lists the root first
                    LOG.info("The root %s did not list; its cached rows are kept.", directory.path)
                    return RootScanResult(directory.path, RootScanOutcome.OFFLINE)
                LOG.warning("%s did not list; whatever the cache held under it is dropped.", directory.path)
                unreadable.append(directory.path)
                continue
            for location, sidecars in zip(directory.record_locations, directory.user_sidecars, strict=True):
                if self.__checkpoint is not None:
                    self.__checkpoint()
                with self.__coordinator.holding():
                    record, file_id = self.__visit(location.path)
                    last_watched = self.__visit_sidecars(location.path, sidecars)
                found.append((location, record, file_id))
                if last_watched is not None:
                    watched.append((location, last_watched))
                if self.__progress is not None:
                    self.__progress(len(found))
        # one hold around the probe and the relative paths: the root and the records are rewritten together
        # by a rename, and reading them in two steps could pair a root before it with records after it
        with self.__coordinator.holding():
            root = self.__root.path
            if not root.is_dir():
                LOG.warning("The root %s went away during its scan; the scan is discarded.", root)
                return RootScanResult(root, RootScanOutcome.WENT_OFFLINE, unreadable_branches=tuple(unreadable))
            relative = [(self.__relative(root, location.path), record, file_id) for location, record, file_id in found]
            watched_by_path = {self.__relative(root, location.path): last_watched for location, last_watched in watched}
        kept, hardlinked = self.__one_name_per_file(relative)
        kept_paths = {path for path, _, _ in kept}
        return RootScanResult(
            root,
            RootScanOutcome.SCANNED,
            tuple(replace(record, path=path) for path, record, _ in kept if record is not None),
            tuple(unreadable),
            tuple(path for path, record, _ in kept if record is None),
            {path: file_id for path, _, file_id in kept if file_id is not None},
            hardlinked,
            scanner.met_roots | ({same} if same is not None else frozenset()),
            {path: last_watched for path, last_watched in watched_by_path.items() if path in kept_paths},
        )

    def __visit_sidecars(self, path: Path, names: Mapping[str, str]) -> LastWatched | None:
        """Read one record's per-user sidecars, unless its row was read from them as they are.

        :param path: the record, as it is now; called under the hold.
        :param names: their file names, by their user's slug.
        :returns: what they hold; ``None`` when there is nothing to write.
        """
        known = self.__known.get(catalog_path_key(self.__relative(self.__root.path, path)))
        return LastWatchedReader.read(path.parent, names, known.sidecars if known is not None else "")

    def __visit(self, path: Path) -> tuple[CatalogRecord | None, str | None]:
        """Read one record, unless its row says it has not changed, and say which file it is when it has several names.

        :param path: the record, as it is now; called under the hold, so it and the root agree.
        :returns: what it holds, or ``None`` when it is unchanged; and its file identity when its file has more than
            one name, else ``None``.
        """
        try:
            stat = path.stat()
        except OSError:
            return CatalogRecordReader.read(path), None  # the read stats it again, and records why it could not
        file_id = f"{stat.st_dev}:{stat.st_ino}" if stat.st_nlink > 1 and stat.st_ino else None
        known = self.__known.get(catalog_path_key(self.__relative(self.__root.path, path)))
        if known is not None and known.matches(stat.st_mtime_ns, stat.st_size):
            return None, file_id
        return CatalogRecordReader.read(path), file_id

    @staticmethod
    def __one_name_per_file(
        found: list[tuple[str, CatalogRecord | None, str | None]],
    ) -> tuple[list[tuple[str, CatalogRecord | None, str | None]], tuple[tuple[str, str], ...]]:
        """Keep one name of each file found under several -- the smaller path, as the cache folds it.

        :param found: each record's root-relative path, what was read of it, and its file identity.
        :returns: the entries kept, in the order found, and a ``(kept, dropped)`` pair per name dropped.
        """
        winners: dict[str, str] = {}
        for path, _, file_id in found:
            if file_id is not None and (
                file_id not in winners or catalog_path_key(path) < catalog_path_key(winners[file_id])
            ):
                winners[file_id] = path
        kept = [entry for entry in found if entry[2] is None or winners[entry[2]] == entry[0]]
        dropped = tuple(
            (winners[file_id], path) for path, _, file_id in found if file_id is not None and winners[file_id] != path
        )
        for winner, path in dropped:
            LOG.warning("%s and %s are one file; only %s keeps a row.", winner, path, winner)
        return kept, dropped

    @staticmethod
    def __relative(root: Path, path: Path) -> str:
        """``path``, read from where its location is **now**, relative to the root."""
        return path.relative_to(root).as_posix()


class CatalogRecordReader:  # pylint: disable=too-few-public-methods
    """Reads one record into what the cache stores of it -- for a scan, and for a targeted update (#373)."""

    @staticmethod
    def read(path: Path) -> CatalogRecord:
        """Read one record: its stat signature, a hash of its bytes, the common core it holds and its type's own
        fields.

        The path stored here is ``path`` itself; the caller makes it root-relative.

        :param path: the record, as it is now.
        :returns: what it holds, or a row naming why it could not be read.
        """
        kind = RecordKind.TC if is_legacy_record_name(path.name) else RecordKind.REHU
        try:
            stat = path.stat()
            oversized = oversized_file_reason(stat.st_size)
            content_hash = "" if oversized else xxhash.xxh3_64(path.read_bytes()).hexdigest()
        except OSError as error:
            LOG.warning("%s could not be read: %s", path, error)
            return CatalogRecord(path.as_posix(), kind, error=str(error))
        signature = CatalogRecord(path.as_posix(), kind, mtime_ns=stat.st_mtime_ns, size=stat.st_size)
        if oversized:
            return replace(signature, error=oversized)
        try:
            document = load_tc(path) if kind is RecordKind.TC else RehuDocument.load(path)
        except (OSError, ValueError) as error:
            LOG.warning("%s could not be read: %s", path, error)
            return replace(signature, content_hash=content_hash, error=str(error))
        return replace(
            signature,
            uuid=document.id,
            type=document.type,
            title=document.title,
            alternate_titles=CatalogRecordReader.__alternate_titles(document),
            publisher=document.publisher,
            url=document.url,
            released=document.released,
            current_size=document.current_size,
            updated=document.updated,
            authors=tuple(name for name in (author_name(entry) for entry in document.authors) if name),
            tags=(*document.advertised_tags, *document.extra_tags),
            publishers=CatalogRecordReader.__publishers(document),
            site_ids=CatalogRecordReader.__site_ids(document),
            content_hash=content_hash,
            # a .tc has no version of its own: its document says only what it was upgraded to in memory
            format_version=None if kind is RecordKind.TC else document.on_disk_format_version,
            **CatalogRecordReader.__type_fields(document),
        )

    @staticmethod
    def __type_fields(document: RehuDocument) -> dict[str, Any]:
        """The type-specific fields the cache stores (:data:`~rehuco_core.rehudb.TYPE_FIELD_COLUMNS`, and an asset's
        ``formats`` and ``licenses``, with the licenses' checks) that the record's type declares -- so a stray key in
        another type's block, or a type no plugin here claims, stays empty rather than showing in a column that is not
        its type's."""
        values = {
            "advertised_duration": document.advertised_duration,
            "original_duration": document.original_duration,
            "current_duration": document.current_duration,
            "level": tuple(coerced_str_list(document.active_field("level"))),
            "advertised_count": document.advertised_count,
            "current_count": document.current_count,
            "asset_kind": document.kind,
            "compatibility": tuple(document.compatibility.items()),
            "formats": tuple(document.formats),
            "licenses": tuple(entry.license for entry in document.licenses),
            "source_updated": document.source_updated,
            "advertised_version": document.advertised_version,
            "current_version": document.current_version,
            "advertised_size": document.advertised_size,
            "advertised_triangles": document.advertised_triangles,
            "advertised_texture_size": document.advertised_texture_size,
            "triangles": document.triangles,
            "texture_size": document.texture_size,
            "acquired": document.acquired,
        }
        fields = {name: values[name] for name in catalog_type_fields(document.type, document.plugins)}
        if "licenses" in fields:
            # mirrored apart from the browser's columns: what finds the records whose store text changed (#724), and
            # those a library scan checks without reading any (#725)
            fields["license_checks"] = tuple(
                CatalogLicenseCheck(
                    entry.license, (entry.url or "").strip() or None, entry.original_hash, entry.changed_upstream
                )
                for entry in document.licenses
            )
        return fields

    @staticmethod
    def __alternate_titles(document: RehuDocument) -> tuple[str, ...]:
        """Every other source's title, in order, each named once (#756) -- not the primary's, and none that is empty or
        not a string, which only the primary's is checked for."""
        names = (source.get("title") for source in document.source_records if isinstance(source, dict))
        titles = dict.fromkeys(name for name in names if isinstance(name, str) and name)
        titles.pop(document.title, None)
        return tuple(titles)

    @staticmethod
    def __publishers(document: RehuDocument) -> tuple[str, ...]:
        """Every source's publisher, the primary's first, each named once."""
        names = (source.get("publisher") for source in document.source_records if isinstance(source, dict))
        return tuple(dict.fromkeys(name for name in names if isinstance(name, str) and name))

    @staticmethod
    def __site_ids(document: RehuDocument) -> tuple[tuple[str, str], ...]:
        """Every source's ``(site, site_id)`` where it names a store id, the primary's first, each pair once; the site
        is the source's publisher, empty when it names none ([[assets#site-id]])."""
        pairs = (
            (coerced_str(source.get("publisher")), source.get(SITE_ID_KEY))
            for source in document.source_records
            if isinstance(source, dict)
        )
        return tuple(dict.fromkeys((site, site_id) for site, site_id in pairs if isinstance(site_id, str) and site_id))
