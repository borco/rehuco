"""What a task-queue job is, and what one is handed while it runs ([[appendices.task-queue#jobs]]).

The vocabulary the engine and its clients share, kept apart from
:mod:`~rehuco_core.tasks.task_queue` so that a client writing a job -- a checksum run, a scan, a
conversion -- imports what a job *is* without importing the machinery that runs one.

Grouped rather than split one class per file because none of these means anything on its own: a state
is the state of a job, a control is what that job is handed, a status is that job seen from outside,
and the two exceptions are how a job reports that it stopped.
"""

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final, Protocol, runtime_checkable

from .chain_registry import DISK_FAMILY, LIBRARY_FAMILY


@dataclass(frozen=True)
class JobScope:
    """What a job's own log records are opened under while it runs ([[appendices.task-queue#scopes]]).

    A serial, wrapped rather than used bare, so it is never confused with another integer-keyed
    :class:`~borco_core.logging.log_scope.LogScope` -- the engine opens one of these nested inside the context
    captured at enqueue, so a job's records carry both the thing it was enqueued for and the job that
    made them.

    :param serial: the job's serial, as minted by :meth:`~rehuco_core.tasks.TaskQueue.enqueue`.
    """

    serial: int


class JobState(StrEnum):
    """Where a job is in its life ([[appendices.task-queue#jobs]]).

    Seven, not four: :attr:`PAUSED` is a state of the *job*, because a job asked to pause does not stop
    the moment it is asked -- it stops where it chose to, and until it gets there it is genuinely
    still running. Collapsing the two would make a job that has not yielded yet indistinguishable from
    one that has. :attr:`WAITING` is the job saying *not now* (#497), which is neither a hold the user
    placed nor a failure.
    """

    QUEUED = "queued"
    """Accepted, waiting its turn. Queued and *scheduled* are the same concept, which is why there is
    no state for the second: a resumed job is queued like any other
    ([[appendices.task-queue#reorder]])."""

    RUNNING = "running"
    """A worker thread is inside this job's ``run``. At most one job of each :attr:`TaskJob.chain` is ever in
    this state (#563), and the running ones are the only jobs the engine ever calls :meth:`TaskJob.pause`,
    :meth:`TaskJob.resume` or :meth:`TaskJob.cancel` on."""

    PAUSED = "paused"
    """Asked to pause, and it obeyed: its ``run`` has *returned* and the next job was free to start.
    Resuming calls ``run`` again, and whether that continues or starts over is the job's own
    :attr:`TaskJob.resumes_where_it_stopped`. Not terminal -- a paused job is unfinished work still
    holding its place in the order."""

    WAITING = "waiting"
    """Cannot proceed now, for a reason that will pass -- a share that does not answer, a lock someone else
    holds (#497). Its ``run`` raised :class:`JobWaiting` and returned; the engine puts it back in line when the
    wait it named is over, or at once when it is resumed. Unfinished and not eligible to run, like
    :attr:`PAUSED`, but not a hold anybody placed: resuming everything leaves it be."""

    DONE = "done"
    """Returned without raising. A job that finished is done even if a stop was asked for: the request
    was never acted on, and reporting an outcome the work did not have would describe an intention."""

    FAILED = "failed"
    """Raised. The exception is kept as :attr:`JobStatus.message` and written to the log; the queue then
    starts the next job ([[appendices.task-queue#failure]]). Kept rather than swept, because a failure
    is usually retryable -- see :meth:`~rehuco_core.tasks.TaskQueue.retry`."""

    CANCELED = "canceled"
    """Stopped on request -- either before it ever ran, or by the job obeying one."""


FINISHED_JOB_STATES: Final = frozenset({JobState.DONE, JobState.FAILED, JobState.CANCELED})
"""The states a job never leaves on its own.

What :meth:`~rehuco_core.tasks.TaskQueue.retry` acts on and what everything else refuses to act on.
:attr:`JobState.PAUSED` is deliberately not among them: a paused job is unfinished, is what a stop
request still applies to, and is what shutdown must still cancel."""


class StopRequest(StrEnum):
    """What a job has been asked to do about stopping ([[appendices.task-queue#pause-concept]]).

    **One slot, not two flags.** A job is asked for at most one thing at a time and the latest
    instruction replaces the one before it, so asking a canceling job to pause *downgrades* the
    request rather than leaving two contradictory ones for a checkpoint to arbitrate. Two independent
    booleans could express "cancel and pause", which is not a state anybody can act on and not a
    state any surface can draw.
    """

    PAUSE = "pause"
    """Stop, and keep whatever you need to carry on. Resumable."""

    CANCEL = "cancel"
    """Stop for good. Whatever the job undoes on the way out is the job's own business."""


