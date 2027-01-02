"""Tests for ElidedLabel: eliding to fit width, optional hyperlink, and never the full text as a tooltip.

The offscreen test platform's font metrics are unreliable (a prior test loading application fonts
can leave the default font with zero-width metrics), so the tests that exercise *whether* text
elides mock ``QFontMetrics.elidedText`` -- Qt's measuring is Qt's job; what ElidedLabel adds is using
that result, and keeping the full text out of its tooltip however shortened it is (#709).
"""

from typing import Final

from borco_pyside.widgets import ElidedLabel
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFontMetrics, QPalette
from pytest import mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot

ELLIPSIS: Final = "…"
"""The Unicode horizontal ellipsis Qt inserts when it elides text."""

LONG_TEXT: Final = "a-really-quite-long-value-that-will-not-fit-in-a-narrow-label"


# region real-metric behavior (font-independent: a wide label never elides regardless of metrics)
def test_wide_label_shows_the_full_text(qtbot: QtBot) -> None:
    """Given ample width, the full text renders unchanged, with no tooltip.

    **Test steps:**

    * build a very wide label and set the value
    * verify the text is the full value and no ellipsis or tooltip is shown
    """
    label = ElidedLabel()
    qtbot.addWidget(label)
    label.setFixedWidth(4000)

    label.set_text(LONG_TEXT)

    assert label.text() == LONG_TEXT
    assert ELLIPSIS not in label.text()
    assert label.toolTip() == ""


def test_empty_text_clears_the_label_and_tooltip(qtbot: QtBot, mocker: MockerFixture) -> None:
    """An empty value renders nothing and no tooltip, even after a prior elided value with a tooltip of its own.

    **Test steps:**

    * set a value that elides, with a tooltip, then set it empty
    * verify both the text and the tooltip are cleared
    """
    label = ElidedLabel()
    qtbot.addWidget(label)
    mocker.patch.object(QFontMetrics, "elidedText", return_value="a…z")
    label.set_text(LONG_TEXT, tooltip="<b>where</b>")
    assert label.toolTip() == "<b>where</b>"

    label.set_text("")

    assert label.text() == ""
    assert label.toolTip() == ""


def test_href_wraps_the_visible_text_in_a_link_to_the_full_target(qtbot: QtBot) -> None:
    """With a href, the visible text links to the full target.

    **Test steps:**

    * build a wide label and set a value with a href
    * verify the rendered markup is an anchor to the full href around the value
    """
    label = ElidedLabel()
    qtbot.addWidget(label)
    label.setFixedWidth(4000)

    label.set_text(LONG_TEXT, href="https://example.com/full/target")

    assert label.text().startswith('<a href="https://example.com/full/target" style="color:')
    assert label.text().endswith(f">{LONG_TEXT}</a>")


def test_the_links_color_is_the_palettes_own_link_role(qtbot: QtBot) -> None:
    """The link is colored from the label's own palette, not Qt's hardcoded rich-text default --
    illegible against a dark theme otherwise, since that default never follows the app's theme.

    **Test steps:**

    * give the label a palette with a distinct link color
    * set a value with a href
    * verify the rendered markup's inline style carries that exact color
    """
    label = ElidedLabel()
    qtbot.addWidget(label)
    label.setFixedWidth(4000)
    palette = label.palette()
    palette.setColor(QPalette.ColorRole.Link, QColor("#123456"))
    label.setPalette(palette)

    label.set_text(LONG_TEXT, href="https://example.com/full/target")

    assert "color:#123456;" in label.text()


def test_a_palette_change_re_colors_a_shown_link(qtbot: QtBot) -> None:
    """A live palette change (a theme toggle) re-renders a shown link in the new color, not the one it
    was first drawn in.

    **Test steps:**

    * set a value with a href under one palette
    * change the label's own palette to a distinct link color
    * verify the rendered markup now carries the new color
    """
    label = ElidedLabel()
    qtbot.addWidget(label)
    label.setFixedWidth(4000)
    label.set_text(LONG_TEXT, href="https://example.com/full/target")

    palette = label.palette()
    palette.setColor(QPalette.ColorRole.Link, QColor("#abcdef"))
    label.setPalette(palette)

    assert "color:#abcdef;" in label.text()


def test_href_escapes_html_special_characters(qtbot: QtBot) -> None:
    """HTML-special characters in the text/href are escaped, not injected as markup.

    **Test steps:**

    * build a wide label and set a value and href carrying ``<`` and ``"``
    * verify the special characters are escaped in the rendered markup
    """
    label = ElidedLabel()
    qtbot.addWidget(label)
    label.setFixedWidth(4000)

    label.set_text('a<b"c', href='https://example.com/?x="y"<z>')

    assert "&lt;" in label.text()
    assert "&quot;" in label.text()
    assert '<b"c' not in label.text()


