"""The scan sidecar: what a scan found in a record's content images, in one SQLite file beside the record
([[reference-images#scan-sidecar]], #323, #801).

``info.rehu`` has ``info.rehuimg``: a row per image, keyed by its tier-0 identity
([[reference-images#image-identity]]), with its size, its XXH3 or why it could not be read, and a small **working
image** in a table of its own, so reading the rows never drags image pages along. Sizes and working images are
**upright**, as the app shows the image (:mod:`rehuco_core.image_scanning`). Beside the rows, the **listing**: the
record's images in browse order, each with the archive that holds it, so the pack can be listed from this file alone;
and the **stamps** of the steps that ran on an image, each with what the step found.

**A file that is not a scan of ours is never written and never deleted**: one with another ``application_id``, one that
is no database, one a newer version wrote. Opening it raises :class:`ScanSidecarError`. An empty file is ours: it is
what a crash while creating one leaves.

**Rollback journal, never WAL**, which does not work over a network share. The journal beside the file
(``info.rehuimg-journal``) is there only during a write or after a crash in one; the next *write* rolls it back, and
until then a read is refused, since rolling back is itself a write.

Every open here is meant to be short -- one batch, one read -- and made inside
:meth:`~rehuco_core.RenameCoordinator.holding`, since an open file keeps its folder from being renamed.
"""

import sqlite3
from collections.abc import Callable, Collection, Generator, Iterable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import Any, Final, Self
from urllib.parse import quote

from .analysis_steps import ModelIdentity, StepFindings, StepRecord
from .blur_regions import BlurBox, BlurClass
from .migrations import rehuimg
from .rehu_content_images import ContentImageEntry
from .scan_sidecar_names import scan_sidecar_path

SCAN_APPLICATION_ID: Final = int.from_bytes(b"RHIM")
"""What marks a SQLite file as a scan sidecar, in its header's ``application_id``."""

BUSY_TIMEOUT_SECONDS: Final = 5.0
"""How long an open waits for another connection's lock on the file: a batch's commit, or a read."""

type ScanKey = tuple[str, int, str, int]
"""An image's identity as the sidecar stores it: ``(name, size, hash_value, modified)``.

The hash value is what the image's container records for it, as text, and is only ever compared with what the container
says now; a loose image has none, and has its modification time in nanoseconds instead, which a member has as zero."""


class ScanSidecarError(Exception):
    """A file at a sidecar's name that this build may not touch: another program's, damaged, or a newer version's."""


@dataclass(frozen=True, slots=True)
class WorkingImage:
    """A small copy of an image, as WebP.

    :param made_for: the working image size it was made at, the longest its long edge may be.
    :param width: its own width in pixels.
    :param height: its own height in pixels.
    :param webp: the encoded image.
    """

    made_for: int
    width: int
    height: int
    webp: bytes


@dataclass(frozen=True, slots=True)
class ImageScan:  # pylint: disable=too-many-instance-attributes
    """What the sidecar says of one image, its working image's bytes aside.

    :param width: the image's width, upright; ``None`` when it could not be read.
    :param height: its height, upright; ``None`` likewise.
    :param xxh3: the XXH3 of its bytes; ``None`` when only its header was read, or its bytes could not be.
    :param error: why it could not be scanned, or ``None``.
    :param made_for: the size its working image was made at; ``None`` when it has none.
    :param working_width: its working image's width; ``None`` when it has none.
    :param working_height: its working image's height; ``None`` when it has none.
    :param working_bytes: how many bytes its working image takes; ``None`` when it has none.
    """

    width: int | None = None
    height: int | None = None
    xxh3: str | None = None
    error: str | None = None
    made_for: int | None = None
    working_width: int | None = None
    working_height: int | None = None
    working_bytes: int | None = None

    def is_finished(self, working_size: int) -> bool:
        """Whether a scan at ``working_size`` has nothing left to do for this image.

        :param working_size: the working image size wanted.
        :returns: whether its working image was made at that size, or it could not be scanned at all.
        """
        return self.error is not None or self.made_for == working_size

    @property
    def is_extracted(self) -> bool:
        """Whether the image was extracted, whatever size its working image was made at (#804): it has one, or could not
        be scanned at all."""
        return self.error is not None or self.made_for is not None


