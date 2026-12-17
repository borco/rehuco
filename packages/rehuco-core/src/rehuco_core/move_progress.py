"""What a running move says of how far it is: its step, the bytes done, the speed and the time left (#738).

Split from :mod:`~rehuco_core.move_record_job`, whose module is at pylint's line cap.
"""

from collections.abc import Callable
from time import monotonic
from typing import Final

from .move_phases import MoveMode, MovePhase, MoveProgressStep, progress_step
from .tasks import JobControl, TransferPace


class MoveProgress:
    """The engine's face to one run of a move, working out each step's speed and remaining time on the way.

    **The speed counts bytes read or written** by the step: a file an earlier run had copied advances the bar, and
    neither its bytes nor the time taken to find it whole count (:meth:`passed_over`).

    :param control: what the engine handed the run.
    :param clock: what tells the time, in seconds.
    """

    def __init__(self, control: JobControl, clock: Callable[[], float] = monotonic) -> None:
        self.__control: Final = control
        self.__clock: Final = clock
        self.__entered = False
        self.__step: MoveProgressStep | None = None
        self.__pace: TransferPace | None = None
        self.__done = 0

    def enter(self, phase: MovePhase, mode: MoveMode) -> None:
        """Say the step a phase is, its figures started over; a phase that goes on with the step before it keeps the
        bar where it is and drops the speed, which is not measured there.

        :param phase: the phase about to run.
        :param mode: the move's, as it is now.
        """
        step = progress_step(phase, mode)
        if self.__entered and step is self.__step:
            self.__control.pace(None, None)
            return
        self.__entered, self.__step, self.__pace, self.__done = True, step, None, 0
        self.__control.begin(step)

    def report(self, done: int, total: int | None = None) -> None:
        """Say how far the step is, and its speed whenever that was measured anew.

        :param done: the bytes done.
        :param total: the bytes expected, or ``None`` when that is not known.
        """
        self.__control.report(done, total)
        if self.__pace is None:
            self.__pace = TransferPace(self.__clock)  # from the first report, so what came before it is not counted
        elif self.__pace.moved(done - self.__done):
            left = None if total is None else self.__pace.remaining(total - done)
            self.__control.pace(self.__pace.rate, left)
        self.__done = done

    def passed_over(self, size: int) -> None:
        """Hear that a file already at the target was looked at, before the bar is told of it.

        :param size: its bytes when it was whole; nothing when it is to be copied again.
        """
        self.__done += size
        if self.__pace is not None:
            self.__pace.passed_over()

    def capture(self) -> bool:
        """Have the move's state written down (:meth:`~rehuco_core.tasks.JobControl.capture`).

        :returns: ``False`` when the queue could not be written.
        """
        return self.__control.capture()

    def changed(self) -> None:
        """Say the move's say changed: whether a cancel can still take it back
        (:meth:`~rehuco_core.tasks.JobControl.changed`, #769)."""
        self.__control.changed()
