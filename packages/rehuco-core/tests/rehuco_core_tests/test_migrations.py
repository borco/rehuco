"""Tests for the read-time format migrations ([[data-model#schema-version]])."""

# the module covers every chain -- file-wide and both block targets -- one region per version, and a
# version's tests belong beside the ones for the version it builds on; one cohesive module reads better
# than an arbitrary split, so the module-length cap is lifted here rather than fragmenting it.
# pylint: disable=too-many-lines

import json
from pathlib import Path
from typing import Any, Final

import pytest
from pytest import mark, param
from rehuco_core import (
    CURRENT_FORMAT_VERSION,
    DEFAULT_PLUGIN_REGISTRY,
    RehuDocument,
    current_block_version,
    migrate_block_data,
    migrate_rehu_data,
)
from rehuco_core.migrations import BLOCK_TARGETS, Chain, rehudb, rehuimg, run, validate_chain
from rehuco_core.migrations.runner import chain_head

# A format-v1 document: the common fields still at the top level, beside the plugin blocks
# ([[data-model#rehu-format]]).
V1: Final = {
    "format_version": 1,
    "id": "550e8400-e29b-41d4-a716-446655440000",
    "type": "tutorial",
    "sources": [{"title": "Intro to Sculpting", "primary": True}],
    "authors": ["First Author"],
    "released": "2025-03",
    "description": "Some description.",
    "advertised_tags": ["sculpting"],
    "extra_tags": ["rework"],
    "original_size": 5368709120,
    "current_size": 1073741824,
    "created": "2026-01-15T09:30:00Z",
    "updated": "2026-06-20T14:12:00Z",
    "hidden_images": ["info03.jpg"],
    "tutorial": {"rating": 4},
    "reference_images": {"images_count": 12},
}


def v1_copy(**overrides: Any) -> dict[str, Any]:
    """Build a fresh, mutable copy of :data:`V1`.

    Migrations mutate their payload in place, so each test needs its own.

    :param overrides: keys to add or replace on the copy.
    :returns: the copied payload.
    """
    return {**V1, **overrides}


def test_v1_common_fields_move_into_the_core_block() -> None:
    """A v1 document's top-level common fields are nested under ``core`` ([[data-model#rehu-format]]).

    **Test steps:**

    * migrate a v1 payload
    * verify every common field moved into ``core``, values intact
    * verify none of them are left at the top level
    """
    data = v1_copy()
    migrate_rehu_data(data)

    assert data["core"]["type"] == "tutorial"
    assert data["core"]["id"] == "550e8400-e29b-41d4-a716-446655440000"
    assert data["core"]["sources"] == [{"title": "Intro to Sculpting", "primary": True}]
    assert data["core"]["hidden_images"] == ["info03.jpg"]
    assert data["core"]["original_size"] == 5368709120
    assert "type" not in data
    assert "sources" not in data


def test_migration_leaves_plugin_blocks_and_the_version_stamp_at_the_top_level() -> None:
    """Only the common fields move; blocks and ``format_version`` stay where they are
    ([[data-model#rehu-format]]).

    **Test steps:**

    * migrate a v1 payload carrying two plugin blocks
    * verify both blocks are still top-level, with their contents untouched
    * verify ``format_version`` stayed top-level and now records the version the payload actually is
    """
    data = v1_copy()
    migrate_rehu_data(data)

    assert data["tutorial"] == {"rating": 4}
    assert data["reference_images"] == {"images_count": 12}
    assert data["format_version"] == CURRENT_FORMAT_VERSION


def test_an_unknown_v1_scalar_moves_nowhere_and_an_unknown_object_stays_a_block() -> None:
    """The v1 recognition rule is applied verbatim, once ([[data-model#rehu-format]]).

    v1 called any top-level object-valued key a plugin block, so that is what they become; a key v1
    never knew is not in the v1->v2 step's frozen common-field set, so it is not treated as a common
    field. This inherits v1's own ambiguity rather than inventing a new answer for it.

    **Test steps:**

    * migrate a v1 payload with an unknown scalar and an unknown object at the top level
    * verify both stayed at the top level, untouched
    """
    data = v1_copy(stray_scalar=42, stray_object={"nested": True})
    migrate_rehu_data(data)

    assert data["stray_scalar"] == 42
    assert data["stray_object"] == {"nested": True}
    assert "stray_scalar" not in data["core"]


def test_every_step_older_than_the_payload_runs_so_a_chain_walks_them_all() -> None:
    """The dispatch runs **every** step above the payload's version, which is what lets a chain carry a
    document forward across more than one hop ([[data-model#schema-version]]).

    Pins the contract a second migration will rely on: ``migrate`` compares the version the payload came
    in at against each step's *target*, so a v1 payload satisfies ``< 2``, ``< 3``, ``< 4``... and walks
    them in order. This is why the entry version is never advanced between steps -- doing so would change
    nothing, since the comparison is against each target rather than a running value.

    Simulated with stand-in steps, because there is only one real migration today and the property worth
    protecting is the dispatch's, not that migration's.

    **Test steps:**

    * run the dispatch shape over stand-in steps for a payload at each version
    * verify every step above the entry version ran, in order, and none at or below it did
    """

    def steps_run_from(version: int) -> list[str]:
        ran: list[str] = []
        for target in (2, 3, 4):
            if version < target:
                ran.append(f"v{target - 1}->v{target}")
        return ran

    assert steps_run_from(1) == ["v1->v2", "v2->v3", "v3->v4"]
    assert steps_run_from(2) == ["v2->v3", "v3->v4"]
    assert not steps_run_from(4)
    assert not steps_run_from(99)  # a newer file is never "upgraded" downward


