"""What the app lends a record's move (#339): this machine's roots and its saves; and a rebalance of a root's buckets
(#681): the replacements, and the moves it must wait for.

Every answer is asked from the job's own thread, where a move's every step runs (#635): the mappings file read afresh,
the queue (safe from any thread), and settings read as plain attributes. The one thing a move still needs the GUI
thread for -- a video player letting go of its file -- the player hands over itself
(:class:`~rehuco_agent.documents.gui_thread_listener.GuiThreadBeforeRename`).
"""

import logging
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import MappingProxyType
from typing import Final
from uuid import UUID

from PySide6.QtCore import QObject
from rehuco_core import (
    BUCKET_REBALANCE_KIND,
    DEFAULT_TEMPORARY_FOLDER_NAMING,
    FINISHED_JOB_STATES,
    RECORD_MOVE_KIND,
    ROOT_MAPPINGS_FILE_NAME,
    JobState,
    MovePhase,
    MoveRecordJob,
    RebalanceBucketsJob,
    RehurootFile,
    ReplacementRule,
    ResourceKey,
    RootMappings,
    RootMappingsError,
    TaskQueue,
)

from ..pool_relay import PoolRelay
from ..settings.location_replacements_settings import shared_location_replacements_settings
from ..settings.move_settings import shared_move_settings
from ..settings.persistent_settings import config_folder
from ..tasks import is_pending_save
from .catalog_roots import CatalogRoots

LOG: Final = logging.getLogger(__name__)


