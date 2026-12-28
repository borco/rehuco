"""``.rehudb`` cache schema migrations ([[data-model#cache-schema]], #372).

The one target whose steps reshape a **database** rather than a parsed payload, so a step takes a
:class:`sqlite3.Connection` instead of a dict and the version lives in ``PRAGMA user_version`` instead of a
key. Otherwise the shape every target has: a ``BASE_VERSION``, a ``CHAIN`` of ``(version, step)`` pairs, a head
derived from it. :class:`~rehuco_core.rehudb.CatalogCache` walks the chain, one transaction per step, stamping
``user_version`` inside the same transaction so a step that fails leaves the version it started from.

Forward only. A cache stamped **newer** than :data:`CURRENT_VERSION` is never written: being derived and
disposable, it is discarded and rebuilt from the records, which is always cheaper than understanding it. A step
is free to be *drop and rebuild* for the same reason.

Like every other step, these inline the literals they operate on: a migration is a frozen historical record,
and a column renamed later must not rewrite what version 1 created.
"""

import sqlite3
from collections.abc import Callable
from typing import Final

from ..runner import chain_head

SchemaStep = Callable[[sqlite3.Connection], None]
"""A cache migration step: reshapes the schema in place, inside the transaction its caller opened."""

SchemaChain = tuple[tuple[int, SchemaStep], ...]
"""An ordered ``(target, step)`` chain of cache steps -- the cache's counterpart of
:data:`~rehuco_core.migrations.runner.Chain`."""

BASE_VERSION: Final = 0
"""What an empty file's ``user_version`` reads -- SQLite's own default, so a fresh cache is simply one every
step is still ahead of."""

V1_STATEMENTS: Final = (
    """
    CREATE TABLE roots (
        id TEXT PRIMARY KEY,
        label TEXT NOT NULL,
        path TEXT NOT NULL,
        position INTEGER NOT NULL,
        removable INTEGER NOT NULL DEFAULT 0,
        reachable INTEGER,
        scanned_at REAL
    )
    """,
    """
    CREATE TABLE resources (
        id INTEGER PRIMARY KEY,
        root_id TEXT NOT NULL REFERENCES roots (id) ON DELETE CASCADE,
        path TEXT NOT NULL,
        path_key TEXT NOT NULL,
        kind TEXT NOT NULL CHECK (kind IN ('rehu', 'tc')),
        uuid TEXT NOT NULL DEFAULT '',
        type TEXT NOT NULL DEFAULT '',
        title TEXT NOT NULL DEFAULT '',
        publisher TEXT NOT NULL DEFAULT '',
        url TEXT NOT NULL DEFAULT '',
        released TEXT,
        current_size INTEGER,
        updated TEXT NOT NULL DEFAULT '',
        mtime_ns INTEGER NOT NULL,
        size INTEGER NOT NULL,
        content_hash TEXT NOT NULL,
        error TEXT,
        scanned_at REAL NOT NULL,
        UNIQUE (root_id, path_key)
    )
    """,
    "CREATE INDEX resources_uuid ON resources (uuid)",
    "CREATE TABLE authors (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE)",
    "CREATE TABLE tags (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE)",
    "CREATE TABLE publishers (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE)",
    """
    CREATE TABLE resource_authors (
        resource_id INTEGER NOT NULL REFERENCES resources (id) ON DELETE CASCADE,
        value_id INTEGER NOT NULL REFERENCES authors (id) ON DELETE CASCADE,
        position INTEGER NOT NULL,
        PRIMARY KEY (resource_id, value_id)
    )
    """,
    """
    CREATE TABLE resource_tags (
        resource_id INTEGER NOT NULL REFERENCES resources (id) ON DELETE CASCADE,
        value_id INTEGER NOT NULL REFERENCES tags (id) ON DELETE CASCADE,
        position INTEGER NOT NULL,
        PRIMARY KEY (resource_id, value_id)
    )
    """,
    """
    CREATE TABLE resource_publishers (
        resource_id INTEGER NOT NULL REFERENCES resources (id) ON DELETE CASCADE,
        value_id INTEGER NOT NULL REFERENCES publishers (id) ON DELETE CASCADE,
        position INTEGER NOT NULL,
        PRIMARY KEY (resource_id, value_id)
    )
    """,
    "CREATE INDEX resource_authors_value ON resource_authors (value_id)",
    "CREATE INDEX resource_tags_value ON resource_tags (value_id)",
    "CREATE INDEX resource_publishers_value ON resource_publishers (value_id)",
)
"""Version 1's schema, statement by statement -- frozen here rather than built from the live column names."""

