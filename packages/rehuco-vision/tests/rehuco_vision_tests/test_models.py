"""Tests for the models that can be downloaded, and the download (#324). Nothing is fetched from the internet; the files
are real ones under ``tmp_path``."""

import hashlib
from pathlib import Path
from typing import Final
from unittest.mock import MagicMock

import requests
from pytest import fixture, mark, param, raises
from pytest_mock import MockerFixture
from rehuco_vision import DOWNLOADABLE_MODELS, ModelDescriptor, ModelDownloadError, download_model

CONTENTS: Final = b"a model in a few pieces"
MODEL: Final = ModelDescriptor(
    key="small",
    name="Small",
    url="https://example.com/small.onnx",
    sha256=hashlib.sha256(CONTENTS).hexdigest(),
    size=len(CONTENTS),
    license_name="MIT",
    license_url="https://example.com/license",
)


@fixture(name="response")
def fixture_response(mocker: MockerFixture) -> MagicMock:
    """The stand-in answer to the download, the file in two pieces.

    :param mocker: pytest-mock fixture.
    :returns: it.
    """
    response = mocker.patch("rehuco_vision.models.requests.get").return_value.__enter__.return_value
    response.iter_content.side_effect = lambda size: iter([CONTENTS[:7], CONTENTS[7:]])
    return response


def test_every_model_offered_is_pinned_and_licensed() -> None:
    """Each entry names one file by its hash, over https, with a license to show.

    **Test steps:**

    * go through the models
    * verify each one's address, hash, size and license, and that no two share a key
    """
    for model in DOWNLOADABLE_MODELS:
        assert model.url.startswith("https://")
        assert len(bytes.fromhex(model.sha256)) == 32
        assert model.size > 0
        assert model.license_name and model.license_url.startswith("https://")
    assert len({model.key for model in DOWNLOADABLE_MODELS}) == len(DOWNLOADABLE_MODELS)


def test_a_model_is_downloaded_into_a_folder(response: MagicMock, tmp_path: Path) -> None:
    """The folder is made, the progress told, and the file there under its own name alone.

    **Test steps:**

    * download into a folder that is not there
    * verify the file, what was said on the way, and that the model counts as downloaded
    """
    folder = tmp_path / "models"
    assert not MODEL.is_downloaded(folder)
    said: list[int] = []

    path = download_model(MODEL, folder, said.append)

    response.raise_for_status.assert_called_once()
    assert path == MODEL.path(folder)
    assert path.read_bytes() == CONTENTS
    assert said == [7, len(CONTENTS)]
    assert list(folder.iterdir()) == [path]
    assert MODEL.is_downloaded(folder)


@mark.parametrize(
    "served",
    [
        param([b"another model of a size"], id="another file"),
        param([CONTENTS[:7]], id="cut short"),
        param([CONTENTS, b"more"], id="too long"),
        param([], id="empty"),
    ],
)
def test_a_file_that_is_not_the_one_is_refused(response: MagicMock, tmp_path: Path, served: list[bytes]) -> None:
    """What the address serves is taken only if it has the hash; nothing of it is left, and a file that was there stays.

    **Test steps:**

    * have the address serve something else, with an older file there
    * verify the refusal, and that the older file is alone and as it was
    """
    MODEL.path(tmp_path).write_bytes(b"older")
    response.iter_content.side_effect = lambda size: iter(served)

    with raises(ModelDownloadError, match="is not the file it should be"):
        download_model(MODEL, tmp_path, lambda _: None)

    assert [path.read_bytes() for path in tmp_path.iterdir()] == [b"older"]


@mark.parametrize("error", [requests.ConnectionError("no route"), requests.HTTPError("404")])
def test_a_download_that_fails_says_so(response: MagicMock, tmp_path: Path, error: Exception) -> None:
    """The reason is one a user can read, and nothing is left.

    **Test steps:**

    * have the request fail
    * verify the reason names the address, and the folder is empty
    """
    response.raise_for_status.side_effect = error

    with raises(ModelDownloadError, match="could not be fetched from https://example.com"):
        download_model(MODEL, tmp_path, lambda _: None)

    assert not list(tmp_path.iterdir())


def test_a_folder_that_cannot_be_written_says_so(response: MagicMock, tmp_path: Path) -> None:
    """A full disk or a file in the folder's place is told apart from the network.

    **Test steps:**

    * download into a folder whose name a file has
    * verify the reason
    """
    assert response
    (tmp_path / "models").write_text("a file", encoding="utf-8")

    with raises(ModelDownloadError, match="could not be written"):
        download_model(MODEL, tmp_path / "models", lambda _: None)
