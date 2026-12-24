"""A search box in the filter line's grammar: when its text applies, and what of it could not (#398, #786)."""

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

from borco_pyside.theming import GlyphActionIconThemeHandler
from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QLineEdit
from rehuco_core import CatalogField, CatalogRangeField, CatalogTextField

from ..glyphs import FILTER_PROBLEM_GLYPH
from .filter_line import (
    BOOKMARK_TOKEN,
    BOOKMARKED,
    NOT_BOOKMARKED,
    SCOPE_SEPARATOR,
    SCOPE_TOKEN,
    ParsedFilter,
    parse_filter,
)

FILTER_SETTLE_MS: Final = 250
"""How long the filter line waits after the last keystroke before its rows are read again; Enter does not wait."""

PROBLEMS_ACTION_NAME: Final = "filter_problems_action"
"""The object name of the filter line's problem marker, which is how it is found again: no Python reference to it is
kept, because the wrapper of a C++-owned action has been seen invalidated while the action lived on (#459)."""

GRAMMAR_HELP: Final = (
    'Words, each found in a title, path, author, publisher or tag; "quoted words" as one phrase; case and accents '
    f"ignored. {SCOPE_TOKEN}: keeps the words to some of those places: "
    f"{SCOPE_TOKEN}:{SCOPE_SEPARATOR.join(place.value for place in CatalogTextField)}. "
    'Then field:value or field:"quoted value" tokens, each matching a whole value: '
    f'{", ".join(field.value for field in CatalogField)}; kind:"" finds an asset with no kind. A range compares '
    f"with <, <=, > or >=, as {CatalogRangeField.ADVERTISED_TRIANGLES.value}<15, and matches when any value of it "
    f"does: {', '.join(field.value for field in CatalogRangeField)}."
)
"""A line's tooltip: its grammar, under whatever it could not apply."""

BOOKMARK_HELP: Final = (
    f"{BOOKMARK_TOKEN}:{BOOKMARKED} keeps the bookmarked records and {BOOKMARK_TOKEN}:{NOT_BOOKMARKED} the others."
)
"""What :data:`GRAMMAR_HELP` leaves out, since a line may imply it."""

FILTER_HELP: Final = f"{GRAMMAR_HELP} {BOOKMARK_HELP}"
"""The tooltip of a line that implies no token."""

NOTHING_IMPLIED: Final[Mapping[str, str]] = MappingProxyType({})


class SearchLine(QObject):
    """Reads a line edit as a filter line: its text applies once it settles, at once on Enter or when set by
    :meth:`set_text`, and what could not be applied is marked on it and said in its tooltip.

    **A line may imply tokens**: every result it can give is known to match them, as every bookmark is bookmarked. Such
    a token may be typed with its own value and changes nothing; with another it is a problem, and the line matches
    nothing (:attr:`matches_nothing`). The tooltip does not offer it.

    :param edit: the line edit, which this becomes a child of.
    :param text: what it starts with, applied before anything can listen.
    :param implied: the value of each token the line implies, by the token's name, both in lower case.
    """

    applied = Signal()
    """Emitted when the text was applied, whether or not it says something else now."""

    def __init__(self, edit: QLineEdit, text: str = "", *, implied: Mapping[str, str] = NOTHING_IMPLIED) -> None:
        super().__init__(edit)
        self.__edit: Final = edit
        self.__implied: Final = implied
        self.__help: Final = GRAMMAR_HELP if BOOKMARK_TOKEN in implied else FILTER_HELP
        self.__text = text
        self.__parsed = parse_filter(text)
        marker = edit.addAction(QIcon(), QLineEdit.ActionPosition.TrailingPosition)
        marker.setObjectName(PROBLEMS_ACTION_NAME)
        GlyphActionIconThemeHandler(marker, FILTER_PROBLEM_GLYPH.codepoint, FILTER_PROBLEM_GLYPH.family)
        self.__settle_timer: Final = QTimer(self)
        self.__settle_timer.setSingleShot(True)
        self.__settle_timer.setInterval(FILTER_SETTLE_MS)
        self.__settle_timer.timeout.connect(self.__apply)
        edit.setText(text)
        # any change of text settles, a clear button's included; a programmatic one is applied at once, which
        # stops the timer this starts
        edit.textChanged.connect(self.__settle_timer.start)
        edit.returnPressed.connect(self.__apply)
        self.__show_problems()

    @property
    def text(self) -> str:
        """The text as last applied."""
        return self.__text

    @property
    def parsed(self) -> ParsedFilter:
        """What :attr:`text` says."""
        return self.__parsed

    @property
    def problems(self) -> tuple[str, ...]:
        """What could not be applied, one sentence each; empty while the text applied whole."""
        return self.__parsed.problems + self.__parsed.contradictions(self.__implied)

    @property
    def matches_nothing(self) -> bool:
        """Whether the text asks for what the line can never find: a token it implies, with another value."""
        return bool(self.__parsed.contradictions(self.__implied))

    def set_text(self, text: str) -> None:
        """Put a text on the line and apply it now, without waiting for it to settle.

        :param text: the text.
        """
        self.__edit.setText(text)
        self.__apply()

    def __apply(self) -> None:
        """Apply the text the line holds, now."""
        self.__settle_timer.stop()
        self.__text = self.__edit.text()
        self.__parsed = parse_filter(self.__text)
        # the rows come first: the marker is only decoration, and a failure showing it must not leave the old rows
        # on screen under a cleared line (#459)
        self.applied.emit()
        self.__show_problems()

    def __show_problems(self) -> None:
        """Show on the line what it could not apply."""
        problems = "\n".join(self.problems)
        marker = next((each for each in self.__edit.actions() if each.objectName() == PROBLEMS_ACTION_NAME), None)
        if marker is not None:
            marker.setVisible(bool(problems))
            marker.setToolTip(problems)
        self.__edit.setToolTip(f"{problems}\n\n{self.__help}" if problems else self.__help)