@dataclass(frozen=True, slots=True)
class ScannedImage:
    """One image's result, to be written.

    :param key: the image (:func:`scan_key`).
    :param width: its width, upright; ``None`` when it could not be read.
    :param height: its height, upright; ``None`` likewise.
    :param xxh3: the XXH3 of its bytes, or ``None`` when they were not all read.
    :param error: why it could not be scanned, or ``None``.
    :param working: its working image, or ``None``.
    """

    key: ScanKey
    width: int | None = None
    height: int | None = None
    xxh3: str | None = None
    error: str | None = None
    working: WorkingImage | None = None

    @property
    def is_size_only(self) -> bool:
        """Whether this says an image's size and nothing else, as a header read does: such a result takes nothing away
        that a scan of the image found."""
        return self.xxh3 is None and self.error is None and self.working is None

    @property
    def scan(self) -> ImageScan:
        """This result as :meth:`ScanSidecar.scans` answers it once written."""
        working = self.working
        if working is None:
            return ImageScan(self.width, self.height, self.xxh3, self.error)
        return ImageScan(
            self.width,
            self.height,
            self.xxh3,
            self.error,
            working.made_for,
            working.width,
            working.height,
            len(working.webp),
        )


@dataclass(frozen=True, slots=True)
class ListedImage:
    """One place in a record's listing (#801).

    :param archive: the archive holding the image, relative to the record's folder and ``/``-separated; empty for a
        loose image.
    :param key: the image (:func:`scan_key`). Two places may share one: a pack may hold an image twice.
    """

    archive: str
    key: ScanKey


def storable_text(text: str) -> str:
    """A file name as SQLite takes it.

    A POSIX file name that is no valid UTF-8 reaches Python with surrogates in it, which SQLite does not take as text;
    they are written escaped.

    :param text: the name.
    :returns: the name, unchanged when it is ordinary text.
    """
    return text.encode("utf-8", "backslashreplace").decode("utf-8")


def scan_key(entry: ContentImageEntry) -> ScanKey:
    """An image's key as the sidecar stores it.

    :param entry: the image.
    :returns: the key.
    """
    if entry.archive is None:
        return storable_text(entry.name), entry.size, "", entry.mtime
    return storable_text(entry.name), entry.size, f"{entry.crc:08x}", 0


def listed_images(entries: Iterable[ContentImageEntry], record: Path) -> tuple[ListedImage, ...]:
    """A record's images as the sidecar lists them.

    :param entries: the images, in browse order.
    :param record: the ``.rehu`` they were listed for, where it was then.
    :returns: the listing.
    """
    folder = record.parent
    return tuple(
        ListedImage(
            "" if entry.archive is None else storable_text(entry.archive.relative_to(folder).as_posix()),
            scan_key(entry),
        )
        for entry in entries
    )


