"""Tests for what a running move says of its steps, its speed and the time left (#738), on a clock moved by hand."""

from unittest.mock import MagicMock, call

from pytest import approx, fixture, mark, param
from rehuco_core import PACE_SAMPLE_SECONDS, JobControl, MoveMode, MovePhase, MoveProgress, MoveProgressStep
from rehuco_core.move_phases import progress_step

from rehuco_core_tests.tasks.test_transfer_pace import (  # noqa: F401  # pylint: disable=unused-import
    HandClock,
    clock_fixture,
)


@fixture(name="control")
def control_fixture() -> MagicMock:
    """The engine's face to the run.

    :returns: a stand-in.
    """
    return MagicMock(spec=JobControl)


@mark.parametrize(
    ("mode", "phase", "step"),
    [
        param(MoveMode.COPY, MovePhase.SOURCE, MoveProgressStep.CHECKING_ORIGINAL, id="copy source"),
        param(MoveMode.COPY, MovePhase.MOVE, MoveProgressStep.COPYING, id="copy move"),
        param(MoveMode.COPY, MovePhase.TARGET, MoveProgressStep.CHECKING_COPY, id="copy target"),
        param(MoveMode.COPY, MovePhase.FINISH, MoveProgressStep.CHECKING_COPY, id="copy finish"),
        param(MoveMode.COPY, MovePhase.CLEANUP, MoveProgressStep.REMOVING_ORIGINAL, id="copy cleanup"),
        param(MoveMode.COPY, MovePhase.SPLIT, None, id="copy split"),
        param(MoveMode.RENAME, MovePhase.SOURCE, MoveProgressStep.CHECKING_ORIGINAL, id="rename source"),
        param(MoveMode.RENAME, MovePhase.MOVE, None, id="rename move"),
        param(MoveMode.RENAME, MovePhase.TARGET, MoveProgressStep.CHECKING_MOVED, id="rename target"),
    ],
)
def test_a_phase_names_its_step(mode: MoveMode, phase: MovePhase, step: MoveProgressStep | None) -> None:
    """Each phase reads as one step; a rename has no copy to name, and settling buckets has no name.

    **Test steps:**

    * ask for the step of a phase and check it
    """
    assert progress_step(phase, mode) is step


def test_a_new_step_starts_over_and_one_going_on_only_drops_its_speed(control: MagicMock) -> None:
    """The bar starts over with each step; the phase that goes on checking the copy keeps it full.

    **Test steps:**

    * enter the copy's check, then the phase that finishes it, then the cleanup
    * check two steps began, and the speed alone was dropped between them
    """
    progress = MoveProgress(control)

    progress.enter(MovePhase.TARGET, MoveMode.COPY)
    progress.enter(MovePhase.FINISH, MoveMode.COPY)
    progress.enter(MovePhase.CLEANUP, MoveMode.COPY)

    assert control.mock_calls == [
        call.begin(MoveProgressStep.CHECKING_COPY),
        call.pace(None, None),
        call.begin(MoveProgressStep.REMOVING_ORIGINAL),
    ]


def test_a_run_s_first_step_begins_even_when_it_has_no_name(control: MagicMock) -> None:
    """A run resumed in a phase with no step still clears what the run before it left on the row.

    **Test steps:**

    * enter the bucket split first
    * check a nameless step began
    """
    MoveProgress(control).enter(MovePhase.SPLIT, MoveMode.COPY)

    control.begin.assert_called_once_with(None)


def test_the_speed_is_said_with_the_time_left(control: MagicMock, clock: HandClock) -> None:
    """Every report advances the bar; the speed and time are said only when measured anew, no time without a total.

    **Test steps:**

    * report a start, half a sample's bytes, then a whole sample's
    * check both figures were said once, from the bytes since the start
    * report another sample with no total and check the time left is not given
    """
    progress = MoveProgress(control, clock)
    progress.enter(MovePhase.MOVE, MoveMode.COPY)

    progress.report(0, 1000)
    clock.now += PACE_SAMPLE_SECONDS / 2
    progress.report(100, 1000)
    control.pace.assert_not_called()
    clock.now += PACE_SAMPLE_SECONDS / 2
    progress.report(200, 1000)

    control.pace.assert_called_once_with(approx(200 / PACE_SAMPLE_SECONDS), approx(4 * PACE_SAMPLE_SECONDS))
    assert [report.args for report in control.report.call_args_list] == [(0, 1000), (100, 1000), (200, 1000)]

    clock.now += PACE_SAMPLE_SECONDS
    progress.report(400)
    assert control.pace.call_args.args[1] is None


def test_a_file_passed_over_advances_the_bar_and_not_the_speed(control: MagicMock, clock: HandClock) -> None:
    """A large file an earlier run had copied, and the time taken to read it there, leave the speed alone.

    **Test steps:**

    * pass over a file after a long read, report it on the bar, then copy one sample's bytes
    * check the speed is that of the copied bytes, and the bar holds both
    """
    progress = MoveProgress(control, clock)
    progress.enter(MovePhase.MOVE, MoveMode.COPY)
    progress.report(0, 100_000)

    clock.now += 300
    progress.passed_over(90_000)
    progress.report(90_000, 100_000)
    clock.now += PACE_SAMPLE_SECONDS
    progress.report(90_500, 100_000)

    control.pace.assert_called_once_with(approx(500 / PACE_SAMPLE_SECONDS), approx(19 * PACE_SAMPLE_SECONDS))
    control.report.assert_called_with(90_500, 100_000)


def test_a_file_passed_over_before_any_report_is_no_error(control: MagicMock) -> None:
    """Passing over is safe before the step measured anything.

    **Test steps:**

    * pass over a file first, then report it
    * check the report went out and no speed did
    """
    progress = MoveProgress(control)
    progress.passed_over(10)
    progress.report(10, 20)

    control.report.assert_called_once_with(10, 20)
    control.pace.assert_not_called()
