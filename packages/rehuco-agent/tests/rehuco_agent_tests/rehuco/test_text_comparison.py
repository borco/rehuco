"""Tests for two texts compared line by line, a changed line word by word (#722, [[assets#licenses]])."""

from rehuco_agent.rehuco.text_comparison import ComparisonRow, RowKind, TextComparison


def test_the_same_texts_make_rows_that_are_all_the_same() -> None:
    """**Test steps:**

    * compare a text with itself
    * verify every line is a row of its own, the same on both sides, and none differs
    """
    comparison = TextComparison("a\n\nb", "a\n\nb")

    assert comparison.rows == (
        ComparisonRow(RowKind.SAME, 0, 0),
        ComparisonRow(RowKind.SAME, 1, 1),
        ComparisonRow(RowKind.SAME, 2, 2),
    )
    assert comparison.differing == 0


def test_a_changed_line_marks_the_words_each_side_lacks() -> None:
    """**Test steps:**

    * compare two texts whose second line differs by one word
    * verify that line is one changed row, each side's span covering its own word alone
    """
    saved = "Title\nYou may use the Content freely."
    store = "Title\nYou may use the Content rarely."

    comparison = TextComparison(saved, store)

    row = comparison.rows[1]
    assert row.kind is RowKind.CHANGED
    assert (row.saved_line, row.store_line) == (1, 1)
    assert [comparison.saved_lines[1][start:end] for start, end in row.saved_spans] == ["freely."]
    assert [comparison.store_lines[1][start:end] for start, end in row.store_spans] == ["rarely."]
    assert comparison.differing == 1


def test_a_word_added_marks_the_store_s_side_alone() -> None:
    """**Test steps:**

    * compare a line with the same line holding one more word
    * verify the saved side marks nothing and the store's marks the word added, its blank with it
    """
    comparison = TextComparison("use the Content", "use the new Content")

    row = comparison.rows[0]
    assert row.saved_spans == ()
    assert [comparison.store_lines[0][start:end] for start, end in row.store_spans] == ["new "]


def test_a_word_dropped_marks_the_saved_side_alone() -> None:
    """**Test steps:**

    * compare a line with the same line one word shorter
    * verify the saved side marks the word dropped, its blank with it, and the store's marks nothing
    """
    comparison = TextComparison("use the new Content", "use the Content")

    row = comparison.rows[0]
    assert [comparison.saved_lines[0][start:end] for start, end in row.saved_spans] == ["new "]
    assert row.store_spans == ()


def test_a_line_one_side_alone_holds_faces_nothing() -> None:
    """**Test steps:**

    * compare texts where the saved one has a line the store dropped, and the store a line of its own
    * verify those are a removed row with no store line, and an added row with no saved line
    """
    comparison = TextComparison("a\nold\nb", "a\nb\nnew")

    assert comparison.rows == (
        ComparisonRow(RowKind.SAME, 0, 0),
        ComparisonRow(RowKind.REMOVED, 1, None),
        ComparisonRow(RowKind.SAME, 2, 1),
        ComparisonRow(RowKind.ADDED, None, 2),
    )
    assert comparison.differing == 2


def shown(comparison: TextComparison) -> list[tuple[RowKind, int | None, int | None]]:
    """The rows a view shows, the blank ones left out.

    :param comparison: the comparison.
    :returns: each row's kind and its two lines.
    """
    return [(row.kind, row.saved_line, row.store_line) for row in comparison.rows if not comparison.is_blank(row)]


def test_a_paragraph_inserted_beside_two_edited_ones_never_faces_a_blank() -> None:
    """Lines replaced pair by likeness, not place: a new paragraph, and the blank before it, would otherwise push each
    edited paragraph onto its neighbor's line.

    **Test steps:**

    * compare two paragraphs with the same two edited and a new one between them
    * verify each edited paragraph faces its own edit, the new one is added, and three rows are counted
    """
    comparison = TextComparison(
        "The first paragraph of the terms.\n\nThe second paragraph of the terms.",
        "The first paragraph of these terms.\nAn entirely new clause.\n\nThe second paragraph of these terms.",
    )

    assert shown(comparison) == [
        (RowKind.CHANGED, 0, 0),
        (RowKind.ADDED, None, 1),
        (RowKind.CHANGED, 2, 3),
    ]
    assert comparison.differing == 3


def test_a_paragraph_rewritten_whole_is_removed_and_its_replacement_added() -> None:
    """**Test steps:**

    * compare texts where one paragraph was replaced by an unrelated one, and the next edited
    * verify the unrelated pair is a removed row and an added one, and the edited paragraph faces its edit
    """
    comparison = TextComparison(
        "Same.\n\nYou may resell it.\n\nCredit the author in the work.\n\nEnd.",
        "Same.\n\nNo AI training.\n\nCredit the author in your work.\n\nEnd.",
    )

    assert shown(comparison) == [
        (RowKind.SAME, 0, 0),
        (RowKind.REMOVED, 2, None),
        (RowKind.ADDED, None, 2),
        (RowKind.CHANGED, 4, 4),
        (RowKind.SAME, 6, 6),
    ]


