"""A record copied to another folder and proven there, and the move made from it (#339,
[[mounts-and-storage#safe-move-rename]]).

**One verified copy, three uses.** A move to another disk or share is a verified copy, then the source removed only once
the copy verified; a borrow and a return reuse the copy as it is. So this module holds the pieces and no sequence of its
own: :class:`~rehuco_core.MoveRecordJob` runs them in order, and checks between them.

- :func:`check_move_source` -- the source's record exists and covers every content file, so a check of the copy against
  it means something;
- :meth:`VerifiedCopy.copy` -- every file the record carries, written to the target, **resumable per file**: a content
  file already there whose hash matches the record is not copied again, a partial one is copied whole (byte-level
  resume is #632's), and one this session already had whole is passed over unread (#764);
- :meth:`VerifiedCopy.verify_target` -- the copy checked against the record, **always**: the hard rule;
- :meth:`VerifiedCopy.reconcile` -- every file no checksum covers compared with its copy, byte for byte, and copied
  again where it changed: slow work, done off the GUI thread;
- :meth:`VerifiedCopy.detach_source` -- inside the rename barrier, its lock held, on the job's thread too (#635): the
  source checked to be as it was reconciled, by one listing, and its ``.rehu`` and ``.checksum`` removed, so it stops
  being a record;
- :func:`remove_leftovers` -- the rest of the source removed, off the GUI thread, what is read-only or sits in
  a read-only folder of the record's among it too (#711);
- :meth:`VerifiedCopy.remove_copy` -- what a canceled copy wrote, taken away again.

What one copy wrote is kept in a :class:`CopyJournal` its job saves, so a copy stopped by a quit picks up where it was,
and a cancel removes exactly what it wrote and nothing that was there before. The journal names each entry relative to
the folder the record lands in, so it still holds after the destination root is mapped somewhere else. What the copy
had whole in this session rides on it unsaved (:class:`~rehuco_core.copied_whole.CopiedWhole`).

**The source is followed through a rename.** The record and every file it carries are held as tracked locations
(:class:`~rehuco_core.ResourceLocation`), so a rename of the record while its copy runs moves the copy's reads with it.
"""

import filecmp
import logging
import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, override

from borco_core import remove_file, remove_folder

from .checksum_record import (
    CHECKSUM_FILES_KEY,
    checksum_record_path,
    load_checksum_record,
    parse_checksum_entry,
    rename_checksum_entries,
    update_checksum_record,
)
from .checksum_trust import ChecksumTrust
from .constants import CHECKSUM_RECORD_SUFFIX, EXCLUDED_FILE_PATTERNS, REHU_SUFFIX
from .content_digest import digest_content
from .content_reading import read_content_chunks
from .copied_whole import CopiedWhole, Signature, signature_of
from .move_left_behind import NO_TRASH, LeftBehind, Trash, holding, remove_if_empty, strangers
from .record_file_lock import is_lock_name
from .rehu_checksums import ChecksumCheckpoint, ChecksumProgress, ChecksumReport, verify_checksums
from .rehu_content_files import MAX_NAMED_UNREADABLE, enumerate_content_files
from .rehu_rename import RehuRenamer
from .rehumove_file import is_rehumove_name
from .relocation import Relocation
from .rename_coordination import RenameCoordinator, ResourceLocation
from .resource_scoping import is_directory_scoped

LOG: Final = logging.getLogger(__name__)

LAST_COPIED: Final = {CHECKSUM_RECORD_SUFFIX: 2, REHU_SUFFIX: 3}
"""The files a copy writes last, by suffix, after the content (0) and every other file (1): the ``.rehu`` is the very
last, so the copy is a record only once whole."""

JOURNAL_WRITTEN_KEY: Final = "written"
JOURNAL_MADE_KEY: Final = "made"
"""The keys a :class:`CopyJournal` writes itself down under."""


class VerifiedCopyError(OSError):
    """A verified copy refused to start, or its copy did not prove out -- the source untouched either way.

    An ``OSError``, like a rename's own failures, so a caller that reports every move failure alike catches it; its
    message is the sentence a reader acts on.
    """


class LinkInRecordError(VerifiedCopyError):
    """The record holds a symbolic link or a junction, which a copy neither follows nor carries: it is not moved.

    :param link: the link found.
    """

    def __init__(self, link: str) -> None:
        super().__init__(f"{link} is a link, and a record holding one is not moved to another disk or share.")


class SourceChangedError(VerifiedCopyError):
    """The source is not as it was reconciled -- a file changed, came or went since -- so it must be reconciled again
    before it is detached. Nothing was removed."""


def name_list(names: Iterable[str], *, separator: str = ", ") -> str:
    """Up to :data:`~rehuco_core.rehu_content_files.MAX_NAMED_UNREADABLE` names, and a count of the rest.

    :param names: the names, in the order to show them.
    :param separator: what goes between two of them; a list of sentences takes ``"; "``.
    :returns: for example ``a.zip, b.zip, c.zip (and 2 more)``.
    """
    names = list(names)
    named = separator.join(names[:MAX_NAMED_UNREADABLE])
    remaining = len(names) - MAX_NAMED_UNREADABLE
    return named if remaining <= 0 else f"{named} (and {remaining} more)"


