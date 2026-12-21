"""The rehu document's field composition: its record field list, its viewer/editor surfaces, and the
builder that assembles them over the shared field toolkit ([[plugins#field-toolkit]]).

Document-specific, deliberately kept out of the reusable ``fields`` toolkit -- the toolkit knows
nothing of *this* document's fields, tabs, or ``level`` choices; only this module (in the
``documents`` layer that owns the view-model and surfaces) does.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Any, Final, NamedTuple

from PySide6.QtCore import QPoint
from rehuco_core import (
    ASSET_KINDS,
    CORE_FIELD_NAMES,
    MAX_STORED_INTEGER,
    TEMPORARY_FOLDER_LEVEL_PROBLEM,
    ContentUnreachableError,
    DurationProbeError,
    JobStatus,
    PluginRegistry,
    RehumoveHolder,
    content_size_on_disk,
    content_videos,
    enumerate_content_images,
    is_directory_scoped_name,
    place_holder,
    total_duration,
)

from ..fields import (
    PROVENANCE_ABANDONED_TYPE,
    PROVENANCE_NEWER_VERSION,
    PROVENANCE_NOT_CURRENT_TYPE,
    PROVENANCE_PLUGIN_ABSENT,
    DescriptionField,
    Field,
    FieldRegistry,
    FieldsForm,
    FieldsTab,
    ImagesField,
    PathField,
    TypeField,
    UnknownField,
)
from ..fields.widgets import DestinationRow, TaskBadge
from ..fields.widgets.place_marker import NO_MARKERS
from ..pool_relay import PoolRelay
from ..settings.description_editor_settings import shared_description_editor_settings
from ..settings.excluded_files_settings import shared_excluded_files_settings
from ..settings.identity_settings import shared_identity_settings
from ..settings.image_viewer_settings import shared_image_viewer_settings
from ..settings.markdown_rendering_settings import shared_markdown_rendering_settings
from ..settings.move_settings import shared_move_settings
from ..settings.record_url_settings import shared_record_url_settings
from ..settings.reference_images_settings import shared_reference_images_settings
from ..settings.videos_settings import shared_videos_settings
from ..tasks import SHOW_TASK_TEXT, TASK_STATE_COLORS, state_text, status_icon, status_key, step_text
from .name_suggestion_model import NameSuggestionModel, RootDestination
from .pending_move import PendingMove
from .record_moves import RecordMoves, plan_move
from .rehu_document_image_organizer import RehuDocumentImageOrganizer
from .rehu_document_model import RehuDocumentModel

TYPE_FIELD_NAME: Final = "resource_type"
"""The special, editor-only `type` field's model name -- the document's resource type, i.e. the key of
its active plugin block ([[plugins#plugin-blocks]], #83)."""

LOCATION_FIELD_NAME: Final = "location"
"""The special `path` field's model name -- the resource's file location ([[field-schema#field-mapping]])."""

CURRENT_COUNT_FIELD_NAME: Final = "current_count"
"""The measured content-image count's model name ([[field-schema#field-mapping]]) -- the one record field
whose editor takes a runtime callback ([[plugins#field-toolkit]], #198), named here so
:func:`build_document_form` can hand it one."""

SIZE_FIELD_NAMES: Final = ("original_size", "current_size")
"""The measured size fields' model names ([[field-schema#field-mapping]]) -- **one** field binding both
(#232), so it takes one runtime measure callback and one press fills both rows' readout. They were two
fields taking the same callback until then (#223), which meant the same walk of the same tree ran twice
for the same answer; they still differ only in *when* the user accepts it
([[field-schema#duration-size]]), which is why the accept stayed per row."""

DURATION_FIELD_NAMES: Final = ("original_duration", "current_duration")
"""The measured duration fields' model names ([[field-schema#field-mapping]]) -- **one** field binding
both (#233), so it takes one runtime measure callback and one press fills both rows' readout. They were
two fields taking the same callback until then (#224), which meant the same reading of the same videos
ran twice for the same answer; they still differ only in *when* the user accepts it
([[field-schema#duration-size]]), which is why the accept stayed per row. ``advertised_duration`` is
deliberately absent: it is the claim the measurement is checked *against*
([[field-schema#duration-size]]), so it stays a plain duration with no measure row."""

LEARNING_PATHS_FIELD_NAME: Final = "learning_paths"
"""The learning-paths field's model name ([[field-schema#learning-path-ownership]]) -- the one record field
whose editor needs to know **who is editing**, plus where the next file-scoped ``ref`` comes from (#235),
named here so :func:`build_document_form` can hand it both."""

URL_FIELD_NAME: Final = "url"
"""The record url's model name ([[field-schema#sources]]) -- the one field drawn on two viewer surfaces
(#620), named here so :func:`build_document_form` can hand it the second surface and its settings."""

IMAGES_FIELD_NAME: Final = "hidden_images"
"""The images field's model name -- the lightbox's curated-out screenshots ([[data-model#image-meanings]])."""

VIEWER_MAIN_TAB: Final = FieldsTab("Main View", ":/icons/document_viewer_main.svg")
"""The document's main viewer surface ([[plugins#field-toolkit]]) -- the default all record fields'
viewers are assigned to by :func:`build_document_form`, plus the type badge, the location, and the
unknown-field / inactive-block fallback rows.

The two tall, scrolling things the single ``Viewer`` surface used to hold alongside them -- the image
strip and the rendered description -- moved to :data:`VIEWER_DESCRIPTION_TAB` (#299), so neither
surface has to compete with the other for height."""

VIEWER_DESCRIPTION_TAB: Final = FieldsTab("Description View", ":/icons/document_viewer_description.svg")
"""The document's description viewer surface (#299): the image strip on top, the rendered Markdown
description taking the rest of the height below it.

The strip leads it for the same reason it led the old single surface -- it is what the description is
about -- and the description fills rather than keeping its natural height, which is what it could not do
while the fallback rows followed it (`DescriptionField.make_viewer`)."""

EDITOR_MAIN_TAB: Final = FieldsTab("Main Editor", ":/icons/document_editor_main.svg")
"""The document's main editor surface ([[plugins#field-toolkit]]); record fields' editors default here."""

EDITOR_DESCRIPTION_TAB: Final = FieldsTab("Description", ":/icons/document_editor_description.svg")
"""The Markdown ``description``'s own editor dock ([[plugins#viewer-editor-both]]), so its editor can be
torn out and maximized while writing prose."""

EDITOR_IMAGES_TAB: Final = FieldsTab("Images", ":/icons/document_editor_images.svg")
"""The lightbox-curation editor's own dock ([[data-model#image-meanings]], #27): the checkable
screenshot list beside its sized preview lives here, on its own tab."""

LEVEL_CHOICES: Final = ("beginner", "intermediate", "advanced", "any")
"""The ``level`` multi-choice field's fixed value set ([[field-schema#field-types]])."""


class FieldSpec(NamedTuple):
    """One :data:`MODEL_AGNOSTIC_FIELD_SPECS` entry: which toolkit type renders a model field, plus any
    extra constructor arguments and its viewer/editor tabs.

    :param type: the field-type selector the registry resolves.
    :param name: the model field name to bind.
    :param kwargs: extra constructor arguments the type needs (e.g. ``multi_choice``'s ``choices``).
    :param viewer_tab: the viewer surface this field's viewer lands on; defaults to
        :data:`VIEWER_MAIN_TAB` (the strip and the description override it to the description view).
    :param editor_tab: the editor surface this field's editor lands on; defaults to
        :data:`EDITOR_MAIN_TAB` (``description`` overrides it to its own dock).
    :param partner_name: a **second** model field this spec's type binds alongside ``name``, for a
        composite spanning a pair (the sizes, #232); ``None`` -- every other spec -- names one field.
        :func:`composed_field_specs` is where a partly-declared pair is narrowed back to one name.
    """

    type: str
    name: str
    # MappingProxyType({}) is a read-only empty mapping. A NamedTuple field default is evaluated once,
    # so a plain ``{}`` would be a single dict shared by every FieldSpec (the mutable-default footgun);
    # the proxy makes that shared default immutable -- a mutation attempt raises rather than leaking
    # across specs. kwargs is only ever read (unpacked as ``**spec.kwargs``), so read-only suffices.
    kwargs: Mapping[str, Any] = MappingProxyType({})
    viewer_tab: FieldsTab = VIEWER_MAIN_TAB
    editor_tab: FieldsTab = EDITOR_MAIN_TAB
    partner_name: str | None = None

    @property
    def names(self) -> tuple[str, ...]:
        """Every model field this spec binds -- one, or two for a pair."""
        return (self.name,) if self.partner_name is None else (self.name, self.partner_name)


MODEL_AGNOSTIC_FIELD_SPECS: Final[tuple[FieldSpec, ...]] = (
    FieldSpec("sources", "sources"),
    FieldSpec("text", "title", {"viewer_only": True}),
    FieldSpec("authors", "authors"),
    FieldSpec("date", "released"),
    FieldSpec("date", "source_updated"),
    FieldSpec("date", "acquired", {"with_time": True}),
    FieldSpec("text", "publisher", {"viewer_only": True}),
    FieldSpec("collections", "collections"),
    FieldSpec("url", "url", {"viewer_only": True}),
    FieldSpec("choice", "kind", {"choices": ASSET_KINDS}),
    FieldSpec("text_list", "formats"),
    FieldSpec("string_map", "compatibility", {"key_title": "Works with", "value_title": "Versions"}),
    FieldSpec("duration", "advertised_duration"),
    FieldSpec("duration_pair", "original_duration", partner_name="current_duration"),
    FieldSpec("count_claim", "advertised_count"),
    FieldSpec("content_count", "current_count"),
    FieldSpec("optional_text", "advertised_version"),
    FieldSpec("optional_text", "current_version"),
    FieldSpec("size", "advertised_size"),
    FieldSpec("optional_text", "advertised_triangles"),
    FieldSpec("optional_text", "advertised_texture_size"),
    FieldSpec("int", "triangles", {"minimum": 0, "maximum": MAX_STORED_INTEGER}),
    FieldSpec("int", "texture_size", {"minimum": 0, "maximum": MAX_STORED_INTEGER}),
    FieldSpec("size_pair", "original_size", partner_name="current_size"),
    FieldSpec("bool", "complete"),
    FieldSpec("bool", "online"),
    FieldSpec("bool", "viewed"),
    FieldSpec("bool", "todo"),
    FieldSpec("bool", "keep"),
    FieldSpec("bool", "favorite"),
    FieldSpec("rating", "rating"),
    FieldSpec("multi_choice", "level", {"choices": LEVEL_CHOICES}),
    FieldSpec("text_list", "advertised_tags"),
    FieldSpec("text_list", "extra_tags"),
    FieldSpec("learning_paths", "learning_paths"),
)
"""The **model-agnostic** fields the document declares -- the ones the `FieldRegistry` resolves from a
``(type, name)`` pair alone, bar the one runtime callback :func:`build_document_form` hands
``current_count``'s editor (#198). This is the **name-to-toolkit-type map**, not
a per-type field list and not a layout: *which* of these a given resource shows is
:func:`composed_field_specs`' answer, read off the plugin declarations in core (#195), and
:func:`build_document_form` happens to emit the survivors after the model-aware ``location``/images
fields and before the `UnknownField` fallbacks, which is only how the form is assembled.

A name here that no declaration claims renders on **no** type -- which is exactly how ``images_count``
went missing while being declared, coerced, and round-tripped (#195); ``test_plugins`` pins the two
sides together so the next hole fails a test instead of shipping. #196 mapped that count to ``int``, and
#198 split it into the ``advertised_count``/``current_count`` pair ReferenceImages declares today, which
is why two rows render there and none elsewhere; the names left unmapped here are the ones a surface builds
directly (``description``, ``hidden_images``, an asset's ``licenses`` in its License dock, #705) or never shows at all
(``created``, ``updated``).

**Registration order is not display order.** How fields are ordered and placed on screen is a
presentation concern the viewer/editor own; that they currently render fields in this registration
order is incidental (the tracer's simplification) and expected to diverge. **Where** each type's field
list is authored is now settled -- the plugin declares it ([[plugins#core-vs-plugin]]'s schema-extension
row) -- but where the *ordered* list is authored is still open
([[field-schema#deferred-items]], [[appendices.open-questions#still-open]]), which is why the order stays
here, in one list spanning every type, rather than being split across the declarations.

Its members: the common-core title/authors/released/publisher/url, the Tutorial plugin-block duration
fields, the ReferenceImages-only count pair, the Asset-only fields (#678: its kind, license, formats and
compatibility beside the url, its dates after ``released``, and its versions, advertised size and the counts the
store states and the measured ones after the count pair), the common-core original/current size pair, the
shared resource-type scalar flags, rating, the Tutorial-only ``level`` tags, the tag lists, and the two
membership record lists
([[field-schema#resource-types]], [[field-schema#duration-size]], [[field-schema#sources]]) -- the
record lists sit where tc4's viewer put them (``collections`` up in the header group beside the
publisher, ``learning_paths`` last, after the tag lists, [[field-schema#tc4-viewer-layout]]), which
costs nothing while registration order still happens to be display order. The count pair sits with the
durations rather than trailing them: it is what a reference pack has instead of one, answering the same
*how much of it is there* (#196), the claim before the measurement (#198). The Markdown ``description``
is model-aware too (it needs an
`ImageScanner` to resolve embedded images, [[data-model#image-meanings]]) and so is constructed
directly in :func:`build_document_form` alongside ``location``/images, not listed here. A hardcoded
constant for now."""


def declared_field_names(model: RehuDocumentModel) -> frozenset[str]:
    """The field names this document's **type** declares -- the common core plus the active type's own
    fields, both read off the declarations in core (:data:`~rehuco_core.CORE_FIELD_NAMES` and the
    plugin's `~rehuco_core.PluginSpec.field_names`).

    Split out of :func:`composed_field_specs` because a scrape result's applier (`.ScrapeActions`, #272)
    needs the same set to decide which scraped fields apply to this type, with no
    :class:`FieldSpec` involved.

    :param model: the document whose active type selects the fields.
    :returns: the declared field names.
    """
    return frozenset(CORE_FIELD_NAMES) | frozenset(model.document.plugins.field_names(model.resource_type))


def composed_field_specs(model: RehuDocumentModel) -> tuple[FieldSpec, ...]:
    """The :data:`MODEL_AGNOSTIC_FIELD_SPECS` entries this document's **type** declares
    ([[field-schema#resource-types]], #195).

    The common core plus the active type's own fields, both read off the declarations in core
    (:data:`~rehuco_core.CORE_FIELD_NAMES` and the plugin's `~rehuco_core.PluginSpec.field_names`), so a
    ReferenceImages resource stops showing the three Tutorial durations and ``level``, and a Collection
    shows the common core alone. The composition is a **filter over one ordered list**, not a per-type
    list assembled from the declarations: the declarations are sets, and where the ordered list is
    authored is still open (:data:`MODEL_AGNOSTIC_FIELD_SPECS`).

    A type whose plugin isn't installed here declares nothing, so it composes the common core alone --
    and every key in its block reaches the generic fallback instead
    (`RehuDocumentModel.unknown_field_names`, [[plugins#fallback-editor]]), which is what keeps a
    narrowed field list from *swallowing* a value rather than merely not rendering it.

    **A pair spec survives on either name.** A spec naming two model fields (the sizes, #232) is kept
    when *either* is declared and **narrowed to the declared ones**, so a type declaring one composes a
    coherent single row rather than a composite bound to a field that type does not have. Both sizes are
    common core today, so both are always declared and the narrowing never fires; the rule is stated here
    -- and tested -- so that stays a fact about the declarations rather than a load-bearing accident.

    :param model: the document whose active type selects the fields.
    :returns: the declared specs, in :data:`MODEL_AGNOSTIC_FIELD_SPECS` order, each narrowed to the names
        this type declares.
    """
    declared = declared_field_names(model)
    specs: list[FieldSpec] = []
    for spec in MODEL_AGNOSTIC_FIELD_SPECS:
        kept = tuple(name for name in spec.names if name in declared)
        if not kept:
            continue
        specs.append(spec._replace(name=kept[0], partner_name=kept[1] if len(kept) > 1 else None))
    return tuple(specs)


def task_tooltip(status: JobStatus, step: str = "") -> str:
    """What the button of a record's move says: its state and message, its step, and what a click does.

    :param status: the move's row.
    :param step: the step with its figures (#742), as the tooltip opens: drawn with the button they would go stale.
    :returns: the text.
    """
    state = state_text(status) if not status.message else f"{state_text(status)}: {status.message}"
    return "\n".join(line for line in (state, step, SHOW_TASK_TEXT) if line)


def task_badge(status: JobStatus, now: Callable[[], JobStatus | None]) -> TaskBadge:
    """A record's move as the button beside its place shows it (#741): what its row in the Tasks dock wears.

    :param status: the move's row.
    :param now: the same row by the time the tooltip opens, ``None`` once it is gone.
    :returns: the badge.
    """

    def tooltip_now() -> str:
        row = now()
        return task_tooltip(status) if row is None else task_tooltip(row, step_text(row))

    color = TASK_STATE_COLORS.get(status_key(status))
    return TaskBadge(status.serial, status_icon(status), color, task_tooltip(status), tooltip_now)


def target_note(move: PendingMove) -> str:
    """What the tooltip of the place a move goes to says of it (#741).

    :param move: the move, not canceled.
    :returns: the sentence.
    """
    if move.failed:
        return "The move here failed."
    return "The move here is being canceled." if move.canceling else "The record is being moved here."


def held_reason(holder: RehumoveHolder) -> str:
    """Why a place another record's move reserved cannot be chosen (#741).

    :param holder: who holds it.
    :returns: the sentence.
    """
    source = PurePosixPath(holder.source)
    name = source.parent if is_directory_scoped_name(source.name) else source.with_suffix("")
    return f"Reserved by a move of {Path(name)}, queued by {holder.describe()}."


@dataclass(frozen=True, slots=True)
class PlaceOnDisk:
    """What the disk said of a root's place when it was last asked.

    :param drawn: the place, its buckets read.
    :param occupied: whether something is there that is not this record's own move's.
    :param held: who holds it, when a move does; empty otherwise.
    """

    drawn: RootDestination
    occupied: bool
    held: str


class PlacesOnDisk:
    """What the disk said of a record's places, asked of each once until it may have changed.

    **It is asked again when the places are drawn anew, and when the record's move is another, goes elsewhere (#743),
    was canceled, landed or is gone, not as it waits, runs, pauses or fails** (#741): one waiting for a share that does
    not answer changes state at every try, and asking that share each time would hold the window.

    :param model: the record.
    :param name_suggestions: what reads a place's buckets.
    :param record_moves: the record's moves, or ``None``.
    """

    def __init__(
        self, model: RehuDocumentModel, name_suggestions: NameSuggestionModel, record_moves: RecordMoves | None
    ) -> None:
        self.__model: Final = model
        self.__name_suggestions: Final = name_suggestions
        self.__record_moves: Final = record_moves
        self.__read: Final[dict[RootDestination, PlaceOnDisk]] = {}
        self.__read_for: tuple[int, str, bool, bool] | None = None

    def forget(self) -> None:
        """Ask the disk anew of every place."""
        self.__read.clear()

    def follow(self, move: PendingMove | None) -> None:
        """Ask the disk anew when the record's move may have changed it.

        :param move: the move, as it is now.
        """
        going = None if move is None else (move.status.serial, move.status.label, move.canceled, move.arrived)
        if going != self.__read_for:
            self.forget()
        self.__read_for = going

    def of(self, place: RootDestination, target_of: PendingMove | None) -> PlaceOnDisk:
        """What is known of a place.

        :param place: the place.
        :param target_of: the move taking the record there, if one is: the place is that move's, whatever sits there,
            and is drawn by what the move knows, nothing read.
        :returns: it.
        """
        if target_of is not None:
            drawn = replace(place, relative=target_of.target, bucketed=target_of.job.bucketed)
            return PlaceOnDisk(drawn, False, "")
        if place not in self.__read:
            self.__read[place] = self.__read_place(place)  # pylint: disable=unsupported-assignment-operation
        return self.__read[place]

    def __read_place(self, place: RootDestination) -> PlaceOnDisk:
        """Read a place off the disk.

        :param place: the place.
        :returns: what is there.
        """
        # by its buckets as they are on the disk now (#681); one whose buckets could not be read is left to its move,
        # whose own rename refuses a name taken there
        drawn, path = self.__name_suggestions.resolved(place), self.__model.path
        readable = not place.here and not drawn.bucketed and not drawn.blocked
        if path is None or not readable or not self.__model.move_conflicts(drawn.into, drawn.name):
            return PlaceOnDisk(drawn, False, "")
        holder = place_holder(drawn.into, drawn.name, is_directory_scoped_name(path.name))
        if holder is None:
            return PlaceOnDisk(drawn, True, "")
        own = self.__record_moves is not None and self.__record_moves.reserved(holder.token)
        return PlaceOnDisk(drawn, not own, "" if own else held_reason(holder))


def root_place_callbacks(
    model: RehuDocumentModel, name_suggestions: NameSuggestionModel, record_moves: RecordMoves | None
) -> tuple[Callable[[], list[DestinationRow]], Callable[[], list[DestinationRow]], Callable[[int], None]]:
    """What the path row's roots' places are drawn from, and what a click on one does (#579, #339).

    :param model: the record.
    :param name_suggestions: where the places come from.
    :param record_moves: what a click moves through; ``None`` offers only the record's own root's place, moved by a
        rename.
    :returns: the rows to draw, the same redrawn for a change of the record's move, and the click by row index.
    """

    def root_places() -> tuple[RootDestination, ...]:
        # every root's place, or with nothing to queue a move on only the record's own root's (#579, #339)
        places = name_suggestions.root_destinations()
        return places if record_moves is not None else tuple(place for place in places if place.same_root)

    def badge_of(move: PendingMove) -> TaskBadge:
        return task_badge(move.status, lambda: None if record_moves is None else record_moves.button_status())

    shown: list[RootDestination | None] = []
    disk: Final = PlacesOnDisk(model, name_suggestions, record_moves)

    def task_rows(places: Sequence[RootDestination]) -> tuple[PendingMove | None, int | None]:
        """The record's move, and which of ``places`` is its: where the record is, once it landed (#741)."""
        move = None if record_moves is None else record_moves.button
        if move is None:
            return None, None
        rows = (index for index, place in enumerate(places) if (place.here if move.arrived else move.goes_to(place)))
        return move, next(rows, None)

    def row_of(place: RootDestination, move: PendingMove | None) -> DestinationRow:
        target = None if place.here or (move is not None and move.canceled) else move
        # the place the record's own move is taking it to is that move's, whatever sits there (#741)
        known, path = disk.of(place, target), model.path
        drawn = known.drawn
        # what a click involves, asked only of a place that can be clicked; with no queue a click renames at once,
        # unverified, so there are no move settings to plan by (#649)
        markers = NO_MARKERS
        if path is not None and not place.here and not known.occupied and not drawn.blocked:
            markers = plan_move(path, place.into, shared_move_settings() if record_moves is not None else None)
        shown = drawn.shown
        return DestinationRow(
            # a place with no path is the root itself (#641): its label alone
            f"{place.label}: {Path(shown)}" if shown.parts else place.label,
            here=place.here,
            occupied=known.occupied,
            rendered=str(Path(shown)) if shown.parts else "",
            full_path=str(place.root.joinpath(*shown.parts)),
            template=place.template,
            markers=markers,
            blocked=drawn.blocked or known.held,
            task=None if move is None else badge_of(move),
            target=target is not None,
            note="" if target is None else target_note(target),
        )

    def unlisted_row(move: PendingMove) -> DestinationRow:
        # a move goes where it was queued to, which the fields may no longer render (#741). Drawn off what the move
        # knows, no file read: its root may be the share it waits for
        root_id = move.job.destination_root
        place = None if root_id is None else name_suggestions.destination_at(root_id, move.target, move.job.bucketed)
        path, text = model.path, str(Path(move.target) if place is None else Path(place.shown))
        markers = NO_MARKERS
        if place is not None and path is not None and not move.arrived:
            markers = plan_move(path, place.into, shared_move_settings())
        return DestinationRow(
            text if place is None else f"{place.label}: {text}",
            rendered=text,
            full_path="" if place is None else str(place.root.joinpath(*place.shown.parts)),
            markers=markers,
            task=badge_of(move),
            target=True,
            note="" if move.canceled or move.arrived else target_note(move),
        )

    def destination_rows() -> list[DestinationRow]:
        # drawn as the names are: the disk asked for each place anew
        disk.forget()
        return redrawn_rows()

    def redrawn_rows() -> list[DestinationRow]:
        disk.follow(None if record_moves is None else record_moves.button)
        places = root_places()
        move, task_row = task_rows(places)
        rows = [row_of(place, move if index == task_row else None) for index, place in enumerate(places)]
        if move is None or task_row is not None:
            shown[:] = places
            return rows
        shown[:] = [None, *places]
        return [unlisted_row(move), *rows]

    def move_to_root_place(index: int) -> None:
        # asked again at click time, by the root and path of the row clicked: the row on screen may be a render
        # behind, and a root has two rows when the record is not where its layout puts it (#643)
        if index >= len(shown):
            return
        clicked = shown[index]
        if clicked is None:  # the row of a move no layout renders the place of is never a link
            return
        place = next(
            (
                place
                for place in root_places()
                if place.root_id == clicked.root_id and place.relative == clicked.relative
            ),
            None,
        )
        if place is None or place.here:
            return
        # the disk may have changed since the row was drawn (#681)
        blocked = name_suggestions.resolved(place).blocked
        if blocked:
            model.move_failed(f"Cannot move to {place.label}: {blocked}")
            return
        if record_moves is None:
            model.move_in_root(place.into, place.name, place.source_root)
        else:
            record_moves.move(place)

    return destination_rows, redrawn_rows, move_to_root_place


def rename_callbacks(
    model: RehuDocumentModel, name_suggestions: NameSuggestionModel, record_moves: RecordMoves | None
) -> tuple[Callable[[str], None], Callable[[str], bool]]:
    """What a click on one of the path row's names does, and whether a name is taken.

    :param model: the record.
    :param name_suggestions: where the names come from, and what they are in a bucketed place.
    :param record_moves: what a rename into another bucket moves through; ``None`` renames where the record is.
    :returns: the click by name, and the question by name.
    """

    def bucket_place(name: str) -> RootDestination | None:
        # a record whose name is bucketed is renamed into its new name's bucket, by a move (#680) -- but where it is
        # while a move is about to take it elsewhere: a rename is no new destination (#740)
        place = name_suggestions.bucket_place(name) if record_moves is not None else None
        return None if place is None or (record_moves is not None and record_moves.leaving(place)) else place

    def rename_to(name: str) -> None:
        # a wrapper, not the bound method directly: it discards ``rename_location``'s bool result (the
        # callback is a command, ``(str) -> None``) and defers the ``model.rename_location`` lookup to
        # click time, so a test that swaps it after construction is still seen. A record that is its root's folder
        # is never renamed (#641): that would rename the root's folder
        if name_suggestions.is_root_folder():
            return
        blocked = name_suggestions.rename_blocked()
        if blocked:
            model.move_failed(f"Cannot rename to {name!r}: {blocked}")
            return
        # the root's temporary folder's name is refused here, where its root is known (#735); a dot-name by the rename
        problem = name_suggestions.name_problem(name)
        if problem == TEMPORARY_FOLDER_LEVEL_PROBLEM and name != model.current_name:
            model.move_failed(f"Cannot rename to {name!r}: {problem}")
            return
        # a name no location may have is refused by the rename, as ever
        place = bucket_place(name)
        if record_moves is not None and place is not None and not problem:
            if name != model.current_name:
                record_moves.move(place)
            return
        model.rename_location(name)

    def rename_taken(name: str) -> bool:
        # asked of where the rename would land: a record whose name is bucketed goes to its new name's bucket (#681)
        place = bucket_place(name)
        if place is None:
            return model.rename_conflicts(name)
        landing = name_suggestions.resolved(place)
        return not landing.bucketed and model.move_conflicts(landing.into, landing.name)

    return rename_to, rename_taken


# the local count is what "the whole field composition lives here, in one place" costs: each model-aware
# field is one construction plus its runtime callbacks, and splitting them out to satisfy a threshold
# would scatter the composition this function exists to keep together
# pylint: disable-next=too-many-locals,too-many-arguments,too-many-positional-arguments
def build_document_form(
    model: RehuDocumentModel,
    name_suggestions: NameSuggestionModel,
    image_organizer: RehuDocumentImageOrganizer,
    registry: FieldRegistry | None = None,
    record_moves: RecordMoves | None = None,
    on_task_requested: Callable[[int], None] | None = None,
    on_task_menu_requested: Callable[[int, QPoint], None] | None = None,
) -> FieldsForm:
    """Build the document's complete :class:`FieldsForm` for ``model``.

    The whole field composition lives here, in one place: the model-aware **leading** fields (the
    ``location`` `PathField`, the images strip/selector, and the Markdown ``description``, whose
    runtime callbacks the registry can't build generically), then the declarative record fields the
    document's **type** declares (:func:`composed_field_specs`, in
    :data:`MODEL_AGNOSTIC_FIELD_SPECS` order, one of which -- the content count -- is handed a runtime
    measure callback the same way), then one generic `UnknownField` fallback per
    unrecognized key in the active block, and finally one per **inactive block**
    ([[plugins#fallback-editor]], #28, #80). All of it is driven from ``model`` alone, so
    `DocumentSubDocks` only hosts the resulting docks.

    The leading fields and ``description`` are **not** filtered by type: they are common core
    ([[field-schema#resource-types]]) except ``location``, which is a location control rather than a
    payload value and so is authored out-of-band regardless ([[plugins#field-toolkit]]).

    :param model: the reactive view-model the fields bind to and read their runtime state from.
    :param name_suggestions: the rename-suggestion `NameSuggestionModel` the ``location`` field pulls
        candidate names from -- the caller's, not built here. It carries permanent notify-signal
        subscriptions on ``model``, so it must outlive individual form builds: a caller that rebuilds
        the form (a type switch/revert, `DocumentSubDocks`) owns **one** and passes it to every build, so
        it is reused rather than a fresh one leaking per rebuild (#149). Required, not optional-with-a-
        default: minting one here would put that ownership back inside a per-build call, the exact seam
        #149 closed. The owner parents it to itself, so it is freed with that view rather than piling up
        on a model other views still hold (#375).
    :param image_organizer: what the images strip's editor writes screenshot reorders/removals through
        -- the caller's own instance (`DocumentSubDocks`), shared with its `.image_downloads.ImageDownloads`
        rather than a second, redundant one minted here (#73): both are stateless, but one instance keeps
        the two writers of the same directory in one place.
    :param registry: the field registry to resolve the record types with; a default one when omitted.
    :param record_moves: what a click on a root's place moves the record through (#339); ``None`` offers only the
        record's own root's place, moved by a rename, as a host with no task queue can.
    :param on_task_requested: called with the serial of the record's move when its button on the path row is clicked
        (#741).
    :param on_task_menu_requested: called with that serial and a global position when the button's menu is asked for.
    :returns: a form composing location + images + description, then the record fields, then the
        unknown fallbacks, then the inactive blocks.
    """
    registry = registry or FieldRegistry()

    # the current type is ensured present in the offered list even when it names no installed plugin and
    # carries no block (a bare, unresolved type), so the selector always shows the document's actual type
    # rather than silently snapping to another; ``available_types`` already covers every resurrectable
    # block key ([[plugins#plugin-blocks]], #83)
    type_choices = model.available_types()
    # a current type naming no installed plugin is still offered so the row shows what the document
    # *is*, but disabled: leaving it behind is one-way, there is no block to switch back into (#310).
    # The empty type is not that case -- a fresh document's placeholder, shown checked and plain, not
    # grayed as though something were missing
    type_disabled_choices: tuple[str, ...] = ()
    if model.resource_type not in type_choices:
        type_choices = [model.resource_type, *type_choices]
        if model.resource_type:
            type_disabled_choices = (model.resource_type,)
    plugins = model.document.plugins
    type_field = TypeField(
        TYPE_FIELD_NAME,
        "Type",
        type_choices,
        type_disabled_choices,
        viewer_tab=VIEWER_MAIN_TAB,
        editor_tab=EDITOR_MAIN_TAB,
    )

    rename_to, rename_taken = rename_callbacks(model, name_suggestions, record_moves)
    destination_rows, redrawn_rows, move_to_root_place = root_place_callbacks(model, name_suggestions, record_moves)

    location_field = PathField(
        LOCATION_FIELD_NAME,
        suggestions=name_suggestions.suggestions,
        on_suggestion_selected=rename_to,
        current_name=lambda: model.current_name,
        suggestions_changed=name_suggestions.changed,
        conflicts=rename_taken,
        blocked=name_suggestions.rename_blocked,
        viewer_tab=VIEWER_MAIN_TAB,
        editor_tab=EDITOR_MAIN_TAB,
        destinations=destination_rows,
        on_destination_selected=move_to_root_place,
        renamable=lambda: not name_suggestions.is_root_folder(),
        destinations_changed=None if record_moves is None else record_moves.pending_changed,
        redrawn_destinations=redrawn_rows,
        on_task_requested=on_task_requested,
        on_task_menu_requested=on_task_menu_requested,
    )
    # model.image_scanner is a RehuDocumentImageScanner over the legacy-.tc or the .rehu screenshot lister
    # ([[acquisition-tooling#tc-to-rehu]]); a successful conversion reassigns it, and both fields'
    # widgets forward image_scanner_changed into their own scanner to pick that up live
    images_field = ImagesField(
        IMAGES_FIELD_NAME,
        image_scanner=model.image_scanner,
        image_scanner_changed=model.image_scanner_changed,  # type: ignore[attr-defined]
        # the write side of the same directory: moving or deleting a screenshot renames files, since
        # a resource's screenshot order is its `<stem>NN` numbering and nothing else records it (#72).
        # The caller's own instance (#73), shared with ImageDownloads rather than a second one minted here.
        image_organizer=image_organizer,
        viewer_tab=VIEWER_DESCRIPTION_TAB,
        editor_tab=EDITOR_IMAGES_TAB,
        # the height plus its change signal, the same shape the scanner above uses: the strip is built
        # at the configured height and resizes itself when the user applies a new one (#161)
        strip_height=shared_image_viewer_settings().preview_image_height,
        strip_height_changed=shared_image_viewer_settings().preview_image_height_changed,  # type: ignore[attr-defined]
        # and the same again for the strip's layout: built wrapped or not as configured, and re-laid
        # out when the user applies the other choice (#70)
        strip_wrap=shared_image_viewer_settings().preview_wrap,
        strip_wrap_changed=shared_image_viewer_settings().preview_wrap_changed,  # type: ignore[attr-defined]
        # and the app-wide grave-accent quick-declutter toggle (Ctrl+Shift+`, #71): every open
        # document's strip hides or reappears together the moment the setting changes
        previews_visible=shared_image_viewer_settings().previews_visible,
        previews_visible_changed=shared_image_viewer_settings().previews_visible_changed,  # type: ignore[attr-defined]
        # and the curation editor's own preview pane, same shape again: a document with no split
        # remembered opens at the configured height, and applying a new one re-splits it live (#72)
        selector_preview_height=shared_image_viewer_settings().editor_preview_height,
        selector_preview_height_changed=(
            shared_image_viewer_settings().editor_preview_height_changed  # type: ignore[attr-defined]
        ),
    )

    # taken here, on the GUI thread, for the duration scan's worker to hand its lengths over through
    relay = PoolRelay.instance()

    def measure_content_images() -> int | None:
        """Count this resource's content images afresh, archived and loose ([[data-model#resource-scoping]],
        #392).

        The enumeration takes its recognized extension set and the junk globs as arguments rather than
        reading a setting (#197, #226), so this is where the user's choices are read (#222) -- at every
        measurement, so a list edited in Settings takes effect on the next Compute without rebuilding the
        form.

        Each archive is read inside the document's rename barrier (#347), so a rename asked for while a
        Compute is counting waits one central-directory read rather than running into the open archive
        (#355).

        :returns: the count, or ``None`` when the document has no local path -- there is nothing on disk to
            count, which is not the same as counting zero.
        """
        path = model.path
        if path is None:
            return None
        extensions = shared_reference_images_settings().content_image_extensions
        excluded = shared_excluded_files_settings().excluded_file_patterns
        return len(enumerate_content_images(path, extensions, model.rename_coordinator, excluded))

    def measure_size_on_disk() -> int | None:
        """Sum what this resource's content occupies on disk ([[data-model#resource-scoping]], #223).

        The walk takes its excluded-name globs as an argument rather than reading a setting (#226), so
        this is where the user's list is read -- at every measurement, so a list edited in Settings takes
        effect on the next Compute without rebuilding the form. It is the *same* list the checksums will
        take (#203): a file summed here and skipped there is the bug the one shared set exists to prevent.

        Runs on a worker thread (`~rehuco_agent.fields.background_measurement.BackgroundMeasurement`), so
        it touches nothing but plain Python state and the filesystem.

        :returns: the total size in bytes, or ``None`` when there is nothing to measure -- a document
            with no local path, or a resource part of which will not read (#245). Neither is a ``0``, and
            the second is deliberately not a smaller number either: core refuses a partial sum rather
            than reporting it, because an offline branch and a resource that shed those files would
            otherwise be the same answer.
        """
        path = model.path
        if path is None:
            return None
        try:
            return content_size_on_disk(
                path,
                shared_excluded_files_settings().excluded_file_patterns,
            )
        except ContentUnreachableError:
            return None

    def measure_duration() -> int | None:
        """Sum how long this resource's videos run ([[field-schema#duration-size]], #224), and keep each video's own
        length in the record (#316): one probe pass answers both, so the Files dock's shares need no second one.

        Reads the same excluded-name list the size scan does, so the two measure one content set (#226).
        The probe backend and the video-extension list are the Videos settings pages' (#225), read here
        at every measurement, so either edited in Settings takes effect on the next Compute without
        rebuilding the form.

        Runs on a worker thread (`~rehuco_agent.fields.background_measurement.BackgroundMeasurement`), so
        it touches nothing but plain Python state, the filesystem, and the probe.

        The lengths are handed to the model (:meth:`~.RehuDocumentModel.post_measured_videos`), which writes them into
        the record straight -- not as an edit to save -- when the document is a tutorial it can write; the total is the
        form field's, filled as before.

        :returns: the total in whole seconds, or ``None`` when there is nothing to measure -- a document
            with no local path, a probe backend that cannot run here at all, or a resource part of which
            will not read (#245). Neither of the last two is a ``0``: core raises rather than totaling
            one, because a misconfigured backend, an offline branch and a tutorial holding no video
            would otherwise be the same answer.
        """
        path = model.path
        if path is None:
            return None
        try:
            settings = shared_videos_settings()
            measured = content_videos(
                path,
                settings.create_probe(),
                video_extensions=settings.video_extensions,
                excluded_patterns=shared_excluded_files_settings().excluded_file_patterns,
            )
        except DurationProbeError, ContentUnreachableError:
            return None
        model.post_measured_videos(relay, model.key, measured)
        return total_duration(measured)

    description_field = DescriptionField(
        "description",
        image_scanner=model.image_scanner,
        image_scanner_changed=model.image_scanner_changed,  # type: ignore[attr-defined]
        # both shared settings satisfy their toolkit protocols at runtime; only the
        # SimpleProperty/Signal descriptor duality trips static protocol matching (see bind_value_widget)
        rendering_settings=shared_markdown_rendering_settings(),  # type: ignore[arg-type]
        editor_settings=shared_description_editor_settings(),  # type: ignore[arg-type]
        viewer_tab=VIEWER_DESCRIPTION_TAB,
        editor_tab=EDITOR_DESCRIPTION_TAB,
        # the same declutter toggle the strip answers (#71): a description's embedded images stand in
        # as placeholders while it is off
        previews_visible=shared_image_viewer_settings().previews_visible,
        previews_visible_changed=shared_image_viewer_settings().previews_visible_changed,  # type: ignore[attr-defined]
    )
    # the type selector leads the Main Editor -- it is the most fundamental choice, and re-selecting it
    # re-resolves the whole form (#83). It is editor-only, so it adds no viewer row and location's
    # viewer still leads the main view. Location follows so its editor sits right under the type;
    # the images strip leads the description view (#299) and its editor gets its own tab
    fields: list[Field[Any]] = [type_field, location_field, images_field]
    # a record field resolves from its (type, name) pair alone, except where its editor needs a runtime
    # callback the registry cannot build generically: every measure action reaches both the filesystem and
    # a user setting -- the recognized extensions for the count (#198), the excluded names for the sizes
    # and the durations (#224), and a probe backend for the durations besides
    # (#223/#226) -- none of which the toolkit knows about, so they are supplied here the same way the
    # images strip's scanner is. Both pairs are **one** field over both names, so each takes its callback
    # once and one press answers both rows (#232, #233 -- [[field-schema#duration-size]]). Keying by name
    # covers either shape -- a pair spec is keyed by whichever of its names leads it
    # a measurement is about the record shown, so each also hears the model move to another one (#470)
    switched = model.switched
    runtime_kwargs: dict[str, dict[str, Any]] = {
        CURRENT_COUNT_FIELD_NAME: {"measure": measure_content_images, "switched": switched}
    }
    runtime_kwargs.update({name: {"measure": measure_size_on_disk, "switched": switched} for name in SIZE_FIELD_NAMES})
    runtime_kwargs.update({name: {"measure": measure_duration, "switched": switched} for name in DURATION_FIELD_NAMES})
    # not a measurement, the same seam for the same reason: the learning-paths table has to know whose
    # rows are editable, where a new path's file-scoped slot comes from, and who inherits a deleted path
    # that still has subscribers -- none of which the toolkit could work out from a ``(type, name)`` pair.
    # The editing identity is the document's own (fixed at open, [[field-schema#per-user-shared]]); the
    # reparent target is the **configured** unknown identity, not core's constant, since ``unknown`` is a
    # setting rather than a reserved name ([[field-schema#learning-path-ownership]], #235). ``next_ref``
    # is a lambda for the reason every other deferred lookup here is one: it is read at mint time, so a
    # test that swaps the document's answer after the form was built is still seen.
    runtime_kwargs[LEARNING_PATHS_FIELD_NAME] = {
        "username": model.document.username,
        "next_ref": lambda: model.document.next_learning_path_ref(),  # pylint: disable=unnecessary-lambda
        "unknown_username": shared_identity_settings().unknown_username,
    }
    # the url is drawn on the Main View and again on the Description View, between the strip and the
    # description (#620): the second surface is this layer's to name, and each placement follows its own
    # setting live
    record_url_settings = shared_record_url_settings()
    runtime_kwargs[URL_FIELD_NAME] = {
        "description_tab": VIEWER_DESCRIPTION_TAB,
        "main_visible": record_url_settings.show_on_main_view,
        "main_visible_changed": record_url_settings.show_on_main_view_changed,  # type: ignore[attr-defined]
        "description_visible": record_url_settings.show_on_description_view,
        "description_visible_changed": (
            record_url_settings.show_on_description_view_changed  # type: ignore[attr-defined]
        ),
    }
    for spec in composed_field_specs(model):
        # a pair spec's second name is passed as an ordinary constructor argument, so the registry stays
        # a ``(type, name)`` resolver and knows nothing about which types bind more than one field (#232)
        pair_kwargs = {} if spec.partner_name is None else {"partner_name": spec.partner_name}
        fields.append(
            registry.create(
                spec.type,
                spec.name,
                viewer_tab=spec.viewer_tab,
                editor_tab=spec.editor_tab,
                **spec.kwargs,
                **pair_kwargs,
                **runtime_kwargs.get(spec.name, {}),
            )
        )
    # description trails the record fields, which puts it under the strip on the description view, even though
    # it's now constructed directly above rather than resolved out of MODEL_AGNOSTIC_FIELD_SPECS
    fields.append(description_field)
    # the unknown-field fallbacks trail after the record fields, each shown labeled by provenance and
    # carried verbatim, with a remove action that drops it from the document
    for name in model.unknown_field_names():
        fields.append(
            UnknownField(
                name,
                provenance=PROVENANCE_NEWER_VERSION,
                on_remove=lambda name=name: model.remove_unknown_field(name),
                is_present=lambda name=name: name in model.document.active_block,
                current_value=lambda name=name: model.document.active_field(name),
                viewer_tab=VIEWER_MAIN_TAB,
                editor_tab=EDITOR_MAIN_TAB,
            )
        )
    # each inactive block trails as a single flagged row naming the whole block, carried verbatim by
    # default with an explicit drop (#84, [[plugins#fallback-editor]]). Its provenance is why it's
    # inactive -- three cases the user resolves differently:
    #   - **claimed then abandoned** this session: already dropped on save (armed deletion, #83). Its
    #     message says how to keep it (switch back), and it gets *no* drop button -- it is on its way out
    #     already, with the #86 discard-log audit trail, so a manual remove would only bypass that record.
    #   - **foreign, plugin installed here**: not the current type; the fix is switch-the-type or drop.
    #   - **foreign, plugin absent**: this build can't read it; the fix is install-the-plugin or drop.
    # A foreign block's drop removes the whole block through the model, mirroring an unknown field's remove.
    for key, dropped in model.inactive_block_fates():
        fields.append(
            UnknownField(
                key,
                provenance=inactive_block_provenance(key, dropped, plugins),
                on_remove=None if dropped else (lambda key=key: model.drop_inactive_block(key)),
                is_present=lambda key=key: key in model.document.data,
                current_value=lambda key=key: model.document.data.get(key),
                viewer_tab=VIEWER_MAIN_TAB,
                editor_tab=EDITOR_MAIN_TAB,
            )
        )
    return FieldsForm(fields)


def inactive_block_provenance(key: str, dropped: bool, plugins: PluginRegistry) -> str:
    """The provenance message flagging an inactive block, chosen by *why* it's inactive
    ([[plugins#fallback-editor]], #84).

    Three cases the user resolves differently: a **claimed-then-abandoned** block is already slated to
    drop on save (#83); a never-claimed **foreign** block splits on whether this build has a plugin
    for it -- installed means "switch the type or drop", absent means "install the plugin or drop".

    :param key: the inactive block's key.
    :param dropped: whether the block persistence invariant will drop it on save (claimed then abandoned).
    :param plugins: the plugins installed here, to tell a not-current-type block from a plugin-absent one.
    :returns: the matching ``PROVENANCE_*`` message.
    """
    if dropped:
        return PROVENANCE_ABANDONED_TYPE
    return PROVENANCE_NOT_CURRENT_TYPE if key in plugins else PROVENANCE_PLUGIN_ABSENT