V2_JOIN_TABLES: Final = ("resource_authors", "resource_tags", "resource_publishers")
"""The join tables version 2 gives a spelling of their own -- frozen, like :data:`V1_STATEMENTS`."""

V3_COLUMNS: Final = (
    ("advertised_duration", "INTEGER"),
    ("original_duration", "INTEGER"),
    ("current_duration", "INTEGER"),
    ("level", "TEXT"),
    ("advertised_count", "TEXT"),
    ("current_count", "INTEGER"),
)
"""The type-specific columns version 3 adds to ``resources``, with their SQL types -- frozen, like
:data:`V1_STATEMENTS`."""

V5_VALUE_TABLES: Final = ("authors", "tags", "publishers")
"""The value tables version 5 gives a folded name -- frozen, like :data:`V1_STATEMENTS`."""

FOLD_STAMP_VERSION: Final = 6
"""The first version whose file has the ``cache_meta`` table, and so a fingerprint of the ``fold`` that wrote its folded
columns (:meth:`~rehuco_core.rehudb.CatalogCache.open` compares it)."""

FORMATS_VERSION: Final = 10
"""The first version whose file has the ``formats`` value table (#676), so the first whose folded names include
formats."""

LICENSES_VERSION: Final = 12
"""The first version whose file has the ``licenses`` value table (#705), so the first whose folded names include
licenses."""

ALTERNATE_TITLES_VERSION: Final = 16
"""The first version whose file has the ``alternate_titles`` table (#756), so the first whose folded columns include
them."""


def create_schema_v1(connection: sqlite3.Connection) -> None:
    """0 -> 1: the first schema -- roots, the resources under them, and the three value tables with their joins.

    :param connection: the cache, inside the transaction the caller opened.
    """
    for statement in V1_STATEMENTS:
        connection.execute(statement)


def add_join_spellings_v2(connection: sqlite3.Connection) -> None:
    """1 -> 2: each join row keeps the name **as its resource spells it** (#377).

    The value tables hold one row per name, unique case-insensitively, so they can only ever keep one spelling: the
    first one stored. A resource whose file changed ``foo bar`` to ``Foo Bar`` matched the old row and went on
    showing the old case. The value tables stay what matching and filtering go through; the spelling shown moves to
    the join, per resource. A row written before this step has no spelling of its own (``NULL``) and reads as the
    shared one until its resource is scanned again.

    :param connection: the cache, inside the transaction the caller opened.
    """
    for table in V2_JOIN_TABLES:
        connection.execute(f"ALTER TABLE {table} ADD COLUMN name TEXT")


def add_type_fields_v3(connection: sqlite3.Connection) -> None:
    """2 -> 3: the type-specific fields a browser shows as columns -- a tutorial's durations and level, a reference
    pack's image counts (#399).

    Typed columns rather than one generic value column, so a duration or a count sorts and compares as a number;
    ``advertised_count`` is text because the claim it holds may be open-ended (``500+``), and ``level`` a JSON
    array because the field is multi-choice.

    A row written before this step keeps its place but has no values for them, and nothing on disk says it is
    stale: so its stat signature is cleared too, which no real file matches, and the next scan of any kind reads
    the record again rather than trusting the row as current.

    :param connection: the cache, inside the transaction the caller opened.
    """
    for column, sql_type in V3_COLUMNS:
        connection.execute(f"ALTER TABLE resources ADD COLUMN {column} {sql_type}")
    connection.execute("UPDATE resources SET mtime_ns = 0, content_hash = ''")


