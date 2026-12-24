"""Tests for SearchLine: the search box a browser and the Bookmarks dock share, and the tokens it may imply (#786).
What a browser does with its own is in ``test_table_browser``."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLineEdit
from pytest import mark
from pytestqt.qtbot import QtBot
from rehuco_agent.rehuco.search_line import FILTER_HELP, GRAMMAR_HELP, PROBLEMS_ACTION_NAME, SearchLine
from rehuco_core import CatalogQuery

IMPLIED = {"bookmark": "yes"}


def line_of(qtbot: QtBot, text: str = "", implied: dict[str, str] | None = None) -> tuple[QLineEdit, SearchLine]:
    """A line over an edit of its own.

    :param qtbot: pytest-qt fixture.
    :param text: what it starts with.
    :param implied: the tokens it implies, if any.
    :returns: the edit and the line.
    """
    edit = QLineEdit()
    qtbot.addWidget(edit)
    return edit, SearchLine(edit, text) if implied is None else SearchLine(edit, text, implied=implied)


def is_marked(edit: QLineEdit) -> bool:
    """Whether the problem marker shows.

    :param edit: the line's edit.
    :returns: whether it does.
    """
    [marker] = [action for action in edit.actions() if action.objectName() == PROBLEMS_ACTION_NAME]
    return marker.isVisible()


def test_what_is_typed_applies_once_it_settles_and_at_once_on_enter(qtbot: QtBot) -> None:
    """**Test steps:**

    * type a word, and verify it is not applied yet, and is once it settled
    * type another and press Enter, and verify it is applied at once, and once alone
    """
    edit, line = line_of(qtbot, "start")
    assert line.parsed.query == CatalogQuery(("start",))

    with qtbot.waitSignal(line.applied):
        edit.setText("typed")
        assert line.text == "start"
    assert line.text == "typed"

    applied: list[str] = []
    line.applied.connect(lambda: applied.append(line.text))
    qtbot.keyClicks(edit, " more")
    qtbot.keyClick(edit, Qt.Key.Key_Return)
    assert applied == ["typed more"]


@mark.parametrize("text", ["", "intro", "bookmark:yes", "intro bookmark:YES", "bookmark:"])
def test_an_implied_token_may_be_left_out_or_typed_with_its_own_value(qtbot: QtBot, text: str) -> None:
    """**Test steps:**

    * apply a text without the token, or with the value it has anyway
    * verify it is no problem, unmarked, and can match
    """
    edit, line = line_of(qtbot, implied=IMPLIED)

    line.set_text(text)

    assert not line.problems and not line.matches_nothing
    assert not is_marked(edit)


@mark.parametrize("text", ["bookmark:no", "intro bookmark:No", "bookmark:yes bookmark:no"])
def test_an_implied_token_with_another_value_is_a_problem_and_matches_nothing(qtbot: QtBot, text: str) -> None:
    """**Test steps:**

    * apply a text with the other value
    * verify the line is marked, its tooltip says why, and it matches nothing
    * empty it, and verify all of it is gone
    """
    edit, line = line_of(qtbot, implied=IMPLIED)

    line.set_text(text)

    [problem] = line.problems
    assert "finds nothing here: every result is bookmark:yes" in problem
    assert line.matches_nothing
    assert is_marked(edit) and edit.toolTip().startswith(problem)

    line.set_text("")
    assert not line.problems and not line.matches_nothing and not is_marked(edit)


def test_an_implied_token_with_a_value_it_cannot_have_is_one_problem_and_the_rest_applies(qtbot: QtBot) -> None:
    """**Test steps:**

    * apply a word and the token with a value that is neither
    * verify one problem, as on any line, and that the line can still match
    """
    edit, line = line_of(qtbot, "intro bookmark:maybe", IMPLIED)

    assert line.problems == ('Unknown value "maybe" for bookmark: it is yes or no',)
    assert not line.matches_nothing
    assert is_marked(edit)
    assert line.parsed.query == CatalogQuery(("intro",))


def test_a_line_that_implies_nothing_takes_either_value_and_offers_the_token(qtbot: QtBot) -> None:
    """**Test steps:**

    * apply each value on a line that implies nothing, and verify neither is a problem
    * verify its tooltip offers the token, and that of a line implying it does not
    """
    edit, line = line_of(qtbot)
    for text in ("bookmark:yes", "bookmark:no"):
        line.set_text(text)
        assert not line.problems and not line.matches_nothing
    assert edit.toolTip() == FILTER_HELP and "bookmark:" in FILTER_HELP

    implying, _line = line_of(qtbot, implied=IMPLIED)
    assert implying.toolTip() == GRAMMAR_HELP and "bookmark:" not in GRAMMAR_HELP
