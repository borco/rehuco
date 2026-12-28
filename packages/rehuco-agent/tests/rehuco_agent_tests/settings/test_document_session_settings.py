"""Tests for DocumentSessionSettings: LRU-capped per-file open/state bookkeeping ([[implementation-plan]] #21).

The session lives in a JSON file (#404); conftest's autouse ``state_files`` keeps it in memory, so persistence is
exercised end-to-end without ever touching real storage.
"""

# unsupported-assignment-operation: a false positive on plain dicts, seen once a module imports QtCore
# pylint: disable=unsupported-assignment-operation

import json
from collections import OrderedDict
from pathlib import Path
from typing import Final
from unittest.mock import patch
from uuid import UUID

from PySide6.QtCore import QSettings
from pytest import mark
from rehuco_agent.settings.document_session_settings import (
    MAXIMUM_REMEMBERED_FILES,
    SESSION_VERSION,
    DocumentSessionSettings,
    SessionKey,
    copy_session,
    is_shared_session_taken,
    set_shared_session_taken,
    shared_session_path,
)
from rehuco_agent.settings.maximized_view import CURATED_SET, LIGHTBOX_KIND, PLAYER_KIND, MaximizedView

from rehuco_agent_tests.conftest import MemoryStateFiles

FIRST: Final = Path.cwd() / "fake" / "first.rehu"
SECOND: Final = Path.cwd() / "fake" / "second.rehu"
THIRD: Final = Path.cwd() / "fake" / "third.rehu"

CATALOG: Final = UUID("11111111-1111-4111-8111-111111111111")
OTHER_CATALOG: Final = UUID("22222222-2222-4222-8222-222222222222")
SESSION: Final = SessionKey(CATALOG, "ana")


# region whose session it is (#798)


def test_each_catalog_and_user_has_a_file_of_its_own() -> None:
    """A session's file is named by the catalog and the user, and by the user alone with no catalog open.

    **Test steps:**

    * ask for the files of two users in one catalog, of one in another catalog, and of one with no catalog
    * verify each is a different file, the catalog ones beside the catalogs' own state
    * verify a name that folds alike names the same one
    """
    folder = shared_session_path().parent

    assert SESSION.path == folder / "catalogs" / f"{CATALOG}.user-ana.session.json"
    assert SessionKey(CATALOG, "bob").path == folder / "catalogs" / f"{CATALOG}.user-bob.session.json"
    assert SessionKey(OTHER_CATALOG, "ana").path == folder / "catalogs" / f"{OTHER_CATALOG}.user-ana.session.json"
    assert SessionKey(None, "ana").path == folder / "document-session.user-ana.json"
    assert SessionKey(CATALOG, "Ana").path == SESSION.path


def test_a_copied_session_is_apart_from_the_original() -> None:
    """A copy holds what the original held, and keeps it whatever the original does next (#730).

    **Test steps:**

    * save a session, copy it, and save the original empty
    * verify the copy still holds the document
    """
    copied = SessionKey(OTHER_CATALOG, "ana")
    session = DocumentSessionSettings()
    session.items[FIRST] = DocumentSessionSettings.Item(open=True, state=b"first")
    session.save(SESSION.path)

    copy_session(SESSION, copied)
    DocumentSessionSettings().save(SESSION.path)

    loaded = DocumentSessionSettings()
    loaded.load(copied.path)
    assert loaded.items == session.items


def test_copying_a_session_never_saved_writes_nothing(state_files: MemoryStateFiles) -> None:
    """**Test steps:**

    * copy a session with no file
    * verify none was written
    """
    copy_session(SESSION, SessionKey(OTHER_CATALOG, "ana"))

    assert not state_files.files


def test_the_shared_session_is_taken_once(tmp_path: Path) -> None:
    """That the one session of 0.5.2 was taken is a setting, so a later start does not read it again.

    **Test steps:**

    * verify new settings say it was not, say it was, and verify settings read from the same file agree
    """
    file = str(tmp_path / "settings.ini")
    settings = QSettings(file, QSettings.Format.IniFormat)
    assert not is_shared_session_taken(settings)

    set_shared_session_taken(settings)
    settings.sync()

    assert is_shared_session_taken(QSettings(file, QSettings.Format.IniFormat))


