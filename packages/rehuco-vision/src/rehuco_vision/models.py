"""The models that can be downloaded, and the download ([[reference-images#model-contracts]], #324).

Nothing here is fetched but when the user asks for it, with its license in front of them. Each entry is pinned to one
file by its SHA-256, so it does not matter whose copy the address serves.
"""

import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import requests

LOG: Final = logging.getLogger(__name__)

CHUNK_SIZE: Final = 256 * 1024
"""How much is read at a time, of a download or of a file to hash."""

TIMEOUT_SECONDS: Final = 30.0
"""How long a download waits to connect, and for its next bytes."""


class ModelDownloadError(Exception):
    """A model could not be downloaded; the message says why, for the user to read."""


@dataclass(frozen=True, slots=True)
class ModelDescriptor:
    """A model that can be downloaded.

    :param key: what it is called in the settings, and its file in the models' folder: never renamed.
    :param name: what it is called for the user, and in the stamps.
    :param url: where the file is.
    :param sha256: the file's SHA-256.
    :param size: the file's size, in bytes.
    :param license_name: the license its author gave it.
    :param license_url: where to read that.
    """

    key: str
    name: str
    url: str
    sha256: str
    size: int
    license_name: str
    license_url: str

    def path(self, folder: Path) -> Path:
        """Where the file goes.

        :param folder: the models' folder.
        :returns: the path.
        """
        return folder / f"{self.key}.onnx"

    def is_downloaded(self, folder: Path) -> bool:
        """Whether the file is there, going by its size; what is in it is checked as it is loaded.

        :param folder: the models' folder.
        :returns: whether it is.
        """
        try:
            return self.path(folder).stat().st_size == self.size
        except OSError:
            return False


DOWNLOADABLE_MODELS: Final = (
    # Copies of the files of NudeNet's own v3.4 release, which GitHub hands out to a logged-in user only: each has the
    # SHA-256 of the original
    ModelDescriptor(
        key="nudenet_320n",
        name="NudeNet 320n",
        url="https://huggingface.co/deepghs/nudenet_onnx/resolve/44956a0587943016350c7815f9e0dec089d45cae/320n.onnx",
        sha256="c15d8273adad2d0a92f014cc69ab2d6c311a06777a55545f2c4eb46f51911f0f",
        size=12_150_158,
        license_name="AGPL-3.0",
        license_url="https://github.com/notAI-tech/NudeNet",
    ),
    ModelDescriptor(
        key="nudenet_640m",
        name="NudeNet 640m",
        url="https://huggingface.co/SimonJoz/nudenet/resolve/2b20805bd4ab2a9edbbb99fa862f68411c00286a/640m.onnx",
        sha256="04fe3d77980780c1f8297dc6d7f942fd5b3abe6942a188f742a85241e4f634eb",
        size=103_538_690,
        license_name="AGPL-3.0",
        license_url="https://github.com/notAI-tech/NudeNet",
    ),
)
"""The models offered, the smallest first."""


def file_sha256(path: Path) -> str:
    """The SHA-256 of a file.

    :param path: the file.
    :returns: it, in lower case.
    :raises OSError: the file cannot be read.
    """
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def download_model(descriptor: ModelDescriptor, folder: Path, progress: Callable[[int], None]) -> Path:
    """Download a model into a folder. It gets its name once it is whole and is the file it should be, so a download cut
    short leaves at most a ``.part`` file, which the next one writes over.

    :param descriptor: the model.
    :param folder: the models' folder, made if it is not there.
    :param progress: told how many bytes have come, after each piece.
    :returns: the file.
    :raises ModelDownloadError: it did not come, or is not the file it should be; nothing is left of it.
    """
    target = descriptor.path(folder)
    part = target.with_name(f"{target.name}.part")
    try:
        folder.mkdir(parents=True, exist_ok=True)
        try:
            fetch(descriptor, part, progress)
            part.replace(target)
        finally:
            part.unlink(missing_ok=True)
    except requests.RequestException as error:
        LOG.warning("%s could not be downloaded.", descriptor.name, exc_info=True)
        raise ModelDownloadError(f"it could not be fetched from {descriptor.url}") from error
    except OSError as error:
        raise ModelDownloadError(f"it could not be written: {error}") from error
    return target


def fetch(descriptor: ModelDescriptor, part: Path, progress: Callable[[int], None]) -> None:
    """Fetch a model's file, and check that it is the one it should be.

    :param descriptor: the model.
    :param part: where to write it.
    :param progress: told how many bytes have come, after each piece.
    :raises ModelDownloadError: it is another file.
    """
    digest = hashlib.sha256()
    received = 0
    with requests.get(descriptor.url, stream=True, timeout=TIMEOUT_SECONDS) as response, part.open("wb") as file:
        response.raise_for_status()
        for chunk in response.iter_content(CHUNK_SIZE):
            received += len(chunk)
            if received > descriptor.size:
                break
            digest.update(chunk)
            file.write(chunk)
            progress(received)
    if received != descriptor.size or digest.hexdigest() != descriptor.sha256:
        raise ModelDownloadError(f"what {descriptor.url} serves is not the file it should be")
