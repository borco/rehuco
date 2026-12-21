"""The app-wide queue of slow work: one job at a time per chain, in an order the user can change
([[architecture-design#components]], [[appendices.task-queue]]).

GUI-free and Qt-free on purpose ([[appendices.task-queue#home]]): the queue's contract is written in
rehuco's own specification, a headless node is specified to run jobs too, and the observation seam
(:class:`~rehuco_core.tasks.TaskQueueListener`) is all a dock needs to render one.
"""

# One class, one lock, one worker loop: scheduling, stopping, ordering and persistence are the same
# invariants seen from four sides, and every method below reads or writes the same entry list under the
# same condition. Splitting it would put those invariants in two files that have to be read together.
# pylint: disable=too-many-lines

import logging
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import Context, copy_context
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from threading import Condition, RLock, Thread, current_thread
from time import monotonic
from typing import Any, Final
from uuid import uuid4

from borco_core.logging import LogScope

from .chain_registry import DEFAULT_CHAIN_REGISTRY, ChainRegistry
from .persistable_task_job import PersistableTaskJob, TaskQueueItem
from .task_job import (
    DISK_CHAIN,
    FINISHED_JOB_STATES,
    PRIORITY_DEFAULT,
    PRIORITY_URGENT,
    AbandonableTaskJob,
    JobCanceled,
    JobFailed,
    JobOutcome,
    JobPaused,
    JobScope,
    JobState,
    JobStatus,
    JobWaiting,
    LeavingTaskJob,
    ReleasableTaskJob,
    ReportingTaskJob,
    StopRequest,
    TaskJob,
)
from .task_job_registry import TaskJobRegistry
from .task_queue_listener import PersistingTaskQueueListener, TaskQueueListener

LOG: Final = logging.getLogger(__name__)

DEFAULT_SHUTDOWN_TIMEOUT: Final = 5.0
"""How long :meth:`TaskQueue.shutdown` and :meth:`TaskQueue.wait_until_idle` wait for the running job
to notice, in seconds.

Long enough for a cooperative job to reach its next checkpoint and unwind, short enough that quitting
the app never feels hung. A job that ignores its checkpoints outlives this, which is why the worker is
a daemon thread as well -- the wait is a courtesy, not the thing that makes the process exit."""

WORKER_IDLE_SECONDS: Final = 2.0
"""How long a chain's worker thread stays with nothing to run before it exits (#563).

A thread per chain is started when the chain first has work and let go once it has been idle this long, so a burst
of saves to one server costs one thread for its duration and a chain nobody uses again costs nothing. Short, because
starting a thread is cheap; not zero, because a chain fed job by job would otherwise start one per job."""

MOVABLE_JOB_STATES: Final = frozenset({JobState.QUEUED, JobState.PAUSED, JobState.WAITING})
"""The states a job can be reordered in ([[appendices.task-queue#reorder]]).

All three, because none is executing and each is still waiting its turn: a paused or waiting job is as
reorderable as a queued one, and refusing to move it would be an arbitrary difference between jobs
that are equally not running."""

RESTORED_UNFINISHED_STATES: Final = frozenset({JobState.QUEUED, JobState.PAUSED})
"""The states unfinished work may be brought back in ([[appendices.task-queue#lifetime]]).

Which of the two :meth:`TaskQueue.restore` is asked for is a setting a surface owns -- come back held,
or come back running -- and nothing else is a legal answer: a restored job has neither run nor been
stopped in this session, so every other state would be a claim about a session that is over."""

STOPPED_FOR_MESSAGE: Final = "Stopped for: {label}"
"""The message of a job that gave way to one of :data:`~rehuco_core.tasks.PRIORITY_URGENT` and is back in line (#763,
[[appendices.task-queue#priority]]), formatted with that job's label. It goes when the job runs again, or is paused or
canceled."""

WAITING_FOR_MESSAGE: Final = "Waiting for: {label}"
"""The message of a queued job held until its parent has succeeded (#765, [[appendices.task-queue#parent]]), formatted
with the parent's label. It goes when the parent succeeds and lets it go."""


