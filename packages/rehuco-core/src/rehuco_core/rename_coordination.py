"""Renaming a resource out from under the jobs reading it (#241).

**A rename never waits for a job.** A checksum sweep over a large collection runs for minutes or hours;
if renaming a folder meant waiting for it, a busy catalog would be one nobody could reorganize -- and
with several people using the app, potentially never. So the wait goes the other way round: the rename
asks the readers to let go, they do so at the next chunk boundary, and the rename runs. Measured at
**6.8 to 7.6 ms** per interruption, because the wait is bounded by one chunk read rather than by the
length of the job.

Needed at all because of what an operating system will and will not allow. A reader opened through
:func:`~borco_core.shared_read_open` shares every right it has, so renaming or deleting *the file it is
reading* already works -- but NTFS refuses to rename a **directory** while any handle is open anywhere
beneath it, whatever share mode that handle asked for, and a directory-scoped ``info.rehu``
([[data-model#resource-scoping]]) is the common case. That refusal is not a flag anyone forgot to pass;
it is a rule about the subtree, and the only way through it is for the reader to let go. Whether it must
is :func:`~rehuco_core.readers_must_yield_for_directory_rename`'s to say, so a backend that does not
lock costs its readers nothing.

**The process's own working directory is a handle too** (#355), and the one no reader owns: nothing
holds it inside :meth:`RenameCoordinator.holding` and no yield listener can close it. Explorer starts
the app inside the folder it opens, and a native file dialog may move it into one later, so a rename
steps the process out of a directory it is about to move before anything else. Leaving is always
possible and costs nothing -- the parent is outside the subtree, and nothing reads the working
directory once startup has resolved its arguments.

**A job holds a** :class:`ResourceLocation`\\ **, never a bare** ``Path``. That is what makes "the job
continues at the new location" true rather than aspirational, and it holds across any number of renames
during one job -- the coordinator rewrites every tracked path through
:meth:`~rehuco_core.RehuRenamer.relocate`, from the plan the rename actually executed.

**Honest limit:** another machine renaming over a network share cannot ask our readers to yield, so a
cross-host rename can still be refused. Mitigated rather than solved -- the window in which a handle is
held is one chunk, and share-delete makes file-level operations succeed regardless. Coordinating across
hosts belongs with the rename being addressed by resource UUID rather than by path
([[mounts-and-storage#uuid-not-paths]]).
"""

import logging
import os
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from pathlib import Path
from threading import Condition, RLock
from typing import Final
from weakref import ReferenceType, ref

from .checksum_record import checksum_record_path
from .record_file_lock import RecordFileLock
from .rehu_rename import RehuRenamer
from .relocation import Relocation
from .resource_scoping import is_directory_scoped
from .storage_traits import readers_must_yield_for_directory_rename

LOG: Final = logging.getLogger(__name__)

DEFAULT_RENAME_YIELD_TIMEOUT: Final = 2.0
"""How long :meth:`RenameCoordinator.rename` waits for readers to let go, in seconds.

Measured need is ~7 ms -- one chunk read -- so this is a ceiling on a reader that is wedged rather than
a budget anyone spends. **Shorter than the task queue's own five-second shutdown wait, deliberately**: a
rename is asked for by someone looking at the window, and a window that stops repainting for five
seconds is one Windows paints its *Not Responding* ghost over. Two seconds stays under that, and a
reader that has not answered by then has something wrong with it that waiting longer will not fix."""


class RenameYieldTimeout(OSError):
    """A rename gave up waiting for readers to release the files beneath it (#241).

    An ``OSError`` subclass, like :class:`~rehuco_core.PartialRenameError`, so a caller that treats
    every rename failure alike still catches it -- what a surface does with this is what it does with a
    collision or a vanished file: report it and leave the name as it was. Nothing on disk was touched.
    """


