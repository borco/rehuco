"""One directory of a resource's folder as table rows ([[plugins#files-subdock]], #266).

**The rows come from a listing *and* from the ``.checksum`` record**, merged here, the same way
:mod:`~rehuco_agent.documents.checksum_rows` merges that record with a content walk. The difference is
the question: that surface answers *what does the record say about this resource*, over every content
file at any depth; this one answers *what is in this folder*, one level, including everything the record
has nothing to say about -- the record itself, its screenshots, another resource's files, the junk a
share leaves behind.

**What each file is comes from core** (:mod:`rehuco_core.rehu_file_kinds`), which applies the content
walk's own rules a directory at a time. Nothing here re-decides what a screenshot or a backup is; this
module turns those names into a row, a glyph and an enabled state.

**The checksum column reports what this record claims, and nothing else.** A file another record covers
gets no verdict at all, because this record makes no claim about it -- reading the neighbor's record to
answer for it would make a glyph mean *somebody verified this*, which is not what the column is for. And
the fresh/stale split is :func:`~rehuco_core.is_checksum_fresh`'s, so a green glyph means exactly *Verify
Old would skip this file* rather than an opinion formed here (#266).

**Reading it touches the filesystem**, on a catalog that lives on an SMB mount
([[packaging-deployment#ts230-as-nas]]), so it never happens on the GUI thread: :class:`FilesRowsLoader`
runs a :class:`FilesRowsReader` on the global pool and delivers the answer back on the GUI thread --
one ``scandir`` and one small JSON read, neither of which is slow and either of which blocks for the
share timeout when the mount is away.
"""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final, override

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QSortFilterProxyModel,
    Qt,
    QThreadPool,
    Signal,
)
from rehuco_core import (
    CHECKSUM_FILES_KEY,
    DEFAULT_CHECKSUM_TRUST,
    MATCHED_STATUS,
    TRUST_NOT_TRACKED,
    ChecksumEntry,
    ChecksumRecordError,
    ContentUnreachableError,
    DirectoryClassifier,
    DirectoryEntry,
    FileKind,
    FileType,
    Relocation,
    checksum_record_path,
    content_key,
    content_path,
    content_video_files,
    is_checksum_fresh,
    is_valid_content_key,
    load_checksum_record,
    missing_progress_keys,
    natural_sort_key,
    parse_checksum_entry,
)

from ..fields.widgets import SizeMeasurementEdit
from ..pool_relay import PoolRelay
from .file_row import PARENT_ROW_NAME, FileChecksumState, FileRow, FilesRows
from .files_progress import FilesProgress, RowProgress

type ModelIndex = QModelIndex | QPersistentModelIndex
"""What Qt hands a model method; the persistent form arrives from a view holding onto an index."""

NAME_COLUMN: Final = 0
CHECKSUM_COLUMN: Final = 1
KIND_COLUMN: Final = 2
SIZE_COLUMN: Final = 3
MODIFIED_COLUMN: Final = 4
COLUMN_COUNT: Final = 5
COLUMN_TITLES: Final = ("Name", "", "Kind", "Size", "Modified")
"""The five columns the table draws.

The checksum column's title is **empty** on purpose: it holds one 16px glyph, and a word above it would
set the column's width to the word rather than to the glyph. What each glyph means is on its tooltip,
which is what an icon-only column owes a reader who has not learned them yet -- the same arrangement the
task queue's State column makes (#248)."""

DATE_FORMAT: Final = "%Y-%m-%d %H:%M"
"""How a modification time is drawn: **local time**, to the minute -- the same spelling the checksum
table's *Checked* column uses, since the two sit side by side in one document's docks."""


MALFORMED_STATUS: Final = "malformed"
"""The raw record status :func:`checksum_state_for` resolves before falling back to the matched/fresh
split -- mirroring :mod:`~rehuco_agent.documents.checksum_rows`'s own
:data:`~rehuco_agent.documents.checksum_rows.MISSING_STATUS`."""

CHECKSUM_STATE_ICONS: Final[dict[FileChecksumState, str]] = {
    FileChecksumState.MISSING: ":/icons/checksum_missing.svg",
    FileChecksumState.OK: ":/icons/checksum_ok.svg",
    FileChecksumState.BAD: ":/icons/checksum_bad.svg",
    FileChecksumState.OLD_OK: ":/icons/checksum_old_ok.svg",
    FileChecksumState.OLD_BAD: ":/icons/checksum_old_bad.svg",
    FileChecksumState.MALFORMED: ":/icons/checksum_malformed.svg",
}
""":data:`FileChecksumState.NONE` is absent rather than mapped to a blank glyph -- an empty cell is the
absence of a drawing, not a drawing of nothing.

Shared by the file browser and the checksum dock (#303): one entry resolves to one state
(:func:`checksum_state_for`), so a file's verdict reads the same glyph wherever it is drawn."""

