"""Tests for the path row's task button and the column holding it (#741): what it shows, where it stands, and what it
asks for."""

from dataclasses import replace
from typing import Final
from unittest.mock import Mock

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QColor, QHelpEvent, QIcon, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget
from pytest import fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.fields.widgets import (
    DestinationRow,
    MarkedLabel,
    PathEditor,
    PathMiscColumn,
    PlaceMarker,
    TaskBadge,
    TaskStateButton,
)

SERIAL: Final = 7
BADGE: Final = TaskBadge(SERIAL, ":/icons/task_running.svg", QColor("blue"), "Running")
HERE: Final = DestinationRow("Tutorials: Jane/Foo", here=True)
TARGET: Final = DestinationRow(
    "Archive: Jane/Foo", markers=PlaceMarker.COPY, task=BADGE, target=True, note="The record is being moved here."
)


class Row:
    """A path editor and its misc column side by side, as the form lays them out.

    :param qtbot: pytest-qt fixture.
    """

    def __init__(self, qtbot: QtBot) -> None:
        self.host: Final = QWidget()
        self.editor: Final = PathEditor()
        self.misc: Final = PathMiscColumn(self.editor)
        layout = QHBoxLayout(self.host)
        layout.addWidget(self.misc, alignment=Qt.AlignmentFlag.AlignTop)
        layout.addWidget(self.editor, alignment=Qt.AlignmentFlag.AlignTop)
        self.host.resize(500, 400)
        qtbot.addWidget(self.host)
        self.editor.set_current_name("Foo")
        self.editor.set_suggestions(["Foo", "Foo [2024]"])
        self.host.show()

    def labels(self) -> list[MarkedLabel]:
        """The places' rows.

        :returns: their labels, in order.
        """
        return self.editor._PathEditor__destination_labels  # type: ignore[attr-defined]  # pylint: disable=protected-access

    def names_shown(self) -> bool:
        """Whether any name is on screen.

        :returns: whether one is.
        """
        names = self.editor._PathEditor__suggestion_labels  # type: ignore[attr-defined]  # pylint: disable=protected-access
        return any(label.isVisible() for label in names.values())

    def offset(self, index: int) -> int:
        """How far the button's center is under a row's.

        :param index: the row.
        :returns: the distance, in pixels.
        """
        label, button = self.labels()[index], self.misc.button
        row = label.mapTo(self.host, QPoint(0, label.height() // 2)).y()
        return button.mapTo(self.host, QPoint(0, button.height() // 2)).y() - row


@fixture(name="row")
def fixture_row(qtbot: QtBot) -> Row:
    """The editor and its column, on screen.

    :param qtbot: pytest-qt fixture.
    :returns: them.
    """
    return Row(qtbot)


def test_the_place_a_move_goes_to_is_disabled_with_its_markers_kept(row: Row) -> None:
    """The target is no link, says why in its tooltip, and keeps the icons it had.

    **Test steps:**

    * show a place a move is taking the record to
    * check its row is disabled, with its one icon and not the blocked one, and the note in its tooltip
    """
    row.editor.expanded = True
    row.editor.set_destinations([HERE, TARGET])

    label = row.labels()[1]
    assert not label.isEnabled()
    assert label.icon_count() == 1
    assert "The record is being moved here." in label.toolTip()
    assert "Something is already there." not in label.toolTip()


def test_only_the_moves_row_stays_while_collapsed(row: Row) -> None:
    """Collapsed, the field still says where the record is going.

    **Test steps:**

    * show two places, one a move's, with the editor collapsed
    * check only the move's row is visible, and no name
    * expand, and check all are; collapse with no move, and check none is
    """
    row.editor.set_destinations([HERE, TARGET])

    assert [label.isVisible() for label in row.labels()] == [False, True]
    assert not row.names_shown()

    row.editor.expanded = True
    assert [label.isVisible() for label in row.labels()] == [True, True]
    assert row.names_shown()

    row.editor.expanded = False
    row.editor.set_destinations([HERE, DestinationRow("Archive: Jane/Foo")])
    assert [label.isVisible() for label in row.labels()] == [False, False]


def test_the_button_stays_level_with_the_moves_row(qtbot: QtBot, row: Row) -> None:
    """The button follows its row wherever the editor lays it out, and never moves the toggle.

    **Test steps:**

    * expand, show a move's place, and check the button is level with it
    * add names, which push the row down, and check it still is
    * collapse, and check it stands right under the toggle, no more than half the toggle's height off its row
    """
    toggle_top = row.misc.toggle.mapTo(row.host, QPoint(0, 0)).y()
    row.editor.expanded = True
    row.editor.set_destinations([HERE, TARGET])
    qtbot.waitUntil(lambda: abs(row.offset(1)) <= 1)
    before = row.misc.button.y()

    row.editor.set_suggestions(["Foo", "Foo [2024]", "Foo - Jane", "Jane - Foo"])
    qtbot.waitUntil(lambda: row.misc.button.y() > before and abs(row.offset(1)) <= 1)

    row.editor.expanded = False
    qtbot.waitUntil(lambda: row.misc.button.y() < before)
    assert row.misc.button.y() >= row.misc.toggle.height()
    assert 0 <= row.offset(1) <= row.misc.toggle.height() // 2
    assert row.misc.toggle.mapTo(row.host, QPoint(0, 0)).y() == toggle_top


def test_the_button_stays_level_when_the_whole_row_moves(qtbot: QtBot) -> None:
    """The form lays its columns out one after the other, so a row pushed down by what is above it has the two apart
    for a moment.

    **Test steps:**

    * put the editor and its column in a form's grid, each pinned in a cell of its own, under a text that wraps
    * narrow the form until the text takes more lines, and check the row moved down and the button is level with it
    """
    host, editor = QWidget(), PathEditor()
    misc = PathMiscColumn(editor)
    grid = QGridLayout(host)
    above = QLabel("a text long enough to wrap " * 4)
    above.setWordWrap(True)
    grid.addWidget(above, 0, 1)
    for column, (widget, top) in enumerate(((misc, 0), (editor, 3))):
        cell = QWidget()
        layout = QVBoxLayout(cell)
        layout.setContentsMargins(0, top, 0, 0)
        layout.addWidget(widget)
        layout.addStretch()
        grid.addWidget(cell, 1, column)
    grid.setRowStretch(2, 1)
    qtbot.addWidget(host)
    editor.set_suggestions(["Foo", "Foo [2024]"])
    editor.expanded = True
    editor.set_destinations([HERE, TARGET])
    host.resize(1100, 500)
    host.show()
    label = editor._PathEditor__destination_labels[1]  # type: ignore[attr-defined]  # pylint: disable=protected-access

    def centers() -> tuple[int, int]:
        """The row's center and the button's, in the host."""
        tops = [widget.mapTo(host, QPoint(0, widget.height() // 2)).y() for widget in (label, misc.button)]
        return tops[0], tops[1]

    qtbot.waitUntil(lambda: abs(centers()[0] - centers()[1]) <= 1)
    before = centers()[0]

    host.resize(260, 500)

    qtbot.waitUntil(lambda: centers()[0] > before)
    qtbot.wait(20)
    assert abs(centers()[0] - centers()[1]) <= 1


def test_the_header_is_the_toggles_whatever_the_button_adds(row: Row) -> None:
    """The form aligns the row's first line by the toggle, and gives the column room for the button.

    **Test steps:**

    * read the column's header height and size with no move, then with one
    * check the header is unchanged and the size grew
    """
    header, height = row.misc.header_height, row.misc.sizeHint().height()
    assert header == height

    row.editor.expanded = True
    row.editor.set_destinations([HERE, TARGET])

    assert row.misc.header_height == header
    assert row.misc.minimumSizeHint().height() > height


def test_the_button_goes_with_the_move(row: Row) -> None:
    """No move, no button.

    **Test steps:**

    * check the button is hidden with no move, shown with one, and hidden once the move is gone
    * check a hidden one asks for nothing
    """
    button = row.misc.button
    assert button.isHidden()

    row.editor.set_destinations([TARGET])
    assert button.isVisible()
    assert button.badge == BADGE
    assert button.toolTip() == "Running"

    row.editor.set_destinations([HERE])
    assert button.isHidden()
    asked: list[object] = []
    button.task_requested.connect(asked.append)
    button.menu_requested.connect(lambda serial, _position: asked.append(serial))
    button.click()
    button.customContextMenuRequested.emit(QPoint(1, 1))
    assert not asked


def test_a_click_and_a_right_click_name_the_task(qtbot: QtBot, row: Row) -> None:
    """The button asks by the task's serial, and for its menu where it was asked.

    **Test steps:**

    * click the button with the mouse, and check the serial is asked for
    * ask for its context menu, and check the serial and the global position are
    """
    row.editor.set_destinations([TARGET])
    button = row.misc.button

    with qtbot.waitSignal(button.task_requested) as shown:
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert shown.args == [SERIAL]

    with qtbot.waitSignal(button.menu_requested) as menu:
        button.customContextMenuRequested.emit(QPoint(3, 4))
    assert menu.args == [SERIAL, button.mapToGlobal(QPoint(3, 4))]


@mark.parametrize("colored", [True, False])
def test_the_icon_is_the_states_own_color_or_the_texts(qtbot: QtBot, mocker: MockerFixture, colored: bool) -> None:
    """A state with no color of its own is drawn in the text's, and follows a theme switch.

    **Test steps:**

    * show a task, and change the palette's text color
    * check the last drawing took the state's color when it has one, else the new text color
    """
    draw = mocker.patch("rehuco_agent.fields.widgets.task_state_button.recolored_svg_icon", return_value=QIcon())
    button = TaskStateButton()
    qtbot.addWidget(button)
    button.set_badge(TaskBadge(SERIAL, ":/icons/task_paused.svg", QColor("blue") if colored else None, "Paused"))

    palette = button.palette()
    palette.setColor(QPalette.ColorRole.WindowText, QColor("red"))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor("red"))
    button.setPalette(palette)

    assert draw.call_args.args[1] == (QColor("blue") if colored else QColor("red"))


def test_the_tooltip_is_read_as_it_opens(qtbot: QtBot) -> None:
    """A task's progress is not a new badge, so the tooltip asks for it each time (#742).

    **Test steps:**

    * ask for the tooltip of a button with no task, and of one whose badge has nothing newer to say
    * show a badge that has, and ask for it twice, the answer another each time
    * check what the button says after each
    """
    button = TaskStateButton()
    qtbot.addWidget(button)

    def open_tooltip() -> str:
        QApplication.sendEvent(button, QHelpEvent(QEvent.Type.ToolTip, QPoint(1, 1), button.mapToGlobal(QPoint(1, 1))))
        return button.toolTip()

    assert open_tooltip() == ""
    button.set_badge(BADGE)
    assert open_tooltip() == "Running"
    now = Mock(side_effect=["Copying, 1B / 4B", "Copying, 2B / 4B"])
    button.set_badge(replace(BADGE, now=now))
    assert button.toolTip() == "Running"

    assert open_tooltip() == "Copying, 1B / 4B"
    assert open_tooltip() == "Copying, 2B / 4B"


def test_the_toggle_and_the_editor_expand_together(row: Row) -> None:
    """The toggle in the column is bound to the editor both ways.

    **Test steps:**

    * check the toggle, and see the editor expand
    * collapse the editor, and see the toggle follow
    """
    row.misc.toggle.setChecked(True)
    assert row.editor.expanded

    row.editor.expanded = False
    assert not row.misc.toggle.isChecked()