def recorded_digests(rehu_path: Path) -> dict[str, tuple[str, str]]:
    """What ``rehu_path``'s checksum record holds a hash for.

    :param rehu_path: the resource's ``.rehu`` file.
    :returns: each recorded name with its algorithm and digest; an entry this build cannot read, or one with no hash,
        is left out.
    :raises FileNotFoundError: there is no record.
    :raises ChecksumRecordError: the record cannot be read as one.
    :raises OSError: the record file could not be read.
    """
    record = load_checksum_record(checksum_record_path(rehu_path))
    digests: dict[str, tuple[str, str]] = {}
    for raw in record[CHECKSUM_FILES_KEY]:
        entry = parse_checksum_entry(raw)
        if entry is not None and entry.algorithm is not None and entry.digest is not None:
            digests[entry.name] = (entry.algorithm, entry.digest)
    return digests


def check_move_source(
    rehu_path: Path, *, excluded_patterns: tuple[str, ...] = EXCLUDED_FILE_PATTERNS, create_if_missing: bool = False
) -> bool:
    """Say whether the record at ``rehu_path`` can be moved and proven, before anything is read or written (#339).

    A check after a copy or a rename can only prove the files match what the record claims, so the record has to claim
    every content file the move carries. A record that is missing, or misses files, is refused -- unless *Create
    missing checksum on verify* is on, in which case the source verify the caller runs next writes what is missing,
    from the source's own bytes.

    :param rehu_path: the resource's ``.rehu`` file.
    :param excluded_patterns: the globs deciding which files are content (:func:`~rehuco_core.enumerate_content_files`).
    :param create_if_missing: whether a missing record, or missing entries, may be made by the source verify.
    :returns: whether that verify has something to add -- ``True`` when the record is missing or misses a file, so the
        caller runs it even when the user's settings would skip it.
    :raises VerifiedCopyError: no record, or files the record does not cover, with creating them off.
    :raises ContentUnreachableError: part of the resource could not be listed.
    :raises ChecksumRecordError: the record cannot be read as one.
    :raises OSError: the record file could not be read.
    """
    try:
        recorded = recorded_digests(rehu_path)
    except FileNotFoundError:
        if create_if_missing:
            return True
        raise VerifiedCopyError(
            f'"{rehu_path.name}" has no checksum record to verify it against: generate its checksums first, or turn on '
            "Create missing checksum on verify."
        ) from None
    enumeration = enumerate_content_files(rehu_path, excluded_patterns)
    enumeration.require_complete()
    uncovered = [
        name
        for name in (path.relative_to(rehu_path.parent).as_posix() for path in enumeration.files)
        if name not in recorded
    ]
    if uncovered and not create_if_missing:
        raise VerifiedCopyError(
            f"The checksum record does not cover {name_list(uncovered)}, so the move could not be verified: verify "
            "the record's checksums first, or turn on Create missing checksum on verify."
        )
    return bool(uncovered)


@dataclass
class CopyJournal:
    """What one verified copy wrote, kept by its job so a stopped copy resumes and a canceled one can be undone.

    Each entry is spelled relative to the folder the record lands in, POSIX-separated -- ``..`` for a parent the copy
    had to make -- so the journal holds wherever that folder is mapped (:class:`VerifiedCopy` spells and reads them).

    :param written: every target file the copy wrote, whole or in part.
    :param made: every target folder the copy made, the topmost first.
    :param whole: what the copy had whole in this session (#764): never saved, so a restart reads the copy back.
    """

    written: list[str] = field(default_factory=list)
    made: list[str] = field(default_factory=list)
    whole: CopiedWhole = field(default_factory=CopiedWhole, compare=False, repr=False)

    def wrote(self, entry: str) -> None:
        """Note a file the copy is about to write.

        :param entry: the target file, as the journal spells it.
        """
        if entry not in self.written:
            self.written.append(entry)

    def to_state(self) -> dict[str, Any]:
        """This journal as JSON primitives.

        :returns: the state.
        """
        return {JOURNAL_WRITTEN_KEY: list(self.written), JOURNAL_MADE_KEY: list(self.made)}

    @classmethod
    def from_state(cls, state: Any) -> CopyJournal:
        """A journal from what :meth:`to_state` wrote.

        :param state: the saved value; anything but the shape written reads as an empty journal.
        :returns: the journal.
        :raises ValueError: a list holds something other than text.
        """
        if not isinstance(state, dict):
            return cls()
        written = state.get(JOURNAL_WRITTEN_KEY, [])
        made = state.get(JOURNAL_MADE_KEY, [])
        if not (isinstance(written, list) and isinstance(made, list)):
            raise ValueError("A saved copy journal is not two lists.")
        if not all(isinstance(path, str) for path in [*written, *made]):
            raise ValueError("A saved copy journal names something that is not a path.")
        return cls(list(written), list(made))


