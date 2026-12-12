"""The filter line's grammar (#398, [[plugins#rehuco-dock]]): free text and ``field:"value"`` tokens, read into the
:class:`~rehuco_core.CatalogQuery` a browser's rows come from. Which columns show is the header's alone (#379).

Words are separated by whitespace; a ``"..."`` run is one value, with ``\\"`` and ``\\\\`` its only escapes, and an
unclosed quote runs to the end of the line -- :func:`borco_core.read_value`, the quoting every search box shares. A
word that starts with a name and a colon is a token -- ``name:value`` or ``name:"quoted value"`` -- and every other
word is a free-text term: ``foo bar`` finds what holds both, in any order, and ``"foo bar"`` the phrase. Every term and
every token must match.

A term is looked for in any source's title (#756), a path, and part of any author, publisher or tag name, unless ``in:``
says where (#647): ``in:title`` keeps every term to titles, ``in:authors,publishers`` to those names, and several
``in:`` words add their places up. A field token still matches one value whole.

**A comparison** (#678, [[assets#ranges]]) is a word of a range field, an operator and a whole number, with no space:
``advertised_triangles<15``, ``advertised_texture_size>=2048``. A range matches when **any** value of it does, so
``<15`` finds ``14``, ``10-20`` and ``12,40-60``. A word that names no range field is a free-text term as ever, and a
``"quoted"`` one is a phrase.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final

from borco_core import read_value
from rehuco_core import (
    CatalogComparison,
    CatalogField,
    CatalogOperator,
    CatalogQuery,
    CatalogRangeField,
    CatalogTextField,
    ValueRange,
)

SCOPE_TOKEN: Final = "in"
"""The token naming where free text is looked for, as a comma list of :class:`~rehuco_core.CatalogTextField` values."""

SCOPE_SEPARATOR: Final = ","
"""What separates the places an ``in:`` token names."""

RETIRED_TOKENS: Final = ("columns",)
"""Tokens an older build wrote into a browser's remembered line and this one no longer reads: ``columns:`` named the
columns shown until #379 left that to the header menu. Dropped from a line on load, without a word."""

NAME_PATTERN: Final = re.compile(r"([A-Za-z_]+):")
"""A token's name and its colon, at the start of a word; matched case-insensitively against the known names."""

COMPARISON_PATTERN: Final = re.compile(
    "("
    + "|".join(field.value for field in CatalogRangeField)
    + ")("
    + "|".join(re.escape(operator.value) for operator in sorted(CatalogOperator, key=lambda each: -len(each.value)))
    + ")(.*)",
    re.IGNORECASE,
)
"""A comparison as one word: a range field's name, an operator -- the two-character ones first, so ``<=`` is not ``<``
followed by ``=`` -- and what is compared to, which may still be empty while it is typed."""

NUMBER_PATTERN: Final = re.compile("[0-9]+")
"""What a comparison is made to: ASCII digits only."""

EMPTY_KIND_END: Final = '""'
"""How a word ends that asks for an empty value, ``kind:""``: the one token whose empty value means something (#678)."""


@dataclass(frozen=True, slots=True)
class FilterToken:
    """One ``name:value`` word as it stands in the line.

    :param name: the name, lowercased.
    :param value: the value, unquoted and unescaped; empty while it is still being typed.
    :param start: where the word starts in the line.
    :param end: where it ends, exclusive.
    """

    name: str
    value: str
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class ParsedFilter:
    """What a filter line says.

    :param query: the free-text terms and every field token, in the line's order, and where the terms are looked for.
    :param problems: one sentence per word or place that was not applied -- an unknown field, or a place ``in:`` does
        not know. The rest of the line still applies.
    :param tokens: every ``name:value`` word, applied or not, so the line can be rewritten around them.
    """

    query: CatalogQuery
    problems: tuple[str, ...]
    tokens: tuple[FilterToken, ...]


