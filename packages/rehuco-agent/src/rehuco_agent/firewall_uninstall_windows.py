"""The uninstaller's question about the node's firewall rule (#515), asked by ``Rehuco.exe --ask-remove-firewall-rule``
while the program is still there.

Windows-only.
"""

import sys
from typing import Final

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from .node_firewall_windows import has_rule, node_program, remove_rule, remove_script

QUESTION: Final = "Remove the firewall rule that lets your local network reach Rehuco?"
EXPLANATION: Final = "Keep it if you are updating or going to install Rehuco again. Removing it asks for permission."


def ask_remove_firewall_rule() -> int:
    """Ask whether to remove this installation's firewall rule, *No* by default; ask nothing when there is none.

    :returns: ``0`` always: an uninstall is never held back over this.
    """
    # held for the duration: the question and the program's path both need an application
    application = QApplication.instance() or QApplication(sys.argv[:1])
    program = node_program()
    if not has_rule(program):
        return 0
    question = QMessageBox()
    question.setIcon(QMessageBox.Icon.Question)
    question.setWindowTitle("Uninstall Rehuco")
    question.setText(QUESTION)
    question.setInformativeText(EXPLANATION)
    # what Yes runs as administrator, to be read before permission is given
    question.setDetailedText(remove_script(program))
    question.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    question.setDefaultButton(QMessageBox.StandardButton.No)
    # the installer's own window is in front, and this one has no parent to rise with
    question.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
    if question.exec() == QMessageBox.StandardButton.Yes:
        remove_rule(program)
    del application
    return 0
