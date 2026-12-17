"""Where a record would live under a root, by the root's layouts -- or why it may not live there at all
([[mounts-and-storage#rehuroot]], #577).

A root's ``layouts`` map a type's main key, or ``*`` for any type not named, to **path templates** in the order they are
offered (#638), each the Locations grammar (:class:`~rehuco_core.location_pattern.LocationPattern`) plus ``/`` as a
level separator. A type with no entry and no ``*`` is not admitted.

**A ``*`` level keeps the record's current name** (#746), taken as it is: no Location Replacements, no sanitizing. It is
a whole level, the last one, outside every optional group, read off the template and never off a field; the value ``*``
alone is the one-level case, keeping the name at the root's top, under the record's own root too (#643).

**The last level names the record** (#746): it is ``*``, or names ``{title}`` or ``{site_id}``; and a template whose
last level names one the record leaves empty is passed over for it, a fallback notwithstanding.

Rendering follows the order a name is made in today -- fields into the pattern, the Location Replacements, then the
sanitize step -- per level: the rendered template is cut at its own ``/``, and each segment is replaced and sanitized
on its own, so a ``/`` a field or a fallback holds (``AC/DC``) never opens a level. A placeholder outside every
optional group that the record leaves empty, with no fallback on the root, **forbids** the root for that record, and
the answer says why; so does a level that renders to nothing, or to a name starting with a dot (#680).

**A ``{buckets}`` level** ([[mounts-and-storage#buckets]], #680) is no folder of its own but the prefix buckets of the
level after it, which only the disk can say. So it renders to nothing here: the place is the path without it, and
:attr:`Placement.bucketed` says which of its levels is bucketed, for whoever reads the disk to resolve
(:mod:`rehuco_core.prefix_buckets`). It is a whole level by itself, outside every optional group, never the last level
and never right after another; and no group before it holds a ``/`` (#747), or the record would say which folder is
bucketed.

**A template that could lead into a folder another template of its root buckets cannot be used** (#747): two templates,
of any types, are apart when, level by level from the top, a fixed name of one differs from a fixed name of the other
before either reaches a placeholder or ``{buckets}`` -- each compared as the folder it renders, replaced, sanitized
and case folded. One that is not apart from a template bucketing a
folder, has a level inside that folder and does not bucket it too is refused, as written and as saved: records put
there before the folder split would be taken for its buckets, or swept into one. Nothing else may be put there either
once it has split (#681), which the disk tells.

Pure: no disk, no Qt. The path row and the Roots view ask it (#579).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from functools import cache
from pathlib import PurePosixPath
from typing import Final, Protocol

from .location_pattern import (
    BUCKETS_PLACEHOLDER,
    KNOWN_PLACEHOLDERS,
    NAMING_PLACEHOLDERS,
    PLACEHOLDERS,
    LocationPattern,
    known_placeholders_for,
    location_values,
    unfilled_naming_placeholder,
)
from .path_keys import path_key
from .plugins import DEFAULT_PLUGIN_REGISTRY, PluginRegistry
from .rehu_document import RehuDocument
from .rehudb import CatalogRecord
from .rehuroot_file import ANY_TYPE, KEEP_NAME, Layouts
from .replacement_rule import ReplacementRule, apply_location_replacements
from .sanitized_names import TEMPORARY_FOLDER_LEVEL_PROBLEM, location_name_problem, sanitize_name
from .temporary_folders import DEFAULT_TEMPORARY_FOLDER_NAMING

LEVEL_SEPARATOR: Final = "/"
"""What separates two levels of a path template."""

SEPARATOR_STAND_IN: Final = chr(0xE000)
"""What a field's or a fallback's own ``/`` is held as while the rendered template is cut into levels: a private-use
character no field holds, put back before the replacements and the sanitize step see the segment."""

BUCKETS_STAND_IN: Final = chr(0xE001)
"""What ``{buckets}`` renders as while the template is cut into levels: a private-use character no field holds, so a
level that is exactly it is the buckets' level."""

