"""How fast a step of a job goes and how long is left of it, worked out from what it says it moved (#738).

A job that reports progress in units of real work -- bytes read or written -- hands each amount here, and passes the
answers on through :meth:`~rehuco_core.tasks.JobControl.pace`. The engine never does this itself: only the job knows
which of its units were work and which it passed over.
"""

from collections.abc import Callable
from math import exp
from time import monotonic
from typing import Final

PACE_SAMPLE_SECONDS: Final = 1.0
"""How long amounts are gathered before they count as one measurement, in seconds: a single chunk's time is noise, and
figures that change more often than this cannot be read."""

PACE_SMOOTHING_SECONDS: Final = 10.0
"""How much of the past the rate remembers, in seconds: a measurement this old still counts for about a third."""


class TransferPace:
    """The smoothed rate of one step, built afresh for each.

    The clock starts as this is built. :meth:`moved` takes each amount as it is done; :meth:`passed_over` leaves the
    time since the last one out of the measure, for work that moves nothing the step counts.

    :param clock: what tells the time, in seconds.
    """

    def __init__(self, clock: Callable[[], float] = monotonic) -> None:
        self.__clock: Final = clock
        self.__since = clock()
        self.__last = self.__since
        self.__gathered = 0
        self.__rate: float | None = None

    @property
    def rate(self) -> float | None:
        """Units a second, smoothed; ``None`` until :data:`PACE_SAMPLE_SECONDS` were measured, some of it moving."""
        return self.__rate

    def moved(self, amount: int) -> bool:
        """Count an amount just done.

        :param amount: how many units.
        :returns: whether this made a new measurement, so :attr:`rate` is worth saying again.
        """
        self.__last = self.__clock()
        self.__gathered += amount
        elapsed = self.__last - self.__since
        if elapsed < PACE_SAMPLE_SECONDS:
            return False
        sample = self.__gathered / elapsed
        if self.__rate is None and not self.__gathered:
            self.__since = self.__last  # nothing moved yet is no speed, and would hold the average down for long
            return False
        if self.__rate is None:
            self.__rate = sample
        else:
            # weighted by how long it took, so a slow stretch measured once counts as much as it lasted
            self.__rate += (1 - exp(-elapsed / PACE_SMOOTHING_SECONDS)) * (sample - self.__rate)
        self.__since, self.__gathered = self.__last, 0
        return True

    def passed_over(self) -> None:
        """Leave the time since the last amount out of the measure."""
        now = self.__clock()
        self.__since += now - self.__last
        self.__last = now

    def remaining(self, left: int) -> float | None:
        """How long ``left`` units take at the present rate.

        :param left: how many units are still to do.
        :returns: the time in seconds, or ``None`` while there is no rate, or it is nothing.
        """
        return max(0, left) / self.__rate if self.__rate else None