class ScanSidecar:
    """One open scan sidecar; a context manager, closed on the way out.

    Built by :meth:`open_to_read` or :meth:`open_to_write`.

    :param connection: the open connection, the file already known to be ours.
    """

    def __init__(self, connection: sqlite3.Connection) -> None:
        self.__connection: Final = connection

    # region Opening

    @classmethod
    def open_to_read(cls, path: Path) -> Self | None:
        """Open a sidecar for reading; nothing is written, not even a crashed write's rollback.

        :param path: the sidecar.
        :returns: the sidecar, or ``None`` when there is none, or only an empty one.
        :raises ScanSidecarError: the file is not a scan this build can read.
        :raises sqlite3.OperationalError: it could not be opened or read now, a crashed write's journal beside it
            included.
        :raises OSError: it could not be reached.
        """
        if not cls.__holds_anything(path):
            return None
        connection = cls.__connect(path, "ro")
        try:
            version = cls.__checked_version(connection, path)
        except BaseException:
            connection.close()
            raise
        if version != rehuimg.CURRENT_VERSION:
            # an older one is brought up by the next scan; until then there is nothing this build can read
            connection.close()
            return None
        return cls(connection)

    @classmethod
    def open_to_write(cls, path: Path) -> Self:
        """Open a sidecar for writing, created when there is none and brought up to the current schema.

        Called under the record's lock ([[sync#lock-file]]).

        :param path: the sidecar.
        :returns: the sidecar.
        :raises ScanSidecarError: the file is not a scan this build can write; it is left as it was.
        :raises sqlite3.OperationalError: it could not be opened or written now.
        :raises OSError: it could not be reached.
        """
        connection = cls.__connect(path, "rwc")
        try:
            version = cls.__checked_version(connection, path)
            connection.execute("PRAGMA journal_mode = DELETE")
            connection.execute("PRAGMA foreign_keys = ON")
            for target, step in rehuimg.CHAIN:
                if target > version:
                    with cls.__transaction(connection):
                        step(connection)
                        connection.execute(f"PRAGMA application_id = {SCAN_APPLICATION_ID}")
                        connection.execute(f"PRAGMA user_version = {target}")
        except BaseException:
            connection.close()
            raise
        return cls(connection)

    @staticmethod
    def __holds_anything(path: Path) -> bool:
        """Whether there is a file with anything in it.

        :param path: the sidecar.
        :returns: whether there is.
        :raises OSError: it could not be asked.
        """
        try:
            return path.stat().st_size > 0
        except FileNotFoundError:
            return False

    @staticmethod
    def __connect(path: Path, mode: str) -> sqlite3.Connection:
        """Connect to a file.

        :param path: the file.
        :param mode: SQLite's own word: ``ro``, or ``rwc`` to write and create.
        :returns: the connection, committing on its own outside a transaction.
        """
        posix = path.absolute().as_posix()
        # a share's server goes in the path: SQLite refuses one as the address's host
        address = f"file://{'' if posix.startswith('/') else '/'}{quote(posix, safe='/:')}?mode={mode}"
        return sqlite3.connect(address, uri=True, autocommit=True, timeout=BUSY_TIMEOUT_SECONDS)

    @staticmethod
    def __checked_version(connection: sqlite3.Connection, path: Path) -> int:
        """The schema version of a file that is ours to use.

        :param connection: the open file.
        :param path: its path, for the refusal.
        :returns: its version; the base one for an empty file.
        :raises ScanSidecarError: it is another program's, no database at all, or a newer version's.
        :raises sqlite3.OperationalError: it could not be read now.
        """
        try:
            application = connection.execute("PRAGMA application_id").fetchone()[0]
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            pages = connection.execute("PRAGMA page_count").fetchone()[0]
        except sqlite3.OperationalError:
            raise
        except sqlite3.DatabaseError as error:
            raise ScanSidecarError(f"{path} is not a scan file, so it was left as it is.") from error
        if pages == 0:
            return rehuimg.BASE_VERSION
        if application != SCAN_APPLICATION_ID:
            raise ScanSidecarError(f"{path} is another program's file, so it was left as it is.")
        if version > rehuimg.CURRENT_VERSION:
            raise ScanSidecarError(f"{path} was written by a newer version of the app, so it was left as it is.")
        return version

    def __enter__(self) -> Self:
        """See :meth:`close`.

        :returns: this sidecar.
        """
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, traceback: TracebackType | None
    ) -> None:
        """Close the file, whatever the block did.

        :param kind: the exception's type, if the block raised.
        :param error: the exception.
        :param traceback: its traceback.
        """
        self.close()

    def close(self) -> None:
        """Close the file; the sidecar is unusable afterward."""
        self.__connection.close()

    # endregion

    # region Reading

    @property
    def version(self) -> int:
        """The schema version the file is stamped with."""
        return self.__connection.execute("PRAGMA user_version").fetchone()[0]

    def scans(self) -> dict[ScanKey, ImageScan]:
        """Every row, in one read, no working image's bytes among them.

        :returns: what is known of each image, by its key, in the order they were first written.
        """
        rows = self.__connection.execute(
            """
            SELECT name, size, hash_value, modified, images.width, images.height, xxh3, error,
                   made_for, working_images.width, working_images.height, length(webp)
            FROM images LEFT JOIN working_images ON image_id = id
            ORDER BY id
            """
        )
        return {(row[0], row[1], row[2], row[3]): ImageScan(*row[4:]) for row in rows}

    def listing(self) -> tuple[ListedImage, ...]:
        """The record's images in browse order, as last listed whole.

        :returns: the listing; empty when none was ever written.
        """
        rows = self.__connection.execute(
            """
            SELECT archive, name, size, hash_value, modified
            FROM members JOIN images ON image_id = id
            ORDER BY position
            """
        )
        return tuple(ListedImage(row[0], (row[1], row[2], row[3], row[4])) for row in rows)

    def stamps(self) -> dict[ScanKey, dict[str, StepRecord]]:
        """Which steps ran on which image, and what each found.

        :returns: what is kept of each step, by its name, for each image that has any.
        """
        boxes: dict[tuple[int, str], list[BlurBox]] = {}
        for image_id, stage, blur_class, *numbers in self.__connection.execute(
            """
            SELECT image_id, stage, class, probability, left_edge, top_edge, right_edge, bottom_edge
            FROM blur_boxes WHERE exposed ORDER BY image_id, stage, position
            """
        ):
            boxes.setdefault((image_id, stage), []).append(BlurBox(BlurClass(blur_class), *numbers))
        found: dict[ScanKey, dict[str, StepRecord]] = {}
        for image_id, name, size, hash_value, modified, stage, version, model, sha256 in self.__connection.execute(
            """
            SELECT image_id, name, size, hash_value, modified, stage, version, model, model_sha256
            FROM image_stages JOIN images ON image_id = id
            ORDER BY image_id, stage
            """
        ):
            found.setdefault((name, size, hash_value, modified), {})[stage] = StepRecord(
                version,
                ModelIdentity(model, sha256) if model or sha256 else None,
                StepFindings(blur_boxes=tuple(boxes.get((image_id, stage), ()))),
            )
        return found

    def working_image(self, key: ScanKey) -> bytes | None:
        """One working image's bytes, reading that blob's pages only.

        :param key: the image.
        :returns: the WebP bytes, or ``None`` when the image has no working image.
        """
        row = self.__connection.execute(
            """
            SELECT image_id FROM images JOIN working_images ON image_id = id
            WHERE name = ? AND size = ? AND hash_value = ? AND modified = ?
            """,
            key,
        ).fetchone()
        if row is None:
            return None
        with self.__connection.blobopen("working_images", "webp", row[0], readonly=True) as blob:
            return blob.read()

    # endregion

    # region Writing

    def write(self, images: Iterable[ScannedImage]) -> None:
        """Write results in one transaction: each replaces whatever was known of its image, except one that is a size
        only (:attr:`ScannedImage.is_size_only`), which leaves the image's XXH3 and working image as they are.

        :param images: the results.
        """
        with self.__transaction(self.__connection) as connection:
            for image in images:
                if image.is_size_only:
                    connection.execute(
                        """
                        INSERT INTO images (name, size, hash_value, modified, width, height)
                        VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT (name, size, hash_value, modified) DO UPDATE SET
                            width = excluded.width, height = excluded.height, error = NULL
                        """,
                        (*image.key, image.width, image.height),
                    )
                    continue
                image_id = connection.execute(
                    """
                    INSERT INTO images (name, size, hash_value, modified, width, height, xxh3, error)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (name, size, hash_value, modified) DO UPDATE SET
                        width = excluded.width, height = excluded.height, xxh3 = excluded.xxh3, error = excluded.error
                    RETURNING id
                    """,
                    (*image.key, image.width, image.height, image.xxh3, image.error),
                ).fetchone()[0]
                working = image.working
                if working is None:
                    connection.execute("DELETE FROM working_images WHERE image_id = ?", (image_id,))
                else:
                    connection.execute(
                        """
                        INSERT OR REPLACE INTO working_images (image_id, made_for, width, height, webp)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (image_id, working.made_for, working.width, working.height, working.webp),
                    )

    def stamp(self, stamps: Mapping[ScanKey, Mapping[str, StepRecord]]) -> set[ScanKey]:
        """Say which steps ran on which image and what each found, in one transaction. A newer version's stamp, put
        there by another machine meanwhile, stays, with what that one found.

        :param stamps: what is kept of each step, by its name, for each image; the images' other stamps stay.
        :returns: the images that have no row, and so got no stamp.
        """
        unknown: set[ScanKey] = set()
        with self.__transaction(self.__connection) as connection:
            for key, records in stamps.items():
                row = connection.execute(
                    "SELECT id FROM images WHERE name = ? AND size = ? AND hash_value = ? AND modified = ?", key
                ).fetchone()
                if row is None:
                    unknown.add(key)
                    continue
                for stage, record in records.items():
                    self.__stamp_image(connection, row[0], stage, record)
        return unknown

    @staticmethod
    def __stamp_image(connection: sqlite3.Connection, image_id: int, stage: str, record: StepRecord) -> None:
        """Write one step's stamp on one image, and what it found in place of what the step had found before.

        :param connection: the open file, inside a transaction.
        :param image_id: the image's row.
        :param stage: the step's name.
        :param record: what is kept of it.
        """
        model = record.model or ModelIdentity("")
        written = connection.execute(
            """
            INSERT INTO image_stages (image_id, stage, version, model, model_sha256) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (image_id, stage) DO UPDATE SET
                version = excluded.version, model = excluded.model, model_sha256 = excluded.model_sha256
                WHERE excluded.version >= version
            """,
            (image_id, stage, record.version, model.name, model.sha256),
        )
        if not written.rowcount:
            return
        connection.execute("DELETE FROM blur_boxes WHERE image_id = ? AND stage = ?", (image_id, stage))
        connection.executemany(
            """
            INSERT INTO blur_boxes (image_id, stage, position, class, exposed, probability,
                                    left_edge, top_edge, right_edge, bottom_edge)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    image_id,
                    stage,
                    position,
                    box.blur_class.value,
                    # a covered part was a region once (#324): a row of one is skipped when read, and gone with the
                    # next run of its step
                    True,
                    box.probability,
                    box.left,
                    box.top,
                    box.right,
                    box.bottom,
                )
                for position, box in enumerate(record.findings.blur_boxes)
            ],
        )

    def drop(self, keys: Collection[ScanKey]) -> None:
        """Forget images, their working images and stamps with them, in one transaction.

        :param keys: the images.
        """
        with self.__transaction(self.__connection) as connection:
            connection.executemany(
                "DELETE FROM images WHERE name = ? AND size = ? AND hash_value = ? AND modified = ?", keys
            )

    def replace_listing(self, listing: Collection[ListedImage]) -> None:
        """Take a record's listing for the one stored, in one transaction.

        An image listed that has no row gets an empty one, for its place to refer to.

        :param listing: the images, in browse order: all of them.
        """
        with self.__transaction(self.__connection) as connection:
            connection.execute("DELETE FROM members")
            connection.executemany(
                "INSERT OR IGNORE INTO images (name, size, hash_value, modified) VALUES (?, ?, ?, ?)",
                [listed.key for listed in listing],
            )
            connection.executemany(
                """
                INSERT INTO members (position, archive, image_id)
                SELECT ?, ?, id FROM images WHERE name = ? AND size = ? AND hash_value = ? AND modified = ?
                """,
                [(position, listed.archive, *listed.key) for position, listed in enumerate(listing)],
            )

    @staticmethod
    @contextmanager
    def __transaction(connection: sqlite3.Connection) -> Generator[sqlite3.Connection]:
        """One write transaction, rolled back when the block raises.

        :param connection: the open file.
        :yields: the same connection.
        """
        connection.execute("BEGIN IMMEDIATE")
        try:
            yield connection
            connection.execute("COMMIT")
        except BaseException:
            # SQLite has rolled back by itself after some failures, a full disk among them
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise

    # endregion


