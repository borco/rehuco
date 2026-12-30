"""What the analysis asks of whoever runs the models ([[reference-images#inference-package]], #324).

The models are an optional package's, ``rehuco-vision``, which this one never imports: the app hands its backend over as
an :class:`InferenceBackend`, and :func:`redact_step` makes the analysis step of it. With no backend the step stays at
version 0, nothing runs, and no image has any box.
"""

from typing import Final, Protocol

from PIL import Image

from .analysis_steps import REDACT_STEP, AnalysisStep, ModelIdentity, StepFindings
from .blur_regions import BlurBox

BLUR_REGIONS_CONTRACT: Final = 1
"""The version of what the blur-region stage promises, whichever model fills it: its classes, how other names are mapped
onto them, and which of an ONNX model's boxes are kept. Raised when a result made before would come out differently."""


class InferenceBackend(Protocol):
    """Whoever runs the models: one model and one method per stage."""

    @property
    def blur_region_model(self) -> ModelIdentity:
        """The model that finds the blur regions, known without loading it."""
        ...  # pylint: disable=unnecessary-ellipsis

    def check_blur_regions(self) -> None:
        """Say whether the model can be used now, before an image is read and decoded for it; the first call may load
        it. Called on several threads at once, once for every image, so it is quick from then on.

        :raises StepUnavailableError: it cannot.
        """
        ...  # pylint: disable=unnecessary-ellipsis

    def blur_regions(self, pixels: Image.Image) -> tuple[BlurBox, ...]:
        """Find an image's blur regions. Called on several threads at once.

        :param pixels: the working image, not to be changed.
        :returns: the regions, none when there are none.
        :raises StepUnavailableError: the model cannot be used now, whatever the image.
        """
        ...  # pylint: disable=unnecessary-ellipsis


def redact_step(backend: InferenceBackend | None) -> AnalysisStep:
    """The analysis step that finds blur regions.

    :param backend: who runs the model, or ``None`` when there is none.
    :returns: the step; with nothing to run when there is no backend.
    """
    if backend is None:
        return AnalysisStep(REDACT_STEP)

    def run(pixels: Image.Image) -> StepFindings:
        return StepFindings(blur_boxes=backend.blur_regions(pixels))

    return AnalysisStep(REDACT_STEP, BLUR_REGIONS_CONTRACT, run, backend.blur_region_model, backend.check_blur_regions)