def test_text_without_href_is_not_html_escaped(qtbot: QtBot) -> None:
    """With no href, the text is plain -- special characters render literally, not escaped.

    **Test steps:**

    * build a wide label and set a value carrying ``&`` and ``<`` with no href
    * verify the text is rendered verbatim as plain text -- neither escaped nor parsed as markup
    """
    label = ElidedLabel()
    qtbot.addWidget(label)
    label.setFixedWidth(4000)

    label.set_text("Eye & Mouth <b> Nose")

    assert label.text() == "Eye & Mouth <b> Nose"
    assert label.textFormat() == Qt.TextFormat.PlainText


def test_hint_alone_is_the_tooltip_when_the_text_fits(qtbot: QtBot) -> None:
    """A ``hint`` with a ``href`` becomes the whole tooltip when the text isn't elided.

    **Test steps:**

    * build a wide label and set a value with a href and a hint
    * verify the tooltip is the hint alone
    """
    label = ElidedLabel()
    qtbot.addWidget(label)
    label.setFixedWidth(4000)

    label.set_text(LONG_TEXT, href="https://example.com/full/target", hint="Reveal in Finder")

    assert label.toolTip() == "Reveal in Finder"


def test_hint_is_ignored_without_a_href(qtbot: QtBot) -> None:
    """A ``hint`` with no ``href`` is plain text, so there is no link action to hint at.

    **Test steps:**

    * build a wide label and set a value with a hint but no href
    * verify no tooltip is shown
    """
    label = ElidedLabel()
    qtbot.addWidget(label)
    label.setFixedWidth(4000)

    label.set_text(LONG_TEXT, hint="Reveal in Finder")

    assert label.toolTip() == ""


def test_the_hint_alone_is_the_tooltip_when_elided(qtbot: QtBot, mocker: MockerFixture) -> None:
    """When the text elides, the tooltip is still the hint alone: the full text never joins it (#709).

    **Test steps:**

    * mock ``elidedText`` to elide, then set a value with a href and a hint
    * verify the tooltip is the hint alone
    """
    label = ElidedLabel()
    qtbot.addWidget(label)
    mocker.patch.object(QFontMetrics, "elidedText", return_value="a…z")

    label.set_text("abcdef", href="https://example.com", hint="Reveal in Finder")

    assert label.toolTip() == "Reveal in Finder"


def test_minimum_width_is_zero_so_it_never_forces_its_layout_wider(qtbot: QtBot) -> None:
    """The label reports a zero minimum width, so a long value can't impose a width floor.

    **Test steps:**

    * build a label with a long value
    * verify ``minimumSizeHint().width()`` is zero (height is left to the base ``QLabel``)
    """
    label = ElidedLabel()
    qtbot.addWidget(label)
    label.set_text(LONG_TEXT)

    assert label.minimumSizeHint().width() == 0


# endregion


# region elide/tooltip logic (mocked metrics)
def test_elided_result_is_shown_and_the_full_text_is_no_tooltip(qtbot: QtBot, mocker: MockerFixture) -> None:
    """When Qt elides the text, the elided form is shown, and the full text is never a tooltip: a long value's would
    cover half the screen (#709).

    **Test steps:**

    * mock ``elidedText`` to return a shortened form
    * set a value and verify the label shows the shortened form, with no tooltip
    """
    label = ElidedLabel()
    qtbot.addWidget(label)
    mocker.patch.object(QFontMetrics, "elidedText", return_value="a…z")

    label.set_text("abcdef")

    assert label.text() == "a…z"
    assert label.toolTip() == ""


def test_no_tooltip_when_the_text_fits(qtbot: QtBot, mocker: MockerFixture) -> None:
    """When Qt returns the text unchanged (it fits), no tooltip is set.

    **Test steps:**

    * mock ``elidedText`` to return the text unchanged
    * set a value and verify the label shows it and has no tooltip
    """
    label = ElidedLabel()
    qtbot.addWidget(label)
    mocker.patch.object(QFontMetrics, "elidedText", return_value="abcdef")

    label.set_text("abcdef")

    assert label.text() == "abcdef"
    assert label.toolTip() == ""