PROGRESS_UNIT_BYTES: Final = "bytes"
"""What a job counting the bytes it has read or written declares (#248).

**Names rather than an enumeration**, so that a job this package has never heard of can declare a unit
of its own and a surface that does not recognize it still draws something honest. This and the two below are
what the jobs shipped here count, and they exist so that neither side spells the string by hand."""

PROGRESS_UNIT_RESOURCES: Final = "resources"
"""What a job counting whole resources declares (#248)."""

PROGRESS_UNIT_IMAGES: Final = "images"
"""What a job counting a resource's images declares (#323)."""

DISK_CHAIN: Final = DISK_FAMILY.chain()
"""The chain every job that has not thought about it runs in (#563, [[appendices.task-queue#serial]]).

One name for *this machine's disks*, so the jobs that hash, scan and convert keep taking turns as they always have.
A job that knows the one resource it would hammer -- a save knows its server -- declares a chain of its own, built by
a family it registered (:class:`~rehuco_core.tasks.ChainRegistry`)."""

LIBRARY_CHAIN: Final = LIBRARY_FAMILY.chain()
"""The one chain every library scan and every rebalance of a root's buckets takes turns in (#681): a rebalance asked
for while a scan runs waits for it to end or be paused, and two never move one tree at once."""

PRIORITY_URGENT: Final = 0
"""What a job the user asked for and waits on is given (#763, [[appendices.task-queue#priority]]): a checksum verify
or generate of one record, a move within one volume. The one number the engine compares with: a queued job of it asks
the running job of its chain to give way."""

PRIORITY_DEFAULT: Final = 5
"""What every job not given another number is (#763): a copying move, a sweep, a library scan, a save."""

PRIORITY_LOW: Final = 10
"""For a job queued in bulk, that may wait behind what is asked one at a time (#763): an import's conversions."""

PRIORITY_BACKGROUND: Final = 15
"""For a job the app queues by itself, that nobody waits on (#763): a root scan after a catalog opened."""

PRIORITY_IDLE: Final = 20
"""For what is done when there is nothing else to do (#804): the scan of a record closed with images left."""


class JobCanceled(Exception):
    """Raised out of a job to report that it obeyed a cancel.

    An exception rather than a return value: a job is a call stack several frames deep when it
    notices, and every frame between would otherwise need a "and if it said stop, stop" branch. The
    engine catches it and records :attr:`JobState.CANCELED`, so a job may let it escape -- and must
    not swallow it, since a caught-and-ignored cancelation is a job that cannot be stopped at all.
    """


class JobWaiting(Exception):
    """Raised out of a job to report that it cannot do its work *now*, for a reason that will pass (#497).

    The same shape as :class:`JobPaused`; the engine records :attr:`JobState.WAITING` and puts the job back in
    line after ``retry_after`` seconds. For a job whose obstacle is outside the app -- a share switched off, a
    lock another machine holds -- so its row says what it waits for instead of reading as a failure the user
    must retry by hand.

    :param reason: what the job waits for, as the sentence a row shows.
    :param retry_after: how long to wait before trying again, in seconds.
    """

    def __init__(self, reason: str, retry_after: float) -> None:
        super().__init__(reason)
        self.reason: Final = reason
        self.retry_after: Final = retry_after


class JobPaused(Exception):
    """Raised out of a job to report that it obeyed a pause.

    The same shape as :class:`JobCanceled`, for the same reason, differing only in what the engine
    records: :attr:`JobState.PAUSED`, which is resumable rather than terminal.

    **Pausing returns rather than parks** ([[appendices.task-queue#cursor]]). A paused job's ``run``
    has unwound and the worker thread has gone on to the next job; resuming calls ``run`` again and the
    job carries on from whatever it kept for itself.

    **A job may pause itself, saying why** (#682): a scan that met a challenge page, or a disk that filled, cannot go
    on until someone acts, which is neither a failure to retry nor a wait that passes by itself. Its reason becomes
    the row's :attr:`JobStatus.message`, kept in the saved queue, and goes when the job is resumed or canceled. A
    pause asked from outside carries none.

    :param reason: why the job paused itself, as the sentence a row shows; ``None`` for a pause it was asked for.
    """

    def __init__(self, reason: str | None = None) -> None:
        super().__init__(reason)
        self.reason: Final = reason


