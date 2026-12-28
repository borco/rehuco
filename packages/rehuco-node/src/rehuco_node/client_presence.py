"""Which devices are using the web pages: those whose session made a request in the last minute (#515).

A device is named by its session (#422). An open page will ping, so a device reading it stays counted; until there are
pages, a device counts for a minute after each request.
"""

import threading
import time
from typing import Final

PRESENT_SECONDS: Final = 60.0
"""How long after its last request a device is counted."""


class ClientPresence:
    """The devices seen lately. Safe to call from any thread."""

    def __init__(self) -> None:
        self.__lock: Final = threading.Lock()
        self.__seen: Final[dict[str, float]] = {}

    def seen(self, device: str, now: float | None = None) -> None:
        """Note a device's request.

        :param device: what identifies the device.
        :param now: the monotonic time of the request; the current one when ``None``.
        """
        with self.__lock:
            self.__seen[device] = time.monotonic() if now is None else now

    def forget(self, device: str) -> None:
        """Stop counting a device at once; one never seen is ignored.

        :param device: what identifies the device.
        """
        with self.__lock:
            self.__seen.pop(device, None)

    def count(self, now: float | None = None) -> int:
        """How many devices made a request within :data:`PRESENT_SECONDS`; older ones are forgotten.

        :param now: the monotonic time to judge at; the current one when ``None``.
        """
        now = time.monotonic() if now is None else now
        with self.__lock:
            for device in [device for device, seen in self.__seen.items() if now - seen >= PRESENT_SECONDS]:
                del self.__seen[device]
            return len(self.__seen)
