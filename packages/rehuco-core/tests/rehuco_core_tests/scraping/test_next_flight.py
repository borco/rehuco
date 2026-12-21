"""Tests for the reader of a Next.js page's flight data (#775)."""

import json

from bs4 import BeautifulSoup
from rehuco_core.scraping.next_flight import NextFlight


def read(*pieces: str) -> NextFlight:
    """Read a page pushing ``pieces``, one script each.

    :param pieces: the pieces of the stream.
    :returns: the page's flight data.
    """
    scripts = "".join(f"<script>self.__next_f.push([1,{json.dumps(piece)}])</script>" for piece in pieces)
    return NextFlight.read(BeautifulSoup(scripts, "html.parser"))


def text_row(row_id: str, text: str) -> str:
    """A text row, which has no line end after it.

    :param row_id: the row's id.
    :param text: its text.
    :returns: the row.
    """
    return f"{row_id}:T{len(text.encode()):x},{text}"


# region NextFlight tests


def test_reads_a_row_split_between_pieces() -> None:
    """
    Test that the pieces are joined before their rows are read.

    **Test steps:**

    * read a page whose one row is cut in two pieces
    * verify the row's value
    """
    assert read('1:{"a":', '"b"}\n').resolve("$1") == {"a": "b"}


def test_reads_the_row_right_after_a_text() -> None:
    """
    Test that a text ends by its length in bytes, so the row behind it is not lost.

    **Test steps:**

    * read a page with a text holding a line end, a row's look-alike and characters of several bytes, followed by a row
    * verify both values
    """
    text = "Caf\u00e9 \u2013 one\n9:[1]\nend \U0001f3ae"
    flight = read(f'{text_row("a", text)}b:["after"]\n')

    assert flight.resolve("$a") == text
    assert flight.resolve("$Lb") == ["after"]
    assert flight.resolve("$9") is None


def test_unreadable_parts_cost_only_themselves() -> None:
    """
    Test that a piece, a row or a script that cannot be read leaves the others.

    **Test steps:**

    * read a page with another script, a push that is no string, a module's row, a broken row, a line without an id and
      a last row with no line end
    * verify the readable rows
    """
    good = json.dumps('1:I[7,["x"],"y"]\n2:{broken\nnot a row\n3:[3]\n4:[4]')
    html = (
        "<script>var a = 1;</script><script src='x.js'></script>"
        r'<script>self.__next_f.push([1,"\x"])</script>'
        f"<script>self.__next_f.push([1,{good}])</script>"
    )
    flight = NextFlight.read(BeautifulSoup(html, "html.parser"))

    assert [flight.resolve(f"${row}") for row in "1234"] == [None, None, [3], [4]]


def test_resolve_ends_on_a_loop() -> None:
    """
    Test that a reference leading back to itself gives nothing, and what is no reference is itself.

    **Test steps:**

    * read a page with two rows pointing at each other and one pointing at a value
    * verify what each value resolves to
    """
    flight = read('1:"$2"\n2:"$1"\n3:"$L4"\n4:{"a":1}\n')

    assert flight.resolve("$1") is None
    assert flight.resolve("$3") == {"a": 1}
    assert flight.resolve("plain") == "plain"
    assert flight.resolve("$undefined") == "$undefined"


def test_nodes_are_every_list_and_object_in_order() -> None:
    """
    Test that every list and object of every row is given, an outer one first.

    **Test steps:**

    * read a page with nested values in two rows
    * verify the nodes
    """
    assert list(read('1:{"a":[{"b":1}],"c":{}}\n2:[2]\n').nodes()) == [
        {"a": [{"b": 1}], "c": {}},
        [{"b": 1}],
        {"b": 1},
        {},
        [2],
    ]


def test_texts_follow_references_in_page_order() -> None:
    """
    Test that an element's texts are read as the page shows them, the moved ones in their places.

    **Test steps:**

    * read a page whose element holds a number, a moved element, an undefined text, a price, an empty text and a text
      row
    * verify the texts
    """
    flight = read(
        '1:["$","p",null,{"className":"x","children":[3,". ","$L2","$undefined",null,true,"$$5  off"," ","$3"]}]\n'
        '2:["$","b","k",{"children":"Moved"}]\n' + text_row("3", "Long text")
    )

    assert flight.texts("$1") == ["3", ".", "Moved", "$5 off", "Long text"]


def test_elements_of_a_content_leading_back_to_itself() -> None:
    """
    Test that a content holding itself ends, each element given once.

    **Test steps:**

    * read a page whose element's child holds the element again, and a missing row
    * verify the keys met
    """
    flight = read('1:["$","p","outer",{"children":["$L2","$L9"]}]\n2:["$","b","inner",{"children":"$L1"}]\n')

    assert [flight.key(element) for element in flight.elements("$L1")] == ["outer", "inner"]


def test_key_and_props_of_what_is_no_element() -> None:
    """
    Test that a value that is no element has neither a key nor props.

    **Test steps:**

    * ask for the key and the props of an element, one without either, and values that are none
    * verify the answers
    """
    assert (NextFlight.key(["$", "p", "k", {"a": 1}]), NextFlight.props(["$", "p", "k", {"a": 1}])) == ("k", {"a": 1})
    for value in (["$", "p", None, None], ["$", "p"], ["x", "p", "k", {}], {}, None):
        assert NextFlight.key(value) is None
        assert not NextFlight.props(value)


# endregion
