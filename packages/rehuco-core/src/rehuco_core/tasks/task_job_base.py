"""The stop protocol, implemented once, so a job only has to write its work
([[appendices.task-queue#job-responsibility]]).

:class:`~rehuco_core.tasks.TaskJob` puts stopping in the job's hands, which is right -- only the job
knows where its work divides and whether a stop has gone too far to take back -- but it would be a
poor trade if every client had to reason about a lock to get a checkpoint. This is that reasoning,
done once.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import RLock
from typing import Final

from .task_job import DISK_CHAIN, PRIORITY_DEFAULT, JobCanceled, JobControl, JobPaused, StopRequest


class TaskJobBase:
    """A job with the stop protocol already written: one request slot, one lock, one checkpoint.

    Subclasses implement :meth:`run` and a ``label``, and call :meth:`checkpoint` wherever their work
    divides. Everything :class:`~rehuco_core.tasks.TaskJob` asks for beyond that is here.

    **Why a base class at all**, when the appendix used to say a job is a plain object satisfying a
    `Protocol` structurally: because the protocol now includes three methods called from another
    thread while ``run`` is executing, and a correct implementation of them is the same eleven lines
    every time. Inheriting is not required -- a job with genuinely different stop semantics implements
    the protocol itself -- but writing those eleven lines again is not a design choice, it is a copy.

    **:meth:`checkpoint` is the job's own, not the engine's** ([[appendices.task-queue#jobs]]). It is
    absent from :class:`~rehuco_core.tasks.TaskJob` and unreachable from the queue, which is the whole
    point of the redesign -- where a job's work divides is nobody else's business. It survives as a
    method here because the alternative is every job hand-writing the same two-branch raise, and
    because it is the one path that acknowledges a request *truthfully*: it says "I have been told" and
    unwinds in the same breath, where a bare :attr:`stop_requested` read has to assume the worst.

    **The single request slot** ([[appendices.task-queue#pause-concept]]): a job is asked for at most
    one thing, and the latest instruction replaces the one before it. Asking a canceling job to pause
    downgrades the request; asking a pausing job to cancel escalates it. Two independent flags could
    express *cancel and pause*, which is not something a checkpoint can act on.

    **A stale request cannot survive into the next run**, and it is :meth:`resume` that guarantees it:
    the engine calls it on every job it puts back in line, and it clears unconditionally. Clearing on
    entry to ``run`` instead was tried and is wrong -- it silently discards a request made before the
    job first started, which is a legal thing for a caller to do and a trap for anyone using this base
    outside the engine.
    """

    label: str
    """How this job is named to a reader. Annotated rather than given a value or made an abstract
    property: subclasses overwhelmingly set it in ``__init__``, and a ``property`` here would be a data
    descriptor that refuses exactly that assignment."""

    source: Path | None = None
    """What this job is about; overridden by a job that is about one resource."""

    safely_interruptible: bool = True
    """Whether stopping part-way leaves nothing behind; overridden by a job that changes things."""

    resumes_where_it_stopped: bool = False
    """Whether pausing keeps the work done; overridden by a job that keeps a cursor."""

    progress_unit: str = ""
    """What this job's progress counts; overridden by a job with progress worth showing (#248).

    Empty by default because that is the honest answer for a job that reports one step: most work is
    either a single indivisible action or something the author has not yet decided how to count, and a
    default naming a unit would put a made-up one on both."""

    chain: str | None = DISK_CHAIN
    """Whom this job takes turns with (#563): this machine's disks, unless a job names the one resource it
    would hammer -- or ``None``, to run beside everything else."""

    priority: int = PRIORITY_DEFAULT
    """How soon this job runs among the queued jobs of its chain (#763); set, like :attr:`label`, by whoever makes
    it."""

    def __init__(self) -> None:
        self.__lock: Final = RLock()
        self.__stop: StopRequest | None = None
        self.__acted = False
        self.__past_return = False
        self.__give_way = False

    @property
    def cancelable(self) -> bool:
        """Whether a cancel can still take anything back: always, but inside :meth:`point_of_no_return` (#738).

        Overridden by a job that stays past that point once it is done with it, calling up for the rest.
        """
        with self.__lock:
            return not self.__past_return

    @property
    def retryable(self) -> bool:
        """Whether running it again does anything worth doing: always, unless a job says otherwise (#743)."""
        return True

    @contextmanager
    def point_of_no_return(self, changed: Callable[[], None]) -> Iterator[None]:
        """Take a step no cancel can undo: obey a cancel already asked for, else refuse any until it ends (#738).

        Both under the one lock :meth:`cancel` takes, so a cancel either stops the step before it begins or is told
        it came too late -- never recorded against a step already under way. Leaving makes the job cancelable again,
        for a step that failed and changed nothing; a job the step took past the point says so itself, by overriding
        :attr:`cancelable`, before it leaves. A pending pause is not looked at: it waits for the next
        :meth:`checkpoint`. The engine is told as the step begins and as it ends, with the lock let go, so a row
        offers Cancel exactly while the job takes one (#769).

        :param changed: tells the engine, as :meth:`~rehuco_core.tasks.JobControl.changed` does.
        :returns: the step, as a context.
        :raises JobCanceled: a cancel was pending; the step is not to be taken.
        """
        with self.__lock:
            if self.__stop is StopRequest.CANCEL:
                self.__acted = True
                raise JobCanceled(self.label)
            self.__past_return = True
        try:
            changed()
            yield
        finally:
            with self.__lock:
                self.__past_return = False
            changed()

    @property
    def stop_requested(self) -> StopRequest | None:
        """What this job has been asked to do, **and an acknowledgment that it has been told**.

        For a job that would rather tidy up than be raised out of -- a conversion writing its rollback
        record ([[acquisition-tooling#convert-mechanics]]). Reading it is how the job says *I know*,
        so a :meth:`resume` after this returns ``False``: once the job has been told, the engine can
        no longer promise that nothing has begun. Ordinary jobs call :meth:`checkpoint` and never read
        this.

        :returns: the pending request, or ``None``.
        """
        with self.__lock:
            if self.__stop is not None:
                self.__acted = True
            return self.__stop

    def checkpoint(self) -> None:
        """Yield: unwind if a stop has been asked for, otherwise return at once.

        Call it wherever the work divides -- once per file, once per resource -- and nowhere else: a
        job that never calls it runs to completion and cannot be interrupted, and a job that calls it
        between two halves of an atomic step can be stopped in the middle of one.

        A cancel still pending on a job no longer :attr:`cancelable` is passed over (#738): it was taken before the
        job learned it was past that point, and there is nothing left to take back.

        **Giving way is looked at after the user's request** (#763), which wins over it, and only while
        :attr:`can_give_way`: acting on it uses the request up, and is no acknowledgment of the user's, so
        :meth:`resume` still answers about that one alone.

        :raises JobCanceled: when a cancel is pending.
        :raises JobPaused: when a pause is pending, or the job was asked to give way and can.
        """
        with self.__lock:
            if self.__stop is None or (self.__stop is StopRequest.CANCEL and not self.cancelable):
                if self.__give_way and self.can_give_way:
                    self.__give_way = False
                    raise JobPaused()
                return
            self.__acted = True
            if self.__stop is StopRequest.CANCEL:
                raise JobCanceled(self.label)
            raise JobPaused()

    @property
    def can_give_way(self) -> bool:
        """Whether a request to :meth:`give_way` is acted on at a checkpoint now (#763): when the job resumes where it
        stopped, since one that starts over would lose what it did. Narrowed by a job that resumes in some of its
        steps only, as a move does.
        """
        return self.resumes_where_it_stopped

    def give_way(self) -> None:
        """Record a request to give way, beside what the user asked (:meth:`~rehuco_core.tasks.TaskJob.give_way`)."""
        with self.__lock:
            self.__give_way = True

    def go_on(self) -> None:
        """Take a request to give way back (:meth:`~rehuco_core.tasks.TaskJob.go_on`)."""
        with self.__lock:
            self.__give_way = False

    def pause(self) -> None:
        """Record a pause request, replacing whatever was asked before."""
        with self.__lock:
            self.__stop = StopRequest.PAUSE

    def cancel(self) -> bool:
        """Record a cancel request, replacing whatever was asked before.

        :returns: ``False`` when this job is no longer :attr:`cancelable` (#738), nothing recorded.
        """
        with self.__lock:
            if not self.cancelable:
                return False
            self.__stop = StopRequest.CANCEL
            return True

    def resume(self) -> bool:
        """Drop the pending request, and say whether it had been acted on.

        Always clears, because this is also how a job that has stopped is made ready to run again --
        so the answer is about *what already happened*, not about whether the clearing worked.

        :returns: ``True`` when nothing had been acted on and this job can carry on as though it was
            never asked; ``False`` when it had, and the stop is genuinely under way.
        """
        with self.__lock:
            acted = self.__acted
            self.__stop = None
            self.__acted = False
            return not acted

    def reset(self) -> None:
        """Throw away what was kept, so the next run starts from the beginning.

        Clears the request slot too, and a request to give way, since a retried job must not inherit a stop nobody
        asked of *it*. Subclasses that keep a cursor override this, and call up.
        """
        with self.__lock:
            self.__stop = None
            self.__acted = False
            self.__give_way = False

    def run(self, control: JobControl) -> None:
        """Do the work, on the worker thread.

        :param control: the engine's face to this job.
        :raises NotImplementedError: always; a job with no work is not a job.
        """
        raise NotImplementedError
