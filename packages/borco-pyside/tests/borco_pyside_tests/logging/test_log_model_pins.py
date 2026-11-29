"""Tests for LogModel's pins: a pinned entry outlives a clear that skips pinned entries and the rollover, and is not
counted against the cap."""

import logging

from borco_pyside.logging.log_entry import LogEntry
from borco_pyside.logging.log_model import LEVEL_COLUMN, LogModel
from pytestqt.qtbot import QtBot

from borco_pyside_tests.logging.test_log_model import make_entries, make_entry, messages_of


def pinned_entry(message: str, pin: int, serial: int) -> LogEntry:
    """Build an entry carrying a pin, the way the bridge would for a record logged with one.

    :param message: the formatted message.
    :param pin: the pin id it carries.
    :param serial: its position in the run.
    :returns: the entry.
    """
    record = logging.LogRecord("test", logging.WARNING, __file__, 1, message, None, None)
    return LogEntry(record, message, (), serial, (), pin)


def test_a_plain_clear_drops_a_pinned_entry_too(qtbot: QtBot) -> None:
    """``clear()`` with no argument empties everything, pinned or not.

    **Test steps:**

    * fill a model with a plain entry and a pinned one, and pin it
    * clear it plainly
    * verify it holds nothing
    """
    del qtbot
    model = LogModel()
    model.handle_log_records([*make_entries("plain"), pinned_entry("pinned", 7, 1)])
    model.pin(7)

    model.clear()

    assert model.rowCount() == 0


def test_a_clear_skipping_pinned_entries_keeps_them(qtbot: QtBot) -> None:
    """``clear(skip_pinned=True)`` drops the unpinned entries and keeps the pinned one, in place.

    **Test steps:**

    * fill a model with two plain entries around a pinned one, and pin it
    * clear it skipping pinned entries
    * verify only the pinned entry is left
    """
    del qtbot
    model = LogModel()
    model.handle_log_records([make_entries("a")[0], pinned_entry("pinned", 7, 1), *make_entries("b")])
    model.pin(7)

    model.clear(skip_pinned=True)

    assert messages_of(model) == ["pinned"]


def test_an_entry_carrying_a_pin_not_pinned_is_cleared(qtbot: QtBot) -> None:
    """An entry is kept by its pin only while that pin is pinned: carrying one is not enough.

    **Test steps:**

    * fill a model with an entry carrying pin 7, never pinning it
    * clear it skipping pinned entries
    * verify the entry is gone
    """
    del qtbot
    model = LogModel()
    model.handle_log_records([pinned_entry("pinned", 7, 0)])

    model.clear(skip_pinned=True)

    assert model.rowCount() == 0


def test_an_unpinned_entry_goes_at_the_next_clear(qtbot: QtBot) -> None:
    """Unpinned again, an entry is ordinary: the next clear takes it.

    **Test steps:**

    * fill a model with a pinned entry and pin it
    * unpin it, then clear skipping pinned entries
    * verify the entry is gone
    """
    del qtbot
    model = LogModel()
    model.handle_log_records([pinned_entry("pinned", 7, 0)])
    model.pin(7)

    model.unpin(7)
    model.clear(skip_pinned=True)

    assert model.rowCount() == 0


def test_a_pin_taken_before_its_entry_arrives_keeps_it(qtbot: QtBot) -> None:
    """A pin may come first -- the bridge hands the record over a turn later -- and still keeps the entry.

    **Test steps:**

    * pin 7 on an empty model
    * hand it the entry carrying pin 7
    * clear it skipping pinned entries
    * verify the entry is still there
    """
    del qtbot
    model = LogModel()
    model.pin(7)

    model.handle_log_records([pinned_entry("pinned", 7, 0)])
    model.clear(skip_pinned=True)

    assert messages_of(model) == ["pinned"]


def test_a_pinned_entry_outlives_a_rollover_past_the_cap(qtbot: QtBot) -> None:
    """The rollover passes over a pinned entry, however many come after it.

    **Test steps:**

    * cap a model at 3 and give it a pinned entry, pinned
    * hand it 10 plain entries, one batch each
    * verify the pinned entry is still the first row, before the 3 newest plain ones
    """
    del qtbot
    model = LogModel(limit=3)
    model.pin(7)
    model.handle_log_records([pinned_entry("pinned", 7, 0)])

    for serial in range(1, 11):
        model.handle_log_records([make_entry(f"plain {serial}", serial=serial)])

    assert messages_of(model) == ["pinned", "plain 8", "plain 9", "plain 10"]


