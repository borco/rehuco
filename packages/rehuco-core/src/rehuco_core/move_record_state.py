"""How a record's move is written down in the saved queue (#339): the keys of its state, how its source and a
root's id are spelled in it, and a saved move read and checked before any of it is taken.

Split from :mod:`~rehuco_core.move_record_job`, whose module is at pylint's line cap (#719). Only that job writes these
keys and reads them back.
"""

from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Final
from uuid import UUID

from .checksum_algorithms import CHECKSUM_ALGORITHMS, DEFAULT_CHECKSUM_ALGORITHM
from .move_cleanup import MoveCleanup
from .move_pending import PendingStep
from .move_phases import MoveMode, MovePhase
from .prefix_buckets import BucketChain, restored_buckets
from .verified_copy import CopyJournal

STATE_SOURCE_ROOT_KEY: Final = "source_root"
STATE_SOURCE_KEY: Final = "source"
STATE_DESTINATION_ROOT_KEY: Final = "destination_root"
STATE_INTO_KEY: Final = "into"
STATE_NAME_KEY: Final = "name"
STATE_MODE_KEY: Final = "mode"
STATE_PHASE_KEY: Final = "phase"
STATE_JOURNAL_KEY: Final = "journal"
STATE_VERIFIED_KEY: Final = "verified"
STATE_CLEANUP_KEY: Final = "cleanup"
STATE_CHECK_SOURCE_KEY: Final = "check_source"
STATE_CHECK_RENAMED_KEY: Final = "check_renamed"
STATE_CREATE_IF_MISSING_KEY: Final = "create_if_missing"
STATE_REMOVE_EMPTY_FOLDERS_KEY: Final = "remove_empty_folders"
STATE_ALGORITHM_KEY: Final = "algorithm"
STATE_EXCLUDED_PATTERNS_KEY: Final = "excluded_patterns"
STATE_BUCKETED_KEY: Final = "bucketed"
STATE_CHAINS_KEY: Final = "bucket_chains"
STATE_ORIGIN_KEY: Final = "origin"
STATE_LEFTOVER_KEY: Final = "leftover"
STATE_PENDING_KEY: Final = "pending"
"""The keys this job writes itself down under; read back by it and by nothing else.

The source is its root's id and the path under it, or with no root the absolute path; the destination is always a root
and a path under it. The settings are captured, so a restored job is the job that was queued. Where the record was once
it left, and what of the original its cleanup could not remove, are absolute paths, as the cleanup's are (#712). The
pending step is the one the move said it was about to take (:class:`~rehuco_core.PendingStep`, #736)."""


def saved_root_id(value: Any, what: str) -> UUID | None:
    """A root's id as a saved move holds it.

    :param value: the saved value.
    :param what: which root it is, for the error.
    :returns: the id, or ``None`` when none was saved.
    :raises ValueError: something other than an id was saved.
    """
    if value is None:
        return None
    try:
        return UUID(str(value))
    except ValueError as error:
        raise ValueError(f"A saved move's {what} is not an id: {value!r}") from error


def saved_source(
    path: Path | None, root_id: UUID | None, root: Path | None, unresolved: PurePosixPath | None
) -> dict[str, Any]:
    """The source end as a move writes it down: its root and the path under it when it has a mapped root holding it,
    else the path.

    :param path: the record's ``.rehu`` as it is now; ``None`` for a move that cannot name it.
    :param root_id: the root the record is under, or ``None`` for none.
    :param root: that root's folder, or ``None`` when this machine does not map it.
    :param unresolved: the path under a root this machine does not map, as the state it was restored from spelled it.
    :returns: the state's source keys.
    """
    if root_id is not None and path is None and unresolved is not None:
        return {STATE_SOURCE_ROOT_KEY: str(root_id), STATE_SOURCE_KEY: unresolved.as_posix()}
    if path is not None and root is not None and path.is_relative_to(root):
        relative = PurePosixPath(*path.relative_to(root).parts)
        return {STATE_SOURCE_ROOT_KEY: str(root_id), STATE_SOURCE_KEY: relative.as_posix()}
    return {STATE_SOURCE_ROOT_KEY: None, STATE_SOURCE_KEY: "" if path is None else str(path)}


