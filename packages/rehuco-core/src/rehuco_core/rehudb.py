"""The ``.rehudb`` catalog cache: one SQLite file per ``.rehuco``, holding what its roots' records say
([[data-model#cache-schema]], [[data-model#local-file-trio]], #372).

**Derived and disposable.** Everything here can be rebuilt from the records themselves, which is what lets
the cache be versioned forward only (:mod:`rehuco_core.migrations.rehudb`): a file stamped newer than this
build, or one that is not a database at all, is discarded and rebuilt rather than understood -- the reason
logged, the old content never written.

**Named by the rehuco id, in a local folder the caller names** (:func:`rehudb_path`). Not by the
``.rehuco``'s path, so moving or renaming one keeps its cache; never on a share, where SQLite's locking is
unsafe. Which folder is the app's to say -- core reads no settings and knows no platform's cache location.

**One connection per thread**, enforced rather than hoped for: :class:`CatalogCache` keeps
:mod:`sqlite3`'s same-thread check, so a scan job opens its own on the worker while a browser reads through
another on the GUI thread, and WAL lets the two proceed together. Foreign keys are switched on for every
connection, because the cascade a root removal relies on is otherwise silently ignored.

**Roots are keyed by their** ``.rehuco`` **id** (:attr:`~rehuco_core.MappedRoot.root_id`), never by path:
relabeling, reordering or re-pointing a root updates its row in place (:meth:`CatalogCache.reconcile_roots`)
and keeps its resources. A **root is wholly online or wholly offline** ([[mounts-and-storage#offline-mounts]]):
one that would not list keeps its rows as they were (:meth:`CatalogCache.mark_root_unreachable`), while a scan of
one that did replaces them (:meth:`CatalogCache.apply_root_scan`) -- a record no longer there is gone. A root whose
``.rehuroot`` the ``.rehuco`` lists but cannot read is held the same way, matched by that file, until the root is
removed from the ``.rehuco`` (#577).

**Between scans, one record at a time** (#373): a record re-read after a save is written alone
(:meth:`CatalogCache.upsert_record`), a deleted one removed (:meth:`CatalogCache.remove`), and a rename applied
from its executed plan without reading anything (:meth:`CatalogCache.apply_relocation`).

Every value a query matches against is a parameter; the SQL around it is assembled only from the fixed
fragments below, never from text a reader typed.
"""

# one class over one file: every read and write here keeps the same invariants -- roots by id, a row per record, the
# value tables pruned -- and splitting it would separate rules that only make sense read against each other
# pylint: disable=too-many-lines

import dataclasses
import json
import logging
import os
import sqlite3
import string
import time
from collections.abc import Callable, Collection, Generator, Iterator, Mapping, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from types import TracebackType
from typing import Any, Final, Self
from urllib.parse import quote
from uuid import UUID

from borco_core import fold

from .constants import REHUDB_SUFFIX
from .migrations.rehudb import (
    ALTERNATE_TITLES_VERSION,
    BASE_VERSION,
    CHAIN,
    FOLD_STAMP_VERSION,
    FORMATS_VERSION,
    LICENSES_VERSION,
    SchemaChain,
)
from .migrations.runner import chain_head
from .path_keys import path_key
from .plugins import ASSET_FIELD_NAMES, ASSET_PLUGIN, DEFAULT_PLUGIN_REGISTRY, TUTORIAL_PLUGIN, PluginRegistry
from .root_mappings import MappedRoot
from .temporary_folders import DEFAULT_TEMPORARY_FOLDER_NAMING
from .user_sidecars import slug_or_none
from .value_range import ValueRange

LOG: Final = logging.getLogger(__name__)

BUSY_TIMEOUT_MS: Final = 5000
"""How long one connection waits for another's write to finish before giving up, in milliseconds.

A scan writes its whole root in one transaction at its end; a browser reading meanwhile waits out at most
that commit, which is short because everything slow -- listing and parsing -- happened before it began."""

SIDECAR_SUFFIXES: Final = ("-wal", "-shm")
"""The files SQLite keeps beside a database in WAL mode -- discarded with it, or a rebuilt cache would
replay an old log into a new file."""


class RecordKind(StrEnum):
    """Which format a cached record is ([[data-model#cache-schema]])."""

    REHU = "rehu"
    TC = "tc"


class CatalogField(StrEnum):
    """What a filter token can address ([[plugins#rehuco-dock]]); its value is the token's spelling."""

    FOLDER = "folder"
    AUTHORS = "authors"
    TAGS = "tags"
    PUBLISHERS = "publishers"
    TYPE = "type"
    KIND = "kind"
    FORMATS = "formats"
    LICENSES = "licenses"


class CatalogRangeField(StrEnum):
    """What a comparison on the filter line can address (#678, [[assets#ranges]]): the asset fields stored as range
    text, whose lower and upper bounds the cache keeps in columns of their own; its value is the field's name."""

    ADVERTISED_TRIANGLES = "advertised_triangles"
    ADVERTISED_TEXTURE_SIZE = "advertised_texture_size"


class CatalogOperator(StrEnum):
    """A comparison on a range field; its value is the filter line's spelling."""

    LESS = "<"
    LESS_OR_EQUAL = "<="
    GREATER = ">"
    GREATER_OR_EQUAL = ">="


OPERATOR_BOUNDS: Final = {
    CatalogOperator.LESS: "lower",
    CatalogOperator.LESS_OR_EQUAL: "lower",
    CatalogOperator.GREATER: "upper",
    CatalogOperator.GREATER_OR_EQUAL: "upper",
}
"""The end of a range each operator reads, since a comparison matches when **any** value of the range does: something
below ``n`` is there when the smallest value is, something above ``n`` when the largest is."""


@dataclass(frozen=True, slots=True)
class CatalogComparison:
    """One ``<name><operator><number>`` word of the filter line (#678).

    :param field: the range field compared.
    :param operator: how it is compared.
    :param number: what to, a non-negative whole number.
    """

    field: CatalogRangeField
    operator: CatalogOperator
    number: int

    @property
    def column(self) -> str:
        """The bound the comparison reads: a ``resources`` column, and the name of the same bound on a search key."""
        return f"{self.field.value}_{OPERATOR_BOUNDS[self.operator]}"


@dataclass(frozen=True, slots=True)
class CatalogUidCondition:
    """Whether a record's uid must be one of a set (#786): how a caller narrows a query to records it knows by their
    ids, or to all the others.

    :param uids: the ids, matched exactly, none of them empty. A legacy record has no id, so it is never one of them.
    :param is_member: whether the uid must be in the set, or must not.
    """

    uids: frozenset[str]
    is_member: bool


class CatalogTextField(StrEnum):
    """Where a free-text term can be looked for ([[plugins#rehuco-dock]], #647); its value is the ``in:`` spelling."""

    TITLE = "title"
    PATH = "path"
    AUTHORS = "authors"
    PUBLISHERS = "publishers"
    TAGS = "tags"


@dataclass(frozen=True, slots=True)
class CatalogLicenseCheck:
    """One license a record holds, with the hash of its text as first read where it has one and whether the store's
    text changed since (#724, [[assets#licenses]]): its entry of ``licenses`` as the cache mirrors it, so the records
    holding a text the store changed -- or never checked -- are found without reading any (#725).

    :param license: the license's short id.
    :param url: where the store states its terms, or ``None``.
    :param original_hash: the hash of the store's text as first read; ``None`` for an edited text.
    :param changed_upstream: whether the store's text read since differs.
    """

    license: str
    url: str | None
    original_hash: str | None
    changed_upstream: bool


@dataclass(frozen=True)
class ChangedLicenseGroup:
    """The records holding one license whose store text changed since they read it, all of one original text
    (#724) -- or, with no hash, every record holding an edited text of it that differs from the store's, whose texts
    only their files tell apart.

    :param license: the license's short id.
    :param url: where the store states its terms, or ``None``.
    :param original_hash: the hash the records' original text has; ``None`` for edited texts.
    :param records: each record's absolute path, in the cache's order.
    :param text: for edited texts told apart by reading the records' files, as the License Update does: the text these
        records share, its whitespace collapsed. ``None`` as the cache gives a group, which reads no file.
    """

    license: str
    url: str | None
    original_hash: str | None
    records: tuple[Path, ...]
    text: str | None = None


@dataclass(frozen=True, slots=True)
class CatalogRecord:  # pylint: disable=too-many-instance-attributes
    """What a scan read from one record: the common core a browser shows, its type's own fields, and how to tell
    it changed.

    :param path: root-relative, ``/``-separated, as spelled on disk.
    :param kind: the record's format.
    :param uuid: the resource's id; empty for a legacy record, which has none until converted.
    :param type: the resource type.
    :param title: the primary source's title.
    :param alternate_titles: every other source's title, in order, each once -- none empty, none the primary's
        (#756). A search finds the record by any of them; a browser shows only :attr:`title`.
    :param publisher: the primary source's publisher.
    :param url: the primary source's URL.
    :param released: the partial-precision release date, or ``None``.
    :param current_size: the measured size in bytes, or ``None``.
    :param updated: when the record was last edited, as stored.
    :param authors: author names, in order.
    :param tags: advertised then extra tags, in order.
    :param publishers: every source's publisher, primary first.
    :param site_ids: ``(site, site_id)`` for every source that names its store's id for the item, primary first, the
        site being that source's publisher ([[assets#site-id]]).
    :param advertised_duration: the claimed running time in seconds, or ``None``; type-specific, like the five below
        -- filled only where the record's type declares the field (:func:`catalog_type_fields`).
    :param original_duration: the complete download's measured running time in seconds, or ``None``.
    :param current_duration: the running time still on disk in seconds, or ``None``.
    :param level: the chosen levels, in order.
    :param advertised_count: the pack's own claim of how many images it holds, as text (``500+``), or ``None``.
    :param current_count: the measured content-image count, or ``None``.
    :param asset_kind: an asset's ``kind`` ([[assets#kind]]), or ``None`` when its block names none; type-specific,
        like the ten below, ``formats`` and ``licenses`` ([[assets#block]], #676).
    :param compatibility: what the item works with and in which versions, in the block's order.
    :param source_updated: when the store last changed the item, as stored, or ``None``.
    :param advertised_version: the version the store offers, or ``None``.
    :param current_version: the version of the local files, or ``None``.
    :param advertised_size: the download size the store states in bytes, or ``None``.
    :param advertised_triangles: the triangle count the store states, as the range text the record holds
        (:class:`~rehuco_core.ValueRange`), or ``None``; the cache keeps its two bounds beside it (#678).
    :param advertised_texture_size: the longest side of the largest texture the store states, the same way.
    :param triangles: the heaviest mesh's triangle count, or ``None``.
    :param texture_size: the largest texture's longest side in pixels, or ``None``.
    :param acquired: when the account got the item, as stored -- a UTC time where the store gives one, so that text
        order is time order -- or ``None``.
    :param formats: the file formats delivered, in order.
    :param licenses: the short id of each license the item is held under, in order ([[assets#licenses]], #705).
    :param license_checks: each of those licenses with its original text's hash and flag, in order (#724, #725); kept
        apart from the browser's columns.
    :param format_version: the file's own ``format_version`` as it is on disk (``0`` for an unstamped ``.rehu``), or
        ``None``: always for a legacy ``.tc``, which has no version of its own, and for a ``.rehu`` that could not be
        read (#379).
    :param mtime_ns: the record file's modification time ([[data-model#scan-and-staleness]]).
    :param size: the record file's size in bytes.
    :param content_hash: the record file's bytes, hashed at this read.
    :param error: why the record could not be read, or ``None`` -- an unreadable record keeps a row, so
        the browser shows it exists rather than silently not listing it.
    """

    path: str
    kind: RecordKind
    uuid: str = ""
    type: str = ""
    title: str = ""
    alternate_titles: tuple[str, ...] = ()
    publisher: str = ""
    url: str = ""
    released: str | None = None
    current_size: int | None = None
    updated: str = ""
    authors: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    publishers: tuple[str, ...] = ()
    site_ids: tuple[tuple[str, str], ...] = ()
    advertised_duration: int | None = None
    original_duration: int | None = None
    current_duration: int | None = None
    level: tuple[str, ...] = ()
    advertised_count: str | None = None
    current_count: int | None = None
    asset_kind: str | None = None
    compatibility: tuple[tuple[str, str], ...] = ()
    source_updated: str | None = None
    advertised_version: str | None = None
    current_version: str | None = None
    advertised_size: int | None = None
    advertised_triangles: str | None = None
    advertised_texture_size: str | None = None
    triangles: int | None = None
    texture_size: int | None = None
    acquired: str | None = None
    formats: tuple[str, ...] = ()
    licenses: tuple[str, ...] = ()
    license_checks: tuple[CatalogLicenseCheck, ...] = ()
    format_version: int | None = None
    mtime_ns: int = 0
    size: int = 0
    content_hash: str = ""
    error: str | None = None