@dataclass(frozen=True, slots=True)
class CarriedFile:
    """One file a record carries, where it is and where its copy goes.

    :param location: the file, followed through any rename of its record.
    :param target: where its copy goes.
    :param content: the record-relative name it is checked under, or ``None`` for one no checksum covers -- the
        ``.rehu``, its ``.checksum``, a screenshot.
    """

    location: ResourceLocation
    target: Path
    content: str | None

    @property
    def source(self) -> Path:
        """The file, where it is now."""
        return self.location.path


@dataclass(frozen=True, slots=True)
class CarriedSet:
    """Everything a record carries: its files, and for a folder record the folders inside it.

    :param pairs: the record's own rename plan (:meth:`~rehuco_core.RehuRenamer.plan`), as it was listed: its folder,
        or its file set.
    :param folders: where the copy of each folder of a folder record goes, the record's own first, a parent before
        its children.
    :param files: each file, in the order a copy writes them -- content first, the ``.rehu`` last.
    """

    pairs: tuple[tuple[Path, Path], ...]
    folders: tuple[Path, ...]
    files: tuple[CarriedFile, ...]


@dataclass(frozen=True, slots=True)
class SourceListing:
    """A record's files and folders as one listing found them -- plain paths, which no rename rewrites.

    :param record: the record's ``.rehu`` file.
    :param files: every file the record carries, with what the listing said of it.
    :param folders: a folder record's folders, its own first, a parent before its children; none for a file record.
    :param pairs: the record's own entry and where its copy is: its folder, or each of its files.
    """

    record: Path
    files: dict[str, Signature]
    folders: tuple[str, ...]
    pairs: tuple[tuple[Path, Path], ...]


@dataclass(frozen=True, slots=True)
class CopyTally:
    """What one :meth:`VerifiedCopy.copy` did (#713).

    :param written: the files this run wrote, the record's own ``.checksum`` included.
    :param size: their size, in bytes.
    :param already: the content files found already at the target, written by an earlier run.
    """

    written: int
    size: int
    already: int


@dataclass(frozen=True, slots=True)
class Leftover:
    """One file or folder of a source that :func:`remove_leftovers` could not remove (#708).

    :param path: where it is.
    :param reason: what the system said.
    :param folder: whether it is a folder.
    """

    path: str
    reason: str
    folder: bool

    @override
    def __str__(self) -> str:
        """The item as a sentence names it: ``<path> (<reason>)``."""
        return f"{self.path} ({self.reason})"

    def within(self, folder: str) -> str:
        """The item's path as read from a folder holding it (#708).

        :param folder: the folder.
        :returns: the path from the folder down; the whole path when the item is not in it.
        """
        try:
            return str(Path(self.path).relative_to(folder))
        except ValueError:
            return self.path


@dataclass(frozen=True, slots=True)
class LeftoversRemoved:
    """What :func:`remove_leftovers` did (#713).

    :param files: the source's files that are gone: removed by it, or gone before it looked -- the ``.rehu`` the detach
        took, what an earlier pass removed -- so a pass run again still counts the whole original.
    :param folders: its folders that are gone, counted the same way.
    :param left: what could not be removed, an item each.
    """

    files: int
    folders: int
    left: list[Leftover]


def remove_leftovers(files: Iterable[str], folders: Iterable[str]) -> LeftoversRemoved:
    """Remove what is left of a source whose record was detached: its files, then its folders, the deepest first.

    A file already gone is no failure; a folder that still holds something -- a file that came since, a stale lock --
    stays, and is reported. A read-only file or folder is removed, and so is one in a read-only folder of the source's
    own (#711); one that still refuses -- held open by another program -- keeps its mode, and is reported. The folder
    holding the source's own folder is never changed.

    :param files: the source's files (:attr:`SourceListing.files`).
    :param folders: its folders, a parent before its children (:attr:`SourceListing.folders`).
    :returns: how many files and folders went, and what could not be removed -- nothing when the source is gone.
    """
    files, folders = list(files), list(folders)
    ours = {Path(folder) for folder in folders}
    left: list[Leftover] = []
    for path in files:
        try:
            remove_file(Path(path), missing_ok=True, parent_is_ours=Path(path).parent in ours)
        except OSError as error:
            left.append(Leftover(path, error.strerror or str(error), folder=False))
    kept_files = len(left)
    for path in reversed(folders):
        try:
            remove_folder(Path(path), parent_is_ours=Path(path).parent in ours)
        except FileNotFoundError:
            continue
        except OSError as error:
            left.append(Leftover(path, error.strerror or str(error), folder=True))
    for item in left:
        LOG.warning("Could not remove %s from the original after its copy verified.", item)
    return LeftoversRemoved(len(files) - kept_files, len(folders) - (len(left) - kept_files), left)


