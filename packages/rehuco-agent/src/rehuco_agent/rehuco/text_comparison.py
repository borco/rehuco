"""Two texts compared line by line, a changed line word by word: what a view of a license's saved text beside the
store's marks ([[assets#licenses]], #722)."""

import difflib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

WORD_SPLIT: Final = re.compile(r"(\s+)")
"""Splits a line into words and the blanks between them, keeping both, so the pieces join back into the line."""

PAIR_CUTOFF: Final = 0.6
"""How alike two lines of a changed block must be, as :meth:`difflib.SequenceMatcher.ratio` gives it, to face each other
as one line changed rather than one removed and one added."""

type Span = tuple[int, int]
"""Where a changed piece of a line sits: its first character and the one after its last."""

type Block = tuple[int, int, int, int]
"""Lines of each text facing each other: the first saved line, the one after the last, then the same of the store's."""


class RowKind(StrEnum):
    """How one row's two sides relate."""

    SAME = "same"
    """Both sides hold the same line."""

    CHANGED = "changed"
    """Each side holds a line, and they differ."""

    REMOVED = "removed"
    """Only the saved side holds a line."""

    ADDED = "added"
    """Only the store's side holds a line."""


@dataclass(frozen=True)
class ComparisonRow:
    """One row of a comparison: a line of each side facing the other, or a line of one side facing nothing.

    :param kind: how the two sides relate.
    :param saved_line: the saved text's line, counted from 0; ``None`` for a line the store's side alone holds.
    :param store_line: the store's text's line, counted from 0; ``None`` for a line the saved side alone holds.
    :param saved_spans: for a changed row, the pieces of the saved line the store's lacks.
    :param store_spans: for a changed row, the pieces of the store's line the saved one lacks.
    """

    kind: RowKind
    saved_line: int | None
    store_line: int | None
    saved_spans: tuple[Span, ...] = ()
    store_spans: tuple[Span, ...] = ()