class JobFailed(Exception):
    """Raised out of a job to report a failure its code expects: a refusal of its own, not a crash (#719).

    A root not mapped on this machine, a record changed on disk since it was read, a file this build cannot read: the
    job ends failed with the message as its row's sentence, and the engine logs it as one line at ERROR, no traceback.
    An :class:`OSError` is logged the same way, since it is the disk's refusal; anything else is a bug in rehuco and
    keeps its traceback ([[appendices.task-queue#failure]]).

    Raised ``from`` the error it reports, where there is one, so the cause is still there for a reader of the code.
    """


@runtime_checkable
class JobControl(Protocol):
    """What a running job is handed: the way to say how far it has got, and to have what it keeps written down.

    Nothing here is about stopping, because **stopping is not the engine's business**
    ([[appendices.task-queue#job-responsibility]]). A job holds its own stop request, decides where
    its work divides, and decides what obeying costs; the engine only needs to be told about progress,
    which it cannot observe and a view cannot draw without -- how far, and for a job whose work has steps, which
    step and how fast (#738) -- and, for a job that is written down, when its state is worth writing while it runs
    (#736), which only the job can know.

    Called on the worker thread, from inside the job's own ``run``.
    """

    def report(self, done: int, total: int | None = None) -> None:
        """Say how far this job has got.

        :param done: units finished so far, in whatever unit this job counts -- **which unit that is,
            the job says once**, in :attr:`TaskJob.progress_unit` (#248). Nothing here converts,
            labels or scales it.
        :param total: units expected in all, or ``None`` when the job cannot say -- a scan that
            discovers as it walks genuinely does not know, and an honest *indeterminate* is what a
            view can draw. Deliberately not a percentage: only the job knows what it is counting.
        """

    def begin(self, step: str | None) -> None:
        """Say which step of its work this job is in now, and start its progress over (#738).

        Every figure belongs to the step it was reported in, so the units done and expected, the rate and the
        remaining time all start afresh. A job whose work is one step never calls this.

        :param step: the step, as :attr:`JobStatus.step` carries it; ``None`` for a stretch with no name.
        """

    def pace(self, rate: float | None, remaining: float | None) -> None:
        """Say how fast this step goes, and how long is left of it (#738).

        The job works both out, since only it knows which of its units were work and which it passed over
        (:class:`~rehuco_core.tasks.TransferPace` does the arithmetic). Kept until the next call, the next step or
        the end of the run, so it is worth calling when the figures change rather than beside every report.

        :param rate: units a second, or ``None`` while nothing can be said.
        :param remaining: seconds left in this step, or ``None`` likewise.
        """

    def capture(self) -> bool:  # pyright: ignore[reportReturnType]
        """Hand this job's state over now, from its own ``run``, and have the queue written (#736).

        **The one moment a running job is asked for its state**
        ([[appendices.task-queue#lifetime]]): between two of its phases, or just before it makes something it will
        later claim as its own, where nothing in it is changing because the thread that changes it is the one
        asking. The engine calls :meth:`~rehuco_core.tasks.PersistableTaskJob.capture_state` here, on this thread,
        keeps what it answers with the progress of the same moment, and tells whoever keeps the queue on disk -- so
        a crash after this call comes back to this state rather than to the one from before the job ran.

        A job that is not written down may call it too; nothing happens.

        :returns: ``False`` when whoever keeps the queue on disk could not write it, so a job about to make
            something a crash must find named can wait rather than go on unrecorded; ``True`` otherwise, also when
            nobody keeps this job on disk.
        """

    def changed(self) -> None:
        """Say that what this job says of itself changed -- whether a cancel can still take it back (#769).

        The engine reads it again and tells whoever watches, so a view offering Cancel follows the job at once
        rather than at its next report. Called with none of the job's own locks held.
        """