def parse_filter(text: str) -> ParsedFilter:
    """Read a filter line.

    A token with an empty value is ignored without a word: it is what a token looks like while it is typed, and so is
    an empty place in an ``in:`` list (``in:title,``). An ``in:`` naming no known place leaves every place searched.

    :param text: the line.
    :returns: the query and what could not be applied.
    """
    terms: list[str] = []
    tokens: list[FilterToken] = []
    fields: list[tuple[CatalogField, str]] = []
    comparisons: list[CatalogComparison] = []
    scope: set[CatalogTextField] = set()
    problems: list[str] = []
    for name, value, start, end in split_words(text):
        if name is None:
            if text[start] != '"' and read_comparison(value, comparisons, problems):
                continue
            if value:
                terms.append(value)
            continue
        tokens.append(FilterToken(name, value, start, end))
        if not value and not (name == CatalogField.KIND.value and text[start:end].endswith(EMPTY_KIND_END)):
            continue
        if name == SCOPE_TOKEN:
            problems += read_scope(value, scope)
            continue
        try:
            fields.append((CatalogField(name), value))
        except ValueError:
            problems.append(f'Unknown field "{name}"')
    query = CatalogQuery(tuple(terms), tuple(fields), frozenset(scope or CatalogTextField), tuple(comparisons))
    return ParsedFilter(query, tuple(problems), tuple(tokens))


def read_comparison(word: str, comparisons: list[CatalogComparison], problems: list[str]) -> bool:
    """Read a word as a comparison of a range field, if it is one.

    :param word: an unquoted word that is no ``name:value`` token.
    :param comparisons: the comparisons read so far, added to.
    :param problems: what could not be applied, added to for a number that is not one.
    :returns: whether the word is a comparison, applied or not -- one whose number is not typed yet is ignored without a
        word, as a token with no value is.
    """
    matched = COMPARISON_PATTERN.fullmatch(word)
    if matched is None:
        return False
    field, operator, number = matched.groups()
    if not number:
        return True
    if NUMBER_PATTERN.fullmatch(number) is None or ValueRange.parse(number) is None:
        problems.append(f'"{number}" is not a whole number to compare {field.lower()} with')
        return True
    comparisons.append(CatalogComparison(CatalogRangeField(field.lower()), CatalogOperator(operator), int(number)))
    return True


def read_scope(value: str, scope: set[CatalogTextField]) -> list[str]:
    """Add the places an ``in:`` token names to ``scope``.

    :param value: the token's value, a comma list of places, matched case-insensitively.
    :param scope: the places named so far, added to.
    :returns: one sentence per place it does not know.
    """
    problems: list[str] = []
    for place in (piece.strip().lower() for piece in value.split(SCOPE_SEPARATOR)):
        if not place:
            continue
        try:
            scope.add(CatalogTextField(place))
        except ValueError:
            problems.append(f'Unknown place "{place}" for {SCOPE_TOKEN}:')
    return problems


def format_token(name: str, value: str) -> str:
    """Write one token as the line reads it back: bare when it can be, quoted when it must.

    :param name: the token's name.
    :param value: its value.
    :returns: ``name:value``, or ``name:"value"`` for a value that is empty, holds whitespace or starts with a
        quote -- with ``\\`` and ``"`` escaped inside the quotes.
    """
    if value and not value.startswith('"') and not any(char.isspace() for char in value):
        return f"{name}:{value}"
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'{name}:"{escaped}"'


def with_token(text: str, name: str, value: str | None) -> str:
    """Set one token on a line: every word naming ``name`` goes, and the new one is appended.

    A click sets a field rather than adding to it -- one link, one filter -- and the rest of the line is kept as it
    was written.

    :param text: the line.
    :param name: the token's name.
    :param value: its new value; ``None`` only removes the old ones.
    :returns: the rewritten line.
    """
    pieces: list[str] = []
    position = 0
    for token in parse_filter(text).tokens:
        if token.name == name:
            pieces.append(text[position : token.start])
            position = token.end
    pieces.append(text[position:])
    kept = [piece.strip() for piece in pieces if piece.strip()]
    if value is not None:
        kept.append(format_token(name, value))
    return " ".join(kept)


def without_retired_tokens(text: str) -> str:
    """A remembered line with every :data:`RETIRED_TOKENS` word taken out -- for a line saved by an older build, as it
    is loaded; one typed now that names one is an unknown field like any other.

    :param text: the line as it was saved.
    :returns: the line without them; ``text`` itself when it held none.
    """
    names = {token.name for token in parse_filter(text).tokens}
    for name in RETIRED_TOKENS:
        if name in names:
            text = with_token(text, name, None)
    return text


def split_words(text: str) -> Iterator[tuple[str | None, str, int, int]]:
    """Split a line into its words.

    :param text: the line.
    :returns: per word its token name (lowercased, ``None`` for free text), its value, start and end.
    """
    position = 0
    while position < len(text):
        if text[position].isspace():
            position += 1
            continue
        start = position
        name = None
        matched = NAME_PATTERN.match(text, position)
        if matched is not None:
            name = matched.group(1).lower()
            position = matched.end()
        value, position = read_value(text, position)
        yield name, value, start, position
