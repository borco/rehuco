"""Tests for what one copy had whole in this session (#764, [[appendices.task-queue#priority]])."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from pytest import fixture, mark
from pytest_mock import MockerFixture
from rehuco_core.copied_whole import CopiedWhole, signature_of

SOURCE = Path("a/content.zip")
TARGET = Path("b/content.zip")
ENTRY = "Intro/content.zip"


@fixture(name="stat")
def fixture_stat(mocker: MockerFixture) -> MagicMock:
    """The listing of both ends, each 13 bytes dated 7.

    :param mocker: pytest-mock fixture.
    :returns: the patched ``os.stat``, its answers by path in ``listed``.
    """
    listed = {SOURCE: (13, 7), TARGET: (13, 7)}

    def listing(path: Path) -> SimpleNamespace:
        """The stat result of ``path``, or the system's refusal."""
        if path not in listed:
            raise FileNotFoundError(path)
        size, date = listed[path]
        return SimpleNamespace(st_size=size, st_mtime_ns=date)

    stat = mocker.patch("rehuco_core.copied_whole.os.stat", side_effect=listing)
    stat.listed = listed
    return stat


def test_a_signature_is_the_size_and_the_date(stat: MagicMock) -> None:
    """**Test steps:**

    * take a file's signature
    * check it is its size and modification time
    """
    assert signature_of(SOURCE) == (13, 7)
    stat.assert_called_once_with(SOURCE)


@mark.usefixtures("stat")
def test_a_file_never_seen_is_not_held() -> None:
    """**Test steps:**

    * ask about a file nothing was noted for
    * check it is not held
    """
    assert not CopiedWhole().holds(ENTRY, SOURCE, TARGET)


@mark.usefixtures("stat")
def test_a_file_seen_whole_is_held_while_both_ends_are_as_they_were() -> None:
    """**Test steps:**

    * note a file whole, both ends as listed
    * check it is held, twice
    """
    whole = CopiedWhole()
    whole.saw(ENTRY, signature_of(SOURCE), signature_of(TARGET))

    assert whole.holds(ENTRY, SOURCE, TARGET)
    assert whole.holds(ENTRY, SOURCE, TARGET)


def test_a_file_changed_at_either_end_is_forgotten(stat: MagicMock) -> None:
    """**Test steps:**

    * note a file whole, then date its copy anew
    * check it is not held, and not held either once the copy's date is put back
    """
    whole = CopiedWhole()
    whole.saw(ENTRY, (13, 7), (13, 7))
    stat.listed[TARGET] = (13, 8)

    assert not whole.holds(ENTRY, SOURCE, TARGET)
    stat.listed[TARGET] = (13, 7)
    assert not whole.holds(ENTRY, SOURCE, TARGET)


def test_a_file_that_will_not_list_is_forgotten(stat: MagicMock) -> None:
    """**Test steps:**

    * note a file whole, then take its copy away
    * check it is not held, and not held either once the copy is back
    """
    whole = CopiedWhole()
    whole.saw(ENTRY, (13, 7), (13, 7))
    del stat.listed[TARGET]

    assert not whole.holds(ENTRY, SOURCE, TARGET)
    stat.listed[TARGET] = (13, 7)
    assert not whole.holds(ENTRY, SOURCE, TARGET)
