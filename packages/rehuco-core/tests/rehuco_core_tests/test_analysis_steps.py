"""Tests for the steps that look at an image and who wants which (#803)."""

from PIL import Image
from pytest import mark, param
from rehuco_core import (
    DEFAULT_ANALYSIS_STEPS,
    REDACT_STEP,
    TAG_STEP,
    AnalysisStep,
    AnalysisSteps,
    AnalysisWish,
    ModelIdentity,
    StepFindings,
    StepRecord,
)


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
    * verify both steps are in it, at version 0, and find nothing in an image
    """
    wish = DEFAULT_ANALYSIS_STEPS.for_scan(redaction=True)

    assert [(step.name, step.version) for step in wish.steps] == [("tag", 0), ("redact", 0)]
    assert [step.run(Image.new("L", (1, 1))) for step in wish.steps] == [StepFindings()] * 2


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
    better = AnalysisStep(TAG_STEP, 2, lambda _: StepFindings())

    steps.register(better)

    assert steps.for_scan(redaction=True).steps == (better, AnalysisStep(REDACT_STEP))


@mark.parametrize(
    ("version", "model", "outdated"),
    [
        param(2, ModelIdentity("small", "aa"), False, id="the same"),
        param(2, ModelIdentity("renamed", "aa"), False, id="the same file under another name"),
        param(2, ModelIdentity("small", "bb"), True, id="another file under the same name"),
        param(2, ModelIdentity("small"), True, id="no file"),
        param(2, None, True, id="no model"),
        param(1, ModelIdentity("small", "aa"), True, id="an older version"),
        param(3, ModelIdentity("small", "bb"), False, id="another model by a newer version"),
    ],
)
def test_another_model_outdates_what_the_same_version_left(
    version: int, model: ModelIdentity | None, outdated: bool
) -> None:
    """A model is told by its file's hash; what a newer version left is never outdated, whatever its model (#324).

    **Test steps:**

    * ask a step at version 2 with a model whether it outdates what a version left with a model
    * verify the answer
    """
    step = AnalysisStep(REDACT_STEP, 2, model=ModelIdentity("small", "aa"))

    assert step.outdates(StepRecord(version, model)) is outdated


def test_models_with_no_file_are_told_by_name() -> None:
    """A server's model has no hash, so its name says which it is; a step with no model outdates one that had one.

    **Test steps:**

    * compare two models with no hash, of one name and of two
    * verify a step without a model outdates a record with one, and not one without
    """
    assert ModelIdentity("server").is_same_as(ModelIdentity("server"))
    assert not ModelIdentity("server").is_same_as(ModelIdentity("other"))
    assert AnalysisStep(TAG_STEP, 1).outdates(StepRecord(1, ModelIdentity("server")))
    assert not AnalysisStep(TAG_STEP, 1).outdates(StepRecord(1))
