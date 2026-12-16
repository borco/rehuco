"""A place a move no longer goes to, and has still to give back (#743): kept in the move's state, so a crash between the
new place's reservation and the old one's removal leaves nothing behind (:mod:`~rehuco_core.move_redirect`).
"""

from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, Final
from uuid import UUID

from .move_reservation import MoveReservation
from .prefix_buckets import BucketChain, restored_buckets

OWED_ROOT_KEY: Final = "root"
OWED_INTO_KEY: Final = "into"
OWED_NAME_KEY: Final = "name"
OWED_CHAINS_KEY: Final = "bucket_chains"
OWED_RESERVATION_KEY: Final = "reservation"
"""The keys an :class:`OwedPlace` writes itself down under."""


@dataclass(frozen=True, slots=True)
class OwedPlace:
    """A place a move no longer goes to, whose reservation it has still to give back.

    :param root: the root it is in.
    :param into: the folder the record's own entry would have landed in, under the root, its buckets included.
    :param name: the record's name there.
    :param chains: the buckets it went into.
    :param reservation: the reservation.
    """

    root: UUID
    into: PurePosixPath
    name: str
    chains: tuple[BucketChain, ...]
    reservation: MoveReservation

    def to_state(self) -> dict[str, Any]:
        """This place as JSON primitives.

        :returns: the state.
        """
        return {
            OWED_ROOT_KEY: str(self.root),
            OWED_INTO_KEY: self.into.as_posix(),
            OWED_NAME_KEY: self.name,
            OWED_CHAINS_KEY: [chain.to_state() for chain in self.chains],
            OWED_RESERVATION_KEY: self.reservation.to_state(),
        }

    @classmethod
    def from_state(cls, state: Any) -> OwedPlace:
        """A place from what :meth:`to_state` wrote.

        :param state: the saved value.
        :returns: the place.
        :raises ValueError: the value is not the shape written.
        """
        if not isinstance(state, dict):
            raise ValueError("A place a saved move owes is not an object.")
        root, into, name = (state.get(key) for key in (OWED_ROOT_KEY, OWED_INTO_KEY, OWED_NAME_KEY))
        reservation = MoveReservation.from_state(state.get(OWED_RESERVATION_KEY))
        if not (isinstance(root, str) and isinstance(into, str) and isinstance(name, str) and name and reservation):
            raise ValueError("A place a saved move owes names no place or no reservation.")
        _, chains = restored_buckets([], state.get(OWED_CHAINS_KEY, []))
        return cls(UUID(root), PurePosixPath(into), name, chains, reservation)


def restored_owed(state: Any) -> tuple[OwedPlace, ...]:
    """The places a saved move still owes.

    :param state: the saved list; ``None`` for a move saved before #743.
    :returns: them.
    :raises ValueError: the value is not the shape written.
    """
    if state is None:
        return ()
    if not isinstance(state, list):
        raise ValueError("The places a saved move owes are not a list.")
    return tuple(OwedPlace.from_state(place) for place in state)
