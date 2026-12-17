"""The path editor widget: the resource's current name over a collapsible list of clickable
rename-suggestion labels ([[plugins#field-toolkit]]).

The expand/collapse control is deliberately *not* part of this widget -- the form places one in its
own "misc" grid column (see `FieldsForm`/`PathField`); this widget only exposes :attr:`expanded`.
"""

import html
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final, override

from borco_pyside.core import SimpleProperty
from PySide6.QtCore import QEvent, QObject, QPoint, Signal
from PySide6.QtWidgets import QFrame, QVBoxLayout, QWidget
from rehuco_core import sanitize_name

from .location_line import LocationLine
from .marked_label import MarkedLabel
from .place_marker import NO_MARKERS, PLACE_MARKER_ICONS, PLACE_MARKER_TOOLTIPS, PlaceMarker
from .task_state_button import TaskBadge


@dataclass(frozen=True, slots=True)
class DestinationRow:  # pylint: disable=too-many-instance-attributes
    """A place a root's layout gives the record, as the path row shows it under the names (#579, #339).

    :param text: what the row reads -- the root's name and the place under it.
    :param here: whether the record already sits there; shown disabled and plain, as the current name is.
    :param occupied: whether something else already sits there; shown disabled with the blocked marker, as an
        occupied name is.
    :param rendered: the path the layout renders, relative to the root; empty for the root itself (#639).
    :param full_path: the place on disk: the root's folder on this machine joined with ``rendered``.
    :param template: the path template that rendered it; empty when none did. With the two above, the row's tooltip.
    :param markers: what moving the record there involves (#649), drawn as icons after the text; a row that is here,
        occupied or blocked shows none of them.
    :param blocked: why nothing may be put there, shown as an occupied row is, with this for its reason (#681); empty
        when something may.
    :param task: the record's move whose place this is, for the button beside the row (#741); such a row stays shown
        while the editor is collapsed.
    :param target: whether that move is taking the record here: shown disabled, its markers kept.
    :param note: a line the tooltip ends with, under the markers'; empty for none.
    """

    text: str
    here: bool = False
    occupied: bool = False
    rendered: str = ""
    full_path: str = ""
    template: str = ""
    markers: PlaceMarker = NO_MARKERS
    blocked: str = ""
    task: TaskBadge | None = None
    target: bool = False
    note: str = ""