CHECKSUM_STATE_TOOLTIPS: Final[dict[FileChecksumState, str]] = {
    FileChecksumState.MISSING: "No checksum recorded for this file.",
    FileChecksumState.OK: "Checksum matched, checked recently.",
    FileChecksumState.BAD: "Checksum did not match when it was last checked.",
    FileChecksumState.OLD_OK: "Checksum matched, but the check is old.",
    FileChecksumState.OLD_BAD: "Checksum did not match, and the check is old.",
    FileChecksumState.MALFORMED: "This entry's hash is under a key this build cannot read.",
}
"""What each glyph means, in a sentence -- what makes an icon-only column readable on first meeting."""

OLD_CHECKSUM_STATES: Final = frozenset({FileChecksumState.OLD_OK, FileChecksumState.OLD_BAD})
"""The pair a location can be the reason for -- only these two carry a ``verified`` stamp worth aging
against a location's trust (#358)."""

UNTRUSTED_LOCATION_TOOLTIP: Final = "Not yet verified at this location."
"""What an :data:`~FileChecksumState.OLD_OK`/:data:`~FileChecksumState.OLD_BAD` row says instead of its
usual :data:`CHECKSUM_STATE_TOOLTIPS` entry when :func:`checksum_verdict_for` says the *location*, not the
check's age, is why a fresh run would not skip it (#358)."""

FILE_TYPE_ICONS: Final[dict[FileType, str]] = {
    FileType.DIRECTORY: ":/icons/file_browser_folder.svg",
    FileType.RECORD: ":/icons/file_browser_rehu.svg",
    FileType.MANIFEST: ":/icons/file_browser_checksum.svg",
    FileType.BACKUP: ":/icons/file_browser_backup.svg",
    FileType.IMAGE: ":/icons/file_browser_image.svg",
    FileType.VIDEO: ":/icons/file_browser_video.svg",
    FileType.AUDIO: ":/icons/file_browser_audio.svg",
    FileType.ARCHIVE: ":/icons/file_browser_archive.svg",
    FileType.GENERIC: ":/icons/file_browser_generic.svg",
}
"""One glyph per shape, and all nine are present -- what a reader picks a video out of two hundred files
by. The **role** a row plays is the Kind column's to say, not this glyph's (#266)."""

KIND_LABELS: Final[dict[FileKind, str]] = {
    FileKind.OWN_RECORD: "this resource",
    FileKind.OWN_SCREENSHOT: "screenshot",
    FileKind.OWN_MANIFEST: "checksums",
    FileKind.OWN_USER_STATE: "user state",
    FileKind.OWN_LICENSE: "license",
    FileKind.OWN_SCAN: "image scan",
    FileKind.FOREIGN_RECORD: "other resource",
    FileKind.FOREIGN_SIDECAR: "other resource's",
    FileKind.FOREIGN_CONTENT: "other resource's",
    FileKind.CONVERSION_BACKUP: "backup",
    FileKind.EXCLUDED: "ignored",
    FileKind.CONTENT: "content",
    FileKind.DIRECTORY: "folder",
}
"""What the Kind column says -- what the file is **to this resource**.

Plain phrases rather than the enum's own names: the column is read by someone looking at their own
folder, and *other resource's* covers a neighbor's screenshot and a neighbor's content alike, because
the only thing this resource has to say about either is that it is not its."""

MISSING_KIND_LABEL: Final = "missing"
"""What the Kind column says of a video whose file is gone and whose progress is kept (#316)."""

INTERACTIVE_KINDS: Final = frozenset(
    {
        FileKind.OWN_SCREENSHOT,
        FileKind.OWN_MANIFEST,
        FileKind.CONVERSION_BACKUP,
        FileKind.EXCLUDED,
        FileKind.CONTENT,
        FileKind.FOREIGN_RECORD,
        FileKind.OWN_LICENSE,
    }
)
"""Which kinds a reader can act on, and therefore which rows are drawn enabled (#266).

:data:`~FileKind.OWN_LICENSE` is here for the License subdock a double-click shows (#688), or the system's app for a
record whose type has none.

The ones that are **not** here are each a deliberate refusal. :data:`~FileKind.OWN_RECORD` is the
document already on screen -- opening a second view of it is the one thing a double-click must not do.
:data:`~FileKind.OWN_USER_STATE` is that document's per-user half, which it already shows (#513).
:data:`~FileKind.OWN_SCAN` is a database nothing else opens (#323).
A foreign record's sidecar and a foreign record's content belong to a resource this document cannot
speak for: its screenshots are curated in *its* images dock and its content is covered by *its*
checksums, so there is nothing here to do with either but see that it is there. A
:data:`~FileKind.DIRECTORY` is decided per listing rather than per kind
(:attr:`FilesRows.subdirectories_navigable`), which is why it is absent too."""