def add_format_version_v4(connection: sqlite3.Connection) -> None:
    """3 -> 4: which file format each record is in -- a ``.rehu``'s own ``format_version``, ``NULL`` for a legacy
    ``.tc``, which has none of its own (#379).

    ``NULL`` is also what a ``.rehu`` row reads until its record is read again, and what an unreadable one keeps: a
    browser tells the three apart by ``kind`` and ``error``, never by ``NULL`` alone. As in version 3, nothing on disk
    says a row written before this step is stale, so its stat signature is cleared and the next scan reads it again.

    :param connection: the cache, inside the transaction the caller opened.
    """
    connection.execute("ALTER TABLE resources ADD COLUMN format_version INTEGER")
    connection.execute("UPDATE resources SET mtime_ns = 0, content_hash = ''")


def add_folded_search_columns_v5(connection: sqlite3.Connection) -> None:
    """4 -> 5: the columns a search compares folded spellings in (#475) -- a resource's title and path, and each
    author's, tag's and publisher's name, the names indexed -- so "jose" finds "José" at the speed of a plain ``LIKE``
    and an indexed lookup.

    The columns start empty. Filling them is not this step's business: it would need :func:`borco_core.fold` as it is
    today, and a step is a frozen record. :meth:`~rehuco_core.rehudb.CatalogCache.open` fills them -- from the rows
    already stored, with no rescan -- because the file carries no fingerprint of a ``fold`` yet (version 6).

    :param connection: the cache, inside the transaction the caller opened.
    """
    connection.execute("ALTER TABLE resources ADD COLUMN folded_title TEXT NOT NULL DEFAULT ''")
    connection.execute("ALTER TABLE resources ADD COLUMN folded_path TEXT NOT NULL DEFAULT ''")
    for table in V5_VALUE_TABLES:
        connection.execute(f"ALTER TABLE {table} ADD COLUMN folded TEXT NOT NULL DEFAULT ''")
        connection.execute(f"CREATE INDEX {table}_folded ON {table} (folded)")


def add_cache_meta_v6(connection: sqlite3.Connection) -> None:
    """5 -> 6: a place for facts about the cache itself (#475) -- today one, a fingerprint of the ``fold`` that wrote
    the folded columns, so a change to ``fold`` is noticed and the columns written again.

    The table starts empty, which reads as "no fingerprint": the next open fills the folded columns and writes it.

    :param connection: the cache, inside the transaction the caller opened.
    """
    connection.execute("CREATE TABLE cache_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")


def add_file_identity_v7(connection: sqlite3.Connection) -> None:
    """6 -> 7: the identity of a record that has more than one name -- a hardlink (#498).

    ``file_id`` is ``"<st_dev>:<st_ino>"`` for a record whose file has more than one link, ``NULL`` otherwise, so two
    names of one file -- under one root or under two -- can be told to be one record and given one row. A row written
    before this step reads ``NULL`` until the next scan sets it, which needs no reread: the scan stats an unchanged
    record anyway.

    :param connection: the cache, inside the transaction the caller opened.
    """
    connection.execute("ALTER TABLE resources ADD COLUMN file_id TEXT")
    connection.execute("CREATE INDEX resources_file_id ON resources (file_id)")


def add_root_file_v8(connection: sqlite3.Connection) -> None:
    """7 -> 8: the ``.rehuroot`` file a root was read from (#577), so a root whose file can no longer be read is still
    matched to its rows and keeps them, as an offline root does, until it is removed from the ``.rehuco``.

    A row written before this step reads ``NULL`` until the next open of its catalog writes it.

    :param connection: the cache, inside the transaction the caller opened.
    """
    connection.execute("ALTER TABLE roots ADD COLUMN root_file TEXT")