class PathEditor(QWidget):  # pylint: disable=too-many-instance-attributes
    """Edits a resource's name by picking a rename suggestion ([[plugins#field-toolkit]],
    [[field-schema#field-mapping]]). No free-text entry: the current name over a collapsible vertical
    list of clickable suggestion labels.

    :attr:`expanded` shows/hides the suggestions panel; the expand control itself lives in the form's
    misc column, not here. :meth:`set_current_name` and :meth:`set_suggestions` are slots so the owner
    can keep them live as the underlying fields change (e.g. editing ``authors`` re-renders the
    suggestions). Each suggestion is transliterated to ASCII and sanitized into a valid
    filesystem name (``pathvalidate``); one that reduces to nothing is dropped, one equal to the
    current name renders disabled (a rename to it is a no-op). When the current name matches **none**
    of the suggestions it is drawn in the warning color, since it isn't one of the canonical names --
    unless the resource may not be renamed at all (:meth:`set_renamable`, #641), when no suggestion is
    shown and no name is the wrong one.
    Clicking a live suggestion emits :attr:`suggestion_selected` with its sanitized name -- this
    widget never touches the filesystem itself.

    A suggestion something already occupies renders **disabled, with a trailing blocked icon**
    (:attr:`PlaceMarker.BLOCKED`, #162, #649), so a rename that could only fail is never offered as a
    click. Which names those are is not this widget's to
    know -- it holds no path and reads no directory -- so it *asks*, through the
    :meth:`set_conflict_check` predicate its owner supplies: the toolkit's standing rule that a field
    decides *that* it needs something, never how the answer is obtained ([[plugins#field-toolkit]]).
    With no predicate set, nothing is unavailable, which is what keeps the widget usable on its own.

    **The roots' places** (#579, #339), :meth:`set_destinations`, are more rows under a separator: where each root's
    layout puts the record. Clicking one emits :attr:`destination_selected` with its index; each is disabled the same
    two ways a name is. **The place a move is taking the record to** (#741) is disabled too, its markers kept, and stays
    shown while the editor is collapsed; :attr:`task_badge` and :attr:`task_row_center` tell the form's middle column
    which task to show beside it, and where.

    :param open_hint: tooltip hint of the current name, which is the link revealing the resource.
    :param parent: optional Qt parent.
    """

    suggestion_selected = Signal(str)
    destination_selected = Signal(int)
    """A root's place (:meth:`set_destinations`) was clicked, by its index; the owner moves the record there (#579,
    #339)."""
    open_requested = Signal()
    """The current name, drawn as a link, was clicked (#621); the owner reveals the resource."""
    task_row_changed = Signal()
    """:attr:`task_badge` or :attr:`task_row_center` may have changed (#741)."""
    expanded_changed = Signal(bool)
    expanded = SimpleProperty(False)
    """Whether the suggestions panel is open; ``set_expanded`` is the slot-usable setter (the owner
    restores it per ``.rehu`` from persisted session state, and the misc-column toggle drives it)."""

    def __init__(self, open_hint: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.__current_name = ""
        self.__suggestions: list[str] = []
        self.__renamable = True
        self.__suggestion_labels: dict[str, MarkedLabel] = {}
        self.__conflicts: Callable[[str], bool] | None = None
        """Answers whether a candidate name is already taken, supplied by the owner
        (:meth:`set_conflict_check`); ``None`` until one is, so every name reads as available."""
        self.__taken: Final[dict[str, bool]] = {}
        """Whether each candidate is taken, as asked since the suggestions were last set."""
        self.__blocked = ""

        self.__name_line: Final = LocationLine(hint=open_hint)
        self.__name_line.open_requested.connect(self.open_requested)

        self.__destinations: tuple[DestinationRow, ...] = ()
        self.__destination_labels: list[MarkedLabel] = []

        self.__suggestions_widget: Final = QWidget()
        panel_layout = QVBoxLayout(self.__suggestions_widget)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        self.__names_widget: Final = QWidget()
        self.__suggestions_layout: Final = QVBoxLayout(self.__names_widget)
        self.__suggestions_layout.setContentsMargins(0, 0, 0, 0)
        self.__separator: Final = QFrame()
        self.__separator.setFrameShape(QFrame.Shape.HLine)
        self.__separator.setFrameShadow(QFrame.Shadow.Sunken)
        self.__places_widget: Final = QWidget()
        self.__destinations_layout: Final = QVBoxLayout(self.__places_widget)
        self.__destinations_layout.setContentsMargins(0, 0, 0, 0)
        panel_layout.addWidget(self.__names_widget)
        panel_layout.addWidget(self.__separator)
        panel_layout.addWidget(self.__places_widget)
        # a row moves in the editor when any box around it does, and Qt tells only the box
        for box in (self.__suggestions_widget, self.__places_widget):
            box.installEventFilter(self)
        self.__render_destinations()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.__name_line)
        layout.addWidget(self.__suggestions_widget)

        self.expanded_changed.connect(self.__on_expanded_changed)
        self.__on_expanded_changed(self.expanded)

    @property
    def header_height(self) -> int:
        """The current-name line's natural height, stable regardless of :attr:`expanded`
        (`HeaderPinned` contract, [[plugins#field-toolkit]])."""
        return self.__name_line.sizeHint().height()

    @property
    def task_badge(self) -> TaskBadge | None:
        """The record's move, as the button beside its row shows it; ``None`` while it has none (#741)."""
        row = self.__task_row()
        return None if row is None else self.__destinations[row].task

    @property
    def task_row_center(self) -> int | None:
        """The vertical center of the row of :attr:`task_badge`, in this widget; ``None`` while there is none."""
        row = self.__task_row()
        if row is None:
            return None
        label = self.__destination_labels[row]
        return label.mapTo(self, QPoint(0, label.height() // 2)).y()

    def __task_row(self) -> int | None:
        """Which place is the record's move's."""
        return next((index for index, row in enumerate(self.__destinations) if row.task is not None), None)

    @override
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802  (Qt API name)
        """Say the task's row may be elsewhere when it, or a box around it, is moved or resized.

        :param watched: the row, or the box.
        :param event: what happened to it.
        :returns: whether the event is consumed -- never.
        """
        if event.type() in (QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show) and self.__task_row() is not None:
            self.task_row_changed.emit()
        return super().eventFilter(watched, event)

    def set_current_name(self, name: str) -> None:
        """Set the resource's current name and re-render.

        :param name: the current file/folder name.
        """
        self.__current_name = name
        self.__render()

    def set_renamable(self, renamable: bool) -> None:
        """Say whether the resource may be renamed at all (#641): one that may not shows no suggestion, whatever
        :meth:`set_suggestions` is handed, and its current name is never drawn as the wrong one.

        :param renamable: whether a suggestion may be offered.
        """
        self.__renamable = renamable
        self.__render()

    def set_blocked(self, reason: str) -> None:
        """Say why no suggestion may be chosen (#681): each is shown as a taken one is, with this for its tooltip.

        :param reason: the reason; empty when they may be.
        """
        self.__blocked = reason
        self.__render()

    def set_openable(self, openable: bool) -> None:
        """Draw the current name as a link only while there is a path to reveal.

        :param openable: whether the resource has a path yet.
        """
        self.__name_line.set_openable(openable)

    def set_path(self, path: str) -> None:
        """Name the full location the current name's *Copy path* copies (#760).

        :param path: the location, in the system's separators; empty for none.
        """
        self.__name_line.set_path(path)

    def set_conflict_check(self, conflicts: Callable[[str], bool] | None) -> None:
        """Supply the predicate deciding whether a candidate name is already taken (#162).

        Asked once for every suggestion each time the suggestions are set, so it must be cheap: the owner is
        expected to hand over something that answers with a few existence checks rather than a directory sweep (see
        :meth:`~rehuco_agent.documents.rehu_document_model.RehuDocumentModel.rename_conflicts`).

        :param conflicts: called with a sanitized candidate name, returning whether something already
            occupies it; ``None`` to treat every name as available.
        """
        self.__conflicts = conflicts
        self.__taken.clear()
        self.__render()

    def set_suggestions(self, raw_suggestions: Sequence[str]) -> None:
        """Set the raw candidate names, sanitizing them and rebuilding the list when they change.

        :param raw_suggestions: the caller-formatted candidate strings (unsanitized).
        """
        self.__taken.clear()
        sanitized = self.__sanitize_all(raw_suggestions)
        if sanitized != self.__suggestions:
            self.__suggestions = sanitized
            self.__rebuild()
        self.__render()

    def set_destinations(self, rows: Sequence[DestinationRow]) -> None:
        """Show the roots' places under the names, or hide them and their separator when there are none (#579, #339).

        :param rows: the places, in the order to show them.
        """
        rows = tuple(rows)
        if len(rows) != len(self.__destinations):
            self.__rebuild_destinations(len(rows))
        self.__destinations = rows
        self.__render()

    def save_state(self) -> bytes:
        """Encode the expand state for per-``.rehu`` session persistence
        (:class:`~rehuco_agent.fields.field.StatefulWidget`).

        :returns: a one-byte blob restorable by :meth:`restore_state`.
        """
        return b"\x01" if self.expanded else b"\x00"

    def restore_state(self, state: bytes) -> None:
        """Restore the expand state produced by :meth:`save_state`.

        :param state: the blob to restore from; anything but a leading ``0x01`` reads as collapsed.
        """
        self.expanded = state[:1] == b"\x01"

    def __on_expanded_changed(self, value: bool) -> None:
        """Show or hide the suggestions panel to match :attr:`expanded`.

        :param value: the new expand state.
        """
        del value
        self.__show_rows()

    def __show_rows(self) -> None:
        """Show every name and place while expanded, and only the place of the record's move while collapsed (#741)."""
        task_row = self.__task_row()
        self.__names_widget.setVisible(self.expanded)
        self.__separator.setVisible(self.expanded and bool(self.__destinations))
        for index, label in enumerate(self.__destination_labels):
            label.setVisible(self.expanded or index == task_row)
        self.__suggestions_widget.setVisible(self.expanded or task_row is not None)

    def __rebuild(self) -> None:
        """Recreate one clickable label per current sanitized suggestion, replacing the old set."""
        for label in self.__suggestion_labels.values():
            self.__suggestions_layout.removeWidget(label)
            label.deleteLater()
        self.__suggestion_labels.clear()
        for name in self.__suggestions:
            label = MarkedLabel()
            label.linkActivated.connect(lambda _href, name=name: self.suggestion_selected.emit(name))
            self.__suggestions_layout.addWidget(label)
            self.__suggestion_labels[name] = label  # pylint: disable=unsupported-assignment-operation

    def __render(self) -> None:
        """Refresh the current-name label (warning-colored when unmatched) and each suggestion's state.

        Three states per suggestion, in precedence order: the **current name** (disabled, plain -- a
        rename to it is a no-op, not a problem), a name something already **occupies** (disabled, and
        marked blocked, #162), and otherwise a live link. The current name wins
        over the disabled state, since a resource always "occupies" its own name and saying so would
        flag every document as a conflict with itself -- which is also why the conflict check is skipped
        entirely for it rather than merely overridden: no reason to ask about a name whose answer cannot
        matter.

        The marker is an icon after the text (:class:`MarkedLabel`), so ``name`` stays the dict key and the value
        :attr:`suggestion_selected` would carry, and the marker never leaks into what a rename renames to.
        """
        self.__name_line.set_location(self.__current_name)
        unmatched = bool(self.__current_name) and self.__current_name not in self.__suggestions
        self.__name_line.set_warning(self.__renamable and unmatched)
        for name, label in self.__suggestion_labels.items():
            label.setVisible(self.__renamable)
            is_current = name == self.__current_name
            unavailable = not is_current and (bool(self.__blocked) or self.__is_taken(name))
            label.setEnabled(not is_current and not unavailable)
            label.set_text(
                name,
                href="" if is_current or unavailable else "#",
                tooltip="" if is_current else html.escape(self.__blocked),
                icons=self.__icons_of(PlaceMarker.BLOCKED if unavailable else NO_MARKERS),
            )
        self.__render_destinations()

    def __is_taken(self, name: str) -> bool:
        """Whether a candidate name is already taken, asked once per :meth:`set_suggestions`: a refresh renders several
        times, and the answer is read off the disk.

        :param name: the name.
        :returns: whether something already occupies it.
        """
        if name not in self.__taken:
            # pylint: disable-next=unsupported-assignment-operation
            self.__taken[name] = self.__conflicts is not None and self.__conflicts(name)
        return self.__taken[name]

    def __rebuild_destinations(self, count: int) -> None:
        """Recreate one clickable label per place, replacing the old set.

        :param count: how many places there are.
        """
        for label in self.__destination_labels:
            self.__destinations_layout.removeWidget(label)
            label.deleteLater()
        self.__destination_labels = []
        for index in range(count):
            label = MarkedLabel()
            label.linkActivated.connect(lambda _href, index=index: self.destination_selected.emit(index))
            label.installEventFilter(self)
            self.__destinations_layout.addWidget(label)
            self.__destination_labels.append(label)

    def __render_destinations(self) -> None:
        """Show each place by the same three states as a name: already there, occupied, or a live link -- and the place
        a move is taking the record to (#741), disabled with its markers kept.
        """
        for row, label in zip(self.__destinations, self.__destination_labels, strict=True):
            unavailable = not (row.here or row.target) and (row.occupied or bool(row.blocked))
            live = not (row.here or row.target or unavailable)
            label.setEnabled(live)
            markers = NO_MARKERS if row.here else PlaceMarker.BLOCKED if unavailable else row.markers
            label.set_text(
                row.text,
                href="#" if live else "",
                tooltip=self.__destination_tooltip(row, markers),
                icons=self.__icons_of(markers),
            )
        self.__show_rows()
        self.task_row_changed.emit()

    @staticmethod
    def __icons_of(markers: PlaceMarker) -> list[str]:
        """The icons that draw ``markers``, in the order the enum defines them.

        :param markers: the markers to draw.
        :returns: their resource paths.
        """
        return [PLACE_MARKER_ICONS[marker] for marker in markers]

    @staticmethod
    def __destination_tooltip(row: DestinationRow, markers: PlaceMarker) -> str:
        """The tooltip of a place (#639): the rendered path, then grayed the full path and the template used, then
        a line for each marker shown (#649).

        :param row: the place.
        :param markers: the markers the row is drawn with.
        :returns: rich text; empty when the row carries nothing to say.
        """
        lines = [html.escape(row.rendered)] if row.rendered else []
        # the role, not its color: Qt resolves it each time the tooltip is shown, so a theme switch can never leave
        # the light gray behind on a dark tooltip (#665)
        lines += [
            f'<span style="color:palette(placeholder-text); font-size:small;">{html.escape(text)}</span>'
            for text in (row.full_path, row.template)
            if text
        ]
        lines += [
            html.escape(row.blocked if row.blocked and marker is PlaceMarker.BLOCKED else PLACE_MARKER_TOOLTIPS[marker])
            for marker in markers
        ]
        lines += [html.escape(row.note)] if row.note else []
        # no wrapping: a path is read whole, and the tooltip grows to the widest line. A block's white-space does it;
        # <nobr> only keeps spaces whole, so Qt still breaks after a drive's colon (QTBUG-1135)
        return "".join(f'<div style="white-space:pre">{line}</div>' for line in lines)

    @staticmethod
    def __sanitize_all(raw_suggestions: Sequence[str]) -> list[str]:
        """Transliterate and filesystem-sanitize every candidate, dropping duplicates and empties.

        :param raw_suggestions: the caller-formatted candidate strings.
        :returns: the sanitized, deduplicated, order-preserved names.
        """
        sanitized = (PathEditor.sanitize(raw) for raw in raw_suggestions)
        return list(dict.fromkeys(name for name in sanitized if name is not None))

    @staticmethod
    def sanitize(raw: str) -> str | None:
        """Transliterate ``raw`` to ASCII and sanitize it into a valid filesystem name.

        Public so a caller previewing what a candidate *would* render as -- the Locations settings
        page's Try-it frame (#322) -- can share this exact step rather than a second copy of it.

        :param raw: a caller-formatted suggestion string (may hold unicode/invalid characters).
        :returns: the sanitized name, or ``None`` if nothing valid survives.
        """
        return sanitize_name(raw)
