"""Tests for WindowLog: the window's log surface, for the banner strips outside a document (#709)."""

from unittest.mock import Mock

from borco_pyside.logging import LogWidget
from PySide6.QtCore import QCoreApplication, QEvent
from pytestqt.qtbot import QtBot
from rehuco_agent.app_logging import WindowLog, shared_window_log


def test_nothing_is_attached_until_the_window_attaches_its_log() -> None:
    """Before a window attaches its log there is no surface, and revealing it does nothing.

    **Test steps:**

    * build a holder
    * verify it has no surface, and a reveal raises nothing
    """
    window_log = WindowLog()

    assert window_log.log_widget is None
    window_log.reveal()


def test_an_attached_log_is_handed_out_and_revealed(qtbot: QtBot) -> None:
    """Once attached, the window's surface is handed to the strips, and a reveal shows its dock.

    **Test steps:**

    * attach a surface and a reveal
    * verify the surface is handed out, and a reveal calls the window's
    """
    window_log = WindowLog()
    widget = LogWidget()
    qtbot.addWidget(widget)
    reveal = Mock()

    window_log.attach(widget, reveal)
    window_log.reveal()

    assert window_log.log_widget is widget
    reveal.assert_called_once_with()


def test_a_destroyed_log_is_forgotten(qtbot: QtBot) -> None:
    """A window gone takes its surface with it: the holder forgets it rather than hand out a deleted widget.

    **Test steps:**

    * attach a surface, then delete it
    * verify the holder has no surface, and a reveal does nothing
    """
    del qtbot
    window_log = WindowLog()
    widget = LogWidget()
    reveal = Mock()
    window_log.attach(widget, reveal)

    widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)

    assert window_log.log_widget is None
    window_log.reveal()
    reveal.assert_not_called()


def test_an_older_log_destroyed_after_a_newer_one_was_attached_changes_nothing(qtbot: QtBot) -> None:
    """A second window attaching its log, and the first one's then going, leaves the second's in place.

    **Test steps:**

    * attach one surface, then another
    * delete the first
    * verify the second is still handed out
    """
    window_log = WindowLog()
    first = LogWidget()
    second = LogWidget()
    qtbot.addWidget(second)
    window_log.attach(first, Mock())
    window_log.attach(second, Mock())

    first.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)

    assert window_log.log_widget is second


def test_the_shared_holder_is_one_for_the_run() -> None:
    """Every strip outside a document reaches the same holder.

    **Test steps:**

    * ask for the shared holder twice
    * verify it is the same object
    """
    assert shared_window_log() is shared_window_log()