@dataclass(frozen=True, slots=True)
class RecordSignature:
    """What an incremental scan needs of a cached row to decide whether to read its record again
    ([[data-model#scan-and-staleness]], #373).

    :param path: root-relative, as last spelled.
    :param mtime_ns: the record file's modification time at last read; ``0`` once a schema step cleared it.
    :param size: the record file's size at last read.
    :param error: why it could not be read last time, or ``None``.
    :param sidecars: the signature of the per-user sidecars last read (:class:`LastWatched`, #794); empty for none. It
        is no part of the record's own, so two signatures differing in it alone are equal.
    """

    path: str
    mtime_ns: int
    size: int
    error: str | None = None
    sidecars: str = dataclasses.field(default="", compare=False)

    def matches(self, mtime_ns: int, size: int) -> bool:
        """Whether the file as it is now still is what this row was read from.

        Never for a row that could not be read, which is asked again in case it now can be, nor for one whose
        signature a schema step cleared (``0``), which is the marker that its columns are stale.

        :param mtime_ns: the file's modification time now.
        :param size: the file's size now.
        :returns: whether the row can be trusted without a read.
        """
        return self.error is None and self.mtime_ns != 0 and (self.mtime_ns, self.size) == (mtime_ns, size)


@dataclass(frozen=True, slots=True)
class LastWatched:
    """When each user last watched one record, as its per-user sidecars say (#794, [[field-schema#watch-progress]]).

    :param sidecars: the signature of the sidecars it was read from; empty for a record with none.
    :param users: ``(user, time)`` for each user who has watched it: the user as their sidecar is named
        (:func:`~rehuco_core.user_slug`), the time in UTC to the second.
    """

    sidecars: str
    users: tuple[tuple[str, str], ...] = ()


# one field per column of the roots table, read back as one row
@dataclass(frozen=True, slots=True)
class CatalogRoot:  # pylint: disable=too-many-instance-attributes
    """One root's row: what the ``.rehuco`` says about it, and what the last scan found.

    :param root_id: the ``.rehuco`` root's stable id.
    :param label: the name the browser shows and a folder filter addresses.
    :param path: the root's folder.
    :param position: its row in the ``.rehuco``.
    :param removable: whether its folder lives on a removable device; stored, not yet read.
    :param reachable: whether the last scan could list it, or ``None`` before any scan.
    :param scanned_at: when its rows were last replaced by a scan, or ``None``.
    :param root_file: the ``.rehuroot`` the root was last read from, or ``None`` before it was recorded (#577).
    :param temporary_folder: the name of the folder at the root's top that holds no record -- a copying move stages its
        copy there -- or ``None`` before it was recorded, when the default stands in (:attr:`temporary_name`, #735).
    """

    root_id: UUID
    label: str
    path: Path
    position: int
    removable: bool
    reachable: bool | None
    scanned_at: float | None
    root_file: Path | None = None
    temporary_folder: str | None = None

    @property
    def temporary_name(self) -> str:
        """The name of the root's temporary folder (#735): the one recorded, or the default before any was -- a row
        of a cache just upgraded, whose staged copies are no records either."""
        return DEFAULT_TEMPORARY_FOLDER_NAMING.of(self.temporary_folder)

    @property
    def temporary_path(self) -> Path:
        """The root's temporary folder (#735)."""
        return self.path / self.temporary_name

    def holds_no_record(self, relative: str) -> bool:
        """Whether a root-relative path is in the root's temporary folder, where no record is (#735).

        :param relative: a path beneath the root, ``/``-joined as :meth:`CatalogCache.locate` spells it.
        :returns: whether its first component is the temporary folder's name, folding case.
        """
        return path_key(relative.split("/", 1)[0]) == path_key(self.temporary_name)


@dataclass(frozen=True, slots=True)
class HardlinkedRecord:
    """One record reached under two names -- a hardlink -- of which only one keeps a row (#498).

    Neither name is more right than the other, so which one is kept is a rule, not a judgment: the name under the
    root earlier in the ``.rehuco``, then the smaller root-relative path, compared as :func:`catalog_path_key` folds
    it -- the same answer whichever root was scanned first.

    :param kept_root: the root of the name that keeps the row.
    :param kept: that name, root-relative.
    :param dropped_root: the root of the name left without one.
    :param dropped: that name, root-relative.
    """

    kept_root: UUID
    kept: str
    dropped_root: UUID
    dropped: str


@dataclass(frozen=True, slots=True)
class RootScanEffects:
    """What applying a scan did beyond replacing its root's rows -- filled in by
    :meth:`CatalogCache.apply_root_scan`.

    :param touched: the ids of the rows the scan changed -- every record it read, which an incremental scan does only
        for one whose file changed, and every row it removed, under its own root or another's -- so a browser updates
        just those (#511).
    :param hardlinked: each record found under a second name across roots, and which name kept the row (#498).
    """

    touched: set[int] = dataclasses.field(default_factory=set)
    hardlinked: list[HardlinkedRecord] = dataclasses.field(default_factory=list)


@dataclass(frozen=True, slots=True)
class CatalogLocation:
    """Where a path sits in the cache: the root it is under and its root-relative spelling.

    :param root: the root -- the innermost one, in the overlap a scan flags but cannot undo (#498).
    :param relative: the path relative to it, ``/``-separated, spelled as the path spells it.
    """

    root: CatalogRoot
    relative: str


@dataclass(frozen=True, slots=True)
class CatalogRow:
    """One resource as the browser reads it.

    :param resource_id: the row's id, stable across scans that keep finding the record.
    :param root_id: the root it was found under.
    :param root_label: that root's label.
    :param record: what the record says.
    :param scanned_at: when it was last read.
    """

    resource_id: int
    root_id: UUID
    root_label: str
    record: CatalogRecord
    scanned_at: float


@dataclass(frozen=True, slots=True)
class WatchedRow:
    """One of the tutorials a user watched last (#794).

    :param row: the tutorial.
    :param last_watched: when the user last watched it, in UTC to the second.
    """

    row: CatalogRow
    last_watched: str


ACQUIRED_MILLISECOND_LENGTH: Final = 23
"""How much of an ``acquired`` time names its millisecond: ``2024-05-03T12:34:56.789``, the precision a store's library
listing is sorted by (#686), where the stored time has six fractional digits ([[assets#block]])."""


@dataclass(frozen=True, slots=True)
class LibraryCursor:
    """How far a site's records in a root reach in its library, oldest first ([[acquisition-tooling#library-scan-job]]):
    the newest ``acquired`` among them, and the store ids of the records acquired in that same millisecond.

    The ids are needed because a store sorts its library by the millisecond and breaks a tie by its own id, which is not
    the order the microseconds give (#686): the listing is resumed at the millisecond, and what of it is already filed
    is skipped by id.

    :param acquired: the newest ``acquired``, as stored; ``None`` when the site has no record there with one.
    :param site_ids: the store ids of the records acquired in its millisecond.
    """

    acquired: str | None = None
    site_ids: frozenset[str] = frozenset()

    @property
    def millisecond(self) -> str | None:
        """The millisecond the listing resumes at, or ``None`` to read it from the start.

        :returns: :attr:`acquired`, cut to :data:`ACQUIRED_MILLISECOND_LENGTH`.
        """
        return None if self.acquired is None else self.acquired[:ACQUIRED_MILLISECOND_LENGTH]

    def covers(self, acquired: str, site_id: str) -> bool:
        """Whether a library entry is already behind this cursor: acquired before its millisecond, or in it and filed.

        :param acquired: the entry's acquisition time.
        :param site_id: the entry's store id.
        :returns: whether a scan resuming here passes it by.
        """
        millisecond = self.millisecond
        if millisecond is None:
            return False
        entry_millisecond = acquired[:ACQUIRED_MILLISECOND_LENGTH]
        return entry_millisecond < millisecond or (entry_millisecond == millisecond and site_id in self.site_ids)


@dataclass(frozen=True, slots=True)
class CatalogQuery:
    """Which rows to read: free-text terms over the places ``scope`` names, and field tokens, all of which must match.

    The structure a filter line parses into (#398); parsing ``field:"value"`` and splitting the free text into terms
    is the line's business, so this takes them already split.

    :param terms: each matched anywhere in any place of ``scope`` -- part of any source's title (#756), a root-relative
        path, or one author, publisher or tag name -- ignoring case and diacritics (:func:`borco_core.fold`, #475);
        none matches all.
    :param tokens: ``(field, value)`` pairs. ``folder`` is a ``<label>/<relative path>`` prefix; ``authors``,
        ``tags``, ``publishers``, ``formats`` and ``licenses`` match one value whole, ignoring case and diacritics;
        ``type`` matches the type as ASCII folds it; ``kind`` matches an asset's kind the same way,
        with ``unknown`` finding an asset with no kind too and an empty value finding only that (#678).
    :param scope: where a term is looked for (#647); every place by default, and none when empty, which matches no row
        once there is a term.
    :param comparisons: what a range field is compared to; each must hold (#678).
    :param uid_conditions: the sets of uids a record's must be in, or out of; each must hold (#786).
    """

    terms: tuple[str, ...] = ()
    tokens: tuple[tuple[CatalogField, str], ...] = ()
    scope: frozenset[CatalogTextField] = frozenset(CatalogTextField)
    comparisons: tuple[CatalogComparison, ...] = ()
    uid_conditions: tuple[CatalogUidCondition, ...] = ()


JOINS: Final = (
    ("authors", "resource_authors"),
    ("tags", "resource_tags"),
    ("publishers", "resource_publishers"),
)
"""Each value table a search reads and its join table -- with :data:`FORMATS_JOIN` and :data:`LICENSES_JOIN`, the only
names ever formatted into a statement."""

FORMATS_JOIN: Final = ("formats", "resource_formats")
"""An asset's file formats and their join table (schema v10, #676): kept as tags are, and searched by the ``formats``
token (#678), though never by a free-text term."""

LICENSES_JOIN: Final = ("licenses", "resource_licenses")
"""The ids of an asset's licenses and their join table (schema v12, #705): kept as formats are, and searched by the
``licenses`` token, though never by a free-text term."""

ALTERNATE_TITLES_TABLE: Final = "alternate_titles"
"""Every source's title but the primary's, a row each, owned by its resource (schema v16, #756) -- no value table, since
a title is seldom shared; read beside the value tables' names, under this key."""

VALUE_JOINS: Final = (*JOINS, FORMATS_JOIN, LICENSES_JOIN)
"""Every value table and its join table, in the order a row is written and read with them."""

TOKEN_CLAUSES: Final = {
    CatalogField.TYPE: "r.type = ? COLLATE NOCASE",
    **{
        # driven from the value's folded-name index and the join's value index, not probed once per resource (#454)
        CatalogField(table): (
            f"r.id IN (SELECT j.resource_id FROM {join} j JOIN {table} v ON v.id = j.value_id "  # nosec  # B608: fixed
            "WHERE v.folded = ?)"
        )
        for table, join in VALUE_JOINS
    },
}
"""The clause each token field adds but ``folder`` and ``kind``, each with exactly one parameter -- folded for a value
table's, as it is for ``type``, whose ``NOCASE`` folds ASCII only."""

UNFOLDED_FIELDS: Final = frozenset({CatalogField.TYPE})
"""The token fields whose value is compared as the cache's ``NOCASE`` does, not folded as a name is."""

UID_CLAUSES: Final = {
    True: "r.uuid IN (SELECT value FROM json_each(?))",
    False: "r.uuid NOT IN (SELECT value FROM json_each(?))",
}
"""The clause of a :class:`CatalogUidCondition`, by whether the uid must be in the set. The set is one parameter, a JSON
list, however many uids it holds."""

UNKNOWN_KIND: Final = "unknown"
"""The kind a scan writes for an item it cannot classify; ``kind:unknown`` finds an asset with no kind too (#678)."""

FOLD_PROBE: Final = "\u0130 \u00df \ufb01 \u210c e\u0301 \u00c5 \u01c4 \u03a3\u03c2 \u1e9e \uff05 \u00e9 \u0141"
"""Text that exercises every step of :func:`borco_core.fold`: letters casefolding turns into two (``İ``, ``ß``), a
ligature, a letter NFKD turns into a capital, a decomposed and a precomposed accent, a digraph, final sigma, a fullwidth
sign and a letter with a stroke that fold cannot decompose. What it folds to is the fingerprint of ``fold`` the cache
keeps (``cache_meta``): a rule that changes shows in at least one of them."""