def read_sidecar[T](record: Path, read: Callable[[ScanSidecar], T], missing: T) -> T:
    """Read something from a record's sidecar, one that cannot be read answering as though there were none.

    For a surface that has another way to show the image. A damaged file, another program's, a newer version's, a share
    that went away and a write that crashed all answer ``missing``; only a scan says which it was.

    :param record: the ``.rehu``.
    :param read: what to read from it.
    :param missing: what to answer when there is nothing to read.
    :returns: what ``read`` answered, or ``missing``.
    """
    try:
        sidecar = ScanSidecar.open_to_read(scan_sidecar_path(record))
        if sidecar is None:
            return missing
        with sidecar:
            return read(sidecar)
    except ScanSidecarError, sqlite3.Error, OSError:
        return missing


def step_dump(record: StepRecord) -> dict[str, Any]:
    """What is kept of a step on one image as JSON-able data.

    :param record: it.
    :returns: the data.
    """
    return {
        "version": record.version,
        "model": None if record.model is None else {"name": record.model.name, "sha256": record.model.sha256},
        "blur_boxes": [
            {
                "class": box.blur_class.value,
                "probability": box.probability,
                "edges": [box.left, box.top, box.right, box.bottom],
            }
            for box in record.findings.blur_boxes
        ],
    }