def test_the_cap_counts_unpinned_entries_only(qtbot: QtBot) -> None:
    """A model capped at 2 holds 2 unpinned entries and, beside them, every pinned one.

    **Test steps:**

    * cap a model at 2 and pin 1 and 2
    * hand it one batch of two pinned entries and three plain ones
    * verify both pinned entries and the 2 newest plain ones are held
    """
    del qtbot
    model = LogModel(limit=2)
    model.pin(1)
    model.pin(2)

    model.handle_log_records(
        [pinned_entry("pin 1", 1, 0), *make_entries("a", "b"), pinned_entry("pin 2", 2, 3), *make_entries("c")]
    )

    assert messages_of(model) == ["pin 1", "b", "pin 2", "c"]


def test_a_rollover_around_a_pinned_entry_removes_rows_not_resets(qtbot: QtBot) -> None:
    """A pinned entry among the oldest splits the rollover into removals; the model is never reset, so a view keeps
    its selection and scroll position.

    **Test steps:**

    * cap a model at 2 and fill it with a plain entry, a pinned one and another plain one
    * hand it two more plain entries while watching modelReset
    * verify no reset happened, and the pinned entry is kept before the 2 newest
    """
    model = LogModel(limit=2)
    model.pin(7)
    model.handle_log_records([*make_entries("a"), pinned_entry("pinned", 7, 1), *make_entries("b")])

    with qtbot.assertNotEmitted(model.modelReset):
        model.handle_log_records([make_entry("c", serial=3), make_entry("d", serial=4)])

    assert messages_of(model) == ["pinned", "c", "d"]


def test_unpinning_past_the_cap_trims_at_once(qtbot: QtBot) -> None:
    """An entry unpinned while the unpinned entries already fill the cap is one too many, and the oldest goes now.

    **Test steps:**

    * cap a model at 2, pin 7, and give it the pinned entry and two plain ones
    * unpin 7
    * verify the oldest entry, the unpinned one, is gone
    """
    del qtbot
    model = LogModel(limit=2)
    model.pin(7)
    model.handle_log_records([pinned_entry("pinned", 7, 0), *make_entries("a", "b")])

    model.unpin(7)

    assert messages_of(model) == ["a", "b"]


def test_lowering_the_cap_keeps_pinned_entries(qtbot: QtBot) -> None:
    """A cap lowered while running trims unpinned entries only.

    **Test steps:**

    * fill a model with a pinned entry and three plain ones
    * lower its cap to 1
    * verify the pinned entry and the newest plain one are held
    """
    del qtbot
    model = LogModel()
    model.pin(7)
    model.handle_log_records([pinned_entry("pinned", 7, 0), *make_entries("a", "b", "c")])

    model.limit = 1

    assert messages_of(model) == ["pinned", "c"]


def test_the_row_of_a_pin_is_found(qtbot: QtBot) -> None:
    """``row_for_pin`` answers the row of the entry carrying a pin, and ``None`` for a pin no entry carries.

    **Test steps:**

    * fill a model with two plain entries and one carrying pin 7
    * verify pin 7 is at row 2 and pin 8 nowhere
    """
    del qtbot
    model = LogModel()
    model.handle_log_records([*make_entries("a", "b"), pinned_entry("pinned", 7, 2)])

    assert model.row_for_pin(7) == 2
    assert model.row_for_pin(8) is None


def test_a_row_says_whether_it_is_pinned(qtbot: QtBot) -> None:
    """``Roles.PINNED`` reads ``True`` on a pinned entry's row and ``False`` elsewhere, and a pin change tells a view.

    **Test steps:**

    * fill a model with a plain entry and one carrying pin 7
    * pin 7, watching for ``dataChanged`` on its row
    * verify the pinned row reads pinned and the plain one does not
    """
    model = LogModel()
    model.handle_log_records([*make_entries("a"), pinned_entry("pinned", 7, 1)])

    with qtbot.waitSignal(model.dataChanged, timeout=1000) as changed:
        model.pin(7)

    assert changed.args is not None and changed.args[0].row() == 1
    assert model.data(model.index(1, LEVEL_COLUMN), LogModel.Roles.PINNED) is True
    assert model.data(model.index(0, LEVEL_COLUMN), LogModel.Roles.PINNED) is False


def test_pinning_a_pin_again_or_unpinning_one_never_pinned_changes_nothing(qtbot: QtBot) -> None:
    """A pin already taken, or one never taken, is accepted and tells a view nothing.

    **Test steps:**

    * fill a model with an entry carrying pin 7, and pin it
    * pin 7 again and unpin 8, watching ``dataChanged``
    * verify neither fired, and the entry is still pinned
    """
    model = LogModel()
    model.handle_log_records([pinned_entry("pinned", 7, 0)])
    model.pin(7)

    with qtbot.assertNotEmitted(model.dataChanged):
        model.pin(7)
        model.unpin(8)

    assert model.data(model.index(0, LEVEL_COLUMN), LogModel.Roles.PINNED) is True