V9_STATEMENTS: Final = (
    """
    CREATE TABLE resource_sources (
        resource_id INTEGER NOT NULL REFERENCES resources (id) ON DELETE CASCADE,
        position INTEGER NOT NULL,
        site TEXT NOT NULL COLLATE NOCASE,
        site_id TEXT NOT NULL,
        PRIMARY KEY (resource_id, position)
    )
    """,
    "CREATE INDEX resource_sources_site ON resource_sources (site, site_id)",
    "UPDATE resources SET mtime_ns = 0, content_hash = ''",
)
"""Version 9's statements -- frozen, like :data:`V1_STATEMENTS`."""


def add_source_ids_v9(connection: sqlite3.Connection) -> None:
    """8 -> 9: each source's store id, with the source's site, so the record for a store listing is found by one
    indexed lookup (#675, [[assets#site-id]]).

    A row per source that has a ``site_id``, its site being the source's ``publisher``, compared ignoring ASCII case
    as the publishers table is. As in version 3, nothing on disk says a row written before this step lacks them, so
    its stat signature is cleared and the next scan reads it again.

    :param connection: the cache, inside the transaction the caller opened.
    """
    for statement in V9_STATEMENTS:
        connection.execute(statement)


V10_COLUMNS: Final = (
    ("asset_kind", "TEXT"),
    ("license", "TEXT"),
    ("compatibility", "TEXT"),
    ("source_updated", "TEXT"),
    ("advertised_version", "TEXT"),
    ("current_version", "TEXT"),
    ("advertised_size", "INTEGER"),
    ("triangles", "INTEGER"),
    ("texture_size", "INTEGER"),
    ("acquired", "TEXT"),
)
"""The asset columns version 10 adds to ``resources``, with their SQL types -- frozen, like :data:`V1_STATEMENTS`."""

V10_STATEMENTS: Final = (
    "CREATE TABLE formats (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, "
    "folded TEXT NOT NULL DEFAULT '')",
    "CREATE INDEX formats_folded ON formats (folded)",
    """
    CREATE TABLE resource_formats (
        resource_id INTEGER NOT NULL REFERENCES resources (id) ON DELETE CASCADE,
        value_id INTEGER NOT NULL REFERENCES formats (id) ON DELETE CASCADE,
        position INTEGER NOT NULL,
        name TEXT,
        PRIMARY KEY (resource_id, value_id)
    )
    """,
    "CREATE INDEX resource_formats_value ON resource_formats (value_id)",
    "UPDATE resources SET mtime_ns = 0, content_hash = ''",
)
"""Version 10's statements after its columns -- frozen, like :data:`V1_STATEMENTS`."""


def add_asset_fields_v10(connection: sqlite3.Connection) -> None:
    """9 -> 10: an asset's own fields (#676, [[assets#block]]) -- a column per scalar, ``compatibility`` as its JSON
    object, and ``formats`` as a value table with its join, as tags are, its names folded and indexed.

    The block's ``kind`` is ``asset_kind`` here, since ``kind`` is already the record's format. As in version 3, nothing
    on disk says a row written before this step lacks them, so its stat signature is cleared and the next scan reads it
    again.

    :param connection: the cache, inside the transaction the caller opened.
    """
    for column, sql_type in V10_COLUMNS:
        connection.execute(f"ALTER TABLE resources ADD COLUMN {column} {sql_type}")
    for statement in V10_STATEMENTS:
        connection.execute(statement)


V11_COLUMNS: Final = (
    ("advertised_triangles", "TEXT"),
    ("advertised_triangles_lower", "INTEGER"),
    ("advertised_triangles_upper", "INTEGER"),
    ("advertised_texture_size", "TEXT"),
    ("advertised_texture_size_lower", "INTEGER"),
    ("advertised_texture_size_upper", "INTEGER"),
)
"""The columns version 11 adds to ``resources``: an asset's two advertised ranges as the text a record holds, and the
two bounds of each that a search compares -- frozen, like :data:`V1_STATEMENTS`."""

V11_STATEMENTS: Final = ("UPDATE resources SET mtime_ns = 0, content_hash = ''",)
"""Version 11's statements after its columns -- frozen, like :data:`V1_STATEMENTS`."""