class ResourceLocation:
    """One path inside a resource, kept current across every rename that moves it (#241).

    What a job holds instead of a ``Path``: the file it is reading, the record it will write. Re-read it
    at each step rather than caching it, and the job survives a rename it never had to know about.

    Tracks **any** path within the resource, not only the ``.rehu``, because a file-scoped rename
    respells the content files too (``foo.zip`` becomes ``bar.zip``) -- a location that only followed
    the record would leave every other job pointed at a name that no longer exists.

    Read and written from two threads at once -- a worker reading it between chunks, the coordinator
    rewriting it mid-rename -- so both go through a lock. ``Path`` is immutable, so what the lock
    protects is the *reference*, and a reader either sees the whole old path or the whole new one.

    :param path: where this location starts.
    """

    def __init__(self, path: Path) -> None:
        self.__lock: Final = RLock()
        self.__path = path

    @property
    def path(self) -> Path:
        """Where this location is **now**.

        :returns: the current path, which may differ from the one this location was created with.
        """
        with self.__lock:
            return self.__path

    def moved_to(self, path: Path) -> None:
        """Record that this location is now at ``path``.

        :class:`RenameCoordinator`'s to call, and nobody else's: it is only true when a rename has
        actually run, and the coordinator is what knows that. Public because Python has no way to say
        *this class and no other*, which is what this sentence is for.

        :param path: the location's new path.
        """
        with self.__lock:
            self.__path = path