def scan_dump(path: Path) -> dict[str, Any]:
    """A sidecar's contents as JSON-able data, for reading by eye: its header, its rows with their stamps, each working
    image as its size only, and its listing.

    :param path: the sidecar.
    :returns: the data.
    :raises FileNotFoundError: there is no scan there, or it is empty or an older version's.
    :raises ScanSidecarError: the file is not a scan this build can read.
    :raises sqlite3.Error: it could not be read.
    :raises OSError: it could not be reached.
    """
    sidecar = ScanSidecar.open_to_read(path)
    if sidecar is None:
        raise FileNotFoundError(f"There is no scan to read at {path}")
    with sidecar:
        stamps = sidecar.stamps()
        return {
            "application_id": SCAN_APPLICATION_ID.to_bytes(4).decode("ascii"),
            "version": sidecar.version,
            "images": [
                {
                    "name": key[0],
                    "size": key[1],
                    "hash_value": key[2],
                    "modified": key[3],
                    "width": scan.width,
                    "height": scan.height,
                    "xxh3": scan.xxh3,
                    "error": scan.error,
                    "working_image": None
                    if scan.made_for is None
                    else {
                        "made_for": scan.made_for,
                        "width": scan.working_width,
                        "height": scan.working_height,
                        "bytes": scan.working_bytes,
                    },
                    "stages": {stage: step_dump(record) for stage, record in stamps.get(key, {}).items()},
                }
                for key, scan in sidecar.scans().items()
            ],
            "listing": [{"archive": listed.archive, "name": listed.key[0]} for listed in sidecar.listing()],
        }