@dataclass(frozen=True, slots=True)
# a saved move's members are the move job's own, one for one: grouping them here would not group them there
# pylint: disable-next=too-many-instance-attributes
class SavedMove:
    """A saved move but for its source, read and checked whole before the job takes any of it (#736 moved it here).

    :param destination_root: the root it moves to.
    :param into: the folder its own entry lands in, under that root.
    :param name: its name there.
    :param algorithm: what an entry the source verify adds is recorded under.
    :param verified: the names the target check matched.
    :param cleanup: what is left of the original to remove, for a move in its cleanup phase.
    :param pending: the step it said it was about to take, when a crash may have fallen on either side of it.
    :param leftover: the cleanup that could not remove everything.
    :param origin: where the record was, once it left there.
    :param mode: a rename or a copy.
    :param phase: where the move is.
    :param journal: what a copy wrote and made.
    :param check_source: whether a copy verifies the original first.
    :param check_renamed: whether a rename verifies before and after.
    :param create_if_missing: whether a missing record or missing entries may be made by the source verify.
    :param remove_empty_folders: whether the folders the record left are removed while empty.
    :param excluded_patterns: the globs deciding which files are content; ``None`` for a state that names none.
    :param bucketed: the bucketed levels not yet read off the disk.
    :param chains: the buckets the place went into.
    """

    destination_root: UUID
    into: PurePosixPath
    name: str
    algorithm: str
    verified: tuple[str, ...]
    cleanup: MoveCleanup | None
    pending: PendingStep | None
    leftover: MoveCleanup | None
    origin: Path | None
    mode: MoveMode
    phase: MovePhase
    journal: CopyJournal
    check_source: bool
    check_renamed: bool
    create_if_missing: bool
    remove_empty_folders: bool
    excluded_patterns: tuple[str, ...] | None
    bucketed: tuple[int, ...]
    chains: tuple[BucketChain, ...]

    @classmethod
    def read(cls, state: dict[str, Any]) -> SavedMove:
        """Read a saved move's place, choices and progress, refusing a state that does not describe one.

        :param state: whatever :meth:`~rehuco_core.MoveRecordJob.capture_state` wrote.
        :returns: the parts read.
        :raises ValueError: the state does not describe a move.
        """
        destination_root = saved_root_id(state.get(STATE_DESTINATION_ROOT_KEY), "destination root")
        if destination_root is None:
            raise ValueError("A saved move names no destination root.")
        name = state.get(STATE_NAME_KEY)
        into = state.get(STATE_INTO_KEY)
        if not isinstance(name, str) or not name or not isinstance(into, str):
            raise ValueError("A saved move names no place to move to.")
        algorithm = state.get(STATE_ALGORITHM_KEY, DEFAULT_CHECKSUM_ALGORITHM)
        if algorithm not in CHECKSUM_ALGORITHMS:
            raise ValueError(f"A saved move names an unknown algorithm: {algorithm!r}")
        verified = state.get(STATE_VERIFIED_KEY, [])
        if not (isinstance(verified, list) and all(isinstance(entry, str) for entry in verified)):
            raise ValueError("A saved move's verified files are not a list of names.")
        cleanup = MoveCleanup.from_state(state.get(STATE_CLEANUP_KEY))
        if (cleanup is None) is (state.get(STATE_PHASE_KEY) == MovePhase.CLEANUP.value):
            raise ValueError("A saved move's cleanup does not go with its phase.")
        origin, excluded = state.get(STATE_ORIGIN_KEY), state.get(STATE_EXCLUDED_PATTERNS_KEY)
        if not (isinstance(excluded, list) and all(isinstance(pattern, str) for pattern in excluded)):
            excluded = None
        bucketed, chains = restored_buckets(state.get(STATE_BUCKETED_KEY, []), state.get(STATE_CHAINS_KEY, []))
        return cls(
            destination_root,
            PurePosixPath(into),
            name,
            algorithm,
            tuple(verified),
            cleanup,
            pending=PendingStep.from_state(state.get(STATE_PENDING_KEY)),
            leftover=MoveCleanup.from_state(state.get(STATE_LEFTOVER_KEY)),
            origin=Path(origin) if isinstance(origin, str) and origin else None,
            mode=MoveMode(state.get(STATE_MODE_KEY, MoveMode.COPY.value)),
            phase=MovePhase(state.get(STATE_PHASE_KEY, MovePhase.SOURCE.value)),
            journal=CopyJournal.from_state(state.get(STATE_JOURNAL_KEY)),
            check_source=bool(state.get(STATE_CHECK_SOURCE_KEY, True)),
            check_renamed=bool(state.get(STATE_CHECK_RENAMED_KEY, False)),
            create_if_missing=bool(state.get(STATE_CREATE_IF_MISSING_KEY, False)),
            remove_empty_folders=bool(state.get(STATE_REMOVE_EMPTY_FOLDERS_KEY, False)),
            excluded_patterns=None if excluded is None else tuple(excluded),
            bucketed=bucketed,
            chains=chains,
        )
