"""Tests for the main window asking whether a copied ``.rehuco`` gets an id of its own (#730).

What decides a file is a copy, and what giving it an id does, are ``CatalogCopies``' and ``RootCatalog``'s tests: here
the question's wording and answers, and that the catalog asks the window, are the subject.
"""

from pathlib import Path

from PySide6.QtWidgets import QMessageBox
from pytest import fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.main_window import MainWindow

from .test_main_window import (  # noqa: F401  # pylint: disable=unused-import
    mock_persistent_settings,
)

pytestmark = mark.usefixtures("stub_settings_pages", "stub_sub_docks")
"""Every window here is built over stub settings pages, and every document it opens over stub sub-docks (#545)."""

COPY = Path("tutorials_new.rehuco")
ORIGINAL = Path("tutorials.rehuco")


@fixture(name="window")
def fixture_window(qtbot: QtBot) -> MainWindow:
    """A window with no catalog to reopen.

    :param qtbot: pytest-qt fixture.
    :returns: the window.
    """
    window = MainWindow()
    qtbot.addWidget(window)
    return window


@mark.parametrize(
    "button, expected",
    [(QMessageBox.StandardButton.Yes, True), (QMessageBox.StandardButton.No, False)],
    ids=["yes", "no"],
)
def test_the_question_answers_what_the_user_chose(
    mocker: MockerFixture, window: MainWindow, button: QMessageBox.StandardButton, expected: bool
) -> None:
    """The box names both files, defaults to Yes, and its answer is whether the copy gets an id of its own.

    **Test steps:**

    * replace the message box so it answers with a button
    * ask about a copy and its original
    * verify the answer, that the text names the copy and the original, and that Yes is the default
    """
    question = mocker.patch.object(QMessageBox, "question", return_value=button)

    assert window.ask_split_catalog_copy(COPY, ORIGINAL) is expected

    text = question.call_args.args[2]
    assert COPY.name in text
    assert str(ORIGINAL) in text
    assert question.call_args.args[-1] == QMessageBox.StandardButton.Yes


def test_the_catalog_asks_the_window(mocker: MockerFixture, window: MainWindow) -> None:
    """A copy found while opening is asked about through the window's question, so a test or a person answers it.

    **Test steps:**

    * replace the window's question with a stand-in answering yes
    * ask through the question the window gave its catalog
    * verify the stand-in was asked about the copy and its original, and its answer returned
    """
    ask = mocker.patch.object(window, "ask_split_catalog_copy", return_value=True)
    catalog = window._MainWindow__root_catalog  # type: ignore[attr-defined]  # pylint: disable=protected-access
    asker = catalog._RootCatalog__ask_split_copy  # pylint: disable=protected-access

    assert asker(COPY, ORIGINAL) is True
    ask.assert_called_once_with(COPY, ORIGINAL)
