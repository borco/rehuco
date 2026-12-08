"""The License Update dialog's table: each license whose store text changed, then a row for each old text of it the
records hold, to be checked for an update ([[assets#licenses]], #724)."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any, Final, override

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QObject, QPersistentModelIndex, Qt
from rehuco_core import ChangedLicenseGroup, LicenseTerms

from ..scraping.license_update_job import LicenseInstance

CHECK_COLUMN: Final = 0
"""The column of an instance row's check box -- and of a license's header row, which spans the table."""

ITEMS_COLUMN: Final = 1
"""The column of how many records hold the old text."""

DATE_COLUMN: Final = 2
"""The column of the day a sample of the old text was read."""

COMPARE_COLUMN: Final = 3
"""The column of an instance row's [Compare]."""

HEADERS: Final = ("", "Items", "Date", "")
"""Each column's header, in column order."""

UNREAD_DATE: Final = "…"
"""What the Date column shows until the sample of an old text is read."""


@dataclass(frozen=True)
class LicenseHeaderRow:
    """A license's row, spanning the table above its old texts.

    :param license: the license's short id.
    :param url: where the store states its terms.
    """

    license: str
    url: str


@dataclass(frozen=True)
class LicenseInstanceRow:
    """One old text of a license, as the records hold it.

    :param group: the records holding it.
    :param checked: whether it is to be updated.
    :param sample: the text one of the records keeps, once read; ``None`` before, or when it could not be read.
    :param read: whether the sample was asked for and answered, read or not.
    """

    group: ChangedLicenseGroup
    checked: bool = True
    sample: LicenseTerms | None = None
    read: bool = False


type LicenseUpdateRow = LicenseHeaderRow | LicenseInstanceRow
"""A row of the table."""

type ModelIndex = QModelIndex | QPersistentModelIndex
"""What Qt hands a model method; the persistent form arrives from a view holding onto an index."""