KEEP_STAND_IN: Final = chr(0xE002)
"""What a template's own ``*`` is held as (:func:`layout_pattern`), so it is told from a ``*`` a field renders."""

SAMPLE_STAND_IN_BASE: Final = 0xE100
"""The first of the private-use characters a template's placeholders render as, one each, when its last level is read
for the placeholders it names."""

BUCKETS_SHOWN: Final = "…"
"""How a bucketed place shows the buckets it has not resolved (#680): the path row and the layout preview draw it in
their place."""

STRUCTURE_SAMPLE: Final = "x"
"""What every other placeholder renders as when a template's ``{buckets}`` levels are checked: any one-level name."""

BUCKETS_IN_GROUP_PROBLEM: Final = "{buckets} cannot sit inside a {{ ... }} group: the buckets are never optional."
BUCKETS_NOT_A_LEVEL_PROBLEM: Final = "{buckets} must be a level of its own, between two / or at the start."
BUCKETS_LAST_PROBLEM: Final = "{buckets} must be followed by the level it buckets."
BUCKETS_TWICE_PROBLEM: Final = "{buckets} cannot follow another {buckets}: one level is bucketed once."
BUCKETS_AFTER_OPTIONAL_LEVEL_PROBLEM: Final = (
    "A {{ ... }} group before {buckets} cannot hold a /: the folder that is bucketed would depend on the record."
)
KEEP_IN_GROUP_PROBLEM: Final = "* cannot sit inside a {{ ... }} group: the record's name is never optional."
KEEP_NOT_A_LEVEL_PROBLEM: Final = "* must be a level of its own, after the last / or alone."
KEEP_NOT_LAST_PROBLEM: Final = "* must be the last level."
UNNAMED_LEVEL_PROBLEM: Final = "The last level must be * or name {title} or {site_id}."
OVERLAP_PROBLEM: Final = (
    "It could lead into a folder '{other}' buckets: the two must differ in a fixed folder name before either names a"
    " placeholder, or this one must bucket that folder too."
)
"""Why a template cannot be used beside another of its root (#747); ``{other}`` is filled with that template."""

type LayoutLevels = tuple[str | None, ...]
"""A usable template's levels, as :func:`layout_levels` reads them: a fixed name case folded, ``None`` for a level a
record fills (a placeholder, a group or ``*``), :data:`BUCKETS_STAND_IN` for a ``{buckets}`` level."""


class LaidOutRoot(Protocol):
    """What a layout is read off: a root's name, its layouts and its fallbacks -- a root of the ``.rehuco`` as every
    machine reads it, or one this machine maps (#579)."""

    @property
    def label(self) -> str:  # pyright: ignore[reportReturnType]
        """The root's name; empty when it has none."""

    @property
    def location(self) -> str:  # pyright: ignore[reportReturnType]
        """Where the root is, the name when it has no label."""

    @property
    def layouts(self) -> Layouts:  # pyright: ignore[reportReturnType]
        """The path templates of each type's main key, ``*`` for any type not named, in offer order."""

    @property
    def fallbacks(self) -> Mapping[str, str]:  # pyright: ignore[reportReturnType]
        """What each placeholder renders as when a record leaves it empty."""

    @property
    def temporary_folder(self) -> str | None:
        """The name of the root's temporary folder, which no level may render (#735); ``None`` when its file names
        none it can use, and the default stands in (:data:`~rehuco_core.DEFAULT_TEMPORARY_FOLDER_NAMING`)."""


