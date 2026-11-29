"""Tests for LineCappedLabel: a wrapped text, painted on at most a given number of lines."""

from borco_pyside.widgets import LineCappedLabel
from pytestqt.qtbot import QtBot

LONG_TEXT = " ".join(f"word{index:05d}" for index in range(2000))[:20000]


def shown_label(qtbot: QtBot, text: str, max_lines: int, width: int = 300) -> LineCappedLabel:
    """Show a label of a fixed width.

    :param qtbot: pytest-qt bot.
    :param text: its text.
    :param max_lines: its cap.
    :param width: its width.
    :returns: the label, shown.
    """
    label = LineCappedLabel()
    qtbot.addWidget(label)
    label.max_lines = max_lines
    label.text = text
    label.resize(width, 100)
    label.show()
    qtbot.waitExposed(label)
    return label


def test_a_long_text_is_as_tall_as_its_cap(qtbot: QtBot) -> None:
    """A 20,000-character text asks for the height of its capped lines, whatever its length.

    **Test steps:**

    * show a label capped at 2 lines holding a 20,000-character text
    * verify its height for its width is under three lines, and lines are hidden
    """
    label = shown_label(qtbot, LONG_TEXT, 2)

    assert label.heightForWidth(label.width()) < 3 * label.fontMetrics().height()
    # any number: what a line holds depends on the fonts a test before this one loaded (theming/conftest.py)
    assert label.hidden_lines > 0


def test_a_text_with_no_break_is_wrapped_anywhere(qtbot: QtBot) -> None:
    """A text with no space in it still wraps, so it is capped like any other.

    **Test steps:**

    * show a label capped at 1 line holding 2,000 digits with no space, a tenth of the text's own width wide
    * verify lines are hidden
    """
    text = "".join(f"{index:05d}" for index in range(400))
    probe = LineCappedLabel()
    qtbot.addWidget(probe)
    # sized from the text's own measure: a loaded icon font changes what plain text measures for the rest of the
    # process (theming/conftest.py), and a letter can measure nothing at all
    advance = probe.fontMetrics().horizontalAdvance(text)
    assert advance > 0

    label = shown_label(qtbot, text, 1, width=max(1, advance // 10))

    assert label.hidden_lines > 0


def test_line_breaks_are_kept(qtbot: QtBot) -> None:
    """Each line of a text with line breaks is a line of its own.

    **Test steps:**

    * show a wide label capped at 2 lines holding four short lines
    * verify two lines are hidden
    """
    label = shown_label(qtbot, "one\ntwo\nthree\nfour", 2, width=600)

    assert label.hidden_lines == 2


def test_the_hidden_lines_follow_the_width(qtbot: QtBot) -> None:
    """A narrower label wraps onto more lines, hides more of them, and says so.

    **Test steps:**

    * show a label capped at 1 line, wider than its text measures
    * narrow it to a third of that, waiting for ``hidden_lines_changed``
    * verify lines are now hidden; widen it again and verify none are
    """
    text = "word00001 word00002 word00003 word00004"
    probe = LineCappedLabel()
    qtbot.addWidget(probe)
    # sized from the text's own measure, for the reason test_a_text_with_no_break_is_wrapped_anywhere gives
    advance = probe.fontMetrics().horizontalAdvance(text)
    assert advance > 0
    label = shown_label(qtbot, text, 1, width=advance + 40)
    assert label.hidden_lines == 0

    with qtbot.waitSignal(label.hidden_lines_changed, timeout=1000):
        label.resize(max(1, advance // 3), 100)

    assert label.hidden_lines > 0
    label.resize(advance + 40, 100)
    assert label.hidden_lines == 0


def test_raising_the_cap_shows_more(qtbot: QtBot) -> None:
    """A higher cap hides fewer lines.

    **Test steps:**

    * show a wide label capped at 1 line holding three short lines
    * raise its cap to 3
    * verify nothing is hidden
    """
    label = shown_label(qtbot, "one\ntwo\nthree", 1, width=600)

    label.max_lines = 3

    assert label.hidden_lines == 0


def test_setting_the_same_text_again_changes_nothing(qtbot: QtBot) -> None:
    """The same text set again is no change: the hidden lines are not recounted, so nothing is said.

    **Test steps:**

    * show a label whose text hides lines
    * set the same text, watching ``hidden_lines_changed``
    * verify it did not fire and the text is unchanged
    """
    label = shown_label(qtbot, "one\ntwo\nthree", 1, width=600)

    with qtbot.assertNotEmitted(label.hidden_lines_changed):
        label.text = "one\ntwo\nthree"

    assert label.text == "one\ntwo\nthree"


def test_no_tooltip_is_ever_set(qtbot: QtBot) -> None:
    """The whole text never becomes a tooltip, however much of it is hidden.

    **Test steps:**

    * show a label holding a 20,000-character text, most of it hidden
    * verify it has no tooltip
    """
    label = shown_label(qtbot, LONG_TEXT, 2)

    assert label.toolTip() == ""
