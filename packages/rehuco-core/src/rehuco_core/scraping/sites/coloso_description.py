"""The description of a Coloso class page (#750), read from its main column once its streamed sections are in place.

The column is a run of the site's composer blocks, ``section.fc-block.fc-layout-<code>``, followed on a newer class
by sections the page renders itself (the instructor, the interview, what the class teaches, the curriculum, the
tools). Coloso uses headings badly: a section's title is a small label over a big headline, both styled text, and
the same kind of title is set in a heading's size on one page and in body text on another. So the description is
rebuilt by structure, never by a title's wording, since a class is served in the language its address names:

* a composer **title block** (codes 101 to 104) starts a ``##`` section, its label and headline joined by a colon.
  An older block sets both in one text, a line break between them; set in body size, its first line is the heading
  and the rest its text, or only a subtitle when it is the column's last block, which heads the recommended classes
  the page renders itself. A title in the small heading size (*Part 1.*) is a ``###`` inside the section, unless a
  tab's anchor (899) comes just before it; one that is only a footnote starting with ``*`` (*These images are an
  example...*) is left out; the questions after an interview block (103) are ``###``;
* a sub-title block (002) is a ``###``; a block of **cards** is a list of their captions, or a heading per card over
  its text, or, for the lessons of a curriculum (214), a heading per lesson with its points under it;
* the page's own sections are read by their type style: a small label joins the heading after it, a headline is a
  ``##``, a profile's name (``h4``) too, and a title a ``###``; the curriculum list is read by its BEM classes, a
  ``###`` per section and a ``####`` per lesson;
* a heading with no text under it before the next one at its level is left out, a subtitle not counting: that is how
  the portfolio's image and video grids and the recommended classes' heading go, with the embedded videos (301,
  302), the pictures (201) and the promotion (909) never read; the page's own review and recommendation sections are
  skipped;
* a video block with a chapter's text (307) right after a 101 title block is the **class preview**, a video list
  (302) right after one the **portfolio**, whose grids may be captioned, and a reviews banner (403) marks the
  **students' reviews**: each of these sections is left out from its heading to the next ``##``.

Pictures, videos and buttons are taken out before any text is read, and links made absolute.
"""

import re
from typing import Final
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from bs4.element import Tag

from ..html_markdown import HtmlMarkdown

LAYOUT: Final = re.compile(r"^fc-layout-(\d+)$")
"""A composer block's layout class, capturing its code."""

TITLE_LAYOUTS: Final = frozenset({"101", "102", "103", "104"})
"""The composer's title blocks: a label, a headline and, for some, the text under them."""

INTERVIEW: Final = "103"
"""The title block opening an interview, whose questions are the title blocks after it."""

QUESTION: Final = "102"
"""The title block an interview's question is set in."""

TAB: Final = "899"
"""A tab's anchor, where a part of the page begins: the title after it opens a section."""

SUB_TITLE: Final = "002"
"""A sub-title inside a section (*Class Material Details*, a curriculum's *SECTION 01*)."""

PREVIEW: Final = "307"
"""A video beside a chapter's text: the class preview, when a title block heads it."""

VIDEO_LIST: Final = "302"
"""A list of embedded videos: the instructor's portfolio, when a title block heads it; else nothing to read."""

LESSONS: Final = "214"
"""A curriculum's lesson cards, a title and its points each."""

REVIEWS: Final = "403"
"""The banner of the students' or influencers' reviews, which the section it is in holds."""

SKIPPED_LAYOUTS: Final = frozenset({"001", "003", "899", "201", "301", "302", "909"})
"""Spacers (001, 003), tab anchors (899), a linked picture (201), embedded videos (301, 302) and the promotion (909):
nothing of the class's to read."""

NOT_TEXT: Final = "img, picture, video, iframe, svg, button, template, a.btn, .container-color"
"""What a block holds that is not its text; a video's fallback line among it."""

HIDDEN: Final = ".invisible, .sr-only, .a11y, .catalog-curriculum__notice"
"""What the page's own sections hold that is not shown, or not the class's: a measuring copy of a text, the tab
anchors, the notice that dates may change."""

SKIPPED_SECTIONS: Final = '[data-testid="intl.product.review.section"], .catalog-curation'
"""The page's own sections left out: the reviews and the recommended classes."""

LABEL: Final = ".container__text-sub-content"
"""A title block's small label."""

