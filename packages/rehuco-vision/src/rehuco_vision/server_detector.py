"""The detector in a server on this computer ([[reference-images#model-contracts]], #324).

It speaks the format of the server NudeNet publishes: an image goes in as the file ``f1`` of a form, and out comes
``{"prediction": [[{"class": NAME, "score": 0.9, "box": [LEFT, TOP, WIDTH, HEIGHT]}]]}``, the box in pixels.

**The images never leave this computer**: the address must be a loopback one, no proxy is asked, and a redirect is not
followed.
"""

import io
import json
import time
from ipaddress import ip_address
from threading import Lock
from typing import Any, Final
from urllib.parse import urlsplit

import requests
from PIL import Image
from rehuco_core import BlurBox, ModelIdentity, StepUnavailableError

from .region_classes import region_class_of

CONNECT_SECONDS: Final = 3.0
"""How long the server has to take a connection."""

ANSWER_SECONDS: Final = 60.0
"""How long it has to answer: a large model on a slow processor."""

RETRY_SECONDS: Final = 10.0
"""How long a server that did not answer is not asked again. The image that finds it off waits for seconds, and a scan
has thousands of images."""

LONGEST_ANSWER: Final = 4 * 1024 * 1024
"""The bytes of an answer that are read."""

JPEG_QUALITY: Final = 95
"""The quality an image is sent at."""


def server_address(text: str) -> str:
    """Check the address of a detection server.

    :param text: the address, as typed.
    :returns: it, without the spaces around it.
    :raises ValueError: it is no address, or not one on this computer; the message says so.
    """
    address = text.strip()
    try:
        parts = urlsplit(address)
        host, _ = parts.hostname, parts.port
    except ValueError as error:
        raise ValueError(f"{address} is not an address") from error
    if parts.scheme not in ("http", "https") or not host:
        raise ValueError("the address must begin with http:// or https:// and name a host")
    try:
        # the host requests connects to, which is another one when there is a backslash in the address
        host = urlsplit(requests.Request("POST", address).prepare().url or "").hostname or ""
    except (requests.RequestException, ValueError) as error:
        raise ValueError(f"{address} is not an address") from error
    try:
        is_local = host == "localhost" or ip_address(host).is_loopback
    except ValueError:
        is_local = False
    if not is_local:
        raise ValueError(f"images are only sent to localhost, this computer, never to {host}")
    return address


class ServerDetector:
    """The detector. The server says nothing of its model, so in the stamps its address stands for it.

    :param address: where images are posted.
    :raises ValueError: the address is not one on this computer.
    """

    def __init__(self, address: str) -> None:
        self.__address: Final = server_address(address)
        self.__identity: Final = ModelIdentity(self.__address)
        self.__lock: Final = Lock()
        self.__asked_again_at = 0.0
        """When a server that was off may be asked again, on the monotonic clock; under the lock."""

    @property
    def blur_region_model(self) -> ModelIdentity:
        """The server, in place of its model."""
        return self.__identity

    def check_blur_regions(self) -> None:
        """Refuse while a server that did not answer is left alone; whether it answers now, the next image finds out.

        :raises StepUnavailableError: it did not answer a moment ago.
        """
        with self.__lock:
            if time.monotonic() < self.__asked_again_at:
                raise self.__off()

    def __off(self) -> StepUnavailableError:
        """What is said of a server that does not answer."""
        return StepUnavailableError(f"the server at {self.__address} does not answer")

    def blur_regions(self, pixels: Image.Image) -> tuple[BlurBox, ...]:
        """Have the server find an image's blur regions.

        :param pixels: the image.
        :returns: the regions.
        :raises StepUnavailableError: the server does not answer, or not as it should.
        """
        self.check_blur_regions()
        encoded = io.BytesIO()
        pixels.convert("RGB").save(encoded, "JPEG", quality=JPEG_QUALITY)
        try:
            answer = self.__post(encoded.getvalue())
        except (requests.ConnectionError, requests.Timeout) as error:
            with self.__lock:
                self.__asked_again_at = time.monotonic() + RETRY_SECONDS
            raise self.__off() from error
        except requests.RequestException as error:
            raise StepUnavailableError(f"the server at {self.__address} failed: {error}") from error
        try:
            return tuple(self.__boxes(json.loads(answer), pixels.size))
        except (ValueError, TypeError, KeyError, IndexError, RecursionError, OverflowError) as error:
            raise StepUnavailableError(f"the server at {self.__address} answers in another format") from error

    def __post(self, image: bytes) -> bytes:
        """Send an image.

        :param image: the image, encoded.
        :returns: the answer, cut off where it is too long to be one.
        :raises requests.RequestException: there is none.
        """
        with requests.Session() as session:
            # no proxy of the environment's
            session.trust_env = False
            with session.post(
                self.__address,
                files={"f1": ("image.jpg", image, "image/jpeg")},
                timeout=(CONNECT_SECONDS, ANSWER_SECONDS),
                allow_redirects=False,
                stream=True,
            ) as response:
                if response.status_code != requests.codes.ok:
                    raise requests.HTTPError(f"it answered with status {response.status_code}")
                answer = bytearray()
                for chunk in response.iter_content(64 * 1024):
                    answer += chunk
                    if len(answer) > LONGEST_ANSWER:
                        break
                return bytes(answer)

    @staticmethod
    def __boxes(answer: Any, size: tuple[int, int]) -> list[BlurBox]:
        """The regions in an answer.

        :param answer: the answer.
        :param size: the image's width and height.
        :returns: the regions.
        :raises ValueError: the answer is not what it should be, as other built-in exceptions say too.
        """
        width, height = size
        found: list[BlurBox] = []
        for one in answer["prediction"][0]:
            region = region_class_of(str(one["class"]))
            score = float(one["score"])
            left, top, wide, high = map(float, one["box"])
            if not 0 <= score <= 1:
                raise ValueError(f"a score of {score}")
            if region is None:
                continue
            parts = (left / width, top / height, (left + wide) / width, (top + high) / height)
            box = BlurBox(*region, score, *(min(max(part, 0.0), 1.0) for part in parts))
            if box.right > box.left and box.bottom > box.top:
                found.append(box)
        return found