@dataclass(frozen=True, slots=True)
class RecordNaming:
    """What a layout reads of a record.

    :param main_key: the record's type, as its plugin's main key; a type no plugin claims, as spelled.
    :param folder_name: the record's current file or folder name -- what ``*`` keeps.
    :param values: its fields, keyed by placeholder name, every placeholder present
        (:func:`~rehuco_core.location_pattern.location_values`).
    :param placeholders: the placeholders its type's templates may name.
    """

    main_key: str
    folder_name: str
    values: Mapping[str, str] = field(compare=False)
    placeholders: frozenset[str]

    @classmethod
    def of(cls, document: RehuDocument, folder_name: str) -> RecordNaming:
        """What a layout reads of a document.

        :param document: the record.
        :param folder_name: its current file or folder name.
        :returns: the naming.
        """
        plugins = document.plugins
        values = location_values(
            document.title,
            document.publisher,
            document.authors,
            document.released,
            document.advertised_count,
            site_id=document.site_id,
        )
        placeholders = known_placeholders_for(plugins.field_names(document.type))
        return cls(plugins.main_key(document.type), folder_name, values, placeholders)

    @classmethod
    def of_record(
        cls, record: CatalogRecord, folder_name: str, plugins: PluginRegistry = DEFAULT_PLUGIN_REGISTRY
    ) -> RecordNaming:
        """What a layout reads of a record as the cache has it, no file read (#681).

        :param record: the record.
        :param folder_name: its current file or folder name.
        :param plugins: the plugins, which say what a type declares.
        :returns: the naming.
        """
        values = location_values(
            record.title,
            record.publisher,
            record.authors,
            record.released,
            record.advertised_count,
            # the cache marks no pair as the primary source's, but that source's site is the record's publisher
            site_id=next((site_id for site, site_id in record.site_ids if site == record.publisher), None),
        )
        placeholders = known_placeholders_for(plugins.field_names(record.type))
        return cls(plugins.main_key(record.type), folder_name, values, placeholders)


@dataclass(frozen=True, slots=True)
class Refusal:
    """Why a record may not live under a root.

    :param reason: the reason, in a sentence a user reads.
    """

    reason: str


@dataclass(frozen=True, slots=True)
class Placement:
    """One place a root's template puts a record (#638).

    :param relative: the place, relative to the root's folder, one segment per level, without its buckets.
    :param template: the path template that rendered it, as written and stripped; ``*`` included.
    :param bucketed: the indices of the levels of ``relative`` put in prefix buckets, which sit right before each, in
        ascending order (#680); none for a place with no buckets.
    """

    relative: PurePosixPath
    template: str
    bucketed: tuple[int, ...] = ()

    @property
    def shown(self) -> PurePosixPath:
        """The place as it is drawn before its buckets are resolved: :data:`BUCKETS_SHOWN` before each bucketed
        level."""
        return shown_place(self.relative, self.bucketed)


def shown_place(relative: PurePosixPath, bucketed: Sequence[int]) -> PurePosixPath:
    """A place with :data:`BUCKETS_SHOWN` before each of its bucketed levels (#680).

    :param relative: the place, without its buckets.
    :param bucketed: the indices of its bucketed levels.
    :returns: the place as drawn.
    """
    levels: list[str] = []
    for index, level in enumerate(relative.parts):
        if index in bucketed:
            levels.append(BUCKETS_SHOWN)
        levels.append(level)
    return PurePosixPath(*levels)


def layout_templates(root: LaidOutRoot, main_key: str) -> tuple[str, ...]:
    """The path templates a root gives a type, in offer order: the type's own, else the ``*`` ones (#639, #638).

    :param root: the root, its layouts.
    :param main_key: the record's type, as its plugin's main key.
    :returns: the templates as written; none when the root takes no such type.
    """
    return root.layouts.get(main_key) or root.layouts.get(ANY_TYPE) or ()


def destinations(
    root: LaidOutRoot,
    record: RecordNaming,
    rules: Sequence[ReplacementRule],
) -> tuple[Placement, ...] | Refusal:
    """Every place a root's layouts put a record, in row order (#638): a template that cannot be rendered for it is
    skipped, and two rendering the same place offer it once, at the first.

    :param root: the root, its layouts and fallbacks.
    :param record: what the layouts read of the record.
    :param rules: the Location Replacements, applied to each level before it is sanitized.
    :returns: the places; or why the root offers none -- it takes no such type, or the first template's refusal when
        every one refuses.
    """
    templates = layout_templates(root, record.main_key)
    if not templates:
        name = root.label or root.location
        return Refusal(f"{name} does not take a {record.main_key}: its layouts name no such type, and no '*'.")
    places: dict[tuple[str, tuple[int, ...]], Placement] = {}
    refusals: list[Refusal] = []
    for template in templates:
        place = destination(root, template, record, rules)
        if isinstance(place, Refusal):
            refusals.append(place)
        else:
            places.setdefault((path_key(str(place.relative)), place.bucketed), place)
    # every template either placed the record or refused it, so no place means a refusal
    return tuple(places.values()) or refusals[0]