def checksum_state_for(
    entry: ChecksumEntry,
    stale_after: timedelta,
    now: datetime,
    trusted_since: datetime | None = TRUST_NOT_TRACKED,
) -> FileChecksumState:
    """What one record entry says about a file, resolved to the one glyph state it draws (#266, #303).

    Shared by the file browser and the checksum dock, so an entry's verdict cannot read one way in one
    dock and another way in the other -- there is nothing here for either surface to decide on its own.

    :param entry: the parsed record entry.
    :param stale_after: the staleness window a run would use, so *fresh* here means what it means there.
    :param now: the instant to measure freshness against, so every entry in one read is judged against
        one moment.
    :param trusted_since: when this machine began trusting the record's current location
        (:meth:`~rehuco_core.ChecksumTrust.trusted_since`, #358); the untracked default keeps age the
        only gate, matching every caller with no trust source of its own.
    :returns: the state; :data:`FileChecksumState.MISSING` for an entry with no hash, which says nothing
        about its file whatever status it carries, and :data:`FileChecksumState.OLD_OK` for a hash with no
        verdict yet -- a claim moved here from another record, which this one has not checked (#467) and
        which nothing says failed.
    """
    if entry.digest is None:
        return FileChecksumState.MISSING
    if entry.status == MALFORMED_STATUS:
        return FileChecksumState.MALFORMED
    if entry.status is None:
        return FileChecksumState.OLD_OK
    matched = entry.status == MATCHED_STATUS
    if is_checksum_fresh(entry, stale_after, now, trusted_since):
        return FileChecksumState.OK if matched else FileChecksumState.BAD
    return FileChecksumState.OLD_OK if matched else FileChecksumState.OLD_BAD


def checksum_verdict_for(
    entry: ChecksumEntry,
    stale_after: timedelta,
    now: datetime,
    trusted_since: datetime | None = TRUST_NOT_TRACKED,
) -> tuple[FileChecksumState, bool]:
    """An entry's glyph state, and whether it is old because of *where* its record is rather than *when*
    it was last checked (#358).

    The second answer is defined by what it means, not by which input produced it: **age alone would call
    this entry current, and trust here does not** -- so a dateless entry, or one whose check is simply old,
    is old for the ordinary reason at any location, and a hash-less or malformed entry is never old at all.
    **One more entry is not yet verified here: a claim moved in from another record** (#467), a hash with no
    date and no verdict, which this record has never checked wherever it sits. Kept as a flag beside the
    state rather than folded into a third glyph state: the record's verdict (matched or not) is one axis, and
    *why* a check would run again is a second one that only the tooltip says.

    One resolver for both docks, the same reason :func:`checksum_state_for` is: computed once, here, so
    neither table has to re-derive the invariant that the flag only ever accompanies an ``old_`` state.

    :param entry: the parsed record entry.
    :param stale_after: the staleness window a run would use.
    :param now: the instant to measure freshness against.
    :param trusted_since: when this machine began trusting the record's current location.
    :returns: the state, and whether the location is the one reason it is not current.
    """
    state = checksum_state_for(entry, stale_after, now, trusted_since)
    if entry.digest is not None and entry.status is None:
        return state, True
    untrusted_location = state in OLD_CHECKSUM_STATES and is_checksum_fresh(entry, stale_after, now)
    return state, untrusted_location


def checksum_tooltip_for(state: FileChecksumState, untrusted_location: bool) -> str | None:
    """What the checksum glyph says on hover, in both docks (#358).

    :param state: the resolved state.
    :param untrusted_location: :func:`checksum_verdict_for`'s second answer.
    :returns: the sentence; ``None`` for :data:`FileChecksumState.NONE`, which draws nothing.
    """
    if untrusted_location:
        return UNTRUSTED_LOCATION_TOOLTIP
    return CHECKSUM_STATE_TOOLTIPS.get(state)


