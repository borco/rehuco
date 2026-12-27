"""A QR code, drawn (#796)."""

from typing import Final, override

import segno
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QPainter, QPaintEvent
from PySide6.QtWidgets import QSizePolicy, QWidget

QUIET_ZONE: Final = 4
"""The light margin a code needs on each side, in modules, or a camera may not find it."""

MODULE_SIZE: Final = 6
"""How large one module is drawn, in logical pixels."""


class QrCodeWidget(QWidget):
    """Shows a text as a QR code, black on white whatever the theme: many cameras read no light-on-dark code.

    :param text: what the code says.
    :param parent: optional Qt parent.
    """

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.__text: Final = text
        self.__matrix: Final = segno.make_qr(text, error="m").matrix
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    @property
    def text(self) -> str:
        """What the code says."""
        return self.__text

    @override
    def sizeHint(self) -> QSize:
        """The code with its quiet zone."""
        side = (len(self.__matrix) + 2 * QUIET_ZONE) * MODULE_SIZE
        return QSize(side, side)

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        """Draw the modules, each the same whole number of the screen's own pixels, on white.

        :param event: the event.
        """
        del event
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.GlobalColor.white)
        ratio = self.devicePixelRatioF()
        painter.scale(1 / ratio, 1 / ratio)
        side = int(min(self.width(), self.height()) * ratio)
        count = len(self.__matrix)
        module = max(side // (count + 2 * QUIET_ZONE), 1)
        offset = (side - count * module) // 2
        for row, modules in enumerate(self.__matrix):
            for column, dark in enumerate(modules):
                if dark:
                    painter.fillRect(
                        offset + column * module, offset + row * module, module, module, Qt.GlobalColor.black
                    )
        painter.end()