def test_the_open_paths_end_with_the_preview() -> None:
    """**Test steps:**

    * seed an open document, a closed one and a preview
    * verify the open one and the preview's are named, in that order
    """
    session = DocumentSessionSettings()
    session.items[FIRST] = DocumentSessionSettings.Item(open=True)
    session.items[SECOND] = DocumentSessionSettings.Item(open=False)
    assert session.open_paths == (FIRST,)

    session.preview = DocumentSessionSettings.Preview(THIRD, "Preview-1", DocumentSessionSettings.Item(open=True))

    assert session.open_paths == (FIRST, THIRD)


def test_another_sessions_documents_are_remembered_as_closed_and_behind() -> None:
    """Documents remembered for a session give up their places to this one's own, which keep their layouts.

    **Test steps:**

    * seed a session of one document, and remember two others' as closed: that one with another layout, and one new
    * verify the new one is first in line to be dropped, closed with its layout, and the own one unchanged
    """
    session = DocumentSessionSettings()
    session.items[FIRST] = DocumentSessionSettings.Item(open=True, state=b"own")

    session.remember_closed(
        OrderedDict(
            {
                FIRST: DocumentSessionSettings.Item(open=True, state=b"theirs"),
                SECOND: DocumentSessionSettings.Item(open=True, state=b"second"),
            }
        )
    )

    assert list(session.items.items()) == [
        (SECOND, DocumentSessionSettings.Item(open=False, state=b"second")),
        (FIRST, DocumentSessionSettings.Item(open=True, state=b"own")),
    ]


# endregion


# region items_to_save tests
def test_items_to_save_keeps_every_open_item_even_past_the_cap() -> None:
    """Every open item survives pruning, even when there are more of them than the LRU cap.

    **Test steps:**

    * add more open items than :data:`MAXIMUM_REMEMBERED_FILES`
    * verify ``items_to_save`` returns all of them
    """
    session = DocumentSessionSettings()
    paths = [Path.cwd() / "fake" / f"{i}.rehu" for i in range(MAXIMUM_REMEMBERED_FILES + 3)]
    for path in paths:
        session.items[path] = DocumentSessionSettings.Item(open=True)

    assert list(session.items_to_save()) == paths


def test_items_to_save_prunes_closed_items_beyond_the_cap() -> None:
    """Closed items beyond the LRU cap are dropped, keeping the newest ones.

    **Test steps:**

    * add one open item, then more closed items than the remaining cap budget allows
    * verify only the newest closed items (up to the budget) survive, plus the open one
    """
    session = DocumentSessionSettings()
    session.items[FIRST] = DocumentSessionSettings.Item(open=True)
    closed_paths = [Path.cwd() / "fake" / f"closed_{i}.rehu" for i in range(MAXIMUM_REMEMBERED_FILES + 2)]
    for path in closed_paths:
        session.items[path] = DocumentSessionSettings.Item(open=False)

    kept = session.items_to_save()

    assert FIRST in kept
    assert len(kept) == MAXIMUM_REMEMBERED_FILES
    assert list(kept)[1:] == closed_paths[-(MAXIMUM_REMEMBERED_FILES - 1) :]


# endregion


# region load/save tests
def test_save_then_load_round_trips_items() -> None:
    """Saving and reloading reproduces the same open flags and state bytes, keyed by path.

    **Test steps:**

    * populate two items (one open, one closed, distinct state bytes) and save them
    * load into a fresh instance from the same settings stand-in
    * verify both items came back with matching open flags and state
    """
    session = DocumentSessionSettings()
    session.items[FIRST] = DocumentSessionSettings.Item(open=True, state=b"first-state")
    session.items[SECOND] = DocumentSessionSettings.Item(open=False, state=b"second-state")

    session.save(SESSION.path)

    restored = DocumentSessionSettings()
    restored.load(SESSION.path)

    assert restored.items[FIRST.resolve()] == DocumentSessionSettings.Item(open=True, state=b"first-state")
    assert restored.items[SECOND.resolve()] == DocumentSessionSettings.Item(open=False, state=b"second-state")


