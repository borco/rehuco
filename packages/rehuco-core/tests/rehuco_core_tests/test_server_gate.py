"""Tests for the read gates, one per server or local volume (#802): who reads next, and which paths share a gate."""

from collections.abc import Sequence
from pathlib import Path
from typing import Final

from borco_core import Device, StorageKind
from pytest import mark, param
from pytest_mock import MockerFixture
from rehuco_core import ReadRank, ServerGate, ServerGates
from rehuco_core.server_gate import LOCAL_READ_SLOTS, SERVER_READ_SLOTS

MODULE: Final = "rehuco_core.server_gate"
"""The module under test, whose own names the tests patch."""


# region Who reads next


@mark.parametrize(
    ("ranks", "expected"),
    [
        param([ReadRank.JOB, ReadRank.VIEWER, ReadRank.ACTIVE_VIEWER], [2, 1, 0], id="by rank"),
        param([ReadRank.JOB, ReadRank.OPEN_PACK, ReadRank.VIEWER], [2, 1, 0], id="an open pack between"),
        param([ReadRank.ACTIVE_VIEWER, ReadRank.FULL_VIEW, ReadRank.ACTIVE_VIEWER], [1, 2, 0], id="a full view first"),
        param([ReadRank.FULL_VIEW] * 3, [2, 1, 0], id="the newest full view first"),
        param([ReadRank.OPEN_PACK] * 3, [0, 1, 2], id="an open pack's in the order asked"),
        param([ReadRank.ACTIVE_VIEWER] * 3, [2, 1, 0], id="the active viewer's newest first"),
        param([ReadRank.VIEWER] * 3, [2, 1, 0], id="another viewer's newest first"),
        param([ReadRank.JOB] * 3, [0, 1, 2], id="a job's in the order asked"),
    ],
)
def test_the_best_turn_reads_next(ranks: Sequence[ReadRank], expected: list[int]) -> None:
    """The one free slot goes to the best turn waiting, and to no other.

    **Test steps:**

    * line up three reads at a gate of one slot
    * again and again, try every turn from the first, and give the slot back
    * verify the order they read in
    """
    gate = ServerGate(1)
    turns = [gate.line_up(rank) for rank in ranks]

    order: list[int] = []
    for _ in turns:
        (reading,) = [number for number, turn in enumerate(turns) if gate.start(turn)]
        order.append(reading)
        gate.leave(turns[reading])

    assert order == expected


def test_no_more_reads_run_than_there_are_slots() -> None:
    """A read waits while every slot is taken, even the best of them; giving one back twice frees one.

    **Test steps:**

    * start two reads at a gate of two slots, then try a viewer's
    * give one slot back twice, and verify the viewer's read starts and a fourth does not
    """
    gate = ServerGate(2)
    first, second = gate.line_up(ReadRank.JOB), gate.line_up(ReadRank.JOB)
    assert gate.start(first)
    assert gate.has_free_slot
    assert gate.start(second)
    viewer = gate.line_up(ReadRank.ACTIVE_VIEWER)

    assert not gate.has_free_slot
    assert not gate.start(viewer)

    gate.leave(first)
    gate.leave(first)
    assert gate.start(viewer)
    assert not gate.start(gate.line_up(ReadRank.ACTIVE_VIEWER))
    assert gate.slots == 2


def test_a_turn_taken_back_holds_up_nobody() -> None:
    """A read withdrawn while it waits neither starts nor keeps the next one waiting, and a turn reads once.

    **Test steps:**

    * line up a viewer's read and a job's, and take the viewer's back
    * verify it does not start, the job's does, and does not start again
    """
    gate = ServerGate(2)
    viewer, job = gate.line_up(ReadRank.VIEWER), gate.line_up(ReadRank.JOB)

    gate.leave(viewer)

    assert not gate.start(viewer)
    assert gate.start(job)
    assert not gate.start(job)


# endregion

# region Which gate


def test_a_server_has_one_gate_whatever_it_is_reached_by(mocker: MockerFixture) -> None:
    """All shares of a server, by letter or by name and in any case, are read through one gate; another server has its
    own.

    **Test steps:**

    * ask for the gate of a mapped letter, of two shares by name, and of another server
    * verify which are the same, and how many reads each lets run
    """
    devices = {
        "T": Device(StorageKind.NETWORK, Path("T:/"), "nas"),
        "one": Device(StorageKind.NETWORK, Path("//NAS/one/"), "NAS"),
        "two": Device(StorageKind.NETWORK, Path("//nas/two/"), "nas"),
        "other": Device(StorageKind.NETWORK, Path("//other/one/"), "other"),
    }
    mocker.patch(f"{MODULE}.device_of", side_effect=lambda path: devices[path.name])
    gates = ServerGates()

    letter, one, two, other = (gates.of(Path(name)) for name in devices)

    assert letter is one is two
    assert other is not letter
    assert letter.slots == other.slots == SERVER_READ_SLOTS == 1


def test_a_local_volume_has_a_gate_of_its_own(mocker: MockerFixture) -> None:
    """Local volumes are told apart by where they start; one mounted from a server nothing names still counts as one.

    **Test steps:**

    * ask for the gates of two disks, one of them twice, and of a share with no name
    * verify which are the same, and how many reads each lets run
    """
    devices = {
        "c": Device(StorageKind.LOCAL, Path("C:/")),
        "d": Device(StorageKind.LOCAL, Path("D:/")),
        "nameless": Device(StorageKind.NETWORK, Path("W:/")),
    }
    mocker.patch(f"{MODULE}.device_of", side_effect=lambda path: devices[path.name])
    gates = ServerGates()

    assert gates.of(Path("c")) is gates.of(Path("c")) is not gates.of(Path("d"))
    assert gates.of(Path("c")).slots == LOCAL_READ_SLOTS
    assert gates.of(Path("nameless")).slots == SERVER_READ_SLOTS


# endregion
