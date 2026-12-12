"""Where a move lands among prefix buckets, and the split it settles once it is there
([[mounts-and-storage#buckets]], #680).

**A move to a bucketed place** reads its buckets off the disk, and a place that leads into a folder split where its
layout has no buckets pauses the move until a balance joins it (#681). Once the record is there, a *split* phase
settles each bucketed level the place went into: a folder it crowded past the limit splits
(:class:`~rehuco_core.BucketSplitter`), every record and folder that moves going through the rename barrier. The limit
is the host's, asked then. A split stopped anywhere is finished by settling again, from the disk alone; a cancel then
takes nothing back, since every record is whole wherever it is.

Split from :mod:`~rehuco_core.move_record_job`, whose module is at pylint's line cap (#744).
"""

import logging
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Final

from .prefix_buckets import BucketChain, BucketSplitter, resolve_buckets, ungoverned_reason, unresolve_buckets
from .record_bucket_mover import RecordBucketMover
from .record_file_lock import RecordLockedError
from .record_move_host import BUCKETS_GUARD, RecordMoveHost
from .rename_coordination import RenameCoordinator, RenameYieldTimeout
from .tasks import JobPaused, JobWaiting
from .temporary_folders import PassedOverFolders

LOG: Final = logging.getLogger(__name__)

LOCK_HELD_RETRY: Final = 5.0
"""How long a move waits before looking again at a record another process holds the lock of, in seconds."""

READERS_BUSY_RETRY: Final = 2.0
"""How long a move waits before asking again the readers that did not let go of its record in time, in seconds."""


def resolved_place(
    root: Path, into: PurePosixPath, name: str, bucketed: tuple[int, ...], chains: tuple[BucketChain, ...]
) -> tuple[PurePosixPath, tuple[BucketChain, ...]]:
    """Read a bucketed place's buckets off the disk, **with** :data:`~rehuco_core.BUCKETS_GUARD` **held by the
    caller**: buckets read before (``chains``) are undone first, so a place a split or a join moved since is found again
    from its name and the folders there are.

    :param root: the destination root's folder.
    :param into: the folder the entry lands in, its buckets included when ``chains`` names them.
    :param name: the entry's name there.
    :param bucketed: the levels of ``into / name`` still to be read off the disk.
    :param chains: the buckets read before, the innermost first; none for a place never read.
    :returns: the folder the entry lands in, its buckets included, and the buckets it went into.
    :raises JobPaused: the place leads into a folder split where its layout has no buckets.
    :raises OSError: a folder of the place could not be read.
    """
    if chains:
        place, bucketed = unresolve_buckets(into / name, chains)
        into = place.parent
    resolved = resolve_buckets(root, into / name, bucketed)
    if resolved.ungoverned is not None:
        raise JobPaused(ungoverned_reason(resolved.ungoverned))
    return resolved.relative.parent, resolved.chains


def move_splitter(
    host: RecordMoveHost,
    root: Path,
    temporary: str | None,
    coordinator: RenameCoordinator,
    checkpoint: Callable[[], None],
) -> BucketSplitter:
    """The splitter a move's split phase settles its levels with, the limit asked of the host now.

    :param host: what the app lends the move.
    :param root: the destination root's folder.
    :param temporary: the root's temporary folder's name, which a split never moves (#735); ``None`` for none.
    :param coordinator: the rename barrier every record and folder moves through.
    :param checkpoint: called before each move.
    :returns: the splitter.
    """
    mover = RecordBucketMover(coordinator, checkpoint)
    return BucketSplitter(
        host.split_limit(), mover, checkpoint, PassedOverFolders.at(root, temporary), exclusively=lambda: BUCKETS_GUARD
    )


def settle_chain(
    root: Path, chain: BucketChain, splitter: BucketSplitter, answers: Callable[[], bool], label: str
) -> None:
    """Settle one bucketed level a place went into. A level whose layout folder is gone from a root that answers was
    moved by another move's split while this one waited: it is left to the next record that arrives there.

    :param root: the destination root's folder.
    :param chain: the level.
    :param splitter: what settles it.
    :param answers: whether the destination answers, asked only when the folder is not there.
    :param label: the move's name, for the log.
    :raises JobWaiting: a record to move is locked by a write elsewhere, or a reader did not let go in time.
    """
    folder = root.joinpath(*chain.folder.parts)
    try:
        if folder.is_dir() or not answers():
            splitter.settle(folder, chain.chain)
        else:
            LOG.info("%s: %s is no longer there, so its buckets were not settled.", label, folder)
    except RecordLockedError as error:
        raise JobWaiting(str(error), LOCK_HELD_RETRY) from error
    except RenameYieldTimeout as error:
        raise JobWaiting(str(error), READERS_BUSY_RETRY) from error
