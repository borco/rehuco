"""Tests for the drawn QR code (#796)."""

import segno
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from pytestqt.qtbot import QtBot
from rehuco_agent.qr_code_widget import MODULE_SIZE, QUIET_ZONE, QrCodeWidget

TEXT = "https://192.168.1.103:8348/login?otp=K7QF-3M9T"


def test_every_module_is_drawn_black_on_white_inside_a_quiet_zone(qtbot: QtBot) -> None:
    """The picture is the code, module for module, whatever the palette.

    **Test steps:**

    * show the widget with a dark palette and picture it
    * verify the middle of every module, the quiet zone's included, against the code's own matrix
    """
    widget = QrCodeWidget(TEXT)
    qtbot.addWidget(widget)
    palette = widget.palette()
    palette.setColor(widget.backgroundRole(), QColor(Qt.GlobalColor.black))
    widget.setPalette(palette)
    widget.resize(widget.sizeHint())
    matrix = [list(row) for row in segno.make_qr(TEXT, error="m").matrix_iter(border=QUIET_ZONE)]

    image = widget.grab().toImage()

    assert widget.text == TEXT
    scale = image.width() / widget.width()
    drawn = [
        [
            int(
                image.pixelColor(
                    int((column + 0.5) * MODULE_SIZE * scale), int((row + 0.5) * MODULE_SIZE * scale)
                ).lightness()
                < 128
            )
            for column in range(len(matrix))
        ]
        for row in range(len(matrix))
    ]
    assert drawn == matrix
