"""One gate per server or local volume, saying who reads from it next ([[reference-images#extraction]], #802).

A share asked for several files at once serves them all late, so whoever reads through a gate waits for one of its
**slots**: one for a server, all its shares together, and :data:`LOCAL_READ_SLOTS` for a local volume. A free slot goes
to the best :class:`GateTurn` waiting: by :class:`ReadRank`, then by when it was asked for.

A gate holds turns and nothing else: no thread waits in it, and it knows nothing of images, records or jobs. It never
starts, pauses or stops a job, which stays the task queue's ([[appendices.task-queue#jobs]]).
"""

import threading
from dataclasses import dataclass
from enum import IntEnum
from itertools import count
from pathlib import Path
from typing import Final

from borco_core import StorageKind, device_of

SERVER_READ_SLOTS: Final = 1
"""How many reads run at once on a server, whichever of its shares they are on."""

LOCAL_READ_SLOTS: Final = 2
"""How many reads run at once on a local volume. Measured on two SSDs: one reader already feeds twelve decoders, and
past two the first image only comes later. The second keeps one slow read from holding up the rest."""


class ReadRank(IntEnum):
    """Who reads, the lower first."""

    FULL_VIEW = 0
    """The one image shown at its full size, which its grid's thumbnails wait for (#804)."""

    ACTIVE_VIEWER = 1
    """The viewer of the document being looked at."""

    VIEWER = 2
    """Any other viewer."""

    OPEN_PACK = 3
    """What an open record's viewer does not show, extracted while the record stays open (#804)."""

    JOB = 4
    """A task-queue job."""


@dataclass(frozen=True, order=True, slots=True)
class GateTurn:
    """One read's place in line; the lesser goes first. Made by :func:`next_turn`.

    :param rank: who reads.
    :param place: its place among those of its rank. A viewer's newest request goes first, being what is on screen now;
        the rest of an open pack and a job's go in the order asked, since each always has a few waiting and its first
        would never get its turn.
    """

    rank: ReadRank
    place: int


TURN_NUMBERS: Final = count(1)
"""What places are made of: one count for every gate, so turns of two gates compare too."""


def next_turn(rank: ReadRank) -> GateTurn:
    """The turn of a request made now, behind every better one made before it.

    :param rank: whose request it is.
    :returns: the turn.
    """
    number = next(TURN_NUMBERS)
    return GateTurn(rank, number if rank >= ReadRank.OPEN_PACK else -number)


class ServerGate:
    """The read slots of one server or volume, and the turns waiting for them. Safe to use from any thread.

    :param slots: how many reads run at once.
    """

    def __init__(self, slots: int) -> None:
        self.__slots: Final = slots
        self.__lock: Final = threading.Lock()
        self.__waiting: Final[set[GateTurn]] = set()
        self.__reading: Final[set[GateTurn]] = set()

    @property
    def slots(self) -> int:
        """How many reads run at once."""
        return self.__slots

    @property
    def has_free_slot(self) -> bool:
        """Whether a read could start now."""
        with self.__lock:
            return len(self.__reading) < self.__slots

    def line_up(self, rank: ReadRank) -> GateTurn:
        """Wait for a slot.

        :param rank: who reads.
        :returns: the turn, to :meth:`start` and then to :meth:`leave`.
        """
        turn = next_turn(rank)
        with self.__lock:
            self.__waiting.add(turn)
        return turn

    def start(self, turn: GateTurn) -> bool:
        """Take a slot for a waiting turn, if one is free and no better turn waits for it.

        :param turn: the turn.
        :returns: whether its read may start.
        """
        with self.__lock:
            if len(self.__reading) >= self.__slots or turn not in self.__waiting or min(self.__waiting) != turn:
                return False
            self.__waiting.remove(turn)
            self.__reading.add(turn)
            return True

    def leave(self, turn: GateTurn) -> None:
        """Give the slot back once the read is over, or stop waiting for one; nothing the second time.

        :param turn: the turn.
        """
        with self.__lock:
            self.__waiting.discard(turn)
            self.__reading.discard(turn)


class ServerGates:  # pylint: disable=too-few-public-methods
    """The gates, one per server or local volume, made as they are asked for. Safe to use from any thread."""

    def __init__(self) -> None:
        self.__lock: Final = threading.Lock()
        self.__gates: Final[dict[str, ServerGate]] = {}

    def of(self, path: Path) -> ServerGate:
        """The gate of what a path is on, found from local state only, never by asking the server.

        :param path: an absolute path; it need not exist.
        :returns: the gate: one for all of a server's shares, however they are mounted, else the volume's own.
        """
        device = device_of(path)
        name = (device.host or str(device.root)).casefold()
        with self.__lock:
            gate = self.__gates.get(name)
            if gate is None:
                gate = ServerGate(SERVER_READ_SLOTS if device.kind is StorageKind.NETWORK else LOCAL_READ_SLOTS)
                self.__gates[name] = gate
            return gate


DEFAULT_SERVER_GATES: Final = ServerGates()
"""The process-wide gates: what makes one reader per server true whoever reads."""
