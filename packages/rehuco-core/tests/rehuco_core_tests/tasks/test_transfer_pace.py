"""Tests for the smoothed rate of a step and the time left in it (#738), on a clock the tests move by hand."""

from pytest import approx, fixture
from rehuco_core import PACE_SAMPLE_SECONDS, TransferPace


class HandClock:  # pylint: disable=too-few-public-methods  # a callable, as a clock is
    """A clock that stands still until it is moved."""

    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        """The time.

        :returns: seconds.
        """
        return self.now


@fixture(name="clock")
def clock_fixture() -> HandClock:
    """A clock to move by hand.

    :returns: the clock.
    """
    return HandClock()


def test_nothing_is_said_before_a_whole_measurement(clock: HandClock) -> None:
    """A chunk or two is noise: there is no rate, and no time left, until a whole sample was gathered.

    **Test steps:**

    * move an amount after half a sample
    * check there is no rate and no remaining time
    * move another once the sample is whole and check the rate covers both amounts
    """
    pace = TransferPace(clock)
    clock.now += PACE_SAMPLE_SECONDS / 2

    assert pace.moved(100) is False
    assert (pace.rate, pace.remaining(1000)) == (None, None)

    clock.now += PACE_SAMPLE_SECONDS / 2
    assert pace.moved(100) is True
    assert pace.rate == approx(200 / PACE_SAMPLE_SECONDS)
    assert pace.remaining(400) == approx(2 * PACE_SAMPLE_SECONDS)


def test_the_rate_follows_a_change_without_jumping_to_it(clock: HandClock) -> None:
    """One fast sample moves the rate part of the way; many of them take it there.

    **Test steps:**

    * measure one sample, then one ten times as fast
    * check the rate is between the two
    * measure many more as fast and check the rate is close to them
    """
    pace = TransferPace(clock)
    clock.now += PACE_SAMPLE_SECONDS
    pace.moved(100)

    clock.now += PACE_SAMPLE_SECONDS
    pace.moved(1000)
    assert pace.rate is not None
    assert 100 / PACE_SAMPLE_SECONDS < pace.rate < 500 / PACE_SAMPLE_SECONDS

    for _ in range(100):
        clock.now += PACE_SAMPLE_SECONDS
        pace.moved(1000)
    assert pace.rate == approx(1000 / PACE_SAMPLE_SECONDS, rel=0.01)


def test_time_passed_over_is_not_measured(clock: HandClock) -> None:
    """Time spent on what moves nothing is left out, and what was gathered before it still counts.

    **Test steps:**

    * gather an amount over half a sample, pass over a long time, then gather as much again
    * check the rate is that of the two halves alone
    """
    pace = TransferPace(clock)
    clock.now += PACE_SAMPLE_SECONDS / 2
    pace.moved(100)
    clock.now += 500
    pace.passed_over()
    clock.now += PACE_SAMPLE_SECONDS / 2

    assert pace.moved(100) is True
    assert pace.rate == approx(200 / PACE_SAMPLE_SECONDS)


def test_a_step_that_moved_nothing_yet_has_no_rate(clock: HandClock) -> None:
    """Time in which nothing moved yet gives no rate, and does not hold the first one down; more done than expected
    leaves no time.

    **Test steps:**

    * let a sample pass with nothing moved and check there is no rate and no remaining time
    * measure one of something and check the rate is its own
    * check less than nothing left takes no time
    """
    pace = TransferPace(clock)
    clock.now += PACE_SAMPLE_SECONDS
    assert pace.moved(0) is False
    assert (pace.rate, pace.remaining(10)) == (None, None)

    clock.now += PACE_SAMPLE_SECONDS
    assert pace.moved(10) is True
    assert pace.rate == approx(10 / PACE_SAMPLE_SECONDS)
    assert pace.remaining(-5) == 0