def test_save_prunes_before_writing() -> None:
    """Saving only persists the LRU-pruned items, not the full in-memory set.

    **Test steps:**

    * add more closed items than the cap allows, save
    * load back and verify the closed count matches the cap, not the original count
    """
    session = DocumentSessionSettings()
    for i in range(MAXIMUM_REMEMBERED_FILES + 5):
        session.items[Path.cwd() / "fake" / f"{i}.rehu"] = DocumentSessionSettings.Item(open=False)

    session.save(SESSION.path)

    restored = DocumentSessionSettings()
    restored.load(SESSION.path)
    assert len(restored.items) == MAXIMUM_REMEMBERED_FILES


def test_save_then_load_round_trips_the_focused_document() -> None:
    """Saving and reloading reproduces the focused document's path, alongside the items array.

    **Test steps:**

    * set a focused document and one item, save
    * load into a fresh instance from the same settings stand-in
    * verify the focused document came back, resolved, and the item still round-tripped too
    """
    session = DocumentSessionSettings()
    session.items[FIRST] = DocumentSessionSettings.Item(open=True)
    session.focused_path = FIRST

    session.save(SESSION.path)

    restored = DocumentSessionSettings()
    restored.load(SESSION.path)

    assert restored.focused_path == FIRST.resolve()
    assert FIRST.resolve() in restored.items


def test_load_defaults_to_no_focused_document_when_the_file_holds_none(state_files: MemoryStateFiles) -> None:
    """A file that names no focused document clears the focus the instance had (#483).

    **Test steps:**

    * seed an instance with a focused document, and a file stamped with the version and nothing else
    * load the file
    * verify the focused document is ``None``
    """
    state_files.files[SESSION.path] = json.dumps({"version": SESSION_VERSION})
    session = DocumentSessionSettings(focused_path=FIRST)

    session.load(SESSION.path)

    assert session.focused_path is None


def test_load_clears_prior_items() -> None:
    """Loading replaces whatever items were already present, rather than merging with them.

    **Test steps:**

    * save one item, then load into an instance that already holds an unrelated item
    * verify only the loaded item remains
    """
    session = DocumentSessionSettings()
    session.items[FIRST] = DocumentSessionSettings.Item(open=True)
    session.save(SESSION.path)

    restored = DocumentSessionSettings()
    restored.items[THIRD] = DocumentSessionSettings.Item(open=True)
    restored.load(SESSION.path)

    assert THIRD not in restored.items
    assert FIRST.resolve() in restored.items


def test_load_with_no_file_leaves_an_empty_session() -> None:
    """A first run, or a deleted file, has no session (#404).

    **Test steps:**

    * load into an instance that already holds an item and a focus, with nothing saved
    * verify the item, the focus and the dock layout are all gone
    """
    session = DocumentSessionSettings()
    session.items[FIRST] = DocumentSessionSettings.Item(open=True)
    session.focused_path = FIRST
    session.docks_layout = {"format": 1, "main": {"area": [{"name": "stale", "closed": False}]}}

    session.load(SESSION.path)

    assert not session.items
    assert session.focused_path is None
    assert session.docks_layout is None


def test_a_file_of_another_version_reads_as_an_empty_session(state_files: MemoryStateFiles) -> None:
    """A session file written by a build of another version is ignored whole, not half-read (#404, #483).

    **Test steps:**

    * seed a file one version ahead, holding an open item, a focus and a dock layout
    * load it into an instance already holding an item, a focus and a layout
    * verify the session is empty, and nothing of the file's was taken
    """
    state_files.files[SESSION.path] = json.dumps(
        {
            "version": SESSION_VERSION + 1,
            "focused_path": FIRST.as_posix(),
            "docks_layout": {"format": 1, "main": {"area": []}},
            "items": [{"path": FIRST.as_posix(), "open": True}],
        }
    )
    session = DocumentSessionSettings(focused_path=SECOND, docks_layout={"format": 1})
    session.items[THIRD] = DocumentSessionSettings.Item(open=True)

    session.load(SESSION.path)

    assert not session.items
    assert session.focused_path is None
    assert session.docks_layout is None