def add_advertised_ranges_v11(connection: sqlite3.Connection) -> None:
    """10 -> 11: an asset's advertised triangle count and texture size as range text, with a lower and an upper bound
    column of each, so a comparison on them is an integer one (#678, [[assets#ranges]]).

    As in version 3, nothing on disk says a row written before this step lacks them, so its stat signature is cleared
    and the next scan reads it again; the bounds are filled by that scan, never derived here.

    :param connection: the cache, inside the transaction the caller opened.
    """
    for column, sql_type in V11_COLUMNS:
        connection.execute(f"ALTER TABLE resources ADD COLUMN {column} {sql_type}")
    for statement in V11_STATEMENTS:
        connection.execute(statement)


V12_STATEMENTS: Final = (
    "CREATE TABLE licenses (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, "
    "folded TEXT NOT NULL DEFAULT '')",
    "CREATE INDEX licenses_folded ON licenses (folded)",
    """
    CREATE TABLE resource_licenses (
        resource_id INTEGER NOT NULL REFERENCES resources (id) ON DELETE CASCADE,
        value_id INTEGER NOT NULL REFERENCES licenses (id) ON DELETE CASCADE,
        position INTEGER NOT NULL,
        name TEXT,
        PRIMARY KEY (resource_id, value_id)
    )
    """,
    "CREATE INDEX resource_licenses_value ON resource_licenses (value_id)",
    "ALTER TABLE resources DROP COLUMN license",
    "UPDATE resources SET mtime_ns = 0, content_hash = ''",
)
"""Version 12's statements -- frozen, like :data:`V1_STATEMENTS`."""


def add_licenses_v12(connection: sqlite3.Connection) -> None:
    """11 -> 12: an asset's licenses as a value table with its join, as its formats are (#705, [[assets#licenses]]),
    in place of the one ``license`` column, which goes.

    As in version 3, nothing on disk says a row written before this step lacks them, so its stat signature is cleared
    and the next scan reads it again.

    :param connection: the cache, inside the transaction the caller opened.
    """
    for statement in V12_STATEMENTS:
        connection.execute(statement)


V13_STATEMENTS: Final = (
    """
    CREATE TABLE resource_license_checks (
        resource_id INTEGER NOT NULL REFERENCES resources (id) ON DELETE CASCADE,
        license TEXT NOT NULL,
        url TEXT,
        original_hash TEXT,
        changed_upstream INTEGER NOT NULL,
        PRIMARY KEY (resource_id, license)
    )
    """,
    "CREATE INDEX resource_license_checks_changed ON resource_license_checks (changed_upstream, license)",
    "UPDATE resources SET mtime_ns = 0, content_hash = ''",
)
"""Version 13's statements -- frozen, like :data:`V1_STATEMENTS`."""


def add_license_checks_v13(connection: sqlite3.Connection) -> None:
    """12 -> 13: each license an asset holds with its original text's hash, its ``url`` and whether the store's text
    changed since (#724, [[assets#licenses]]), mirrored from its ``licenses`` entries as the rest of a record is.

    As in version 3, nothing on disk says a row written before this step lacks them, so its stat signature is cleared
    and the next scan reads it again.

    :param connection: the cache, inside the transaction the caller opened.
    """
    for statement in V13_STATEMENTS:
        connection.execute(statement)


V14_STATEMENTS: Final = ("UPDATE resources SET mtime_ns = 0, content_hash = ''",)
"""Version 14's statements -- frozen, like :data:`V1_STATEMENTS`."""


def mirror_every_license_v14(connection: sqlite3.Connection) -> None:
    """13 -> 14: every license an asset holds is mirrored in ``resource_license_checks``, not only those with a hash or
    a flag (#725, [[assets#licenses]]), so a library scan finds the records it has never checked.

    As in version 3, nothing on disk says a row written before this step lacks them, so its stat signature is cleared
    and the next scan reads it again.

    :param connection: the cache, inside the transaction the caller opened.
    """
    for statement in V14_STATEMENTS:
        connection.execute(statement)


