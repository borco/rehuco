"""The button that stands for a record's move in the path row's middle column (#741, [[plugins#tutorial-plugin]])."""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import override

from borco_pyside.theming import read_resource_bytes, recolored_svg_icon
from PySide6.QtCore import QEvent, QPoint, Qt, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QToolButton, QWidget


@dataclass(frozen=True, slots=True)
class TaskBadge:
    """A task as the button shows it: what its row in the Tasks dock wears.

    :param serial: the task's serial.
    :param icon: its state's icon, a resource path.
    :param color: its state's color; ``None`` for one drawn in the text's own.
    :param tooltip: what the button says, plain text.
    :param now: what it says by the time its tooltip opens (#742): a task's progress is not a new badge.
    """

    serial: int
    icon: str
    color: QColor | None
    tooltip: str
    now: Callable[[], str] | None = field(default=None, compare=False)


class TaskStateButton(QToolButton):
    """Shows one task's state and asks for the task to be shown, or for its menu; hidden while there is no task.

    :param parent: optional Qt parent.
    """

    task_requested = Signal(int)
    """The button was clicked; carries the task's serial."""

    menu_requested = Signal(int, QPoint)
    """The button's context menu was asked for; carries the task's serial and the global position."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.__badge: TaskBadge | None = None
        self.setAutoRaise(True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.clicked.connect(self.__on_clicked)
        self.customContextMenuRequested.connect(self.__on_menu_requested)
        self.hide()

    @property
    def badge(self) -> TaskBadge | None:
        """The task shown, or ``None``."""
        return self.__badge

    def set_badge(self, badge: TaskBadge | None) -> None:
        """Show a task, or nothing.

        :param badge: the task; ``None`` hides the button.
        """
        self.__badge = badge
        self.setToolTip("" if badge is None else badge.tooltip)
        self.setAccessibleName("" if badge is None else badge.tooltip)
        self.__draw()
        self.setVisible(badge is not None)

    @override
    def event(self, event: QEvent) -> bool:
        """Say how far the task is by now as the tooltip opens.

        :param event: the Qt event.
        :returns: whether it was handled.
        """
        if event.type() is QEvent.Type.ToolTip and self.__badge is not None and self.__badge.now is not None:
            self.setToolTip(self.__badge.now())
        return super().event(event)

    @override
    def changeEvent(self, event: QEvent) -> None:  # noqa: N802  (Qt API name)
        """Redraw the icon on a theme switch: a state with no color of its own is drawn in the text's.

        :param event: the Qt change event.
        """
        if event.type() == QEvent.Type.PaletteChange:
            self.__draw()
        super().changeEvent(event)

    def __draw(self) -> None:
        """Draw the task's icon in its color."""
        badge = self.__badge
        if badge is not None:
            color = badge.color or self.palette().color(QPalette.ColorGroup.Active, QPalette.ColorRole.WindowText)
            self.setIcon(recolored_svg_icon(read_resource_bytes(badge.icon), color))

    def __on_clicked(self) -> None:
        """Ask for the task to be shown."""
        if self.__badge is not None:
            self.task_requested.emit(self.__badge.serial)

    def __on_menu_requested(self, position: QPoint) -> None:
        """Ask for the task's menu.

        :param position: where, in this button's coordinates.
        """
        if self.__badge is not None:
            self.menu_requested.emit(self.__badge.serial, self.mapToGlobal(position))
