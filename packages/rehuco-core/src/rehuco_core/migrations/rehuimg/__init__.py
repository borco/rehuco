"""``.rehuimg`` scan sidecar schema migrations ([[reference-images#scan-sidecar]], #323).

Steps reshape a **database**, as the ``.rehudb`` chain's do (:mod:`rehuco_core.migrations.rehudb`), and share its step
type: each takes a connection, inside the transaction its caller opened, and the version lives in
``PRAGMA user_version``. :class:`~rehuco_core.scan_sidecar.ScanSidecar` walks the chain.

Forward only, and **never drop and rebuild**: what a scan holds costs hours to make again, so a step carries every row
over, and a file stamped newer than :data:`CURRENT_VERSION` is refused rather than discarded. **The one exception is
1 -> 2** (#801), which drops version 1's tables and creates its own empty: no release wrote a version 1 file.

These inline the literals they operate on: a migration is a frozen historical record.
"""

import sqlite3
from typing import Final

from ..rehudb import SchemaChain
from ..runner import chain_head

BASE_VERSION: Final = 0
"""What an empty file's ``user_version`` reads -- SQLite's own default."""

V1_STATEMENTS: Final = (
    """
    CREATE TABLE images (
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL,
        name TEXT NOT NULL,
        size INTEGER NOT NULL,
        fingerprint INTEGER NOT NULL,
        width INTEGER,
        height INTEGER,
        xxh3 TEXT,
        error TEXT,
        UNIQUE (kind, name, size, fingerprint)
    )
    """,
    """
    CREATE TABLE working_images (
        image_id INTEGER PRIMARY KEY REFERENCES images (id) ON DELETE CASCADE,
        made_for INTEGER NOT NULL,
        width INTEGER NOT NULL,
        height INTEGER NOT NULL,
        webp BLOB NOT NULL
    )
    """,
)
"""Version 1's schema, statement by statement."""

V2_STATEMENTS: Final = (
    # the working images first: they refer to the images
    "DROP TABLE working_images",
    "DROP TABLE images",
    """
    CREATE TABLE images (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        size INTEGER NOT NULL,
        hash_value TEXT NOT NULL,
        modified INTEGER NOT NULL,
        width INTEGER,
        height INTEGER,
        xxh3 TEXT,
        error TEXT,
        UNIQUE (name, size, hash_value, modified)
    )
    """,
    """
    CREATE TABLE working_images (
        image_id INTEGER PRIMARY KEY REFERENCES images (id) ON DELETE CASCADE,
        made_for INTEGER NOT NULL,
        width INTEGER NOT NULL,
        height INTEGER NOT NULL,
        webp BLOB NOT NULL
    )
    """,
    """
    CREATE TABLE members (
        position INTEGER PRIMARY KEY,
        archive TEXT NOT NULL,
        image_id INTEGER NOT NULL REFERENCES images (id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX members_image_id ON members (image_id)",
    """
    CREATE TABLE image_stages (
        image_id INTEGER NOT NULL REFERENCES images (id) ON DELETE CASCADE,
        stage TEXT NOT NULL,
        version INTEGER NOT NULL,
        PRIMARY KEY (image_id, stage)
    ) WITHOUT ROWID
    """,
)
"""Version 2's schema, statement by statement, version 1's dropped first.

``hash_value`` is empty for a loose image and ``modified`` zero for an archive's member, never null: SQLite takes two
nulls for different values, and the row would not be found again."""


V3_STATEMENTS: Final = (
    "ALTER TABLE image_stages ADD COLUMN model TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE image_stages ADD COLUMN model_sha256 TEXT NOT NULL DEFAULT ''",
    """
    CREATE TABLE blur_boxes (
        image_id INTEGER NOT NULL,
        stage TEXT NOT NULL,
        position INTEGER NOT NULL,
        class TEXT NOT NULL,
        exposed INTEGER NOT NULL,
        probability REAL NOT NULL,
        left_edge REAL NOT NULL,
        top_edge REAL NOT NULL,
        right_edge REAL NOT NULL,
        bottom_edge REAL NOT NULL,
        PRIMARY KEY (image_id, stage, position),
        FOREIGN KEY (image_id, stage) REFERENCES image_stages (image_id, stage) ON DELETE CASCADE
    ) WITHOUT ROWID
    """,
)
"""What version 3 adds, statement by statement.

A stamp names its model, both columns empty for a step that ran none. A box belongs to the stamp of the step that found
it, so an image's stamp with no box says it was looked at and nothing was found."""


def create_schema_v1(connection: sqlite3.Connection) -> None:
    """0 -> 1: the images, keyed by their tier-0 identity, and their working images in a table of their own.

    :param connection: the sidecar, inside the transaction the caller opened.
    """
    for statement in V1_STATEMENTS:
        connection.execute(statement)


def rewrite_schema_v2(connection: sqlite3.Connection) -> None:
    """1 -> 2: the source's own hash as a plain value, the pack's listing and the steps' stamps (#801); every row of
    version 1 is let go.

    :param connection: the sidecar, inside the transaction the caller opened.
    """
    for statement in V2_STATEMENTS:
        connection.execute(statement)


def add_blur_boxes_v3(connection: sqlite3.Connection) -> None:
    """2 -> 3: the model in each stamp, and the regions that can be blurred (#324); every row is kept.

    :param connection: the sidecar, inside the transaction the caller opened.
    """
    for statement in V3_STATEMENTS:
        connection.execute(statement)


CHAIN: Final[SchemaChain] = ((1, create_schema_v1), (2, rewrite_schema_v2), (3, add_blur_boxes_v3))
"""Every step, in order."""

CURRENT_VERSION: Final = chain_head(CHAIN, BASE_VERSION)
"""The newest schema this build understands -- the chain's head, derived not declared."""
