"""How many columns a saved header state is about, for one saved before a later column existed (#379)."""

from PySide6.QtCore import QByteArray
from PySide6.QtGui import QStandardItemModel
from PySide6.QtWidgets import QTableView


def saved_column_count(header_state: bytes) -> int:
    """How many columns a saved header state describes.

    Read by restoring it onto a scratch one-column table, whose header grows to the state's count -- Qt keeps no
    other public account of it, and parsing its bytes would tie this to its private format.

    :param header_state: a ``QHeaderView``'s ``saveState``.
    :returns: the count; ``0`` for bytes the header refuses.
    """
    scratch = QTableView()
    scratch.setModel(QStandardItemModel(0, 1, scratch))
    header = scratch.horizontalHeader()
    count = header.count() if header.restoreState(QByteArray(header_state)) else 0
    scratch.deleteLater()
    return count
