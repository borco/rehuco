"""Tests for the progress renderers: how each unit a job can declare reads in a row (#248), and what a move's
step does (#742)."""

from typing import Any, Final

from pytest import mark, param
from rehuco_agent.tasks.task_progress_renderers import progress_text, step_text, time_left_text
from rehuco_core import PROGRESS_UNIT_BYTES, PROGRESS_UNIT_IMAGES, PROGRESS_UNIT_RESOURCES, JobState, JobStatus

UNKNOWN_UNIT: Final = "furlongs"
"""A unit no renderer is registered for, which is what exercises the fallback."""


def status(done: int, total: int | None, unit: str) -> JobStatus:
    """A running job reporting ``done`` of ``total`` in ``unit``.

    :param done: units finished.
    :param total: units expected, or ``None``.
    :param unit: what the job declares it counts.
    :returns: the status to render.
    """
    return JobStatus(serial=1, label="job", state=JobState.RUNNING, done=done, total=total, progress_unit=unit)


@mark.parametrize(
    ("done", "total", "expected"),
    [
        (1536, 4096, "1.5K / 4.0K"),
        (0, 8 * 1024**3, "0B / 8.0G"),
        (1536, None, "1.5K"),
        (1536, 0, "1.5K"),
    ],
)  # (0, None) and (0, 0) are the *nothing to do* case, covered on its own below
def test_bytes_are_humanized_at_both_ends(done: int, total: int | None, expected: str) -> None:
    """A byte-counting job reads in the same GNU-style units a resource's size does, and drops the
    denominator when there is not one yet.

    **Test steps:**

    * render a byte-counting job at each of four done/total pairs
    * verify each reads as its humanized figure, with the total only when there is one
    """
    assert progress_text(status(done, total, PROGRESS_UNIT_BYTES)) == expected


@mark.parametrize(
    ("done", "total", "expected"),
    [
        (12, 40, "12 / 40 resources"),
        (1, 1, "1 / 1 resource"),
        (0, 1, "0 / 1 resource"),
        (12, None, "12 resources"),
        (1, None, "1 resource"),
    ],
)
def test_resources_are_counted_and_named(done: int, total: int | None, expected: str) -> None:
    """A resource-counting job says what it is counting, singular when there is one of them.

    The noun follows the *total* where there is one -- ``0 / 1 resource`` is about one resource, none
    of it done -- and the done count only when it is standing alone.

    **Test steps:**

    * render a resource-counting job at each of five done/total pairs
    * verify each reads as a named count agreeing in number
    """
    assert progress_text(status(done, total, PROGRESS_UNIT_RESOURCES)) == expected


@mark.parametrize(
    ("done", "total", "expected"),
    [
        (12, 40, "12 / 40 images"),
        (0, 1, "0 / 1 image"),
        (12, None, "12 images"),
        (1, None, "1 image"),
    ],
)
def test_images_are_counted_and_named(done: int, total: int | None, expected: str) -> None:
    """An image scan says what it is counting, as a resource-counting job does (#323).

    **Test steps:**

    * render an image-counting job at each of four done/total pairs
    * verify each reads as a named count agreeing in number
    """
    assert progress_text(status(done, total, PROGRESS_UNIT_IMAGES)) == expected


@mark.parametrize(
    ("done", "total", "expected"),
    [
        (3, 4, "3/4"),
        (7, None, "7"),
    ],
)
def test_an_unregistered_unit_falls_back_to_the_bare_numbers(done: int, total: int | None, expected: str) -> None:
    """A unit this build has never heard of still shows its honest figures, unlabeled -- better than
    nothing, and better than inventing a name for them.

    **Test steps:**

    * render a job declaring a unit nothing is registered for, at two done/total pairs
    * verify each reads as the plain numbers
    """
    assert progress_text(status(done, total, UNKNOWN_UNIT)) == expected


@mark.parametrize("unit", [PROGRESS_UNIT_BYTES, PROGRESS_UNIT_RESOURCES, UNKNOWN_UNIT])
@mark.parametrize("total", [None, 0])
def test_a_job_that_counted_nothing_and_had_nothing_to_count_renders_nothing(unit: str, total: int | None) -> None:
    """*Nothing to do* is not *did nothing*: a verify whose files were all checked recently has no
    bytes to read, and its row must not read ``0B``.

    Every unit answers the same way, because the emptiness is decided before a renderer is asked.

    **Test steps:**

    * render a job reporting 0 of nothing, in each unit in turn
    * verify each comes back empty
    """
    assert progress_text(status(0, total, unit)) == ""