# Eight, and each is one thing the engine keeps: its lock, the jobs, who is watching, the next serial, the job
# each chain is running, the thread serving each chain, whether it is shutting down, and the families a chain must
# belong to. They are read and written together under the one lock, which is why they live in one class.
# pylint: disable-next=too-many-instance-attributes,too-many-public-methods
class TaskQueue:
    """Runs jobs one at a time per chain, chains side by side, and lets them be paused, reordered, removed and retried.

    **Serial per chain, by construction, not by configuration** ([[appendices.task-queue#serial]], #563). Every job
    declares the chain it takes turns in (:attr:`~rehuco_core.tasks.TaskJob.chain`); one worker thread serves each
    chain that has work, and there is still no number to raise: multi-selecting ten resources serializes their
    hashes, because ten hashes against one disk are slower than one, while a save to a share -- a different
    resource -- lands beside them instead of behind them. Parallelism comes from distinct chains, never from a
    count on one.

    **The engine schedules; the job stops itself** ([[appendices.task-queue#job-responsibility]]).
    Asking a running job to pause or cancel is a call *into* the job, which holds the request and acts
    on it wherever its work divides. That is what lets a resume be answered honestly: only the job
    knows whether a cancel has been merely recorded or is already halfway through undoing the work,
    so only the job can say whether taking it back is still possible.

    **Pausing a job returns it rather than parking it** ([[appendices.task-queue#cursor]]). A job asked
    to pause unwinds out of its own ``run``, the worker goes straight on to the next job, and resuming
    calls ``run`` again -- so pausing the running job is not pausing the queue, and there is never a
    Python stack held open on a job's behalf.

    **Jobs leave only when told to** ([[appendices.task-queue#kept]]). Nothing sweeps: a failed or
    canceled job is kept because it is usually retryable. :meth:`remove` is the only way out.

    Every observable change reaches :class:`~rehuco_core.tasks.TaskQueueListener`, called under this
    queue's own lock so that a row model is never told about a change out of order. The lock is
    re-entrant, so a listener that calls back in (a dock canceling a job as it sees it fail) is safe;
    a listener that blocks is not, and the protocol says so.

    > A job's :meth:`~rehuco_core.tasks.TaskJob.pause`, ``cancel`` and ``resume`` are likewise called
    > with this lock held, so they must be quick and must not call back into the queue. They are
    > specified as recording a request, which is all that needs doing under a lock.

    :param chains: the chain families a job's :attr:`~rehuco_core.tasks.TaskJob.chain` must belong to (#563).
    """

    @dataclass(frozen=True)
    class Captured:
        """What a persistable job last handed over, and how far it had got when it did.

        The three are taken together and kept together, because a state and a progress bar that
        disagree describe two different moments of one job: restoring a bar that has run ahead of the
        state behind it would show work that is about to be done again.

        :param state: the job's own :meth:`~rehuco_core.tasks.PersistableTaskJob.capture_state`.
        :param done: units finished as of that capture.
        :param total: units expected as of that capture, or ``None``.
        """

        state: dict[str, Any]
        done: int
        total: int | None

    # Each is a distinct fact about one job: its identity and label, the job itself, the
    # context it was enqueued in, what it declared about itself (the chain it takes turns in and its kind included),
    # where it has got to, in which step and how fast, what it reported, why it failed or what it waits for and until
    # when, what it was asked, what it last gave the queue to write down, how soon it runs, whose hold it is in, who it
    # is across launches and which job it waits for.
    # `resume_requested` alone stays off the status: it exists for one gap -- a pause taken back too
    # late to stop the unwind -- and its only observable effect is the state that outcome is recorded
    # as. `giving_way` and `stopped_for` likewise: a row asked to give way reads as running until it stops (#763).
    @dataclass
    # pylint: disable-next=too-many-instance-attributes
    class Entry:
        """One job and everything the queue knows about it -- the mutable original a
        :class:`~rehuco_core.tasks.JobStatus` is snapshotted from.

        Nested and undocumented outside this class because nothing else has a reason to hold one: what
        leaves the queue is always the frozen snapshot. Every field below is read and written only
        while the queue's condition is held.
        """

        serial: int
        job: TaskJob
        label: str
        context: Context
        source: Path | None = None
        safely_interruptible: bool = True
        resumes_where_it_stopped: bool = False
        progress_unit: str = ""
        persistable: bool = False
        chain: str | None = DISK_CHAIN
        kind: str | None = None
        captured: TaskQueue.Captured | None = None
        state: JobState = JobState.QUEUED
        done: int = 0
        total: int | None = None
        step: str | None = None
        rate: float | None = None
        remaining: float | None = None
        message: str | None = None
        due: float | None = None
        """When a :attr:`~rehuco_core.tasks.JobState.WAITING` job's wait ends, on :func:`time.monotonic`'s clock."""
        summary: str | None = None
        clean: bool = True
        stop_requested: StopRequest | None = None
        resume_requested: bool = False
        priority: int = PRIORITY_DEFAULT
        giving_way: bool = False
        """Whether the running job is asked now to give way to a queued job of priority 0 (#763)."""
        stopped_for: str | None = None
        """The label of the job it was last asked to give way to in this run, for the row's message once it stops."""
        app_held: bool = False
        """Whether a paused job is held by the app rather than by anyone's word: by the pause a quit asks, or by a
        restore that brought it back held (#763). :meth:`TaskQueue.lower_priority` puts such a job back in line."""
        uid: str = ""
        """The job's identity across launches, where :attr:`serial` starts again at each (#765): what a child's
        :attr:`parent` is written down as."""
        parent: TaskQueue.Entry | None = field(default=None, compare=False, repr=False)
        """The job this one waits for until it has succeeded (#765, [[appendices.task-queue#parent]]), or ``None`` --
        never one that has: the link is dropped as it succeeds."""
        always_starts: bool = False
        """Whether this job starts even while :attr:`TaskQueue.autostart` is off (#770): the app's own quit, which must
        watch the jobs it waits for while no other starts, and a save, which that quit waits for. Never written
        down."""

        @property
        def lane(self) -> str | int:
            """The line this job waits in: its chain, or -- unchained -- a line of its own, keyed by its serial.

            :returns: what the worker serving this job is keyed by.
            """
            return self.chain if self.chain is not None else self.serial

        def status(self) -> JobStatus:
            """Snapshot this entry for an observer.

            :returns: the frozen view of it, as of now.
            """
            return JobStatus(
                serial=self.serial,
                label=self.label,
                state=self.state,
                done=self.done,
                total=self.total,
                progress_unit=self.progress_unit,
                message=self.shown_message(),
                stop_requested=self.stop_requested,
                source=self.source,
                safely_interruptible=self.safely_interruptible,
                resumes_where_it_stopped=self.resumes_where_it_stopped,
                persistable=self.persistable,
                summary=self.summary,
                clean=self.clean,
                chain=self.chain,
                kind=self.kind,
                step=self.step,
                rate=self.rate,
                remaining=self.remaining,
                cancelable=self.job.cancelable,
                retryable=self.job.retryable,
                priority=self.priority,
                held=self.state is JobState.PAUSED and not self.app_held,
                parent=None if self.parent is None else self.parent.serial,
                always_starts=self.always_starts,
            )

        def shown_message(self) -> str | None:
            """The row's message: its own, or -- a queued job held by its parent -- whom it waits for (#765).

            :returns: the message an observer is shown.
            """
            if self.message is None and self.parent is not None and self.state is JobState.QUEUED:
                return WAITING_FOR_MESSAGE.format(label=self.parent.label)
            return self.message

        def can_start(self) -> bool:
            """Whether this job is in line and nothing holds it: queued, and no parent it waits for (#765).

            :returns: ``True`` when the job may be chosen to run next.
            """
            return self.state is JobState.QUEUED and self.parent is None

        def unfinished(self) -> bool:
            """Whether this job still has somewhere to go.

            :returns: ``True`` unless it is done, failed or canceled -- a paused job is unfinished.
            """
            return self.state not in FINISHED_JOB_STATES

    class Control:
        """The engine's face to the one running job -- what satisfies
        :class:`~rehuco_core.tasks.JobControl`.

        Stopping is the job's own business: all the engine offers a running job is somewhere to put its
        progress, and a way to have its state written down while it runs (#736).

        **Satisfied structurally, not inherited**, like every other protocol implementer in this repo.
        Inheriting bought a checked ``@override`` back when the protocol had three members; with one,
        the same drift is caught where it matters anyway -- passing this to
        :meth:`~rehuco_core.tasks.TaskJob.run` fails type-checking with the exact parameter that
        disagrees. What inheriting costs is worse than what it bought: it would make the protocol's own
        method bodies live inherited code rather than the unreachable declarations they are everywhere
        else.

        Built per job, from inside :class:`TaskQueue`'s own body, which is why it takes its
        collaborators as plain arguments rather than reaching for the queue: a nested class cannot read
        an outer class's private members (name mangling resolves them against the *inner* class), while
        a callable written in the outer body closes over them correctly.

        :param condition: the queue's condition; guards ``entry``.
        :param entry: the job this control belongs to.
        :param notify: tells the queue's listeners that ``entry`` changed; called with the condition
            already held.
        :param keep: asks ``entry``'s job for its state and tells whoever keeps the queue on disk, answering whether
            it was written; called with the condition already held.
        """

        def __init__(
            self,
            condition: Condition,
            entry: TaskQueue.Entry,
            notify: Callable[[TaskQueue.Entry], None],
            keep: Callable[[TaskQueue.Entry], bool],
        ) -> None:
            self.__condition: Final = condition
            self.__entry: Final = entry
            self.__notify: Final = notify
            self.__keep: Final = keep

        def report(self, done: int, total: int | None = None) -> None:
            """Record how far this job has got and tell the listeners.

            :param done: units finished so far.
            :param total: units expected, or ``None`` for indeterminate.
            """
            with self.__condition:
                self.__entry.done = done
                self.__entry.total = total
                self.__notify(self.__entry)

        def begin(self, step: str | None) -> None:
            """Record which step this job is in, its progress started over, and tell the listeners (#738).

            :param step: the step, or ``None`` for one with no name.
            """
            with self.__condition:
                self.__entry.step = step
                self.__entry.done = 0
                self.__entry.total = None
                self.__entry.rate = None
                self.__entry.remaining = None
                self.__notify(self.__entry)

        def pace(self, rate: float | None, remaining: float | None) -> None:
            """Record how fast this job's step goes and tell the listeners (#738).

            :param rate: units a second, or ``None``.
            :param remaining: seconds left in the step, or ``None``.
            """
            with self.__condition:
                self.__entry.rate = rate
                self.__entry.remaining = remaining
                self.__notify(self.__entry)

        def capture(self) -> bool:
            """Ask this job for its state now, from its own run, and have the queue written (#736).

            :returns: ``False`` when the queue could not be written; see
                :meth:`~rehuco_core.tasks.JobControl.capture`.
            """
            with self.__condition:
                return self.__keep(self.__entry)

        def changed(self) -> None:
            """Tell the listeners this job's own say changed, from a fresh snapshot of it (#769)."""
            with self.__condition:
                self.__notify(self.__entry)

    def __init__(self, chains: ChainRegistry = DEFAULT_CHAIN_REGISTRY) -> None:
        self.__chains: Final = chains
        self.__condition: Final = Condition(RLock())
        self.__entries: list[TaskQueue.Entry] = []
        self.__listeners: list[TaskQueueListener] = []
        self.__next_serial = 0
        self.__running: dict[str | int, TaskQueue.Entry] = {}
        """The job each lane is inside right now, by lane -- at most one per lane, which is the whole of serial."""
        self.__stopping = False
        self.__autostart = True
        """Whether a job may start (#770); see :attr:`autostart`."""
        self.__workers: dict[str | int, Thread] = {}
        """The thread serving each lane that has had work lately; a worker takes itself out when it goes idle."""

    # region observation

    def add_listener(self, listener: TaskQueueListener) -> None:
        """Start telling ``listener`` about changes.

        Nothing is replayed: a listener attaching to a queue that already holds jobs seeds itself from
        :meth:`jobs` and is told about everything after that. Deliberately not the log bridge's
        replay-on-attach, because a queue's history *is* its current state -- there is no record of a
        job that was removed, and none is owed.

        :param listener: where changes go from now on.
        """
        with self.__condition:
            self.__listeners.append(listener)

    def remove_listener(self, listener: TaskQueueListener) -> None:
        """Stop telling ``listener`` about changes.

        A listener that is not attached is silently accepted, so teardown never has to ask first.

        :param listener: the listener to detach.
        """
        with self.__condition:
            self.__listeners = [attached for attached in self.__listeners if attached is not listener]

    def jobs(self) -> tuple[JobStatus, ...]:
        """Every job the queue holds, in its current order.

        :returns: a snapshot per job, oldest position first.
        """
        with self.__condition:
            return tuple(entry.status() for entry in self.__entries)

    def job(self, serial: int) -> TaskJob | None:
        """The job object behind one row (#497).

        For the surface that owns a kind of job and must reach one the queue rebuilt from disk -- to hand a
        restored save new data, or read what it wrote. Read only what the job documents as safe to read from
        another thread: its ``run`` may be executing.

        :param serial: which job, as returned by :meth:`enqueue` or :meth:`restore`.
        :returns: the job, or ``None`` when no row has that serial.
        """
        with self.__condition:
            entry = self.__entry(serial)
            return None if entry is None else entry.job

    @property
    def paused(self) -> bool:
        """Whether every unfinished job is paused.

        **Derived, and it gates nothing** ([[appendices.task-queue#pause-concept]]): dispatch reads
        per-job state only, and this exists so a surface can draw one Pause/Resume control over the
        queue rather than make the reader infer it from the rows. ``False`` on a queue holding nothing
        unfinished -- vacuously true would read as *the queue is held* to anyone drawing it, which is
        the opposite of what an empty queue means.
        """
        with self.__condition:
            return self.__paused_now()

    @property
    def autostart(self) -> bool:
        """Whether the queue starts its jobs (#770, [[appendices.task-queue#teardown]]).

        **The app's, never a user's control, and not a pause**: turned off, no job starts -- a queued one stays queued,
        and a waiting one stays waiting past the end of its wait, so the queue reads, and is written down, as it stood
        -- while every running job runs on. Turned on, each waiting job whose wait has ended goes back in line and the
        workers carry on. A job enqueued with ``always_starts`` starts all the same. ``True`` for a new queue, and
        never written down: it is about this session's quit, not the work.
        """
        with self.__condition:
            return self.__autostart

    @autostart.setter
    def autostart(self, value: bool) -> None:
        with self.__condition:
            if value is self.__autostart:
                return
            self.__autostart = value
            if value:
                # a worker that found nothing it could start has taken itself out since
                for entry in self.__entries:
                    if entry.state in (JobState.QUEUED, JobState.WAITING):
                        self.__ensure_worker(entry.lane)
            self.__line_changed()

    def hold_starts_if(self, ready: Callable[[tuple[JobStatus, ...]], bool]) -> bool:
        """Turn :attr:`autostart` off if ``ready`` says so of the rows, in one step (#770).

        One step, so no job starts, and no other caller turns starts on or off, between the look and the hold: a
        reader that looked, then held, could hold starts over a job started in between, or over a quit called off.

        :param ready: called under the queue's lock with the rows, as :meth:`jobs` answers them; it may read the
            queue again, but must not wait on another thread.
        :returns: whether starts are now held by this call.
        """
        with self.__condition:
            if not ready(self.jobs()):
                return False
            self.autostart = False
            return True

    # endregion

    # region the queue

    def enqueue(self, job: TaskJob, *, parent: int | None = None, always_starts: bool = False) -> int:
        """Accept ``job``, starting a worker thread for its chain if none serves it.

        The job's declarations -- :attr:`~rehuco_core.tasks.TaskJob.label`,
        :attr:`~rehuco_core.tasks.TaskJob.source`,
        :attr:`~rehuco_core.tasks.TaskJob.safely_interruptible`,
        :attr:`~rehuco_core.tasks.TaskJob.resumes_where_it_stopped` and
        :attr:`~rehuco_core.tasks.TaskJob.progress_unit` -- are read here and carried on
        every status from now on. All but one are read *only* here, because each answers a question
        about the row a reader is looking at, and an answer that changed while the job ran would
        rewrite it. ``source`` is the exception: it names where the work is rather than describing it,
        and :meth:`resync_sources` re-reads it when a rename has moved that place (#241).
        Whether it is a :class:`~rehuco_core.tasks.PersistableTaskJob` is settled here too, and a job
        that is one is asked for its state now, so that a queue written while it runs still holds it.
        So is its :attr:`~rehuco_core.tasks.TaskJob.priority` (#763), which only :meth:`lower_priority` changes
        afterward: the lowest number of a chain runs next, and a 0 asks the running job of another number to give way.

        **The caller's context is captured here and the job runs inside it**
        ([[appendices.task-queue#scopes]]): a thread does not inherit a context, so a job enqueued
        inside a document's log scope would otherwise log under nothing while working on that
        document. ``copy_context`` is generic -- this knows nothing about what is in the context, only
        that the caller's belongs to the work.

        **A job queued with a parent never starts before that parent has succeeded** (#765,
        [[appendices.task-queue#parent]]), in any chain: it stays queued, *Waiting for:* the parent, holding nobody up,
        and goes when the parent ends :attr:`~rehuco_core.tasks.JobState.DONE`. It is queued with the parent's number
        when its own is lower, and below it. A parent that has already succeeded holds nothing.

        :param job: the work to run.
        :param parent: the serial of the job it waits for, or ``None``.
        :param always_starts: whether it starts even while :attr:`autostart` is off (#770); never written down.
        :returns: the job's serial, for :meth:`cancel`, :meth:`move`, :meth:`remove` and the rest.
        :raises ValueError: if the job's chain belongs to no registered family (#563): two kinds of job would
            otherwise share a chain by spelling it alike, or a typo run one beside the work it should wait for. Also
            if ``parent`` names no job in the queue.
        :raises RuntimeError: if the queue has been shut down; shutdown is terminal, and silently
            accepting work that will never run would be worse than refusing it.
        """
        with self.__condition:
            held_by = None if parent is None else self.__entry(parent)
            if parent is not None and held_by is None:
                raise ValueError(f"Task {job.label!r} names the parent {parent}, which is not in the queue.")
            entry = self.__accept(job, parent=None if held_by is None or held_by.state is JobState.DONE else held_by)
            entry.always_starts = always_starts  # before the lock goes, so no worker has read it yet
            self.__line_changed()
            return entry.serial

    def resync_sources(self) -> None:
        """Re-read every job's :attr:`~rehuco_core.tasks.TaskJob.source` and announce the ones that
        moved (#241).

        **The one declaration that is not read once.** :attr:`~rehuco_core.tasks.TaskJob.label` and the
        rest are read at enqueue and never again, because an answer that changed while the job ran would
        rewrite a row a reader is looking at. ``source`` is different in kind: it is not a claim about
        the job, it is *where the work is*, and a rename moves that while the job runs. A row still
        naming the old path would send a reader to a folder that no longer exists -- which is exactly
        the confusion a rename-aware job exists to spare them.

        Called by whoever knows a rename happened, not discovered here: the queue never learns what a
        :class:`~rehuco_core.RenameCoordinator` is, and the app wires the coordinator's own
        notification to this. Every entry is re-read, finished ones included, since a done job's row
        names a path a reader may still click.

        Only the entries whose source actually changed are announced, so a rename touching nothing this
        queue holds is silent rather than a burst of identical updates.
        """
        with self.__condition:
            for entry in self.__entries:
                source = entry.job.source
                if source == entry.source:
                    continue
                entry.source = source
                self.__notify_updated(entry)

    def resync_label(self, serial: int) -> None:
        """Re-read a job's :attr:`~rehuco_core.tasks.TaskJob.label` and announce it when it is another: a move sent to
        another place with its copy kept is the same job, named after where it goes (#743). Called by whoever changed
        the job, as :meth:`resync_sources` is.

        :param serial: which job, as returned by :meth:`enqueue`.
        """
        with self.__condition:
            entry = self.__entry(serial)
            if entry is not None and entry.job.label != entry.label:
                entry.label = entry.job.label
                self.__notify_updated(entry)
                self.__tell_keepers(entry)
                for child in self.__entries:
                    if child.parent is entry and child.state is JobState.QUEUED:
                        self.__notify_updated(child)  # it says whom it waits for (#765)

    def resync_left(self, serial: int) -> None:
        """Re-read what a failed or canceled job left behind, and announce it when its row said otherwise (#743): one
        canceled while it was not running takes back what it left after its row said so.

        :param serial: which job, as returned by :meth:`enqueue`.
        """
        with self.__condition:
            entry = self.__entry(serial)
            if entry is None or entry.state not in (JobState.FAILED, JobState.CANCELED):
                return
            before = entry.summary
            TaskQueue.__read_left(entry)
            if entry.summary != before:
                self.__notify_updated(entry)
                self.__tell_keepers(entry)

    def pause(self, *, by_app: bool = False) -> None:
        """Ask every unfinished job to pause.

        **One pause concept, not two** ([[appendices.task-queue#pause-concept]]): this is
        :meth:`pause_job` applied to all of them, not a separate queue-wide flag that dispatch
        consults. Idempotent, and a job that never looks at its request runs to completion regardless
        -- pausing is a request the jobs honor, exactly as canceling is.

        A :attr:`~rehuco_core.tasks.JobState.WAITING` job is left waiting (#497): its wait is the job's own, and
        quitting pauses everything before the queue is written, so a save waiting for its share would otherwise
        come back held instead of landing by itself. :meth:`pause_job` holds one.

        **Whose hold it is** is kept, and written down (#763): the user's, by default, which nothing but a resume
        lifts; or, ``by_app``, the app's -- the pause a quit asks -- which :meth:`lower_priority` lifts too. A job
        someone already paused, or asked to, stays theirs.

        :param by_app: whether the app asks, rather than someone.
        """
        with self.__condition:
            with self.__watching_paused():
                for entry in self.__entries:
                    if entry.unfinished() and entry.state is not JobState.WAITING:
                        self.__request_stop(entry, StopRequest.PAUSE, by_app=by_app)
            self.__line_changed()

    def resume(self) -> None:
        """Put every *paused* job back in line.

        Deliberately narrower than :meth:`resume_job`: this is the inverse of :meth:`pause` and
        touches only jobs whose pending request is a pause. A cancel is never retracted in bulk --
        pressing Resume over a multi-selection to un-cancel something the user canceled earlier would
        be a surprise, and pointing at that one row with :meth:`resume_job` is how it is asked for. A
        :attr:`~rehuco_core.tasks.JobState.WAITING` job is left waiting for the same reason: its wait was not
        asked for, so it is not this one's to end.
        """
        with self.__condition:
            with self.__watching_paused():
                for entry in self.__entries:
                    if entry.stop_requested is StopRequest.PAUSE or entry.state is JobState.PAUSED:
                        self.__request_resume(entry)
            self.__line_changed()

    def pause_job(self, serial: int) -> None:
        """Ask one job to pause.

        Pausing the *running* job parks it and **lets the next one start** -- the queue does not stop
        because one job did. The request replaces any cancel already asked for
        ([[appendices.task-queue#pause-concept]]): a job is asked for one thing at a time, and the
        latest instruction is the one that counts.

        Whether resuming it continues or starts it over is the job's own
        :attr:`~rehuco_core.tasks.TaskJob.resumes_where_it_stopped`, carried on its status so a reader
        can be told the cost before paying it. A finished job, and a serial belonging to nothing, are
        both no-ops.

        :param serial: which job, as returned by :meth:`enqueue`.
        """
        with self.__condition:
            entry = self.__entry(serial)
            if entry is None or not entry.unfinished():
                return
            with self.__watching_paused():
                self.__request_stop(entry, StopRequest.PAUSE)
            self.__line_changed()

    def resume_job(self, serial: int) -> bool:
        """Tell one job to carry on, and say whether the stop was taken back in time.

        A **paused** job returns to :attr:`~rehuco_core.tasks.JobState.QUEUED` in the position it held
        and runs when its turn comes round: there is no force-start
        ([[appendices.task-queue#reorder]]). The queue runs exactly one job at a time per chain, so its order
        already answers *what runs next* -- to run a job now, :meth:`move` it to the top. A **waiting** job
        likewise goes back in line at once rather than when its wait ends: *try now* (#497).

        A **running** job is asked to take its pending stop back, and **the job answers**. If it has
        not acted on the request yet, it simply carries on as though nothing was asked -- which is
        what makes Cancel followed by Resume a recoverable mis-click rather than a lost job. If it has
        already begun stopping, the answer is ``False``: a pause that far along still costs only a
        re-entry, so the engine re-queues the job when it lands, while a cancel that far along may
        already have undone work, so it runs to its end and :meth:`retry` is the recovery.

        :param serial: which job, as returned by :meth:`enqueue`.
        :returns: ``True`` when there was nothing pending, or the job took it back cleanly; ``False``
            when the job was already stopping.
        """
        with self.__condition:
            entry = self.__entry(serial)
            if entry is None or not entry.unfinished():
                return False
            with self.__watching_paused():
                taken_back = self.__request_resume(entry)
            self.__line_changed()
            return taken_back

    def cancel(self, serial: int) -> bool:
        """Ask the job with ``serial`` to stop for good, and say whether the request was taken.

        A queued or paused job is canceled outright and never runs again -- and is told so, when it asked to be
        (:class:`~rehuco_core.tasks.AbandonableTaskJob`), to take back what an earlier run left. The running one is
        *told*, and stops wherever its work divides; what it undoes on the way is its own business. The
        request replaces any pause already asked for.

        A job that never looks at its request cannot be interrupted and is reported
        :attr:`~rehuco_core.tasks.JobState.DONE` when it returns: the request was never acted on, the
        work genuinely finished, and calling that *canceled* would report an intention rather than an
        outcome. The request is kept on the status either way, so nothing about it is lost.

        **A job past the point a cancel can take anything back refuses it** (#738,
        :attr:`~rehuco_core.tasks.TaskJob.cancelable`), running or not, and its row is left as it was: a paused one
        stays paused, to be resumed and finished. :meth:`remove` still drops such a row.

        A finished job, and a serial belonging to nothing, are both no-ops.

        :param serial: which job, as returned by :meth:`enqueue`.
        :returns: ``False`` when nothing was asked: the job refused, has finished, or is not in the queue.
        """
        with self.__condition:
            entry = self.__entry(serial)
            if entry is None or not entry.unfinished():
                return False
            with self.__watching_paused():
                taken = self.__request_stop(entry, StopRequest.CANCEL)
            self.__line_changed()
            return taken

    def move(self, serial: int, index: int) -> None:
        """Move a queued or paused job to position ``index``.

        Only a job in :data:`MOVABLE_JOB_STATES` moves: a running job cannot be made to have started
        later, and a finished one has no position left to matter. ``index`` is clamped into the run of
        movable jobs, so a job can never be placed ahead of the one already running -- that would
        promise an order the queue cannot deliver.

        **A move changes a job's turn among the jobs of its own number only** (#763): the lowest number of a chain
        runs first wherever its row is, so moving a job to the top runs it next only while no lower number is queued.

        **A job takes the jobs it holds along** (#765, [[appendices.task-queue#parent]]): its children and theirs move
        with it, right below it, in the order they had. A child is never placed above the job it waits for: moved up, it
        stops right below it.

        :param serial: which job, as returned by :meth:`enqueue`.
        :param index: where to put it, in the queue's own order; clamped as above.
        """
        with self.__condition:
            entry = self.__entry(serial)
            if entry is None or entry.state not in MOVABLE_JOB_STATES:
                return
            block = self.__tree((entry,))
            moving = {held.serial for held in block}
            rest = [held for held in self.__entries if held.serial not in moving]
            # the block's own slot bounds the move too, as the row itself did before its children moved with it
            slot = sum(1 for held in self.__entries[: self.__entries.index(entry)] if held.serial not in moving)
            movable = [position for position, held in enumerate(rest) if held.state in MOVABLE_JOB_STATES]
            lowest = min(movable[0], slot) if movable else slot
            highest = max(movable[-1] + 1, slot) if movable else slot
            target = min(max(index, lowest), highest)
            if entry.parent is not None:
                target = max(target, rest.index(entry.parent) + 1)  # never above the job it waits for (#765)
            before = tuple(held.serial for held in self.__entries)
            self.__entries = rest[:target] + block + rest[target:]
            order = tuple(held.serial for held in self.__entries)
            if order == before:
                return
            self.__notify(lambda listener: listener.jobs_reordered(order))
            self.__line_changed()  # which 0 is topmost names the one a running job gives way to

    def lower_priority(self, serial: int, priority: int) -> bool:
        """Lower the number of a job already in the queue, for a request of work a row already does, instead of adding
        a row (#763, [[appendices.task-queue#priority]]).

        **Never raised**: the row takes the lower of its number and ``priority``, so a later request never makes a job
        wait longer, and a job wanted more urgently runs sooner. A row the app held -- by quitting, or by a
        restore that brought it back held -- goes back in line; one someone paused stays held, and a waiting one stays
        waiting.

        **The jobs a child waits for take the number too** (#771, [[appendices.task-queue#parent]]): its parent,
        that one's parent, and so on up, each held by the same rule, so the child runs as soon as asked rather than
        after everything queued before its parent. Their other children keep their numbers. A running job takes it
        too, the row itself or a parent: a 0 queued later never stops it, and a pause, a quit or a restart of it
        loses nothing of what was asked. A child never has a lower number than its parent.

        :param serial: which job, as returned by :meth:`enqueue` or :meth:`restore`.
        :param priority: the number it is wanted with.
        :returns: ``False`` when the job has finished or is not in the queue, so the caller queues a new one.
        """
        with self.__condition:
            entry = self.__entry(serial)
            if entry is None or not entry.unfinished():
                return False
            with self.__watching_paused():
                self.__lower_with_parents(entry, priority)
            self.__line_changed()
            return True

    def remove(self, *serials: int) -> None:
        """Drop the named jobs from the queue.

        **The only way out** ([[appendices.task-queue#kept]]). Nothing is swept: a failed or canceled
        job is kept until someone says otherwise, because it is usually :meth:`retry`-able and
        dropping it silently would throw away the thing worth acting on.

        Removing the *running* job cancels it first, and it goes on running until it notices --
        stopping is cooperative, so a detached job may outlive its row, and one that refuses the cancel (#738) goes
        on without one. An unfinished job that is not running is told it was given up on, when it asked to be
        (:class:`~rehuco_core.tasks.AbandonableTaskJob`), and so is one whose run ends with work left; a finished one
        that holds something is told to give it back (:class:`~rehuco_core.tasks.ReleasableTaskJob`, #744). The engine
        drops its terminal notification rather than announce a job the caller has already removed.

        Serials belonging to nothing are ignored, so a caller never has to filter its selection.

        **A job that has not succeeded takes the jobs it holds with it** (#765, [[appendices.task-queue#parent]]): its
        children and theirs could never run. :meth:`removed_with` names them first, for a surface that asks.

        :param serials: which jobs, as returned by :meth:`enqueue`.
        """
        with self.__condition:
            wanted = {entry.serial for entry in self.__tree(self.__named(serials))}
            removed = tuple(entry.serial for entry in self.__entries if entry.serial in wanted)
            if not removed:
                return
            with self.__watching_paused():
                for entry in self.__entries:
                    if entry.serial in wanted and entry.state is JobState.RUNNING:
                        self.__request_stop(entry, StopRequest.CANCEL)
                    elif entry.serial in wanted and entry.unfinished():
                        self.__abandon(entry)
                    elif entry.serial in wanted:
                        self.__release(entry)
                self.__entries = [entry for entry in self.__entries if entry.serial not in wanted]
                self.__notify(lambda listener: listener.jobs_removed(removed))
            self.__line_changed()

    def removed_with(self, *serials: int) -> tuple[int, ...]:
        """Name the jobs :meth:`remove` would take along with the named ones (#765, [[appendices.task-queue#parent]]):
        their children and theirs, which a parent that has not succeeded holds.

        :param serials: which jobs, as returned by :meth:`enqueue`; serials belonging to nothing are ignored.
        :returns: the serials of the jobs that would go too, in the queue's own order; none of ``serials``.
        """
        with self.__condition:
            wanted = set(serials)
            return tuple(entry.serial for entry in self.__tree(self.__named(serials)) if entry.serial not in wanted)

    def keep(self, serial: int) -> bool:
        """Take a job's state now and have the queue written, for a step its enqueuer takes on its behalf before it
        runs -- a move reserving its place (#744) -- the way a running job asks through its
        :meth:`~rehuco_core.tasks.JobControl.capture`.

        :param serial: the job, as returned by :meth:`enqueue`.
        :returns: ``False`` when the job is no longer in the queue, or a listener that keeps the queue on disk could
            not write it; the step is then not to be taken.
        """
        with self.__condition:
            entry = self.__entry(serial)
            return entry is not None and self.__keep_running(entry)

    def fail(self, serial: int, reason: str) -> bool:
        """Fail a job still waiting for its turn, for an enqueuer that found, before it ran, that it cannot: a copy
        whose root's file could not be written (#739). Kept and retryable like any failure, and worded like one a
        :meth:`~rehuco_core.tasks.PersistableTaskJob.validate` refused.

        :param serial: the job, as returned by :meth:`enqueue`.
        :param reason: the sentence its row shows.
        :returns: ``False`` for a job not queued any more: one that started meets the cause itself.
        """
        with self.__condition:
            entry = self.__entry(serial)
            if entry is None or entry.state is not JobState.QUEUED:
                return False
            LOG.warning("Task cannot start: %s -- %s", entry.label, reason)
            with self.__watching_paused():
                entry.state = JobState.FAILED
                entry.message = reason
                self.__notify_updated(entry)
            self.__line_changed()
            return True

    def retry(self, serial: int) -> None:
        """Put a finished job back in line and run it **from the top**.

        Clears the error, the progress and the request, and calls
        :meth:`~rehuco_core.tasks.TaskJob.reset` so that even a job which would otherwise carry on
        starts over: **that reset is the whole difference between Retry and Resume**. What it discards
        is the job's own business -- the engine cannot see what it is throwing away, and does not need
        to.

        Re-entering a job blindly is safe because a job that changes anything guards its own
        re-entry -- a conversion refuses to start over a leftover backup
        ([[acquisition-tooling#convert-mechanics]]) rather than trust the caller not to ask twice.

        What a persistable job would be written down as is re-read here, so that a queue saved
        afterward never restores it to the very cursor Retry has just thrown away.

        A job that has not finished is a no-op: retrying something still running or still waiting has
        no meaning, and interpreting it as a restart would throw away work nobody asked to lose. So is one that says
        it is not to be run again (#743, :attr:`~rehuco_core.tasks.TaskJob.retryable`).

        :param serial: which job, as returned by :meth:`enqueue`.
        """
        with self.__condition:
            entry = self.__entry(serial)
            if entry is None or entry.unfinished() or not entry.job.retryable:
                return
            entry.job.reset()
            with self.__watching_paused():
                entry.state = JobState.QUEUED
                entry.done = 0
                entry.total = None
                entry.step = None
                entry.message = None
                entry.summary = None
                entry.clean = True
                entry.stop_requested = None
                entry.resume_requested = False
                entry.app_held = False
                self.__capture(entry)
                self.__ensure_worker(entry.lane)
                self.__notify_updated(entry)
            self.__line_changed()

    # endregion

    # region persistence

    def serialize(self) -> tuple[TaskQueueItem, ...]:
        """Write down every job that can be written down ([[appendices.task-queue#lifetime]]).

        **Everything persistable, including the finished ones.** Since jobs leave only when removed
        ([[appendices.task-queue#kept]]), dropping the done, failed and canceled ones at quit would be
        exactly the implicit removal that rule exists to prevent -- and it would take the retryable
        failures with it. A job that is not a :class:`~rehuco_core.tasks.PersistableTaskJob` is
        skipped; its row said so all along, through
        :attr:`~rehuco_core.tasks.JobStatus.persistable`.

        **The running job is written from what it last gave the queue**, never asked now:
        :meth:`~rehuco_core.tasks.PersistableTaskJob.capture_state` is specified as called only when
        the job is not running, so a queue written mid-run holds the running job as of its last safe
        moment rather than dropping it -- the last one it handed over itself
        (:meth:`~rehuco_core.tasks.JobControl.capture`, #736), or failing that the one from before it ran. The
        specified exit sequence -- pause, wait, save, shut down ([[appendices.task-queue#teardown]]) -- has
        nothing running by the time it saves, and it is the *structural* writes during a run, and a crash after
        one, that this is for.

        :returns: one item per persistable job, in the queue's own order.
        """
        with self.__condition:
            items: list[TaskQueueItem] = []
            for entry in self.__entries:
                if not entry.persistable:
                    continue
                if entry.state is not JobState.RUNNING:
                    self.__capture(entry)
                if entry.captured is None:
                    continue
                items.append(self.__item(entry, entry.captured))
            return tuple(items)

    def restore(
        self,
        items: Iterable[TaskQueueItem],
        registry: TaskJobRegistry,
        *,
        unfinished_state: JobState = JobState.PAUSED,
    ) -> tuple[int, ...]:
        """Bring a saved queue back, in the order it was saved in.

        **Unfinished jobs come back held and finished ones keep their state**, so a restarted app comes
        up with nothing running while a job added afterward starts immediately -- eligibility is
        per-job, and nothing restored is eligible. ``unfinished_state`` is the seam a *resume tasks on
        restart* setting turns; filtering *which* items come back at all is the caller's, which is why
        this takes a list it hands over rather than a file it opens.

        **An item this build cannot use is dropped, never fatal**: an unknown kind, one whose job
        refuses the state, or one that is not shaped like an item at all. A queue file from a newer
        build, or one naming a feature that has been removed, must not stop the app starting, so the
        loss is logged with a count and the rest of the queue comes back.

        **A child comes back only with its parent** (#765, [[appendices.task-queue#parent]]): one whose parent is not
        among the items above it that came back is dropped with it, its children too, and counted in the same line. A
        file from before #765 names no uid, and its jobs are given one and no parent.

        :param items: the saved items, oldest position first.
        :param registry: what turns each item's kind back into a job.
        :param unfinished_state: the state to revive unfinished work in; one of
            :data:`RESTORED_UNFINISHED_STATES`.
        :returns: the serial of each restored job, in order.
        :raises ValueError: if ``unfinished_state`` is not a state work can be restored in.
        :raises RuntimeError: if the queue already holds jobs, or has been shut down. This is a startup
            operation -- making it merge would invite a question about identity and order that nobody
            has asked.
        """
        if unfinished_state not in RESTORED_UNFINISHED_STATES:
            raise ValueError(f"Restored work cannot be revived in {unfinished_state}.")
        with self.__condition:
            if self.__stopping:
                raise RuntimeError("This task queue has been shut down.")
            if self.__entries:
                raise RuntimeError("This task queue already holds jobs; restore is a startup operation.")
            serials: list[int] = []
            by_uid: dict[str, TaskQueue.Entry] = {}
            dropped = 0
            for item in items:
                entry = self.__revive(item, registry, unfinished_state, by_uid)
                if entry is None:
                    dropped += 1
                    continue
                by_uid[entry.uid] = entry
                serials.append(entry.serial)
            if dropped:
                LOG.warning("%d saved task(s) could not be restored by this build and were dropped.", dropped)
            self.__line_changed()
            return tuple(serials)

    # endregion

    # region waiting and teardown

    def wait_until_idle(self, timeout: float = DEFAULT_SHUTDOWN_TIMEOUT) -> bool:
        """Wait until no job is running.

        The other half of a clean exit ([[appendices.task-queue#teardown]]): :meth:`pause` asks, this
        waits for the answer, and only then is the queue in a state worth writing down -- the running
        job has unwound to :attr:`~rehuco_core.tasks.JobState.PAUSED` and kept whatever it needs to
        carry on. Quitting is therefore *pause, wait, save, shut down*, not *cancel and hope*.

        Deliberately separate from :meth:`pause` rather than folded into it, because pausing from a
        dock must never block the thread drawing the dock. The caller decides where the waiting
        happens.

        :param timeout: how long to wait, in seconds.
        :returns: ``True`` when nothing is running, ``False`` when the wait ran out -- which means a
            job is ignoring its checkpoints, and the caller must decide whether to write what it has
            or wait longer.
        """
        with self.__condition:
            return self.__condition.wait_for(lambda: not self.__running, timeout)

    def shutdown(self, timeout: float = DEFAULT_SHUTDOWN_TIMEOUT) -> None:
        """Stop the workers, leaving every job as it stands ([[appendices.task-queue#teardown]]).

        Terminal: a queue that has been shut down accepts no more work. **It stops the engine, not the work**: a
        queued, paused or waiting job keeps its state, so what the exit sequence wrote down -- *pause, wait, save* --
        stays true whoever is listening, and a save waiting for its share comes back waiting (#497). A job still
        running, one that ignored the pause, is asked to pause again rather than canceled, so it keeps whatever it
        needs to carry on.

        Every worker is a **daemon** thread, so a job that ignores its checkpoints can never hold the
        process open past this -- the wait is what gives a cooperative job the chance to close what it
        opened, and a job that outlives it is logged rather than waited on forever. The wait is one deadline
        shared by every chain's worker, not one per thread: quitting must not take longer because more chains
        were busy.

        :param timeout: how long to wait for the running jobs to unwind, in seconds.
        """
        with self.__condition:
            self.__stopping = True
            with self.__watching_paused():
                for entry in self.__entries:
                    if entry.state is JobState.RUNNING:
                        self.__request_stop(entry, StopRequest.PAUSE, by_app=True)
            self.__condition.notify_all()
            workers = tuple(self.__workers.values())
            self.__workers.clear()
        deadline = monotonic() + timeout
        for worker in workers:
            worker.join(max(0.0, deadline - monotonic()))
        outlived = sum(1 for worker in workers if worker.is_alive())
        if outlived:
            LOG.warning("%d task(s) outlived the %.1fs shutdown wait and are still running.", outlived, timeout)

    # endregion

    # region internals

    # eleven, because a restored job is accepted with everything an earlier session left it holding; the
    # alternative is a second acceptance path that would have to keep the first one's invariants. Its locals are those
    # arguments.
    # pylint: disable-next=too-many-arguments,too-many-locals
    def __accept(
        self,
        job: TaskJob,
        *,
        label: str | None = None,
        state: JobState = JobState.QUEUED,
        done: int = 0,
        total: int | None = None,
        message: str | None = None,
        summary: str | None = None,
        clean: bool = True,
        priority: int | None = None,
        app_held: bool = False,
        uid: str | None = None,
        parent: TaskQueue.Entry | None = None,
    ) -> TaskQueue.Entry:
        """Take a job into the queue and tell the listeners, whether it is new or restored.

        Written once for both, because everything an enqueue does -- read the declarations, mint a
        serial, capture the caller's context, start the worker, announce the row -- a restore does too.
        The only difference is where the job starts from, which is what the keyword arguments carry.

        Called with the condition held.

        :param job: the work to hold.
        :param label: what to call it, for a restored job whose row was named in an earlier session;
            ``None`` to ask the job, which is what a new one does.
        :param state: the state to hold it in.
        :param done: units already finished.
        :param total: units expected, or ``None``.
        :param message: why it failed or what it waits for, for a job restored as failed or waiting; a waiting one
            is due at once.
        :param summary: what it found or left behind, for a job restored as over.
        :param clean: whether that left nothing to act on (#712).
        :param priority: its number, for a restored job whose row kept one; ``None`` to ask the job (#763).
        :param app_held: whether a job held is held by the app rather than by anyone's word (#763).
        :param uid: its identity across launches, for a restored job whose row kept one; ``None`` to mint one (#765).
        :param parent: the job it waits for until that one has succeeded, or ``None`` (#765); its number is raised to
            the parent's when it is lower.
        :returns: the entry now in the queue.
        :raises ValueError: if the job's chain belongs to no registered family.
        :raises RuntimeError: if the queue has been shut down.
        """
        if self.__stopping:
            raise RuntimeError("This task queue has been shut down.")
        chain = job.chain
        if chain is not None and self.__chains.family_of(chain) is None:
            raise ValueError(f"Task {job.label!r} declares the chain {chain!r}, which no chain family owns.")
        persistable = isinstance(job, PersistableTaskJob)
        number = job.priority if priority is None else priority
        entry = TaskQueue.Entry(
            serial=self.__next_serial,
            job=job,
            label=label if label else job.label,
            context=copy_context(),
            source=job.source,
            safely_interruptible=job.safely_interruptible,
            resumes_where_it_stopped=job.resumes_where_it_stopped,
            progress_unit=job.progress_unit,
            persistable=persistable,
            chain=chain,
            kind=job.kind if persistable else None,  # pyright: ignore[reportAttributeAccessIssue]
            state=state,
            done=done,
            total=total,
            message=message,
            due=monotonic() if state is JobState.WAITING else None,
            summary=summary,
            clean=clean,
            priority=number if parent is None else max(number, parent.priority),
            app_held=app_held,
            uid=uuid4().hex if uid is None else uid,
            parent=parent,
        )
        self.__next_serial += 1
        if isinstance(job, LeavingTaskJob):
            job.watch_left(partial(self.resync_left, entry.serial))
        self.__capture(entry)
        with self.__watching_paused():
            self.__entries.append(entry)
            index = len(self.__entries) - 1
            status = entry.status()
            if entry.state in (JobState.QUEUED, JobState.WAITING):
                self.__ensure_worker(entry.lane)
            self.__notify(lambda listener: listener.job_enqueued(status, index))
        return entry

    # its locals are what one saved item is read into, each checked once before `__accept` takes them all
    # pylint: disable-next=too-many-locals
    def __revive(
        self,
        item: TaskQueueItem,
        registry: TaskJobRegistry,
        unfinished_state: JobState,
        by_uid: dict[str, TaskQueue.Entry],
    ) -> TaskQueue.Entry | None:
        """Turn one saved item back into a job the queue holds.

        Reads the item defensively rather than trusting it: what arrives here came off disk, possibly
        from another build and possibly from an editor. Anything unreadable is one dropped row, which
        :meth:`restore` counts and logs.

        Called with the condition held.

        :param item: the saved item.
        :param registry: what turns its kind into a job.
        :param unfinished_state: the state to revive unfinished work in.
        :param by_uid: the jobs restored so far, by uid (#765): the only ones a child can wait for, so no saved link
            can close a loop.
        :returns: the entry, or ``None`` when this build cannot make one, or its parent did not come back.
        """
        kind = item.get("kind")
        state = item.get("state")
        if not isinstance(kind, str) or not isinstance(state, dict):
            return None
        comes_back, parent = self.__saved_parent(item.get("parent"), by_uid)
        if not comes_back:
            return None
        job = registry.create(kind, state)
        if job is None:
            return None
        saved = self.__saved_state(item.get("job_state"))
        if saved is None:
            return None
        # a wait is not a hold, so it comes back waiting and due now, whatever unfinished work is revived in (#497)
        restored = saved if saved in FINISHED_JOB_STATES or saved is JobState.WAITING else unfinished_state
        message = self.__saved_message(item, saved, restored)
        summary = item.get("summary") if saved in FINISHED_JOB_STATES else None
        done, total = self.__saved_progress(item, job)
        label = item.get("label")
        try:
            return self.__accept(
                job,
                label=label if isinstance(label, str) else None,
                state=restored,
                done=done,
                total=total,
                message=message if isinstance(message, str) else None,
                summary=summary if isinstance(summary, str) else None,
                # not clean only when a job that was over was saved as exactly that (#712): anything else reads as clean
                clean=saved not in FINISHED_JOB_STATES or item.get("clean") is not False,
                priority=self.__saved_priority(item.get("priority")),
                # held by the restart unless someone had held it (#763): a file from before then reads every hold so
                app_held=restored is JobState.PAUSED and not (saved is JobState.PAUSED and item.get("held") is True),
                uid=self.__saved_uid(item.get("uid"), by_uid),
                parent=parent,
            )
        except ValueError as error_raised:
            # a job class whose chain family this build no longer registers: one dropped row, never a failed start
            LOG.warning("A saved task could not be restored: %s", error_raised)
            return None

    @staticmethod
    def __saved_message(item: TaskQueueItem, saved: JobState, restored: JobState) -> object:
        """The row message a saved item comes back with: a failure's or a wait's, and a pause's only with the pause,
        since work revived queued looks again at what stopped it (#682).

        :param item: the saved item; a file the build before #497 wrote spells the message ``error``.
        :param saved: the state it was written in.
        :param restored: the state it comes back in.
        :returns: what was saved as its message, unchecked; ``None`` when none comes back.
        """
        kept = restored in (JobState.FAILED, JobState.WAITING) or restored is saved is JobState.PAUSED
        return item.get("message", item.get("error")) if kept else None

    @staticmethod
    def __saved_priority(value: object) -> int:
        """Read the number a saved item was written with (#763).

        :param value: whatever was under ``priority``.
        :returns: it, or :data:`~rehuco_core.tasks.PRIORITY_DEFAULT` when it is missing or no number a job can have
            -- a file from before #763, or one edited by hand.
        """
        if isinstance(value, int) and not isinstance(value, bool) and value >= PRIORITY_URGENT:
            return value
        return PRIORITY_DEFAULT

    @staticmethod
    def __saved_uid(value: object, by_uid: dict[str, TaskQueue.Entry]) -> str | None:
        """Read the uid a saved item was written with (#765).

        :param value: whatever was under ``uid``.
        :param by_uid: the jobs restored so far, by uid.
        :returns: it, or ``None`` to mint one: a file from before #765 names none, and one edited by hand may name one
            twice or name something else.
        """
        return value if isinstance(value, str) and value and value not in by_uid else None

    @staticmethod
    def __saved_parent(value: object, by_uid: dict[str, TaskQueue.Entry]) -> tuple[bool, TaskQueue.Entry | None]:
        """Find the job a saved item waits for (#765, [[appendices.task-queue#parent]]).

        :param value: whatever was under ``parent``.
        :param by_uid: the jobs restored so far, by uid: only one above the item can be its parent.
        :returns: whether the item comes back -- not when it names a parent that did not -- and the job it waits for,
            or ``None``: also for a parent that succeeded, which holds nothing whatever the file says.
        """
        if value is None:
            return True, None
        parent = by_uid.get(value) if isinstance(value, str) else None
        if parent is None:
            return False, None
        return True, None if parent.state is JobState.DONE else parent

    @staticmethod
    def __saved_state(value: object) -> JobState | None:
        """Read the state a saved item was written in.

        :param value: whatever was under ``job_state``.
        :returns: the state, or ``None`` when it names none -- a queue file from a build whose states
            were not these.
        """
        try:
            return JobState(value)
        except ValueError:
            return None

    @staticmethod
    def __saved_progress(item: TaskQueueItem, job: TaskJob) -> tuple[int, int | None]:
        """Read how far a saved item had got, if it is entitled to say.

        **The job's declaration wins over the file**: progress is restored only for a job that says it
        resumes where it stopped, because only such a job genuinely is as far along as its bar. One
        that starts over comes back at zero however far the file says it got.

        :param item: the saved item.
        :param job: the job just rebuilt from it.
        :returns: the units done and the units expected.
        """
        if not job.resumes_where_it_stopped:
            return 0, None
        done = item.get("done")
        total = item.get("total")
        return done if isinstance(done, int) else 0, total if isinstance(total, int) else None

    def __capture(self, entry: TaskQueue.Entry) -> None:
        """Ask a persistable job for its state, and keep it with the progress of the same moment.

        Called only where the job is demonstrably not running -- at enqueue, at restore, on retry, and
        from :meth:`serialize` for the jobs that are not the running one -- or where the running job asked
        for it from its own thread (:meth:`__keep_running`), which is the whole of the *called only when the
        job is not running, or from its own run* contract.

        A job that raises rather than answering keeps whatever was captured before it: the queue is
        still worth writing, and a state it could not produce is not one worth inventing.

        Called with the condition held.

        :param entry: the job to ask.
        """
        if not entry.persistable:
            return
        try:
            state = entry.job.capture_state()  # pyright: ignore[reportAttributeAccessIssue]
        except Exception:  # pylint: disable=broad-exception-caught
            LOG.exception("Task %r could not say what it would need to carry on; its last state stands.", entry.label)
            return
        entry.captured = TaskQueue.Captured(state=state, done=entry.done, total=entry.total)

    def __keep_running(self, entry: TaskQueue.Entry) -> bool:
        """Take a running job's state at its own request, and tell whoever keeps the queue on disk (#736).

        A job removed while it ran is no longer written down, so it is neither asked nor announced: telling a
        listener about a row it deleted would announce a job that, for anyone watching, no longer exists.

        Called on the job's worker thread, with the condition held.

        :param entry: the running job.
        :returns: ``False`` when a listener that keeps the queue on disk said it could not write it, or failed
            while being told; ``True`` otherwise, also when there was nothing to write or nobody to write it.
        """
        if not entry.persistable or self.__entry(entry.serial) is not entry:
            return True
        self.__capture(entry)
        return self.__tell_keepers(entry)

    def __tell_keepers(self, entry: TaskQueue.Entry) -> bool:
        """Have whoever keeps the queue on disk write it, with the state ``entry`` last handed over. Called with the
        condition held.

        :param entry: the job it is about.
        :returns: ``False`` when one could not write it, or failed while being told.
        """
        status = entry.status()
        written: list[bool] = []

        def tell(listener: TaskQueueListener) -> None:
            """Tell a listener that keeps the queue on disk, noting its answer -- a failure until it has answered."""
            if isinstance(listener, PersistingTaskQueueListener):
                written.append(False)
                written[-1] = listener.job_captured(status)

        self.__notify(tell)
        return all(written)

    @staticmethod
    def __item(entry: TaskQueue.Entry, captured: TaskQueue.Captured) -> TaskQueueItem:
        """Write one job down.

        :param entry: the job to write.
        :param captured: what it last handed over.
        :returns: the saved item.
        """
        item: TaskQueueItem = {
            "kind": entry.job.kind,  # pyright: ignore[reportAttributeAccessIssue]
            "label": entry.label,
            "job_state": entry.state.value,
            "state": captured.state,
            "message": entry.message,
            "summary": entry.summary,
            "clean": entry.clean,
            "priority": entry.priority,
            "uid": entry.uid,
        }
        if entry.parent is not None:
            item["parent"] = entry.parent.uid
        if entry.state is JobState.PAUSED and not entry.app_held:
            item["held"] = True
        if entry.resumes_where_it_stopped:
            item["done"] = captured.done
            item["total"] = captured.total
        return item

    def __validated(self, entry: TaskQueue.Entry) -> bool:
        """Ask a job whether it can still be started, just before starting it.

        **Before every start, not only after a restore**, so one rule covers the restored resource that
        is gone and the one deleted while its job waited in the queue. A job that objects is failed
        with its own sentence rather than given a state of its own -- a failure is kept and retryable,
        so fixing the cause and pressing Retry is the recovery. Not :attr:`~rehuco_core.tasks.JobState.WAITING`
        either: a refusal names something that will not pass by itself, and a wait is what a run reports.

        A job that raises out of ``validate`` is failed the same way: it has said it cannot start, and
        how it said so is not worth a second path ([[appendices.task-queue#failure]]).

        Called on the worker thread with the condition held.

        :param entry: the job about to run.
        :returns: ``True`` when it may start; ``False`` when it has been failed instead.
        """
        if not entry.persistable:
            return True
        try:
            reason = entry.job.validate()  # pyright: ignore[reportAttributeAccessIssue]
        except Exception as error:  # pylint: disable=broad-exception-caught
            LOG.error("Task could not be checked before starting: %s", entry.label, exc_info=error)
            reason = f"{type(error).__name__}: {error}"
        if reason is None:
            return True
        LOG.warning("Task refused to start: %s -- %s", entry.label, reason)
        with self.__watching_paused():
            entry.state = JobState.FAILED
            entry.message = reason
            self.__notify_updated(entry)
        return False

    def __entry(self, serial: int) -> TaskQueue.Entry | None:
        """Find the entry with ``serial``.

        :param serial: the job's serial.
        :returns: the entry, or ``None`` when no job has that serial (it was removed, or never
            existed).
        """
        for entry in self.__entries:
            if entry.serial == serial:
                return entry
        return None

    def __named(self, serials: Iterable[int]) -> list[TaskQueue.Entry]:
        """The jobs with these serials, in the queue's own order; serials belonging to nothing are left out.

        :param serials: the jobs' serials.
        :returns: their entries.
        """
        wanted = set(serials)
        return [entry for entry in self.__entries if entry.serial in wanted]

    def __tree(self, roots: Iterable[TaskQueue.Entry]) -> list[TaskQueue.Entry]:
        """The jobs ``roots`` hold, with their children and theirs (#765), in the queue's own order.

        Called with the condition held.

        :param roots: the jobs to start from.
        :returns: every one of them and every job held, at any depth, by one of them.
        """
        taken = {entry.serial for entry in roots}
        grown = True
        while grown:
            grown = False
            for entry in self.__entries:
                if entry.serial not in taken and entry.parent is not None and entry.parent.serial in taken:
                    taken.add(entry.serial)
                    grown = True
        return [entry for entry in self.__entries if entry.serial in taken]

    def __let_children_go(self, parent: TaskQueue.Entry) -> tuple[TaskQueue.Entry, ...]:
        """Drop the links of a parent that has succeeded, and make sure a worker serves each child's chain (#765).

        Called with the condition held.

        :param parent: the job that succeeded.
        :returns: the children it let go, for their rows to be announced.
        """
        children = tuple(entry for entry in self.__entries if entry.parent is parent)
        for child in children:
            child.parent = None
            if child.state is JobState.QUEUED:
                self.__ensure_worker(child.lane)
        return children

    def __lower_with_parents(self, entry: TaskQueue.Entry, priority: int) -> None:
        """Lower ``entry`` and the jobs it waits for to ``priority`` (#771), running ones included, so the number
        outlives a pause, a quit or a restart of any of them.

        Each takes the lower of its number and ``priority``: a child's number was no lower than its parent's, so it
        still is. **From the topmost one down**, since each row is announced, and written down, as it changes: a child
        written below its parent would come back from a crash with its parent's old number.

        Called with the condition held, inside :meth:`__watching_paused`.

        :param entry: the job asked for.
        :param priority: the number it is wanted with.
        """
        chain = [entry]
        while chain[-1].parent is not None:
            chain.append(chain[-1].parent)
        for held in reversed(chain):
            lowered = priority < held.priority
            held.priority = min(held.priority, priority)
            if held.state is JobState.PAUSED and held.app_held:
                self.__request_resume(held)
            elif lowered:
                self.__notify_updated(held)  # whoever keeps the queue on disk writes a number that changed

    def __paused_now(self) -> bool:
        """Work out whether the queue reads as paused.

        :returns: ``True`` when there is unfinished work and every bit of it is paused -- a waiting job aside,
            since :meth:`pause` leaves it waiting and the control it drives would otherwise never read *paused*.
        """
        unfinished = [entry for entry in self.__entries if entry.unfinished() and entry.state is not JobState.WAITING]
        return bool(unfinished) and all(entry.state is JobState.PAUSED for entry in unfinished)

    @contextmanager
    def __watching_paused(self) -> Iterator[None]:
        """Tell the listeners if the derived :attr:`paused` changed over the block.

        Every operation that can move a job in or out of
        :attr:`~rehuco_core.tasks.JobState.PAUSED` -- including a job unwinding on the worker thread
        -- runs inside this, which is what lets ``paused`` be derived without any caller having to
        remember to announce it. Sampled around the whole block rather than per job, so pausing eight
        jobs says so once.

        :yields: nothing; the block does the work.
        """
        before = self.__paused_now()
        yield
        after = self.__paused_now()
        if before != after:
            self.__notify(lambda listener: listener.queue_paused_changed(after))

    def __request_stop(self, entry: TaskQueue.Entry, request: StopRequest, *, by_app: bool = False) -> bool:
        """Ask one unfinished job to stop, the way its state allows.

        The running job is **told** -- the request is recorded inside it, and it acts wherever its work
        divides. A job that is not running has no request to act on: it never started, or it already
        stopped, so the engine settles it here and the job is never troubled -- and, settled, it keeps
        no request: :attr:`~rehuco_core.tasks.JobStatus.stop_requested` is only ever true of a job that
        has not yet obeyed ([[appendices.task-queue#pause-concept]]).

        A pause someone asks makes the hold theirs; one the app asks is the app's only on a job nobody held before
        (#763) -- a pause taken back too late to stop the job holds nothing of anyone's. A change of hold is announced,
        since it is written down.

        :param entry: the job to ask.
        :param request: what to ask of it.
        :param by_app: whether the app asks a pause, rather than someone.
        :returns: ``False`` for a cancel the job refused (#738), with nothing about the entry changed.
        """
        running = entry.state is JobState.RUNNING
        if request is StopRequest.CANCEL and not (entry.job.cancel() if running else entry.job.cancelable):
            return False
        app_held = entry.app_held
        if request is StopRequest.PAUSE and not by_app:
            entry.app_held = False
        elif request is StopRequest.PAUSE and entry.state is not JobState.PAUSED:
            held = entry.stop_requested is StopRequest.PAUSE and not entry.resume_requested
            entry.app_held = entry.app_held or not held
        entry.resume_requested = False
        if running:
            changed = entry.stop_requested is not request
            entry.stop_requested = request
            if request is StopRequest.PAUSE:
                entry.job.pause()
        else:
            changed = entry.stop_requested is not None
            entry.stop_requested = None
            if entry.state is JobState.WAITING:
                entry.due = None
                entry.message = None
            if request is StopRequest.CANCEL:
                # why a job paused itself is no longer true of a job nobody will resume (#682)
                entry.state = JobState.CANCELED
                entry.message = None
                changed = True
                self.__abandon(entry)
            elif entry.state in (JobState.QUEUED, JobState.WAITING):
                entry.state = JobState.PAUSED
                entry.message = None  # a queued job's is why it gave way, no longer true of a held one (#763)
                changed = True
        if changed or entry.app_held is not app_held:
            self.__notify_updated(entry)
        return True

    @staticmethod
    def __abandon(entry: TaskQueue.Entry) -> None:
        """Tell a job given up on that will not run again, if it asked to be told (#339); what it raises is logged.

        :param entry: the job canceled or removed.
        """
        if not isinstance(entry.job, AbandonableTaskJob):
            return
        try:
            entry.job.abandon()
        except Exception:  # pylint: disable=broad-exception-caught
            LOG.exception("%s could not take back what it left.", entry.label)

    @staticmethod
    def __release(entry: TaskQueue.Entry) -> None:
        """Tell a finished job whose row was removed, if it holds something (#744); what it raises is logged.

        :param entry: the job removed.
        """
        if not isinstance(entry.job, ReleasableTaskJob):
            return
        try:
            entry.job.release()
        except Exception:  # pylint: disable=broad-exception-caught
            LOG.exception("%s could not give back what it held.", entry.label)

    def __request_resume(self, entry: TaskQueue.Entry) -> bool:
        """Tell one job to carry on, and find out whether its stop was taken back in time.

        A job that is not running is simply put back in line -- the ``resume`` call is its chance to
        drop a request it has finished with, and its answer is about the stop that already happened,
        so it is not the answer this returns. Only the running job can genuinely refuse. A waiting job is put
        back in line now rather than when its wait ends (#497).

        :param entry: the job to tell.
        :returns: ``True`` when nothing was pending or the job took it back cleanly.
        """
        if entry.state in (JobState.PAUSED, JobState.WAITING):
            entry.job.resume()
            entry.state = JobState.QUEUED
            entry.stop_requested = None
            entry.resume_requested = False
            entry.app_held = False
            entry.due = None
            entry.message = None
            self.__ensure_worker(entry.lane)
            self.__notify_updated(entry)
            return True
        if entry.state is not JobState.RUNNING or entry.stop_requested is None:
            return True
        pending = entry.stop_requested
        if entry.job.resume():
            entry.stop_requested = None
            entry.resume_requested = False
            self.__notify_updated(entry)
            return True
        # too late to stop the unwind. A pause costs only a re-entry, so schedule one; a cancel may
        # already have undone work, so it stands and Retry is the recovery.
        entry.resume_requested = pending is StopRequest.PAUSE
        return False

    def __notify(self, call: Callable[[TaskQueueListener], None]) -> None:
        """Make one call on every attached listener.

        Called with the condition held, which is what keeps a row model from being told about an
        enqueue and a progress report in the opposite order to the one they happened in. Iterates a
        copy, so a listener that detaches itself while being told does not truncate the round.

        **A listener's exception is logged, never propagated** -- the same contract ``logging`` gives
        a broken handler, for the same two reasons. On the worker thread it would escape the loop and
        kill it, turning one bad observer into the silent stall this component must never produce:
        every queued job waiting forever on a thread that no longer exists. On a caller's thread it
        would raise out of an ``enqueue`` or a ``cancel`` that already happened, telling the caller an
        operation failed when it did not.

        :param call: what to say to each listener.
        """
        for listener in tuple(self.__listeners):
            try:
                call(listener)
            except Exception:  # pylint: disable=broad-exception-caught
                LOG.exception("A task-queue listener failed; detach it or fix it -- it was skipped.")

    def __notify_updated(self, entry: TaskQueue.Entry) -> None:
        """Tell the listeners that ``entry`` changed.

        :param entry: the entry to snapshot and report.
        """
        status = entry.status()
        self.__notify(lambda listener: listener.job_updated(status))

    def __ensure_worker(self, lane: str | int) -> None:
        """Start the thread serving ``lane`` if none is (#563).

        Lazy rather than started in ``__init__``: a queue nobody has given work to should not cost a thread, and a
        chain nobody has used yet should not either. Called with the condition held, wherever a job becomes
        :attr:`~rehuco_core.tasks.JobState.QUEUED`, so no eligible job ever waits in a lane nobody serves.

        :param lane: the chain, or an unchained job's serial.
        """
        if lane in self.__workers or self.__stopping:
            return
        worker = Thread(target=self.__work, args=(lane,), name=f"rehuco-task-queue:{lane}", daemon=True)
        self.__workers[lane] = worker
        worker.start()

    def __work(self, lane: str | int) -> None:
        """Take ``lane``'s jobs one at a time until the lane has been idle for a while, or shutdown.

        The whole of the serialization: one thread per lane, one job of it in flight, and the next one chosen only
        once the last has returned. **A paused job is simply not eligible** -- there is no queue-wide flag in this
        loop, which is what makes pausing one job leave the rest running. A thread that finds nothing for
        :data:`WORKER_IDLE_SECONDS` takes itself out, under the condition, so an enqueue that comes a moment later
        finds no worker registered and starts a fresh one rather than waking a thread that is leaving.

        **A lane holding a waiting job is never idle** (#497): its thread sleeps until the nearest wait ends,
        puts every job whose wait has ended back in line, and carries on -- the wait is timed here, where the
        lane's one thread already sleeps, rather than by a timer of its own.

        :param lane: the chain this thread serves, or an unchained job's serial.
        """
        while True:
            with self.__condition:
                next_due = self.__requeue_due(lane)
                entry = self.__next_queued(lane)
                if entry is None and not self.__stopping:
                    self.__condition.wait_for(
                        lambda: self.__stopping or self.__next_queued(lane) is not None,
                        WORKER_IDLE_SECONDS if next_due is None else next_due,
                    )
                    next_due = self.__requeue_due(lane)
                    entry = self.__next_queued(lane)
                if self.__stopping or (entry is None and next_due is None):
                    if self.__workers.get(lane) is current_thread():
                        del self.__workers[lane]
                    return
                if entry is None:
                    continue
                if not self.__validated(entry):
                    self.__line_changed()
                    continue
                with self.__watching_paused():
                    entry.state = JobState.RUNNING
                    entry.message = entry.stopped_for = None  # why it last gave way is over as it runs again (#763)
                    entry.giving_way = False
                    self.__running[lane] = entry
                    self.__notify_updated(entry)
                self.__preempt_for_urgent()
                control = TaskQueue.Control(self.__condition, entry, self.__notify_updated, self.__keep_running)
            self.__run(entry, control)

    def __next_queued(self, lane: str | int) -> TaskQueue.Entry | None:
        """Find the job ``lane`` runs next.

        **The lowest number first, and of equal numbers the topmost row** (#763,
        [[appendices.task-queue#priority]]): rows never move for it. Only a queued job counts, so one paused, failed,
        canceled or waiting holds back no job of any number -- nor does one still held by its parent (#765), which is
        passed over wherever its row is.

        :param lane: the chain, or an unchained job's serial.
        :returns: that queued entry of the lane, or ``None`` when there is none.
        """
        queued = (entry for entry in self.__entries if self.__startable(entry) and entry.lane == lane)
        return min(queued, key=lambda entry: entry.priority, default=None)

    def __startable(self, entry: TaskQueue.Entry) -> bool:
        """Whether ``entry`` may be started now: in line, nothing holding it, and :attr:`autostart` on unless it always
        starts (#770). A job that may not start asks no running job to give way either.

        Called with the condition held.

        :param entry: the job.
        :returns: ``True`` when a worker may choose it.
        """
        return entry.can_start() and (self.__autostart or entry.always_starts)

    def __line_changed(self) -> None:
        """Settle what a change to the line asks of the running jobs, then wake the workers (#763).

        Called with the condition held, at the end of every call that changes a job's state, number or place.
        """
        self.__preempt_for_urgent()
        self.__condition.notify_all()

    def __preempt_for_urgent(self) -> None:
        """Ask each running job to give way while a job of priority 0 is queued in its chain, and no longer (#763,
        [[appendices.task-queue#priority]]).

        A running 0 is never asked: one 0 never stops another. Only a queued 0 that can start asks, so one paused,
        failed, canceled, waiting or held by its parent (#765) stops nobody, and one canceled, removed or paused before
        the running job stopped takes the asking
        back. A wait that ends is put back in line only between two jobs, on the lane's own worker, so it never
        stops a job already running. A running job removed from the queue is left alone: it is being canceled.

        Called with the condition held.
        """
        for lane, running in self.__running.items():
            if self.__entry(running.serial) is not running:
                continue
            urgent = None
            if running.priority != PRIORITY_URGENT:
                urgent = next(
                    (
                        entry
                        for entry in self.__entries
                        if entry.lane == lane and self.__startable(entry) and entry.priority == PRIORITY_URGENT
                    ),
                    None,
                )
            if urgent is not None and not (running.giving_way and running.stopped_for == urgent.label):
                running.job.give_way()
                running.giving_way, running.stopped_for = True, urgent.label
            elif urgent is None and running.giving_way:
                running.job.go_on()
                running.giving_way = False

    def __requeue_due(self, lane: str | int) -> float | None:
        """Put every job of ``lane`` whose wait has ended back in line, and say how long until the next one's does.

        Called on the lane's worker with the condition held.

        :param lane: the chain, or an unchained job's serial.
        :returns: seconds until the nearest wait still running ends, or ``None`` when no job of the lane waits.
        """
        now = monotonic()
        nearest: float | None = None
        for entry in self.__entries:
            if entry.state is not JobState.WAITING or entry.lane != lane or entry.due is None:
                continue
            if not (self.__autostart or entry.always_starts):
                continue  # left waiting, its wait kept; turning autostart on brings a worker back for it (#770)
            if entry.due <= now:
                entry.state = JobState.QUEUED
                entry.due = None
                entry.message = None
                self.__notify_updated(entry)
            else:
                nearest = entry.due - now if nearest is None else min(nearest, entry.due - now)
        return nearest

    def __run(self, entry: TaskQueue.Entry, control: TaskQueue.Control) -> None:
        """Run one job to its outcome and record it, outside the lock.

        **The outcome is dropped if the entry was removed while it ran.** Stopping is cooperative, so
        :meth:`remove` can detach a running job that then goes on to notice; telling a listener that a
        row it deleted has just failed would be announcing a job that, as far as anyone watching is
        concerned, no longer exists.

        **One that ended with work left is then given up on** (#738): a job that refused the cancel, or was past the
        point of obeying it, and then paused, waited or failed will never run again, so it is told as an idle one is.

        **An unclean finish is logged even then** (#712): a job removed while it ran and finishing anyway may still
        have left something to act on, and with its row gone the log is the one place left to say so.

        **A paused outcome is reconciled against what was asked by the time it lands.** The job's raise
        and this recording are two moments with its own cleanup between them, and a request can arrive
        in the gap. A cancel that came after the pause wins, since recorded onto a parked job it would
        be stranded -- nothing ever picks a paused job up. A pause taken back too late to stop the
        unwind re-queues the job, because that costs one re-entry and nothing else. A **waiting** outcome yields
        to a stop asked for meanwhile in the same way: a cancel cancels it and a pause holds it, since either is
        the user's word and the wait was only the job's (#497). **A cancel the job took and then went past the point
        of obeying** (#738) wins over neither: the job has work left that only finishing settles. A job whose pause or
        wait a cancel turned into a cancel is given up on, as an idle one is: its run ended before the cancel came, so
        it took nothing back (#769).

        **A job that gave way goes back in line** (#763): a pause with no reason that nobody asked for, by a job asked
        to give way in this run, is recorded :attr:`~rehuco_core.tasks.JobState.QUEUED` with :data:`STOPPED_FOR_MESSAGE`
        -- also when the job it gave way to was taken out of the line as it unwound. Whatever the user asked meanwhile
        wins, as above, and a wait, a failure or a pause the job gave a reason for ends as it says. The request to give
        way is taken back at the end of every run, so none reaches the next.

        **A parent that succeeds lets its children go** (#765): their links are dropped before its own row is
        announced, so whoever writes the queue on that announcement writes them free, and each is announced after it.

        :param entry: the job to run.
        :param control: what it is handed.
        """
        state, message, retry_after = entry.context.run(self.__invoke, entry, control)
        with self.__condition:
            self.__running.pop(entry.lane, None)
            entry.job.go_on()
            entry.giving_way = False
            outcome = TaskQueue.__outcome_of(entry) if state is JobState.DONE else None
            if outcome is not None and not outcome.clean:
                entry.context.run(TaskQueue.__log_unclean, entry, outcome)
            if self.__entry(entry.serial) is entry:
                canceled = entry.stop_requested is StopRequest.CANCEL and entry.job.cancelable
                with self.__watching_paused():
                    if canceled and state in (JobState.PAUSED, JobState.WAITING):
                        state, message = JobState.CANCELED, None
                        self.__abandon(entry)  # its run ended before the cancel came, so it took nothing back (#769)
                    elif state is JobState.PAUSED and entry.resume_requested:
                        state, message = JobState.QUEUED, None
                        entry.stop_requested = None
                    elif state is JobState.PAUSED and entry.stop_requested is None:
                        state, message = TaskQueue.__paused_unasked(entry, message)
                    elif state is JobState.WAITING:
                        if entry.stop_requested is StopRequest.PAUSE:
                            state, message = JobState.PAUSED, None
                        else:
                            entry.due = monotonic() + retry_after
                    if state in (JobState.PAUSED, JobState.CANCELED, JobState.WAITING):
                        entry.stop_requested = None
                    entry.resume_requested = False
                    # a pause the job gave a reason for is held as one someone asked is, whoever asked meanwhile (#763)
                    entry.app_held = entry.app_held and not (state is JobState.PAUSED and message is not None)
                    entry.state = state
                    entry.message = message
                    entry.rate = entry.remaining = None
                    if state is JobState.DONE:
                        entry.step = None
                    entry.summary = None if outcome is None else outcome.summary
                    entry.clean = outcome is None or outcome.clean
                    TaskQueue.__read_left(entry)
                    let_go = self.__let_children_go(entry) if state is JobState.DONE else ()
                    self.__notify_updated(entry)
                    for child in let_go:
                        self.__notify_updated(child)
            elif state in (JobState.PAUSED, JobState.WAITING, JobState.FAILED):
                self.__abandon(entry)
            self.__line_changed()

    @staticmethod
    def __paused_unasked(entry: TaskQueue.Entry, reason: str | None) -> tuple[JobState, str | None]:
        """What a pause nobody asked for is recorded as (#763): a job that gave way goes back in line, saying for
        whom; any other is held.

        Called with the condition held.

        :param entry: the job that paused.
        :param reason: the reason it gave, or ``None``.
        :returns: the state and the message to record.
        """
        if reason is None and entry.stopped_for is not None:
            return JobState.QUEUED, STOPPED_FOR_MESSAGE.format(label=entry.stopped_for)
        return JobState.PAUSED, reason

    @staticmethod
    def __outcome_of(entry: TaskQueue.Entry) -> JobOutcome | None:
        """What a job that just finished says it found, if it reports one (#457).

        Defensive, like everything the engine asks of a job: a job whose report raises costs its own outcome, never
        the state the engine is about to record.

        :param entry: the finished job.
        :returns: its outcome; ``None`` for a job that reports none.
        """
        if not isinstance(entry.job, ReportingTaskJob):
            return None
        try:
            return entry.job.outcome
        except Exception as error:  # pylint: disable=broad-exception-caught
            LOG.warning("Task outcome could not be read: %s", entry.label, exc_info=error)
            return None

    @staticmethod
    def __read_left(entry: TaskQueue.Entry) -> None:
        """Have a failed or canceled row say what its job left behind, if it did (#743); what it raises is logged.
        Any other row is left as it is.

        :param entry: the job.
        """
        if entry.state not in (JobState.FAILED, JobState.CANCELED):
            return
        left: str | None = None
        if isinstance(entry.job, LeavingTaskJob):
            try:
                left = entry.job.left_behind
            except Exception as error:  # pylint: disable=broad-exception-caught
                LOG.warning("What a task left behind could not be read: %s", entry.label, exc_info=error)
        entry.summary, entry.clean = left, left is None

    @staticmethod
    def __log_unclean(entry: TaskQueue.Entry, outcome: JobOutcome) -> None:
        """Say once, in the log, that a job finished with something left to act on (#712).

        The engine says it whoever is listening: a row in the Tasks dock and a banner on the document that started the
        task are surfaces, and either may be closed. Run in the job's captured context, like its failure line, so the
        record is found from the Tasks dock, the document's log and the window's.

        :param entry: the finished job.
        :param outcome: what it said it found.
        """
        with LogScope.open(JobScope(entry.serial)):
            LOG.warning("Task finished with something to look at: %s -- %s", entry.label, outcome.summary)

    @staticmethod
    def __invoke(entry: TaskQueue.Entry, control: TaskQueue.Control) -> tuple[JobState, str | None, float]:
        """Call the job and turn however it ended into an outcome.

        Runs **inside the job's captured context**, which is why the failure is logged here rather than
        by the caller: a record written after the context was left would land under nothing, and the
        one place a failed job's detail is meant to be readable afterward is the log.

        **Opens the job's own scope**, nested inside whatever the caller's context already has open
        ([[appendices.task-queue#scopes]]): every record this job logs, including the failure line
        below, carries the document it was enqueued for *and* the job that made it, so a reader can
        find it from the Tasks dock, the document's own log, or the window's.

        The blanket catch is the point rather than a shortcut: a job is arbitrary caller code, and an
        exception escaping it must cost that job and nothing else -- a queue that stopped on the first
        failure would strand every job behind it ([[appendices.task-queue#failure]]).

        **A failure the code expects is one line** (#719): an :class:`OSError` -- the disk refusing -- or a
        :class:`~rehuco_core.tasks.JobFailed` -- the job refusing -- is logged at ERROR as the job's label and the
        message, with no traceback, since the message is all there is to say. Anything else is a bug in rehuco and is
        logged at ERROR with its traceback, to be fixed. The row's text is ``Type: message`` either way.

        **Returning normally is** :attr:`~rehuco_core.tasks.JobState.DONE`, stop request or not. A job
        that never looked was never stopped, and the work it did is finished; the request survives on
        :attr:`~rehuco_core.tasks.JobStatus.stop_requested`, where it describes what was asked without
        overwriting what happened.

        :param entry: the job being run.
        :param control: what it was handed.
        :returns: the state it ended in, the failure text for a failed job or the reason for a waiting or self-paused
            one, and how long a waiting one waits, in seconds.
        """
        with LogScope.open(JobScope(entry.serial)):
            try:
                entry.job.run(control)
            except JobCanceled:
                LOG.debug("Task canceled: %s", entry.label)
                return JobState.CANCELED, None, 0.0
            except JobPaused as paused:
                if paused.reason is None:
                    LOG.debug("Task paused: %s", entry.label)
                else:
                    LOG.info("Task paused: %s -- %s", entry.label, paused.reason)
                return JobState.PAUSED, paused.reason, 0.0
            except JobWaiting as waiting:
                LOG.info("Task waiting: %s -- %s", entry.label, waiting.reason)
                return JobState.WAITING, waiting.reason, waiting.retry_after
            except (OSError, JobFailed) as error:
                LOG.error("Task failed: %s -- %s", entry.label, error)
                return JobState.FAILED, f"{type(error).__name__}: {error}", 0.0
            except Exception as error:  # pylint: disable=broad-exception-caught
                # a bug in rehuco: its traceback is what fixes it
                LOG.error("Task failed: %s", entry.label, exc_info=error)
                return JobState.FAILED, f"{type(error).__name__}: {error}", 0.0
        return JobState.DONE, None, 0.0

    # endregion