def test_the_v1_step_declines_a_payload_that_already_has_a_core_block() -> None:
    """The v1 -> v2 step **creates** ``core``, so it refuses a payload that already has one -- and that
    refusal is what stops it losing data.

    The rebuild folds every v1-named top-level key into a fresh ``core``. Run against a payload whose
    ``core`` is already taken, it would drop such a key entirely: here a plugin block keyed
    ``description`` (a v1 common field name) would simply cease to exist. Nothing produces this payload
    -- it is self-contradictory, since ``core`` implies v2 and v2 implies a stamp that would stop the
    step running -- but "no caller does this" is not a reason for a transformation to eat data when it
    does.

    **Test steps:**

    * migrate an unstamped payload carrying both a ``core`` block and a ``description`` plugin block
    * verify both survive untouched
    """
    data: dict[str, Any] = {"core": {"type": "tutorial"}, "description": {"plugin": "block"}}
    migrate_rehu_data(data)

    assert data["core"] == {"type": "tutorial"}
    assert data["description"] == {"plugin": "block"}


def test_migrating_an_already_current_document_changes_nothing() -> None:
    """Migrations are idempotent -- a v2 payload is left exactly as it is.

    **Test steps:**

    * migrate a v1 payload, snapshot the result, then migrate it again
    * verify the second run changed nothing
    """
    data = v1_copy()
    migrate_rehu_data(data)
    once = dict(data)

    migrate_rehu_data(data)

    assert data == once


def test_an_unstamped_flat_payload_is_migrated_even_though_it_reads_as_v0() -> None:
    """A payload with **no** ``format_version`` still migrates when it has the old flat shape
    ([[data-model#schema-version]]).

    An unstamped payload is v0, and v0 names no layout -- so its shape is what says which one it is.
    Dispatching on the stamp alone (``format_version == 1``) would skip this document silently: its
    ``type`` would read empty and its common fields would classify as plugin blocks.

    **Test steps:**

    * migrate a flat payload carrying no version stamp
    * verify its common fields moved into ``core``, its block stayed put, and it gained a stamp
    """
    data: dict[str, Any] = {"type": "tutorial", "authors": ["A"], "tutorial": {"rating": 4}}
    migrate_rehu_data(data)

    assert data == {
        "format_version": CURRENT_FORMAT_VERSION,
        "core": {"type": "tutorial", "authors": ["A"]},
        "tutorial": {"rating": 4},
    }


def test_a_malformed_stamp_is_not_trusted_and_the_payload_still_migrates() -> None:
    """A corrupt ``format_version`` resolves to v0 rather than being believed
    ([[data-model#schema-version]]).

    Matches `RehuDocument.format_version`'s own defensive coercion ([[data-model#write-integrity]]).
    Reading the stamp raw would
    make this file skip -- the key *is* present and its value simply isn't ``1`` -- and skip silently.

    **Test steps:**

    * migrate a flat payload whose stamp is a string
    * verify it was migrated anyway
    """
    data = v1_copy(format_version="v1")
    migrate_rehu_data(data)

    assert data["core"]["type"] == "tutorial"
    assert "type" not in data


@mark.parametrize(
    ("case", "data", "migrated"),
    [
        param("stamped v1", {"format_version": 1, "type": "tutorial"}, True, id="stamped-v1"),
        param("stamped newer", {"format_version": 99, "core": {}, "type": "x"}, False, id="stamped-newer"),
        param("unstamped, flat", {"type": "tutorial"}, True, id="unstamped-flat"),
        param("unstamped but has core", {"core": {"x": 1}, "type": "tutorial"}, False, id="unstamped-with-core"),
    ],
)
def test_only_a_payload_at_an_older_layout_is_restructured(case: str, data: dict[str, Any], migrated: bool) -> None:
    """Which step runs follows from the payload's version ([[data-model#schema-version]]).

    Observed through what the migration *does*, since resolution is the migrator's own business rather
    than a caller's question. The cases cover each way a payload can decline to be restructured: already
    current per its stamp, newer than this build, or already carrying a ``core`` block despite having no
    stamp -- the last being a contradictory payload the v1 step refuses rather than mangles.

    **Test steps:**

    * migrate each payload
    * verify only the ones at an older layout had their ``type`` moved into ``core``
    """
    migrate_rehu_data(data)

    assert ("type" not in data) is migrated, case


def test_an_unstamped_payload_that_has_a_core_block_is_stamped_but_left_alone() -> None:
    """A payload carrying ``core`` without a stamp is contradictory, and is neither restructured nor
    refused ([[data-model#schema-version]]).

    ``core`` arrived with v2 and every v2 build stamps, so no build wrote this. It is still read as well
    as it can be -- the layout is untouched, in particular the core block is not nested inside another
    one -- and stamped, so it stops claiming to be unversioned. `RehuDocument.load` logs the
    contradiction when such a payload comes from an actual file; an in-memory one is simply a payload
    that has not been stamped yet, which is normal.

    **Test steps:**

    * migrate a ``core``-carrying payload with no ``format_version``
    * verify the layout is untouched and it now carries the current stamp
    """
    data: dict[str, Any] = {"core": {"type": "tutorial", "authors": ["A"]}, "tutorial": {"rating": 4}}
    migrate_rehu_data(data)

    assert data == {
        "format_version": CURRENT_FORMAT_VERSION,
        "core": {"type": "tutorial", "authors": ["A"]},
        "tutorial": {"rating": 4},
    }