class AppMoveHost(QObject):  # pylint: disable=too-many-instance-attributes
    """The app's :class:`~rehuco_core.RecordMoveHost`, installed process-wide before the task queue restores its jobs.

    Roots are read from this machine's mappings file each time a move asks, so a root mapped after the move was queued
    is found. Saves and moves are read off the queue once it is followed (:meth:`follow_queue`).

    :param mappings_path: this machine's root mappings file; the app's own in its config folder when ``None``.
    :param parent: the Qt parent.
    """

    def __init__(self, mappings_path: Path | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.__mappings_path: Final = (
            mappings_path if mappings_path is not None else config_folder() / ROOT_MAPPINGS_FILE_NAME
        )
        self.__queue: TaskQueue | None = None
        self.__moves: Final = shared_move_settings()
        """Taken here, on the GUI thread, so a worker asking :meth:`split_limit` never builds the shared object."""
        self.__replacements: Final = shared_location_replacements_settings()
        """Taken here for the same reason, for :meth:`location_rules`."""
        self.__catalog: CatalogRoots | None = None
        self.__temporary_folders: Mapping[UUID, str] = {}
        """Each root's temporary folder name, as the open catalog has it (#735): replaced whole on the GUI thread as
        its roots change, so a worker asking :meth:`temporary_folder` reads one snapshot or the next."""
        self.__root_files: Mapping[UUID, Path] = {}
        """Each root's ``.rehuroot``, as the open catalog has it (#739): replaced as the names are."""
        self.__relay: PoolRelay | None = None
        """What carries :meth:`root_file_written` to the GUI thread, once a catalog is followed."""

    def follow_queue(self, queue: TaskQueue) -> None:
        """Ask the app's queue which saves have not landed and which moves are under way.

        :param queue: the queue saves and moves run on.
        """
        self.__queue = queue

    def follow_catalog(self, catalog: CatalogRoots) -> None:
        """Answer :meth:`temporary_folder` and :meth:`root_file` from the open catalog's roots, read again each time
        they change, and hand it each root's file a copy writes (:meth:`root_file_written`).

        :param catalog: the open catalog.
        """
        self.__catalog = catalog
        self.__relay = PoolRelay.instance()
        catalog.roots_changed.connect(self.__on_roots_changed)
        self.__on_roots_changed()

    def temporary_folder(self, root_id: UUID) -> str:
        """The name of a root's temporary folder, as the open catalog has it (#735): a dictionary read, safe from a
        worker.

        A root the open catalog does not list -- a move resumed before a catalog is open, or one that outlived a
        switch to another -- is given the default (:data:`~rehuco_core.DEFAULT_TEMPORARY_FOLDER_NAMING`), the name
        every root has whose file names none, so a split never takes the folder for a record's.

        :param root_id: the root.
        :returns: the name.
        """
        name = self.__temporary_folders.get(root_id)
        return DEFAULT_TEMPORARY_FOLDER_NAMING.default() if name is None else name

    def root_file(self, root_id: UUID) -> Path | None:
        """A root's ``.rehuroot``, as the open catalog has it (#739): a dictionary read, safe from a worker.

        :param root_id: the root.
        :returns: the file; ``None`` for a root the open catalog does not list, or this machine does not map.
        """
        return self.__root_files.get(root_id)

    def root_file_written(self, root: RehurootFile) -> None:
        """Hand the open catalog a root's file a copy wrote, on the GUI thread, so the catalog's next edit of that root
        is made over it (#739). Called on the copy's own thread.

        :param root: the file, as written.
        """
        catalog, relay = self.__catalog, self.__relay
        if catalog is not None and relay is not None:
            relay.post(self, self.__on_root_file_written, catalog, root)

    def __on_root_file_written(self, catalog: CatalogRoots, root: RehurootFile) -> None:
        """Have the catalog followed take a root's file as written (GUI thread).

        :param catalog: the catalog.
        :param root: the file.
        """
        catalog.adopt_root_file(root)

    def __on_roots_changed(self) -> None:
        """Take a new snapshot of the roots' temporary folder names and files."""
        roots = () if self.__catalog is None else self.__catalog.mapped_roots()
        self.__temporary_folders = MappingProxyType({root.root_id: root.temporary_folder for root in roots})
        self.__root_files = MappingProxyType({root.root_id: root.file for root in roots if root.file is not None})

    def root_folder(self, root_id: UUID) -> Path | None:
        """Where this machine finds a root, read from its mappings file now.

        :param root_id: the root.
        :returns: its folder, or ``None`` when it is unmapped or the file cannot be read -- logged.
        """
        try:
            mapping = RootMappings.load(self.__mappings_path).mapping(root_id)
        except (OSError, RootMappingsError) as error:
            LOG.error("Could not read the root mappings %s: %s", self.__mappings_path, error)
            return None
        return None if mapping is None else mapping.path

    def save_pending(self, rehu_path: Path) -> bool:
        """Whether a save of the record has not landed yet, read off the queue (safe from a worker): a save row of the
        record, where its record is now, that has not landed or been dropped -- a failed one included, whose edits
        are still only in memory (:func:`~rehuco_agent.tasks.is_pending_save`).

        :param rehu_path: the record's ``.rehu`` file.
        :returns: whether one has not landed; ``False`` with no queue yet.
        """
        if self.__queue is None:
            return False
        key = ResourceKey(rehu_path)
        return any(
            is_pending_save(status) and status.source is not None and ResourceKey(status.source) == key
            for status in self.__queue.jobs()
        )

    def split_limit(self) -> int:
        """How many entries a folder of buckets holds before it splits, as the Files page says now (#680): a plain
        attribute read, safe from a worker.

        :returns: the limit.
        """
        return self.__moves.split_limit

    def location_rules(self) -> Sequence[ReplacementRule]:
        """The Location Replacements, as their page says now (#681): a plain attribute read, safe from a worker.

        :returns: the rules, in table order.
        """
        return self.__replacements.rules

    def blocking_move(self, root_id: UUID) -> str | None:
        """The move whose files a rebalance of a root would take from under it (#681): one into its buckets not ended,
        or stopped with part of its copy there, and one out of it about to remove what is left of the original. A copy
        that only reserved its place does not count until it runs (#744). Safe
        from a worker: the queue is, and a move's own state is read, not kept.

        :param root_id: the root.
        :returns: how its row names it; ``None`` when there is none, or no queue yet.
        """
        if self.__queue is None:
            return None
        for status in self.__queue.jobs():
            job = self.__queue.job(status.serial) if status.kind == RECORD_MOVE_KIND else None
            if isinstance(job, MoveRecordJob) and self.__blocks(job, status.state, root_id):
                return status.label
        return None

    def move_naming(self, root_id: UUID) -> str | None:
        """A move or a bucket rebalance whose row is still on the queue and names a root -- a move at either end --
        whatever state it is in short of done: queued, running, paused, waiting, failed or canceled (#717). Either
        resolves the root's folder when it runs, so it would follow a root pointed elsewhere, and a move stopped
        part-way leaves a copy in the old folder.

        :param root_id: the root.
        :returns: how its row names the first such job; ``None`` when there is none, or no queue yet.
        """
        if self.__queue is None:
            return None
        for status in self.__queue.jobs():
            if status.kind not in (RECORD_MOVE_KIND, BUCKET_REBALANCE_KIND) or status.state is JobState.DONE:
                continue
            job = self.__queue.job(status.serial)
            if isinstance(job, MoveRecordJob):
                # a copy sent to another root stays staged in the one it was started in (#743)
                staged = None if job.staged is None else job.staged.root
                if root_id in (job.source_root, job.destination_root, staged):
                    return status.label
            if isinstance(job, RebalanceBucketsJob) and job.root_id == root_id:
                return status.label
        return None

    @staticmethod
    def __blocks(job: MoveRecordJob, state: JobState, root_id: UUID) -> bool:
        """Whether a move keeps a root from being rebalanced.

        :param job: the move.
        :param state: its state on the queue.
        :param root_id: the root.
        :returns: whether a rebalance waits for it.
        """
        ended = state in FINISHED_JOB_STATES
        into = job.destination_root == root_id and bool(job.chains) and job.phase is not MovePhase.DONE
        held_only = job.staged is not None or (job.reservation is not None and job.partial is None)
        if held_only and state is not JobState.RUNNING:
            # a copy only holding its place (#744), or keeping its copy in the root's temporary folder, which a
            # rebalance never touches (#737): found again by its name wherever a rebalance carries it
            into = False
        out = job.source_root == root_id and job.phase in (MovePhase.FINISH, MovePhase.CLEANUP)
        # a move that failed, or was canceled with its copy kept, has a half record there until its row is cleared
        return (out and not ended) or (into and (not ended or job.partial is not None))