class FileChecksumStates:
    """This resource's ``.checksum`` record, asked one filename at a time (#266).

    Built once per read from the record on disk, so a directory of two hundred files costs one JSON read
    rather than two hundred. The names it is keyed by are record-relative and POSIX-separated -- what
    :func:`~rehuco_core.checksum_entry_name` writes -- so a subdirectory's rows look themselves up as
    ``sub/movie.mp4``.

    :param entries: the recorded states by name, already resolved, each paired with whether it is old
        because of its location rather than its age (:func:`checksum_verdict_for`, #358).
    :param error: why the record could not be read, or ``""``.
    """

    def __init__(self, entries: dict[str, tuple[FileChecksumState, bool]], error: str = "") -> None:
        self.__entries: Final = entries
        self.__error: Final = error

    @property
    def error(self) -> str:
        """Why the record could not be read, or ``""`` when it was read (or simply is not there)."""
        return self.__error

    def state_for(self, name: str, kind: FileKind) -> FileChecksumState:
        """What the record says about one entry.

        :param name: the entry's record-relative, POSIX-separated name.
        :param kind: what the entry is to this resource -- only content has a verdict to carry.
        :returns: the state; :data:`FileChecksumState.NONE` for anything that is not this resource's own
            content, and for everything at all when the record could not be read.
        """
        if self.__error or kind is not FileKind.CONTENT:
            return FileChecksumState.NONE
        return self.__entries.get(name, (FileChecksumState.MISSING, False))[0]

    def untrusted_location_for(self, name: str, kind: FileKind) -> bool:
        """Whether the record says this entry is old because of its location rather than its age (#358).

        :param name: the entry's record-relative, POSIX-separated name.
        :param kind: what the entry is to this resource -- only content has a verdict to carry.
        :returns: ``False`` for anything :meth:`state_for` would answer :data:`FileChecksumState.NONE`
            or :data:`FileChecksumState.MISSING` for.
        """
        if self.__error or kind is not FileKind.CONTENT:
            return False
        return self.__entries.get(name, (FileChecksumState.MISSING, False))[1]

    @staticmethod
    def read(rehu_path: Path, stale_after: timedelta, now: datetime) -> FileChecksumStates:
        """Read ``rehu_path``'s record and resolve every entry to a state.

        A record that is simply **not there** is not an error: the resource has never been checksummed,
        and every content row saying so is the honest reading -- and the one that makes the dock worth
        opening on a fresh import.

        :param rehu_path: the resource's record.
        :param stale_after: the staleness window a run would use, so *fresh* here means what it means
            there.
        :param now: the instant to measure freshness against, so every row in one read is judged
            against one moment.
        :returns: the resolved states.
        """
        try:
            record = load_checksum_record(checksum_record_path(rehu_path))
        except FileNotFoundError:
            return FileChecksumStates({})
        except (OSError, ChecksumRecordError) as error:
            return FileChecksumStates({}, str(error))
        # one location for the whole record, asked once rather than per entry (#358)
        trusted_since = DEFAULT_CHECKSUM_TRUST.trusted_since(rehu_path)
        states: dict[str, tuple[FileChecksumState, bool]] = {}
        for raw in record[CHECKSUM_FILES_KEY]:
            entry = parse_checksum_entry(raw)
            if entry is None:
                # an entry this build cannot read says nothing about the file, which leaves the row at
                # MISSING -- the same thing a record with no entry for it says, and equally true
                continue
            states[entry.name] = checksum_verdict_for(entry, stale_after, now, trusted_since)
        return FileChecksumStates(states)