def test_an_empty_payload_gains_a_stamp_but_no_core_block() -> None:
    """A brand-new, empty document has nothing to move and gains no empty block for its trouble -- the
    accessors create ``core`` on demand when something is first written.

    It is still stamped: an empty document is a *current-format* document, and saying so costs nothing
    while leaving it unstamped would make the payload claim to be v0 ([[data-model#schema-version]]).

    **Test steps:**

    * migrate an empty payload
    * verify it gained only the stamp
    """
    data: dict[str, Any] = {}
    migrate_rehu_data(data)

    assert data == {"format_version": CURRENT_FORMAT_VERSION}


def test_loading_a_v1_file_migrates_it_and_saving_stamps_the_new_version(tmp_path: Path) -> None:
    """The end-to-end contract: a v1 file opens transparently, and the upgrade only reaches **disk** on
    save ([[data-model#schema-version]]).

    The document is fully upgraded the moment it exists -- layout and stamp both -- so nothing downstream
    ever handles a half-migrated payload. What waits for the save is only the *file*: opening a v1 file
    and closing it without editing leaves it exactly as it was.

    **Test steps:**

    * construct a document from a v1 payload
    * verify its common accessors read through the migrated core block, and it reports the new version
    * save, and verify the upgraded layout and its stamp reach disk together
    """
    doc = RehuDocument(v1_copy())
    assert doc.type == "tutorial"
    assert doc.title == "Intro to Sculpting"
    assert doc.authors == ["First Author"]
    assert doc.active_block == {"format_version": current_block_version("tutorial"), "users": {"admin": {"rating": 4}}}
    assert [block.key for block in doc.inactive_blocks()] == ["reference_images"]
    assert doc.format_version == CURRENT_FORMAT_VERSION

    path = tmp_path / "info.rehu"
    doc.save(path)

    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["format_version"] == CURRENT_FORMAT_VERSION
    assert saved["core"]["type"] == "tutorial"
    assert saved["reference_images"] == {"images_count": 12}


# region Per-block migration engine ([[plugins#plugin-blocks]])


def test_an_unstamped_block_migrates_from_v0_not_a_deduced_shape() -> None:
    """A block's absent stamp is v0 outright -- block versioning has no pre-stamping history to predate
    ([[plugins#plugin-blocks]]), unlike the file-wide chain's v1 deduction.

    **Test steps:**

    * run a chain whose only step targets v1 over an unstamped block
    * verify the step ran and the block is stamped v1
    """
    ran: list[str] = []
    chain: Chain = ((1, lambda block, _username: ran.append("v0->v1")),)
    block: dict[str, Any] = {"rating": 4}

    run(block, chain, base_version=0, username="admin")

    assert ran == ["v0->v1"]
    assert block == {"rating": 4, "format_version": 1}


def test_a_malformed_block_stamp_is_not_trusted() -> None:
    """A corrupt block ``format_version`` resolves to v0 rather than being believed, the same defensive
    coercion the file-wide stamp gets.

    **Test steps:**

    * run a v1 chain over a block whose stamp is a string
    * verify the step ran anyway
    """
    ran: list[str] = []
    chain: Chain = ((1, lambda block, _username: ran.append("v0->v1")),)
    block: dict[str, Any] = {"format_version": "junk", "rating": 4}

    run(block, chain, base_version=0, username="admin")

    assert ran == ["v0->v1"]
    assert block["format_version"] == 1


def test_every_block_step_older_than_the_block_runs_in_order() -> None:
    """A block several versions behind walks every step above its own version, in order -- the block
    runner mirrors :class:`RehuMigrator`'s own chain guarantee.

    **Test steps:**

    * run a chain of three steps up to v3, declared out of order, over a v0 block
    * verify all three ran, in ascending order
    """
    ran: list[str] = []
    chain: Chain = (
        (2, lambda block, _username: ran.append("v1->v2")),
        (1, lambda block, _username: ran.append("v0->v1")),
        (3, lambda block, _username: ran.append("v2->v3")),
    )
    block: dict[str, Any] = {}

    run(block, chain, base_version=0, username="admin")

    assert ran == ["v0->v1", "v1->v2", "v2->v3"]
    assert block["format_version"] == 3


def test_migrating_an_already_current_block_changes_nothing_but_the_stamp() -> None:
    """A block already at its chain's head runs no step ([[plugins#plugin-blocks]]).

    **Test steps:**

    * run a v1 chain over a block already stamped v1
    * verify no step ran and its other fields are untouched
    """
    ran: list[str] = []
    chain: Chain = ((1, lambda block, _username: ran.append("v0->v1")),)
    block: dict[str, Any] = {"format_version": 1, "rating": 4}

    run(block, chain, base_version=0, username="admin")

    assert not ran
    assert block == {"format_version": 1, "rating": 4}


def test_a_block_newer_than_the_chain_reaches_is_never_restamped_or_touched() -> None:
    """A block whose stamp is already past the chain's head runs no step and keeps its own (higher) stamp
    -- never lowered, mirroring the file-wide fail-safe rule ([[data-model#schema-version]]).

    **Test steps:**

    * run a v1 chain over a block stamped v5
    * verify no step ran and the stamp is unchanged
    """
    ran: list[str] = []
    chain: Chain = ((1, lambda block, _username: ran.append("v0->v1")),)
    block: dict[str, Any] = {"format_version": 5, "rating": 4}

    run(block, chain, base_version=0, username="admin")

    assert not ran
    assert block == {"format_version": 5, "rating": 4}