TEXTS: Final = ".container__text-content"
"""A title block's headline and its text, in order."""

BODY_SIZE: Final = "fc-content-text"
"""The composer's body text style, which a footnote or a title's text is set in."""

SMALL_HEADING: Final = "fc-h5-text"
"""The composer's small heading style, in which a title block is a sub-title."""

CARDS: Final = ".carousel__card, .container__card, .fc-card, .card, .fc-cards__card"
"""A composer block's cards, of every layout seen."""

CARD_TITLE: Final = ".card__text1, .card__title, .container__card-title, .fc-card__text > h3"
"""A card's own title."""

HEADINGS: Final = ["h1", "h2", "h3", "h4", "h5", "h6"]
"""Heading tags inside a block's text, read as bold lines: the description's headings are the section's own."""

TYPE_STYLE: Final = re.compile(r"^typo-([a-z]+)")
"""The type style of a text in the page's own sections, capturing its kind."""

STYLED: Final = '[class*="typo-"], h4, ul.catalog-curriculum__list'
"""The texts of the page's own sections, and the curriculum's list."""

POINT: Final = re.compile(r"^[-•]\s*")
"""A line of a lesson's text that is one of its points."""

NUMBERED: Final = re.compile(r"^\d+[.)] ")
"""A line of a lesson's text that is a numbered item."""

LEADING_SPACE: Final = re.compile(r"^ (?=\S)", re.MULTILINE)
"""The one space a line starts with after a line break in the page's text, which indents nothing in Markdown."""

DEEPEST: Final = 4
"""The deepest heading the description has."""

TEXT: Final = 0
"""The level an entry of text has, where a heading's is its own."""

SUBTITLE: Final = -1
"""The level of a heading's subtitle: shown under it, but keeping no heading that has nothing else."""