class LicenseUpdateTableModel(QAbstractTableModel):
    """The licenses whose store text changed, each followed by its old texts, **all checked**: the dialog's Cancel is
    the way to change nothing.

    :param parent: optional Qt parent.
    """

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.__rows: list[LicenseUpdateRow] = []
        """The rows, in order. Its writes carry a pylint suppression: the checker infers the list as one row type and
        reports each list write as an error, as it does ``LicensesTableModel``'s."""

    def set_groups(self, groups: Sequence[ChangedLicenseGroup]) -> None:
        """Show ``groups``, a header row before each license's first, all checked.

        :param groups: the groups, by license and address.
        """
        self.beginResetModel()
        rows: list[LicenseUpdateRow] = []
        for group in groups:
            if not rows or not self.__heads(rows[-1], group):
                rows.append(LicenseHeaderRow(group.license, group.url or ""))
            rows.append(LicenseInstanceRow(group))
        self.__rows = rows
        self.endResetModel()

    @property
    def rows(self) -> tuple[LicenseUpdateRow, ...]:
        """The rows, in order."""
        return tuple(self.__rows)

    def row_at(self, row: int) -> LicenseUpdateRow | None:
        """One row.

        :param row: its place.
        :returns: it; ``None`` for a place there is no row at.
        """
        return self.__rows[row] if 0 <= row < len(self.__rows) else None

    def set_sample(self, row: int, sample: LicenseTerms | None) -> None:
        """Give an instance row the text one of its records keeps, once read.

        :param row: the row's place.
        :param sample: the text; ``None`` when it could not be read.
        """
        current = self.row_at(row)
        if not isinstance(current, LicenseInstanceRow):
            return
        self.__rows[row] = replace(current, sample=sample, read=True)  # pylint: disable=unsupported-assignment-operation
        self.dataChanged.emit(self.index(row, DATE_COLUMN), self.index(row, COMPARE_COLUMN))

    @property
    def chosen(self) -> tuple[LicenseInstance, ...]:
        """The old texts checked for an update, in row order."""
        return tuple(
            LicenseInstance(
                row.group.license, row.group.url or "", row.group.original_hash, row.group.records, row.group.text
            )
            for row in self.__rows
            if isinstance(row, LicenseInstanceRow) and row.checked
        )

    @override
    def rowCount(self, parent: ModelIndex = QModelIndex()) -> int:  # noqa: B008  # Qt's own default
        """How many rows there are: none under a row, as a table has.

        :param parent: the parent; only the root has rows.
        :returns: the count.
        """
        return 0 if parent.isValid() else len(self.__rows)

    @override
    def columnCount(self, parent: ModelIndex = QModelIndex()) -> int:  # noqa: B008  # Qt's own default
        """How many columns there are.

        :param parent: the parent; only the root has columns.
        :returns: the count.
        """
        return 0 if parent.isValid() else len(HEADERS)

    @override
    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        """A column's header.

        :param section: the column.
        :param orientation: only horizontal headers are named.
        :param role: only the display role is answered.
        :returns: its name; ``None`` otherwise.
        """
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return HEADERS[section]
        return None

    @override
    def data(self, index: ModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        """What a cell shows: a header row's license, an instance row's check, count and date.

        :param index: the cell.
        :param role: the role asked.
        :returns: the value; ``None`` for one the cell does not answer.
        """
        row = self.row_at(index.row())
        if row is None:
            return None
        if isinstance(row, LicenseHeaderRow):
            return row.license if role == Qt.ItemDataRole.DisplayRole and index.column() == CHECK_COLUMN else None
        return self.__instance_data(row, index.column(), role)

    def __instance_data(self, row: LicenseInstanceRow, column: int, role: int) -> Any:
        """What a cell of an old text's row shows: its check, its count and its date.

        :param row: the row.
        :param column: the cell's column.
        :param role: the role asked.
        :returns: the value; ``None`` for one the cell does not answer.
        """
        if role == Qt.ItemDataRole.CheckStateRole and column == CHECK_COLUMN:
            return Qt.CheckState.Checked if row.checked else Qt.CheckState.Unchecked
        if role == Qt.ItemDataRole.DisplayRole and column == ITEMS_COLUMN:
            return f"{len(row.group.records):,}"
        if role == Qt.ItemDataRole.DisplayRole and column == DATE_COLUMN:
            return self.__date(row)
        if role == Qt.ItemDataRole.TextAlignmentRole and column == ITEMS_COLUMN:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None

    @override
    def setData(self, index: ModelIndex, value: Any, role: int = Qt.ItemDataRole.EditRole) -> bool:
        """Check or uncheck an instance row.

        :param index: the cell; only an instance row's check column takes a value.
        :param value: the check state.
        :param role: only the check state role is taken.
        :returns: whether it changed.
        """
        row = self.row_at(index.row())
        if not isinstance(row, LicenseInstanceRow) or index.column() != CHECK_COLUMN:
            return False
        if role != Qt.ItemDataRole.CheckStateRole:
            return False
        checked = Qt.CheckState(value) == Qt.CheckState.Checked
        if checked == row.checked:
            return False
        self.__rows[index.row()] = replace(row, checked=checked)  # pylint: disable=unsupported-assignment-operation
        self.dataChanged.emit(index, index, [Qt.ItemDataRole.CheckStateRole])
        return True

    @override
    def flags(self, index: ModelIndex) -> Qt.ItemFlag:
        """How a cell takes input: an instance row's check column is checkable; a header row takes none.

        :param index: the cell.
        :returns: its flags.
        """
        row = self.row_at(index.row())
        if row is None:
            return Qt.ItemFlag.NoItemFlags
        if isinstance(row, LicenseHeaderRow):
            return Qt.ItemFlag.ItemIsEnabled
        base = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        return base | Qt.ItemFlag.ItemIsUserCheckable if index.column() == CHECK_COLUMN else base

    @staticmethod
    def __heads(row: LicenseUpdateRow, group: ChangedLicenseGroup) -> bool:
        """Whether a row is, or is under, the header of a group's license.

        :param row: the last row so far.
        :param group: the next group.
        :returns: whether the group belongs under the same header.
        """
        head = row if isinstance(row, LicenseHeaderRow) else LicenseHeaderRow(row.group.license, row.group.url or "")
        return head == LicenseHeaderRow(group.license, group.url or "")

    @staticmethod
    def __date(row: LicenseInstanceRow) -> str:
        """What an instance row's Date column says.

        :param row: the row.
        :returns: the day its sample was read; ``…`` until it is, and empty when it could not be.
        """
        if not row.read:
            return UNREAD_DATE
        return "" if row.sample is None else row.sample.read.isoformat()