@runtime_checkable
class TaskJob(Protocol):
    """One unit of slow work the queue runs ([[architecture-design#components]]).

    **The job class is the unit of responsibility** ([[appendices.task-queue#job-responsibility]]).
    The engine schedules, orders and records; everything about *stopping* belongs here. A job holds
    its own stop request, chooses where its work divides, decides whether a stop can still be taken
    back, and owns whatever it keeps between runs. A new kind of resumable work is a new class, not a
    new engine feature.

    Most jobs should inherit :class:`~rehuco_core.tasks.TaskJobBase`, which implements the whole stop
    protocol over one request slot and offers the ``checkpoint`` that raises. Implementing this
    directly is supported and is what a job with genuinely different stop semantics does.

    **Threading.** ``run`` executes on the worker thread. :meth:`pause`, :meth:`resume` and
    :meth:`cancel` are called from whichever thread asked -- the GUI thread, in practice -- **while
    that** ``run`` **is executing**, and only ever on the one job that is running. A job that keeps
    mutable stop state therefore owns its own locking; :class:`~rehuco_core.tasks.TaskJobBase` does
    this and is the reason it exists. :attr:`label` and the other declarations are read once at
    enqueue, and :meth:`reset` is called only on a job that has finished, so neither ever overlaps
    ``run``. :attr:`source` is the exception on both counts: it is re-read whenever
    :meth:`~rehuco_core.TaskQueue.resync_sources` is called, **which does overlap** ``run``, so a job
    whose source can move must answer from something safe to read on another thread -- a
    :class:`~rehuco_core.ResourceLocation` is exactly that, and is why it holds one.
    """

    @property
    def label(self) -> str:  # pyright: ignore[reportReturnType]
        """How this job is named to a reader, e.g. ``"Verify checksums - Sculpting Series"``.

        Read once, when the job is enqueued, and carried on every :class:`JobStatus` from then on: a
        label that changed while the job ran would rewrite a row a reader is looking at.
        """

    @property
    def source(self) -> Path | None:
        """Where this job's work **is** -- the ``.rehu`` it is about, or ``None`` for work about no one
        resource.

        The job's own declaration rather than something the enqueuer passes alongside, so there is one
        answer and nothing to keep in step.

        **The one declaration that may change while the job runs** (#241). Everything else here is read
        once at enqueue, because an answer that moved would rewrite a row a reader is looking at; this
        one is not a claim about the job but a location, and a rename moves locations under running
        work. A job that follows its resource returns its
        :class:`~rehuco_core.ResourceLocation`'s current path from here, and
        :meth:`~rehuco_core.TaskQueue.resync_sources` is how the queue is told to look again. A job that
        does not care answers the same path forever and costs nothing.
        """

    @property
    def safely_interruptible(self) -> bool:  # pyright: ignore[reportReturnType]
        """Whether stopping this job part-way leaves nothing behind.

        ``True`` for work that only reads, or only writes files it would rewrite from scratch anyway.
        ``False`` for work that is part-way through changing something when it stops.

        **Distinct from *revertible*.** A conversion undoes itself when it fails
        ([[acquisition-tooling#convert-mechanics]]) and is still not safely interruptible: it has
        touched the directory. Read once at enqueue and carried on :class:`JobStatus`, so a surface
        can warn before stopping one.
        """

    @property
    def resumes_where_it_stopped(self) -> bool:  # pyright: ignore[reportReturnType]
        """Whether pausing this job keeps the work already done.

        Deliberately named for the **consequence** rather than the mechanism: nothing outside the job
        class may assume there is anything kept between runs at all. This answers the only question a
        surface has a legitimate interest in -- *will pausing this cost the work done so far?* -- so a
        dock can say so before someone pauses a forty-minute sweep that will start again.

        **Starting over is a supported answer, not a defect.** A verify job that records only which
        manifest it checks against is correct; pausing and resuming it is wasteful rather than wrong.
        """

    @property
    def progress_unit(self) -> str:  # pyright: ignore[reportReturnType]
        """What this job's :meth:`JobControl.report` counts, e.g. :data:`PROGRESS_UNIT_BYTES` -- or
        ``""`` for a job with no progress worth showing (#248).

        **The job is what knows.** ``done`` and ``total`` are bare numbers, so a run hashing four
        gigabytes and a sweep over forty resources are indistinguishable to anything downstream; a
        surface handed both would have to guess, and would draw one of them wrong. This is the fact that
        makes them tellable apart, and it is the job's own for the same reason ``source`` and
        ``resumes_where_it_stopped`` are ([[appendices.task-queue#job-responsibility]]).

        **A unit, not a rendering.** Nothing here says how wide a bar is, what a byte count is spelled
        as, or whether anything is drawn at all -- this package has no view in it and gains no
        formatting dependency ([[appendices.task-queue#home]]). It says what is being counted, and a
        surface decides what to do about that. ``""`` is the honest answer for a job whose progress is
        one step: a bar that jumps from empty to full says nothing a state column does not.

        Read once at enqueue and carried on every :class:`JobStatus`, like every declaration here but
        :attr:`source`.
        """

    @property
    def chain(self) -> str | None:
        """Which jobs this one takes turns with (#563, [[appendices.task-queue#serial]]).

        Jobs sharing a chain run one after another, in the queue's order; jobs in different chains run at the same
        time. ``None`` is **unchained**: the job runs as soon as it is accepted, beside whatever else is running.

        **The job is what knows which resource it would hammer.** Serialization exists so ten hashes against one
        disk do not run at once, not so a save to a share waits behind them -- so the key is the job's own
        declaration, named for the resource: :data:`DISK_CHAIN` for this machine's disks, a server's name for a save
        to it. There is still no number to raise: parallelism comes from distinct chains, never from a count.

        **A key a family built** (:class:`~rehuco_core.tasks.ChainFamily`): the queue refuses a chain whose family
        was never registered, so two kinds of job cannot share a chain by spelling it alike, nor a typo run a job
        beside the work it was meant to wait for.

        Read once at enqueue and carried on every :class:`JobStatus`. Not persisted: a rebuilt job declares it again.
        """

    @property
    def priority(self) -> int:  # pyright: ignore[reportReturnType]
        """How soon this job runs among the queued jobs of its chain: the lower number first, and of equal numbers the
        topmost row (#763, [[appendices.task-queue#priority]]). :data:`PRIORITY_DEFAULT` unless whoever made it said
        otherwise; a job of :data:`PRIORITY_URGENT` asks the running job of its chain to :meth:`give_way`.

        Read once at enqueue, then kept by the queue, which may lower it
        (:meth:`~rehuco_core.tasks.TaskQueue.lower_priority`) and writes it down.
        """

    @property
    def cancelable(self) -> bool:  # pyright: ignore[reportReturnType]
        """Whether a cancel can still take anything back (#738, [[appendices.task-queue#jobs]]).

        ``False`` once only finishing is safe: a move whose original stopped being a record. **Read live**, at every
        snapshot and before an idle job is canceled, from whichever thread asks and with the queue's lock held, so it
        answers from memory and never calls the queue.
        """

    @property
    def retryable(self) -> bool:  # pyright: ignore[reportReturnType]
        """Whether running this job again, once its row is over, does anything worth doing (#743,
        [[appendices.task-queue#kept]]).

        ``False`` when it would undo or repeat what something else did since: a move another place was chosen over.
        :meth:`~rehuco_core.tasks.TaskQueue.retry` then does nothing, and no surface offers it. Read live, as
        :attr:`cancelable` is.
        """

    def run(self, control: JobControl) -> None:
        """Do the work, on the worker thread.

        Called again after a pause, and again after a retry. Which of the two it is looking at is the
        job's own business: a job that resumes reads whatever it kept, and one that does not starts
        from the top. A stop request left over from the run that obeyed it is **cleared by**
        :meth:`resume`, which the engine calls on every job it puts back in line -- so a job re-entered
        through the queue never has a stale one to trip over.

        Touches no GUI object and no state another thread reads without a lock of its own. Progress
        goes through ``control``; anything else it wants to say, it logs (its records land under the
        scope open when it was enqueued, plus this job's own :class:`JobScope`,
        [[appendices.task-queue#scopes]]).

        :param control: the engine's face to this job.
        :raises JobCanceled: to report that it obeyed a cancel; the engine catches it.
        :raises JobPaused: to report that it obeyed a pause, or paused itself with a reason; likewise.
        """

    def pause(self) -> None:
        """Be asked to stop and keep what you have.

        Called on the caller's thread while ``run`` executes. Records the request; it is the job's own
        ``run`` that acts on it, wherever it chooses to. A job that never looks runs to completion,
        exactly as one that never looked for a cancel always has.
        """

    def cancel(self) -> bool:  # pyright: ignore[reportReturnType]
        """Be asked to stop for good, and say whether the request was taken.

        Called on the caller's thread while ``run`` executes, and replaces any pause already asked
        for. What the job undoes on the way out -- a conversion's rollback
        ([[acquisition-tooling#convert-mechanics]]) -- is its own business and invisible to the
        engine.

        :returns: ``False`` when this job is no longer :attr:`cancelable` (#738), the request dropped and a pause
            already asked for left standing. Answered here rather than read beforehand, since the job may pass that
            point between the two.
        """

    def resume(self) -> bool:  # pyright: ignore[reportReturnType]
        """Be told to carry on, and say whether the stop was taken back in time.

        Called on the caller's thread while ``run`` executes, and also on a job that has already
        stopped and is going back in line -- in which case the answer is ignored and the call is
        simply the job's chance to drop a request it has finished with.

        **This is the one question only the job can answer.** The engine cannot know whether a
        cancel has been merely recorded or is already halfway through undoing the work, because that
        distinction lives entirely inside the job. So the job answers it.

        :returns: ``True`` when the request had not been acted on and the job is carrying on as
            though it was never asked; ``False`` when it was too late -- the job is already stopping
            and the engine must treat the outcome as real. A ``False`` after a *pause* still costs
            nothing but a re-entry, and the engine re-queues the job for one; a ``False`` after a
            *cancel* is final, and the recovery is :meth:`~rehuco_core.tasks.TaskQueue.retry`.
        """

    def give_way(self) -> None:
        """Be asked to stop for a job of :data:`PRIORITY_URGENT` queued in this job's chain (#763), and go back in line.

        Called on the caller's thread, with the queue's lock held, while ``run`` executes, and only on the running job.
        Records the request apart from the one :meth:`pause` and :meth:`cancel` share: whatever the user asks wins
        over it. A job that acts on it raises :class:`JobPaused` with no reason, and the engine records
        :attr:`JobState.QUEUED`; one that cannot stop without starting over need not act on it at all.
        """

    def go_on(self) -> None:
        """Be told the job it was asked to :meth:`give_way` for is no longer queued (#763): the request is taken back.

        Called like :meth:`give_way`, and by the engine at the end of every run, so a request left over never reaches
        the next one.
        """

    def reset(self) -> None:
        """Throw away whatever was kept, so the next :meth:`run` starts from the beginning.

        The engine saying *start over*; what that means is the job's, because the engine cannot see
        what it would be discarding. Called by :meth:`~rehuco_core.tasks.TaskQueue.retry` and by
        nothing else -- **this is the whole difference between Retry and Resume** -- and only on a job
        that has finished, so it never overlaps ``run``.
        """