class ColosoDescription:  # pylint: disable=too-few-public-methods,too-many-instance-attributes
    """Reads a class page's main column into the description's Markdown.

    It keeps the description as a list of entries, a heading's level and text or a text's Markdown, and leaves out a
    heading with no text under it when it renders them.
    """

    def __init__(self, referrer: str) -> None:
        """
        :param referrer: the page's URL, which a relative link is resolved against.
        """
        self.__referrer = referrer
        self.__entries: list[tuple[int, str]] = []
        self.__level = 0
        self.__section_layout = ""
        self.__interview = False
        self.__dropping = False
        self.__captions_at = -1
        self.__section_at = -1
        self.__last_block: Tag | None = None

    def read(self, column: Tag) -> str | None:
        """The description of a page's main column.

        :param column: the column, its streamed sections in place; it is rewritten.
        :returns: the Markdown, or `None` when the column has no text to give.
        """
        blocks = column.select("section.fc-block")
        self.__last_block = blocks[-1] if blocks else None
        self.__read_children(column)
        return self.__render()

    def __read_children(self, parent: Tag) -> None:
        """Read the composer blocks and the page's own sections inside ``parent``, in order.

        :param parent: the column, or a wrapper inside it.
        """
        for child in parent.find_all(True, recursive=False):
            layout = next((match[1] for name in child.get("class") or [] if (match := LAYOUT.match(name))), None)
            if layout is not None:
                self.__read_block(child, layout)
            elif child.name == "section":
                self.__read_section(child)
            else:
                self.__read_children(child)

    @staticmethod
    def __fold(value: object) -> str:
        """A text with its runs of spaces, non-breaking ones included, folded to one.

        :param value: a node, or `None`.
        :returns: the text, empty for anything else.
        """
        return " ".join(value.get_text(" ").split()) if isinstance(value, Tag) else ""

    def __heading(self, level: int, text: str, *, nests: bool = True) -> None:
        """Add a heading; a ``##`` one ends the leaving out of a class preview.

        :param level: its level, 2 or deeper.
        :param text: its text.
        :param nests: whether a card's heading after it goes one level deeper; a question's, or a card's own, does
            not.
        """
        if text:
            self.__entries.append((level, text))
            if nests:
                self.__level = level
            if level == 2:
                self.__dropping = False
                self.__section_at = len(self.__entries) - 1

    def __text(self, markdown: str, *, content: bool = True) -> None:
        """Add a text, unless a class preview is being left out.

        :param markdown: the text, as Markdown; an empty one adds nothing.
        :param content: whether the text keeps its heading; a subtitle, shown only under a heading kept for other
            text, does not.
        """
        if markdown and not self.__dropping:
            self.__entries.append((TEXT if content else SUBTITLE, markdown))

    def __markdown(self, node: Tag, *, line_breaks: bool = False) -> str:
        """A node's text as Markdown: links made absolute, a link left empty dropped, a heading tag a bold line.

        :param node: the node to convert; it is rewritten in place.
        :param line_breaks: whether the node's line breaks are shown, as the page's own sections show them.
        :returns: the Markdown.
        """
        for link in node.select("a[href]"):
            if self.__fold(link):
                link["href"] = urljoin(self.__referrer, str(link["href"]))
            else:
                link.decompose()
        for heading in node.find_all(HEADINGS):
            for line_break in heading.find_all("br"):
                line_break.replace_with(" ")
            heading.name = "strong"
            heading.wrap(BeautifulSoup("", "html.parser").new_tag("p"))
        html = node.decode_contents()
        markdown = HtmlMarkdown.convert(html.replace("\n", "<br>") if line_breaks else html)
        return LEADING_SPACE.sub("", markdown)

    # region The composer's blocks

    def __read_block(self, block: Tag, layout: str) -> None:
        """Read one composer block.

        :param block: the block.
        :param layout: its layout code.
        """
        if layout == TAB:
            self.__level = 0  # the next title opens a section, whatever its size
        if layout in SKIPPED_LAYOUTS:
            if layout == VIDEO_LIST and self.__is_fresh_title():
                self.__drop_section()  # the portfolio, its captioned grids too
            return
        for node in block.select(NOT_TEXT):
            node.decompose()
        if layout in TITLE_LAYOUTS:
            self.__read_title(block, layout)
        elif layout == SUB_TITLE:
            self.__heading(3 if self.__level else 2, self.__fold(block))
        elif layout == REVIEWS or (layout == PREVIEW and self.__is_fresh_title()):
            self.__drop_section()
        elif not self.__dropping:
            self.__read_content(block, layout)

    def __is_fresh_title(self) -> bool:
        """Whether the last entry is the ``##`` heading of a section a 101 title block opened.

        :returns: whether a video block after it is the class preview, or a video list the portfolio.
        """
        return bool(self.__entries) and self.__entries[-1][0] == 2 and self.__section_layout == "101"

    def __drop_section(self) -> None:
        """Leave out the current section from its heading on, and every block after it until the next ``##``
        heading."""
        if self.__section_at >= 0:
            del self.__entries[self.__section_at :]
            self.__section_at = -1
        self.__dropping = True

    def __read_title(self, block: Tag, layout: str) -> None:
        """Read a title block: a heading, or a sub-title, a notice, a footnote left out, or an interview's question.

        :param block: the block.
        :param layout: its layout code, one of :data:`TITLE_LAYOUTS`.
        """
        label = block.select_one(LABEL)
        texts = [text for text in block.select(TEXTS) if self.__fold(text)]
        if not texts:
            if label is not None and SMALL_HEADING in (label.get("class") or []) and self.__level:
                self.__heading(3, self.__fold(label))
                self.__dropping = False
            elif label is not None:
                self.__text(self.__markdown(label))
            return
        first = texts[0]
        styles: list[str] = list(first.get("class") or [])
        if label is None and len(texts) == 1 and BODY_SIZE in styles and self.__fold(first).startswith("*"):
            return
        question = layout == QUESTION and self.__interview
        title, lead, subtitle = self.__split_title(label, first, question=question)
        if question:
            self.__heading(3, title, nests=False)
        elif layout == "101" and label is None and SMALL_HEADING in styles and self.__level:
            self.__heading(3, title)
            self.__dropping = False
        else:
            self.__heading(2, title)
            self.__section_layout = layout
            self.__interview = layout == INTERVIEW
        # the last block heads what the page renders itself, the recommended classes, which leave it a tagline only
        self.__text(lead, content=not (subtitle and block is self.__last_block))
        for text in texts[1:]:
            self.__text(self.__markdown(text))

    def __split_title(self, label: Tag | None, first: Tag, *, question: bool) -> tuple[str, str, bool]:
        """A title block's heading and the start of its text.

        The heading is the label and the headline joined by a colon. A first text set in body size is no headline
        but the text under the label; without a label, its first line is the heading, or for an interview's question
        its first two (*Question.01* and the question), and the lines after it its text, a subtitle when the block is
        the column's last. An older block sets its label and headline in one text, a line break between them.

        :param label: the block's label, if it has one.
        :param first: the block's first text.
        :param question: whether the block is an interview's question.
        :returns: the heading, the Markdown of the text it leaves, and whether that text is a subtitle if the block
            is the column's last, keeping no section that has nothing else.
        """
        body_size = BODY_SIZE in (first.get("class") or [])
        if self.__fold(label):
            if body_size:
                return self.__fold(label), self.__markdown(first), False
            return f"{self.__fold(label)}: {self.__fold(first)}", "", False
        runs = self.__runs(first)
        count = len(runs) if not body_size else 2 if question else 1
        title = ": ".join(self.__fold(run) for run in runs[:count])
        return title, "\n\n".join(self.__markdown(run) for run in runs[count:]), not question

    @classmethod
    def __runs(cls, text: Tag) -> list[BeautifulSoup]:
        """A text's runs between the line breaks among its own children, as an older title block separates its label
        from its headline; a line break inside a child is a wrapped line, not one of these.

        :param text: the text.
        :returns: the runs that hold text, in order, each parsed on its own.
        """
        runs: list[str] = [""]
        for child in text.children:
            if isinstance(child, Tag) and child.name == "br":
                runs.append("")
            else:
                runs[-1] += str(child)
        parsed = [BeautifulSoup(run, "html.parser") for run in runs]
        return [run for run in parsed if cls.__fold(run)]

    def __read_content(self, block: Tag, layout: str) -> None:
        """Read a content block: its cards, or its text.

        :param block: the block.
        :param layout: its layout code.
        """
        found = block.select(CARDS)
        within = {id(card) for card in found}
        cards = [card for card in found if not any(id(parent) in within for parent in card.parents)]
        if not cards:
            self.__text(self.__markdown(block))
            return
        read: list[tuple[str, Tag]] = []
        for card in cards:
            title = card.select_one(CARD_TITLE)
            name = self.__fold(title)
            if title is not None:
                title.decompose()
            if name or self.__fold(card):
                read.append((name, card))
        if all(not self.__fold(card) for _, card in read):
            self.__captions([name for name, _ in read])
            return
        for name, card in read:
            if layout == LESSONS and name:
                self.__text(self.__lesson(name, self.__lines(card), self.__card_level()))
                continue
            if name:
                self.__heading(self.__card_level(), name, nests=False)
            self.__text(self.__markdown(card))

    def __card_level(self) -> int:
        """The level of a card's heading, a lesson's included.

        :returns: one level below the current heading, at most :data:`DEEPEST`, or ``2`` before any heading.
        """
        return min(self.__level + 1, DEEPEST) if self.__level else 2

    def __captions(self, names: list[str]) -> None:
        """Add a list of captions, onto the list just before it when nothing came between: the site splits one list
        over several grids.

        :param names: the captions.
        """
        if not names or self.__dropping:
            return
        items = "\n".join(f"* {name}" for name in names)
        if self.__entries and self.__captions_at == len(self.__entries) - 1:
            self.__entries[-1] = (0, f"{self.__entries[-1][1]}\n{items}")
        else:
            self.__text(items)
            self.__captions_at = len(self.__entries) - 1

    @staticmethod
    def __lines(card: Tag) -> list[str]:
        """A lesson card's text, a line per line break; an item the site marks as a bullet is a point.

        :param card: the card, its title taken out.
        :returns: the lines, a point's starting with ``-``.
        """
        for line_break in card.find_all("br"):
            line_break.replace_with("\n")
        items = card.select("li") or [card]
        lines: list[str] = []
        for item in items:
            bullet = any(name.endswith("--bullet") for name in item.get("class") or [])
            for index, line in enumerate(item.get_text().splitlines()):
                if line.strip():
                    lines.append(f"- {line.strip()}" if bullet and index == 0 else line.strip())
        return lines

    # endregion

    # region The page's own sections

    def __read_section(self, section: Tag) -> None:
        """Read one of the page's own sections by the type style of its texts.

        :param section: the section.
        """
        if section.css.match(SKIPPED_SECTIONS) or section.select_one(SKIPPED_SECTIONS) is not None:
            return
        for node in section.select(f"{NOT_TEXT}, {HIDDEN}"):
            node.decompose()
        self.__dropping = False
        self.__interview = False
        opened = False
        label = ""
        for element in self.__styled(section):
            text = self.__fold(element)
            kind = self.__kind(element)
            if kind == "list":
                self.__read_curriculum(element)
            elif not text:
                continue
            elif kind == "label":
                self.__text(label)
                label = text
                continue
            elif kind == "text":
                self.__text(label)
                self.__text(self.__markdown(element, line_breaks=True))
            else:
                level = 2 if kind == "section" or not opened else 3
                self.__heading(level, ": ".join(part for part in (label, text) if part))
                opened = True
            label = ""
        self.__text(label)

    @staticmethod
    def __styled(section: Tag) -> list[Tag]:
        """The styled texts of a section and its curriculum list, each outside the others, in page order.

        :param section: the section.
        :returns: the elements.
        """
        found = section.select(STYLED)
        within = {id(element) for element in found}
        return [element for element in found if not any(id(parent) in within for parent in element.parents)]

    @staticmethod
    def __kind(element: Tag) -> str:
        """What a styled text of the page's own sections is, by its type style.

        :param element: the text, or the curriculum's list.
        :returns: ``list``; ``label``, joining the heading after it; ``section``, a ``##``; ``title``, a ``###`` once
            the section has a heading; or ``text``.
        """
        if element.name == "ul":
            return "list"
        if element.name == "h4":
            return "section"  # a profile's name
        style = next((match[1] for name in element.get("class") or [] if (match := TYPE_STYLE.match(name))), "")
        return {"subtitle": "label", "caption": "label", "headline": "section", "title": "title"}.get(style, "text")

    def __read_curriculum(self, curriculum: Tag) -> None:
        """Read the curriculum's list: a ``###`` per section, a ``####`` per lesson with its points under it.

        :param curriculum: the ``ul.catalog-curriculum__list``.
        """
        for item in curriculum.find_all("li", recursive=False):
            title = item.select_one(".curriculum__title")
            parts = [self.__fold(title.find(name)) for name in ("span", "h6")] if title is not None else []
            self.__heading(3, ": ".join(part for part in parts if part))
            lessons: list[str] = []
            for lesson in item.select(".curriculum__info-desc"):
                name = lesson.find("span")
                lesson_title = self.__fold(name)
                if name is not None:
                    name.extract()
                points = [line.strip() for line in lesson.get_text().splitlines()]
                if lesson_title or any(points):
                    lessons.append(self.__lesson(lesson_title, points, DEEPEST))
            self.__text("\n\n".join(lessons))

    @staticmethod
    def __lesson(name: str, lines: list[str], level: int) -> str:
        """A lesson as a heading, its text under it: its points a list, its numbered lines a numbered list, and
        its other lines kept as lines.

        :param name: the lesson's title; without one, its text is given as plain lines.
        :param lines: the lines of its text.
        :param level: its heading's level. The heading is part of the lesson's text, so a lesson with no other
            text is still shown.
        :returns: the Markdown.
        """
        body: list[str] = []
        for line in (" ".join(line.split()) for line in lines):
            if not line:
                continue
            listed = POINT.match(line) is not None or NUMBERED.match(line) is not None
            if body and not listed and not body[-1].startswith("* ") and NUMBERED.match(body[-1]) is None:
                body[-1] += "  "  # a hard break between two plain lines
            body.append(f"* {POINT.sub('', line)}" if POINT.match(line) else line)
        if not name:
            return "\n".join(body)  # an untitled lesson's text, as plain lines
        title = f"{'#' * level} {name}"
        return "\n\n".join([title, "\n".join(body)]) if body else title

    # endregion

    def __render(self) -> str | None:
        """The entries as Markdown, each heading with no text before the next heading at its level or above left out.

        :returns: the Markdown, or `None` when there is no text.
        """
        parts: list[str] = []
        shown = False
        for index, (level, text) in enumerate(self.__entries):
            if level == TEXT or (level == SUBTITLE and shown):
                parts.append(text)
            elif level > TEXT:
                shown = self.__has_text(index)
                if shown:
                    parts.append(f"{'#' * level} {text}")
        return "\n\n".join(parts) or None

    def __has_text(self, index: int) -> bool:
        """Whether text follows a heading before the next heading at its level or above.

        :param index: the heading's entry.
        :returns: whether the heading is shown.
        """
        level = self.__entries[index][0]
        for later, _ in self.__entries[index + 1 :]:
            if later == TEXT:
                return True
            if TEXT < later <= level:
                return False
        return False