@mark.parametrize("stored", ["true", 1, "yes", None, [True]])
def test_an_open_flag_that_is_not_a_bool_reads_as_closed(state_files: MemoryStateFiles, stored: object) -> None:
    """Only a stored ``true`` reopens a document; a hand-edited ``"true"`` or ``1`` leaves it closed (#483).

    **Test steps:**

    * seed a file with an item whose ``open`` is something other than a bool, and one stored ``true``
    * load it
    * verify the odd one reads closed, the real ``true`` open, and both are kept
    """
    state_files.files[SESSION.path] = json.dumps(
        {
            "version": SESSION_VERSION,
            "items": [{"path": FIRST.as_posix(), "open": stored}, {"path": SECOND.as_posix(), "open": True}],
        }
    )

    session = DocumentSessionSettings()
    session.load(SESSION.path)

    assert session.items[FIRST].open is False
    assert session.items[SECOND].open is True


def test_the_documents_docks_layout_round_trips() -> None:
    """The layout between the open documents is kept beside the items, as the tree it is (#404, #102).

    **Test steps:**

    * save a session with a dock layout tree, load it into a fresh instance
    * verify the same tree came back
    """
    layout = {
        "format": 1,
        "main": {
            "split": "h",
            "sizes": [300, 200],
            "children": [
                {"area": [{"name": "a", "closed": False}, {"name": "b", "closed": True}], "current": "a"},
                {"area": [{"name": "c", "closed": False, "state": "AAE="}]},
            ],
        },
    }
    session = DocumentSessionSettings()
    session.docks_layout = layout
    session.save(SESSION.path)

    restored = DocumentSessionSettings()
    restored.load(SESSION.path)

    assert restored.docks_layout == layout


def test_a_stored_docks_layout_that_is_not_a_tree_loads_as_none(state_files: MemoryStateFiles) -> None:
    """A stored layout that is not a dict -- the encoded bytes a session saved before #102 holds under its old
    key, or anything else -- loads as no layout, so the documents keep where they open (#102).

    **Test steps:**

    * seed a file whose stored layout is a string
    * load it
    * verify it has no layout
    """
    state_files.files[SESSION.path] = json.dumps({"version": 1, "docks_layout": "AAE="})

    restored = DocumentSessionSettings()
    restored.load(SESSION.path)

    assert restored.docks_layout is None


def test_an_open_item_with_no_layout_survives_a_round_trip() -> None:
    """An entry kept open for storage that did not answer has no dock, and is still kept (#464, #404).

    **Test steps:**

    * save an open item whose layout is empty
    * verify it comes back open with an empty layout
    """
    session = DocumentSessionSettings()
    session.items[FIRST] = DocumentSessionSettings.Item(open=True)
    session.save(SESSION.path)

    restored = DocumentSessionSettings()
    restored.load(SESSION.path)

    assert restored.items[FIRST] == DocumentSessionSettings.Item(open=True, state=b"")


def test_a_file_entry_that_is_not_a_document_is_skipped(state_files: MemoryStateFiles) -> None:
    """Hand-damaged entries cost only themselves (#404).

    **Test steps:**

    * seed a file whose items hold a good entry, a non-object, an entry with no path, a relative path and one climbing
      with ``..`` -- neither of which a key can name (#414)
    * verify only the good one is loaded
    """
    state_files.files[SESSION.path] = json.dumps(
        {
            "version": 1,
            "items": [
                {"path": FIRST.as_posix(), "open": True},
                7,
                {"open": True},
                {"path": ""},
                {"path": "relative/info.rehu", "open": True},
                {"path": (FIRST.parent / ".." / "info.rehu").as_posix(), "open": True},
            ],
        }
    )

    session = DocumentSessionSettings()
    session.load(SESSION.path)

    assert list(session.items) == [FIRST]


