"""The ``.rehumove`` file: who holds a place a move reserved ([[mounts-and-storage#staged-move]], #744).

A copying move reserves its destination when it is queued. A folder record's reservation is its destination folder,
holding a bare ``.rehumove``; a file record's is a ``<stem>.rehumove`` in the folder its files land in, which makes the
stem's place read as taken. The file is a small JSON object naming the record, where its original is (machine
independent: a root's id and the path under it), the machine and the login that queued the move, when, the folder its
copy is staged in, and the job's **token**: the job knows its reservation by that token, never by *an empty folder of
that name*, and gives back only a reservation holding it.

**It is never content** ([[data-model#single-file]]): never checksummed, never carried by a move, never left in a
record. Whoever reads one -- another machine, the path row, an orphan cleanup -- can say who holds the place
(:func:`read_rehumove`).
"""

import getpass
import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Self

from borco_core import shared_read_open

from .rehu_parse_limits import oversized_file_reason
from .root_location import machine_name

REHUMOVE_SUFFIX: Final = ".rehumove"
"""A reservation's file: the whole name in a reserved folder, the suffix after the stem a file record reserves."""

REHUMOVE_FORMAT_VERSION: Final = 1
"""The version a ``.rehumove`` is written as."""

HOLDER_VERSION_KEY: Final = "version"
HOLDER_TOKEN_KEY: Final = "token"
HOLDER_RECORD_ID_KEY: Final = "record_id"
HOLDER_SOURCE_ROOT_KEY: Final = "source_root"
HOLDER_SOURCE_KEY: Final = "source"
HOLDER_MACHINE_KEY: Final = "machine"
HOLDER_USER_KEY: Final = "user"
HOLDER_QUEUED_KEY: Final = "queued"
HOLDER_STAGED_KEY: Final = "staged"
"""The keys a ``.rehumove`` is written under."""

CREATE_FLAGS: Final = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
"""Made only where nothing is, its bytes as written: Windows opens a descriptor in text mode unless told otherwise,
which would write each newline as two bytes."""


class RehumoveFileError(ValueError):
    """A ``.rehumove`` that cannot be read as one: not UTF-8 JSON, too large, or missing a field."""


def rehumove_owner(filename: str) -> str | None:
    """Whose reservation a file is, by its name alone.

    :param filename: a file name.
    :returns: the stem a file record reserves; ``""`` for a bare ``.rehumove``, a folder record's; ``None`` for a file
        that is no reservation.
    """
    if not filename.lower().endswith(REHUMOVE_SUFFIX):
        return None
    return filename[: -len(REHUMOVE_SUFFIX)]


def is_rehumove_name(filename: str) -> bool:
    """Whether a file is a move's reservation -- what scans, checksums and a move's copy never take for content.

    :param filename: a file name.
    :returns: whether it is named as one.
    """
    return rehumove_owner(filename) is not None


def rehumove_path(into: Path, name: str, folder_record: bool) -> Path:
    """Where the ``.rehumove`` reserving a place sits.

    :param into: the folder the record's own entry lands in.
    :param name: the record's name there: its folder's, or its files' stem.
    :param folder_record: whether the record is a folder record.
    :returns: ``into/name/.rehumove``, or ``into/name.rehumove``.
    """
    return into / name / REHUMOVE_SUFFIX if folder_record else into / f"{name}{REHUMOVE_SUFFIX}"


