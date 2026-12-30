"""The steps that look at an image once it has its working image, and who wants which of them
([[reference-images#analysis-on-read]], #803).

A step has a name, a version and the model it runs, if any. An image it ran on is **stamped** with the last two in the
scan sidecar, beside what was found (:class:`StepRecord`), so it runs once per image, wherever the pack is opened.
:meth:`~rehuco_core.PreviewStore.missing_steps` compares the stamps with an :class:`AnalysisWish`;
:class:`~rehuco_core.ImageAnalyzer` runs what is missing.

**Version 0 means there is nothing to run**: such a step is never missing, never run and never stamped, so an image does
not count as analyzed by a step that did nothing. ``tag`` and ``redact`` are both there, until each is registered again
with something to run.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Final

from PIL import Image

from .blur_regions import BlurBox

TAG_STEP: Final = "tag"
REDACT_STEP: Final = "redact"
"""The steps' names, as the sidecar's stamps keep them: never casually renamed."""


class StepUnavailableError(Exception):
    """A step cannot run now, whatever the image: its model's file is missing, or the server that runs it does not
    answer. It says nothing about the image, which is tried again."""


@dataclass(frozen=True, slots=True)
class ModelIdentity:
    """Which model a step runs.

    :param name: what it is called, for a person to read.
    :param sha256: the SHA-256 of its file; empty when there is no file to take it of, as with a server.
    """

    name: str
    sha256: str = ""

    def is_same_as(self, other: ModelIdentity | None) -> bool:
        """Whether both are one model: a renamed file is, and a file of the same name with other contents is not.

        :param other: the other, or ``None`` for no model.
        :returns: whether they are.
        """
        if other is None:
            return False
        return self.sha256 == other.sha256 if self.sha256 or other.sha256 else self.name == other.name


@dataclass(frozen=True, slots=True)
class StepFindings:
    """What a step found in one image.

    :param blur_boxes: the regions that can be blurred.
    """

    blur_boxes: tuple[BlurBox, ...] = ()


@dataclass(frozen=True, slots=True)
class StepRecord:
    """What is kept of a step that ran on an image.

    :param version: the step's version.
    :param model: the model it ran, or ``None`` when it runs none.
    :param findings: what it found.
    """

    version: int
    model: ModelIdentity | None = None
    findings: StepFindings = StepFindings()


def run_nothing(_pixels: Image.Image) -> StepFindings:
    """What a step at version 0 has to run."""
    return StepFindings()


def always_available() -> None:
    """What a step that needs nothing to be there has to check."""


@dataclass(frozen=True, slots=True)
class AnalysisStep:
    """One step.

    :param name: its name.
    :param version: its version, from 1 up; 0 when there is nothing to run.
    :param run: looks at a working image's pixels, which it must not change: the image's other steps look at them too.
        Called on a thread of the analyzer. Whatever it raises is the step's failure on that image, but
        :class:`StepUnavailableError`, which is nobody's.
    :param model: the model it runs, or ``None`` when it runs none.
    :param check: raises :class:`StepUnavailableError` when the step cannot run now. Called before each image is read
        and decoded, on a thread of the analyzer, so that is not done for nothing; the first call may load the model.
    """

    name: str
    version: int = 0
    run: Callable[[Image.Image], StepFindings] = run_nothing
    model: ModelIdentity | None = None
    check: Callable[[], None] = always_available

    def outdates(self, record: StepRecord) -> bool:
        """Whether an image would come out differently now: an older version of this step ran on it, or this version
        with another model. What a newer version left never is outdated, whatever its model, so two versions of the
        app never undo each other's work.

        :param record: what is kept of the step on that image.
        :returns: whether it is outdated.
        """
        if record.version != self.version:
            return record.version < self.version
        if self.model is None:
            return record.model is not None
        return not self.model.is_same_as(record.model)


@dataclass(frozen=True, slots=True)
class AnalysisWish:
    """Which steps someone wants of a record's images, and when one that ran is to run again.

    :param steps: the steps.
    :param redo_outdated: whether an image stamped by an older version of a step, or with another model, lacks it.
    :param retry_failed: whether an image a step failed on lacks it.
    """

    steps: tuple[AnalysisStep, ...] = ()
    redo_outdated: bool = False
    retry_failed: bool = False


class AnalysisSteps:
    """The steps there are, one of each name.

    :param steps: the steps to begin with, in the order they run on an image.
    """

    def __init__(self, steps: Iterable[AnalysisStep]) -> None:
        self.__steps: Final = {step.name: step for step in steps}

    def register(self, step: AnalysisStep) -> None:
        """Take a step in place of the one of its name.

        :param step: the step.
        """
        self.__steps[step.name] = step

    def on_read(self, *, enabled: bool, redaction: bool, redo_outdated: bool) -> AnalysisWish:
        """What a viewer wants of an image it shows, by the user's settings.

        :param enabled: whether images are tagged and redacted as they are viewed.
        :param redaction: whether redaction is on.
        :param redo_outdated: whether outdated results are made again as they are viewed.
        :returns: the wish; an empty one when nothing is to run on read.
        """
        return AnalysisWish(self.__wanted(redaction), redo_outdated) if enabled else AnalysisWish()

    def for_scan(self, *, redaction: bool) -> AnalysisWish:
        """What a scan wants of every image: it was asked for, so it brings a pack up to date and tries failures again.

        :param redaction: whether redaction is on.
        :returns: the wish.
        """
        return AnalysisWish(self.__wanted(redaction), redo_outdated=True, retry_failed=True)

    def __wanted(self, redaction: bool) -> tuple[AnalysisStep, ...]:
        """The steps wanted of an image.

        :param redaction: whether redaction is on.
        :returns: every step, redaction's only while it is on.
        """
        return tuple(step for step in self.__steps.values() if redaction or step.name != REDACT_STEP)


DEFAULT_ANALYSIS_STEPS: Final = AnalysisSteps((AnalysisStep(TAG_STEP), AnalysisStep(REDACT_STEP)))
"""The process-wide steps."""