FOLD_STAMP_KEY: Final = "fold"
"""The ``cache_meta`` key the fingerprint lives under."""

TERM_CLAUSES: Final = {
    # the alternates' subquery is not correlated with r either, so it is read once per statement
    CatalogTextField.TITLE: (
        "(r.folded_title LIKE ? ESCAPE '\\' "
        "OR r.id IN (SELECT t.resource_id FROM alternate_titles t WHERE t.folded LIKE ? ESCAPE '\\'))"
    ),
    CatalogTextField.PATH: "r.folded_path LIKE ? ESCAPE '\\'",
    **{
        # not correlated with r, so SQLite lists the matching names once per statement, not once per resource, and
        # reaches their resources through the join's value index rather than walking every join row
        CatalogTextField(table): (
            f"r.id IN (SELECT j.resource_id FROM {join} j WHERE j.value_id IN "  # nosec  # B608: fixed names
            f"(SELECT v.id FROM {table} v WHERE v.folded LIKE ? ESCAPE '\\'))"
        )
        for table, join in JOINS
    },
}
"""Where one free-text term may be found, per place (#647), each with one parameter per placeholder, every one the
term's pattern: the folded title or one folded alternate title (schema v16, #756), the folded path (schema v5, #475), or
part of one folded author, publisher or tag name. A term ORs those
of its query's scope. Folded columns are stored, since folding every row through a Python SQL function per read
measured 10-30x slower."""

FOLDER_ROOT_CLAUSE: Final = "r.root_id IN (SELECT id FROM roots WHERE label = ? COLLATE NOCASE)"
"""A root by its label, folded as ASCII only, as the label's uniqueness is.

Phrased on ``r.root_id`` rather than ``roots.label`` on purpose: a ``folder`` token ORs one of these per way of
splitting its value, and SQLite drives an OR through the ``(root_id, path_key)`` index only when every term is a
condition on ``r``'s own indexed columns -- a term on the joined ``roots`` row makes the whole query a scan."""

FOLDER_SUBTREE_CLAUSE: Final = f"({FOLDER_ROOT_CLAUSE} AND r.path_key >= ? AND r.path_key < ?)"
"""A folder beneath a root, by key range -- three parameters: the root's label, then the bounds of the keys under the
folder's ``/``-terminated prefix. The path part folds as the filesystem does (:func:`catalog_path_key`)."""

ASSET_COLUMNS: Final = tuple(
    "asset_kind" if name == "kind" else name for name in ASSET_FIELD_NAMES if name not in {"licenses", "formats"}
)
"""An asset's columns, its block's fields in their declared order (#676, #678): the block's ``kind`` is ``asset_kind``,
since ``kind`` is the record's format; ``formats`` and ``licenses`` are kept in value tables instead
(:data:`FORMATS_JOIN`, :data:`LICENSES_JOIN`)."""

TYPE_FIELD_COLUMNS: Final = (
    "advertised_duration",
    "original_duration",
    "current_duration",
    "level",
    "advertised_count",
    "current_count",
    *ASSET_COLUMNS,
)
"""The type-specific fields the cache stores, one column each: a tutorial's durations and level, a reference pack's
image counts (schema v3, #399), an asset's scalars and its ``compatibility`` (schema v10, #676) and its two advertised
ranges (schema v11, #678). A scan fills one only where the record's type declares it."""

TYPE_FIELD_NAMES: Final = (*TYPE_FIELD_COLUMNS, "formats", "licenses")
"""Every type-specific field the cache stores: :data:`TYPE_FIELD_COLUMNS` and an asset's ``formats`` and
``licenses``, kept in value tables instead (:data:`FORMATS_JOIN`, :data:`LICENSES_JOIN`)."""

BOUND_COLUMNS: Final = tuple(f"{field.value}_{end}" for field in CatalogRangeField for end in ("lower", "upper"))
"""The columns holding each range field's two bounds (schema v11, #678): derived from the field's text when a row is
written, as the folded title is, so they are no part of a record and never read back."""

DERIVED_COLUMNS: Final = ("folded_title", "folded_path", *BOUND_COLUMNS)
"""The ``resources`` columns a row is written with that are worked out from its record and read by nothing but a
search."""

ASCII_LOWER: Final = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)
"""Lowers ASCII letters and nothing else -- what SQLite's ``LIKE`` and ``NOCASE`` fold, without ICU."""

COLUMN_FIELDS: Final = {"asset_kind": "kind"}
"""The block field a type-specific column holds, where the two are named apart: an asset's ``kind``, since the
``resources`` table's ``kind`` is the record's format."""

JSON_COLUMNS: Final = frozenset({"level", "compatibility"})
"""The columns that hold their field as JSON text -- ``level`` an array, ``compatibility`` an object -- and ``NULL``
when it is empty."""

RESOURCE_COLUMNS: Final = (
    "path",
    "kind",
    "uuid",
    "type",
    "title",
    "publisher",
    "url",
    "released",
    "current_size",
    "updated",
    *TYPE_FIELD_COLUMNS,
    "format_version",
    "mtime_ns",
    "size",
    "content_hash",
    "error",
)
"""The ``resources`` columns a :class:`CatalogRecord` fills -- each one of its fields, under the same name, and
stored as it is but for :data:`JSON_COLUMNS` (:meth:`CatalogCache.rows`)."""

SELECTED_COLUMNS: Final = ", ".join(f"r.{column}" for column in RESOURCE_COLUMNS)
"""The ``resources r`` columns a row is read with, in :data:`RESOURCE_COLUMNS` order."""

MAX_STORED_INTEGER: Final = 2**63 - 1
"""The largest whole number the cache's integer columns hold (SQLite's are signed 64-bit). A record may name a
larger one -- a size typed by hand into a ``.rehu`` -- and binding it would raise and stop the whole root's scan, so
the cache keeps such a value as ``NULL``, unknown."""

KEY_RANGE_END: Final = "\U0010ffff"
"""Appended to a key prefix to bound the range of keys that start with it: the highest code point, whose UTF-8
sorts after every other character's, so ``prefix <= key < prefix + KEY_RANGE_END`` is an indexed prefix match --
where ``LIKE`` would need its wildcards escaped and ``substr`` would read every row of the root."""

SITE_ID_CLAUSE: Final = "r.id IN (SELECT s.resource_id FROM resource_sources s WHERE s.site = ? AND s.site_id = ?)"
"""The records one of whose sources names a store id on a site ([[assets#site-id]]) -- two parameters, the site and
the id: driven from the ``(site, site_id)`` index, never probed once per resource."""

SITE_CLAUSE: Final = "r.id IN (SELECT s.resource_id FROM resource_sources s WHERE s.site = ?)"
"""The records one of whose sources names a store id on a site -- one parameter, the site."""

SUBTREE_CLAUSE: Final = "(path_key = ? OR (path_key >= ? AND path_key < ?))"
"""A path and everything beneath it, by key -- three parameters: the path's own key, then the bounds of the keys
under its ``/``-terminated prefix."""


def catalog_type_fields(type_name: str, plugins: PluginRegistry = DEFAULT_PLUGIN_REGISTRY) -> tuple[str, ...]:
    """The type-specific fields a resource type contributes to a browser: those of :data:`TYPE_FIELD_NAMES`
    its plugin declares (:meth:`~rehuco_core.PluginRegistry.field_names`), in the cache's order.

    The cache says which fields it stores and the plugin which fields its type has; a column belongs to a type
    where the two meet. Their labels are the agent's to say, as every field's are.

    :param type_name: a type's main key or alias, as spelled on disk.
    :param plugins: the plugins installed here.
    :returns: the column names; ``()`` for a type that declares none, or whose plugin is not installed.
    """
    declared = plugins.field_names(type_name)
    return tuple(column for column in TYPE_FIELD_NAMES if COLUMN_FIELDS.get(column, column) in declared)


def catalog_path_key(path: str) -> str:
    """The normalized spelling a root-relative path is matched by (``path_key``, [[data-model#cache-schema]]):
    case folded and separators unified exactly where this filesystem does, through :func:`os.path.normcase`.

    :param path: root-relative, ``/``-separated.
    :returns: its key.
    """
    return os.path.normcase(path)


def rehudb_path(cache_dir: Path, rehuco_id: UUID) -> Path:
    """Where a ``.rehuco``'s cache lives -- named by its rehuco id, so it follows the file wherever it moves.

    :param cache_dir: the local cache folder the app chose; never a share.
    :param rehuco_id: the ``.rehuco``'s :attr:`~rehuco_core.RehucoFile.rehuco_id`.
    :returns: the cache file's path.
    """
    return cache_dir / f"{rehuco_id}{REHUDB_SUFFIX}"


def count_unreachable_roots(path: Path) -> int:
    """How many roots a cache holds rows for that its last scan could not reach -- rows that come back only when
    the root is reachable again, so removing the cache loses them until then.

    Read **immutable**, which opens the file for reading alone and creates nothing: a plain read-only connection to a
    WAL file leaves its ``-shm`` and ``-wal`` behind, and a file that is not a current cache is never created,
    migrated or discarded here, so asking never changes the cache. The cost is that a ``-wal`` left by a crash is not
    read, so what a crashed run had not yet checkpointed is not counted: this is for a cache nothing has open.

    :param path: the cache file.
    :returns: the roots marked unreachable; ``0`` when the file cannot be read as a cache.
    """
    try:
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro&immutable=1", uri=True)) as reader:
            return reader.execute("SELECT COUNT(*) FROM roots WHERE reachable = 0").fetchone()[0]
    except sqlite3.Error:
        return 0