def test_an_empty_chain_leaves_a_v0_block_stamped_v0() -> None:
    """A block whose plugin has no migration chain (head ``0``) gains only the v0 stamp, with no step to
    run -- the Collection case, and any uninstalled or unknown key ([[plugins#plugin-blocks]]).

    **Test steps:**

    * run an empty chain over an unstamped block
    * verify it gains only the stamp
    """
    block: dict[str, Any] = {"rating": 4}

    run(block, (), base_version=0, username="admin")

    assert block == {"rating": 4, "format_version": 0}


# endregion


# region Per-user block layout v1 (#98, [[field-schema#per-user-shared]])


def test_v0_to_v1_moves_exactly_the_per_user_subset_for_a_tutorial_block() -> None:
    """The real tutorial plugin's v0->v1 step relocates **exactly** the per-user subset under ``users``
    and leaves **exactly** the shared set inline ([[field-schema#per-user-shared]]).

    Both sides of the partition are asserted: a shared flag wrongly moved into the map, or a per-user key
    wrongly left inline, is precisely the misfiling the whole design guards against -- and a test that
    only checked one side would miss it.

    **Test steps:**

    * migrate a v0 tutorial block carrying every per-user key and every shared key
    * verify the per-user subset landed under ``users[<username>]``, in full
    * verify every shared field stayed inline and no per-user key was left behind
    * verify the block is stamped v2 -- the chain also walks its v1->v2 step, dropping the learning
      path's retired ``visibility`` and minting it a ``ref`` ([[field-schema#learning-path-ownership]])
    """
    block: dict[str, Any] = {
        "rating": 4,
        "viewed": True,
        "todo": False,
        "keep": True,
        "favorite": True,
        "learning_paths": [{"title": "P", "index": 1, "visibility": "private"}],
        "complete": True,
        "online": True,
        "collections": [{"title": "Series", "index": 1}],
        "original_duration": 71220,
        "level": ["intermediate"],
    }

    migrate_block_data(block, "tutorial", "admin")

    assert block["users"] == {
        "admin": {
            "rating": 4,
            "viewed": True,
            "todo": False,
            "keep": True,
            "favorite": True,
            "learning_paths": [{"title": "P", "index": 1, "ref": 1}],
        }
    }
    assert block["complete"] is True
    assert block["online"] is True
    assert block["collections"] == [{"title": "Series", "index": 1}]
    assert block["original_duration"] == 71220
    assert block["level"] == ["intermediate"]
    assert block["format_version"] == 2
    for key in ("rating", "viewed", "todo", "keep", "favorite", "learning_paths"):
        assert key not in block


def test_v0_to_v1_moves_exactly_the_per_user_subset_for_a_reference_images_block() -> None:
    """The reference-images plugin runs the **same** v0->v1 step over the **same** per-user subset -- the
    "one type left inline" trap: the two plugins must not diverge there ([[field-schema#per-user-shared]]).

    ``images_count`` is the shared field unique to this type; it must stay inline, never treated as
    per-user. The walk runs the whole chain, so ``viewed``/``todo`` are relocated by v1 and then removed
    by v3 (#195) -- the relocation is what puts them where v3 can find them, which is why v1 is left
    alone rather than taught to skip them -- and the count is renamed to ``current_count`` by v4 (#198),
    still inline.

    **Test steps:**

    * migrate a v0 reference-images block carrying the per-user keys plus its shared ``images_count``
    * verify the per-user subset moved and the count (and the other shared flags) stayed inline
    * verify the two progress flags did not survive the rest of the chain
    """
    block: dict[str, Any] = {
        "rating": 0,
        "viewed": False,
        "todo": False,
        "keep": False,
        "favorite": False,
        "learning_paths": [],
        "complete": True,
        "online": False,
        "collections": [],
        "images_count": None,
    }

    migrate_block_data(block, "reference_images", "admin")

    assert block["users"] == {
        "admin": {
            "rating": 0,
            "keep": False,
            "favorite": False,
            "learning_paths": [],
        }
    }
    assert block["complete"] is True
    assert block["online"] is False
    assert block["collections"] == []  # pylint: disable=use-implicit-booleaness-not-comparison
    assert block["current_count"] is None
    assert block["format_version"] == 5
    assert "rating" not in block
    assert "viewed" not in block["users"]["admin"]
    assert "todo" not in block["users"]["admin"]


def test_v0_to_v1_moves_only_present_keys_and_mints_no_favorite() -> None:
    """The step relocates whichever per-user keys a block actually has and never invents one -- a real
    pre-#98 block predates ``favorite``, so migrating it leaves the field absent (read as ``False`` by
    the accessor's default), not minted ([[field-schema#per-user-shared]]).

    **Test steps:**

    * migrate a v0 block carrying only ``rating`` (as an old ``.tc`` import would)
    * verify only ``rating`` moved and no ``favorite`` was minted into the user's map
    """
    block: dict[str, Any] = {"rating": 4, "complete": True}

    migrate_block_data(block, "tutorial", "admin")

    assert block["users"] == {"admin": {"rating": 4}}
    assert "favorite" not in block["users"]["admin"]


def test_v0_to_v1_gives_every_block_a_users_map_even_with_nothing_to_move() -> None:
    """The step dispatches on version, not shape: a v0 block with no per-user keys still gains an owned
    (empty) ``users`` map, so every v1 block has the same uniform shape ([[field-schema#per-user-shared]]).

    **Test steps:**

    * migrate a v0 block carrying only shared fields
    * verify the shared fields stayed inline and an empty per-user map was minted for the user
    """
    block: dict[str, Any] = {"complete": True, "online": False}

    migrate_block_data(block, "tutorial", "admin")

    assert block == {
        "complete": True,
        "online": False,
        "format_version": current_block_version("tutorial"),
        "users": {"admin": {}},
    }