class TextComparison:
    """Two texts compared line by line, the rows they make in order, and which row each line is in.

    **A line is the unit**: a license's Markdown holds a paragraph on one line. Where lines were replaced by others,
    each is paired with its most alike, if any is alike enough, as a changed row whose differing words are marked; the
    rest, and the blank lines, are rows of their side alone. Each line is in exactly one row, so a place in either text
    maps to a row and back.

    **Ignoring whitespace**, as diff tools offer, two lines are the same when their words are, whatever blanks lie
    between them or at their ends, and a changed line marks its differing words alone, never the blanks between them.
    Words joined or split by a blank still differ.

    :param saved: the text kept with the record.
    :param store: the text the store gives now.
    :param ignore_whitespace: whether lines differing in their blanks alone are the same.
    """

    def __init__(self, saved: str, store: str, *, ignore_whitespace: bool = False) -> None:
        self.saved_lines: Final = tuple(saved.split("\n"))
        """The saved text's lines."""
        self.store_lines: Final = tuple(store.split("\n"))
        """The store's text's lines."""
        self.ignore_whitespace: Final = ignore_whitespace
        """Whether lines differing in their blanks alone were taken as the same."""
        self.rows: Final = TextComparison.__rows_of(self.saved_lines, self.store_lines, ignore_whitespace)
        """Every row, in the order of both texts."""
        self.__saved_rows: Final = {row.saved_line: index for index, row in enumerate(self.rows)}
        self.__store_rows: Final = {row.store_line: index for index, row in enumerate(self.rows)}

    @property
    def differing(self) -> int:
        """How many rows are not the same on both sides, a blank one (:meth:`is_blank`) not counted."""
        return sum(row.kind is not RowKind.SAME and not self.is_blank(row) for row in self.rows)

    def is_blank(self, row: ComparisonRow) -> bool:
        """Whether a row holds nothing but blanks on each side that has a line: the spacing between paragraphs, which a
        view leaves out and a count skips, however its two sides were paired.

        :param row: the row.
        :returns: ``True`` for spacing alone.
        """
        saved = "" if row.saved_line is None else self.saved_lines[row.saved_line]
        store = "" if row.store_line is None else self.store_lines[row.store_line]
        return not saved.strip() and not store.strip()

    def row_of_saved_line(self, line: int) -> int:
        """The row a line of the saved text is in.

        :param line: the line, counted from 0; one past the last is taken as the last.
        :returns: the row's index.
        """
        return self.__saved_rows[min(max(line, 0), len(self.saved_lines) - 1)]

    def row_of_store_line(self, line: int) -> int:
        """The row a line of the store's text is in.

        :param line: the line, counted from 0; one past the last is taken as the last.
        :returns: the row's index.
        """
        return self.__store_rows[min(max(line, 0), len(self.store_lines) - 1)]

    def saved_line_of(self, row: int) -> int:
        """The line of the saved text a row stands at: its own, or for a row of the store's side alone, the nearest
        saved line before it.

        :param row: the row's index.
        :returns: the line, counted from 0.
        """
        return TextComparison.__line_at(row, [entry.saved_line for entry in self.rows])

    def store_line_of(self, row: int) -> int:
        """The line of the store's text a row stands at: its own, or for a row of the saved side alone, the nearest
        line of the store's before it.

        :param row: the row's index.
        :returns: the line, counted from 0.
        """
        return TextComparison.__line_at(row, [entry.store_line for entry in self.rows])

    @staticmethod
    def __line_at(row: int, lines: Sequence[int | None]) -> int:
        """The line a row stands at on one side.

        :param row: the row's index, clamped to the rows there are.
        :param lines: each row's line on that side, ``None`` where it has none.
        :returns: the row's line, else the nearest before it, else 0.
        """
        for line in reversed(lines[: min(max(row, 0), len(lines) - 1) + 1]):
            if line is not None:
                return line
        return 0

    @staticmethod
    def __rows_of(saved: Sequence[str], store: Sequence[str], ignore_whitespace: bool) -> tuple[ComparisonRow, ...]:
        """The rows two texts' lines make.

        :param saved: the saved text's lines.
        :param store: the store's text's lines.
        :param ignore_whitespace: whether lines differing in their blanks alone are the same.
        :returns: the rows, in order.
        """
        rows: list[ComparisonRow] = []
        saved_keys = [" ".join(line.split()) for line in saved] if ignore_whitespace else saved
        store_keys = [" ".join(line.split()) for line in store] if ignore_whitespace else store
        # a blank line is no anchor: the ones between paragraphs would otherwise pair a paragraph the store dropped with
        # the next one it kept
        matcher = difflib.SequenceMatcher(lambda line: not line.strip(), saved_keys, store_keys, autojunk=False)
        for tag, saved_start, saved_end, store_start, store_end in matcher.get_opcodes():
            if tag == "equal":
                rows.extend(
                    ComparisonRow(RowKind.SAME, saved_line, store_line)
                    for saved_line, store_line in zip(
                        range(saved_start, saved_end), range(store_start, store_end), strict=True
                    )
                )
                continue
            rows.extend(
                TextComparison.__replaced_rows(
                    saved, store, (saved_start, saved_end, store_start, store_end), ignore_whitespace
                )
            )
        return tuple(rows)

    @staticmethod
    def __replaced_rows(
        saved: Sequence[str], store: Sequence[str], block: Block, ignore_whitespace: bool
    ) -> list[ComparisonRow]:
        """The rows of lines one text has where the other has others: each line paired with its most alike, as
        :class:`difflib.Differ` pairs them -- the closest pair first, then the lines before it and after it alike --
        and a line alike to none, or blank, on its side alone. Pairing by place would face a paragraph with the blank
        before a new one, and push every paragraph after it out of line.

        :param saved: the saved text's lines.
        :param store: the store's text's lines.
        :param block: the lines replaced.
        :param ignore_whitespace: whether a changed line's blanks are left unmarked.
        :returns: the block's rows, in order.
        """
        rows: list[ComparisonRow] = []
        candidates = TextComparison.__alike_pairs(saved, store, block)
        # an explicit stack, not recursion: a whole text replaced is as many levels deep as it has lines
        pending: list[Block | ComparisonRow] = [block]
        while pending:
            item = pending.pop()
            if isinstance(item, ComparisonRow):
                rows.append(item)
                continue
            first_saved, past_saved, first_store, past_store = item
            pair = TextComparison.__closest_inside(candidates, item)
            if pair is None:
                rows.extend(ComparisonRow(RowKind.REMOVED, line, None) for line in range(first_saved, past_saved))
                rows.extend(ComparisonRow(RowKind.ADDED, None, line) for line in range(first_store, past_store))
                continue
            saved_line, store_line = pair
            pending.append((saved_line + 1, past_saved, store_line + 1, past_store))
            pending.append(TextComparison.__changed_row(saved, store, pair, ignore_whitespace))
            pending.append((first_saved, saved_line, first_store, store_line))
        return rows

    @staticmethod
    def __changed_row(
        saved: Sequence[str], store: Sequence[str], pair: tuple[int, int], ignore_whitespace: bool
    ) -> ComparisonRow:
        """The row of two lines paired as one changed, its differing words marked.

        :param saved: the saved text's lines.
        :param store: the store's text's lines.
        :param pair: the saved line and the store's.
        :param ignore_whitespace: whether the lines' blanks are left unmarked.
        :returns: the row.
        """
        saved_line, store_line = pair
        saved_spans, store_spans = TextComparison.__spans_of(saved[saved_line], store[store_line], ignore_whitespace)
        return ComparisonRow(RowKind.CHANGED, saved_line, store_line, saved_spans, store_spans)

    @staticmethod
    def __closest_inside(candidates: Sequence[tuple[int, int]], block: Block) -> tuple[int, int] | None:
        """The closest pair of lines inside a block.

        :param candidates: the pairs alike enough, the most alike first (:meth:`__alike_pairs`).
        :param block: the lines.
        :returns: the first candidate inside the block, as its saved line and the store's; ``None`` for none.
        """
        first_saved, past_saved, first_store, past_store = block
        return next(
            (
                (saved_line, store_line)
                for saved_line, store_line in candidates
                if first_saved <= saved_line < past_saved and first_store <= store_line < past_store
            ),
            None,
        )

    @staticmethod
    def __alike_pairs(saved: Sequence[str], store: Sequence[str], block: Block) -> list[tuple[int, int]]:
        """Every two lines of a block alike enough to pair, the most alike first; each pair measured once, by its
        words, since a paragraph's characters cost too much to compare at every level of the pairing.

        :param saved: the saved text's lines.
        :param store: the store's text's lines.
        :param block: the saved lines' range and the store's, each as its first and the one after its last.
        :returns: each pair, as its saved line and the store's, neither blank and at least :data:`PAIR_CUTOFF` alike;
            of two equally alike, the earlier first.
        """
        first_saved, past_saved, first_store, past_store = block
        saved_words = {line: saved[line].split() for line in range(first_saved, past_saved) if saved[line].strip()}
        alike: list[tuple[float, int, int]] = []
        matcher: difflib.SequenceMatcher[str] = difflib.SequenceMatcher(autojunk=False)
        for store_line in range(first_store, past_store):
            words = store[store_line].split()
            if not words:
                continue
            matcher.set_seq2(words)
            for saved_line, line_words in saved_words.items():
                matcher.set_seq1(line_words)
                # the cheap bounds first, as difflib.Differ does: most pairs fail them
                if matcher.real_quick_ratio() < PAIR_CUTOFF or matcher.quick_ratio() < PAIR_CUTOFF:
                    continue
                ratio = matcher.ratio()
                if ratio >= PAIR_CUTOFF:
                    alike.append((-ratio, saved_line, store_line))
        return [(saved_line, store_line) for _ratio, saved_line, store_line in sorted(alike)]

    @staticmethod
    def __spans_of(saved: str, store: str, ignore_whitespace: bool) -> tuple[tuple[Span, ...], tuple[Span, ...]]:
        """Where two lines differ, word by word.

        :param saved: the saved line.
        :param store: the store's line.
        :param ignore_whitespace: whether the words alone are compared, else the blanks between them too.
        :returns: the pieces of each the other lacks, as character spans of its own line.
        """
        saved_pieces = TextComparison.__pieces_of(saved, ignore_whitespace)
        store_pieces = TextComparison.__pieces_of(store, ignore_whitespace)
        saved_spans: list[Span] = []
        store_spans: list[Span] = []
        matcher = difflib.SequenceMatcher(
            None, [piece for piece, _span in saved_pieces], [piece for piece, _span in store_pieces], autojunk=False
        )
        for tag, saved_start, saved_end, store_start, store_end in matcher.get_opcodes():
            if tag == "equal":
                continue
            if saved_end > saved_start:
                saved_spans.append((saved_pieces[saved_start][1][0], saved_pieces[saved_end - 1][1][1]))
            if store_end > store_start:
                store_spans.append((store_pieces[store_start][1][0], store_pieces[store_end - 1][1][1]))
        return tuple(saved_spans), tuple(store_spans)

    @staticmethod
    def __pieces_of(line: str, ignore_whitespace: bool) -> list[tuple[str, Span]]:
        """A line's words and the blanks between them, each with where it sits.

        :param line: the line.
        :param ignore_whitespace: whether to leave the blanks out.
        :returns: each piece kept, in order, with its span; the pieces kept with the blanks join back into the line.
        """
        pieces: list[tuple[str, Span]] = []
        start = 0
        for piece in WORD_SPLIT.split(line):
            end = start + len(piece)
            if piece.strip() or not ignore_whitespace:
                pieces.append((piece, (start, end)))
            start = end
        return pieces