# endregion


def test_forget_drops_the_item_and_its_layout() -> None:
    """A document whose file is gone is not remembered, layout included (#464).

    **Test steps:**

    * seed two open items and forget one
    * verify only the other remains
    """
    session = DocumentSessionSettings()
    session.items[FIRST] = DocumentSessionSettings.Item(open=True, state=b"first")
    session.items[SECOND] = DocumentSessionSettings.Item(open=True, state=b"second")

    session.forget(FIRST)

    assert list(session.items) == [SECOND]


def test_forgetting_an_unknown_path_changes_nothing() -> None:
    """Forgetting is idempotent (#464).

    **Test steps:**

    * seed one item with the focus on it and forget another path
    * verify the item and the focus are unchanged
    """
    session = DocumentSessionSettings()
    session.items[FIRST] = DocumentSessionSettings.Item(open=True)
    session.focused_path = FIRST

    session.forget(SECOND)

    assert list(session.items) == [FIRST]
    assert session.focused_path == FIRST


def test_forgetting_an_unfocused_document_leaves_the_focus() -> None:
    """Only forgetting the focused document moves the focus (#464).

    **Test steps:**

    * seed two open items, the second focused, and forget the first
    * verify the focus stays on the second
    """
    session = DocumentSessionSettings()
    session.items[FIRST] = DocumentSessionSettings.Item(open=True)
    session.items[SECOND] = DocumentSessionSettings.Item(open=True)
    session.focused_path = SECOND

    session.forget(FIRST)

    assert session.focused_path == SECOND


def test_forgetting_the_focused_document_focuses_the_next_open_one() -> None:
    """The focus moves to the open document after it in the session's order (#464).

    **Test steps:**

    * seed three open items with the focus on the first, and forget it
    * verify the focus is on the second
    """
    session = DocumentSessionSettings()
    for path in (FIRST, SECOND, THIRD):
        session.items[path] = DocumentSessionSettings.Item(open=True)
    session.focused_path = FIRST

    session.forget(FIRST)

    assert session.focused_path == SECOND


def test_forgetting_the_last_focused_document_focuses_the_one_before() -> None:
    """With none after it, the focus moves to the open document before it (#464).

    **Test steps:**

    * seed three open items with the focus on the last, and forget it
    * verify the focus is on the second
    """
    session = DocumentSessionSettings()
    for path in (FIRST, SECOND, THIRD):
        session.items[path] = DocumentSessionSettings.Item(open=True)
    session.focused_path = THIRD

    session.forget(THIRD)

    assert session.focused_path == SECOND


def test_forgetting_the_only_open_document_leaves_nothing_focused() -> None:
    """A closed entry is never given the focus (#464).

    **Test steps:**

    * seed one open item with the focus and one closed item, and forget the open one
    * verify nothing is focused
    """
    session = DocumentSessionSettings()
    session.items[FIRST] = DocumentSessionSettings.Item(open=True)
    session.items[SECOND] = DocumentSessionSettings.Item(open=False)
    session.focused_path = FIRST

    session.forget(FIRST)

    assert session.focused_path is None


def test_load_does_not_resolve_the_stored_paths() -> None:
    """Loading takes the stored paths as they are (#464): resolving one under an unreachable share blocks.

    **Test steps:**

    * save an item and a focus, then make ``Path.resolve`` fail the test if it is called
    * load into a fresh instance
    * verify both came back unchanged
    """
    saved = DocumentSessionSettings()
    saved.items[FIRST] = DocumentSessionSettings.Item(open=True)
    saved.focused_path = FIRST
    saved.save(SESSION.path)
    loaded = DocumentSessionSettings()

    with patch.object(Path, "resolve", side_effect=AssertionError("resolve() must not run on load")):
        loaded.load(SESSION.path)

    assert list(loaded.items) == [FIRST]
    assert loaded.focused_path == FIRST


