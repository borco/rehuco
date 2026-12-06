"""Tests for the License Update dialog's table (#724, [[assets#licenses]]): a header row before each license, a row for
each old text of it under the header, all checked, and what is checked handed over as the instances to update."""

import datetime
from pathlib import Path
from typing import Final

from PySide6.QtCore import QModelIndex, Qt
from pytest import fixture
from rehuco_agent.dialogs.license_update_table_model import (
    CHECK_COLUMN,
    COMPARE_COLUMN,
    DATE_COLUMN,
    HEADERS,
    ITEMS_COLUMN,
    UNREAD_DATE,
    LicenseHeaderRow,
    LicenseInstanceRow,
    LicenseUpdateTableModel,
)
from rehuco_agent.scraping.license_update_job import LicenseInstance
from rehuco_core import ChangedLicenseGroup, LicenseTerms

EULA: Final = "https://www.fab.com/eula"
CC: Final = "https://creativecommons.org/licenses/by/4.0/"
RECORDS: Final = tuple(Path(f"r{index}") / "info.rehu" for index in range(1_234))
"""Enough records for the count to need a separator."""
OLD: Final = ChangedLicenseGroup("fab-standard", EULA, "old-hash", RECORDS)
OLDER: Final = ChangedLicenseGroup("fab-standard", EULA, "older-hash", (Path("a") / "info.rehu",))
CC_OLD: Final = ChangedLicenseGroup("cc-by-4.0", CC, "cc-hash", (Path("b") / "info.rehu",))
SAMPLE: Final = LicenseTerms("Standard License", EULA, datetime.date(2024, 3, 2), "Old terms.")


@fixture(name="model")
def fixture_model() -> LicenseUpdateTableModel:
    """A table over two old texts of one license and one of another.

    :returns: the model.
    """
    model = LicenseUpdateTableModel()
    model.set_groups([OLD, OLDER, CC_OLD])
    return model


def shown(model: LicenseUpdateTableModel, row: int, column: int, role: Qt.ItemDataRole) -> object:
    """What one cell answers for a role.

    :param model: the model.
    :param row: the row.
    :param column: the column.
    :param role: the role.
    :returns: the answer.
    """
    return model.data(model.index(row, column), role)


def test_each_license_heads_its_old_texts(model: LicenseUpdateTableModel) -> None:
    """**Test steps:**

    * show two old texts of the Standard License and one of CC BY
    * verify a header row before each license's, then a row for each old text, the header showing the license's id
    """
    assert [model.row_at(row) for row in range(model.rowCount())] == [
        LicenseHeaderRow("fab-standard", EULA),
        LicenseInstanceRow(OLD),
        LicenseInstanceRow(OLDER),
        LicenseHeaderRow("cc-by-4.0", CC),
        LicenseInstanceRow(CC_OLD),
    ]
    assert shown(model, 0, CHECK_COLUMN, Qt.ItemDataRole.DisplayRole) == "fab-standard"
    assert shown(model, 0, ITEMS_COLUMN, Qt.ItemDataRole.DisplayRole) is None


def test_an_old_text_shows_its_check_its_count_and_a_date_once_its_sample_is_read(
    model: LicenseUpdateTableModel,
) -> None:
    """**Test steps:**

    * verify an old text's row is checked, counts its records with a separator, right-aligned, and waits for its date
    * give it the sample read, then another row a sample that could not be read
    * verify the first shows the sample's day and the second nothing
    """
    assert shown(model, 1, CHECK_COLUMN, Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked
    assert shown(model, 1, ITEMS_COLUMN, Qt.ItemDataRole.DisplayRole) == "1,234"
    assert shown(model, 1, ITEMS_COLUMN, Qt.ItemDataRole.TextAlignmentRole) == int(
        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
    )
    assert shown(model, 1, DATE_COLUMN, Qt.ItemDataRole.DisplayRole) == UNREAD_DATE

    model.set_sample(1, SAMPLE)
    model.set_sample(2, None)

    assert shown(model, 1, DATE_COLUMN, Qt.ItemDataRole.DisplayRole) == "2024-03-02"
    assert shown(model, 2, DATE_COLUMN, Qt.ItemDataRole.DisplayRole) == ""


def test_what_is_checked_is_handed_over_as_the_instances_to_update(model: LicenseUpdateTableModel) -> None:
    """Every old text starts checked: *Cancel* is the way to change nothing.

    **Test steps:**

    * verify every old text is chosen
    * uncheck the second
    * verify the other two are chosen, in row order
    """
    every = (
        LicenseInstance("fab-standard", EULA, "old-hash", RECORDS),
        LicenseInstance("fab-standard", EULA, "older-hash", OLDER.records),
        LicenseInstance("cc-by-4.0", CC, "cc-hash", CC_OLD.records),
    )
    assert model.chosen == every

    assert model.setData(model.index(2, CHECK_COLUMN), Qt.CheckState.Unchecked.value, Qt.ItemDataRole.CheckStateRole)

    assert model.chosen == (every[0], every[2])


def test_only_an_old_text_s_check_takes_a_value(model: LicenseUpdateTableModel) -> None:
    """**Test steps:**

    * set a header row, another column, another role, and the state a row already has
    * verify none was taken, and only the check column of an old text's row is checkable
    """
    unchecked = Qt.CheckState.Unchecked.value

    assert not model.setData(model.index(0, CHECK_COLUMN), unchecked, Qt.ItemDataRole.CheckStateRole)
    assert not model.setData(model.index(1, DATE_COLUMN), unchecked, Qt.ItemDataRole.CheckStateRole)
    assert not model.setData(model.index(1, CHECK_COLUMN), unchecked, Qt.ItemDataRole.EditRole)
    assert not model.setData(model.index(1, CHECK_COLUMN), Qt.CheckState.Checked.value, Qt.ItemDataRole.CheckStateRole)
    assert model.flags(model.index(1, CHECK_COLUMN)) & Qt.ItemFlag.ItemIsUserCheckable
    assert not model.flags(model.index(1, COMPARE_COLUMN)) & Qt.ItemFlag.ItemIsUserCheckable
    assert model.flags(model.index(0, CHECK_COLUMN)) == Qt.ItemFlag.ItemIsEnabled


def test_what_qt_asks_beyond_the_rows_is_answered_as_nothing(model: LicenseUpdateTableModel) -> None:
    """**Test steps:**

    * ask for the headers, a place with no row, and the rows under a row
    * verify the column names, and nothing for the rest
    """
    assert [model.headerData(column, Qt.Orientation.Horizontal) for column in range(model.columnCount())] == list(
        HEADERS
    )
    assert model.headerData(0, Qt.Orientation.Vertical) is None
    assert model.row_at(99) is None
    assert model.data(QModelIndex()) is None
    assert model.flags(QModelIndex()) == Qt.ItemFlag.NoItemFlags
    assert model.rowCount(model.index(0, 0)) == model.columnCount(model.index(0, 0)) == 0
    model.set_sample(0, SAMPLE)
    assert model.row_at(0) == LicenseHeaderRow("fab-standard", EULA)