@dataclass(frozen=True)
class JobOutcome:
    """What a finished job found, in one line a row can show (#457).

    **A sentence, not a payload.** The engine stays free of any job's result type
    ([[appendices.task-queue#first-jobs]]); a surface that needs the findings reads them off the job it
    built. But *what happened* -- "210 matched, 2 mismatched" -- is what every reader of the Tasks dock
    wants beside the state, and it is a string.

    :param summary: the line.
    :param clean: whether the run found nothing to act on. ``False`` means *the user should look*: the engine keeps it
        on the row (:attr:`JobStatus.clean`) and logs the summary once as a WARNING (#712), and a surface may draw a
        clean line quietly.
    """

    summary: str
    clean: bool = True


@runtime_checkable
class ReportingTaskJob(TaskJob, Protocol):
    """A job that can say what it found once it has run (#457).

    A second protocol rather than a wider one, as :class:`~rehuco_core.tasks.PersistableTaskJob` is: a job that
    has nothing to report is unchanged. The engine asks once, when the job returns normally.
    """

    @property
    def outcome(self) -> JobOutcome | None:
        """What the last run found, or ``None`` before one has finished.

        Called on the worker thread with the queue's lock held, so it formats what the run already holds and
        reads nothing.
        """


@runtime_checkable
class LeavingTaskJob(TaskJob, Protocol):
    """A job that may leave something behind when it fails or is canceled, and says so on its row (#743).

    What a *finished* job found is its :attr:`ReportingTaskJob.outcome`; this is asked of one that did not finish,
    whose row would otherwise say nothing of what stayed on the disk.
    """

    @property
    def left_behind(self) -> str | None:
        """What it left behind, as a sentence for its row; ``None`` for nothing.

        Called with the queue's lock held, so it answers from memory.
        """

    def watch_left(self, told: Callable[[], None]) -> None:
        """Hear whom to tell when :attr:`left_behind` may have changed while the row is over: a canceled job that was
        not running takes back what it left on a thread of its own, after its row said *canceled*.

        :param told: to be called then, on that thread, with no lock held.
        """


