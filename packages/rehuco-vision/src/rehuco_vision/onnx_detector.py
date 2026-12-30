"""The detector in an ONNX file ([[reference-images#inference-package]], #324): which file, and that it is still the one
that was chosen.

**One model is kept loaded**, whichever detector asked for it (:class:`LoadedModels`). Choosing another detector loads
and unloads nothing; the first image that needs another model has it loaded in place of the one kept.
"""

import hashlib
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING, Final, NamedTuple

from PIL import Image
from rehuco_core import BlurBox, ModelIdentity, StepUnavailableError

from .region_classes import RegionClass

if TYPE_CHECKING:
    from .onnx_model import OnnxModel


class ModelFile(NamedTuple):
    """A model's file as it was found: one that is replaced is another.

    :param path: the file.
    :param sha256: the SHA-256 it was chosen with.
    :param size: its size, in bytes.
    :param modified: when it was last written, in nanoseconds.
    """

    path: Path
    sha256: str
    size: int
    modified: int


class LoadedModels:
    """The model kept loaded, and what is known of each file that was looked at, so that none is read twice to learn the
    same thing. Used from any thread; a file is loaded under the lock, so two threads never load one each."""

    def __init__(self) -> None:
        self.__lock: Final = Lock()
        # all of it under the lock
        self.__kept: tuple[ModelFile, OnnxModel] | None = None
        self.__finds: Final[dict[ModelFile, frozenset[RegionClass]]] = {}
        self.__refused: Final[dict[ModelFile, str]] = {}

    def model(self, path: Path, sha256: str) -> OnnxModel:
        """The model in a file, to look at images with: loaded if it is not the one kept, and kept in place of that one.

        :param path: the file.
        :param sha256: the SHA-256 it was chosen with.
        :returns: the model.
        :raises StepUnavailableError: the file is missing, is another one now, or is no model of this kind.
        """
        with self.__lock:
            file = self.__found(path, sha256)
            if self.__kept is None or self.__kept[0] != file:
                self.__kept = (file, self.__load(file))
            return self.__kept[1]

    def finds(self, path: Path, sha256: str) -> frozenset[RegionClass]:
        """Which classes the model in a file knows. A file not looked at before is loaded for it, and kept only when no
        model is: asking never takes away the model images are looked at with.

        :param path: the file.
        :param sha256: the SHA-256 it was chosen with.
        :returns: the classes.
        :raises StepUnavailableError: the file is missing, is another one now, or is no model of this kind.
        """
        with self.__lock:
            file = self.__found(path, sha256)
            if file not in self.__finds:
                model = self.__load(file)
                if self.__kept is None:
                    self.__kept = (file, model)
            return self.__finds[file]

    @staticmethod
    def __found(path: Path, sha256: str) -> ModelFile:
        """Look at a file, without reading it.

        :param path: the file.
        :param sha256: the SHA-256 it was chosen with.
        :returns: the file as it is now.
        :raises StepUnavailableError: it is not there.
        """
        try:
            found = path.stat()
        except OSError as error:
            raise StepUnavailableError(f"{path} cannot be read: {error.strerror or error}") from error
        return ModelFile(path, sha256, found.st_size, found.st_mtime_ns)

    def __load(self, file: ModelFile) -> OnnxModel:
        """Load a file's model, unless the file was refused as it is now; under the lock.

        :param file: the file.
        :returns: the model.
        :raises StepUnavailableError: the file cannot be read, is not the one that was chosen, or is no model of this
            kind.
        """
        if file in self.__refused:
            raise StepUnavailableError(self.__refused[file])
        try:
            contents = file.path.read_bytes()
        except OSError as error:
            raise StepUnavailableError(f"{file.path} cannot be read: {error.strerror or error}") from error
        try:
            model = self.__made(file, contents)
        except StepUnavailableError as error:
            self.__refused[file] = str(error)
            raise
        self.__finds[file] = model.finds
        return model

    @staticmethod
    def __made(file: ModelFile, contents: bytes) -> OnnxModel:
        """Make the model of a file's bytes.

        :param file: the file.
        :param contents: its bytes.
        :returns: the model.
        :raises StepUnavailableError: they are not those of the file that was chosen, or no model of this kind.
        """
        if hashlib.sha256(contents).hexdigest() != file.sha256:
            raise StepUnavailableError(f"{file.path} is not the file that was chosen: it has changed since")
        # with the first image, not as the app starts: ONNX Runtime and NumPy come with it
        try:
            from .onnx_model import OnnxModel  # pylint: disable=import-outside-toplevel
        except ImportError as error:
            # its libraries need a newer system than Python does
            raise StepUnavailableError(f"ONNX Runtime cannot be loaded on this computer: {error}") from error
        try:
            return OnnxModel(contents)
        except StepUnavailableError as error:
            raise StepUnavailableError(f"{file.path.name} cannot be used: {error}") from error


LOADED_MODELS: Final = LoadedModels()
"""The process's own."""


class OnnxDetector:
    """The detector. Making one reads nothing: the file is loaded with the first image, on whichever thread has it, and
    only if its contents have the SHA-256 they had when it was chosen: the stamps say that is what looked at the images.
    A detector of the file whose model is loaded already uses that one.

    :param path: the file.
    :param sha256: its SHA-256.
    :param name: what the model is called in the stamps.
    """

    def __init__(self, path: Path, sha256: str, name: str) -> None:
        self.__path: Final = path
        self.__identity: Final = ModelIdentity(name, sha256)
        self.__model: OnnxModel | None = None
        """The model, once this detector has looked at an image: it goes on with it, whatever is loaded since."""

    @property
    def blur_region_model(self) -> ModelIdentity:
        """The model, known without loading it."""
        return self.__identity

    def finds(self) -> frozenset[RegionClass]:
        """Say which classes the model knows; it is loaded for that only if its file was never looked at.

        :returns: the classes.
        :raises StepUnavailableError: it cannot be used.
        """
        return LOADED_MODELS.finds(self.__path, self.__identity.sha256)

    def check_blur_regions(self) -> None:
        """Have the model loaded, if it is not.

        :raises StepUnavailableError: it cannot be used.
        """
        self.__loaded()

    def blur_regions(self, pixels: Image.Image) -> tuple[BlurBox, ...]:
        """Find an image's blur regions.

        :param pixels: the image.
        :returns: the regions.
        :raises StepUnavailableError: the model cannot be used.
        """
        return self.__loaded().blur_regions(pixels)

    def __loaded(self) -> OnnxModel:
        """The model, loaded if it was not.

        :returns: it.
        :raises StepUnavailableError: the file is missing, is another one now, or is no model of this kind.
        """
        # two threads that come here at once are given the same one
        if self.__model is None:
            self.__model = LOADED_MODELS.model(self.__path, self.__identity.sha256)
        return self.__model