# one public method is the whole of it -- read a directory -- and what it is built with is the rest
# pylint: disable-next=too-few-public-methods
class FilesRowsReader:
    """Reads the directories of one resource's folder into rows (#266).

    Held for a browser's lifetime rather than built per read: the screenshot patterns compile once
    (:class:`~rehuco_core.DirectoryClassifier`), and walking into a subdirectory and back out is the
    ordinary case here rather than a rarity.

    :param rehu_path: the resource's record, whose directory is the root the browser is confined to.
    :param excluded_patterns: the filename globs the content walk leaves out (#226), resolved by the
        caller the way every other core call takes them.
    :param stale_after: the staleness window a checksum run would use, so *fresh* here means what it
        means there.
    :param video_extensions: what counts as a video, to list the resource's videos for watch progress (#316); ``None``
        for a document with none to track, which lists nothing it was not asked to.
    """

    def __init__(
        self,
        rehu_path: Path,
        excluded_patterns: tuple[str, ...],
        stale_after: timedelta,
        video_extensions: tuple[str, ...] | None = None,
    ) -> None:
        self.__rehu_path: Final = rehu_path
        self.__excluded_patterns: Final = excluded_patterns
        self.__video_extensions: Final = video_extensions
        self.__stale_after: Final = stale_after
        self.__classifier: Final = DirectoryClassifier(rehu_path, excluded_patterns)

    def read(self, directory: Path, now: datetime) -> FilesRows:
        """Read one directory into rows.

        Called on a worker thread, so it touches no widget and no ``QObject`` -- a plain filesystem read
        answering a plain value, the shape
        :class:`~rehuco_agent.documents.checksum_rows.ChecksumRowsLoader` established for the checksum
        table.

        :param directory: the directory to list -- the root, or one under it.
        :param now: the instant freshness is measured against, so every row of one read is judged
            against one moment.
        :returns: the rows, and what the listing itself established.
        """
        root = self.__rehu_path.parent
        at_root = directory == root
        listing = self.__classifier.classify(directory)
        if not listing.reachable:
            return FilesRows(directory, reachable=False, at_root=at_root)
        states = FileChecksumStates.read(self.__rehu_path, self.__stale_after, now)
        navigable = listing.foreign_directory_record is None
        rows: list[FileRow] = []
        if not at_root:
            rows.append(
                FileRow(
                    name=PARENT_ROW_NAME,
                    path=directory.parent,
                    kind=FileKind.DIRECTORY,
                    file_type=FileType.DIRECTORY,
                    # always enabled, whatever the listing says about its *sub*directories: walking back
                    # out of a folder can never be the thing another resource owns
                    enabled=True,
                )
            )
        rows.extend(self.__row_for(entry, directory, root, states, navigable=navigable) for entry in listing.entries)
        video_keys = self.__video_keys()
        return FilesRows(
            directory,
            rows=tuple(rows),
            at_root=at_root,
            subdirectories_navigable=navigable,
            foreign_record=listing.foreign_directory_record or "",
            record_error=states.error,
            video_keys=video_keys,
        )

    def __video_keys(self) -> tuple[str, ...] | None:
        """List the resource's videos, for the shares and the missing entries that are judged against them.

        :returns: the content key of every video on disk at any depth; ``None`` when no extensions were given, or a
            folder under the resource would not list -- a total over files nobody could count is not claimed.
        """
        extensions = self.__video_extensions
        if extensions is None:
            return None
        try:
            files = content_video_files(
                self.__rehu_path, video_extensions=extensions, excluded_patterns=self.__excluded_patterns
            )
        except ContentUnreachableError:
            return None
        return tuple(content_key(self.__rehu_path, file) for file in files)

    def __video_key(self, entry: DirectoryEntry, path: Path) -> str | None:
        """The content key a listed entry's progress is filed under.

        :param entry: the classified entry.
        :param path: where it is.
        :returns: its key when it is one of the resource's videos -- content the classifier has already placed in the
            resource -- else ``None``.
        """
        extensions = self.__video_extensions
        if extensions is None or entry.kind is not FileKind.CONTENT or path.suffix.lower() not in extensions:
            return None
        return content_key(self.__rehu_path, path)

    def __row_for(
        self, entry: DirectoryEntry, directory: Path, root: Path, states: FileChecksumStates, *, navigable: bool
    ) -> FileRow:
        """Turn one classified entry into a row.

        :param entry: the classified entry.
        :param directory: the directory being listed.
        :param root: the resource's own directory, which record-relative names are measured from.
        :param states: what the record says, by record-relative name.
        :param navigable: whether the subdirectories in this listing may be entered.
        :returns: the row.
        """
        path = directory / entry.name
        relative_name = path.relative_to(root).as_posix()
        return FileRow(
            name=entry.name,
            path=path,
            kind=entry.kind,
            file_type=entry.file_type,
            checksum_state=states.state_for(relative_name, entry.kind),
            untrusted_location=states.untrusted_location_for(relative_name, entry.kind),
            size=entry.size,
            modified=entry.modified,
            enabled=navigable if entry.is_directory else entry.kind in INTERACTIVE_KINDS,
            key=self.__video_key(entry, path),
        )


def missing_rows(record: Path, directory: Path, progress: FilesProgress) -> tuple[FileRow, ...]:
    """The rows of the videos in ``directory`` that are gone and have progress, a note or a favorite kept
    ([[field-schema#watch-progress]], #316, [[field-schema#video-notes]], #571) -- what the user forgets by hand.

    :param record: the resource's record, which a key is resolved against.
    :param directory: the folder shown.
    :param progress: the user's progress, with the videos on disk.
    :returns: one row per missing video the folder held, none when the videos on disk are not known.
    """
    if progress.video_keys is None:
        return ()
    rows: list[FileRow] = []
    for key in missing_progress_keys(progress.video_keys, progress.known_keys):
        if not is_valid_content_key(record, key):
            continue
        file = content_path(record, key)
        if file.parent == directory:
            rows.append(
                FileRow(
                    name=file.name,
                    path=file,
                    kind=FileKind.CONTENT,
                    file_type=FileType.VIDEO,
                    key=key,
                    missing=True,
                )
            )
    return tuple(rows)