@runtime_checkable
class AbandonableTaskJob(TaskJob, Protocol):
    """A job that left something behind when it stopped part-way, and takes it back when it is given up on (#339).

    A second protocol rather than a wider one, as :class:`ReportingTaskJob` is: a job with nothing to take back is
    unchanged, and is still never troubled while it is not running. The running job needs no such call -- its
    ``cancel`` tells it, and what it undoes on the way out is its own business.
    """

    def abandon(self) -> None:
        """Hear that the engine canceled or removed this job while it was not running -- queued, paused or waiting
        -- so it will never run again unless retried; or that it removed this job while it ran, and the run then
        paused, waited or failed instead of obeying the cancel (#738).

        Called on whichever thread asked, with the queue's lock held: return at once, and do the taking back
        elsewhere.
        """


@runtime_checkable
class ReleasableTaskJob(TaskJob, Protocol):
    """A job that holds something for as long as its row is in the queue, finished or not -- a move's reservation of
    its place (#744) -- and gives it back when the row is cleared.

    Separate from :class:`AbandonableTaskJob`, which is told only of an unfinished job given up on: a failed or
    canceled row the user clears is told here, and a job with nothing held is unchanged.
    """

    def release(self) -> None:
        """Hear that this job's finished row was removed from the queue, so it will never run again.

        Called on whichever thread asked, with the queue's lock held: return at once, and do the giving back
        elsewhere.
        """


