"""The detector behind redaction: the one the settings choose, made and put to work
([[reference-images#inference-package]], #324).

**The only module that imports** ``rehuco_vision``, which is an optional package: without it there is no detector to
choose, the redaction step has nothing to run, and everything else is as it was.
"""

import logging
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from PIL import Image
from rehuco_core import DEFAULT_ANALYSIS_STEPS, BlurClass, StepUnavailableError, redact_step

from .settings.detector_choice import DetectorChoice, DetectorKind
from .settings.persistent_settings import cache_folder
from .settings.reference_images_settings import shared_reference_images_settings

if TYPE_CHECKING:
    from rehuco_vision import ModelDescriptor, OnnxDetector, RegionClass, ServerDetector

try:
    import rehuco_vision as vision
except ImportError:
    vision = None

LOG: Final = logging.getLogger(__name__)

MODELS_FOLDER_NAME: Final = "models"
"""The cache subfolder downloaded models are in: each can be downloaded again."""

NO_PACKAGE_TEXT: Final = "Finding what to redact needs the rehuco-vision package, which is not installed."

CLASS_WORDS: Final = {
    BlurClass.MALE_GENITALS: "male genitals",
    BlurClass.FEMALE_GENITALS: "female genitals",
    BlurClass.FEMALE_NIPPLES: "female nipples",
}
"""What the classes are called for the user."""

SAMPLE_SIZE: Final = (64, 64)
"""The size of the blank image a server is tried with."""


def has_vision() -> bool:
    """Whether the package with the detectors is installed."""
    return vision is not None


def models_folder() -> Path:
    """Where downloaded models are.

    :returns: the folder. Not created by this call; a download makes it.
    """
    return cache_folder() / MODELS_FOLDER_NAME


def downloadable_models() -> Sequence[ModelDescriptor]:
    """The models that can be downloaded; none without the package."""
    return () if vision is None else vision.DOWNLOADABLE_MODELS


def download(model: ModelDescriptor, progress: Callable[[int], None]) -> None:
    """Download a model into the models' folder; called on a worker's thread.

    :param model: the model.
    :param progress: told how many bytes have come, on that thread.
    :raises ValueError: it could not be downloaded; the message says why.
    """
    if vision is None:
        raise ValueError(NO_PACKAGE_TEXT)
    try:
        vision.download_model(model, models_folder(), progress)
    except vision.ModelDownloadError as error:
        raise ValueError(f"{model.name} was not downloaded: {error}") from error


def hash_of(path: Path) -> str:
    """The SHA-256 a file is recognized by later; called on a worker's thread, since the file may be large.

    :param path: the file.
    :returns: the hash.
    :raises ValueError: the file cannot be read; the message says why.
    """
    if vision is None:
        raise ValueError(NO_PACKAGE_TEXT)
    try:
        return vision.file_sha256(path)
    except OSError as error:
        raise ValueError(f"{path} cannot be read: {error.strerror or error}") from error


def problem_with(choice: DetectorChoice) -> str:
    """Why a choice cannot be made as it stands, without looking at any file or asking any server.

    :param choice: the choice.
    :returns: the reason; empty when it can.
    """
    try:
        detector_of(choice)
    except ValueError as error:
        return sentence(error)
    return ""


def sentence(reason: Exception) -> str:
    """A reason as a line of its own: the detectors word theirs to go on after a colon, as in the log.

    :param reason: the reason.
    :returns: it, with a capital and a full stop.
    """
    text = str(reason).removesuffix(".")
    return f"{text[:1].upper()}{text[1:]}."


def detector_of(choice: DetectorChoice) -> OnnxDetector | ServerDetector | None:
    """The detector a choice names. Nothing is loaded or asked yet.

    :param choice: the choice.
    :returns: the detector, or ``None`` for none.
    :raises ValueError: there is no such detector; the message says why.
    """
    if choice.kind is DetectorKind.NONE:
        return None
    if vision is None:
        raise ValueError(NO_PACKAGE_TEXT)
    if choice.kind is DetectorKind.SERVER:
        return vision.ServerDetector(choice.value)
    if choice.kind is DetectorKind.FILE:
        path = Path(choice.value)
        if not choice.sha256:
            raise ValueError(f"{path.name} has not been read yet")
        return vision.OnnxDetector(path, choice.sha256, path.name)
    for model in downloadable_models():
        if model.key == choice.value:
            return vision.OnnxDetector(model.path(models_folder()), model.sha256, model.name)
    raise ValueError(f"this version knows no model called {choice.value}")


def try_detector(choice: DetectorChoice) -> str:
    """Try a detector out: ask what its model finds, which loads a file never looked at before and no other, or ask its
    server about a blank image. Called on a worker's thread.

    :param choice: which.
    :returns: what it finds, for the user to read.
    :raises ValueError: it cannot be used; the message says why.
    """
    for model in downloadable_models():
        if (choice.kind, choice.value) == (DetectorKind.MODEL, model.key) and not model.is_downloaded(models_folder()):
            raise ValueError(f"{model.name} is not downloaded.")
    detector: Any = detector_of(choice)
    if detector is None:
        return "Without a detector nothing is found to redact."
    try:
        if choice.kind is DetectorKind.SERVER:
            detector.blur_regions(Image.new("RGB", SAMPLE_SIZE))
            return "The server answers."
        return finds_text(detector.finds())
    except StepUnavailableError as error:
        raise ValueError(sentence(error)) from error


def finds_text(finds: frozenset[RegionClass]) -> str:
    """Say what a model finds.

    :param finds: the classes it knows.
    :returns: a sentence.
    """
    parts: list[str] = []
    for blur_class, words in CLASS_WORDS.items():
        states = [word for exposed, word in ((True, "exposed"), (False, "covered")) if (blur_class, exposed) in finds]
        if states:
            parts.append(f"{words} ({' or '.join(states)})")
    return f"Finds {', '.join(parts)}."


def use_detector(text: str) -> None:
    """Have the redaction step run the detector the settings choose from now on; what is running ends with the old one.
    No model is loaded or unloaded by it: the first image that is looked at does that.

    :param text: the settings value.
    """
    try:
        detector = detector_of(DetectorChoice.parse(text))
    except ValueError as error:
        LOG.warning("Nothing is found to redact: %s", error)
        detector = None
    DEFAULT_ANALYSIS_STEPS.register(redact_step(detector))


def follow_detector_setting() -> None:
    """Use the detector chosen, now and after every change.

    Called once, before the first window: its documents ask for the step as they open, and they follow the setting too,
    after this, since the slots of a signal run in the order they were connected.
    """
    analysis: Any = shared_reference_images_settings().analysis
    analysis.detector_changed.connect(use_detector)
    use_detector(analysis.detector)