def destination(
    root: LaidOutRoot,
    template: str,
    record: RecordNaming,
    rules: Sequence[ReplacementRule],
) -> Placement | Refusal:
    """Where one of a root's templates puts a record, relative to the root's folder.

    :param root: the root, its fallbacks.
    :param template: the path template, as written.
    :param record: what the layouts read of the record.
    :param rules: the Location Replacements, applied to each level before it is sanitized.
    :returns: the place, one segment per level and its buckets marked; or why the template does not take the record.
    """
    name = root.label or root.location
    temporary = DEFAULT_TEMPORARY_FOLDER_NAMING.of(root.temporary_folder)
    placeholders = record.placeholders | {BUCKETS_PLACEHOLDER}
    problem = layout_template_problem(template, placeholders)
    problem = problem or layout_overlap_problem(template, placeholders, root.layouts, rules)
    if problem:
        return Refusal(f"{name}'s layout for a {record.main_key} cannot be used: {problem}")
    pattern = layout_pattern(template, placeholders)
    values = layout_values(record.values)
    unfilled = layout_unfilled_placeholder(pattern, values)
    if unfilled:
        return Refusal(f"The record has no {unfilled}, which {name}'s layout for a {record.main_key} names it by.")
    missing = pattern.missing(values, root.fallbacks)
    if missing:
        return Refusal(f"The record has no {', '.join(missing)}, and {name} names no fallback for it.")
    laid_out = render_layout(
        pattern, values, root.fallbacks, rules, temporary_folder=temporary, keep_name=record.folder_name
    )
    if isinstance(laid_out, LayoutProblem):
        return Refusal(f"{name}'s layout for a {record.main_key} {laid_out.value}.")
    return Placement(laid_out.relative, template.strip(), laid_out.bucketed)


def layout_template_problem(template: str, placeholders: frozenset[str]) -> str:
    """Why a path template cannot be used by a type that accepts ``placeholders``, or ``""`` when it can (#637).

    :param template: the template as written.
    :param placeholders: the placeholders the type's templates may name, :data:`BUCKETS_PLACEHOLDER` among them when
        the template may bucket (:func:`layout_placeholders`).
    :returns: the parse problem, the ``{buckets}`` problem, the ``*`` problem, the last level's, or ``""``.
    """
    # parsed as written first, so a problem quotes what was typed rather than a stand-in
    written = LocationPattern(template, placeholders)
    if written.problem:
        return written.problem
    pattern = layout_pattern(template, placeholders)
    return buckets_problem(pattern) or keep_name_problem(pattern) or last_level_problem(pattern)


def layout_overlap_problem(
    template: str,
    placeholders: frozenset[str],
    layouts: Layouts,
    rules: Sequence[ReplacementRule],
    *,
    plugins: PluginRegistry = DEFAULT_PLUGIN_REGISTRY,
) -> str:
    """Why a template cannot be used beside its root's other templates, or ``""`` when it can (#747): it could lead into
    a folder one of them buckets and does not bucket it too.

    :param template: the template as written.
    :param placeholders: the placeholders it may name (:func:`layout_placeholders`).
    :param layouts: the root's layouts, the template's own row among them or not: a template is never in the way of
        itself, and one that cannot be used is in nobody's.
    :param rules: the Location Replacements, which a fixed name is compared after.
    :param plugins: the plugins, which say what each other type's templates may name.
    :returns: :data:`OVERLAP_PROBLEM`, naming the template that buckets the folder; ``""`` too when the template
        cannot be used for a problem of its own (:func:`layout_template_problem`).
    """
    applied = tuple(rules)
    own = layout_levels(template, placeholders, applied)
    if own is None:
        return ""
    for main_key, templates in layouts.items():
        others = layout_placeholders(main_key, plugins)
        for other in templates:
            levels = layout_levels(other, others, applied)
            if levels is not None and leads_into_bucketed(levels, own):
                return OVERLAP_PROBLEM.format(other=other.strip())
    return ""


