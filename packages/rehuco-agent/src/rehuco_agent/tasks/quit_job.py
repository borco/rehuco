"""The scheduled quit, as a row of its own in Tasks (#770, [[appendices.task-queue#teardown]]): it waits for the jobs a
*Finish and Quit* or *Finish All and Quit* named, however they end, then says the time has come.
"""

from collections.abc import Callable, Iterable, Sequence
from threading import Event, Lock
from typing import Final, override

from rehuco_core import JobControl, JobState, JobStatus, TaskJobBase, TaskQueue

QUIT_JOB_LABEL: Final = "Quit rehuco"
"""What the row is called."""

WAITING_FOR_STEP: Final = "waiting for: {label}"
"""The row's step while a job it waits for is still to end, formatted with that job's label."""

WAITING_FOR_MORE_STEP: Final = "waiting for: {label} and {more} more"
"""The same, when more than one job is still to end."""

COUNTING_DOWN_STEP: Final = "asking before it quits"
"""The row's step once its wait is over, while the countdown asks."""


# pylint: disable-next=too-many-instance-attributes  # the queue, the callback, what it waits for and its round, guarded
class QuitJob(TaskJobBase):
    """Waits for the jobs it names to end, then calls ``due`` and runs on until it is let go.

    **Ended is however a job ends** -- done, failed, canceled, paused or waiting -- since a quit that waited for a
    failed job to be retried would never come. A queued job is still to end only while the queue starts its jobs
    (:attr:`~rehuco_core.TaskQueue.autostart`) and nothing holds it: a child counts while its parent is queued or
    running, never when its parent will not run.

    **Its own lane** (``chain`` ``None``), so it never takes a turn from a job, and enqueued with ``always_starts``, so
    it runs while the queue holds every other start. Not persistable: a quit restored at the next launch would quit
    that launch.

    **No timer**: it looks when the queue says a row changed (:class:`Waker`), when it is retargeted, and when it is
    asked to pause or cancel, and sleeps otherwise.

    **Its wait over, it is still running**: it ends when it is let go
    (:meth:`release`), or waits again when it is retargeted (:meth:`wait_for`): each retarget begins a new
    :attr:`round`, and ``due`` is told which round it answers, so a word about an earlier one is not taken for now.

    :param queue: the queue whose jobs it waits for, read from its own run.
    :param waits_for: the serials it waits for, or ``None`` for every job but itself.
    :param due: called on the worker thread with this job and its :attr:`round`, each time nothing it waits for is
        left.
    """

    chain: str | None = None

    class Waker:
        """Wakes the quit as the queue's rows change: a job accepted, started, ended or removed.

        A :class:`~rehuco_core.TaskQueueListener`, called under the queue's lock, so it only sets the event; a running
        job's progress is no change of state, and wakes nobody.

        :param wake: the event the quit waits on.
        """

        def __init__(self, wake: Event) -> None:
            self.__wake: Final = wake
            self.__states: Final[dict[int, JobState]] = {}

        def job_enqueued(self, status: JobStatus, index: int) -> None:
            """A job was accepted: one more to wait for, perhaps.

            :param status: the job.
            :param index: unused.
            """
            del index
            self.__states[status.serial] = status.state
            self.__wake.set()

        def job_updated(self, status: JobStatus) -> None:
            """A job changed: the quit looks again when its state did.

            :param status: the job.
            """
            if self.__states.get(status.serial) is not status.state:
                self.__states[status.serial] = status.state
                self.__wake.set()

        def jobs_reordered(self, serials: Sequence[int]) -> None:
            """The order changed, which changes nothing the quit waits for.

            :param serials: unused.
            """

        def jobs_removed(self, serials: Sequence[int]) -> None:
            """Jobs were removed: fewer to wait for, or the quit's own row gone.

            :param serials: the serials removed.
            """
            for serial in serials:
                self.__states.pop(serial, None)
            self.__wake.set()

        def queue_paused_changed(self, paused: bool) -> None:
            """The queue reads paused or not; each row said so itself already.

            :param paused: unused.
            """

    def __init__(self, queue: TaskQueue, waits_for: Iterable[int] | None, due: Callable[[QuitJob, int], None]) -> None:
        super().__init__()
        self.label = QUIT_JOB_LABEL
        self.__queue: Final = queue
        self.__due: Final = due
        self.__lock: Final = Lock()
        self.__waits_for: frozenset[int] | None = None if waits_for is None else frozenset(waits_for)
        self.__round = 0
        self.__released = False
        self.__wake: Final = Event()

    def wait_for(self, waits_for: Iterable[int] | None) -> None:
        """Change what this job waits for, from now on: a new :attr:`round`, even for a job whose wait was over.

        :param waits_for: the serials it waits for, or ``None`` for every job but itself.
        """
        with self.__lock:
            self.__waits_for = None if waits_for is None else frozenset(waits_for)
            self.__round += 1
        self.__wake.set()

    @property
    def round(self) -> int:
        """How many times this job was retargeted: what ``due`` is told, so its listener knows a stale word."""
        with self.__lock:
            return self.__round

    def release(self) -> None:
        """Let the job go: the quit it stood for is answered, either way, and its run ends."""
        with self.__lock:
            self.__released = True
        self.__wake.set()

    @property
    def waits_for(self) -> frozenset[int] | None:
        """The serials this job waits for, or ``None`` for every job but itself."""
        with self.__lock:
            return self.__waits_for

    @override
    def pause(self) -> None:
        super().pause()
        self.__wake.set()  # a pause is obeyed now, not at the end of a look

    @override
    def cancel(self) -> bool:
        taken = super().cancel()
        self.__wake.set()
        return taken

    @override
    def run(self, control: JobControl) -> None:
        """Look at the queue each time its rows change, until nothing this job waits for is left, then call ``due``.

        :param control: where the row's step goes.
        """
        waker = QuitJob.Waker(self.__wake)
        self.__queue.add_listener(waker)
        try:
            while not self.__is_released():
                waited = self.__wait(control)
                control.begin(COUNTING_DOWN_STEP)
                self.__due(self, waited)
                self.__until_answered(waited)
        finally:
            self.__queue.remove_listener(waker)

    def __is_released(self) -> bool:
        with self.__lock:
            return self.__released

    def __until_answered(self, waited: int) -> None:
        """Return once the job is let go, or retargeted since the round ``waited``; a pause or a cancel is obeyed
        meanwhile.

        :param waited: the round whose wait is over.
        """
        while True:
            self.__wake.clear()
            if self.__is_released() or self.round != waited:
                return
            self.checkpoint()
            self.__wake.wait()

    def __wait(self, control: JobControl) -> int:
        """Return once nothing this job waits for is left, and the queue's starts are held.

        :param control: where the row's step goes.
        :returns: the round the wait was for.
        """
        shown: str | None = None
        while True:
            self.__wake.clear()  # before the look, so a change during it is not lost
            self.checkpoint()
            waited = self.round
            left = self.__left(self.__queue.jobs())
            if not left:
                # the last look and the hold in one step, so no job starts between it and the countdown (#770)
                if self.__queue.hold_starts_if(lambda rows: self.__ends_here(rows, waited)):
                    return waited
            else:
                step = QuitJob.step(left)
                if step != shown:
                    control.begin(step)
                    shown = step
            self.__wake.wait()

    def __left(self, statuses: Sequence[JobStatus], *, starts: bool | None = None) -> list[JobStatus]:
        """The jobs still to end, among ``statuses``.

        :param statuses: the queue's rows.
        :param starts: whether the queue starts its jobs, or ``None`` for as it stands now.
        :returns: :meth:`left`'s answer.
        """
        starts = self.__queue.autostart if starts is None else starts
        return QuitJob.left(statuses, self.waits_for, starts=starts, me=self.__me(statuses))

    def __ends_here(self, statuses: Sequence[JobStatus], waited: int) -> bool:
        """Whether the wait is over: this job's row is still there, and nothing it waits for is left.

        Over as starts stand now, so a queued job bound to run is waited for, and as they stand once held, so is every
        running job. A row cleared is a quit called off, whose starts are not this job's to hold any more, and neither
        are they once it was retargeted: whoever did sets them next.

        :param statuses: the queue's rows, read under its lock.
        :param waited: the round the look was made in.
        :returns: whether starts are to be held for the countdown.
        """
        return (
            self.round == waited
            and self.__me(statuses) is not None
            and not self.__left(statuses)
            and not self.__left(statuses, starts=False)
        )

    def __me(self, statuses: Sequence[JobStatus]) -> int | None:
        """This job's own serial, found by asking the queue which row holds it.

        :param statuses: the queue's rows.
        :returns: the serial, or ``None`` when no row does.
        """
        return next((status.serial for status in statuses if self.__queue.job(status.serial) is self), None)

    @staticmethod
    def left(
        statuses: Sequence[JobStatus], waits_for: frozenset[int] | None, *, starts: bool, me: int | None
    ) -> list[JobStatus]:
        """The jobs a quit is still to wait for.

        :param statuses: the queue's rows, as :meth:`~rehuco_core.TaskQueue.jobs` answers them.
        :param waits_for: the serials named, or ``None`` for every job.
        :param starts: whether the queue starts its jobs now. Without, a queued job is still to end only when it
            starts all the same (:attr:`~rehuco_core.JobStatus.always_starts`, a save), and every such job and every
            running one is, named or not: a save made meanwhile is to land, and a job started while the quit was
            paused cannot be held back any more.
        :param me: the quit's own serial, which is never waited for.
        :returns: every job named that is running, or queued and bound to run, in the queue's order.
        """
        by_serial = {status.serial: status for status in statuses}

        def to_run(status: JobStatus) -> bool:
            # a stack of parents rather than a recursion: a chain of them has no bound
            while True:
                if status.state is JobState.RUNNING:
                    return True
                if status.state is not JobState.QUEUED or not (starts or status.always_starts):
                    return False
                if status.parent is None:
                    return True
                parent = by_serial.get(status.parent)
                if parent is None:
                    return True
                status = parent

        return [
            status
            for status in statuses
            if status.serial != me
            and (
                waits_for is None
                or status.serial in waits_for
                or (not starts and (status.state is JobState.RUNNING or status.always_starts))
            )
            and to_run(status)
        ]

    @staticmethod
    def step(left: Sequence[JobStatus]) -> str:
        """What the row says while ``left`` is still to end.

        :param left: :meth:`left`'s answer, not empty.
        :returns: the step.
        """
        running = [status for status in left if status.state is JobState.RUNNING]
        first = (running or list(left))[0]
        if len(left) == 1:
            return WAITING_FOR_STEP.format(label=first.label)
        return WAITING_FOR_MORE_STEP.format(label=first.label, more=len(left) - 1)