def add_root_temporary_folder_v15(connection: sqlite3.Connection) -> None:
    """14 -> 15: the name of each root's temporary folder (#735, [[mounts-and-storage#rehuroot]]), which the cache's
    lookups pass over: a staged copy in it is never a record.

    A row written before this step reads ``NULL`` until the next open of its catalog writes it, and passes the default
    name over meanwhile (:attr:`~rehuco_core.rehudb.CatalogRoot.temporary_name`): a scan or an update restored from the
    queue before that open skips the folder too.

    :param connection: the cache, inside the transaction the caller opened.
    """
    connection.execute("ALTER TABLE roots ADD COLUMN temporary_folder TEXT")


V16_STATEMENTS: Final = (
    """
    CREATE TABLE alternate_titles (
        resource_id INTEGER NOT NULL REFERENCES resources (id) ON DELETE CASCADE,
        position INTEGER NOT NULL,
        title TEXT NOT NULL,
        folded TEXT NOT NULL DEFAULT '',
        PRIMARY KEY (resource_id, position)
    )
    """,
    "UPDATE resources SET mtime_ns = 0, content_hash = ''",
)
"""Version 16's statements -- frozen, like :data:`V1_STATEMENTS`."""


def add_alternate_titles_v16(connection: sqlite3.Connection) -> None:
    """15 -> 16: every source's title but the primary's (#756, [[field-schema#sources]]), folded, so a search finds a
    record by any of them.

    A table owned by its resource, as ``resource_sources`` is, rather than a value table with a join: a value table
    keeps a name many records repeat once, and a title is seldom repeated. Its ``folded`` is not indexed, since a
    ``LIKE`` looking for a term anywhere in it cannot use one. As in version 3, nothing on disk says a row written
    before this step lacks them, so its stat signature is cleared and the next scan reads it again.

    :param connection: the cache, inside the transaction the caller opened.
    """
    for statement in V16_STATEMENTS:
        connection.execute(statement)


V17_STATEMENTS: Final = (
    """
    CREATE TABLE resource_last_watched (
        resource_id INTEGER NOT NULL REFERENCES resources (id) ON DELETE CASCADE,
        user TEXT NOT NULL,
        last_watched TEXT NOT NULL,
        PRIMARY KEY (resource_id, user)
    )
    """,
    "CREATE INDEX resource_last_watched_user ON resource_last_watched (user, last_watched)",
    "ALTER TABLE resources ADD COLUMN sidecars TEXT NOT NULL DEFAULT ''",
)
"""Version 17's statements -- frozen, like :data:`V1_STATEMENTS`."""


def add_last_watched_v17(connection: sqlite3.Connection) -> None:
    """16 -> 17: when each user last watched each tutorial (#794, [[field-schema#watch-progress]]), so the ones a user
    watched last are one indexed query; and ``sidecars``, the signature of the per-user sidecars that was read from,
    since a player's write changes a sidecar and never the record.

    No stat signature is cleared: a row written before this step has an empty ``sidecars``, which already differs from
    that of any record with a sidecar, so the next scan reads those sidecars and no record.

    :param connection: the cache, inside the transaction the caller opened.
    """
    for statement in V17_STATEMENTS:
        connection.execute(statement)


CHAIN: Final[SchemaChain] = (
    (1, create_schema_v1),
    (2, add_join_spellings_v2),
    (3, add_type_fields_v3),
    (4, add_format_version_v4),
    (5, add_folded_search_columns_v5),
    (6, add_cache_meta_v6),
    (7, add_file_identity_v7),
    (8, add_root_file_v8),
    (9, add_source_ids_v9),
    (10, add_asset_fields_v10),
    (11, add_advertised_ranges_v11),
    (12, add_licenses_v12),
    (13, add_license_checks_v13),
    (14, mirror_every_license_v14),
    (15, add_root_temporary_folder_v15),
    (16, add_alternate_titles_v16),
    (17, add_last_watched_v17),
)
"""This target's ordered ``(target, step)`` chain."""

CURRENT_VERSION: Final = chain_head(CHAIN, BASE_VERSION)
"""The newest cache schema this build understands -- the chain's head, derived so it cannot drift."""