@cache
def layout_levels(
    template: str, placeholders: frozenset[str], rules: tuple[ReplacementRule, ...] = ()
) -> LayoutLevels | None:
    """A template's levels as two templates are compared by (#747): a fixed name, or one a record fills, or
    ``{buckets}``. **A fixed name is the folder it renders**, replaced and sanitized as a place's level is, so
    ``Ünï`` and ``Uni`` are one name, and ``A: B`` and ``A - B`` under a rule that makes them so. Cached: a scan asks
    it of every template of a root for every record.

    :param template: the template as written.
    :param placeholders: the placeholders it may name (:func:`layout_placeholders`).
    :param rules: the Location Replacements.
    :returns: the levels; ``None`` when the template cannot be used (:func:`layout_template_problem`).
    """
    if layout_template_problem(template, placeholders):
        return None
    pattern = layout_pattern(template, placeholders)
    filled = {*sample_stand_ins(pattern).values(), KEEP_STAND_IN}
    return tuple(
        level if level == BUCKETS_STAND_IN else None if filled.intersection(level) else fixed_level_key(level, rules)
        for level in sample_levels(pattern)
    )


def fixed_level_key(level: str, rules: Sequence[ReplacementRule]) -> str:
    """What a template's fixed level is compared by (#747): the folder name it renders, case folded.

    :param level: the level as written.
    :param rules: the Location Replacements.
    :returns: its key; the name as written, case folded, when it renders no name at all.
    """
    return path_key(sanitize_name(apply_location_replacements(level, rules)) or level)


def leads_into_bucketed(bucketing: LayoutLevels, other: LayoutLevels) -> bool:
    """Whether a template could put something inside a folder another buckets, without bucketing it too (#747).

    :param bucketing: the levels of the template that may bucket a folder.
    :param other: the levels of the other template.
    :returns: whether, for some folder ``bucketing`` buckets, ``other`` has a level inside it, does not bucket that
        depth, and is not apart from it.
    """
    other_folders = sum(level != BUCKETS_STAND_IN for level in other)
    other_bucketed = set(bucketed_depths(other))
    for index, depth in zip(bucketed_indices(bucketing), bucketed_depths(bucketing), strict=True):
        if depth in other_bucketed or other_folders <= depth:
            continue
        if not levels_apart(bucketing[:index], other):
            return True
    return False


def bucketed_indices(levels: LayoutLevels) -> tuple[int, ...]:
    """Where a template's ``{buckets}`` levels are, counting them too.

    :param levels: the template's levels.
    :returns: their indices.
    """
    return tuple(index for index, level in enumerate(levels) if level == BUCKETS_STAND_IN)


def bucketed_depths(levels: LayoutLevels) -> tuple[int, ...]:
    """How many folder levels lead to each folder a template buckets: the levels before each ``{buckets}``, not
    counting the ``{buckets}`` before it.

    :param levels: the template's levels.
    :returns: one depth per ``{buckets}``, in order.
    """
    return tuple(index - count for count, index in enumerate(bucketed_indices(levels)))


def levels_apart(first: LayoutLevels, second: LayoutLevels) -> bool:
    """Whether two templates' levels, read from the top, differ in a fixed name before either reaches a level a
    record fills or ``{buckets}`` (#747).

    :param first: one template's levels, or the levels leading to a folder it buckets.
    :param second: the other's.
    :returns: whether they are apart; never, when one runs out first.
    """
    for one, two in zip(first, second):
        if one is None or two is None or BUCKETS_STAND_IN in (one, two):
            return False
        if one != two:
            return True
    return False


