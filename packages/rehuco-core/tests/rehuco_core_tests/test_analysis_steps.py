"""Tests for the steps that look at an image and who wants which (#803)."""

from pytest import mark, param
from rehuco_core import DEFAULT_ANALYSIS_STEPS, REDACT_STEP, TAG_STEP, AnalysisStep, AnalysisSteps, AnalysisWish


def names(wish: AnalysisWish) -> list[str]:
    """The steps of a wish.

    :param wish: the wish.
    :returns: their names, in order.
    """
    return [step.name for step in wish.steps]


def test_the_steps_there_are_have_nothing_to_run() -> None:
    """Tagging and redaction are known, both at version 0.

    **Test steps:**

    * ask for a scan's wish of the process-wide steps with redaction on
    * verify both steps are in it, at version 0
    """
    wish = DEFAULT_ANALYSIS_STEPS.for_scan(redaction=True)

    assert [(step.name, step.version) for step in wish.steps] == [("tag", 0), ("redact", 0)]


@mark.parametrize(
    ("enabled", "redaction", "expected"),
    [
        param(False, False, [], id="off"),
        param(False, True, [], id="off, redaction on"),
        param(True, False, [TAG_STEP], id="on, redaction off"),
        param(True, True, [TAG_STEP, REDACT_STEP], id="on, redaction on"),
    ],
)
def test_what_a_viewer_wants_follows_the_settings(enabled: bool, redaction: bool, expected: list[str]) -> None:
    """Nothing runs on read unless that is on, and redaction only while it is on too; failures are not tried again.

    **Test steps:**

    * ask for a viewer's wish under each pair of settings
    * verify its steps, and that it retries no failure
    """
    wish = DEFAULT_ANALYSIS_STEPS.on_read(enabled=enabled, redaction=redaction, redo_outdated=False)

    assert names(wish) == expected
    assert (wish.redo_outdated, wish.retry_failed) == (False, False)
    assert DEFAULT_ANALYSIS_STEPS.on_read(enabled=True, redaction=redaction, redo_outdated=True).redo_outdated


@mark.parametrize(("redaction", "expected"), [(False, [TAG_STEP]), (True, [TAG_STEP, REDACT_STEP])])
def test_a_scan_wants_everything_up_to_date(redaction: bool, expected: list[str]) -> None:
    """A scan redoes what is outdated and what failed, and redacts only while redaction is on.

    **Test steps:**

    * ask for a scan's wish with redaction off and on
    * verify its steps, and that it redoes both
    """
    wish = DEFAULT_ANALYSIS_STEPS.for_scan(redaction=redaction)

    assert names(wish) == expected
    assert (wish.redo_outdated, wish.retry_failed) == (True, True)


def test_a_step_registered_again_takes_its_place() -> None:
    """A step given something to run replaces the one of its name, in its place.

    **Test steps:**

    * register a new version of the first of two steps
    * verify the wish holds it first, and the other unchanged
    """
    steps = AnalysisSteps((AnalysisStep(TAG_STEP), AnalysisStep(REDACT_STEP)))
    better = AnalysisStep(TAG_STEP, 2, lambda _: None)

    steps.register(better)

    assert steps.for_scan(redaction=True).steps == (better, AnalysisStep(REDACT_STEP))
