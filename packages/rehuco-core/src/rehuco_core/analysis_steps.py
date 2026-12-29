"""The steps that look at an image once it has its working image, and who wants which of them
([[reference-images#analysis-on-read]], #803).

A step has a name and a version. An image it ran on is **stamped** with that version in the scan sidecar, so it runs
once per image, wherever the pack is opened. :meth:`~rehuco_core.PreviewStore.missing_steps` compares the stamps with
an :class:`AnalysisWish`; :class:`~rehuco_core.ImageAnalyzer` runs what is missing.

**Version 0 means there is nothing to run**: such a step is never missing, never run and never stamped, so an image does
not count as analyzed by a step that did nothing. ``tag`` and ``redact`` are both there, until each is registered again
with something to run.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Final

from PIL import Image

TAG_STEP: Final = "tag"
REDACT_STEP: Final = "redact"
"""The steps' names, as the sidecar's stamps keep them: never casually renamed."""


def run_nothing(_pixels: Image.Image) -> None:
    """What a step at version 0 has to run."""


@dataclass(frozen=True, slots=True)
class AnalysisStep:
    """One step.

    :param name: its name.
    :param version: its version, from 1 up; 0 when there is nothing to run.
    :param run: looks at a working image's pixels, which it must not change: the image's other steps look at them too.
        Called on a thread of the analyzer. Whatever it raises is the step's failure on that image.
    """

    name: str
    version: int = 0
    run: Callable[[Image.Image], None] = run_nothing


@dataclass(frozen=True, slots=True)
class AnalysisWish:
    """Which steps someone wants of a record's images, and when one that ran is to run again.

    :param steps: the steps.
    :param redo_outdated: whether an image stamped by an older version of a step lacks it.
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