# region what #576 restores
VIEW: Final = MaximizedView(LIGHTBOX_KIND, "shots/a.png", "full_screen", CURATED_SET, True, False)


def test_a_maximized_view_and_the_preview_survive_a_save(state_files: MemoryStateFiles) -> None:
    """A document's maximized view, the maximized document dock and the preview entry come back as they were saved.

    **Test steps:**

    * save a session with each of them
    * load it into another session, and verify each one
    """
    del state_files
    session = DocumentSessionSettings()
    session.items[FIRST] = DocumentSessionSettings.Item(open=True, state=b"first", maximized=VIEW)
    session.maximized_dock = "Preview-7"
    session.preview = DocumentSessionSettings.Preview(
        SECOND, "Preview-7", DocumentSessionSettings.Item(open=True, state=b"second", maximized=VIEW)
    )
    session.save(SESSION.path)

    loaded = DocumentSessionSettings()
    loaded.load(SESSION.path)

    assert loaded.items[FIRST] == session.items[FIRST]
    assert loaded.maximized_dock == "Preview-7"
    assert loaded.preview == session.preview


def test_a_session_of_an_older_build_restores_as_it_did(state_files: MemoryStateFiles) -> None:
    """A file with none of the new fields reads with no preview, no maximized dock and no maximized view.

    **Test steps:**

    * write a session as an older build wrote it
    * verify its document is open and nothing else is there
    """
    state_files.files[SESSION.path] = json.dumps(
        {
            "version": SESSION_VERSION,
            "focused_path": "",
            "items": [{"path": FIRST.as_posix(), "open": True, "state": ""}],
        }
    )

    session = DocumentSessionSettings()
    session.load(SESSION.path)

    assert session.items[FIRST].open is True
    assert session.items[FIRST].maximized is None
    assert session.preview is None
    assert session.maximized_dock == ""


@mark.parametrize(
    "preview",
    [
        "not an object",
        {"name": "Preview-1"},
        {"path": FIRST.as_posix()},
        {"path": "relative.rehu", "name": "Preview-1"},
        {"path": FIRST.as_posix(), "name": 7},
    ],
)
def test_a_malformed_preview_costs_only_itself(state_files: MemoryStateFiles, preview: object) -> None:
    """A preview entry that names no document or no dock reads as no preview; the session's items stay.

    **Test steps:**

    * write a session with a good item and a bad preview
    * verify there is no preview, and the item is there
    """
    state_files.files[SESSION.path] = json.dumps(
        {"version": SESSION_VERSION, "preview": preview, "items": [{"path": SECOND.as_posix(), "open": True}]}
    )

    session = DocumentSessionSettings()
    session.load(SESSION.path)

    assert session.preview is None
    assert SECOND in session.items


@mark.parametrize(
    "maximized",
    [
        "not an object",
        {"kind": "other", "key": "k", "mode": "full_screen"},
        {"kind": PLAYER_KIND, "key": "", "mode": "full_screen"},
        {"kind": PLAYER_KIND, "key": "k", "mode": 3},
        {"kind": PLAYER_KIND, "key": "k", "mode": "full_screen", "source": 3},
        {"kind": LIGHTBOX_KIND, "key": "k", "mode": "full_screen", "source": "unknown"},
    ],
)
def test_a_malformed_maximized_view_costs_only_itself(maximized: object) -> None:
    """A maximized view of a wrong shape reads as none.

    **Test steps:**

    * read it
    * verify it is none
    """
    assert MaximizedView.from_json(maximized) is None


def test_forgetting_the_preview_s_file_forgets_only_that() -> None:
    """A gone file takes the preview's entry with it only when it is the file the preview shows.

    **Test steps:**

    * forget another file, and verify the entry stays
    * forget its file, and verify the entry goes
    """
    session = DocumentSessionSettings()
    session.preview = DocumentSessionSettings.Preview(FIRST, "Preview-1", DocumentSessionSettings.Item(open=True))

    session.forget_preview(SECOND)
    assert session.preview is not None

    session.forget_preview(FIRST)
    assert session.preview is None


# endregion