@mark.parametrize(
    ("unit", "expected"),
    [
        (PROGRESS_UNIT_BYTES, "0B / 8.0G"),
        (PROGRESS_UNIT_RESOURCES, "0 / 40 resources"),
        (UNKNOWN_UNIT, "0/40"),
    ],
)
def test_a_zero_against_a_real_total_still_reads(unit: str, expected: str) -> None:
    """A job that has not started but has work ahead of it is not the empty case -- forty resources
    waiting is exactly what a reader wants to see.

    **Test steps:**

    * render a job reporting 0 against a real total, in each unit in turn
    * verify each names what it is about to do
    """
    total = 8 * 1024**3 if unit == PROGRESS_UNIT_BYTES else 40

    assert progress_text(status(0, total, unit)) == expected


def test_a_job_declaring_no_unit_renders_nothing() -> None:
    """No unit is the honest answer for one indivisible step, and it renders as an empty cell rather
    than as a bar that would jump from empty to full.

    **Test steps:**

    * render a job that reported 1 of 1 and declared no unit
    * verify nothing at all comes back
    """
    assert progress_text(status(1, 1, "")) == ""


# region a move's step


@mark.parametrize(
    ("seconds", "expected"),
    [
        (0, "0s"),
        (0.2, "1s"),
        (42, "42s"),
        (59.2, "1m"),
        (60, "1m"),
        (61, "2m"),
        (59 * 60 + 1, "1h"),
        (80 * 60, "1h 20m"),
        (2 * 3600, "2h"),
        (30 * 3600 + 60, "30h 1m"),
    ],
)
def test_a_time_left_is_rounded_up(seconds: float, expected: str) -> None:
    """A minute is the finest a reader needs past the first, and a time left never reads as less than it is.

    **Test steps:**

    * write out times around each boundary
    * check how each reads
    """
    assert time_left_text(seconds) == expected


@mark.parametrize(
    ("figures", "expected"),
    [
        param(
            {"done": 3 * 1024**3, "total": 8 * 1024**3, "rate": 12.4e6, "remaining": 170.0},
            "Copying, 3.0G / 8.0G, 12.4 MB/s, 3m",
            id="all of it",
        ),
        param({"done": 1024, "total": 4096}, "Copying, 1.0K / 4.0K", id="no speed yet"),
        param({"done": 1024, "rate": 2000.0}, "Copying, 1.0K, 2.0 kB/s", id="no total"),
        param({"rate": 0.2}, "Copying, 0 Bytes/s", id="next to no speed"),
        param({}, "Copying", id="nothing counted"),
        param(
            {"done": 3, "total": 4, "progress_unit": "furlongs", "rate": 2.2}, "Copying, 3/4, 2/s", id="another unit"
        ),
        param({"done": 3, "total": 4, "progress_unit": ""}, "Copying", id="no unit"),
    ],
)
def test_a_step_reads_with_what_is_known_of_it(figures: dict[str, Any], expected: str) -> None:
    """Its name, then each figure there is: the bytes, the speed and the time left.

    **Test steps:**

    * write out a step with each set of figures
    * check the line
    """
    fields = {"progress_unit": PROGRESS_UNIT_BYTES, **figures}

    assert step_text(JobStatus(1, "move", JobState.RUNNING, step="copying", **fields)) == expected


def test_a_job_with_no_step_has_no_line() -> None:
    """Only a job that names its steps has one to write out.

    **Test steps:**

    * write out a job that counts bytes and names no step
    * check nothing comes back
    """
    assert step_text(status(3, 4, PROGRESS_UNIT_BYTES)) == ""


def test_a_canceled_job_has_no_line() -> None:
    """It names the step it stopped in, and is doing nothing any more: what it copied may be gone.

    **Test steps:**

    * write out a canceled job that names a step
    * check nothing comes back
    """
    assert step_text(JobStatus(1, "move", JobState.CANCELED, step="copying")) == ""


# endregion