class FilesRowsLoader(QObject):
    """Reads one directory off the GUI thread and delivers the rows back onto it (#266).

    :class:`~rehuco_agent.documents.checksum_rows.ChecksumRowsLoader`'s shape, over a listing rather
    than a walk, and for the same reason: one ``scandir`` is cheap, and an away SMB mount
    ([[mounts-and-storage#offline-mounts]]) makes it block for the share timeout -- long enough to
    freeze a window that was only asked to show a tab.

    **A read already in flight is not canceled, it is disowned.** Walking into a subdirectory while the
    previous listing is still out is the ordinary case here rather than a rarity: each read carries the
    generation it was started in, and an answer from an older one is dropped rather than drawn over the
    directory the reader has since moved to.

    :param parent: optional Qt parent.
    """

    loaded = Signal(object)
    """Fires on the GUI thread with the :class:`FilesRows` of the **most recent** request.

    Fires exactly once per :meth:`start` that was still current when its answer landed, **including when the
    read raised**, so a caller that showed a busy state always gets it back."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.__generation = 0

    def start(self, reader: FilesRowsReader, directory: Path) -> None:
        """Read ``directory`` on a pool thread and emit :attr:`loaded` with its rows.

        :param reader: the browser's reader, already holding the resource, the caller's patterns and the
            staleness window.
        :param directory: the directory to list.
        """
        self.__generation += 1
        generation = self.__generation
        # the instant is taken here, on the GUI thread, so every row of one read is judged against one
        # moment -- and a frozen clock in a test needs no reach into the pool
        now = datetime.now(tz=UTC)
        relay = PoolRelay.instance()
        QThreadPool.globalInstance().start(lambda: self.__run(relay, reader, directory, now, generation))

    def disown(self) -> None:
        """Drop every read still out, so none of them is drawn: for a caller that has stopped wanting any listing at
        all -- a document that lost its path -- rather than moved on to another one, which :meth:`start` disowns by
        itself."""
        self.__generation += 1

    def __run(self, relay: PoolRelay, reader: FilesRowsReader, directory: Path, now: datetime, generation: int) -> None:
        """Do the read on the worker thread and report it, raise or no raise.

        The blanket catch is the point rather than a shortcut: an exception escaping here is printed and
        swallowed by the pool, and the :attr:`loaded` that never arrived would leave the dock showing a
        busy state for the rest of the document's life. The answer goes through ``relay``, never this object, for the
        reason :class:`~rehuco_agent.documents.checksum_rows.ChecksumRowsLoader` documents: a document closed while
        its read is out takes this object with it.

        :param relay: the application's relay.
        :param reader: the browser's reader.
        :param directory: the directory to list.
        :param now: the instant freshness is measured against.
        :param generation: which request this is, so a superseded answer can be dropped.
        """
        try:
            rows = reader.read(directory, now)
        except Exception as error:  # pylint: disable=broad-exception-caught
            rows = FilesRows(directory, reachable=False, record_error=str(error))
        relay.post(self, self.__deliver, generation, rows)

    def __deliver(self, generation: int, rows: FilesRows) -> None:
        """Emit :attr:`loaded` with a read unless a later :meth:`start` outdated it (GUI thread).

        :param generation: which request this answers.
        :param rows: what it read.
        """
        if generation == self.__generation:
            self.loaded.emit(rows)


class FilesTableModel(QAbstractTableModel):
    """The rows, as a table (#266).

    **Updated in place, never reset** ([[mounts-and-storage#out-of-band]], #376). Every refresh is a whole new
    read -- a folder changes under the app from outside it, so nothing here is trusted to be current -- but
    the read is *applied* as a diff keyed by each row's path: rows gone are removed, rows new are inserted,
    rows changed are redrawn, and a reader's selection and scroll position survive it. A rename the app made
    is applied before the read lands (:meth:`relocate`), renaming the rows it moved, so the read that follows
    finds them already under their new keys rather than removing and re-inserting them.

    **A disabled row is disabled in :meth:`flags`**, not merely drawn pale: that is one answer rather
    than a paint rule plus a guard in every activation path, and it is what makes a double-click on
    another resource's screenshot impossible rather than merely ignored.

    :param parent: optional Qt parent.
    """

    SORT_ROLE: Final = Qt.ItemDataRole.UserRole
    """The role :class:`FilesSortProxy` sorts on -- the underlying value, never the drawn text."""

    ROW_ROLE: Final = Qt.ItemDataRole.UserRole + 1
    """The whole :class:`FileRow`, for the delegate that draws its glyphs and the view that activates
    it -- so neither has to map an index back through the proxy to ask what a row is."""

    PROGRESS_ROLE: Final = Qt.ItemDataRole.UserRole + 2
    """What the row ends with (:class:`~rehuco_agent.documents.files_progress.RowProgress`), or ``None`` where it
    says nothing about watching (#316)."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.__rows: Final[list[FileRow]] = []
        self.__progress: FilesProgress | None = None

    def set_rows(self, rows: tuple[FileRow, ...]) -> None:
        """Show ``rows``, changing only what differs from what is shown.

        The row order here is the read's, which nothing draws: :class:`FilesSortProxy` decides the order on
        screen, so a new row is simply appended and the proxy puts it where it belongs.

        :param rows: the rows to show.
        """
        fresh = {row.path: row for row in rows}
        self.__remove_missing(fresh)
        self.__update_changed(fresh)
        held = {row.path for row in self.__rows}
        added = [row for row in rows if row.path not in held]
        if added:
            start = len(self.__rows)
            self.beginInsertRows(QModelIndex(), start, start + len(added) - 1)
            self.__rows.extend(added)
            self.endInsertRows()

    def set_progress(self, progress: FilesProgress | None) -> None:
        """Show what one user has watched at the end of the rows, redrawing them only when it changed (#316).

        :param progress: the user's progress and the videos on disk, or ``None`` for a document with none to track.
        """
        if progress == self.__progress:
            return
        self.__progress = progress
        if self.__rows:
            self.dataChanged.emit(
                self.index(0, NAME_COLUMN),
                self.index(len(self.__rows) - 1, NAME_COLUMN),
                [FilesTableModel.PROGRESS_ROLE, Qt.ItemDataRole.ToolTipRole],
            )

    def relocate(self, relocation: Relocation) -> None:
        """Rename in place every row a rename moved, keeping each one's identity -- its selection with it.

        :param relocation: the rename's executed plan.
        """
        for position, row in enumerate(self.__rows):
            moved = relocation.relocate(row.path)
            if moved == row.path:
                continue
            name = row.name if row.is_parent else moved.name
            self.__replace(position, replace(row, path=moved, name=name))

    def __remove_missing(self, fresh: dict[Path, FileRow]) -> None:
        """Remove the rows ``fresh`` no longer has, one contiguous run at a time, from the end backward so
        the positions still to visit stay put.

        :param fresh: the new rows by path.
        """
        # a local, not the attribute: pylint_qt reads a subscripted attribute in a Qt module as a signal
        rows: list[FileRow] = self.__rows
        index = len(rows) - 1
        while index >= 0:
            if rows[index].path in fresh:
                index -= 1
                continue
            end = index
            while index >= 0 and rows[index].path not in fresh:
                index -= 1
            self.beginRemoveRows(QModelIndex(), index + 1, end)
            del rows[index + 1 : end + 1]
            self.endRemoveRows()

    def __update_changed(self, fresh: dict[Path, FileRow]) -> None:
        """Redraw each held row whose fresh read differs -- a size, a time, a checksum verdict.

        :param fresh: the new rows by path; every held row is in it, the missing ones being gone already.
        """
        for position, row in enumerate(self.__rows):
            fresh_row = fresh[row.path]
            if fresh_row != row:
                self.__replace(position, fresh_row)

    def __replace(self, position: int, row: FileRow) -> None:
        """Put ``row`` at ``position`` and redraw that whole row.

        :param position: the row's position here.
        :param row: what it shows now.
        """
        rows: list[FileRow] = self.__rows  # a local, for the reason `__remove_missing` gives
        rows[position] = row
        self.dataChanged.emit(self.index(position, 0), self.index(position, COLUMN_COUNT - 1))

    @override
    def rowCount(self, parent: ModelIndex = QModelIndex()) -> int:
        """See ``QAbstractTableModel``: a flat table has rows only at the root."""
        return 0 if parent.isValid() else len(self.__rows)

    @override
    def columnCount(self, parent: ModelIndex = QModelIndex()) -> int:
        """See ``QAbstractTableModel``: :data:`COLUMN_COUNT` at the root, none under a cell."""
        return 0 if parent.isValid() else COLUMN_COUNT

    @override
    def flags(self, index: ModelIndex) -> Qt.ItemFlag:
        """Selectable and enabled, except on a row a reader may not act on.

        :param index: the cell.
        :returns: the flags; :data:`~PySide6.QtCore.Qt.ItemFlag.NoItemFlags` on a disabled row, which
            takes selection, hover and activation with it in one answer.
        """
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        if not self.__rows[index.row()].enabled:
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    @override
    def data(self, index: ModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        """What one cell shows, what it sorts on, and the row behind it.

        :param index: the cell.
        :param role: what is being asked for.
        :returns: the cell's value for that role, or ``None``.
        """
        if not index.isValid():
            return None
        row = self.__rows[index.row()]
        if role == FilesTableModel.ROW_ROLE:
            return row
        if role == FilesTableModel.PROGRESS_ROLE:
            return self.__row_progress(row)
        return self.__text_role(row, index.column(), role)

    def __text_role(self, row: FileRow, column: int, role: int) -> Any:
        """What one cell says for the roles that draw or sort it.

        :param row: the cell's row.
        :param column: its column.
        :param role: what is being asked for.
        :returns: the display text, the sort key or the tooltip; ``None`` for any other role.
        """
        if role == Qt.ItemDataRole.DisplayRole:
            return FilesTableModel.__display(row, column)
        if role == FilesTableModel.SORT_ROLE:
            return FilesTableModel.__sort_key(row, column)
        if role == Qt.ItemDataRole.ToolTipRole:
            return self.__tooltip(row, column)
        return None

    def __row_progress(self, row: FileRow) -> RowProgress | None:
        """What one row ends with.

        :param row: the row.
        :returns: its percentage and checkbox, or ``None`` where watching has nothing to say of it.
        """
        progress = self.__progress
        if progress is None or row.is_parent:
            return None
        if row.is_directory:
            return progress.for_folder(row.path)
        return None if row.key is None else progress.for_video(row.key, missing=row.missing)

    @staticmethod
    def __display(row: FileRow, column: int) -> str:
        """One cell's drawn text.

        The checksum column draws **none**: its glyph is the delegate's, and a cell answering text here
        would size the column for words nobody sees.

        :param row: the row.
        :param column: which column.
        :returns: the text, ``""`` where there is nothing to draw.
        """
        if column == NAME_COLUMN:
            return row.name
        if column == KIND_COLUMN:
            return "" if row.is_parent else FilesTableModel.__kind_label(row)
        if column == SIZE_COLUMN:
            return SizeMeasurementEdit.format(row.size)
        if column == MODIFIED_COLUMN:
            if row.modified is None:
                return ""
            return datetime.fromtimestamp(row.modified).astimezone().strftime(DATE_FORMAT)
        return ""

    @staticmethod
    def __sort_key(row: FileRow, column: int) -> Any:
        """One cell's sort value.

        ``..`` sorts ahead of everything and every directory ahead of every file, whichever column is
        being sorted: a listing whose folders scattered through its files by size would stop being a
        way to walk a tree. Within a group, the name is compared naturally, so ``file-2`` precedes
        ``file-10``.

        :param row: the row.
        :param column: which column.
        :returns: the value to sort that column on.
        """
        group = 0 if row.is_parent else (1 if row.is_directory else 2)
        if column == KIND_COLUMN:
            return group, FilesTableModel.__kind_label(row), natural_sort_key(row.name)
        if column == CHECKSUM_COLUMN:
            return group, row.checksum_state.value, natural_sort_key(row.name)
        if column == SIZE_COLUMN:
            return group, row.size or 0, natural_sort_key(row.name)
        if column == MODIFIED_COLUMN:
            return group, row.modified or 0.0, natural_sort_key(row.name)
        return group, natural_sort_key(row.name)

    @staticmethod
    def __kind_label(row: FileRow) -> str:
        """What the Kind column says of a row.

        :param row: the row.
        :returns: its kind's phrase, or :data:`MISSING_KIND_LABEL` for a video whose file is gone.
        """
        return MISSING_KIND_LABEL if row.missing else KIND_LABELS[row.kind]

    def __tooltip(self, row: FileRow, column: int) -> str | None:
        """One cell's tooltip -- the glyphs' meanings, and the full path everywhere else, with what watching says of
        the row under the name (#316).

        :param row: the row.
        :param column: which column.
        :returns: the tooltip, or ``None`` where there is nothing worth saying.
        """
        if column == CHECKSUM_COLUMN:
            return checksum_tooltip_for(row.checksum_state, row.untrusted_location)
        progress = self.__row_progress(row) if column == NAME_COLUMN else None
        if progress is not None and progress.tooltip:
            return f"{row.path}\n{progress.tooltip}"
        return str(row.path)

    @override
    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        """The column titles.

        :param section: the column or row.
        :param orientation: which header.
        :param role: what is being asked for.
        :returns: the title, or ``None``.
        """
        if role != Qt.ItemDataRole.DisplayRole or orientation is not Qt.Orientation.Horizontal:
            return None
        return COLUMN_TITLES[section] if 0 <= section < COLUMN_COUNT else None


class FilesSortProxy(QSortFilterProxyModel):
    """Sorts the table (#266).

    A proxy rather than sorting in place, so a selection survives a sort -- the same reason
    :class:`~rehuco_agent.documents.checksum_rows.ChecksumSortProxy` is one.

    **It compares the keys itself** rather than leaving it to the sort role, which is where this differs
    from that proxy: the keys are tuples -- ``..``, then folders, then files, and the column's own value
    inside each group -- and a tuple handed through a ``QVariant`` is not something Qt knows how to
    order, so the base implementation silently fell back to comparing the drawn text and scattered the
    folders through the files. Comparing in Python is also what makes a natural-order name
    (``file-2`` before ``file-10``) and a numeric size sort correctly in one key.

    :param parent: optional Qt parent.
    """

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.setSortRole(FilesTableModel.SORT_ROLE)

    @override
    def lessThan(self, source_left: ModelIndex, source_right: ModelIndex) -> bool:  # noqa: N802  (Qt API name)
        """Order two rows by the sort keys the source model builds.

        **The grouping is never reversed.** Descending order flips the values *within* each group, but
        ``..`` stays at the top and the folders stay above the files -- a listing that put ``..`` at the
        bottom on a second header click would be a listing nobody can walk.

        :param source_left: the left row's source index.
        :param source_right: the right row's source index.
        :returns: whether the left row sorts first.
        """
        left = source_left.data(FilesTableModel.SORT_ROLE)
        right = source_right.data(FilesTableModel.SORT_ROLE)
        if not isinstance(left, tuple) or not isinstance(right, tuple):
            return bool(super().lessThan(source_left, source_right))
        if left[0] != right[0]:
            # the group leads the key, so a descending sort would otherwise invert it too
            return bool(left[0] < right[0]) is (self.sortOrder() is Qt.SortOrder.AscendingOrder)
        return bool(left[1:] < right[1:])