def layout_pattern(template: str, placeholders: frozenset[str]) -> LocationPattern:
    """A path template parsed as :func:`render_layout` reads it, each ``*`` of its own held as
    :data:`KEEP_STAND_IN` (#746).

    :param template: the template as written.
    :param placeholders: the placeholders it may name.
    :returns: the parsed pattern.
    """
    return LocationPattern(template.replace(KEEP_NAME, KEEP_STAND_IN), placeholders)


def sample_levels(pattern: LocationPattern) -> list[str]:
    """A parsed template's levels with every group kept, each placeholder rendered as a character of its own --
    ``{buckets}`` as :data:`BUCKETS_STAND_IN`.

    :param pattern: the template, parsed without a problem.
    :returns: the levels, stripped.
    """
    rendered = pattern.render(sample_stand_ins(pattern))
    return [level.strip() for level in rendered.split(LEVEL_SEPARATOR)]


def sample_stand_ins(pattern: LocationPattern) -> dict[str, str]:
    """What each of a template's placeholders renders as in :func:`sample_levels`.

    :param pattern: the template, parsed without a problem.
    :returns: the stand-ins, by placeholder name.
    """
    stand_ins = {name: chr(SAMPLE_STAND_IN_BASE + index) for index, name in enumerate(sorted(pattern.placeholders))}
    if BUCKETS_PLACEHOLDER in stand_ins:
        stand_ins[BUCKETS_PLACEHOLDER] = BUCKETS_STAND_IN
    return stand_ins


def keep_name_problem(pattern: LocationPattern) -> str:
    """Why a parsed template's ``*`` cannot be used, or ``""`` when it can or it has none (#746): it is a whole level,
    the last one, outside every optional group.

    :param pattern: the template, parsed without a problem (:func:`layout_pattern`).
    :returns: one of the ``KEEP_*_PROBLEM`` strings, or ``""``.
    """
    levels = sample_levels(pattern)
    count = sum(level.count(KEEP_STAND_IN) for level in levels)
    if not count:
        return ""
    # a group's placeholders are all empty here, so every group drops out and takes its ``*`` with it
    if pattern.render(dict.fromkeys(pattern.placeholders, "")).count(KEEP_STAND_IN) != count:
        return KEEP_IN_GROUP_PROBLEM
    for index, level in enumerate(levels):
        if KEEP_STAND_IN not in level:
            continue
        if level != KEEP_STAND_IN:
            return KEEP_NOT_A_LEVEL_PROBLEM
        if index != len(levels) - 1:
            return KEEP_NOT_LAST_PROBLEM
    return ""


def last_level_placeholders(pattern: LocationPattern) -> frozenset[str]:
    """The placeholders a parsed template's last level names, inside its groups too (#746).

    :param pattern: the template, parsed without a problem.
    :returns: their names.
    """
    last = sample_levels(pattern)[-1]
    return frozenset(name for name, stand_in in sample_stand_ins(pattern).items() if stand_in in last)


def last_level_problem(pattern: LocationPattern) -> str:
    """Why a parsed template's last level does not name the record, or ``""`` when it does: it is ``*``, or names
    ``{title}`` or ``{site_id}`` (#746).

    :param pattern: the template, parsed without a problem, its ``*`` problem-free (:func:`keep_name_problem`).
    :returns: :data:`UNNAMED_LEVEL_PROBLEM`, or ``""``.
    """
    if sample_levels(pattern)[-1] == KEEP_STAND_IN:
        return ""
    if last_level_placeholders(pattern).isdisjoint(NAMING_PLACEHOLDERS):
        return UNNAMED_LEVEL_PROBLEM
    return ""


def layout_unfilled_placeholder(pattern: LocationPattern, values: Mapping[str, str]) -> str:
    """The placeholder a template's last level names a record by that the record leaves empty (#746), so the template
    is passed over for it.

    :param pattern: the template, usable (:func:`layout_template_problem`).
    :param values: the record's fields, keyed by placeholder name.
    :returns: the empty placeholder, or ``""``.
    """
    return unfilled_naming_placeholder(last_level_placeholders(pattern), values)