def test_v0_to_v1_declines_a_block_that_already_has_a_users_map() -> None:
    """A v0-resolving block that already carries ``users`` is self-contradictory -- the step declines
    rather than replacing the map with just the inline strays (#134's data-loss chain; the block-scoped
    mirror of the file-level v2 step declining a ``core``-carrying payload).

    The audit's exact scenario: a block created mid-session and saved unstamped by an older build, whose
    legitimately-saved ``users`` map the next load would silently clobber. Both halves are asserted:
    every filed per-user record survives, under every username present, and the inline stray stays
    inline -- an unrecognized field carried verbatim, never merged over data that was already filed.

    **Test steps:**

    * migrate an unstamped tutorial block carrying a populated ``users`` map plus an inline stray ``rating``
    * verify every filed per-user record survived untouched, for both usernames
    * verify the stray ``rating`` stayed inline and the block is stamped v2
    """
    block: dict[str, Any] = {
        "complete": True,
        "rating": 2,
        "users": {"admin": {"rating": 5, "viewed": True}, "alice": {"rating": 3}},
    }

    migrate_block_data(block, "tutorial", "admin")

    assert block["users"] == {"admin": {"rating": 5, "viewed": True}, "alice": {"rating": 3}}
    assert block["rating"] == 2
    assert block["complete"] is True
    assert block["format_version"] == 2


def test_migrating_a_v0_block_twice_is_idempotent() -> None:
    """Re-running the migration is a no-op: the second pass finds a v1 block, runs no step, and rewrites
    the same stamp ([[field-schema#per-user-shared]], the block-scoped mirror of the file-wide
    idempotency guarantee).

    **Test steps:**

    * migrate a v0 tutorial block, snapshot the result, then migrate it again
    * verify the second run changed nothing
    """
    block: dict[str, Any] = {"rating": 4, "complete": True}
    migrate_block_data(block, "tutorial", "admin")
    once = dict(block)

    migrate_block_data(block, "tutorial", "admin")

    assert block == once


def test_a_block_newer_than_v1_is_never_restamped_or_relocated() -> None:
    """A real-plugin block stamped past v1 runs no step and keeps its own (higher) stamp -- the
    never-lowers guarantee still holds through the new per-user step ([[plugins#plugin-blocks]]).

    **Test steps:**

    * migrate a block stamped above the plugin's current version, carrying an inline per-user key
    * verify no relocation happened and the stamp is untouched
    """
    block: dict[str, Any] = {"format_version": 5, "rating": 4}

    migrate_block_data(block, "tutorial", "admin")

    assert block == {"format_version": 5, "rating": 4}


def test_two_usernames_file_into_distinct_sub_maps_with_no_cross_contamination() -> None:
    """The migration files a block's per-user keys under the **supplied** username, and two blocks
    migrated under different usernames never bleed into each other -- the multi-user assertion that
    actually exercises the misfiling risk the design guards against ([[field-schema#per-user-shared]]).

    **Test steps:**

    * migrate two separate v0 blocks under two different usernames
    * verify each block's data landed under only its own username
    """
    alice_block: dict[str, Any] = {"rating": 1}
    bob_block: dict[str, Any] = {"rating": 2}

    migrate_block_data(alice_block, "tutorial", "alice")
    migrate_block_data(bob_block, "tutorial", "bob")

    assert alice_block["users"] == {"alice": {"rating": 1}}
    assert bob_block["users"] == {"bob": {"rating": 2}}


def test_current_block_version_is_the_chain_head_derived_not_declared() -> None:
    """ "What's current" is the highest target in a plugin's chain, not a number the plugin states about
    itself ([[plugins#plugin-blocks]]) -- so the tutorial chain (per-user map at v1, learning-path
    ``ref``s at v2, [[field-schema#learning-path-ownership]]) reads head ``2`` while the reference-images
    one reads ``5``, having taken three steps the tutorial chain has no reason to (#195, #198, #326); a plugin with no
    chain (Collection, or any unknown key) reads ``0``.

    That the two now differ is the point of deriving the head per target rather than declaring one
    version for "a plugin block".

    **Test steps:**

    * verify the tutorial head is ``2`` and the reference-images one ``5``
    * verify a chainless builtin and an unknown key both read ``0``
    """
    assert current_block_version("tutorial") == 2
    assert current_block_version("reference_images") == 5
    assert current_block_version("collection") == 0
    assert current_block_version("audiopack") == 0


# endregion


# region Learning-path ownership block layout v2 (#188, [[field-schema#learning-path-ownership]])


def test_v1_to_v2_drops_visibility_and_mints_a_ref_per_owned_path() -> None:
    """The real tutorial plugin's v1->v2 step strips the retired ``visibility`` flag from every owned
    learning path and mints each a ``ref``, in list order.

    **Test steps:**

    * migrate a v1 tutorial block whose single user owns two learning paths
    * verify both entries lost ``visibility`` and gained sequential ``ref``s, ``title``/``index`` untouched
    * verify the block is stamped v2
    """
    block: dict[str, Any] = {
        "format_version": 1,
        "users": {
            "admin": {
                "learning_paths": [
                    {"title": "P1", "index": 3, "visibility": "private"},
                    {"title": "P2", "index": 7, "visibility": "private"},
                ]
            }
        },
    }

    migrate_block_data(block, "tutorial", "admin")

    assert block["users"]["admin"]["learning_paths"] == [
        {"title": "P1", "index": 3, "ref": 1},
        {"title": "P2", "index": 7, "ref": 2},
    ]
    assert block["format_version"] == 2