class CatalogCache:  # pylint: disable=too-many-public-methods
    """An open ``.rehudb``, current-version, on the thread that opened it.

    Built by :meth:`open`; closed by :meth:`close` or by leaving a ``with`` block.

    :param connection: an open, configured, migrated connection.
    :param path: the file it is connected to.
    """

    def __init__(self, connection: sqlite3.Connection, path: Path) -> None:
        self.__connection: Final = connection
        self.__path: Final = path

    @classmethod
    def open(cls, path: Path, *, chain: SchemaChain = CHAIN) -> CatalogCache:
        """Open the cache at ``path``, creating it, upgrading it, or discarding and rebuilding it.

        A file this build cannot use -- stamped newer than ``chain`` reaches, or not a database -- is
        deleted with its WAL sidecars and created again, the reason logged.

        :param path: the cache file; its folder is created when missing.
        :param chain: the schema chain to bring the file up to -- this build's, unless a test needs another.
        :returns: the open cache.
        :raises OSError: the folder could not be created, or a discarded file could not be deleted.
        :raises sqlite3.Error: SQLite refused something even on a fresh file.
        """
        path.parent.mkdir(parents=True, exist_ok=True)
        head = chain_head(chain, BASE_VERSION)
        connection = cls.__connect(path)
        try:
            version = cls.__user_version(connection)
            reason = None if version <= head else f"its schema version {version} is newer than this build's {head}"
        except sqlite3.OperationalError:
            # a lock, a WAL recovery in progress, an unreadable path -- the file may be perfectly good,
            # and the one thing not to do about it is delete it
            connection.close()
            raise
        except sqlite3.DatabaseError as error:
            version, reason = BASE_VERSION, f"it is not a database ({error})"
        if reason is not None:
            LOG.warning("Discarding the catalog cache %s and rebuilding it: %s.", path, reason)
            connection.close()
            cls.__discard(path)
            connection = cls.__connect(path)
            version = BASE_VERSION
        try:
            cls.__configure(connection, fresh=version == BASE_VERSION)
            cls.__migrate(connection, version, chain)
            migrated = cls.__user_version(connection)
            if migrated >= FOLD_STAMP_VERSION:
                cls.__refold_if_stale(connection, migrated)
        except BaseException:
            connection.close()
            raise
        return cls(connection, path)

    @classmethod
    def open_to_read(cls, path: Path) -> CatalogCache:
        """Open a cache another program keeps, to read it alone (#440): never created, upgraded or discarded.

        No statement writes it. Not ``mode=ro``, which leaves a ``-wal`` and a ``-shm`` beside a cache nothing else has
        open; this way, a ``-wal`` a program that did not close left behind is folded into the file when this closes.

        :param path: the cache file.
        :returns: the open cache.
        :raises sqlite3.Error: there is no such file, it cannot be read now, or it is not at this build's version.
        """
        connection = sqlite3.connect(
            f"{cls.__file_uri(path)}?mode=rw", uri=True, autocommit=True, timeout=BUSY_TIMEOUT_MS / 1000
        )
        try:
            connection.execute("PRAGMA query_only = ON")
            version, head = cls.__user_version(connection), chain_head(CHAIN, BASE_VERSION)
            if version != head:
                raise sqlite3.DatabaseError(f"its schema version is {version}, and this build reads {head}")
        except BaseException:
            connection.close()
            raise
        return cls(connection, path)

    @staticmethod
    def __file_uri(path: Path) -> str:
        """A file's address as SQLite takes it: a share's server is in the path, as it refuses one as the host.

        :param path: the file.
        """
        posix = path.absolute().as_posix()
        return f"file://{'' if posix.startswith('/') else '/'}{quote(posix, safe='/:')}"

    # region Lifetime

    @property
    def path(self) -> Path:
        """The file this cache is connected to."""
        return self.__path

    @property
    def schema_version(self) -> int:
        """The schema version the file is stamped with."""
        return self.__user_version(self.__connection)

    @property
    def connection(self) -> sqlite3.Connection:
        """The connection itself, for a caller that needs a pragma or a statement this class has no word for."""
        return self.__connection

    def close(self) -> None:
        """Close the connection; the cache is unusable afterward."""
        self.__connection.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, traceback: TracebackType | None
    ) -> None:
        self.close()

    # endregion

    # region Roots

    def roots(self) -> tuple[CatalogRoot, ...]:
        """Every root, in the ``.rehuco``'s order.

        :returns: the root rows.
        """
        cursor = self.__connection.execute(
            "SELECT id, label, path, position, removable, reachable, scanned_at, root_file, temporary_folder "
            "FROM roots ORDER BY position"
        )
        return tuple(
            CatalogRoot(
                root_id=UUID(root_id),
                label=label,
                path=Path(path),
                position=position,
                removable=bool(removable),
                reachable=None if reachable is None else bool(reachable),
                scanned_at=scanned_at,
                root_file=None if root_file is None else Path(root_file),
                temporary_folder=temporary_folder,
            )
            for root_id, label, path, position, removable, reachable, scanned_at, root_file, temporary_folder in cursor
        )

    def reconcile_roots(self, roots: Sequence[MappedRoot], held_files: Collection[Path] = ()) -> frozenset[UUID]:
        """Bring the ``roots`` table in line with a ``.rehuco``'s roots, matched by id.

        A root already here keeps its resources whatever changed about it -- label, path, order, the
        removable flag, the ``.rehuroot`` it was read from. A new id gets a row with nothing scanned under it. An id
        the ``.rehuco`` no longer has loses its row, and its resources with it -- unless the row was read from one of
        ``held_files``: a root whose ``.rehuroot`` the ``.rehuco`` still lists but cannot read, whose rows are kept as
        an offline root's are, until the root is removed from the ``.rehuco`` (#577).

        :param roots: the ``.rehuco``'s roots this machine reaches, in its order.
        :param held_files: the ``.rehuroot`` files the ``.rehuco`` lists and cannot read.
        :returns: the ids of the rows kept for ``held_files``.
        """
        wanted = {str(root.root_id) for root in roots}
        held_keys = {path_key(path) for path in held_files}
        with self.__transaction() as connection:
            for position, root in enumerate(roots):
                connection.execute(
                    "INSERT INTO roots (id, label, path, position, removable, root_file, temporary_folder) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT (id) DO UPDATE SET label = excluded.label, path = excluded.path, "
                    "position = excluded.position, removable = excluded.removable, root_file = excluded.root_file, "
                    "temporary_folder = excluded.temporary_folder",
                    (
                        str(root.root_id),
                        root.label,
                        str(root.path),
                        position,
                        int(root.removable),
                        None if root.file is None else str(root.file),
                        root.temporary_folder,
                    ),
                )
            held: set[UUID] = set()
            stale: list[tuple[str]] = []
            for root_id, root_file in connection.execute("SELECT id, root_file FROM roots"):
                if root_id in wanted:
                    continue
                if root_file is not None and path_key(root_file) in held_keys:
                    held.add(UUID(root_id))
                else:
                    stale.append((root_id,))
            connection.executemany("DELETE FROM roots WHERE id = ?", stale)
            if stale:
                self.__prune_values(connection)
        return frozenset(held)

    def mark_root_unreachable(self, root_id: UUID) -> None:
        """Record that a root would not list -- and nothing else: its rows stay exactly as they were.

        :param root_id: the root.
        """
        self.mark_root_reachable(root_id, False)

    def mark_root_reachable(self, root_id: UUID, reachable: bool) -> None:
        """Record whether a root's folder can be reached -- what its file notifier last saw, or a scan (#511). Its rows
        stay exactly as they were.

        :param root_id: the root.
        :param reachable: whether it can be reached.
        """
        with self.__transaction() as connection:
            connection.execute("UPDATE roots SET reachable = ? WHERE id = ?", (int(reachable), str(root_id)))

    def remove_root(self, root_id: UUID) -> None:
        """Delete a root and, by cascade, everything found under it; then hand the space back.

        ``PRAGMA incremental_vacuum`` rather than ``VACUUM``: the file was created to allow it, and it frees
        the pages the cascade emptied without rewriting the rest.

        :param root_id: the root.
        """
        with self.__transaction() as connection:
            connection.execute("DELETE FROM roots WHERE id = ?", (str(root_id),))
            self.__prune_values(connection)
        # a pragma that steps: it frees pages only as its rows are read
        self.__connection.execute("PRAGMA incremental_vacuum").fetchall()

    def clear_root(self, root_id: UUID) -> None:
        """Delete everything found under a root but keep the root, never scanned, so a scan starts it over -- what a
        root pointed at another location needs (#717): the records under the old one are no records of the new one.

        :param root_id: the root.
        """
        with self.__transaction() as connection:
            connection.execute("DELETE FROM resources WHERE root_id = ?", (str(root_id),))
            connection.execute("UPDATE roots SET reachable = NULL, scanned_at = NULL WHERE id = ?", (str(root_id),))
            self.__prune_values(connection)
        # a pragma that steps: it frees pages only as its rows are read
        self.__connection.execute("PRAGMA incremental_vacuum").fetchall()

    # endregion

    # region Resources

    # one scan's findings, applied in one transaction
    def apply_root_scan(  # pylint: disable=too-many-arguments,too-many-locals
        self,
        root_id: UUID,
        records: Sequence[CatalogRecord],
        *,
        unchanged: Sequence[str] = (),
        identities: Mapping[str, str] | None = None,
        last_watched: Mapping[str, LastWatched] | None = None,
        scanned_at: float | None = None,
        effects: RootScanEffects | None = None,
    ) -> bool:
        """Replace a root's resources with what a scan of it found, in one transaction -- mark and sweep.

        A record found again keeps its row id, so a view holding it keeps its place; a record not found is
        removed -- the root listed, so its absence is real.

        **A hardlinked record has one row across every root** (#498): a name whose file another root already holds a
        row for keeps a row only if it wins :class:`HardlinkedRecord`'s rule, the other root's row going instead.

        :param root_id: the root scanned.
        :param records: every record the scan read.
        :param unchanged: the root-relative paths, as spelled now, of the records an incremental scan found
            unchanged and did not read (#373): each keeps its row as it is -- its ``scanned_at`` included, which says
            when it was last *read* -- but for its spelling, which follows a case-only rename.
        :param identities: the file identity (``file_id``) of each record found, read or unchanged, whose file has more
            than one name, by its root-relative path; one scan's own second names already dropped.
        :param last_watched: what the per-user sidecars of each record whose sidecars changed hold, by its
            root-relative path (#794); every other record keeps what its row has.
        :param scanned_at: when the scan ran; now, when omitted.
        :param effects: when given, filled with what the scan changed beyond its rows' content.
        :returns: whether it was applied -- ``False`` when the root was removed while the scan ran, which
            leaves nothing to apply to.
        """
        stamp = time.time() if scanned_at is None else scanned_at
        key = str(root_id)
        with self.__transaction() as connection:
            if connection.execute("SELECT 1 FROM roots WHERE id = ?", (key,)).fetchone() is None:
                LOG.info("The root %s was removed while it was scanned; the scan is dropped.", root_id)
                return False
            effects = effects if effects is not None else RootScanEffects()
            linked = dict(identities or {})
            lost = self.__lose_hardlinks(connection, root_id, linked, effects)
            read = {self.__upsert(connection, key, record, stamp) for record in records if record.path not in lost}
            kept = read | self.__keep_unchanged(connection, key, [path for path in unchanged if path not in lost])
            gone = self.__sweep(connection, key, kept)
            self.__write_identities(
                connection, key, {path: file_id for path, file_id in linked.items() if path not in lost}
            )
            for path, watched in (last_watched or {}).items():  # a lost name has no row left, so nothing is written
                self.__write_last_watched(connection, key, path, watched)
            connection.execute("UPDATE roots SET reachable = 1, scanned_at = ? WHERE id = ?", (stamp, key))
            effects.touched.update(read, gone)
            self.__prune_values(connection)
        return True

    def signatures(self, root_id: UUID) -> dict[str, RecordSignature]:
        """Every row under a root, as much of it as an incremental scan compares against (#373).

        :param root_id: the root.
        :returns: the signatures, keyed by path key (:func:`catalog_path_key`); as many as the last scan found,
            which is the total the next one reports progress against.
        """
        cursor = self.__connection.execute(
            "SELECT path_key, path, mtime_ns, size, error, sidecars FROM resources WHERE root_id = ?", (str(root_id),)
        )
        return {key: RecordSignature(*fields) for key, *fields in cursor}

    def resource_count(self, root_id: UUID) -> int:
        """How many rows a root holds -- what removing it would drop (#378).

        :param root_id: the root.
        :returns: its cached resources, ``.rehu`` and legacy ``.tc`` alike.
        """
        sql = "SELECT COUNT(*) FROM resources WHERE root_id = ?"
        return self.__connection.execute(sql, (str(root_id),)).fetchone()[0]

    def resource_type(self, root_id: UUID, relative: str) -> str | None:
        """The type a cached record says its resource is, for the Roots view to tell a reference pack (#456).

        An indexed lookup on ``(root_id, path_key)`` -- no record is read from disk, so a record the cache has not
        scanned yet answers ``None`` until the next scan.

        :param root_id: the root.
        :param relative: the record's root-relative path.
        :returns: the type as the record spells it (an alias included, ``""`` for a typeless record), or ``None``
            when no row holds that path.
        """
        row = self.__connection.execute(
            "SELECT type FROM resources WHERE root_id = ? AND path_key = ?", (str(root_id), catalog_path_key(relative))
        ).fetchone()
        return None if row is None else row[0]

    def resource_uuid(self, root_id: UUID, relative: str) -> str | None:
        """The id a cached record carries, for the Roots view to name an image copied out of its resource (#395).

        An indexed lookup like :meth:`resource_type`: nothing is read from disk.

        :param root_id: the root.
        :param relative: the record's root-relative path.
        :returns: the id, ``""`` for a legacy record (which has none until converted), or ``None`` when no row holds
            that path.
        """
        row = self.__connection.execute(
            "SELECT uuid FROM resources WHERE root_id = ? AND path_key = ?", (str(root_id), catalog_path_key(relative))
        ).fetchone()
        return None if row is None else row[0]

    def signature(self, root_id: UUID, relative: str) -> RecordSignature | None:
        """One row's signature, for verify-on-access ([[data-model#scan-and-staleness]]).

        :param root_id: the root.
        :param relative: the record's root-relative path.
        :returns: the signature, or ``None`` when no row holds that path.
        """
        row = self.__connection.execute(
            "SELECT path, mtime_ns, size, error, sidecars FROM resources WHERE root_id = ? AND path_key = ?",
            (str(root_id), catalog_path_key(relative)),
        ).fetchone()
        return RecordSignature(*row) if row is not None else None

    def locate(self, path: Path, roots: Sequence[CatalogRoot] | None = None) -> CatalogLocation | None:
        """Which root ``path`` is under, and where beneath it.

        Compared component by component, each one normalized as the filesystem would
        (:func:`os.path.normcase`), so a root ``D:/lib`` holds ``d:/LIB/x.rehu`` on Windows and never
        ``D:/lib2/x.rehu`` anywhere. Roots no longer nest -- an add refuses it and a scan never enters another root
        (#498) -- but a file opened nesting is flagged rather than refused, and for it the innermost root answers: the
        one whose scan holds the record's row.

        :param path: an absolute path.
        :param roots: :meth:`roots`, when the caller has just read them for many paths -- one query instead of one per
            path (#487); read here when ``None``.
        :returns: the location, its relative part spelled as ``path`` spells it; ``None`` outside every root, for a
            root's own folder, which is no record, and in a root's temporary folder, whose staged copies are none either
            (#735): so a save, a verify, a listing and the notifier's events all pass that folder over.
        """
        parts = self.__normalized_parts(path)
        holding = (
            root
            for root in (self.roots() if roots is None else roots)
            if len(parts) > len(root.path.parts) and parts[: len(root.path.parts)] == self.__normalized_parts(root.path)
        )
        best = max(holding, key=lambda root: len(root.path.parts), default=None)
        if best is None:
            return None
        relative = "/".join(path.parts[len(best.path.parts) :])
        return None if best.holds_no_record(relative) else CatalogLocation(best, relative)

    def upsert_record(self, root_id: UUID, record: CatalogRecord, *, scanned_at: float | None = None) -> bool:
        """Write one record read outside a scan -- after a save or a conversion (#373).

        A ``.rehu`` written where a same-stem ``.tc`` had a row takes that row over, keeping its id: converting a
        record replaces its row in place ([[data-model#cache-schema]]).

        :param root_id: the root it is under.
        :param record: what it holds, its path root-relative.
        :param scanned_at: when it was read; now, when omitted.
        :returns: whether it was written -- ``False`` when the root is not in the cache.
        """
        stamp = time.time() if scanned_at is None else scanned_at
        key = str(root_id)
        with self.__transaction() as connection:
            if connection.execute("SELECT 1 FROM roots WHERE id = ?", (key,)).fetchone() is None:
                return False
            self.__upsert(connection, key, record, stamp)
            self.__prune_values(connection)
        return True

    def write_last_watched(self, root_id: UUID, relative: str, watched: LastWatched) -> bool:
        """Write what one record's per-user sidecars hold, read outside a scan (#794). Its row is otherwise as it was.

        :param root_id: the root it is under.
        :param relative: the record's root-relative path.
        :param watched: what its sidecars hold.
        :returns: whether it was written -- ``False`` when no row holds that path.
        """
        with self.__transaction() as connection:
            return self.__write_last_watched(connection, str(root_id), relative, watched)

    def remove(self, path: Path) -> bool:
        """Delete the row of a record that is gone (#373).

        :param path: the record's absolute path.
        :returns: whether a row was deleted.
        """
        location = self.locate(path)
        if location is None:
            return False
        with self.__transaction() as connection:
            removed = connection.execute(
                "DELETE FROM resources WHERE root_id = ? AND path_key = ?",
                (str(location.root.root_id), catalog_path_key(location.relative)),
            ).rowcount
            if removed:
                self.__prune_values(connection)
        return bool(removed)

    def apply_relocation(self, pairs: Sequence[tuple[Path, Path]]) -> int:
        """Apply a rename that ran, without reading a record (#373).

        ``pairs`` is the rename's executed plan (:attr:`~rehuco_core.RehuRenamer.executed`), and the one rule
        applied is the renamer's own (:meth:`~rehuco_core.RehuRenamer.relocate`): **a path at or beneath a renamed
        source lands at the same offset beneath its destination**. A directory-scoped rename's one pair is the
        directory, so every record beneath it is rebased; a file-scoped one's pairs are files, so only its own
        record's row matches and its siblings, which have no rows, change nothing. Each row keeps its own spelling
        of the part that did not move.

        A row already at a destination is stale -- the rename found nothing there -- and is dropped first. A
        source at or above a root's own folder moves the root rather than anything in it: its rows' relative
        paths stay right, and where the root now is is the ``.rehuco``'s to say.

        **A move to another root** (#339) carries the rows into that root, and one to a folder under no root drops
        them: the record is no longer anything this catalog lists. A source under no root has no rows to carry; the
        record joins its new root when it is next read there.

        :param pairs: ``(source, destination)`` absolute paths, as the rename ran them.
        :returns: how many rows were rebased or dropped.
        """
        roots = self.roots()
        moved = 0
        with self.__transaction() as connection:
            for source, destination in pairs:
                source_place = self.__place_in(roots, source, report_root_move=True)
                if source_place is None:
                    continue
                destination_place = self.__place_in(roots, destination, report_root_move=False)
                if destination_place is None:
                    moved += self.__drop(connection, *source_place)
                else:
                    moved += self.__rebase(connection, source_place, destination_place)
            if moved:
                self.__prune_values(connection)
        return moved

    def resource_ids(self, paths: Sequence[Path]) -> set[int]:
        """The rows at or beneath each of ``paths`` -- what a rename or a write may have changed, asked before and
        after it so a browser can update just those rows in place (#379).

        :param paths: absolute paths, of records or of folders; one under no root adds nothing.
        :returns: the rows' ids.
        """
        return {resource_id for _, (resource_id, _) in self.__subtree_rows(paths)}

    def record_paths(self, paths: Sequence[Path]) -> list[Path]:
        """The records whose rows are at or beneath each of ``paths`` -- what a folder deleted or replaced outside the
        app held, for the records to be checked against the disk (#511).

        :param paths: absolute paths, of records or of folders; one under no root adds nothing.
        :returns: the records' absolute paths, each once.
        """
        found = (root.path.joinpath(*relative.split("/")) for root, (_, relative) in self.__subtree_rows(paths))
        return list(dict.fromkeys(found))

    def __subtree_rows(self, paths: Sequence[Path]) -> Iterator[tuple[CatalogRoot, tuple[int, str]]]:
        """Each row at or beneath each of ``paths``, under every root holding it, with that root.

        :param paths: absolute paths, of records or of folders.
        :yields: ``(root, (row id, root-relative path))``.
        """
        roots = self.roots()
        for path in paths:
            parts = self.__normalized_parts(path)
            for root in roots:
                depth = len(root.path.parts)
                if len(parts) <= depth or parts[:depth] != self.__normalized_parts(root.path):
                    continue
                relative = "/".join(path.parts[depth:])
                cursor = self.__connection.execute(
                    f"SELECT id, path FROM resources WHERE root_id = ? AND {SUBTREE_CLAUSE}",  # nosec  # B608: fixed
                    (str(root.root_id), *self.__subtree_keys(relative)),
                )
                for row in cursor:
                    yield root, row

    def rows(self, query: CatalogQuery | None = None, *, ids: Collection[int] | None = None) -> list[CatalogRow]:
        """The resources matching ``query``, in root order and then by path.

        :param query: what to match; ``None`` reads every row.
        :param ids: when given, only these rows are read -- the few a rename or a write touched (#379); each is one
            parameter, so the set is meant to be small.
        :returns: the rows.
        """
        return self.__rows_where(*self.__where(query if query is not None else CatalogQuery(), ids))

    def __rows_where(self, where: str, parameters: tuple[object, ...]) -> list[CatalogRow]:
        """The rows a condition over ``resources r`` joined to ``roots`` matches, in root order and then by path.

        :param where: the condition, built from fixed fragments only.
        :param parameters: its parameters, one per placeholder.
        :returns: the rows.
        """
        # the value tables and the rows read in one snapshot: a write committing between them would leave rows
        # without their names (#528)
        with self.__read():
            values = {table: self.__values(table, join, where, parameters) for table, join in VALUE_JOINS}
            site_ids = self.__site_ids(where, parameters)
            values[ALTERNATE_TITLES_TABLE] = self.__alternate_titles(where, parameters)
            license_checks = self.__license_checks(where, parameters)
            cursor = self.__connection.execute(
                f"SELECT r.id, r.root_id, roots.label, r.scanned_at, {SELECTED_COLUMNS} "  # nosec  # B608: fixed names
                f"FROM resources r JOIN roots ON roots.id = r.root_id WHERE {where} "
                "ORDER BY roots.position, r.path_key",
                parameters,
            )
            return self.__rows_read(cursor, values, site_ids, license_checks)

    @classmethod
    def __rows_read(
        cls,
        cursor: sqlite3.Cursor,
        values: dict[str, dict[int, tuple[str, ...]]],
        site_ids: dict[int, tuple[tuple[str, str], ...]],
        license_checks: dict[int, tuple[CatalogLicenseCheck, ...]],
    ) -> list[CatalogRow]:
        """The rows a :meth:`rows` statement reads, each with its names, its sources' ids and its license checks.

        :param cursor: the statement, its columns the id, the root's id and label, when scanned, then
            :data:`RESOURCE_COLUMNS`.
        :param values: each value table's names, and the alternate titles under :data:`ALTERNATE_TITLES_TABLE`, by
            resource id (:meth:`__values`, :meth:`__alternate_titles`).
        :param site_ids: the sources' ids, by resource id (:meth:`__site_ids`).
        :param license_checks: the license checks, by resource id (:meth:`__license_checks`).
        :returns: the rows, in the statement's order.
        """
        rows: list[CatalogRow] = []
        # one UUID per root, shared by its rows: a reader keeping every row (#455) has the collector track each (#500)
        root_uuids: dict[str, UUID] = {}
        for resource_id, root_id, root_label, scanned_at, *fields in cursor:
            root_uuid = root_uuids.get(root_id)
            if root_uuid is None:
                root_uuid = root_uuids[root_id] = UUID(root_id)
            record = cls.__record_read(
                resource_id,
                fields,
                values,
                site_ids.get(resource_id, ()),
                license_checks.get(resource_id, ()),
            )
            rows.append(CatalogRow(resource_id, root_uuid, root_label, record, scanned_at))
        return rows

    def find_by_site_id(self, site: str, site_id: str, root_id: UUID | None = None) -> list[CatalogRow]:
        """The records one of whose sources names ``site_id`` on ``site`` ([[assets#site-id]]): one indexed lookup,
        which is how a library rescan finds the record for a store listing again.

        :param site: the source's site -- its publisher, the scraper's ``site_name`` -- matched ignoring ASCII case.
        :param site_id: the store's own id for the item, matched exactly.
        :param root_id: when given, only records under this root.
        :returns: the rows, in :meth:`rows`' order; empty when none matches.
        """
        if root_id is None:
            return self.__rows_where(SITE_ID_CLAUSE, (site, site_id))
        return self.__rows_where(f"{SITE_ID_CLAUSE} AND r.root_id = ?", (site, site_id, str(root_id)))

    def find_by_uuid(self, uuid: str) -> list[CatalogRow]:
        """The records carrying ``uuid``, which is how a bookmark finds its record's place ([[plugins#bookmarks]]): one
        indexed lookup. Copies of one record share its id, so there may be several.

        :param uuid: the record's id, matched exactly; an empty one, as a legacy record has, finds nothing.
        :returns: the rows, in :meth:`rows`' order; empty when none matches.
        """
        return self.__rows_where("r.uuid = ?", (uuid,)) if uuid else []

    def row_at(self, root_id: UUID, relative: str) -> CatalogRow | None:
        """The record at a place under a root, which is how a web page's address names it (#440): one indexed lookup.

        :param root_id: the root.
        :param relative: the record's root-relative path, ``/``-separated; matched as the filesystem compares names.
        :returns: its row, or ``None``.
        """
        rows = self.__rows_where("r.root_id = ? AND r.path_key = ?", (str(root_id), catalog_path_key(relative)))
        return rows[0] if rows else None

    def last_watched(self, username: str, limit: int, root_ids: Collection[UUID] | None = None) -> list[WatchedRow]:
        """The tutorials a user watched last (#794, [[nodes#web-pages]]): one indexed lookup.

        A record that is no tutorial any more, or could not be read, is left out, whatever its sidecars hold.

        :param username: the user; one whose name can name no sidecar (:func:`~rehuco_core.user_slug`) has none.
        :param limit: how many at most, counted after everything left out.
        :param root_ids: when given, only records under these roots.
        :returns: the tutorials, the most recent first.
        """
        user = slug_or_none(username)
        if user is None:
            return []
        types = ", ".join("?" * len(TUTORIAL_PLUGIN.keys))
        sql = (
            "SELECT w.resource_id, w.last_watched FROM resource_last_watched w "
            "JOIN resources r ON r.id = w.resource_id "
            f"WHERE w.user = ? AND r.error IS NULL AND r.type COLLATE NOCASE IN ({types}) "  # nosec  # B608: fixed
        )
        parameters: list[object] = [user, *TUTORIAL_PLUGIN.keys]
        if root_ids is not None:
            sql += "AND r.root_id IN (SELECT value FROM json_each(?)) "
            parameters.append(json.dumps([str(root_id) for root_id in root_ids]))
        sql += "ORDER BY w.last_watched DESC, r.path_key LIMIT ?"
        watched = self.__connection.execute(sql, (*parameters, limit)).fetchall()
        if not watched:
            return []
        rows = {row.resource_id: row for row in self.rows(ids=[resource_id for resource_id, _ in watched])}
        # a write between the two reads may have removed one
        return [WatchedRow(rows[resource_id], time_) for resource_id, time_ in watched if resource_id in rows]

    def library_cursor(self, site: str, root_id: UUID) -> LibraryCursor:
        """How far ``site``'s records in a root reach in its library ([[acquisition-tooling#library-scan-job]]): the
        records are the scan's cursor, so nothing has to be written per item for a scan to know where it stands.

        A record counts when one of its sources names a store id on ``site``, as :meth:`find_by_site_id` finds it;
        ``acquired`` is the store's own date for the item, so whichever source carries the id, the record sits where
        the store's listing has it. It compares as text, since it is stored in UTC with fixed precision
        ([[assets#block]]). **Only a time to the millisecond counts**: a partial date, typed in or from another store,
        sorts by its text rather than by its time, and a larger one would put the cursor past items never filed.

        :param site: the site, its sources' publisher, matched ignoring ASCII case.
        :param root_id: the root.
        :returns: the cursor; empty when the site has no record there with an ``acquired``.
        """
        with self.__read():
            (acquired,) = self.__connection.execute(
                "SELECT MAX(r.acquired) FROM resources r "  # nosec  # B608: fixed fragments
                f"WHERE r.root_id = ? AND length(r.acquired) >= ? AND {SITE_CLAUSE}",
                (str(root_id), ACQUIRED_MILLISECOND_LENGTH, site),
            ).fetchone()
            if acquired is None:
                return LibraryCursor()
            cursor = self.__connection.execute(
                "SELECT s.site_id FROM resources r JOIN resource_sources s ON s.resource_id = r.id "
                "WHERE r.root_id = ? AND s.site = ? AND substr(r.acquired, 1, ?) = ?",
                (str(root_id), site, ACQUIRED_MILLISECOND_LENGTH, acquired[:ACQUIRED_MILLISECOND_LENGTH]),
            )
            return LibraryCursor(acquired, frozenset(site_id for (site_id,) in cursor))

    def library_rows(self, site: str, root_id: UUID) -> list[CatalogRow]:
        """``site``'s records in a root, as :meth:`library_cursor` counts them: what a full rescan checks the library
        against, to find the items that left the account ([[assets#online-only]]).

        :param site: the site, matched as :meth:`library_cursor` matches it.
        :param root_id: the root.
        :returns: the rows, in :meth:`rows`' order.
        """
        return self.__rows_where(f"r.root_id = ? AND {SITE_CLAUSE}", (str(root_id), site))

    def root_rows(self, root_id: UUID) -> list[CatalogRow]:
        """Every record of a root, readable or not: what the rebalance finds its bucketed folders by (#681).

        :param root_id: the root.
        :returns: the rows, in :meth:`rows`' order.
        """
        return self.__rows_where("r.root_id = ?", (str(root_id),))

    def changed_license_groups(
        self, root_ids: Collection[UUID], licenses: Collection[str] | None = None
    ) -> list[ChangedLicenseGroup]:
        """The records holding a license whose store text changed since they read it, one group per license, address
        and original text (#724): what the License Update dialog offers to update.

        :param root_ids: the roots to look under; a record of any other is left out.
        :param licenses: only these license ids; every one when ``None``.
        :returns: the groups, by license, address and original hash, each with its records in root order and then by
            path.
        """
        roots = {root.root_id: root.path for root in self.roots() if root.root_id in root_ids}
        cursor = self.__connection.execute(
            "SELECT c.license, c.url, c.original_hash, r.root_id, r.path FROM resource_license_checks c "
            "JOIN resources r ON r.id = c.resource_id JOIN roots ON roots.id = r.root_id WHERE c.changed_upstream = 1 "
            "ORDER BY c.license, c.url, c.original_hash, roots.position, r.path_key"
        )
        groups: dict[tuple[str, str | None, str | None], list[Path]] = {}
        for license_id, url, original_hash, root_id, path in cursor:
            root = roots.get(UUID(root_id))
            if root is None or (licenses is not None and license_id not in licenses):
                continue
            groups.setdefault((license_id, url, original_hash), []).append(root.joinpath(*path.split("/")))
        return [ChangedLicenseGroup(*key, tuple(records)) for key, records in groups.items()]

    def license_urls(self, root_id: UUID) -> list[str]:
        """The distinct addresses of the licenses of a root a library scan may have to write (#725): those stating one,
        holding a hash or never checked. One flagged without a hash is the License Update's, never the scan's.

        :param root_id: the root.
        :returns: the addresses, sorted.
        """
        cursor = self.__connection.execute(
            "SELECT DISTINCT c.url FROM resource_license_checks c JOIN resources r ON r.id = c.resource_id "
            "WHERE r.root_id = ? AND c.url IS NOT NULL AND (c.original_hash IS NOT NULL OR c.changed_upstream = 0) "
            "ORDER BY c.url",
            (str(root_id),),
        )
        return [url for (url,) in cursor]

    def due_license_checks(self, root_id: UUID, hashes: Mapping[str, str]) -> dict[str, dict[str, str]]:
        """The licenses of a root whose flag must change, or that were never checked, given the hash of the store's text
        at each address (#725): a hash that differs from the original and a flag not set, a hash that matches and a
        flag set, or no hash and no flag.

        :param root_id: the root.
        :param hashes: the hash of the store's text read now, by address; a license at another address is left out.
        :returns: the address of each due license by its id, by the record's root-relative path, in path order.
        """
        if not hashes:
            return {}
        fresh = ", ".join("(?, ?)" for _ in hashes)
        cursor = self.__connection.execute(
            f"WITH fresh (url, hash) AS (VALUES {fresh}) "
            "SELECT r.path, c.license, c.url FROM resource_license_checks c "
            "JOIN resources r ON r.id = c.resource_id JOIN fresh f ON f.url = c.url "
            "WHERE r.root_id = ? AND ("
            "(c.original_hash IS NOT NULL AND (c.original_hash <> f.hash) <> c.changed_upstream) "
            "OR (c.original_hash IS NULL AND c.changed_upstream = 0)) "
            "ORDER BY r.path_key, c.rowid",  # nosec  # B608: fixed fragments, values are parameters
            (*(part for pair in hashes.items() for part in pair), str(root_id)),
        )
        due: dict[str, dict[str, str]] = {}
        for path, license_id, url in cursor:
            due.setdefault(path, {})[license_id] = url
        return due

    @classmethod
    def __record_read(
        cls,
        resource_id: int,
        fields: Sequence[object],
        values: dict[str, dict[int, tuple[str, ...]]],
        site_ids: tuple[tuple[str, str], ...],
        license_checks: tuple[CatalogLicenseCheck, ...],
    ) -> CatalogRecord:
        """One row's record, from its :data:`RESOURCE_COLUMNS`, the value tables' names, its sources' ids and its
        license checks.

        :param resource_id: the row's id.
        :param fields: its columns, in :data:`RESOURCE_COLUMNS` order.
        :param values: each value table's names, and the alternate titles under :data:`ALTERNATE_TITLES_TABLE`, by
            resource id (:meth:`__values`, :meth:`__alternate_titles`).
        :param site_ids: its ``(site, site_id)`` pairs, in order (:meth:`__site_ids`).
        :param license_checks: its licenses' checks, in order (:meth:`__license_checks`).
        :returns: the record.
        """
        columns_read: dict[str, Any] = dict(zip(RESOURCE_COLUMNS, fields, strict=True))
        columns_read["kind"] = RecordKind(columns_read["kind"])
        columns_read["level"] = cls.__json_read(columns_read["level"], tuple)
        columns_read["compatibility"] = cls.__json_read(
            columns_read["compatibility"], lambda stored: tuple(stored.items())
        )
        return CatalogRecord(
            **columns_read,
            authors=values["authors"].get(resource_id, ()),
            tags=values["tags"].get(resource_id, ()),
            publishers=values["publishers"].get(resource_id, ()),
            formats=values["formats"].get(resource_id, ()),
            licenses=values["licenses"].get(resource_id, ()),
            alternate_titles=values[ALTERNATE_TITLES_TABLE].get(resource_id, ()),
            site_ids=site_ids,
            license_checks=license_checks,
        )

    # endregion

    # region Internals

    @contextmanager
    def __read(self) -> Generator[None]:
        """One read transaction: every statement in it sees the snapshot its first one took, whatever another
        connection commits meanwhile; ended on the way out, an exception's included."""
        self.__connection.execute("BEGIN")
        try:
            yield
        finally:
            self.__connection.execute("COMMIT")

    @contextmanager
    def __transaction(self) -> Generator[sqlite3.Connection]:
        """One write transaction: committed on a clean exit, rolled back on any other."""
        with self.__write(self.__connection):
            yield self.__connection

    @staticmethod
    @contextmanager
    def __write(connection: sqlite3.Connection) -> Generator[None]:
        """``BEGIN IMMEDIATE`` -- the write lock taken up front, so a second writer waits at the start
        rather than failing at the first statement -- then ``COMMIT``, or ``ROLLBACK`` on the way out of an
        exception."""
        connection.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            connection.execute("ROLLBACK")
            raise
        connection.execute("COMMIT")

    @staticmethod
    def __connect(path: Path) -> sqlite3.Connection:
        """A connection with transactions in this module's hands: autocommit, so every one is explicit -- and
        the busy wait set from the first statement, so the version read on open waits out another
        connection's write rather than failing on it."""
        return sqlite3.connect(path, autocommit=True, timeout=BUSY_TIMEOUT_MS / 1000)

    @staticmethod
    def __user_version(connection: sqlite3.Connection) -> int:
        """The file's schema stamp.

        :raises sqlite3.DatabaseError: the file is not a database.
        """
        return connection.execute("PRAGMA user_version").fetchone()[0]

    @staticmethod
    def __discard(path: Path) -> None:
        """Delete a cache file and its WAL sidecars, whichever of them exist."""
        path.unlink(missing_ok=True)
        for suffix in SIDECAR_SUFFIXES:
            path.with_name(path.name + suffix).unlink(missing_ok=True)

    @staticmethod
    def __configure(connection: sqlite3.Connection, *, fresh: bool) -> None:
        """Set the per-connection pragmas, and the one that must precede every table.

        :param connection: the connection.
        :param fresh: whether the file has no schema yet -- the only time ``auto_vacuum`` can be chosen
            without a full ``VACUUM``.
        """
        if fresh:
            connection.execute("PRAGMA auto_vacuum = INCREMENTAL")
        connection.execute("PRAGMA journal_mode = WAL").fetchall()
        connection.execute("PRAGMA foreign_keys = ON")

    @staticmethod
    def __fold_is_current(connection: sqlite3.Connection) -> bool:
        """Whether the fingerprint the file keeps is what :data:`FOLD_PROBE` folds to now."""
        stored = connection.execute("SELECT value FROM cache_meta WHERE key = ?", (FOLD_STAMP_KEY,)).fetchone()
        return stored is not None and stored[0] == fold(FOLD_PROBE)

    @staticmethod
    def __value_joins_at(version: int) -> tuple[tuple[str, str], ...]:
        """The value tables a file at a version has.

        :param version: the version the file is stamped with.
        :returns: :data:`JOINS`, and :data:`FORMATS_JOIN` and :data:`LICENSES_JOIN` from the versions that add them.
        """
        return (
            *JOINS,
            *((FORMATS_JOIN,) if version >= FORMATS_VERSION else ()),
            *((LICENSES_JOIN,) if version >= LICENSES_VERSION else ()),
        )

    @classmethod
    def __refold_if_stale(cls, connection: sqlite3.Connection, version: int) -> None:
        """Write the folded columns again from the real ones when the ``fold`` that wrote them is not this one (#475).

        The file keeps what :data:`FOLD_PROBE` folded to when it last wrote them; a different answer now -- an edit to
        ``fold``, or a Python whose Unicode tables moved -- or none at all (a file just upgraded, whose columns are
        empty) means they cannot be trusted, and a search would silently miss rows. The check is a single read; the
        refill is one transaction of about a second per 100k resources, and no scan.

        :param connection: the cache, at a version with ``cache_meta``.
        :param version: the version the file is stamped with, which says which value tables it has yet.
        """
        if cls.__fold_is_current(connection):
            return
        with cls.__write(connection):
            # another process may have refilled while this one waited for the write lock
            if cls.__fold_is_current(connection):
                return
            resources = connection.execute("SELECT id, title, path FROM resources").fetchall()
            connection.executemany(
                "UPDATE resources SET folded_title = ?, folded_path = ? WHERE id = ?",
                [(fold(title), fold(path), resource_id) for resource_id, title, path in resources],
            )
            for table, _ in cls.__value_joins_at(version):
                names = connection.execute(f"SELECT id, name FROM {table}").fetchall()  # nosec  # B608: fixed names
                connection.executemany(
                    f"UPDATE {table} SET folded = ? WHERE id = ?",  # nosec  # B608: fixed names
                    [(fold(name), value_id) for value_id, name in names],
                )
            if version >= ALTERNATE_TITLES_VERSION:
                titles = connection.execute("SELECT resource_id, position, title FROM alternate_titles").fetchall()
                connection.executemany(
                    "UPDATE alternate_titles SET folded = ? WHERE resource_id = ? AND position = ?",
                    [(fold(title), resource_id, position) for resource_id, position, title in titles],
                )
            connection.execute(
                "INSERT INTO cache_meta (key, value) VALUES (?, ?) "
                "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                (FOLD_STAMP_KEY, fold(FOLD_PROBE)),
            )
        LOG.info("Wrote the catalog cache's folded search columns: another fold wrote them, or none had yet.")

    @classmethod
    def __migrate(cls, connection: sqlite3.Connection, version: int, chain: SchemaChain) -> None:
        """Run every step ``version`` is below, each in its own transaction with its stamp.

        :param connection: the cache.
        :param version: the file's current stamp.
        :param chain: the steps.
        """
        for target, step in sorted(chain, key=lambda pair: pair[0]):
            if version >= target:
                continue
            with cls.__write(connection):
                step(connection)
                connection.execute(f"PRAGMA user_version = {int(target)}")
            LOG.info("Upgraded the catalog cache schema to version %d.", target)
            version = target

    @staticmethod
    def __keep_unchanged(connection: sqlite3.Connection, root_id: str, unchanged: Sequence[str]) -> set[int]:
        """Keep the rows of the records a scan found unchanged, each spelled as found now -- a case-only rename.

        :param connection: the cache, inside the scan's transaction.
        :param root_id: the root scanned.
        :param unchanged: the root-relative paths, as spelled now.
        :returns: the ids of the rows kept; a path with no row adds none.
        """
        kept: set[int] = set()
        for path in unchanged:
            row = connection.execute(
                "UPDATE resources SET path = ?, folded_path = ? WHERE root_id = ? AND path_key = ? RETURNING id",
                (path, fold(path), root_id, catalog_path_key(path)),
            ).fetchone()
            if row is not None:
                kept.add(row[0])
        return kept

    @staticmethod
    def __sweep(connection: sqlite3.Connection, root_id: str, kept: set[int]) -> set[int]:
        """Delete a root's rows that a scan did not find again.

        :param connection: the cache, inside the scan's transaction.
        :param root_id: the root scanned.
        :param kept: the ids of the rows the scan found again.
        :returns: the ids of the rows deleted.
        """
        existing = {row for (row,) in connection.execute("SELECT id FROM resources WHERE root_id = ?", (root_id,))}
        gone = existing - kept
        connection.executemany("DELETE FROM resources WHERE id = ?", [(row,) for row in gone])
        return gone

    @staticmethod
    def __write_identities(connection: sqlite3.Connection, root_id: str, identities: Mapping[str, str]) -> None:
        """Set the file identity on a root's rows: the given ones, and none on every other.

        :param connection: the cache, inside the scan's transaction.
        :param root_id: the root scanned.
        :param identities: the identities of the records kept with more than one name, by root-relative path.
        """
        connection.execute("UPDATE resources SET file_id = NULL WHERE root_id = ?", (root_id,))
        connection.executemany(
            "UPDATE resources SET file_id = ? WHERE root_id = ? AND path_key = ?",
            [(file_id, root_id, catalog_path_key(path)) for path, file_id in identities.items()],
        )

    @staticmethod
    def __write_last_watched(connection: sqlite3.Connection, root_id: str, relative: str, watched: LastWatched) -> bool:
        """Replace what a row holds of its record's per-user sidecars.

        :param connection: the cache, inside a write transaction.
        :param root_id: the root.
        :param relative: the record's root-relative path.
        :param watched: what its sidecars hold.
        :returns: whether a row holds that path.
        """
        row = connection.execute(
            "UPDATE resources SET sidecars = ? WHERE root_id = ? AND path_key = ? RETURNING id",
            (watched.sidecars, root_id, catalog_path_key(relative)),
        ).fetchone()
        if row is None:
            return False
        connection.execute("DELETE FROM resource_last_watched WHERE resource_id = ?", row)
        connection.executemany(
            "INSERT INTO resource_last_watched (resource_id, user, last_watched) VALUES (?, ?, ?)",
            ((row[0], user, last_watched) for user, last_watched in watched.users),
        )
        return True

    @staticmethod
    def __lose_hardlinks(
        connection: sqlite3.Connection, root_id: UUID, identities: Mapping[str, str], effects: RootScanEffects
    ) -> set[str]:
        """Settle each hardlinked record found against the rows other roots hold for the same file.

        The losing name of each pair goes: another root's row is deleted here, and a name of this scan's is
        returned, to be neither written nor kept.

        :param connection: the cache, inside the scan's transaction.
        :param root_id: the root scanned.
        :param identities: the scan's file identities, by root-relative path.
        :param effects: extended with the other roots' rows deleted, and with every pair settled.
        :returns: the root-relative paths of this scan that lose.
        """
        lost: set[str] = set()
        if not identities:
            return lost
        (position,) = connection.execute("SELECT position FROM roots WHERE id = ?", (str(root_id),)).fetchone()
        for path, file_id in identities.items():
            others = connection.execute(
                "SELECT resources.id, resources.path, resources.path_key, roots.id, roots.position FROM resources "
                "JOIN roots ON roots.id = resources.root_id WHERE resources.file_id = ? AND resources.root_id != ?",
                (file_id, str(root_id)),
            ).fetchall()
            for row_id, other_path, other_key, other_root, other_position in others:
                if (other_position, other_key) < (position, catalog_path_key(path)):
                    lost.add(path)
                    pair = HardlinkedRecord(UUID(other_root), other_path, root_id, path)
                else:
                    connection.execute("DELETE FROM resources WHERE id = ?", (row_id,))
                    effects.touched.add(row_id)
                    pair = HardlinkedRecord(root_id, path, UUID(other_root), other_path)
                LOG.warning("%s and %s are one file; only %s keeps a row.", pair.kept, pair.dropped, pair.kept)
                effects.hardlinked.append(pair)
        return lost

    @staticmethod
    def __upsert(connection: sqlite3.Connection, root_id: str, record: CatalogRecord, stamp: float) -> int:
        """Write one record's row and its values, keeping the row's id when it was already there.

        :returns: the row's id.
        """
        names = ", ".join((*DERIVED_COLUMNS, *RESOURCE_COLUMNS))
        updates = ", ".join(f"{column} = excluded.{column}" for column in (*DERIVED_COLUMNS, *RESOURCE_COLUMNS))
        derived = (
            fold(record.title),
            fold(record.path),
            *(bound for field in CatalogRangeField for bound in ValueRange.bounds(getattr(record, field.value))),
        )
        fields = tuple(CatalogCache.__stored(record, column) for column in RESOURCE_COLUMNS)
        key = catalog_path_key(record.path)
        CatalogCache.__adopt_legacy_row(connection, root_id, record, key)
        (resource_id,) = connection.execute(
            "INSERT INTO resources (root_id, path_key, scanned_at, "
            f"{names}) "  # nosec  # B608: fixed names
            f"VALUES (?, ?, ?, {', '.join('?' * (len(DERIVED_COLUMNS) + len(RESOURCE_COLUMNS)))}) "
            "ON CONFLICT (root_id, path_key) DO UPDATE SET scanned_at = excluded.scanned_at, "
            f"{updates} RETURNING id",
            (root_id, key, stamp, *derived, *fields),
        ).fetchone()
        value_names = (record.authors, record.tags, record.publishers, record.formats, record.licenses)
        for (table, join), names_of in zip(VALUE_JOINS, value_names, strict=True):
            CatalogCache.__write_values(connection, table, join, resource_id, names_of)
        connection.execute("DELETE FROM resource_sources WHERE resource_id = ?", (resource_id,))
        connection.executemany(
            "INSERT INTO resource_sources (resource_id, position, site, site_id) VALUES (?, ?, ?, ?)",
            ((resource_id, position, site, site_id) for position, (site, site_id) in enumerate(record.site_ids)),
        )
        connection.execute("DELETE FROM alternate_titles WHERE resource_id = ?", (resource_id,))
        connection.executemany(
            "INSERT INTO alternate_titles (resource_id, position, title, folded) VALUES (?, ?, ?, ?)",
            ((resource_id, position, title, fold(title)) for position, title in enumerate(record.alternate_titles)),
        )
        connection.execute("DELETE FROM resource_license_checks WHERE resource_id = ?", (resource_id,))
        connection.executemany(
            "INSERT OR IGNORE INTO resource_license_checks "
            "(resource_id, license, url, original_hash, changed_upstream) VALUES (?, ?, ?, ?, ?)",
            (
                (resource_id, check.license, check.url, check.original_hash, int(check.changed_upstream))
                for check in record.license_checks
            ),
        )
        return resource_id

    @staticmethod
    def __adopt_legacy_row(connection: sqlite3.Connection, root_id: str, record: CatalogRecord, key: str) -> None:
        """Re-key the row of the ``.tc`` a new ``.rehu`` record converts, so the write that follows lands on it.

        Only for a ``.rehu`` with no row of its own yet, and only a ``.tc`` the scanner would count as covered by
        it: same directory, stem equal case-folded ([[data-model#cache-schema]]). Coverage stops at the directory,
        so a ``.tc`` deeper down is found by the range but never taken.

        :param connection: the cache, inside a write transaction.
        :param root_id: the root.
        :param record: the record about to be written.
        :param key: its path key.
        """
        if record.kind is not RecordKind.REHU:
            return
        if connection.execute("SELECT 1 FROM resources WHERE root_id = ? AND path_key = ?", (root_id, key)).fetchone():
            return
        parent, _, name = record.path.rpartition("/")
        prefix = catalog_path_key(f"{parent}/") if parent else ""
        stem = os.path.splitext(name)[0].casefold()
        candidates = connection.execute(
            "SELECT id, path FROM resources WHERE root_id = ? AND kind = ? AND path_key >= ? AND path_key < ?",
            (root_id, RecordKind.TC.value, prefix, prefix + KEY_RANGE_END),
        )
        for resource_id, path in candidates.fetchall():
            row_parent, _, row_name = path.rpartition("/")
            if catalog_path_key(row_parent) == catalog_path_key(parent) and (
                os.path.splitext(row_name)[0].casefold() == stem
            ):
                connection.execute(
                    "UPDATE resources SET path = ?, path_key = ?, folded_path = ? WHERE id = ?",
                    (record.path, key, fold(record.path), resource_id),
                )
                return

    @staticmethod
    def __normalized_parts(path: Path) -> tuple[str, ...]:
        """``path``'s components, each normalized as this filesystem normalizes a name -- so a prefix test cannot
        mistake ``lib2`` for something inside ``lib``."""
        return tuple(os.path.normcase(part) for part in path.parts)

    @staticmethod
    def __place_in(roots: Sequence[CatalogRoot], path: Path, *, report_root_move: bool) -> tuple[str, str] | None:
        """The root ``path`` is beneath, and where beneath it -- or ``None`` when it is beneath none.

        :param roots: the cache's roots; they do not overlap, so at most one holds ``path``.
        :param path: one end of a renamed pair, absolute.
        :param report_root_move: log a ``path`` at or above a root's own folder -- a rename of the root itself, whose
            rows are left as they are.
        :returns: the root's id and ``path`` relative to it, spelled as ``path`` spells it; ``None`` in a root's
            temporary folder too, which holds no record (#735): a move into it drops the rows, one out of it carries
            none in.
        """
        parts = CatalogCache.__normalized_parts(path)
        for root in roots:
            root_parts = CatalogCache.__normalized_parts(root.path)
            depth = len(root_parts)
            if parts[:depth] == root_parts and len(parts) > depth:
                relative = "/".join(path.parts[depth:])
                return None if root.holds_no_record(relative) else (str(root.root_id), relative)
            if report_root_move and root_parts[: len(parts)] == parts:
                LOG.info("A rename moved the root %s itself; its rows are kept as they are.", root.path)
        return None

    @staticmethod
    def __drop(connection: sqlite3.Connection, root_id: str, path: str) -> int:
        """Remove every row at or beneath ``path`` -- what a move out of every root leaves this cache (#339).

        :param connection: the cache, inside a write transaction.
        :param root_id: the root.
        :param path: root-relative.
        :returns: how many rows went.
        """
        statement = f"DELETE FROM resources WHERE root_id = ? AND {SUBTREE_CLAUSE}"  # nosec  # B608: fixed
        return connection.execute(statement, (root_id, *CatalogCache.__subtree_keys(path))).rowcount

    @staticmethod
    def __subtree_keys(path: str) -> tuple[str, str, str]:
        """The three parameters :data:`SUBTREE_CLAUSE` takes for ``path``: its own key and the range of the keys
        beneath it."""
        prefix = catalog_path_key(f"{path}/")
        return catalog_path_key(path), prefix, prefix + KEY_RANGE_END

    @staticmethod
    def __rebase(connection: sqlite3.Connection, source: tuple[str, str], destination: tuple[str, str]) -> int:
        """Rewrite every row at or beneath ``source`` to the same offset beneath ``destination``, in its root.

        :param connection: the cache, inside a write transaction.
        :param source: the root's id and the root-relative path, as the rename spelled it.
        :param destination: the same for where it went -- the source's root for a rename or a move in place, another
            for a move across roots (#339).
        :returns: how many rows moved.
        """
        (source_root, source_path), (destination_root, destination_path) = source, destination
        subtree = f"SELECT id, path FROM resources WHERE root_id = ? AND {SUBTREE_CLAUSE}"  # nosec  # B608: fixed
        moving = connection.execute(subtree, (source_root, *CatalogCache.__subtree_keys(source_path))).fetchall()
        if not moving:
            return 0
        moving_ids = {resource_id for resource_id, _ in moving}
        # a case-only rename on a case-insensitive filesystem has the same keys at both ends: those rows are moving
        stale = connection.execute(
            subtree, (destination_root, *CatalogCache.__subtree_keys(destination_path))
        ).fetchall()
        connection.executemany(
            "DELETE FROM resources WHERE id = ?", [(gone,) for gone, _ in stale if gone not in moving_ids]
        )
        depth = len(source_path.split("/"))
        for resource_id, path in moving:
            rebased = "/".join((destination_path, *path.split("/")[depth:]))
            connection.execute(
                "UPDATE resources SET root_id = ?, path = ?, path_key = ?, folded_path = ? WHERE id = ?",
                (destination_root, rebased, catalog_path_key(rebased), fold(rebased), resource_id),
            )
        return len(moving)

    @staticmethod
    def __stored(record: CatalogRecord, column: str) -> object:
        """What one of a record's columns holds: its field as it is, but a :data:`JSON_COLUMNS` field as JSON --
        ``level`` an array, ``compatibility`` an object -- or ``NULL`` when it is empty; the inverse of
        :meth:`__json_read`. An integer beyond :data:`MAX_STORED_INTEGER` is ``NULL``."""
        value = getattr(record, column)
        if column not in JSON_COLUMNS:
            return None if isinstance(value, int) and abs(value) > MAX_STORED_INTEGER else value
        if not value:
            return None
        return json.dumps(dict(value) if column == "compatibility" else list(value), ensure_ascii=False)

    @staticmethod
    def __json_read[T](stored: str | None, shaped: Callable[[Any], tuple[T, ...]]) -> tuple[T, ...]:
        """What a :data:`JSON_COLUMNS` column holds, in the record's shape -- the inverse of :meth:`__stored`.

        :param stored: the column's text, or ``NULL``.
        :param shaped: turns the parsed JSON into the record's tuple.
        :returns: the field; empty for ``NULL``.
        """
        return shaped(json.loads(stored)) if stored else ()

    @staticmethod
    def __write_values(
        connection: sqlite3.Connection, table: str, join: str, resource_id: int, names: tuple[str, ...]
    ) -> None:
        """Replace one resource's names in one value table, adding any name not there yet.

        :param table: the value table.
        :param join: its join table.
        :param resource_id: the resource.
        :param names: its names, in order; an empty one is skipped, a repeat (case-insensitively) kept once. Each is
            stored on the join exactly as spelled, since the value row it shares with other resources keeps only the
            first spelling ever written.
        """
        insert_value = f"INSERT INTO {table} (name, folded) VALUES (?, ?) ON CONFLICT DO NOTHING"  # nosec  # B608
        select_value = f"SELECT id FROM {table} WHERE name = ?"  # nosec  # B608: fixed names
        connection.execute(f"DELETE FROM {join} WHERE resource_id = ?", (resource_id,))  # nosec  # B608: fixed names
        for position, name in enumerate(name for name in names if name):
            connection.execute(insert_value, (name, fold(name)))
            (value_id,) = connection.execute(select_value, (name,)).fetchone()
            connection.execute(
                f"INSERT OR IGNORE INTO {join} (resource_id, value_id, position, name) VALUES (?, ?, ?, ?)",
                (resource_id, value_id, position, name),
            )

    @staticmethod
    def __prune_values(connection: sqlite3.Connection) -> None:
        """Drop every author, tag, publisher, format and license no resource names any more."""
        for table, join in VALUE_JOINS:
            orphans = f"DELETE FROM {table} WHERE id NOT IN (SELECT value_id FROM {join})"  # nosec  # B608: fixed names
            connection.execute(orphans)

    @staticmethod
    def __where(query: CatalogQuery, ids: Collection[int] | None = None) -> tuple[str, tuple[object, ...]]:
        """The ``WHERE`` condition a query reads as, over ``resources r`` joined to ``roots``.

        :param query: what to match.
        :param ids: the only rows to read, when given.
        :returns: the condition and its parameters, one per placeholder.
        """
        clauses = ["1"]
        parameters: list[object] = []
        if ids is not None:
            clauses.append(f"r.id IN ({', '.join('?' * len(ids))})")
            parameters += ids
        places = [TERM_CLAUSES[place] for place in CatalogTextField if place in query.scope]
        for term in query.terms:
            # escaped after folding, since a compatibility form can fold into a wildcard (``％`` to ``%``)
            pattern = f"%{CatalogCache.__escaped(fold(term))}%"
            clauses.append(f"({' OR '.join(places)})" if places else "0")
            parameters += [pattern] * sum(place.count("?") for place in places)
        for field, value in query.tokens:
            if field is CatalogField.FOLDER:
                clause, folder_parameters = CatalogCache.__folder_clause(value)
                clauses.append(clause)
                parameters += folder_parameters
            elif field is CatalogField.KIND:
                clause, kind_parameters = CatalogCache.__kind_clause(value)
                clauses.append(clause)
                parameters += kind_parameters
            else:
                clauses.append(TOKEN_CLAUSES[field])
                parameters.append(value if field in UNFOLDED_FIELDS else fold(value))
        for comparison in query.comparisons:
            # a bound is NULL for text that is no range, and NULL compares to nothing
            clauses.append(f"r.{comparison.column} {comparison.operator.value} ?")  # nosec  # B608: fixed names
            parameters.append(comparison.number)
        for condition in query.uid_conditions:
            clauses.append(UID_CLAUSES[condition.is_member])
            parameters.append(json.dumps(sorted(condition.uids)))
        return " AND ".join(clauses), tuple(parameters)

    @staticmethod
    def __kind_clause(value: str) -> tuple[str, tuple[str, ...]]:
        """The condition a ``kind`` token reads as (#678): an asset of that kind, ASCII case ignored.

        ``unknown`` finds an asset whose block names no kind too, and an empty value finds only that one; both are
        limited to assets, since a record of any other type has no kind to be missing.

        :param value: the token's value.
        :returns: the condition and its parameters.
        """
        lowered = value.translate(ASCII_LOWER)
        asset = "r.type = ? COLLATE NOCASE"
        if lowered == UNKNOWN_KIND:
            return f"({asset} AND (r.asset_kind IS NULL OR r.asset_kind = ? COLLATE NOCASE))", (ASSET_PLUGIN.key, value)
        if not lowered:
            return f"({asset} AND r.asset_kind IS NULL)", (ASSET_PLUGIN.key,)
        return "r.asset_kind = ? COLLATE NOCASE", (value,)

    @staticmethod
    def __folder_clause(value: str) -> tuple[str, tuple[str, ...]]:
        """The condition a ``folder`` token reads as: every row beneath ``<root label>/<relative path>``.

        A label may hold a ``/``, so every split of ``value`` into a label and a path is tried, each an indexed range.
        The label matches as ASCII folds it; the path as the filesystem does, the way Roots navigates by it.

        :param value: the token's value, ``/``-separated.
        :returns: the condition and its parameters.
        """
        parts = value.strip("/").split("/")
        alternatives: list[str] = []
        parameters: list[str] = []
        for split in range(1, len(parts) + 1):
            label, relative = "/".join(parts[:split]), "/".join(parts[split:])
            if not relative:
                alternatives.append(FOLDER_ROOT_CLAUSE)
                parameters.append(label)
                continue
            prefix = catalog_path_key(f"{relative}/")
            alternatives.append(FOLDER_SUBTREE_CLAUSE)
            parameters += [label, prefix, prefix + KEY_RANGE_END]
        return f"({' OR '.join(alternatives)})", tuple(parameters)

    @staticmethod
    def __escaped(text: str) -> str:
        """``text`` with ``LIKE``'s wildcards and its escape character taken literally."""
        return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

    def __values(self, table: str, join: str, where: str, parameters: Sequence[object]) -> dict[int, tuple[str, ...]]:
        """One value table's names for every matching resource, in each resource's own order and spelling -- the
        join's own, falling back to the shared one for a row written before the join kept a spelling.

        :returns: the names, keyed by resource id.
        """
        cursor = self.__connection.execute(
            "SELECT j.resource_id, COALESCE(j.name, v.name) "
            f"FROM {join} j JOIN {table} v ON v.id = j.value_id "  # nosec  # B608: fixed names
            f"WHERE j.resource_id IN (SELECT r.id FROM resources r JOIN roots ON roots.id = r.root_id WHERE {where}) "
            "ORDER BY j.resource_id, j.position",
            parameters,
        )
        names: dict[int, list[str]] = {}
        for resource_id, name in cursor:
            names.setdefault(resource_id, []).append(name)
        return {resource_id: tuple(found) for resource_id, found in names.items()}

    def __site_ids(self, where: str, parameters: Sequence[object]) -> dict[int, tuple[tuple[str, str], ...]]:
        """Every matching resource's ``(site, site_id)`` pairs, in each resource's own order.

        :returns: the pairs, keyed by resource id; a resource with none is absent.
        """
        cursor = self.__connection.execute(
            "SELECT s.resource_id, s.site, s.site_id FROM resource_sources s "
            f"WHERE s.resource_id IN (SELECT r.id FROM resources r JOIN roots ON roots.id = r.root_id WHERE {where}) "
            "ORDER BY s.resource_id, s.position",  # nosec  # B608: fixed fragments, values are parameters
            parameters,
        )
        pairs: dict[int, list[tuple[str, str]]] = {}
        for resource_id, site, site_id in cursor:
            pairs.setdefault(resource_id, []).append((site, site_id))
        return {resource_id: tuple(found) for resource_id, found in pairs.items()}

    def __alternate_titles(self, where: str, parameters: Sequence[object]) -> dict[int, tuple[str, ...]]:
        """Every matching resource's alternate titles, in each resource's own order (#756).

        :returns: the titles, keyed by resource id; a resource with none is absent.
        """
        cursor = self.__connection.execute(
            "SELECT t.resource_id, t.title FROM alternate_titles t "
            f"WHERE t.resource_id IN (SELECT r.id FROM resources r JOIN roots ON roots.id = r.root_id WHERE {where}) "
            "ORDER BY t.resource_id, t.position",  # nosec  # B608: fixed fragments, values are parameters
            parameters,
        )
        titles: dict[int, list[str]] = {}
        for resource_id, title in cursor:
            titles.setdefault(resource_id, []).append(title)
        return {resource_id: tuple(found) for resource_id, found in titles.items()}

    def __license_checks(self, where: str, parameters: Sequence[object]) -> dict[int, tuple[CatalogLicenseCheck, ...]]:
        """Every matching resource's license checks, in each resource's own order (#724).

        :returns: the checks, keyed by resource id; a resource with none is absent.
        """
        cursor = self.__connection.execute(
            "SELECT c.resource_id, c.license, c.url, c.original_hash, c.changed_upstream "
            "FROM resource_license_checks c "
            f"WHERE c.resource_id IN (SELECT r.id FROM resources r JOIN roots ON roots.id = r.root_id WHERE {where}) "
            "ORDER BY c.resource_id, c.rowid",  # nosec  # B608: fixed fragments, values are parameters
            parameters,
        )
        checks: dict[int, list[CatalogLicenseCheck]] = {}
        for resource_id, license_id, url, original_hash, changed in cursor:
            checks.setdefault(resource_id, []).append(
                CatalogLicenseCheck(license_id, url, original_hash, bool(changed))
            )
        return {resource_id: tuple(found) for resource_id, found in checks.items()}

    # endregion
