"""What the app lends a record's move (#339): where this machine finds a root and whether a save of the record is still
on its way -- and what it lends a rebalance of a root's buckets besides (#681). Every step of a move runs on its job's
own thread (#635); a host answers from there.

The app installs its host at startup (:data:`DEFAULT_RECORD_MOVE_HOST`). Split from :mod:`~rehuco_core.move_record_job`,
whose jobs ask it.
"""

import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Final, Protocol
from uuid import UUID

from .prefix_buckets import DEFAULT_SPLIT_LIMIT
from .rehuroot_file import RehurootFile
from .replacement_rule import ReplacementRule

BUCKETS_GUARD: Final = threading.RLock()
"""Held by a move while it reads its buckets and says which it read, and by a rebalance while it asks for such a move
and takes one step (#681): neither can come between the other's two halves, so no record lands in a bucket a join is
removing. A split holds it over each folder it splits, from its listing to its last move, so a move reserving its place
meanwhile (#744) never lands beside the buckets of a folder already listed. Reentrant: a rebalance's step is taken
inside its split's hold. Never taken on the GUI thread, which a step held under it may wait on for a video player to
let go (:meth:`~rehuco_core.RenameCoordinator.add_before_rename_listener`)."""

SOURCE_UNMAPPED_REASON: Final = "The record's root is not mapped on this machine."
REPLACED_REASON: Final = "Another place was chosen for this record."
"""Why a move another took the place of does not start (#743)."""

DESTINATION_UNMAPPED_REASON: Final = "The root this record moves to is not mapped on this machine."
"""What a move says when :meth:`RecordMoveHost.root_folder` maps no folder to one of its roots: the check before a
start, and a run whose root went from the mappings after it, which fails as the move's own refusal (#719)."""


class RecordMoveHost(Protocol):
    """What the app lends a move: this machine's roots and its saves, asked from the move's own thread."""

    def root_folder(self, root_id: UUID) -> Path | None:
        """Where this machine finds a root.

        :param root_id: the root.
        :returns: its folder, or ``None`` when this machine does not map it.
        """

    def temporary_folder(self, root_id: UUID) -> str | None:
        """The name of a root's temporary folder, which a split or a join never moves (#735) -- asked when a move
        settles its buckets or a rebalance starts, never captured, since the Roots view may rename it meanwhile.

        :param root_id: the root.
        :returns: the name: the root's file's, or the default (:data:`~rehuco_core.DEFAULT_TEMPORARY_FOLDER_NAMING`) for
            a root whose file names none or is not at hand -- every root has one; ``None`` only when none can be
            known at all.
        """

    def root_file(self, root_id: UUID) -> Path | None:
        """The ``.rehuroot`` of a root, which a copy reads its temporary folder's name from, and writes it into when it
        names none (#739).

        :param root_id: the root.
        :returns: the file, or ``None`` for a root the open catalog does not list.
        """

    def root_file_written(self, root: RehurootFile) -> None:
        """Hear that a copy wrote its root's ``.rehuroot`` (#739), from the copy's own thread, so whoever holds the file
        open takes it as it is now.

        :param root: the file, as written; the copy does not touch it again.
        """

    def save_pending(self, rehu_path: Path) -> bool:  # pyright: ignore[reportReturnType]
        """Whether a save of a record has not landed yet -- a move removing the original waits for it. Asked from the
        move's own thread, just before its last step.

        A save queued after the asking is no harm: a save writes inside the rename barrier, so one made while the step
        runs waits for it and then writes where the record went; one that wrote before the step is seen by the step's
        own listing of the original.

        :param rehu_path: the record's ``.rehu`` file.
        :returns: whether one has not landed -- queued, running, waiting, paused or failed.
        """

    def split_limit(self) -> int:  # pyright: ignore[reportReturnType]
        """How many entries a folder of a bucketed layout holds before it splits, as the settings say now (#680) --
        asked when a move settles its buckets, never captured, since it may change while the move waits.

        :returns: the limit.
        """

    def location_rules(self) -> Sequence[ReplacementRule]:  # pyright: ignore[reportReturnType]
        """The Location Replacements, as the settings say now: what a layout's place is rendered with (#681).

        :returns: the rules, in table order.
        """

    def blocking_move(self, root_id: UUID) -> str | None:
        """The move whose files a rebalance of a root would take from under it (#681): one into a bucketed place of the
        root that has read its buckets and not ended, running, waiting or paused, or that stopped with part of its copy
        there; and one out of the root about to remove what is left of the original. Asked with :data:`BUCKETS_GUARD`
        held.

        :param root_id: the root.
        :returns: how its row names it; ``None`` when there is none.
        """


class RecordMoveHosting:
    """The process-wide :class:`RecordMoveHost`: the one the app installed, or a stand-in answering from this thread.

    Process-wide for the reason :data:`~rehuco_core.DEFAULT_RENAME_COORDINATOR` is: a move restored from a saved queue
    is built with no window to be handed anything.
    """

    def __init__(self) -> None:
        self.__host: RecordMoveHost | None = None

    def install(self, host: RecordMoveHost | None) -> None:
        """Lend moves the app's host, or take it back.

        :param host: the host; ``None`` to go back to the stand-in.
        """
        self.__host = host

    def root_folder(self, root_id: UUID) -> Path | None:
        """See :meth:`RecordMoveHost.root_folder`; with no host installed, no root is mapped.

        :param root_id: the root.
        :returns: its folder, or ``None``.
        """
        return None if self.__host is None else self.__host.root_folder(root_id)

    def temporary_folder(self, root_id: UUID) -> str | None:
        """See :meth:`RecordMoveHost.temporary_folder`; with no host installed, none is known.

        :param root_id: the root.
        :returns: the name, or ``None``.
        """
        return None if self.__host is None else self.__host.temporary_folder(root_id)

    def root_file(self, root_id: UUID) -> Path | None:
        """See :meth:`RecordMoveHost.root_file`; with no host installed, none is known.

        :param root_id: the root.
        :returns: the file, or ``None``.
        """
        return None if self.__host is None else self.__host.root_file(root_id)

    def root_file_written(self, root: RehurootFile) -> None:
        """See :meth:`RecordMoveHost.root_file_written`; with no host installed, nobody holds the file.

        :param root: the file, as written.
        """
        if self.__host is not None:
            self.__host.root_file_written(root)

    def save_pending(self, rehu_path: Path) -> bool:
        """See :meth:`RecordMoveHost.save_pending`; with no host installed, none is.

        :param rehu_path: the record's ``.rehu`` file.
        :returns: whether one is queued or running.
        """
        return self.__host is not None and self.__host.save_pending(rehu_path)

    def split_limit(self) -> int:
        """See :meth:`RecordMoveHost.split_limit`; with no host installed, the default.

        :returns: the limit.
        """
        return DEFAULT_SPLIT_LIMIT if self.__host is None else self.__host.split_limit()

    def location_rules(self) -> Sequence[ReplacementRule]:
        """See :meth:`RecordMoveHost.location_rules`; with no host installed, none.

        :returns: the rules.
        """
        return () if self.__host is None else self.__host.location_rules()

    def blocking_move(self, root_id: UUID) -> str | None:
        """See :meth:`RecordMoveHost.blocking_move`; with no host installed, none.

        :param root_id: the root.
        :returns: how its row names it; ``None`` when there is none.
        """
        return None if self.__host is None else self.__host.blocking_move(root_id)


DEFAULT_RECORD_MOVE_HOST: Final = RecordMoveHosting()
"""The host every move asks unless a test hands it another."""