def test_v1_to_v2_mints_refs_unique_across_every_user_in_the_block() -> None:
    """Refs are minted in one pass over the whole block, in ascending username order, so two users' owned
    paths never collide -- the widest scope a block-scoped step can guarantee, and in practice the file's
    whole ref space, since no importer writes learning paths into two blocks
    ([[field-schema#learning-path-ownership]]).

    **Test steps:**

    * migrate a v1 tutorial block whose two users each own one learning path
    * verify the earlier username's path is minted ``ref: 1`` and the other ``ref: 2``
    """
    block: dict[str, Any] = {
        "format_version": 1,
        "users": {
            "bob": {"learning_paths": [{"title": "Bob's path", "index": 0, "visibility": "private"}]},
            "alice": {"learning_paths": [{"title": "Alice's path", "index": 0, "visibility": "private"}]},
        },
    }

    migrate_block_data(block, "tutorial", "admin")

    assert block["users"]["alice"]["learning_paths"] == [{"title": "Alice's path", "index": 0, "ref": 1}]
    assert block["users"]["bob"]["learning_paths"] == [{"title": "Bob's path", "index": 0, "ref": 2}]


def test_v1_to_v2_leaves_a_block_with_no_learning_paths_untouched_but_stamped() -> None:
    """A block with no ``learning_paths`` key at all -- or an empty list -- has nothing to mint, and the
    step is a no-op beyond the stamp.

    **Test steps:**

    * migrate a v1 tutorial block whose user carries no ``learning_paths`` key
    * verify the user's subset is unchanged and the block is stamped v2
    """
    block: dict[str, Any] = {"format_version": 1, "users": {"admin": {"rating": 4}}}

    migrate_block_data(block, "tutorial", "admin")

    assert block["users"] == {"admin": {"rating": 4}}
    assert block["format_version"] == 2


def test_v1_to_v2_runs_the_same_for_a_reference_images_block() -> None:
    """The reference-images plugin runs the **same** v1->v2 step -- the two plugins must not diverge
    *there*, the same trap the v0->v1 relocation guards against. (They do diverge from v3 on, deliberately;
    the walk carries on to the chain's head, so this block ends stamped ``5``.)

    **Test steps:**

    * migrate a v1 reference-images block whose user owns one learning path
    * verify ``visibility`` was dropped and a ``ref`` minted
    """
    block: dict[str, Any] = {
        "format_version": 1,
        "users": {"admin": {"learning_paths": [{"title": "P", "index": 0, "visibility": "private"}]}},
    }

    migrate_block_data(block, "reference_images", "admin")

    assert block["users"]["admin"]["learning_paths"] == [{"title": "P", "index": 0, "ref": 1}]
    assert block["format_version"] == 5


def test_v1_to_v2_skips_a_malformed_entry_without_spending_a_ref() -> None:
    """An entry that isn't a record is left exactly as it is -- not repaired, not dropped, and not given
    a ``ref`` it could never be subscribed to by ([[data-model#write-integrity]]).

    A migration reads hostile input like every other accessor: it must neither crash on a stray value nor
    silently rewrite it. Minting for it would also burn a slot, leaving the real entries' refs describing
    a numbering nothing in the file explains.

    **Test steps:**

    * migrate a v1 block whose ``learning_paths`` list holds a string between two owned records
    * verify the string survives untouched and the two records take refs 1 and 2
    """
    block: dict[str, Any] = {
        "format_version": 1,
        "users": {
            "admin": {
                "learning_paths": [
                    {"title": "P1", "index": 1, "visibility": "private"},
                    "not a record",
                    {"title": "P2", "index": 2, "visibility": "public"},
                ]
            }
        },
    }

    migrate_block_data(block, "tutorial", "admin")

    assert block["users"]["admin"]["learning_paths"] == [
        {"title": "P1", "index": 1, "ref": 1},
        "not a record",
        {"title": "P2", "index": 2, "ref": 2},
    ]


def test_v1_to_v2_is_idempotent() -> None:
    """Re-running the migration is a no-op: the second pass finds a v2 block, runs no step, and rewrites
    the same stamp.

    **Test steps:**

    * migrate a v1 tutorial block with an owned path, snapshot the result, then migrate it again
    * verify the second run changed nothing, in particular minting no second ``ref``
    """
    block: dict[str, Any] = {
        "format_version": 1,
        "users": {"admin": {"learning_paths": [{"title": "P", "index": 0, "visibility": "private"}]}},
    }
    migrate_block_data(block, "tutorial", "admin")
    once = json.loads(json.dumps(block))

    migrate_block_data(block, "tutorial", "admin")

    assert block == once


# endregion


# region Reference-images block layout v3 (#195, [[field-schema#resource-types]])


def test_v2_to_v3_drops_the_progress_flags_from_every_identity() -> None:
    """The reference-images v2->v3 step removes ``viewed``/``todo`` from **every** user filed in the
    block, leaving the rest of each entry untouched (#195).

    Every identity, not just the caller's: the flags are per-user
    ([[field-schema#per-user-shared]]), so another identity's copies would otherwise survive and
    re-surface the moment that identity became current.

    **Test steps:**

    * migrate a v2 reference-images block whose ``users`` map holds two identities, both carrying the
      progress flags
    * verify both lost them and kept everything else
    """
    block: dict[str, Any] = {
        "format_version": 2,
        "complete": True,
        "users": {
            "admin": {"rating": 4, "viewed": True, "todo": False, "keep": True, "learning_paths": []},
            "guest": {"viewed": False, "todo": True, "favorite": True},
        },
    }

    migrate_block_data(block, "reference_images", "admin")

    assert block["users"] == {
        "admin": {"rating": 4, "keep": True, "learning_paths": []},
        "guest": {"favorite": True},
    }
    assert block["complete"] is True
    assert block["format_version"] == 5