class VerifiedCopy:
    """One record copied into another folder under a name, and proven there ([[mounts-and-storage#safe-move-rename]]).

    Built per run and thrown away: what a run must keep between runs is in the :class:`CopyJournal` the caller hands
    each step. Reads go through the rename barrier, and the record is followed through a rename, so one that lands
    while the copy runs costs it a chunk and nothing else.

    :param source: the record's ``.rehu`` file, as it is now.
    :param into: the folder the record's own entry -- its folder, or its file set -- lands in.
    :param new_name: the record's name there: its folder's, or its files' stem.
    :param coordinator: the rename barrier the reads go through.
    :param excluded_patterns: the globs deciding which files are content.
    :param reserved: whether a folder record's own folder at the target is the move's reservation (#744), proven by
        its token: the copy writes into it, and never names it as made, since giving the reservation back removes it.
    """

    def __init__(  # pylint: disable=too-many-arguments
        self,
        source: Path,
        into: Path,
        new_name: str,
        *,
        coordinator: RenameCoordinator,
        excluded_patterns: tuple[str, ...] = EXCLUDED_FILE_PATTERNS,
        reserved: bool = False,
    ) -> None:
        self.__location: Final = coordinator.track(source)
        self.__into: Final = into
        self.__new_name: Final = new_name
        self.__coordinator: Final = coordinator
        self.__excluded_patterns: Final = excluded_patterns
        self.__reserved: Final = reserved and is_directory_scoped(source)

    @property
    def source(self) -> Path:
        """The record's ``.rehu`` file, where it is now."""
        return self.__location.path

    @property
    def target(self) -> Path:
        """Where the record's ``.rehu`` lands: inside the new folder for a folder record, renamed for a file one."""
        source = self.source
        if is_directory_scoped(source):
            return self.__into / self.__new_name / source.name
        return self.__into / (self.__new_name + source.suffix)

    def listing(self) -> SourceListing:
        """List the record's files and folders, with each file's size and date -- one listing per folder, and nothing
        read.

        :returns: the listing.
        :raises RenameRefusedError: the name is not a plain name, or a folder would land inside itself.
        :raises FileNotFoundError: the ``.rehu`` is not on disk.
        :raises LinkInRecordError: the record holds a symbolic link or a junction.
        :raises OSError: a folder of the record would not list.
        """
        source = self.source
        # a move's reservation is never carried (#744), even one left beside the record
        plan = RehuRenamer(source, self.__new_name, into=self.__into).plan()
        pairs = tuple((path, target) for path, target in plan if not is_rehumove_name(path.name))
        files: dict[str, Signature] = {}
        if not is_directory_scoped(source):
            for path, _ in pairs:
                if path.is_symlink():
                    raise LinkInRecordError(str(path))
                stat = path.stat()
                files[str(path)] = (stat.st_size, stat.st_mtime_ns)
            return SourceListing(source, files, (), pairs)
        (top, _), *_ = pairs
        folders = [str(top)]
        pending = [str(top)]
        while pending:
            with os.scandir(pending.pop()) as entries:
                for entry in sorted(entries, key=lambda entry: entry.name):
                    if entry.is_symlink() or entry.is_junction():
                        raise LinkInRecordError(entry.path)
                    if entry.is_dir():
                        folders.append(entry.path)
                        pending.append(entry.path)
                    elif not (is_lock_name(entry.name) or is_rehumove_name(entry.name)):
                        stat = entry.stat()
                        files[entry.path] = (stat.st_size, stat.st_mtime_ns)
        return SourceListing(source, files, tuple(folders), pairs)

    def carried(self, listing: SourceListing | None = None) -> CarriedSet:
        """Say what the record carries, each file followed through a rename from here on.

        :param listing: the listing to say it from; taken now when ``None``.
        :returns: the set.
        :raises RenameRefusedError: see :meth:`listing`.
        :raises FileNotFoundError: see :meth:`listing`.
        :raises OSError: see :meth:`listing`.
        """
        listing = self.listing() if listing is None else listing
        source = listing.record
        content = {
            str(path): path.relative_to(source.parent).as_posix()
            for path in enumerate_content_files(source, self.__excluded_patterns).files
        }
        if is_directory_scoped(source):
            (top, copy), *_ = listing.pairs
            targets = {path: copy.joinpath(*Path(path).relative_to(top).parts) for path in listing.files}
            folders = tuple(copy.joinpath(*Path(path).relative_to(top).parts) for path in listing.folders)
        else:
            targets = {str(path): target for path, target in listing.pairs}
            folders = ()
        files = [
            CarriedFile(self.__coordinator.track(Path(path)), targets[path], content.get(path))
            for path in listing.files
        ]
        return CarriedSet(listing.pairs, folders, tuple(sorted(files, key=self.__copy_order)))

    def copy(
        self,
        journal: CopyJournal,
        *,
        progress: ChecksumProgress | None = None,
        checkpoint: ChecksumCheckpoint | None = None,
        claim: Callable[[], None] | None = None,
        passed_over: Callable[[int], None] | None = None,
    ) -> CopyTally:
        """Write every carried file to the target, skipping a content file already there whose hash matches the record.

        **What a copy claims is in its journal before it is made** (#736): the folders it is about to make -- a folder
        record's own among them -- and each file of a file record, and ``claim`` is told then, so the caller can write
        the journal down first. A copy resumed from a journal written before a crash goes on in its own folder over
        the files it wrote since, naming each as it reaches it; :meth:`remove_copy` takes back only what is named.

        **A file this session already had whole is passed over unread** (#764): one it wrote, or read back and found
        whole, while the original and the copy still have the size and date they had then. The record's own
        ``.checksum`` is written again all the same. :meth:`verify_target` still reads every file.

        :param journal: what this copy has written so far, added to as it writes -- read back by a resumed copy and by
            :meth:`remove_copy`.
        :param progress: told how far the copy has got, in bytes.
        :param checkpoint: the caller's place to stop, called between chunks and never caught.
        :param claim: told each time the journal names something about to be made where nothing was the copy's yet.
        :param passed_over: told each time a file found at the target was read there, or passed over unread, before
            ``progress`` hears of it: its size when it is whole and not copied, else zero (#738).
        :returns: how many files this run wrote, their size, and how many an earlier run had written.
        :raises FileExistsError: the target's place holds something this copy did not write.
        :raises OSError: a file could not be read or written.
        """
        listing = self.listing()
        carried = self.carried(listing)
        self.__check_place_is_ours(carried, journal)
        recorded = self.__recorded()
        total = sum(size for size, _ in listing.files.values())
        done = [0]

        def count(size: int) -> None:
            """Count bytes copied or found already copied, and say so."""
            done[0] += size
            if progress is not None:
                progress(done[0], total)

        count(0)
        self.__make_folders(carried, journal, claim)
        already: list[int] = []
        for carried_file in carried.files:
            if self.__is_own_record(carried_file):
                self.__copy_record(carried, carried_file, journal, claim)
                count(carried_file.source.stat().st_size)
            elif self.__passed_over(carried_file, journal, passed_over) or self.__already_there(
                carried_file, journal, recorded, checkpoint, passed_over
            ):
                # named, so a cancel takes it back too: a crashed run may have written it unnamed (#736)
                journal.wrote(self.__entry(carried_file.target))
                already.append(carried_file.source.stat().st_size)
                count(already[-1])
            else:
                source = signature_of(carried_file.source)  # before its bytes are read, as copy_file's stat (#743)
                self.copy_file(carried_file, journal, on_chunk=count, checkpoint=checkpoint, claim=claim)
                journal.whole.saw(self.__entry(carried_file.target), source, signature_of(carried_file.target))
        return CopyTally(len(carried.files) - len(already), done[0] - sum(already), len(already))

    def verify_target(
        self,
        *,
        trust: ChecksumTrust | None,
        algorithm: str,
        progress: ChecksumProgress | None = None,
        checkpoint: ChecksumCheckpoint | None = None,
    ) -> ChecksumReport:
        """Check the copy against the record it carried, and refuse it unless every entry matched.

        Not a verify that adopts: a file at the target the record does not list is a failure here, not an addition,
        and a missing record is one too. A clean check registers the target as verified on this machine, which a
        copy otherwise is not (#357).

        :param trust: where this machine has verified which record.
        :param algorithm: what an adopted file would be recorded under -- none is adopted, but the run asks.
        :param progress: told how far the check has got, in bytes.
        :param checkpoint: the caller's place to stop, never caught.
        :returns: what the check established.
        :raises VerifiedCopyError: an entry did not match, was missing or unreadable, or a file was not listed.
        :raises OSError: the target could not be read.
        """
        report = verify_checksums(
            self.target,
            coordinator=self.__coordinator,
            algorithm=algorithm,
            create_if_missing=False,
            seed_legacy=False,
            excluded_patterns=self.__excluded_patterns,
            trust=trust,
            progress=progress,
            checkpoint=checkpoint,
        )
        failed = sorted(name for name, status in report.statuses.items() if status != "matched")
        failed.extend(report.unreadable)
        failed.extend(report.unreadable_directories)
        if failed or report.unnamed_malformed:
            raise VerifiedCopyError(
                f"The copy at {self.target.parent} did not match its checksum record ({name_list(failed)}); "
                "the original was kept."
            )
        return report

    def reconcile(
        self,
        journal: CopyJournal,
        verified: Iterable[str],
        compared: list[str] | None = None,
        claim: Callable[[], None] | None = None,
    ) -> SourceListing:
        """Bring the copy level with the source as it is now, once the copy verified -- the slow half of the move's
        last step, done off the GUI thread.

        The record is listed again. A file that is not content and differs from its copy, or is new, is copied again
        and compared, byte for byte; a content file the check did not cover stops the move with nothing removed. The
        record's own ``.checksum`` is not compared: the check has just stamped the copy's.

        :param journal: what the copy wrote; a file copied again here joins it.
        :param verified: the names the target check matched, as the copy's record spells them.
        :param compared: told the name of each file no checksum covers that was compared with its copy (#713).
        :param claim: told as :meth:`copy` tells it, before a folder or a file record's new file is made (#736).
        :returns: the listing the copy now matches -- taken before anything was compared, so a file changing meanwhile
            shows against it (:meth:`detach_source`).
        :raises VerifiedCopyError: a content file appeared that the check did not cover, or a file still differs from
            its copy after being copied again.
        :raises OSError: the source could not be listed, or a file not copied.
        """
        listing = self.listing()
        carried = self.carried(listing)
        checked = set(verified)
        late = [
            item.content
            for item in carried.files
            if item.content is not None and item.target.relative_to(self.target.parent).as_posix() not in checked
        ]
        if late:
            raise VerifiedCopyError(
                f"{name_list(late)} appeared in the original while it was being moved; the original was kept."
            )
        self.__make_folders(carried, journal, claim)
        for item in carried.files:
            if item.content is not None or self.__is_own_record(item):
                continue
            if compared is not None:
                compared.append(item.source.name)
            if not self.__same(item):
                self.copy_file(item, journal, claim=claim)
                if not self.__same(item):
                    raise VerifiedCopyError(f'"{item.source.name}" changed while being moved; the original was kept.')
        return listing

    def detach_source(self, reconciled: SourceListing) -> Relocation:
        """Make the source stop being a record, now that its copy is level with it -- the quick half of the move's last
        step, run inside the rename barrier.

        The source is listed once more, and must be exactly as it was reconciled: the same files, each of the same
        size and date. Then its ``.rehu`` goes, and its ``.checksum``; the rest is :func:`remove_leftovers`'.

        :param reconciled: what :meth:`reconcile` answered.
        :returns: what moved, for the barrier to tell everyone holding a path.
        :raises SourceChangedError: the source is not as it was reconciled; nothing was removed.
        :raises OSError: the source could not be listed, or its ``.rehu`` not removed -- it is then still whole.
        """
        self.check_unchanged(reconciled)
        return self.remove_record(reconciled)

    def check_unchanged(self, reconciled: SourceListing) -> None:
        """List the source once more, and refuse it unless it is exactly as it was reconciled: the same files, each of
        the same size and date.

        :param reconciled: what :meth:`reconcile` answered.
        :raises SourceChangedError: the source is not as it was reconciled.
        :raises OSError: the source could not be listed.
        """
        now = self.listing()
        if (now.record, now.files, now.folders) != (reconciled.record, reconciled.files, reconciled.folders):
            raise SourceChangedError("The record changed while being moved.")

    @staticmethod
    def remove_record(reconciled: SourceListing) -> Relocation:
        """Make the source stop being a record: its ``.rehu`` goes, then its ``.checksum``.

        :param reconciled: what :meth:`reconcile` answered, checked unchanged (:meth:`check_unchanged`).
        :returns: what moved -- the listing's pairs, to where the copy is.
        :raises OSError: its ``.rehu`` could not be removed -- it is then still whole.
        """
        ours = reconciled.record.parent in {Path(folder) for folder in reconciled.folders}
        remove_file(reconciled.record, parent_is_ours=ours)
        try:
            remove_file(checksum_record_path(reconciled.record), missing_ok=True, parent_is_ours=ours)
        except OSError:
            LOG.warning("Could not remove the checksum record of %s yet.", reconciled.record, exc_info=True)
        return Relocation(reconciled.pairs)

    def name_there(self, journal: CopyJournal) -> None:
        """Name in the journal what is at the target under a name the record carries and the journal does not know: a
        file a crashed run wrote after the journal was last written down (#736). A name the record does not carry is
        someone else's.

        :param journal: what the copy wrote and made; gains them.
        :raises RenameRefusedError: see :meth:`listing`.
        :raises OSError: see :meth:`listing`.
        """
        carried = self.carried()
        for item in carried.files:
            if item.target.exists():
                journal.wrote(self.__entry(item.target))
        for folder in carried.folders:
            entry = self.__entry(folder)
            own = self.__reserved and entry == self.__new_name
            if not own and entry not in journal.made and folder.exists():
                journal.made.append(entry)

    def holds_strangers(self, trash: Trash) -> bool:
        """Whether a folder record's own folder holds anything but its ``.rehumove`` and trash, or a file record's,
        staged in a folder of its own, does.

        :param trash: the files that keep no folder.
        :returns: whether something is there.
        """
        source = self.source
        return bool(strangers(self.__into / self.__new_name if is_directory_scoped(source) else self.__into, trash))

    def remove_copy(
        self, journal: CopyJournal, absent: list[str] | None = None, trash: Trash = NO_TRASH
    ) -> list[LeftBehind]:
        """Take away what a copy wrote and made -- a canceled copy's undo, the source untouched.

        A copy writes its files afresh and makes its folders, so none carries the source's read-only mode or
        attribute; one made read-only since is removed all the same, as the source's leftovers are
        (:func:`remove_leftovers`), the folders the copy made being its own.

        **Only what the journal names is taken** (#736): a file a crashed run wrote after the journal was last written
        down is left, and so is the folder holding it, said in what could not be removed -- nothing proves it is this
        copy's rather than something that landed in a folder of the same name since. A resumed copy names such a file
        as it goes over it (:meth:`copy`), so one taken back after it ran again leaves nothing.

        :param journal: what the copy wrote and made.
        :param absent: told each file and folder the journal names that was not there -- named before a crash,
            never made (#736) -- so a caller counting what was taken back does not count it.
        :param trash: the files that keep no folder the copy made.
        :returns: what stayed: an item the system would not remove, or a folder holding something not the copy's.
        """
        made_here = {self.__place(made) for made in journal.made}
        if self.__reserved:
            made_here.add(self.__into / self.__new_name)
        left: list[LeftBehind] = []
        told: set[Path] = set()
        for written in reversed(journal.written):
            path = self.__place(written)
            if absent is not None and not path.exists():
                absent.append(written)
            try:
                remove_file(path, missing_ok=True, parent_is_ours=path.parent in made_here)
            except OSError as error:
                left.append(LeftBehind.failed(path, error))
                told.add(path)
        for made in reversed(journal.made):
            path = self.__place(made)
            if absent is not None and not path.exists():
                absent.append(made)
            try:
                gone = remove_if_empty(path, trash, parent_is_ours=path.parent in made_here)
            except OSError as error:
                left.append(LeftBehind.failed(path, error))
            else:
                if gone:
                    continue
                # one left only for what was said of already is not said again
                if names := [name for name in strangers(path, trash) if path / name not in told]:
                    left.append(holding(path, names))
            told.add(path)
        return left

    def copy_file(
        self,
        item: CarriedFile,
        journal: CopyJournal,
        *,
        on_chunk: Callable[[int], None] | None = None,
        checkpoint: ChecksumCheckpoint | None = None,
        claim: Callable[[], None] | None = None,
    ) -> None:
        """Copy one file whole, keeping its modification time, its bytes flushed to the target's disk.

        :param item: the file.
        :param journal: noted before the first byte is written.
        :param on_chunk: told how many bytes each chunk held.
        :param checkpoint: called before the first chunk and after each, never caught.
        :param claim: told once the journal names the file, before its first byte, when it is new there and is a file
            record's (:meth:`copy`).
        :raises OSError: the file could not be read or written.
        """
        if checkpoint is not None:
            checkpoint()
        self.__note(journal, item.target, claim)
        # before its bytes are read, so a file edited meanwhile does not give its copy the date of the edit (#743)
        stat = item.source.stat()
        chunks = read_content_chunks(item.location, self.__coordinator)
        try:
            with item.target.open("wb") as target:
                for chunk in chunks:
                    target.write(chunk)
                    if on_chunk is not None:
                        on_chunk(len(chunk))
                    if checkpoint is not None:
                        checkpoint()
                target.flush()
                os.fsync(target.fileno())
        finally:
            chunks.close()
        os.utime(item.target, ns=(stat.st_atime_ns, stat.st_mtime_ns))

    def __is_own_record(self, item: CarriedFile) -> bool:
        """Whether ``item`` is the record's own ``.checksum`` -- not a nested record's.

        :param item: a carried file.
        :returns: whether it is the checksum record beside the record's ``.rehu``.
        """
        return str(item.source) == str(checksum_record_path(self.source))

    def __copy_record(
        self, carried: CarriedSet, item: CarriedFile, journal: CopyJournal, claim: Callable[[], None] | None
    ) -> None:
        """Write the record's ``.checksum`` at the target, a file record's entries renamed with its files.

        :param carried: the record's set, whose pairs say what each file is called at the target.
        :param item: the ``.checksum``.
        :param journal: noted before the record is written.
        :param claim: see :meth:`copy_file`.
        :raises ChecksumRecordError: the record cannot be read as one.
        :raises OSError: it could not be read or written.
        """
        names = {} if is_directory_scoped(self.source) else {s.name: d.name for s, d in carried.pairs}
        record = load_checksum_record(item.source)
        self.__note(journal, item.target, claim)
        update_checksum_record(item.target, lambda _: rename_checksum_entries(record, names) or record)

    def __note(self, journal: CopyJournal, target: Path, claim: Callable[[], None] | None) -> None:
        """Name a file in the journal before it is written, and tell ``claim`` when that is new for a file record, whose
        files are its own entry (#736); a folder record's own folder is claimed instead, its files named as written.

        :param journal: what the copy wrote and made.
        :param target: the file about to be written.
        :param claim: told as above; ``None`` tells nobody.
        """
        entry = self.__entry(target)
        new = entry not in journal.written
        journal.wrote(entry)
        if new and claim is not None and not is_directory_scoped(self.source):
            try:
                claim()
            except BaseException:
                journal.written.remove(entry)  # not written down, so not written: the journal names nothing unmade
                raise

    def __recorded(self) -> dict[str, tuple[str, str]]:
        """The source record's hashes, or none when it has no record yet -- nothing is then skipped."""
        try:
            return recorded_digests(self.source)
        except FileNotFoundError:
            return {}

    def __passed_over(self, item: CarriedFile, journal: CopyJournal, passed_over: Callable[[int], None] | None) -> bool:
        """Whether a file this session already had whole still is, so its copy is passed over unread (#764).

        :param item: the file.
        :param journal: what the copy had whole.
        :param passed_over: told its size when it is, as :meth:`copy` says.
        :returns: whether the original and the copy still have the size and date they had then.
        """
        if not journal.whole.holds(self.__entry(item.target), item.source, item.target):
            return False
        if passed_over is not None:
            passed_over(item.source.stat().st_size)
        return True

    def __already_there(
        self,
        item: CarriedFile,
        journal: CopyJournal,
        recorded: dict[str, tuple[str, str]],
        checkpoint: ChecksumCheckpoint | None,
        passed_over: Callable[[int], None] | None,
    ) -> bool:
        """Whether a content file's copy is already at the target, whole: its hash is the one the record holds. One
        found whole is noted in the journal as this session's (#764), with both ends as they were before the read, and
        **is given the original's date when it has another**: a copy stopped after a file's last chunk, before its date
        was set, left it whole and dated as written.

        :param item: the file.
        :param journal: what the copy had whole.
        :param recorded: the record's hashes.
        :param checkpoint: called between chunks of the hash.
        :param passed_over: told once the file was read, as :meth:`copy` says.
        :returns: ``False`` for a file that is not content, not recorded, or not at the target.
        """
        entry = None if item.content is None else recorded.get(item.content)
        if entry is None or not item.target.is_file():
            return False
        algorithm, digest = entry
        stat = item.source.stat()
        source, target = (stat.st_size, stat.st_mtime_ns), signature_of(item.target)
        location = self.__coordinator.track(item.target)
        whole = digest_content(location, (algorithm,), self.__coordinator, checkpoint=checkpoint)[0] == digest
        if passed_over is not None:
            passed_over(source[0] if whole else 0)
        if whole:  # a copy changed during the read no longer has the size and date noted, so is read again
            if target[1] != stat.st_mtime_ns and signature_of(item.target) == target:
                os.utime(item.target, ns=(stat.st_atime_ns, stat.st_mtime_ns))
                target = signature_of(item.target)
            journal.whole.saw(self.__entry(item.target), source, target)
        return whole

    def __check_place_is_ours(self, carried: CarriedSet, journal: CopyJournal) -> None:
        """Refuse a target place that holds anything a run of this copy did not put there.

        :param carried: the record's set.
        :param journal: what this copy wrote and made.
        :raises FileExistsError: the record's own entry is at the target, and this copy never wrote or made it -- a
            folder record's reserved folder aside (#744).
        """
        ours = set(journal.written) | set(journal.made)
        if self.__reserved:
            ours.add(self.__new_name)
        for _, target in carried.pairs:
            if target.exists() and self.__entry(target) not in ours:
                raise FileExistsError(f'"{target.name}" already exists in {target.parent}.')

    def __make_folders(
        self, carried: CarriedSet, journal: CopyJournal, claim: Callable[[], None] | None = None
    ) -> None:
        """Make the target's folders: the missing parents of the record's own entry, and a folder record's own tree.

        Every folder about to be made joins the journal first, and ``claim`` is told once before any is made, when the
        journal gained one (#736). **The journal keeps only what this copy made**: a folder found made by someone else
        in between leaves it -- the record's own refuses the copy, as one there before it would -- and a folder that
        could not be made leaves it too, so a start that made nothing holds no copy and reads its buckets again (#681).

        :param carried: the record's set.
        :param journal: each folder to make joins it, the topmost first.
        :param claim: told as above; ``None`` tells nobody.
        :raises FileExistsError: the record's own folder was made by someone else meanwhile.
        :raises OSError: a folder could not be made.
        """
        (_, own), *_ = carried.pairs
        missing: list[Path] = []
        folder = own.parent
        while not folder.exists() and folder != folder.parent:
            missing.append(folder)
            folder = folder.parent
        making = [path for path in [*reversed(missing), *carried.folders] if not path.exists()]
        new = [entry for path in making if (entry := self.__entry(path)) not in journal.made]
        journal.made.extend(new)
        unmade = [self.__entry(path) for path in making]
        try:
            if new and claim is not None:
                claim()
            for path in making:
                try:
                    path.mkdir()
                except FileExistsError:
                    if path == own:
                        raise FileExistsError(f'"{own.name}" already exists in {own.parent}.') from None
                    continue  # a parent another move made meanwhile: there, and not this copy's to take back
                unmade.remove(self.__entry(path))
        finally:
            journal.made[:] = [entry for entry in journal.made if entry not in unmade]

    def __entry(self, path: Path) -> str:
        """A target path as the journal spells it: relative to the folder the record lands in.

        :param path: a file or folder the copy wrote or made.
        :returns: the entry.
        """
        return Path(os.path.relpath(path, self.__into)).as_posix()

    def __place(self, entry: str) -> Path:
        """Where a journal entry is, under the folder the record lands in as it is mapped now.

        :param entry: the entry, as :meth:`__entry` spelled it.
        :returns: the path.
        """
        return Path(os.path.normpath(self.__into / entry))

    @staticmethod
    def __same(item: CarriedFile) -> bool:
        """Whether a file that is not content has a copy with the same bytes.

        :param item: the file.
        :returns: ``False`` too when the copy is not there.
        """
        return item.target.is_file() and filecmp.cmp(item.source, item.target, shallow=False)

    @staticmethod
    def __copy_order(item: CarriedFile) -> tuple[int, str]:
        """Content first, then other files, then the ``.checksum``, then the ``.rehu``: the copy is a record only once
        whole."""
        if item.content is not None:
            return 0, str(item.source)
        return LAST_COPIED.get(item.source.suffix.lower(), 1), str(item.source)