def test_elides_against_the_current_width(qtbot: QtBot, mocker: MockerFixture) -> None:
    """``__render`` elides against the label's *current* width, re-rendering when it changes.

    **Test steps:**

    * mock ``elidedText`` to elide only below a threshold width
    * set the value while wide (full) then shrink and re-set, verifying it now elides
    """
    label = ElidedLabel()
    qtbot.addWidget(label)
    mocker.patch.object(QFontMetrics, "elidedText", side_effect=lambda *args: args[0] if args[2] >= 100 else "X…Y")

    label.setFixedWidth(200)
    label.set_text("hello")
    assert label.text() == "hello"

    label.setFixedWidth(50)
    label.set_text("hello")
    assert label.text() == "X…Y"


def test_resize_event_re_elides(qtbot: QtBot, mocker: MockerFixture) -> None:
    """Shrinking a shown label re-elides on its resize event, without a fresh ``set_text``.

    **Test steps:**

    * mock ``elidedText`` to elide only below a threshold width
    * show a wide label with a value (full), then shrink it and wait for the resize to re-elide
    """
    label = ElidedLabel()
    qtbot.addWidget(label)
    mocker.patch.object(QFontMetrics, "elidedText", side_effect=lambda *args: args[0] if args[2] >= 100 else "X…Y")
    label.resize(200, 30)
    label.show()
    qtbot.waitExposed(label)
    label.set_text("hello")
    assert label.text() == "hello"

    label.setFixedWidth(50)

    qtbot.waitUntil(lambda: label.text() == "X…Y")


# endregion


# region elide mode (mocked metrics, cutting where the mode says)
def cut_by_mode(text: str, mode: Qt.TextElideMode, width: int) -> str:
    """Stand in for ``QFontMetrics.elidedText``: below 100 pixels, keep three characters on the side ``mode`` keeps.

    :param text: the full text.
    :param mode: where to cut.
    :param width: the width to fit.
    :returns: the text, whole at 100 pixels or more.
    """
    if width >= 100:
        return text
    if mode == Qt.TextElideMode.ElideRight:
        return text[:3] + ELLIPSIS
    if mode == Qt.TextElideMode.ElideLeft:
        return ELLIPSIS + text[-3:]
    return text[:2] + ELLIPSIS + text[-1:]


@mark.parametrize(
    ("mode", "shown"),
    [
        (None, "ab…f"),
        (Qt.TextElideMode.ElideRight, "abc…"),
        (Qt.TextElideMode.ElideLeft, "…def"),
    ],
)
def test_the_mode_says_where_the_text_is_cut(
    qtbot: QtBot, mocker: MockerFixture, mode: Qt.TextElideMode | None, shown: str
) -> None:
    """A label cuts the middle of its text unless told to cut its end or its start.

    **Test steps:**

    * mock ``elidedText`` to cut where the mode it is given says
    * build a narrow label, set the mode unless the default is tried, then the value
    * verify which part of the text is kept
    """
    mocker.patch.object(QFontMetrics, "elidedText", side_effect=cut_by_mode)
    label = ElidedLabel()
    qtbot.addWidget(label)
    label.setFixedWidth(50)
    if mode is not None:
        label.elide_mode = mode

    label.set_text("abcdef")

    assert label.text() == shown


def test_the_mode_given_at_construction_is_the_one_used(qtbot: QtBot, mocker: MockerFixture) -> None:
    """A label built with a mode cuts its text there, with nothing set after.

    **Test steps:**

    * mock ``elidedText`` to cut where the mode says
    * build a narrow label that cuts its end and set a value
    * verify the property reads the mode given and the start of the text is kept
    """
    mocker.patch.object(QFontMetrics, "elidedText", side_effect=cut_by_mode)
    label = ElidedLabel(elide_mode=Qt.TextElideMode.ElideRight)
    qtbot.addWidget(label)
    label.setFixedWidth(50)

    label.set_text("abcdef")

    assert label.elide_mode == Qt.TextElideMode.ElideRight
    assert label.text() == "abc…"


def test_a_change_of_mode_re_renders_at_once(qtbot: QtBot, mocker: MockerFixture) -> None:
    """A label already showing its text cuts it anew when the mode changes.

    **Test steps:**

    * mock ``elidedText`` to cut where the mode says, and set a value on a narrow label
    * change the mode and verify the shown text follows, with no fresh ``set_text``
    """
    mocker.patch.object(QFontMetrics, "elidedText", side_effect=cut_by_mode)
    label = ElidedLabel()
    qtbot.addWidget(label)
    label.setFixedWidth(50)
    label.set_text("abcdef")

    label.elide_mode = Qt.TextElideMode.ElideRight

    assert label.text() == "abc…"


