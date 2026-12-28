"""``.rehuimg`` scan sidecar schema migrations ([[reference-images#scan-sidecar]], #323).

Steps reshape a **database**, as the ``.rehudb`` chain's do (:mod:`rehuco_core.migrations.rehudb`), and share its step
type: each takes a connection, inside the transaction its caller opened, and the version lives in
``PRAGMA user_version``. :class:`~rehuco_core.scan_sidecar.ScanSidecar` walks the chain.

Forward only, and **never drop and rebuild**: what a scan holds costs hours to make again, so a step carries every row
over, and a file stamped newer than :data:`CURRENT_VERSION` is refused rather than discarded.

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


def create_schema_v1(connection: sqlite3.Connection) -> None:
    """0 -> 1: the images, keyed by their tier-0 identity, and their working images in a table of their own.

    :param connection: the sidecar, inside the transaction the caller opened.
    """
    for statement in V1_STATEMENTS:
        connection.execute(statement)


CHAIN: Final[SchemaChain] = ((1, create_schema_v1),)
"""Every step, in order."""

CURRENT_VERSION: Final = chain_head(CHAIN, BASE_VERSION)
"""The newest schema this build understands -- the chain's head, derived not declared."""