@dataclass(frozen=True, slots=True)
# a holder's members are the file's fields, one for one
# pylint: disable-next=too-many-instance-attributes
class RehumoveHolder:
    """Who holds a reserved place, as its ``.rehumove`` says.

    :param token: the job's token, which alone proves the place is the job's.
    :param record_id: the record's id ([[data-model#stable-identity]]); empty when the queuing side did not know it.
    :param source_root: the id of the root the original is under; ``None`` for a record under no root.
    :param source: the original's path under that root, POSIX-separated; its absolute path under no root.
    :param machine: the machine that queued the move.
    :param user: the login that queued it.
    :param queued: when it was queued, in UTC.
    :param staged: the name of the folder its copy is staged in, ``<name>_<token>``.
    """

    token: str
    record_id: str
    source_root: str | None
    source: str
    machine: str
    user: str
    queued: datetime
    staged: str

    @classmethod
    def current(cls, token: str, name: str, *, record_id: str, source_root: str | None, source: str) -> Self:
        """A holder for a move this machine queues now.

        :param token: the job's token.
        :param name: the record's name at its place, which seeds its staged folder's.
        :param record_id: the record's id.
        :param source_root: the original's root's id, or ``None``.
        :param source: the original's path, as :attr:`source` spells it.
        :returns: the holder.
        """
        return cls(
            token,
            record_id,
            source_root,
            source,
            machine_name(),
            getpass.getuser(),
            datetime.now(UTC),
            f"{name}_{token}",
        )

    def to_text(self) -> str:
        """The file's text: two-space indents, characters as they are, a final newline.

        :returns: the text.
        """
        data: dict[str, Any] = {
            HOLDER_VERSION_KEY: REHUMOVE_FORMAT_VERSION,
            HOLDER_TOKEN_KEY: self.token,
            HOLDER_RECORD_ID_KEY: self.record_id,
            HOLDER_SOURCE_ROOT_KEY: self.source_root,
            HOLDER_SOURCE_KEY: self.source,
            HOLDER_MACHINE_KEY: self.machine,
            HOLDER_USER_KEY: self.user,
            HOLDER_QUEUED_KEY: self.queued.isoformat(timespec="milliseconds"),
            HOLDER_STAGED_KEY: self.staged,
        }
        return json.dumps(data, indent=2, ensure_ascii=False) + "\n"

    @classmethod
    def parse(cls, text: str, name: str) -> Self:
        """Read a ``.rehumove``'s text.

        :param text: the text.
        :param name: the file's name, for the error.
        :returns: the holder.
        :raises RehumoveFileError: it is not a JSON object holding every field, the token a non-empty one.
        """
        try:
            data = json.loads(text)
        except json.JSONDecodeError as error:
            raise RehumoveFileError(f"{name}: not JSON -- {error}.") from error
        if not isinstance(data, dict):
            raise RehumoveFileError(f"{name}: not a JSON object.")
        texts = {
            key: data.get(key)
            for key in (HOLDER_TOKEN_KEY, HOLDER_RECORD_ID_KEY, HOLDER_SOURCE_KEY, HOLDER_MACHINE_KEY, HOLDER_USER_KEY)
        }
        texts[HOLDER_STAGED_KEY] = data.get(HOLDER_STAGED_KEY)
        source_root, queued = data.get(HOLDER_SOURCE_ROOT_KEY), data.get(HOLDER_QUEUED_KEY)
        if not all(isinstance(value, str) for value in texts.values()) or not texts[HOLDER_TOKEN_KEY]:
            raise RehumoveFileError(f"{name}: a field is missing or is not text.")
        if not (source_root is None or isinstance(source_root, str)) or not isinstance(queued, str):
            raise RehumoveFileError(f"{name}: a field is missing or is not text.")
        try:
            moment = datetime.fromisoformat(queued)
        except ValueError as error:
            raise RehumoveFileError(f"{name}: its time is not one -- {error}.") from error
        return cls(
            str(texts[HOLDER_TOKEN_KEY]),
            str(texts[HOLDER_RECORD_ID_KEY]),
            source_root,
            str(texts[HOLDER_SOURCE_KEY]),
            str(texts[HOLDER_MACHINE_KEY]),
            str(texts[HOLDER_USER_KEY]),
            moment,
            str(texts[HOLDER_STAGED_KEY]),
        )

    def describe(self) -> str:
        """Who holds the place, as a sentence names them.

        :returns: for example ``borco on ryzen-5600, since 2026-12-12 10:41 UTC``.
        """
        return f"{self.user} on {self.machine}, since {self.queued.strftime('%Y-%m-%d %H:%M')} UTC"


def create_rehumove(path: Path, holder: RehumoveHolder) -> None:
    """Make a ``.rehumove`` that was not there, its bytes on the disk before this returns.

    :param path: where it goes (:func:`rehumove_path`).
    :param holder: what it says.
    :raises FileExistsError: something is there already: the place is taken.
    :raises OSError: it could not be made or written; one made and not written is removed again.
    """
    descriptor = os.open(path, CREATE_FLAGS)
    try:
        os.write(descriptor, holder.to_text().encode("utf-8"))
        os.fsync(descriptor)
    except OSError:
        os.close(descriptor)
        path.unlink(missing_ok=True)
        raise
    os.close(descriptor)


def read_rehumove(path: Path) -> RehumoveHolder | None:
    """Read who holds a place, held to the same size cap as a record ([[data-model#write-integrity]]).

    :param path: the ``.rehumove``.
    :returns: the holder, or ``None`` when there is no such file.
    :raises RehumoveFileError: it is not UTF-8 text, could not be parsed, or trips the size cap.
    :raises OSError: it could not be read.
    """
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        return None
    oversized = oversized_file_reason(size)
    if oversized is not None:
        raise RehumoveFileError(f"{path.name}: refusing to parse -- {oversized}")
    try:
        # a row read while its move gives the place back must not stand in the way of that (#741)
        with shared_read_open(path) as file:
            text = file.read().decode("utf-8-sig")
    except FileNotFoundError:
        return None
    except UnicodeDecodeError as error:
        raise RehumoveFileError(f"{path.name}: not UTF-8 text -- {error}.") from error
    return RehumoveHolder.parse(text, path.name)
