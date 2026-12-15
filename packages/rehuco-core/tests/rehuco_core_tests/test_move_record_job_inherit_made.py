"""Tests for the folders a replaced move made on the way to its place, handed to the move that replaces it (#740).

The fixtures and helpers of :mod:`test_move_record_job` and its siblings are imported by name.
"""

from pathlib import Path, PurePosixPath
from typing import Any
from unittest.mock import MagicMock
from uuid import UUID

from pytest import mark, param
from pytest_mock import MockerFixture
from rehuco_core import MoveMode, inherit_made

from rehuco_core_tests.test_move_record_job import (  # noqa: F401  # pylint: disable=unused-import
    DESTINATION_ROOT,
    INTO,
    SOURCE_ROOT,
    fixture_host,
    fixture_roots,
    holds_nothing,
    make_record,
    mover,
    synchronous_threads,
)
from rehuco_core_tests.test_move_record_job_reserve import queued


def test_a_move_replacing_another_gives_back_the_folders_that_one_made(
    roots: dict[UUID, Path], host: MagicMock, mocker: MockerFixture
) -> None:
    """The folders the first move made on its way are found there by the second, so they are in neither's own
    reservation once the first is gone: handed over, they go, empty, with the second.

    **Test steps:**

    * reserve a place, then another beside it for a second move, and hand the first's folders to the second
    * give the first's place back, and check the folders stay, the second's place in them
    * give the second's back, and check the destination holds nothing
    """
    synchronous_threads(mocker)
    record = make_record(roots[SOURCE_ROOT])
    first, second = mover(record, host), mover(record, host, new_name="Other")
    assert queued(first) is None and queued(second) is None
    assert first.reservation is not None and second.reservation is not None
    assert second.reservation.made == ()

    assert inherit_made(second, first)

    assert second.reservation.made == first.reservation.made == ("Smith", "Smith/2024")
    assert not inherit_made(second, first)
    first.abandon()
    assert [entry.name for entry in (roots[DESTINATION_ROOT] / INTO).iterdir()] == ["Other"]
    second.abandon()
    assert holds_nothing(roots[DESTINATION_ROOT])


@mark.parametrize(
    "options",
    [
        param({"mode": MoveMode.RENAME}, id="a-rename-reserves-nothing"),
        param({"into": PurePosixPath("Jones")}, id="a-place-outside-them"),
    ],
)
def test_folders_a_move_is_not_inside_or_holds_no_place_in_are_not_handed_over(
    roots: dict[UUID, Path], host: MagicMock, options: dict[str, Any]
) -> None:
    """Only a move holding a place inside the folders takes them.

    **Test steps:**

    * reserve a place, then queue a second move that reserves nothing, or a place elsewhere
    * check nothing is handed over, either way round for the one with no reservation
    """
    record = make_record(roots[SOURCE_ROOT])
    first, second = mover(record, host), mover(record, host, new_name="Other", **options)
    assert queued(first) is None and queued(second) is None
    before = second.reservation

    assert not inherit_made(second, first)
    assert second.reservation == before
    assert second.reservation is not None or not inherit_made(first, second)