def test_each_line_maps_to_its_row_and_a_row_to_its_line_or_the_one_before() -> None:
    """**Test steps:**

    * compare texts with a removed line and an added one
    * verify each side's lines map to their rows, past the last taken as the last
    * verify a row with no line on a side maps to that side's line before it, and before any, to the first
    """
    comparison = TextComparison("old\na\nb", "a\nb\nnew")
    # rows: removed old, same a, same b, added new

    assert [comparison.row_of_saved_line(line) for line in range(3)] == [0, 1, 2]
    assert [comparison.row_of_store_line(line) for line in range(3)] == [1, 2, 3]
    assert comparison.row_of_saved_line(9) == 2
    assert comparison.row_of_store_line(-1) == 1
    assert [comparison.saved_line_of(row) for row in range(4)] == [0, 1, 2, 2]
    assert [comparison.store_line_of(row) for row in range(4)] == [0, 0, 1, 2]
    assert comparison.store_line_of(9) == 2


def test_a_dropped_paragraph_never_pairs_with_the_next_one_and_its_spacing_is_not_counted() -> None:
    """The blank lines between paragraphs are no anchors: the store dropping a paragraph removes it, rather than
    changing it into the paragraph after it.

    **Test steps:**

    * compare paragraphs between blank lines, the store dropping the middle one and adding one at the end
    * verify the dropped paragraph is removed, the next one is the same, the new one added
    * verify the blank rows the change carries are blank, and only the two paragraphs are counted
    """
    comparison = TextComparison("Title\n\nOld paragraph.\n\nEnd.", "Title\n\nEnd.\n\nNew paragraph.")

    assert shown(comparison) == [
        (RowKind.SAME, 0, 0),
        (RowKind.REMOVED, 2, None),
        (RowKind.SAME, 4, 2),
        (RowKind.ADDED, None, 4),
    ]
    assert any(row.kind is not RowKind.SAME and comparison.is_blank(row) for row in comparison.rows)
    assert comparison.differing == 2


def test_the_same_words_in_another_order_are_no_pair() -> None:
    """Holding the same words passes the cheap bounds of likeness; their order is what decides.

    **Test steps:**

    * compare a line with one holding its words reversed
    * verify the first is removed and the second added
    """
    comparison = TextComparison("one two three four five", "five four three two one")

    assert shown(comparison) == [(RowKind.REMOVED, 0, None), (RowKind.ADDED, None, 0)]


def test_ignoring_whitespace_lines_differing_in_their_blanks_alone_are_the_same() -> None:
    """**Test steps:**

    * compare texts whose first line differs in its blanks alone, its second in a joined word, and its third in a word,
      with and without ignoring whitespace
    * verify ignoring it, the first line is the same, and the others changed
    * verify not ignoring it, all three are changed
    """
    saved = "  Use the  Content freely. \nyou may use the Content here\nuse  the old Content"
    store = "Use the Content freely.\nyou may use theContent here\nuse the new Content"

    ignoring = TextComparison(saved, store, ignore_whitespace=True)
    minding = TextComparison(saved, store)

    assert ignoring.ignore_whitespace
    assert shown(ignoring) == [(RowKind.SAME, 0, 0), (RowKind.CHANGED, 1, 1), (RowKind.CHANGED, 2, 2)]
    assert ignoring.differing == 2
    assert not minding.ignore_whitespace
    assert minding.differing == 3


def test_ignoring_whitespace_a_changed_line_marks_its_words_alone() -> None:
    """**Test steps:**

    * compare a line with one whose blanks and one word differ, with and without ignoring whitespace
    * verify ignoring it, each side marks the word alone
    * verify not ignoring it, the saved side marks the wider blank too
    """
    saved = "use  the old Content"
    store = "use the new Content"

    ignoring = TextComparison(saved, store, ignore_whitespace=True).rows[0]
    minding = TextComparison(saved, store).rows[0]

    assert [saved[start:end] for start, end in ignoring.saved_spans] == ["old"]
    assert [store[start:end] for start, end in ignoring.store_spans] == ["new"]
    assert [saved[start:end] for start, end in minding.saved_spans] == ["  ", "old"]


def test_empty_texts_are_one_blank_line_each() -> None:
    """**Test steps:**

    * compare two empty texts, and an empty one with a text
    * verify the first is one same row, the second the text added beside a blank, which is not counted
    """
    assert TextComparison("", "").rows == (ComparisonRow(RowKind.SAME, 0, 0),)
    against_text = TextComparison("", "text")
    assert shown(against_text) == [(RowKind.ADDED, None, 0)]
    assert against_text.differing == 1