@runtime_checkable
class PartialOutputJob(TaskJob, Protocol):
    """A job whose stop part-way leaves output somewhere the user may want back or gone -- a move's partial copy
    (#634) -- so whoever gives it up asks which first.

    Separate from :class:`AbandonableTaskJob` for the reason that one is separate: a job with no such output is
    unchanged. The engine never calls it; a surface that cancels or clears a row does.
    """

    @property
    def partial(self) -> Path | None:
        """Where the partial output lies, as last known; ``None`` when there is none. Reads no file."""

    def keep_partial(self, keep: bool) -> None:
        """Say whether a cancel, running or not, leaves the partial output in place instead of removing it.

        :param keep: ``True`` to leave it.
        """

    def discard_partial(self) -> None:
        """Remove the partial output of a job that will not run again -- a failed or canceled row being cleared --
        on a thread of its own; returns at once."""


# Each is a distinct fact a reader of one row wants: who it is, what it is doing, how far it has got and in what, in
# which step and how fast, what went wrong or what it waits for, what has been asked of it, what stopping it would
# cost and whether it still can be, whether it will still be here tomorrow, whom it takes turns with and how soon,
# what kind of job it is and which job it waits for. The job's own declarations are copied here so that a status
# answers without reaching back for the job object -- which a reader on another thread has no business holding.
@dataclass(frozen=True)
# pylint: disable-next=too-many-instance-attributes
class JobStatus:
    """One job as an observer sees it -- a snapshot, taken at the moment something about it changed.

    Frozen, and handed out rather than the engine's own record, because a status crosses a thread
    boundary on its way to whoever is watching: a mutable one would go on changing under a reader
    that is halfway through drawing it.

    :param serial: the job's identity, minted by the engine at enqueue and never reused.
    :param label: the job's :attr:`TaskJob.label`, read once at enqueue.
    :param state: where the job is now.
    :param done: units finished, as last reported.
    :param total: units expected, or ``None`` for indeterminate -- see :meth:`JobControl.report`.
    :param progress_unit: the job's :attr:`TaskJob.progress_unit`, read once at enqueue -- what the two
        numbers above are *in*, without which they cannot be drawn honestly (#248). ``""`` on a job with
        no progress worth showing.
    :param message: why a :attr:`JobState.FAILED` job failed, as ``"TypeName: message"``, what a
        :attr:`JobState.WAITING` job waits for (#497), or why a :attr:`JobState.PAUSED` job paused itself
        (:attr:`JobPaused.reason`, #682), else ``None``. The text rather than the exception: the
        failure is written to the log, where it can be read -- a bug's with its traceback (#719) -- and a snapshot
        carrying a live exception invites a reader to re-raise it on a thread that has nothing to do with where it
        happened.
    :param stop_requested: what the job was last asked to do about stopping, or ``None``. A **fact
        separate from the state**, so a watcher can be honest while the running job has not acted yet
        -- and so that a job which finished anyway can be reported :attr:`JobState.DONE` without the
        request being lost. What the engine last *asked and has not seen answered*: a request the
        engine settled itself, or watched the job unwind under, is cleared with the settling (#260),
        so no row goes on reading *Pausing…* after the pause has happened. Whether the running job
        has acted on its request yet is the job's to know, and a surface finds out by asking for a
        resume.
    :param source: where the job's work is, as of this snapshot -- its :attr:`TaskJob.source`, read at
        enqueue and re-read whenever the queue is told a rename moved something
        (:meth:`~rehuco_core.TaskQueue.resync_sources`, #241). The one declaration below that is not
        fixed for the job's lifetime, because it names a place rather than describing the work.
    :param safely_interruptible: the job's :attr:`TaskJob.safely_interruptible`, read once at enqueue.
    :param resumes_where_it_stopped: the job's :attr:`TaskJob.resumes_where_it_stopped`, read once at
        enqueue.
    :param persistable: whether this job satisfies
        :class:`~rehuco_core.tasks.PersistableTaskJob` and will therefore still be here after a
        restart. **The opt-out has to be visible** ([[appendices.task-queue#lifetime]]): a surface that
        knows a row is about to be lost at quit can say so, where one that does not would let it vanish
        silently.
    :param summary: what a finished job found, as its :attr:`ReportingTaskJob.outcome` says it, or what a
        failed or canceled one left behind (:attr:`LeavingTaskJob.left_behind`, #743), else ``None``
        (#457). Kept with a job that is over across a restart, like :attr:`message`.
    :param clean: whether a finished job's outcome left nothing to act on, as :attr:`JobOutcome.clean` says it (#712);
        ``True`` for a job that reports none, and for every job that is not over. ``False`` is a job the
        user should look at: a surface draws it apart from one that finished well. Kept across a restart, like
        :attr:`summary`.
    :param chain: the job's :attr:`TaskJob.chain`, read once at enqueue (#563): which jobs it takes turns with,
        or ``None`` for one that runs beside everything else.
    :param kind: the job's :attr:`~rehuco_core.tasks.PersistableTaskJob.kind`, read once at enqueue, or ``None``
        for a job that is not written down (#497) -- so a surface can pick out one family of rows, a document's
        pending saves, without holding job objects.
    :param step: which step of its work the job is in, as :meth:`JobControl.begin` named it (#738), or the one it
        stopped in; ``None`` for a job that names none, or is done. A name a surface may show as it is, open like
        :attr:`progress_unit`. Not kept across a restart: a job names its step again as it runs.
    :param rate: how fast the step goes, in :attr:`progress_unit` a second, or ``None`` when nothing can be said --
        always, for a job that is not running.
    :param remaining: how long the step still takes, in seconds, or ``None`` likewise.
    :param cancelable: whether the job would take a cancel, as its :attr:`TaskJob.cancelable` says it (#738). Nothing
        about the state: a finished job can say ``True``, and is not canceled all the same.
    :param retryable: whether running the job again does anything worth doing, as its :attr:`TaskJob.retryable` says it
        (#743). Nothing about the state either: a job not over is not retried, whatever it says.
    :param priority: the job's :attr:`TaskJob.priority`, read at enqueue and lowered only by
        :meth:`~rehuco_core.tasks.TaskQueue.lower_priority` (#763): which queued job of its chain runs next.
    :param held: whether a :attr:`JobState.PAUSED` job is held by someone's word rather than by the app (#763):
        what the queue file writes, and what :meth:`~rehuco_core.tasks.TaskQueue.lower_priority` leaves paused.
    :param parent: the serial of the job this one waits for until it has succeeded (#765,
        [[appendices.task-queue#parent]]), or ``None`` -- for a job queued with none, and from the moment its parent
        succeeded. A queued job with one is held: :attr:`message` says whom it waits for.
    :param always_starts: whether the job starts even while the queue holds its starts
        (:attr:`~rehuco_core.tasks.TaskQueue.autostart`, #770), as its enqueuer asked. Never written down.
    """

    serial: int
    label: str
    state: JobState
    done: int = 0
    total: int | None = None
    progress_unit: str = ""
    message: str | None = None
    stop_requested: StopRequest | None = None
    source: Path | None = None
    safely_interruptible: bool = True
    resumes_where_it_stopped: bool = False
    persistable: bool = False
    summary: str | None = None
    clean: bool = True
    chain: str | None = DISK_CHAIN
    kind: str | None = None
    step: str | None = None
    rate: float | None = None
    remaining: float | None = None
    cancelable: bool = True
    retryable: bool = True
    priority: int = PRIORITY_DEFAULT
    held: bool = False
    parent: int | None = None
    always_starts: bool = False

    @property
    def scope(self) -> JobScope:
        """The :class:`JobScope` this job's own records are opened under, for a sink that wants only
        this row's records rather than the whole queue's.

        :returns: the job's scope, built from :attr:`serial`.
        """
        return JobScope(self.serial)