class RenameCoordinator:  # pylint: disable=too-many-instance-attributes
    """Runs a rename against the readers working inside the resource (#241).

    The protocol, from a reader's side: hold a handle only inside :meth:`holding`, check
    :attr:`yield_wanted` between chunks, and when it says so, leave the block -- closing whatever is
    open -- and come back through :meth:`holding`, which returns once the rename is done. From the
    rename's side: raise the flag, wait for the last holder to leave, rename, rewrite every tracked
    location, lower the flag.

    **Deliberately not** :meth:`~rehuco_core.tasks.TaskJobBase.checkpoint`. A checkpoint *raises to
    stop*; a yield *pauses and continues*. Folding the two together would make a rename look to a job
    like a cancelation, which is the one thing it must not look like.

    **A counted barrier rather than a single flag**, because the count is the same amount of code and is
    already right for the parallel lane [[appendices.task-queue#serial]] leaves the door open to. Today's
    queue is serial, so there is at most one reader and the count is never above one; nothing here needs
    to change if that stops being true.

    **One rename at a time**, held by a lock outside the barrier. Two renames sharing one flag is not a
    theoretical worry: the second would lower it while the first was still mid-rename, releasing every
    reader onto a directory about to move -- exactly the refusal this exists to avoid. A rename arrives
    from the GUI thread -- a name the person edits -- and from a move's own thread (#635), so the two do
    meet.

    Readers are **not** protected against starvation: a stream of renames could keep one out
    indefinitely. Renames are asked for by a person clicking a name, so the arrival rate is human;
    should that ever stop being so, this is the sentence to come back to.
    """

    def __init__(self) -> None:
        self.__condition: Final = Condition(RLock())
        self.__renaming: Final = RLock()
        self.__yield_wanted = False
        self.__holders = 0
        self.__locations: list[ReferenceType[ResourceLocation]] = []
        self.__listeners: list[Callable[[Relocation], None]] = []
        self.__yield_listeners: list[Callable[[], None]] = []
        self.__before_listeners: list[Callable[[Path], None]] = []
        self.__acknowledging: list[Callable[[Relocation], None]] = []
        """The rename listeners that carry a move elsewhere and say when it arrived (:meth:`heard`)."""
        self.__landing: list[Relocation] = []
        """What each step moved, from its tracked locations being rewritten until every listener has heard -- an
        acknowledging one once it says so: what :meth:`track_announced` carries a path across meanwhile."""

    def track(self, path: Path) -> ResourceLocation:
        """Start following ``path`` across renames.

        Held **weakly**: a job that has finished stops being anyone's concern without having to say so,
        and a coordinator that lives as long as the app would otherwise accumulate one entry per file
        ever read. The caller's own reference is what keeps a location alive, which is the same thing as
        saying a location matters exactly as long as the job holding it does.

        For a path its caller knows to be where the file is **now** -- one it has just listed, or was handed by a
        tracked location. A path read off something that only *hears* of renames goes through
        :meth:`track_announced`.

        :param path: the file or directory to follow.
        :returns: a location starting at ``path``.
        """
        location = ResourceLocation(path)
        with self.__condition:
            self.__locations.append(ref(location))
        return location

    def track_announced(self, path: Path) -> ResourceLocation:
        """Start following a path read off something that follows the announcements -- an open document -- which may
        not have heard of the last move yet (#635).

        A move's step runs on its job's thread, and what it moved reaches the window a moment later. A Save pressed
        in between reads the path the record has just left, and a location starting there would never be rewritten:
        every move happened before it existed. So the path is first carried across each move whose listeners have not
        all heard (:meth:`heard`), oldest first, under the lock the moves rewrite the tracked locations under.

        **Not for a path read off the disk**: one listed after a move is already right, and carrying it again would
        take it somewhere else.

        :param path: the file or directory, as its holder last heard.
        :returns: a location starting where the path is now.
        """
        with self.__condition:
            for relocation in self.__landing:
                path = relocation.relocate(path)
            location = ResourceLocation(path)
            self.__locations.append(ref(location))
        return location

    def heard(self, relocation: Relocation) -> None:
        """Say that what an acknowledging listener carried elsewhere has arrived: whoever reads paths there has now
        applied this move, so :meth:`track_announced` stops carrying paths across it.

        :param relocation: the move, the very object the listener was called with; one not waited for is ignored.
        """
        with self.__condition:
            # by identity: two steps may have moved the same pairs
            self.__landing = [landing for landing in self.__landing if landing is not relocation]

    def add_rename_listener(self, listener: Callable[[Relocation], None], *, acknowledges: bool = False) -> None:
        """Be told, after the fact, what a rename moved.

        A plain callable rather than a
        :class:`~rehuco_core.tasks.TaskQueueListener`-style protocol, because there is one event and one
        payload: the rename's **executed plan** (:attr:`~rehuco_core.RehuRenamer.relocation`), which each
        listener applies to whatever it holds ([[mounts-and-storage#out-of-band]], #376). It is how the app
        learns what moved without core growing a dependency on it -- the app wires the two together.

        :param listener: called with the rename's relocation once it has landed and every tracked location
            has been rewritten -- an empty one for a rename to the name the resource already had. Called on
            whichever thread asked for the rename, with no lock held.
        :param acknowledges: whether the listener only carries the move elsewhere -- onto the GUI thread -- and
            calls :meth:`heard` with the same relocation once it has arrived (#635). Until then a path read there is
            one the move may have left, which :meth:`track_announced` makes up for. A listener that raises is not
            waited for.
        """
        with self.__condition:
            self.__listeners.append(listener)
            if acknowledges:
                self.__acknowledging.append(listener)

    def remove_rename_listener(self, listener: Callable[[Relocation], None]) -> None:
        """Stop being told, for a listener that is going away.

        The counterpart :meth:`add_rename_listener` needs once a coordinator outlives its listeners --
        which :data:`DEFAULT_RENAME_COORDINATOR` does by construction. A listener that was never added
        is ignored rather than refused: removing twice is what a teardown path does when it runs after a
        failed setup, and there is nothing for it to have got wrong.

        :param listener: the callable to drop.
        """
        with self.__condition:
            for listeners in (self.__listeners, self.__acknowledging):
                if listener in listeners:
                    listeners.remove(listener)

    def add_yield_listener(self, listener: Callable[[], None]) -> None:
        """Be told, before the rename waits, that it wants readers to let go (#347).

        For a reader :meth:`holding` cannot reach: one that keeps a handle open **between** reads, with
        nobody inside the block while it sits idle -- an open-archive cache a browse reads through is
        the case that needed it. Such a handle is no holder, so the rename would not wait for it and
        would run straight into it; this is where it hears to close. A reader *inside* the block still
        answers :attr:`yield_wanted` as always -- the listener only covers what nobody is holding.

        :param listener: called with no arguments once the flag is up and before the wait for holders,
            on whichever thread asked for the rename, with no lock held -- so it may read
            :attr:`yield_wanted`. **Must not block on a reader**: the rename's timeout bounds the wait
            for holders, not this call, and the caller is usually the GUI thread. An exception is logged
            and the rename goes on.
        """
        with self.__condition:
            self.__yield_listeners.append(listener)

    def remove_yield_listener(self, listener: Callable[[], None]) -> None:
        """Stop being told a rename wants readers to let go; tolerant the same way
        :meth:`remove_rename_listener` is.

        :param listener: the callable to drop.
        """
        with self.__condition:
            if listener in self.__yield_listeners:
                self.__yield_listeners.remove(listener)

    def add_before_rename_listener(self, listener: Callable[[Path], None]) -> None:
        """Be told, before a rename waits for anything, which resource it is about to move.

        For a holder that must let go of one resource's files and no other's -- a video player stops playing the
        video of the resource being renamed, and leaves the others alone. Unlike a yield listener it is told
        which, and it is called ahead of the yield flag.

        **Called with the rename's own lock held**, so nothing can take the files back between the listener letting go
        and the rename. A move's step runs on its job's thread (#635), and a listener that is a widget hands its work to
        the GUI thread and waits there -- **a wait that must be bounded**: a rename the person asks for meanwhile waits
        for this lock on that same GUI thread, and is let through only once the wait runs out.

        :param listener: called with the resource's ``.rehu`` path, on whichever thread asked for the rename, with
            the rename's lock held and no other. **Must not block on a reader**; a wait it makes is bounded, and one
            that ran out raises :class:`RenameYieldTimeout`, which stops the rename with nothing on disk touched. Any
            other exception is logged and the rename goes on.
        """
        with self.__condition:
            self.__before_listeners.append(listener)

    def remove_before_rename_listener(self, listener: Callable[[Path], None]) -> None:
        """Stop being told a rename is about to start; tolerant the same way :meth:`remove_rename_listener` is.

        :param listener: the callable to drop.
        """
        with self.__condition:
            if listener in self.__before_listeners:
                self.__before_listeners.remove(listener)

    @property
    def yield_wanted(self) -> bool:
        """Whether a rename is waiting for readers to let go.

        What a reader checks between chunks. Cheap by construction -- one lock and one boolean -- since
        it is asked once per chunk for the whole length of a job.

        :returns: whether whoever holds a handle should close it and leave :meth:`holding`.
        """
        with self.__condition:
            return self.__yield_wanted

    @contextmanager
    def holding(self) -> Generator[None]:
        """Hold a handle inside this block, and nowhere else.

        Entering waits for any pending rename to finish, so a reader that has just let go comes back
        only once the resource has stopped moving -- and then re-reads its
        :class:`ResourceLocation`, which by that point says where the file went.

        Brackets **handle ownership**, not one chunk read: it is the open handle that a directory rename
        collides with, so a reader entered here once and reading a hundred chunks is holding for all of
        them. Leaving the block is the acknowledgment the rename is waiting for.

        **The entry wait is unbounded**, unlike the rename's own. It ends when the flag comes down,
        which :meth:`rename` guarantees in a ``finally`` -- so the only way to sit here forever is for
        the rename itself to be stuck inside the filesystem call, e.g. a mount that has gone away
        mid-operation ([[mounts-and-storage#offline-mounts]]). A reader parked here cannot reach its
        own :meth:`~rehuco_core.tasks.TaskJobBase.checkpoint`, so a cancel would not bite until the
        queue's daemon-thread shutdown gives up on it. Left unbounded deliberately: the flag is up for
        the milliseconds a local rename takes, and a reader that gave up waiting would have nothing
        useful to do but ask again.

        :yields: nothing; the block does the reading.
        """
        with self.__condition:
            self.__condition.wait_for(lambda: not self.__yield_wanted)
            self.__holders += 1
        try:
            yield
        finally:
            with self.__condition:
                self.__holders -= 1
                self.__condition.notify_all()

    def rename(
        self, path: Path, new_name: str, timeout: float = DEFAULT_RENAME_YIELD_TIMEOUT, *, into: Path | None = None
    ) -> Path:
        """Rename the resource at ``path``, asking any readers beneath it to let go first.

        Blocks its caller for as long as the readers take -- ~7 ms in practice, one chunk read -- which
        is why the ceiling matters and why it is short (:data:`DEFAULT_RENAME_YIELD_TIMEOUT`).

        Every tracked location is rewritten **before** the flag is lowered, so a reader coming back
        through :meth:`holding` never sees a resource that has moved but locations that have not.

        A rename to the name the resource already has still raises the flag and costs its readers one
        chunk: the no-op is decided inside :class:`~rehuco_core.RehuRenamer`, which is where the
        resource's current name is known, and buying the shortcut would mean duplicating that here.

        :param path: the resource's ``.rehu`` file.
        :param new_name: the destination folder/file name.
        :param timeout: how long to wait for readers, in seconds.
        :param into: the folder the resource lands in -- a move in place within its root (#579,
            :func:`~rehuco_core.move_rehu_resource`); ``None`` renames it where it is.
        :returns: the resource's ``.rehu`` path under its new name.
        :raises RenameYieldTimeout: a before-listener or the readers did not let go in time; nothing on disk was
            touched.
        :raises OSError: whatever :func:`~rehuco_core.rename_rehu_resource` raises -- a name that is not
            a plain name, a missing ``.rehu``, an occupied destination, a failure part-way through.
        """
        renamer = RehuRenamer(path, new_name, into=into)
        renamed: list[Path] = []

        def step() -> Relocation:
            """Rename, keeping where the record went; answer what moved."""
            renamed.append(renamer.rename())
            return renamer.relocation

        self.run(path, step, timeout)
        return renamed[0]

    def run(self, path: Path, step: Callable[[], Relocation], timeout: float = DEFAULT_RENAME_YIELD_TIMEOUT) -> None:
        """Run ``step``, which moves the resource at ``path`` from under its readers, inside the barrier.

        What :meth:`rename` does around its own rename, for any step that moves or removes a resource's files: the
        before-listeners are told, the process steps out of the folder, the readers let go, ``step`` runs, every tracked
        location is rewritten by the relocation it answers, the readers come back, and the listeners hear it. A
        verified move's last step (#339) -- deleting the source once the copy verified -- is one.

        :param path: the resource's ``.rehu`` file.
        :param step: moves the files; answers what moved, an empty relocation for nothing. Runs on the caller's thread
            with the readers away, and what it raises leaves through here with every reader released and nothing
            announced.
        :param timeout: how long to wait for readers, in seconds.
        :raises RenameYieldTimeout: a before-listener or the readers did not let go in time; ``step`` never ran.
        """
        self.__run((path,), path.parent if is_directory_scoped(path) else None, step, timeout)

    def move_folder(
        self,
        folder: Path,
        into: Path,
        name: str,
        records: Sequence[Path],
        timeout: float = DEFAULT_RENAME_YIELD_TIMEOUT,
    ) -> Path:
        """Move a plain folder and every record beneath it, inside the barrier (#680): a prefix bucket into its place,
        or a folder of records a bucketed level names into its bucket ([[mounts-and-storage#buckets]]).

        One rename of the folder, so its records move together or not at all; every holder follows the one
        directory pair the step answers. Each record beneath is told to the before-listeners, so a video playing from
        any of them lets go, and none may be locked by a write elsewhere.

        :param folder: the folder.
        :param into: the folder it lands in, made when missing.
        :param name: its name there.
        :param records: the ``.rehu`` of every record beneath it, as listed by the caller off the GUI thread.
        :param timeout: how long to wait for readers, in seconds.
        :returns: where the folder now is.
        :raises RenameYieldTimeout: a before-listener or the readers did not let go in time; nothing on disk was
            touched.
        :raises RecordLockedError: a record beneath is locked by a write elsewhere; nothing on disk was touched.
        :raises FileExistsError: something already has the name there.
        :raises OSError: the rename failed.
        """
        destination = into / name

        def step() -> Relocation:
            """Refuse a locked record or an occupied name, then move the folder; answer what moved."""
            for record in records:
                RecordFileLock(record).refuse_if_held()
                RecordFileLock(checksum_record_path(record)).refuse_if_held()
            if destination.exists():
                raise FileExistsError(f"{destination} already exists, so {folder} was not moved there.")
            into.mkdir(parents=True, exist_ok=True)
            folder.rename(destination)
            return Relocation(((folder, destination),))

        self.__run(tuple(records), folder, step, timeout)
        return destination

    def run_folder(
        self, folder: Path, step: Callable[[], Relocation], timeout: float = DEFAULT_RENAME_YIELD_TIMEOUT
    ) -> None:
        """Run ``step``, which renames a folder that holds no record, inside the barrier (#739): :meth:`run` for a
        root's temporary folder, whose copies in transit no before-listener plays from.

        :param folder: the folder; the process steps out of it first.
        :param step: renames it; answers what moved, an empty relocation for nothing.
        :param timeout: how long to wait for readers, in seconds.
        :raises RenameYieldTimeout: the readers did not let go in time; ``step`` never ran.
        """
        self.__run((), folder, step, timeout)

    def __run(
        self, records: Sequence[Path], directory: Path | None, step: Callable[[], Relocation], timeout: float
    ) -> None:
        """Run ``step`` inside the barrier: the before-listeners told each record, the process out of the directory
        that moves, the readers away; then every tracked location rewritten and the listeners told.

        :param records: the ``.rehu`` files of the resources that move.
        :param directory: the directory that moves, ``None`` when only files do.
        :param step: moves the files; answers what moved.
        :param timeout: how long to wait for readers, in seconds.
        :raises RenameYieldTimeout: a before-listener or the readers did not let go in time; ``step`` never ran.
        """
        with self.__renaming:
            self.__tell_before(records)
            if directory is not None:
                self.__step_out_of(directory)
            self.__wait_for_readers(timeout)
            try:
                relocation = step()
                self.__relocate_tracked(relocation)
            finally:
                self.__release_readers()
        self.__announce(relocation)

    def __tell_before(self, records: Sequence[Path]) -> None:
        """Tell each before-listener of each record about to move, the rename's lock held and the condition not.

        :param records: the ``.rehu`` files of the resources that move.
        :raises RenameYieldTimeout: a listener did not let go in time; the rest are not told.
        """
        with self.__condition:
            before = tuple(self.__before_listeners)
        for record in records:
            for listener in before:
                try:
                    listener(record)
                except RenameYieldTimeout:
                    raise
                except Exception:  # pylint: disable=broad-exception-caught
                    LOG.exception("A before-rename listener failed; its files may block this rename.")

    @staticmethod
    def __step_out_of(directory: Path) -> None:
        """Move this process's working directory out of the directory a rename is about to move (#355).

        Only a directory-scoped resource or a folder move (#680) renames a directory, and only where a handle beneath
        one blocks that (:func:`~rehuco_core.readers_must_yield_for_directory_rename`); a file-scoped rename respells
        files, which a working directory beside them never blocks. The parent is where it goes: outside the subtree,
        and always there. A failure is logged and the rename goes on to report whatever the operating system then says.

        :param directory: the directory that moves.
        """
        if not readers_must_yield_for_directory_rename(directory):
            return
        try:
            if not Path.cwd().is_relative_to(directory):
                return
            os.chdir(directory.parent)
        except OSError:
            LOG.warning("Could not leave %s, the working directory, before renaming it.", directory, exc_info=True)
            return
        LOG.info("Left %s, the working directory, so it can be renamed.", directory)

    def __wait_for_readers(self, timeout: float) -> None:
        """Raise the yield flag and wait for every holder to leave.

        The flag goes up first and stays up whatever happens next, which is what keeps a reader from
        slipping in behind the wait: a would-be holder blocks in :meth:`holding` rather than opening a
        handle the rename is about to trip over.

        :param timeout: how long to wait, in seconds.
        :raises RenameYieldTimeout: a holder was still there when the wait ran out; the flag is lowered
            again on the way out, so the next rename starts from a clean state rather than inheriting
            this one's.
        """
        with self.__condition:
            self.__yield_wanted = True
            self.__condition.notify_all()
            listeners = tuple(self.__yield_listeners)
        # outside the lock: a listener closes handles, and a reader it might contend with needs the
        # condition to leave `holding`
        self.__call(listeners, "A yield listener failed; its handles may block this rename.")
        with self.__condition:
            if self.__condition.wait_for(lambda: self.__holders == 0, timeout):
                return
            self.__yield_wanted = False
            self.__condition.notify_all()
        raise RenameYieldTimeout(f"A task is still reading these files and did not stop within {timeout:.0f}s.")

    def __release_readers(self) -> None:
        """Lower the yield flag and wake everyone waiting to hold again.

        In a ``finally``, so a rename that failed for its own reasons -- a collision, a vanished
        ``.rehu`` -- does not leave the resource permanently unreadable. The readers come back to paths
        that never changed, which is correct: nothing moved.
        """
        with self.__condition:
            self.__yield_wanted = False
            self.__condition.notify_all()

    def __relocate_tracked(self, relocation: Relocation) -> None:
        """Rewrite every tracked location that this rename moved.

        Asks the executed plan itself (:meth:`~rehuco_core.Relocation.relocate`), so the answer comes from
        what just ran rather than from a second opinion about what it must have done. A
        location the rename did not touch is handed back its own path and is written unchanged -- not
        worth a comparison, since the write is a lock and an assignment either way.

        Dead references are dropped in the same pass: a location outlives its job by no time at all, and
        this is the one place already walking the list. The relocation is kept as *landing* under the same lock,
        so a path whose holder has not heard of it yet is carried across it (:meth:`track_announced`).

        :param relocation: what the step that has just run moved.
        """
        alive: list[ReferenceType[ResourceLocation]] = []
        with self.__condition:
            for reference in self.__locations:
                location = reference()
                if location is None:
                    continue
                alive.append(reference)
                location.moved_to(relocation.relocate(location.path))
            self.__locations = alive
            self.__landing.append(relocation)

    def __announce(self, relocation: Relocation) -> None:
        """Tell every listener that a rename landed, and what it moved.

        Called with no lock held and after the flag is down, so a listener is free to do real work --
        re-read a queue, redraw a row -- without holding a rename open behind it.

        **A listener's exception is logged, never propagated**, the same contract
        :class:`~rehuco_core.TaskQueue` gives its own: the rename has already happened, and raising out
        of the notification would tell the caller an operation failed that in fact succeeded.

        **The move stops landing here** (:meth:`track_announced`) unless an acknowledging listener took it to carry
        elsewhere, which then says when it arrived (:meth:`heard`).

        :param relocation: the rename's executed plan.
        """
        with self.__condition:
            listeners = tuple(self.__listeners)
            acknowledging = tuple(self.__acknowledging)
        carried = False
        for listener in listeners:
            try:
                listener(relocation)
            except Exception:  # pylint: disable=broad-exception-caught
                LOG.exception("A rename listener failed; detach it or fix it -- it was skipped.")
            else:
                carried = carried or listener in acknowledging
        if not carried:
            self.heard(relocation)

    @staticmethod
    def __call(listeners: tuple[Callable[[], None], ...], failure: str) -> None:
        """Call each of ``listeners``, logging -- never raising -- what one of them raises.

        :param listeners: the callables.
        :param failure: what to log when one fails.
        """
        for listener in listeners:
            try:
                listener()
            except Exception:  # pylint: disable=broad-exception-caught
                LOG.exception(failure)


DEFAULT_RENAME_COORDINATOR: Final = RenameCoordinator()
"""The one coordinator the app renames through, and the one every job reads through (#204).

A module-level instance, the same shape as :data:`~rehuco_core.DEFAULT_TASK_JOB_REGISTRY`, because it
describes something the *process* has rather than something a window owns: one filesystem, and one
answer to *is a rename waiting*. Two coordinators would each be right about their own readers and blind
to the other's, which is the one thing a barrier cannot be.

**What made it necessary is persistence** ([[appendices.task-queue#lifetime]]): a restored job is built
by the registry from a saved state, with no window to be handed anything, and a job reading through a
coordinator nobody renames through would hold a directory open against the rename it is supposed to
stand aside for. Tests build their own :class:`RenameCoordinator` instead of registering into this."""