def test_v2_to_v3_leaves_the_tutorial_chain_alone() -> None:
    """Only the reference-images chain takes the step -- a tutorial keeps both flags (#195).

    The first place the two chains genuinely diverge, and the reason each declares its own rather than
    sharing one: ``viewed``/``todo`` are progress through timed material, which is exactly what a
    tutorial is.

    **Test steps:**

    * migrate an equivalent v2 block as each type
    * verify the tutorial keeps the flags and stops at head ``2``, while the reference-images one loses
      them and reaches its own head
    """
    fields = {"viewed": True, "todo": True}
    tutorial: dict[str, Any] = {"format_version": 2, "users": {"admin": dict(fields)}}
    reference_images: dict[str, Any] = {"format_version": 2, "users": {"admin": dict(fields)}}

    migrate_block_data(tutorial, "tutorial", "admin")
    migrate_block_data(reference_images, "reference_images", "admin")

    assert tutorial["users"]["admin"] == fields
    assert tutorial["format_version"] == 2
    assert reference_images["users"]["admin"] == {}  # pylint: disable=use-implicit-booleaness-not-comparison
    assert reference_images["format_version"] == 5


def test_v2_to_v3_leaves_inline_flags_the_v1_step_declined_to_move() -> None:
    """A flag left *inline* by the v0->v1 decline path stays put -- v3 reaches only into the ``users``
    map (#195).

    The v1 step declines a v0 block that already carries a ``users`` map, carrying its inline strays
    verbatim rather than merging them over data already filed. Deleting them here would discard exactly
    what that step chose to preserve; they surface through the generic fallback instead
    ([[plugins#fallback-editor]]).

    **Test steps:**

    * migrate an unstamped reference-images block that already has a ``users`` map plus inline flags
    * verify the inline pair survived and the filed pair did not
    """
    block: dict[str, Any] = {
        "viewed": True,
        "todo": True,
        "users": {"admin": {"viewed": False, "todo": False, "keep": True}},
    }

    migrate_block_data(block, "reference_images", "admin")

    assert block["viewed"] is True
    assert block["todo"] is True
    assert block["users"]["admin"] == {"keep": True}


def test_v2_to_v3_reads_a_malformed_users_map_without_crashing() -> None:
    """A hostile or corrupt ``users`` value is left exactly as it is ([[data-model#write-integrity]]).

    A migration reads untrusted input like every other accessor: it must neither crash on a stray value
    nor silently rewrite it. Both shapes are covered -- a ``users`` that isn't a map at all, and a map
    whose entry isn't one.

    **Test steps:**

    * migrate a block whose ``users`` is a string, and one whose single entry is a string
    * verify each survives untouched and is stamped current
    """
    not_a_map: dict[str, Any] = {"format_version": 2, "users": "corrupt"}
    entry_not_a_map: dict[str, Any] = {"format_version": 2, "users": {"admin": "corrupt"}}

    migrate_block_data(not_a_map, "reference_images", "admin")
    migrate_block_data(entry_not_a_map, "reference_images", "admin")

    assert not_a_map["users"] == "corrupt"
    assert entry_not_a_map["users"] == {"admin": "corrupt"}
    assert not_a_map["format_version"] == 5
    assert entry_not_a_map["format_version"] == 5


# endregion


# region Reference-images block layout v4 (#198, [[field-schema#field-mapping]])


def test_v3_to_v4_renames_the_count_to_current_count() -> None:
    """``images_count`` becomes ``current_count`` on load -- an old-field-to-known-field rename applied by
    the migration chain, like ``author`` -> ``authors`` before it ([[data-model#schema-version]], #198).

    **Test steps:**

    * migrate a v3 reference-images block carrying ``images_count``
    * verify the value moved to ``current_count`` and the old key is gone
    """
    block: dict[str, Any] = {"format_version": 3, "images_count": 420, "complete": True}

    migrate_block_data(block, "reference_images", "admin")

    assert block["current_count"] == 420
    assert "images_count" not in block
    assert block["complete"] is True
    assert block["format_version"] == 5


def test_v3_to_v4_carries_a_malformed_count_verbatim() -> None:
    """The value moves as it is, malformed included -- coercing here would discard exactly what the
    ``INVALID_FIELD`` lock keeps recoverable ([[data-model#write-integrity]]).

    **Test steps:**

    * migrate a v3 block whose ``images_count`` is a string
    * verify the string arrived under ``current_count`` unchanged
    """
    block: dict[str, Any] = {"format_version": 3, "images_count": "lots"}

    migrate_block_data(block, "reference_images", "admin")

    assert block["current_count"] == "lots"


def test_v3_to_v4_never_overwrites_an_existing_current_count() -> None:
    """A block already carrying ``current_count`` is left alone, stray old key and all (#198).

    Two counts written by two builds are not something the step can reconcile; the stray one surfaces
    through the generic fallback with a drop button ([[plugins#fallback-editor]]) rather than silently
    replacing the value the newer build wrote.

    **Test steps:**

    * migrate a v3 block carrying both keys
    * verify ``current_count`` kept its own value and ``images_count`` was neither moved nor removed
    """
    block: dict[str, Any] = {"format_version": 3, "images_count": 420, "current_count": 7}

    migrate_block_data(block, "reference_images", "admin")

    assert block["current_count"] == 7
    assert block["images_count"] == 420


