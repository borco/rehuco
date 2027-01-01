"""Tests for read_resource_bytes, as_drawn_icon and engine_icon."""

import gc
import weakref
from collections.abc import Callable
from typing import Any

import pytest
from borco_pyside.theming import glyph_icon, recolored_svg_icon, themed_glyph_icon, themed_svg_icon
from borco_pyside.theming.utils import as_drawn_icon, engine_icon, read_resource_bytes
from PySide6.QtCore import QRect
from PySide6.QtGui import QAction, QColor, QIcon, QIconEngine, QPainter, QPalette
from pytest import mark
from pytestqt.qtbot import QtBot

DATA: bytes = b"some file content"
SVG: bytes = b'<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"><rect width="8" height="8"/></svg>'


def test_reads_the_files_full_contents(mock_qfile: Callable[..., Any]) -> None:
    """A path that opens successfully returns its full contents.

    **Test steps:**

    * mock QFile to read fixed bytes
    * read the (mocked) path
    * verify the returned bytes match
    """
    mock_qfile(DATA)

    assert read_resource_bytes("some/path.svg") == DATA


def test_raises_when_the_file_cannot_be_opened(mock_qfile: Callable[..., Any]) -> None:
    """A path that fails to open raises, instead of silently returning nothing.

    **Test steps:**

    * mock QFile.open to fail
    * read the (mocked) path
    * verify RuntimeError is raised, naming the path
    """
    mock_qfile(DATA, open_ok=False)

    with pytest.raises(RuntimeError, match="missing.svg"):
        read_resource_bytes("missing.svg")


def test_as_drawn_icon_builds_a_plain_qicon(qtbot: QtBot) -> None:
    """The opt-out is exactly `QIcon(path)` -- no recolor, no palette subscription.

    **Test steps:**

    * ask for an as-drawn icon over a path
    * verify a `QIcon` came back
    """
    del qtbot

    assert isinstance(as_drawn_icon("some/path.svg"), QIcon)


class BlankEngine(QIconEngine):
    """An engine written in Python that draws nothing."""

    def paint(self, painter: QPainter, rect: QRect, mode: QIcon.Mode, state: QIcon.State) -> None:
        """Draw nothing."""


def test_an_engines_icon_does_not_hold_the_engine_as_its_child(qtbot: QtBot) -> None:
    """The collector cannot reach the engine through the icon, so it never clears one before the other.

    ``QIcon(engine)`` alone is named among the engine's referrers, and a cycle holding that icon dies of
    a corrupted heap once the collector clears the engine first.

    **Test steps:**

    * build the icon of an engine written in Python, and drop every other name of the engine
    * verify no ``QIcon`` refers to the engine
    * put the icon in a cycle, drop it and collect
    * verify the engine is gone
    """
    del qtbot
    engine = BlankEngine()
    gone = weakref.ref(engine)
    icon = engine_icon(engine)
    del engine

    assert not [referrer for referrer in gc.get_referrers(gone()) if isinstance(referrer, QIcon)]

    cycle: list[object] = [icon]
    cycle.append(cycle)
    del icon, cycle
    gc.collect()

    assert gone() is None


def test_an_engine_lives_as_long_as_a_copy_of_its_icon(qtbot: QtBot) -> None:
    """Qt owns the engine: it outlives the icon object that was built and goes with the last copy.

    **Test steps:**

    * build the icon of an engine, give it to an action and drop the icon
    * verify the engine is still there
    * take the icon from the action
    * verify the engine is gone
    """
    del qtbot
    engine = BlankEngine()
    gone = weakref.ref(engine)
    action = QAction()
    action.setIcon(engine_icon(engine))
    del engine
    gc.collect()

    assert gone() is not None

    action.setIcon(QIcon())

    assert gone() is None


@mark.parametrize(
    "build",
    [
        lambda: recolored_svg_icon(SVG, QColor("red")),
        lambda: glyph_icon("x", "Arial", QColor("red")),
        lambda: themed_svg_icon("some/path.svg"),
        lambda: themed_glyph_icon("x", "Arial", QPalette.ColorRole.ButtonText),
    ],
    ids=["recolored", "glyph", "themed", "themed-glyph"],
)
def test_no_icon_of_the_theming_holds_its_engine_as_a_child(
    qtbot: QtBot, mock_qfile: Callable[..., Any], build: Callable[[], QIcon]
) -> None:
    """Every icon the theming builds over an engine of its own is built the safe way.

    **Test steps:**

    * build the icon
    * verify the icon refers to no engine
    """
    del qtbot
    mock_qfile(SVG)

    icon = build()

    assert not [referent for referent in gc.get_referents(icon) if isinstance(referent, QIconEngine)]