def buckets_problem(pattern: LocationPattern) -> str:
    """Why a parsed template's ``{buckets}`` cannot be used, or ``""`` when it can or names none (#680): each is a
    whole level, outside every optional group, followed by a level that is not ``{buckets}`` too, and after no group
    that holds a ``/`` (#747) -- a level that may drop out would leave the record to say which folder is bucketed.

    :param pattern: the template, parsed without a problem.
    :returns: one of the ``BUCKETS_*_PROBLEM`` strings, or ``""``.
    """
    if BUCKETS_PLACEHOLDER not in pattern.placeholders:
        return ""
    if BUCKETS_PLACEHOLDER in pattern.optional_placeholders:
        return BUCKETS_IN_GROUP_PROBLEM
    sample = {name: STRUCTURE_SAMPLE for name in pattern.placeholders} | {BUCKETS_PLACEHOLDER: BUCKETS_STAND_IN}
    levels = [level.strip() for level in pattern.render(sample).split(LEVEL_SEPARATOR)]
    for index, level in enumerate(levels):
        if BUCKETS_STAND_IN not in level:
            continue
        if level != BUCKETS_STAND_IN:
            return BUCKETS_NOT_A_LEVEL_PROBLEM
        if index == len(levels) - 1:
            return BUCKETS_LAST_PROBLEM
        if levels[index + 1] == BUCKETS_STAND_IN:
            return BUCKETS_TWICE_PROBLEM
    return optional_level_problem(pattern)


def optional_level_problem(pattern: LocationPattern) -> str:
    """Why a parsed template's groups cannot be used with its ``{buckets}``, or ``""`` when they can (#747): no group
    before a ``{buckets}`` holds a ``/``, since a level that may drop out would leave the record to say which folder
    is bucketed.

    :param pattern: the template, parsed without a problem, each ``{buckets}`` a level of its own.
    :returns: :data:`BUCKETS_AFTER_OPTIONAL_LEVEL_PROBLEM`, or ``""``.
    """
    sample = {name: STRUCTURE_SAMPLE for name in pattern.placeholders} | {BUCKETS_PLACEHOLDER: BUCKETS_STAND_IN}
    # every group dropped: a fallback still fills a name outside its groups, so only the groups go
    dropped = pattern.render(sample | dict.fromkeys(pattern.optional_placeholders, ""), sample)
    if buckets_at(dropped.split(LEVEL_SEPARATOR)) != buckets_at(pattern.render(sample).split(LEVEL_SEPARATOR)):
        return BUCKETS_AFTER_OPTIONAL_LEVEL_PROBLEM
    return ""


def buckets_at(levels: Sequence[str]) -> list[int]:
    """Where a rendered template's ``{buckets}`` levels are.

    :param levels: the levels, each ``{buckets}`` rendered as :data:`BUCKETS_STAND_IN`.
    :returns: their indices.
    """
    return [index for index, level in enumerate(levels) if level.strip() == BUCKETS_STAND_IN]


def is_bucketed_template(template: str) -> bool:
    """Whether a path template buckets one of its levels (#681).

    :param template: the template as written.
    :returns: whether it parses and names ``{buckets}``.
    """
    pattern = LocationPattern(template, frozenset((*PLACEHOLDERS, BUCKETS_PLACEHOLDER)))
    return BUCKETS_PLACEHOLDER in pattern.placeholders


def has_bucketed_layout(layouts: Layouts) -> bool:
    """Whether any of a root's layouts buckets a level, so that a rebalance has something to look at (#681).

    :param layouts: the root's layouts.
    :returns: whether one does.
    """
    return any(is_bucketed_template(template) for templates in layouts.values() for template in templates)


def layout_placeholders(main_key: str, registry: PluginRegistry) -> frozenset[str]:
    """The placeholders a root's template for ``main_key`` may name: the base set under ``*``, which covers every type,
    else the type's own (#637) -- each with :data:`BUCKETS_PLACEHOLDER`, which any type's layout may name (#680).

    :param main_key: a type's main key, or ``*``.
    :param registry: the plugins, which say what a type declares.
    :returns: the placeholder names.
    """
    if main_key == ANY_TYPE:
        return KNOWN_PLACEHOLDERS | {BUCKETS_PLACEHOLDER}
    return known_placeholders_for(registry.field_names(main_key)) | {BUCKETS_PLACEHOLDER}