def test_a_resize_keeps_the_mode(qtbot: QtBot, mocker: MockerFixture) -> None:
    """The mode outlasts a resize: a label shrunk again is cut where it was told to be.

    **Test steps:**

    * mock ``elidedText`` to cut where the mode says, and show a wide label that cuts its end
    * shrink it and wait for the resize to cut the end
    """
    mocker.patch.object(QFontMetrics, "elidedText", side_effect=cut_by_mode)
    label = ElidedLabel()
    qtbot.addWidget(label)
    label.elide_mode = Qt.TextElideMode.ElideRight
    label.resize(200, 30)
    label.show()
    qtbot.waitExposed(label)
    label.set_text("abcdef")
    assert label.text() == "abcdef"

    label.setFixedWidth(50)

    qtbot.waitUntil(lambda: label.text() == "abc…")


@mark.parametrize(
    "mode",
    [
        Qt.TextElideMode.ElideLeft,
        Qt.TextElideMode.ElideRight,
        Qt.TextElideMode.ElideMiddle,
        Qt.TextElideMode.ElideNone,
    ],
)
def test_every_mode_keeps_the_link_the_tooltip_and_the_height(qtbot: QtBot, mode: Qt.TextElideMode) -> None:
    """Whatever the mode, the link goes to the full target, the tooltip is the caller's, and the height is the same.

    **Test steps:**

    * build a narrow ``rich`` label and read its height hint with plain text
    * set the mode, then a link with a tooltip
    * verify the anchor's target, the tooltip and the height hint
    """
    label = ElidedLabel(rich=True)
    qtbot.addWidget(label)
    label.setFixedWidth(60)
    label.set_text(LONG_TEXT)
    height = label.sizeHint().height()

    label.elide_mode = mode
    label.set_text(LONG_TEXT, href="https://example.com/full/target", tooltip="<b>given</b>")

    assert label.text().startswith('<a href="https://example.com/full/target" ')
    assert label.toolTip() == "<b>given</b>"
    assert label.sizeHint().height() == height


# endregion


def test_rich_label_escapes_plain_text_and_keeps_its_height_as_a_link(qtbot: QtBot) -> None:
    """A ``rich`` label draws plain text as escaped rich text, and is as tall as the same label with a link.

    **Test steps:**

    * build a rich label with text holding markup characters and verify it shows them literally
    * read its height hint, turn the text into a link and verify the height hint is unchanged
    """
    label = ElidedLabel(rich=True)
    qtbot.addWidget(label)
    label.setFixedWidth(4000)

    label.set_text("a <b> & c")
    plain_height = label.sizeHint().height()
    label.set_text("a <b> & c", href="#x")

    assert label.textFormat() == Qt.TextFormat.RichText
    assert label.sizeHint().height() == plain_height
    label.set_text("a <b> & c")
    assert label.text() == "a &lt;b&gt; &amp; c"


def test_a_subclass_chooses_its_link_and_text_colors(qtbot: QtBot) -> None:
    """A subclass overriding ``link_color`` and ``text_color`` has its link and its rich plain text drawn in
    those colors, not the palette's.

    **Test steps:**

    * build a rich subclass with fixed link and text colors
    * set a link and verify the anchor carries the link color
    * set plain text and verify it is wrapped in the text color
    """

    class FixedColorLabel(ElidedLabel):
        """An `ElidedLabel` drawing its link and text in fixed colors."""

        def link_color(self) -> QColor:
            return QColor("#abcdef")

        def text_color(self) -> QColor | None:
            return QColor("#fedcba")

    label = FixedColorLabel(rich=True)
    qtbot.addWidget(label)
    label.setFixedWidth(4000)

    label.set_text("value", href="#x")
    assert 'style="color:#abcdef;"' in label.text()

    label.set_text("value")
    assert label.text() == '<span style="color:#fedcba;">value</span>'


def test_tooltip_replaces_the_full_text_and_the_hint_even_when_elided(qtbot: QtBot) -> None:
    """A ``tooltip`` is the whole tooltip, whether or not the text is elided, and survives a resize (#639).

    **Test steps:**

    * set a long text with a tooltip, a href and a hint on a narrow label
    * verify the tooltip is the given one, and still is after a resize
    """
    label = ElidedLabel()
    qtbot.addWidget(label)
    label.setFixedWidth(60)

    label.set_text(LONG_TEXT, href="#", hint="Reveal in Finder", tooltip="<b>given</b>")
    assert label.toolTip() == "<b>given</b>"

    label.setFixedWidth(4000)
    assert label.toolTip() == "<b>given</b>"
