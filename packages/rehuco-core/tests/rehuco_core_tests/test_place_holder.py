"""Tests for place_holder (#741): who a path row names as holding an occupied place."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from pytest import mark, param
from pytest_mock import MockerFixture
from rehuco_core import RehumoveFileError, RehumoveHolder, place_holder

INTO: Final = Path("archive") / "Jane"
HOLDER: Final = RehumoveHolder(
    "token", "id", None, "Old/Foo/info.rehu", "pc", "borco", datetime(2026, 12, 16, 10, 41, tzinfo=UTC), "Foo_token"
)


@mark.parametrize(
    ("folder_record", "expected"),
    [
        param(True, INTO / "Foo" / ".rehumove", id="a folder record's folder"),
        param(False, INTO / "Foo.rehumove", id="a file record's stem"),
    ],
)
def test_the_holder_is_read_where_the_kind_of_record_reserves(
    mocker: MockerFixture, folder_record: bool, expected: Path
) -> None:
    """A reservation is looked for where a record of that kind makes it.

    **Test steps:**

    * ask who holds a place, for a folder record and for a file record
    * check the holder read is answered, from the reservation's own file
    """
    read = mocker.patch("rehuco_core.move_reservation.read_rehumove", return_value=HOLDER)

    assert place_holder(INTO, "Foo", folder_record) is HOLDER
    read.assert_called_once_with(expected)


@mark.parametrize("error", [OSError("away"), RehumoveFileError("not JSON")])
def test_a_reservation_that_cannot_be_read_names_nobody(mocker: MockerFixture, error: Exception) -> None:
    """An unreadable reservation is no reason to fail: the place is occupied all the same.

    **Test steps:**

    * have the read fail, by the disk and by the file's text
    * check nobody is named
    """
    mocker.patch("rehuco_core.move_reservation.read_rehumove", side_effect=error)

    assert place_holder(INTO, "Foo", True) is None
