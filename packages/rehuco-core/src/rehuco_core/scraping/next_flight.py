"""Reads a Next.js page's flight data ([[acquisition-tooling#scraper-protocols]], #775).

A Next.js page of the *app router* kind hands the browser its content as strings, ``self.__next_f.push([1, "..."])``,
which joined make a stream of rows, each ``<hexadecimal id>:<value>``. A value is a JSON one up to the end of its line,
or a text, ``T<hexadecimal length>,<text>``, as long as its length in UTF-8 bytes says and with no line end after it: a
reader splitting the stream on lines loses the row behind each text. A module's row (``I[...]``) and the other tagged
ones are passed over.

An element is ``["$", type, key, props]``, its content the ``children`` of its props, and any value may be moved to a
row of its own, ``"$<id>"`` or ``"$L<id>"`` left in its place. A path into another row (``"$6c:props:children"``) is
not followed.
"""

import json
import re
from collections.abc import Iterator
from typing import Final

from bs4 import BeautifulSoup

FLIGHT_PUSH: Final = re.compile(r"self\.__next_f\.push\(\[1,\s*(\".*\")\s*\]\);?", re.DOTALL)
"""A script handing the browser a piece of the page's flight data, as a JSON string."""

ROW_START: Final = re.compile(rb"([0-9a-f]+):(?:T([0-9a-f]{1,8}),)?")
"""What a row starts with: its id, then, for a text, the text's length in bytes."""

REFERENCE: Final = re.compile(r"\$L?([0-9a-f]+)")
"""A value standing for another row's."""

ELEMENT_MARK: Final = "$"
"""The first item of the list an element is."""

ELEMENT_LENGTH: Final = 4
"""How many items of an element's list are read: the mark, the type, the key and the props."""


class NextFlight:
    """The rows of a page's flight data, and the elements in them.

    :param rows: the value of each row, by its id.
    """

    def __init__(self, rows: dict[str, object]) -> None:
        self.__rows = rows

    @classmethod
    def read(cls, soup: BeautifulSoup) -> NextFlight:
        """Read a page's flight data; a piece or a row that cannot be read costs only itself.

        :param soup: the parsed page.
        :returns: its rows, none for a page without flight data.
        """
        pieces: list[str] = []
        for script in soup.find_all("script"):
            push = FLIGHT_PUSH.fullmatch((script.string or "").strip())
            if push is None:
                continue
            try:
                pieces.append(json.loads(push[1]))
            except ValueError:
                continue
        return cls(cls.__parse("".join(pieces).encode(errors="replace")))

    @staticmethod
    def __parse(data: bytes) -> dict[str, object]:
        """The rows of the joined stream.

        :param data: the stream, in the encoding its texts' lengths count.
        :returns: the JSON and text rows by id.
        """
        rows: dict[str, object] = {}
        position = 0
        while position < len(data):
            start = ROW_START.match(data, position)
            if start is not None and start[2] is not None:
                position = start.end() + int(start[2], 16)
                rows[start[1].decode()] = data[start.end() : position].decode(errors="replace")
                continue
            end = data.find(b"\n", position)
            end = len(data) if end < 0 else end
            if start is not None:
                try:
                    rows[start[1].decode()] = json.loads(data[start.end() : end])
                except ValueError, RecursionError:
                    pass
            position = end + 1
        return rows

    def nodes(self) -> Iterator[object]:
        """Every list and object of every row, an outer one before those in it; no reference is followed.

        :returns: the nodes, in the stream's order.
        """
        pending = list(reversed(self.__rows.values()))
        while pending:
            node = pending.pop()
            if isinstance(node, dict):
                yield node
                pending.extend(reversed(node.values()))
            elif isinstance(node, list):
                yield node
                pending.extend(reversed(node))

    def resolve(self, value: object) -> object:
        """A value, or the row's it stands for.

        :param value: the value as a row holds it.
        :returns: the value; `None` for a reference to a row that is missing or leads back to itself.
        """
        seen: set[str] = set()
        while isinstance(value, str) and (reference := REFERENCE.fullmatch(value)) is not None:
            if reference[1] in seen:
                return None
            seen.add(reference[1])
            value = self.__rows.get(reference[1])
        return value

    @staticmethod
    def key(node: object) -> str | None:
        """An element's key.

        :param node: a value, its reference already followed.
        :returns: the key, or `None` when the value is no element or has none.
        """
        if not isinstance(node, list) or len(node) < ELEMENT_LENGTH or node[0] != ELEMENT_MARK:
            return None
        return node[2] if isinstance(node[2], str) else None

    @staticmethod
    def props(node: object) -> dict[str, object]:
        """An element's props.

        :param node: a value, its reference already followed.
        :returns: the props, empty when the value is no element.
        """
        if not isinstance(node, list) or len(node) < ELEMENT_LENGTH or node[0] != ELEMENT_MARK:
            return {}
        return node[3] if isinstance(node[3], dict) else {}

    def elements(self, content: object) -> Iterator[list[object]]:
        """The elements of a content at any depth, an outer one before those in it, references followed.

        A row met again is passed over, so content leading back to itself ends.

        :param content: an element, a list of them, or a reference to either.
        :returns: the elements, in page order.
        """
        for node in self.__walk(content):
            if isinstance(node, list):
                yield node

    def texts(self, content: object) -> list[str]:
        """The texts of a content at any depth, as the page shows them: a number is one, ``$undefined`` is not.

        :param content: an element, a list of them, or a reference to either.
        :returns: the texts, in page order, their spaces folded and the empty ones left out.
        """
        texts = (" ".join(node.split()) for node in self.__walk(content) if isinstance(node, str))
        return [text for text in texts if text]

    def __walk(self, content: object) -> Iterator[list[object] | str]:
        """The elements and texts of a content, in page order.

        :param content: the content, as :meth:`elements` takes it.
        :returns: each element, then what is in it, and each text.
        """
        seen: set[str] = set()
        pending: list[object] = [content]
        while pending:
            node = pending.pop()
            if isinstance(node, str) and (reference := REFERENCE.fullmatch(node)) is not None:
                if reference[1] in seen:
                    continue
                seen.add(reference[1])
                pending.append(self.__rows.get(reference[1]))
            elif isinstance(node, str):
                if not node.startswith("$"):
                    yield node
                elif node.startswith("$$"):
                    yield node[1:]  # a text's own leading ``$`` is written twice
            elif isinstance(node, int | float) and not isinstance(node, bool):
                yield str(node)
            elif isinstance(node, list) and node and node[0] == ELEMENT_MARK:
                yield node
                pending.append(self.props(node).get("children"))
            elif isinstance(node, list):
                pending.extend(reversed(node))