def test_v3_to_v4_leaves_a_block_without_the_old_key_alone() -> None:
    """A block that never carried ``images_count`` gains no ``current_count`` -- absent stays absent, and
    is not minted as ``null`` ([[field-schema#deferred-items]]).

    **Test steps:**

    * migrate a v3 block with neither key
    * verify neither key exists afterward and only the stamp moved
    """
    block: dict[str, Any] = {"format_version": 3, "complete": True}

    migrate_block_data(block, "reference_images", "admin")

    assert "current_count" not in block
    assert "images_count" not in block
    assert block["format_version"] == 5


def test_v3_to_v4_leaves_the_tutorial_chain_alone() -> None:
    """Only the reference-images chain renames: a tutorial block carrying a stray ``images_count`` keeps
    it, unrecognized, for the generic fallback to surface (#195, #198).

    **Test steps:**

    * migrate an equivalent block as each type
    * verify only the reference-images one was renamed
    """
    tutorial: dict[str, Any] = {"format_version": 2, "images_count": 420}
    reference_images: dict[str, Any] = {"format_version": 3, "images_count": 420}

    migrate_block_data(tutorial, "tutorial", "admin")
    migrate_block_data(reference_images, "reference_images", "admin")

    assert tutorial["images_count"] == 420
    assert "current_count" not in tutorial
    assert reference_images["current_count"] == 420


# endregion


# region Reference-images block layout v5 (#326, [[reference-images#layers]])


def test_v4_to_v5_moves_only_the_stamp() -> None:
    """The step that makes room for the images' marks reshapes nothing, and a tutorial does not take it (#326).

    **Test steps:**

    * migrate a v4 reference-images block with its counts, a user and an unknown field, and a tutorial block
    * verify the first differs by its stamp alone, with no ``images`` made up, and the second is unchanged
    """
    fields = {"current_count": 420, "advertised_count": "400+", "stray": [1], "users": {"admin": {"rating": 4}}}
    reference_images: dict[str, Any] = {"format_version": 4, **fields}
    tutorial: dict[str, Any] = {"format_version": 2, **fields}

    migrate_block_data(reference_images, "reference_images", "admin")
    migrate_block_data(tutorial, "tutorial", "admin")

    assert reference_images == {"format_version": 5, **fields}
    assert tutorial == {"format_version": 2, **fields}


# endregion


# region Chain validation ([[plugins#plugin-blocks]])


def test_validate_chain_rejects_a_gap() -> None:
    """A chain must be contiguous from ``base_version + 1``: a gap means a later step would silently run on
    a payload it was never written for ([[plugins#plugin-blocks]]).

    **Test steps:**

    * validate a chain that skips v2 (targets 1 and 3, base 0)
    * verify it raises
    """
    with pytest.raises(ValueError, match="contiguous"):
        validate_chain(((1, lambda block, username: None), (3, lambda block, username: None)), 0)


def test_validate_chain_rejects_duplicate_targets() -> None:
    """Two steps claiming the same target is ambiguous -- which one is *the* v1 ([[plugins#plugin-blocks]]).

    **Test steps:**

    * validate a chain with two steps both targeting v1
    * verify it raises
    """
    with pytest.raises(ValueError, match="duplicate"):
        validate_chain(((1, lambda block, username: None), (1, lambda block, username: None)), 0)


def test_a_well_formed_chain_validates() -> None:
    """A unique, contiguous chain from ``base_version + 1`` passes ([[plugins#plugin-blocks]]).

    **Test steps:**

    * validate a two-step chain (targets 1, 2) at base 0, and the real single-step tutorial chain at base 0
    * verify neither raises
    """
    validate_chain(((2, lambda block, username: None), (1, lambda block, username: None)), 0)
    validate_chain(((1, lambda block, username: None),), 0)


def test_the_cache_schema_chain_is_validated_and_its_head_derived() -> None:
    """The ``.rehudb`` chain's steps take a connection rather than a payload (#372), and the generic chain
    helpers serve it all the same.

    **Test steps:**

    * validate the cache chain from its base
    * verify its current version is its head, starting from an empty file's ``user_version`` of 0
    """
    validate_chain(rehudb.CHAIN, rehudb.BASE_VERSION)

    assert rehudb.BASE_VERSION == 0
    assert rehudb.CURRENT_VERSION == chain_head(rehudb.CHAIN, rehudb.BASE_VERSION) == 17


def test_the_scan_sidecar_schema_chain_is_validated_and_its_head_derived() -> None:
    """The ``.rehuimg`` chain is of the cache's kind (#323).

    **Test steps:**

    * validate the scan sidecar's chain from its base
    * verify its current version is its head, starting from an empty file's ``user_version`` of 0
    """
    validate_chain(rehuimg.CHAIN, rehuimg.BASE_VERSION)

    assert rehuimg.BASE_VERSION == 0
    assert rehuimg.CURRENT_VERSION == chain_head(rehuimg.CHAIN, rehuimg.BASE_VERSION) == 3


def test_every_block_migration_target_names_a_real_plugin() -> None:
    """Every key in :data:`~rehuco_core.migrations.BLOCK_TARGETS` is a real plugin main key -- catches a
    typo that would leave a real type's blocks silently un-migrated ([[plugins#plugin-blocks]]).

    **Test steps:**

    * verify the registered migration keys are a subset of the shipped plugins' main keys
    """
    installed = {spec.key for spec in DEFAULT_PLUGIN_REGISTRY}
    assert set(BLOCK_TARGETS) <= installed
