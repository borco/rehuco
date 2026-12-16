"""What the form's middle column holds beside the path editor (#741): its expand toggle, and the task button level with
the row of the place the record is moving to ([[plugins#tutorial-plugin]])."""

from typing import Final, override

from PySide6.QtCore import QEvent, QObject, QSize
from PySide6.QtGui import QMoveEvent
from PySide6.QtWidgets import QWidget

from .expand_toggle_button import ExpandToggleButton
from .path_editor import PathEditor
from .task_state_button import TaskStateButton


class PathMiscColumn(QWidget):
    """The expand toggle at the top and the task button beside the editor's marked row, wherever that row is.

    The button is placed by hand: its row is laid out by the editor, in another column of the form. The widget asks for
    the toggle's size alone while no task is shown, and :attr:`header_height` is the toggle's always, so the form aligns
    the row's first line the same with a task and without.

    :param editor: the path editor whose rows the button follows; its expanded state is bound to the toggle both ways.
    :param parent: optional Qt parent.
    """

    def __init__(self, editor: PathEditor, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.__editor: Final = editor
        self.__toggle: Final = ExpandToggleButton(self)
        self.__toggle.setChecked(editor.expanded)
        self.__toggle.toggled.connect(lambda checked: setattr(editor, "expanded", checked))
        editor.expanded_changed.connect(self.__toggle.setChecked)
        self.__button: Final = TaskStateButton(self)
        self.__button.setFixedSize(self.__toggle.size())
        editor.task_row_changed.connect(self.__follow)
        editor.installEventFilter(self)
        self.__follow()

    @property
    def toggle(self) -> ExpandToggleButton:
        """The expand toggle."""
        return self.__toggle

    @property
    def button(self) -> TaskStateButton:
        """The task button, hidden while the record has no move."""
        return self.__button

    @property
    def header_height(self) -> int:
        """The toggle's height, whatever the button adds below it (`HeaderPinned`, [[plugins#field-toolkit]])."""
        return self.__toggle.height()

    @override
    def sizeHint(self) -> QSize:  # noqa: N802  (Qt API name)
        """The toggle, and the button under it wherever it is."""
        bottom = self.__button.geometry().bottom() + 1 if self.__button.badge is not None else 0
        return QSize(self.__toggle.width(), max(self.__toggle.height(), bottom))

    @override
    def minimumSizeHint(self) -> QSize:  # noqa: N802  (Qt API name)
        """As :meth:`sizeHint`: neither button is ever cut."""
        return self.sizeHint()

    @override
    def moveEvent(self, event: QMoveEvent) -> None:  # noqa: N802  (Qt API name)
        """Stay level with the row, placed anew in this column's cell.

        :param event: the move.
        """
        super().moveEvent(event)
        self.__follow()

    @override
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802  (Qt API name)
        """Stay level with the row when the editor is placed anew in its cell.

        :param watched: the editor.
        :param event: what happened to it.
        :returns: whether the event is consumed -- never.
        """
        if event.type() is QEvent.Type.Move:
            self.__follow()
        return super().eventFilter(watched, event)

    def __follow(self) -> None:
        """Show the editor's task beside its row."""
        self.__button.set_badge(self.__editor.task_badge)
        center = self.__editor.task_row_center
        if center is not None:
            # both are pinned to the top of their own cell of one form row, so the cells' tops agree and only their
            # places in them differ. Never by global coordinates: the form moves one cell, then the other
            center += self.__editor.y() - self.y()
            # never over the toggle, whose row is the name's
            self.__button.move(0, max(self.__toggle.height(), center - self.__button.height() // 2))
        self.updateGeometry()
