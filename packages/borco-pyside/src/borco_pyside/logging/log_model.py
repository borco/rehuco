"""Log entries as table rows -- one history, owned and capped by whoever built the model."""

from collections.abc import Sequence
from enum import IntEnum, unique
from typing import Any, Final, override

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QObject, QPersistentModelIndex, Qt

from .log_bridge import DEFAULT_LOG_LIMIT
from .log_entry import LogEntry

type ModelIndex = QModelIndex | QPersistentModelIndex
"""What Qt hands a model method; the persistent form arrives from a view holding onto an index."""

LEVEL_COLUMN: Final = 0
"""Column showing the record's level name."""

MESSAGE_COLUMN: Final = 1
"""Column showing the formatted message."""

COLUMN_COUNT: Final = 2

COLUMN_TITLES: Final = ("Level", "Message")


class LogModel(QAbstractTableModel):
    """A self-contained table of log entries, bounded unless its owner asks otherwise -- and a
    `LogRecordSink`.

    **Its history is its own.** Several of these exist at once: one showing everything, one per thing
    with a log of its own. Each keeps its own buffer, drops its own oldest entries, and is cleared on
    its own; emptying one says nothing about any other, and nothing about what
    :class:`~.log_bridge.LogBridge` still holds for the next surface to attach. The only thing several
    models are likely to share is the *number* in :attr:`limit`, and even that is their owner's doing
    rather than something arranged here -- a table model is a poor place to put a policy about other
    table models.

    **No cap is the owner's call.** :attr:`limit` accepts ``None``, and the history then keeps everything.
    That is a leak, so it is not the default -- what makes it offered at all is *lifetime*: a surface
    that lives as long as the one thing it is about, and is freed with it, is a different proposition
    from one that lives for the whole run. Which of the two this model is, only its owner knows.

    **A pinned entry is kept.** An entry whose :attr:`~.log_entry.LogEntry.pin` was pinned (:meth:`pin`) -- the
    record of a notice still on screen -- survives :meth:`clear` asked to skip pinned entries and the rollover, and is
    not counted against :attr:`limit`: a history capped at 500 holds 500 unpinned entries and, beside them, the pinned
    ones. Unpinned again, it is an ordinary entry: the next clear takes it, and the rollover drops it once it is among
    the oldest. Which pins exist is the owner's to say; this model knows nothing of notices.

    **Two columns, and the entry behind them.** Level and message are what a table lays out; everything
    else a surface might want -- the timestamp, the scope, the source file and line, the exception --
    is on the entry itself, reachable through :attr:`Roles.ENTRY`. A delegate painting by level and a
    proxy filtering by it both read that one role, so neither needs a column that exists only to be
    hidden.

    Satisfies `LogRecordSink` structurally -- no explicit `Protocol` inheritance, since mixing
    `Protocol`'s metaclass with Shiboken's raises a metaclass conflict.

    :param parent: optional Qt parent.
    :param limit: how many unpinned entries to keep; see :attr:`limit`.
    """

    @unique
    class Roles(IntEnum):
        """Roles beyond Qt's own."""

        ENTRY = Qt.ItemDataRole.UserRole + 1
        """The whole :class:`~.log_entry.LogEntry` for the row, on any column."""

        PINNED = Qt.ItemDataRole.UserRole + 2
        """Whether the row's entry is pinned (:meth:`LogModel.pin`), on any column."""

    def __init__(self, parent: QObject | None = None, *, limit: int | None = DEFAULT_LOG_LIMIT) -> None:
        super().__init__(parent)
        self.__limit = LogModel.__capped(limit)
        self.__entries: list[LogEntry] = []
        self.__pins: set[int] = set()

    # region the history

    @property
    def limit(self) -> int | None:
        """How many unpinned entries to keep before dropping the oldest, or ``None`` to keep everything.

        Settable while running, and applied at once rather than at the next restart: a reader who
        lowers this in a settings dialog is telling an open, scrolled-back view what to hold now. That
        includes going the other way -- a history that had no cap takes one the moment it is given one,
        and trims to it there and then.

        ``None`` rather than zero, which would have to mean both *"keep nothing"* and its opposite: the
        type says which of the two an unbounded history is, and leaves zero free to mean nothing at all
        to whatever offers a number.
        """
        return self.__limit

    @limit.setter
    def limit(self, limit: int | None) -> None:
        """Re-cap the history, removing the oldest unpinned rows if it no longer fits.

        :param limit: the new cap; ``None`` for no cap, and anything below 1 is raised to 1.
        """
        limit = LogModel.__capped(limit)
        if limit == self.__limit:
            return
        self.__limit = limit
        self.__trim()

    def clear(self, *, skip_pinned: bool = False) -> None:
        """Drop every row, or every row but the pinned ones.

        Empties this model and nothing else -- not the bridge's replay cache, and not another model
        showing the same records. The pins themselves stay: they are the owner's, and a pinned record
        cleared away is simply not there to keep.

        :param skip_pinned: keep the pinned rows; what a reader's Clear does, so a notice on screen keeps
            the record a double-click on it opens.
        """
        kept = [entry for entry in self.__entries if self.__is_pinned(entry)] if skip_pinned else []
        if len(kept) == len(self.__entries):
            return
        self.beginResetModel()
        self.__entries = kept
        self.endResetModel()

    def handle_log_records(self, entries: Sequence[LogEntry]) -> None:
        """Append a batch of entries, dropping as many of the oldest unpinned ones as it displaces.

        One insertion for the whole batch, whatever its size: the batch arrives as a batch precisely so
        that a burst costs a view one relayout instead of one per record.

        :param entries: the entries to append, oldest first.
        """
        if not entries:
            return
        arriving = self.__fitting(entries)
        first = len(self.__entries)
        self.beginInsertRows(QModelIndex(), first, first + len(arriving) - 1)
        self.__entries.extend(arriving)
        self.endInsertRows()
        self.__trim()

    def __fitting(self, entries: Sequence[LogEntry]) -> list[LogEntry]:
        """The part of a batch worth inserting: all of it, but no more unpinned entries than the cap holds.

        A longer batch than the cap keeps its newest unpinned entries, which is what appending them one by one
        and trimming after each would have left, without inserting rows only to remove them again. Its pinned
        entries are all kept, wherever they sit in it.

        :param entries: the batch, oldest first.
        :returns: what to insert, oldest first.
        """
        limit = self.__limit
        if limit is None:
            return list(entries)
        room = limit
        kept: list[LogEntry] = []
        for entry in reversed(entries):
            if self.__is_pinned(entry):
                kept.append(entry)
            elif room > 0:
                kept.append(entry)
                room -= 1
        kept.reverse()
        return kept

    def __trim(self) -> None:
        """Remove the oldest unpinned entries the cap no longer holds.

        Removals rather than a reset, even though they are always at the top of the list: a reset would cost
        the view its selection and its scroll position on every batch that overflows the buffer, which during
        a loud job is every batch. A pinned entry among the oldest splits them into runs, removed newest run
        first so the rows of the others stay where they are.
        """
        limit = self.__limit
        if limit is None:
            return
        excess = sum(1 for entry in self.__entries if not self.__is_pinned(entry)) - limit
        if excess <= 0:
            return
        doomed = [row for row, entry in enumerate(self.__entries) if not self.__is_pinned(entry)][:excess]
        for first, last in reversed(LogModel.__runs(doomed)):
            self.beginRemoveRows(QModelIndex(), first, last)
            self.__entries = self.__entries[:first] + self.__entries[last + 1 :]
            self.endRemoveRows()

    @staticmethod
    def __runs(rows: Sequence[int]) -> list[tuple[int, int]]:
        """Group ascending rows into contiguous runs.

        :param rows: the rows, ascending.
        :returns: each run's first and last row, in ascending order.
        """
        runs: list[tuple[int, int]] = []
        for row in rows:
            if runs and runs[-1][1] == row - 1:
                runs[-1] = (runs[-1][0], row)
            else:
                runs.append((row, row))
        return runs

    @staticmethod
    def __capped(limit: int | None) -> int | None:
        """What a given cap means.

        The one place a cap is made sense of, so that construction and a later change cannot disagree
        about it.

        :param limit: the cap as asked for.
        :returns: ``None`` for no cap, otherwise the cap, never below 1.
        """
        return None if limit is None else max(1, limit)

    # endregion

    # region pins

    def pin(self, pin: int) -> None:
        """Keep the entry carrying ``pin`` through a clear that skips pinned entries and through the rollover.

        Taken before its entry has arrived too, which is the usual order: a notice is shown, and its record
        logged, on the GUI thread, while the bridge hands the record over at the next turn of the event loop. That
        entry is kept from the moment it arrives.

        :param pin: the pin id (:class:`~borco_core.logging.LogPin`).
        """
        if pin in self.__pins:
            return
        self.__pins.add(pin)
        self.__pin_changed(pin)

    def unpin(self, pin: int) -> None:
        """Make the entry carrying ``pin`` an ordinary entry again, trimming at once if the cap no longer holds it.

        :param pin: the pin id; one not pinned is accepted, so a notice's owner never has to ask first.
        """
        if pin not in self.__pins:
            return
        self.__pins.discard(pin)
        self.__pin_changed(pin)
        self.__trim()

    def row_for_pin(self, pin: int) -> int | None:
        """Find the entry carrying ``pin``.

        :param pin: the pin id.
        :returns: its row; ``None`` when no entry here carries it -- not arrived yet, or cleared away.
        """
        for row in range(len(self.__entries) - 1, -1, -1):
            if self.__entries[row].pin == pin:
                return row
        return None

    def __pin_changed(self, pin: int) -> None:
        """Tell a view the entry carrying ``pin`` is now drawn pinned, or no longer.

        :param pin: the pin id that was pinned or unpinned.
        """
        row = self.row_for_pin(pin)
        if row is not None:
            self.dataChanged.emit(self.index(row, 0), self.index(row, COLUMN_COUNT - 1), [LogModel.Roles.PINNED.value])

    def __is_pinned(self, entry: LogEntry) -> bool:
        """Whether ``entry`` is kept by a pin.

        :param entry: the entry.
        :returns: whether it carries a pin this model was told to keep.
        """
        return entry.pin is not None and entry.pin in self.__pins

    # endregion

    # region Qt model interface

    @override
    def rowCount(self, parent: ModelIndex = QModelIndex()) -> int:  # noqa: N802  (Qt API name)
        return 0 if parent.isValid() else len(self.__entries)

    @override
    def columnCount(self, parent: ModelIndex = QModelIndex()) -> int:  # noqa: N802  (Qt API name)
        return 0 if parent.isValid() else COLUMN_COUNT

    @override
    def data(self, index: ModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        entry = self.__entries[index.row()]
        if role == LogModel.Roles.ENTRY:
            return entry
        if role == LogModel.Roles.PINNED:
            return self.__is_pinned(entry)
        if role == Qt.ItemDataRole.DisplayRole:
            return entry.record.levelname if index.column() == LEVEL_COLUMN else entry.message
        return None

    @override
    def headerData(  # noqa: N802  (Qt API name)
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:
        if role != Qt.ItemDataRole.DisplayRole or orientation != Qt.Orientation.Horizontal:
            return None
        return COLUMN_TITLES[section] if 0 <= section < COLUMN_COUNT else None

    # endregion