def layout_values(values: Mapping[str, str]) -> dict[str, str]:
    """A record's values as a layout reads them: every placeholder, ``{buckets}`` held as :data:`BUCKETS_STAND_IN`
    (#680), so it is never missing and its level is found once rendered.

    :param values: the record's fields, every value placeholder present.
    :returns: the values with ``{buckets}``.
    """
    return {**values, BUCKETS_PLACEHOLDER: BUCKETS_STAND_IN}


class LayoutProblem(StrEnum):
    """Why a valid template renders no place for a record's values, worded to follow "<root>'s layout for a <type>"."""

    NAMELESS_LEVEL = "renders a folder with no name"
    """A level drops out, or sanitizes to nothing."""

    HIDDEN_LEVEL = "renders a folder starting with a dot, which no location may"
    """A level's name starts with a dot (#680)."""

    TEMPORARY_LEVEL = "renders the root's temporary folder, where no record is put"
    """A level's name is the root's temporary folder's, folding case (#735)."""

    BUCKETS_LAST = "renders no level after {buckets}"
    """The level a ``{buckets}`` buckets dropped out with its optional group (#680)."""


def render_layout(  # pylint: disable=too-many-arguments
    pattern: LocationPattern,
    values: Mapping[str, str],
    fallbacks: Mapping[str, str],
    rules: Sequence[ReplacementRule],
    *,
    temporary_folder: str | None = None,
    keep_name: str = KEEP_NAME,
) -> Placement | LayoutProblem:
    """Render a valid pattern into a place, one segment per level, each replaced and sanitized on its own, its
    ``{buckets}`` levels left out and marked on the place (#680).

    :param pattern: the template as :func:`layout_pattern` parses it, usable (:func:`layout_template_problem`).
    :param values: the record's fields, every placeholder present -- ``{buckets}`` as :func:`layout_values` holds it.
    :param fallbacks: what a blank placeholder outside a group renders as.
    :param rules: the Location Replacements.
    :param temporary_folder: the name of the root's temporary folder, which no level may render (#735); ``None``
        for no root.
    :param keep_name: the record's current name, what a ``*`` level puts there (#746); ``*`` itself for a preview of
        no record.
    :returns: the place, its template empty; or why it has none.
    """
    held = {key: value.replace(LEVEL_SEPARATOR, SEPARATOR_STAND_IN) for key, value in values.items()}
    held_fallbacks = {key: value.replace(LEVEL_SEPARATOR, SEPARATOR_STAND_IN) for key, value in fallbacks.items()}
    segments: list[str] = []
    bucketed: list[int] = []
    for raw in pattern.render(held, held_fallbacks).split(LEVEL_SEPARATOR):
        if raw.strip() == BUCKETS_STAND_IN:
            bucketed.append(len(segments))
            continue
        if raw.strip() == KEEP_STAND_IN:
            # kept as it is, a name no location may have notwithstanding -- but never the temporary folder's (#735)
            if temporary_folder is not None and path_key(keep_name) == path_key(temporary_folder):
                return LayoutProblem.TEMPORARY_LEVEL
            segments.append(keep_name)
            continue
        segment = sanitize_name(apply_location_replacements(raw.replace(SEPARATOR_STAND_IN, LEVEL_SEPARATOR), rules))
        if segment is None:
            return LayoutProblem.NAMELESS_LEVEL
        problem = location_name_problem(segment, temporary_folder=temporary_folder)
        if problem == TEMPORARY_FOLDER_LEVEL_PROBLEM:
            return LayoutProblem.TEMPORARY_LEVEL
        if problem:
            return LayoutProblem.HIDDEN_LEVEL
        segments.append(segment)
    if bucketed and bucketed[-1] == len(segments):
        return LayoutProblem.BUCKETS_LAST
    return Placement(PurePosixPath(*segments), "", tuple(bucketed))
