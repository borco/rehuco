"""Tests for BookmarksStore: the open catalog's bookmarks, read again before each change and written with it (#780).

conftest's autouse ``state_files`` keeps every file in memory, by path.
"""

import json
from pathlib import Path
from typing import Any, Final
from uuid import UUID, uuid4

from pytest import fixture, mark
from pytest_mock import MockerFixture
from rehuco_agent.bookmarks.bookmarks_store import (
    NO_CATALOG_PROBLEM,
    READ_ONLY_REASONS,
    BookmarksStore,
    copy_bookmarks,
    shared_bookmarks_store,
)
from rehuco_agent.settings import state_file
from rehuco_agent.settings.identity_settings import shared_identity_settings
from rehuco_agent.settings.root_catalog_settings import RootCatalogSettings, shared_root_catalog_settings
from rehuco_core import RehucoFile
from rehuco_core.bookmarks import BookmarksTree, FileState, ItemKind, ItemRef

from rehuco_agent_tests.bookmarks_isolation import user_bookmarks_path
from rehuco_agent_tests.conftest import MemoryStateFiles
from rehuco_agent_tests.delete_at_teardown import DeleteAtTeardown

from .trees import SEPARATOR, bookmark, folder, outline, values

SHARED: Final = Path("/share/bookmarks.json")
OTHER: Final = Path("/share/other.json")


def catalog() -> RehucoFile:
    """A catalog with an id of its own.

    :returns: it.
    """
    return RehucoFile.new()


def held(files: MemoryStateFiles, path: Path) -> BookmarksTree:
    """What a file holds now.

    :param files: the files.
    :param path: the file.
    :returns: its tree.
    """
    return BookmarksTree.from_values(json.loads(files.files[path]))


def seed(files: MemoryStateFiles, path: Path, content: dict[str, Any]) -> None:
    """Write a file as another machine would.

    :param files: the files.
    :param path: the file.
    :param content: its values.
    """
    files.files[path] = json.dumps(content)


@fixture(name="file")
def file_fixture() -> RehucoFile:
    """The catalog the store opens.

    :returns: it.
    """
    return catalog()


@fixture(name="path")
def path_fixture(file: RehucoFile) -> Path:
    """Where the catalog's bookmarks are by default.

    :param file: the catalog.
    :returns: the path.
    """
    return user_bookmarks_path(file.rehuco_id)


@fixture(name="settings")
def settings_fixture(delete_at_teardown: DeleteAtTeardown) -> RootCatalogSettings:
    """Settings with no file chosen.

    :param delete_at_teardown: deletes them.
    :returns: the settings.
    """
    return delete_at_teardown(RootCatalogSettings())


@fixture(name="store")
def store_fixture(
    delete_at_teardown: DeleteAtTeardown, settings: RootCatalogSettings, file: RehucoFile
) -> BookmarksStore:
    """A store with the catalog open and nothing bookmarked.

    :param delete_at_teardown: deletes it.
    :param settings: what it follows.
    :param file: the catalog.
    :returns: the store.
    """
    store = delete_at_teardown(BookmarksStore(settings, shared_identity_settings()))
    store.open_catalog(file)
    return store


def ref(uid: str) -> ItemRef:
    """A bookmark's name.

    :param uid: its record's id.
    :returns: the name.
    """
    return ItemRef(ItemKind.BOOKMARK, uid)


# region one tree per catalog


def test_what_is_bookmarked_is_there_when_the_catalog_opens_again(store: BookmarksStore, file: RehucoFile) -> None:
    """Each change is on disk as it is made, never held until a close.

    **Test steps:**

    * add a folder, a bookmark, which goes into it, and a separator
    * open the catalog in the store again after closing it
    * verify the tree, the bookmark's parts and the recent folders are as they were
    """
    folder_id = store.create_folder("Anatomy")
    assert store.add("a", "Figure Drawing", Path("T:/Figure Drawing/info.rehu"))
    assert store.add_separator()

    store.close_catalog()
    assert not outline(store.tree)
    store.open_catalog(file)

    assert outline(store.tree) == [[folder_id, "a"], "-"]
    assert store.tree.recent_folder == folder_id
    found = store.find("a")
    assert found is not None
    assert (found.name, found.path) == ("Figure Drawing", "T:/Figure Drawing/info.rehu")
    assert store.folders() == ((folder_id, ("Anatomy",)),)
    assert store.uids() == {"a"}


def test_another_catalog_shows_its_own_tree(store: BookmarksStore, file: RehucoFile) -> None:
    """**Test steps:**

    * bookmark a record, open another catalog and bookmark another there
    * verify each catalog shows its own when opened again
    """
    other = catalog()
    store.add("a", "A", Path("T:/a.rehu"))
    store.open_catalog(other)
    assert store.catalog_id == other.rehuco_id
    assert not outline(store.tree)
    store.add("b", "B", Path("T:/b.rehu"))

    store.open_catalog(file)
    assert outline(store.tree) == ["a"]
    store.open_catalog(other)
    assert outline(store.tree) == ["b"]


def test_with_no_catalog_every_change_is_refused(
    delete_at_teardown: DeleteAtTeardown, settings: RootCatalogSettings, state_files: MemoryStateFiles
) -> None:
    """**Test steps:**

    * ask a store that never opened a catalog for each change, an export and an import
    * verify each is refused, the tree is empty and no file was written
    """
    store = delete_at_teardown(BookmarksStore(settings, shared_identity_settings()))

    assert store.catalog_id is None
    assert not store.add("a", "A", Path("T:/a.rehu"))
    assert store.create_folder("F") is None
    assert not store.add_separator()
    assert not store.delete([ref("a")])
    assert store.export_to(SHARED) == NO_CATALOG_PROBLEM
    assert store.import_from(SHARED) == NO_CATALOG_PROBLEM
    store.reload()
    assert not outline(store.tree)
    assert not state_files.files


def test_the_shared_store_is_one_and_follows_the_shared_settings() -> None:
    """**Test steps:**

    * open a catalog in the shared store and choose its file in the shared settings
    * verify the next change is written there, and the store is the same when asked again
    """
    store, opened = shared_bookmarks_store(), catalog()
    store.open_catalog(opened)
    username = shared_identity_settings().current_username
    shared_root_catalog_settings().set_bookmarks_file(opened.rehuco_id, username, str(SHARED))

    store.add("a", "A", Path("T:/a.rehu"))

    assert shared_bookmarks_store() is store
    assert state_file.read_state_file(SHARED, 1) is not None


# endregion

# region the file


def test_a_chosen_file_is_read_as_it_is_chosen_and_the_old_one_is_left(
    store: BookmarksStore, settings: RootCatalogSettings, file: RehucoFile, path: Path, state_files: MemoryStateFiles
) -> None:
    """Choosing it for another catalog changes nothing here.

    **Test steps:**

    * bookmark a record, then choose a file that holds another for a catalog that is not open: nothing changes
    * choose it for the open one: verify its tree is shown, and a change goes to it alone
    * choose none, and verify the first tree is back
    """
    store.add("a", "A", Path("T:/a.rehu"))
    seed(state_files, SHARED, values(bookmark("b")))
    settings.set_bookmarks_file(uuid4(), shared_identity_settings().current_username, str(SHARED))
    assert outline(store.tree) == ["a"]

    settings.set_bookmarks_file(file.rehuco_id, shared_identity_settings().current_username, str(SHARED))
    assert outline(store.tree) == ["b"]
    store.add("c", "C", Path("T:/c.rehu"))
    assert outline(held(state_files, SHARED)) == ["b", "c"]
    assert outline(held(state_files, path)) == ["a"]

    settings.set_bookmarks_file(file.rehuco_id, shared_identity_settings().current_username, "")
    assert outline(store.tree) == ["a"]


def test_a_chosen_file_that_is_not_there_starts_empty_and_a_closed_catalog_ignores_it(
    store: BookmarksStore, settings: RootCatalogSettings, file: RehucoFile
) -> None:
    """**Test steps:**

    * bookmark a record and choose a file that is not there: verify the tree is empty
    * close the catalog, choose none, and verify the store still shows nothing
    """
    store.add("a", "A", Path("T:/a.rehu"))
    settings.set_bookmarks_file(file.rehuco_id, shared_identity_settings().current_username, str(SHARED))
    assert not outline(store.tree)

    store.close_catalog()
    settings.set_bookmarks_file(file.rehuco_id, shared_identity_settings().current_username, "")
    assert not outline(store.tree)


def test_two_stores_on_one_file_read_each_others_changes_before_writing(
    delete_at_teardown: DeleteAtTeardown, file: RehucoFile, state_files: MemoryStateFiles
) -> None:
    """Two machines sharing a file each keep what the other wrote.

    **Test steps:**

    * open one catalog in two stores, each choosing the same file
    * bookmark a record in the first, then another in the second, which never read the first's
    * verify the file and the second hold both, and the first does once it reads again
    """
    stores: list[BookmarksStore] = []
    for _ in range(2):
        settings = delete_at_teardown(RootCatalogSettings())
        settings.set_bookmarks_file(file.rehuco_id, shared_identity_settings().current_username, str(SHARED))
        stores.append(delete_at_teardown(BookmarksStore(settings, shared_identity_settings())))
        stores[-1].open_catalog(file)
    first, second = stores[0], stores[1]

    first.add("a", "A", Path("T:/a.rehu"))
    second.add("b", "B", Path("T:/b.rehu"))

    assert outline(held(state_files, SHARED)) == ["a", "b"] == outline(second.tree)
    assert outline(first.tree) == ["a"]
    first.reload()
    assert outline(first.tree) == ["a", "b"]


@mark.parametrize(
    "text",
    [
        "not json",
        json.dumps({**values(bookmark("z")), "version": 0}),
        json.dumps({**values(bookmark("z")), "version": "2"}),
        json.dumps({"version": 1, "layout": {}}),
    ],
    ids=["damaged", "unknown-version", "version-as-text", "no-bookmarks"],
)
def test_a_file_that_cannot_be_read_opens_empty_and_is_never_written(
    store: BookmarksStore, file: RehucoFile, path: Path, state_files: MemoryStateFiles, text: str
) -> None:
    """What cannot be read is not written over, nor set aside as ``.bak`` by a later write.

    **Test steps:**

    * open the catalog over a file that is damaged, of a version this one does not know, or no bookmarks
    * verify the tree is empty and the file is said to be unreadable
    * ask for a change: verify it is refused with the reason, and the file is untouched and not marked to be set aside
    """
    state_files.files[path] = text
    refused: list[str] = []
    store.change_refused.connect(refused.append)

    store.open_catalog(file)

    assert store.file_state is FileState.UNREADABLE
    assert not outline(store.tree)
    assert not store.add("a", "A", Path("T:/a.rehu"))
    assert refused == [f"Failed to add the bookmark A. {READ_ONLY_REASONS[FileState.UNREADABLE]}"]
    assert state_files.files[path] == text
    assert path not in state_file.UNREAD


def test_a_read_that_fails_later_keeps_the_tree_and_refuses_changes_until_one_works(
    store: BookmarksStore, path: Path, state_files: MemoryStateFiles
) -> None:
    """A locked file must not blank the bookmarks, nor be written over.

    **Test steps:**

    * bookmark a record, damage the file and read it again: verify the tree is as it was, and a change is refused
    * put the file right: verify a change is made
    """
    store.add("a", "A", Path("T:/a.rehu"))
    good = state_files.files[path]
    state_files.files[path] = "locked"
    store.reload()
    assert outline(store.tree) == ["a"]
    assert store.file_state is FileState.UNREADABLE
    assert not store.add("b", "B", Path("T:/b.rehu"))
    assert state_files.files[path] == "locked"

    state_files.files[path] = good
    assert store.add("b", "B", Path("T:/b.rehu"))
    assert store.file_state is FileState.WRITABLE
    assert outline(store.tree) == ["a", "b"]
    assert path not in state_file.UNREAD


@mark.parametrize("reachable, expected", [(False, ["a"]), (True, [])], ids=["share-off", "file-deleted"])
def test_a_file_gone_empties_the_tree_only_when_its_folder_is_there(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    mocker: MockerFixture,
    store: BookmarksStore,
    path: Path,
    state_files: MemoryStateFiles,
    reachable: bool,
    expected: list[str],
) -> None:
    """A share that is off answers *not found* too.

    **Test steps:**

    * bookmark a record, take the file away, and read again with its folder there or not
    * verify the tree is empty only when the folder is there
    """
    store.add("a", "A", Path("T:/a.rehu"))
    del state_files.files[path]
    mocker.patch.object(Path, "is_dir", return_value=reachable)

    store.reload()

    assert outline(store.tree) == expected


def test_a_change_that_cannot_be_written_is_not_made(mocker: MockerFixture, store: BookmarksStore) -> None:
    """What is shown stays what is on disk, and nobody is told of a change.

    **Test steps:**

    * bookmark a record, then make every write fail
    * add another, make a folder, rename and delete the first, and export
    * verify each says it was not done, the tree is as it was, and nothing was announced
    """
    store.add("a", "A", Path("T:/a.rehu"))
    heard: list[object] = []
    store.changed.connect(lambda: heard.append("changed"))
    store.step_starting.connect(heard.append)
    mocker.patch.object(state_file, "write_state_file", return_value=False)

    assert not store.add("b", "B", Path("T:/b.rehu"))
    assert store.create_folder("F") is None
    assert not store.rename(ref("a"), "Z")
    assert not store.delete([ref("a")])
    assert "could not be written" in store.export_to(OTHER)

    assert outline(store.tree) == ["a"]
    assert store.tree.recent_folder == ""
    assert not heard


# endregion

# region the changes


def test_a_record_is_bookmarked_once_and_never_without_a_uid(
    store: BookmarksStore, path: Path, state_files: MemoryStateFiles
) -> None:
    """**Test steps:**

    * bookmark a record twice, and one with no uid, as a legacy ``.tc`` has none
    * verify only the first was added, and the file was not written again
    """
    assert store.add("a", "A", Path("T:/a.rehu"))
    written = state_files.files[path]

    assert not store.add("a", "Again", Path("T:/elsewhere.rehu"))
    assert not store.add("", "Legacy", Path("T:/old.tc"))

    assert outline(store.tree) == ["a"]
    assert state_files.files[path] == written


def test_each_change_is_made_on_the_tree_and_in_the_file(
    store: BookmarksStore, file: RehucoFile, path: Path, state_files: MemoryStateFiles
) -> None:
    """**Test steps:**

    * over a tree of a folder and bookmarks: rename, set a path, make a folder and a separator at a row, move, delete
    * verify the tree after them, that the file holds the same, and ``changed`` came once for each
    """
    seed(state_files, path, values(folder("f", bookmark("a")), bookmark("b"), bookmark("c")))
    store.open_catalog(file)
    heard: list[str] = []
    store.changed.connect(lambda: heard.append("changed"))

    assert store.rename(ref("a"), "Renamed")
    assert store.set_path("b", Path("D:/b.rehu"))
    inner = store.create_folder("Inner", "f", 0)
    assert store.add_separator("f", 1)
    assert store.move([ref("c")], str(inner))
    assert store.delete([ref("b")])

    assert outline(store.tree) == [["f", [inner, "c"], "-", "a"]]
    assert store.tree.recent_folder == inner
    assert held(state_files, path).to_values() == store.tree.to_values()
    assert len(heard) == 6
    renamed = store.find("a")
    assert renamed is not None and renamed.name == "Renamed"


def test_several_paths_are_one_change(
    store: BookmarksStore, file: RehucoFile, path: Path, state_files: MemoryStateFiles
) -> None:
    """**Test steps:**

    * over a tree of three bookmarks, one in a folder, give new paths to two of them and to a record not bookmarked
    * verify both are in the file, the third is as it was, and ``changed`` came once
    * give the same paths again, and verify nothing changed
    """
    seed(state_files, path, values(folder("f", bookmark("a")), bookmark("b"), bookmark("c")))
    store.open_catalog(file)
    heard: list[str] = []
    store.changed.connect(lambda: heard.append("changed"))
    paths = {uid: Path(f"D:/{uid}.rehu") for uid in ("a", "b", "z")}

    assert store.set_paths(paths)
    assert not store.set_paths(paths)

    saved = [held(state_files, path).find(uid) for uid in "abc"]
    assert [found.path for found in saved if found is not None] == ["D:/a.rehu", "D:/b.rehu", "T:/c/info.rehu"]
    assert heard == ["changed"]


def test_what_another_machine_took_away_is_not_changed(
    store: BookmarksStore, file: RehucoFile, path: Path, state_files: MemoryStateFiles
) -> None:
    """An item named before the file was read again may not be in it.

    **Test steps:**

    * show a folder, a separator and a bookmark, then have the file hold another bookmark alone
    * ask for a change of each, and of the folder's content
    * verify each says it changed nothing, and the tree is now the file's
    """
    seed(state_files, path, values(SEPARATOR, folder("f"), bookmark("a")))
    store.open_catalog(file)
    seed(state_files, path, values(bookmark("b")))

    assert not store.rename(ItemRef(ItemKind.FOLDER, "f"), "Z")
    assert not store.delete([ItemRef(ItemKind.SEPARATOR, "", 0), ref("a")])
    assert not store.move([ref("b")], "f")
    assert store.create_folder("Z", "f") is None
    assert not store.set_path("a", Path("D:/a.rehu"))

    assert outline(store.tree) == ["b"]


def test_a_read_that_finds_only_the_recent_folders_changed_resets_nothing(
    store: BookmarksStore, file: RehucoFile, path: Path, state_files: MemoryStateFiles
) -> None:
    """**Test steps:**

    * have another machine change only the recent folders, and read again
    * verify it is taken, and no reset or change was announced
    """
    seed(state_files, path, values(folder("f")))
    store.open_catalog(file)
    heard: list[str] = []
    store.tree_reset.connect(lambda: heard.append("reset"))
    store.changed.connect(lambda: heard.append("changed"))
    seed(state_files, path, values(folder("f"), recent=("f",)))

    store.reload()

    assert store.tree.recent_folder == "f"
    assert not heard


def test_an_addition_takes_the_folder_named_or_the_most_recent(store: BookmarksStore, file: RehucoFile) -> None:
    """**Test steps:**

    * make two folders, add a bookmark to the first by name, then one with no folder, then one to a folder gone
    * verify the second follows the first, the third is at the top level, and the folder used is the most recent
    """
    store.open_catalog(file)
    first, second = str(store.create_folder("First")), str(store.create_folder("Second"))

    assert store.add("a", "A", Path("T:/a.rehu"), first)
    assert store.add("b", "B", Path("T:/b.rehu"))
    assert store.recent_folders() == (first, second)
    assert store.add("c", "C", Path("T:/c.rehu"), "gone")

    assert outline(store.tree) == [[first, "a", "b"], [second], "c"]
    assert store.recent_folders() == ("", first, second)


def test_a_bookmark_is_named_and_filed_in_one_change(
    store: BookmarksStore,
    file: RehucoFile,
    path: Path,
    state_files: MemoryStateFiles,
) -> None:
    """**Test steps:**

    * file a bookmark of a folder's first under the same folder, under another, and with a blank name
    * verify it moves to the end only of another folder, the name is kept for a blank one, and ``changed`` comes once
    * ask the same again, and for a record and a folder there are none of, and verify nothing changes
    """
    seed(state_files, path, values(folder("f", bookmark("a"), bookmark("b")), folder("g", bookmark("c"))))
    store.open_catalog(file)
    heard: list[str] = []
    store.changed.connect(lambda: heard.append("changed"))

    assert store.file_bookmark("a", "Renamed", "f")
    assert outline(store.tree) == [["f", "a", "b"], ["g", "c"]]
    assert store.file_bookmark("a", " ", "g")
    assert outline(store.tree) == [["f", "b"], ["g", "c", "a"]]
    assert store.recent_folders() == ("g", "f")
    found = store.find("a")
    assert found is not None and found.name == "Renamed"
    assert len(heard) == 2

    assert not store.file_bookmark("a", "Renamed", "g")
    assert not store.file_bookmark("z", "Z", "g")
    assert not store.file_bookmark("a", "Z", "gone")
    assert len(heard) == 2


# endregion

# region export and import


def test_an_export_is_read_by_an_import_into_another_catalog(store: BookmarksStore) -> None:
    """**Test steps:**

    * export a tree of a folder, a bookmark and a separator, then open an empty catalog and import it
    * verify it holds the same
    """
    folder_id = store.create_folder("F")
    store.add("a", "A", Path("T:/a.rehu"))
    store.add_separator()
    assert store.export_to(OTHER) == ""

    store.open_catalog(catalog())
    assert store.import_from(OTHER) == ""

    assert outline(store.tree) == [[folder_id, "a"], "-"]


def test_an_import_appends_the_top_level_without_the_records_held(
    store: BookmarksStore, file: RehucoFile, path: Path, state_files: MemoryStateFiles
) -> None:
    """A record held is skipped at any depth, and so is an item with no uid; the recent folders stay this tree's.

    **Test steps:**

    * hold a folder with a bookmark, and import a file repeating the record twice, deep and at the top, beside new ones
    * verify the new items are after the tree's own, in the file's order, the repeated ones nowhere else
    """
    seed(state_files, path, values(folder("f", bookmark("a")), recent=("f",)))
    store.open_catalog(file)
    seed(
        state_files,
        OTHER,
        values(bookmark("b"), folder("g", bookmark("a"), bookmark("c")), bookmark(""), SEPARATOR, recent=("g",)),
    )

    assert store.import_from(OTHER) == ""

    assert outline(store.tree) == [["f", "a"], "b", ["g", "c"], "-"]
    assert store.tree.recent_folder == "f"
    assert held(state_files, path).to_values() == store.tree.to_values()


def test_importing_the_trees_own_export_gives_its_folders_new_ids(store: BookmarksStore) -> None:
    """Two folders of one id could not be told apart.

    **Test steps:**

    * export a folder holding a bookmark and import it back
    * verify a second, empty folder of the same name with an id of its own
    """
    folder_id = store.create_folder("F")
    store.add("a", "A", Path("T:/a.rehu"))
    store.export_to(OTHER)

    assert store.import_from(OTHER) == ""

    folders = store.folders()
    assert len(folders) == 2
    assert folders[0][0] == folder_id != folders[1][0]
    assert folders[0][1] == folders[1][1] == ("F",)
    assert outline(store.tree) == [[folder_id, "a"], [folders[1][0]]]


def test_an_import_that_adds_nothing_is_no_failure(store: BookmarksStore, state_files: MemoryStateFiles) -> None:
    """**Test steps:**

    * import a file holding only the record held
    * verify no problem is reported and the tree is as it was
    """
    store.add("a", "A", Path("T:/a.rehu"))
    seed(state_files, OTHER, values(bookmark("a")))

    assert store.import_from(OTHER) == ""

    assert outline(store.tree) == ["a"]


@mark.parametrize("text", [None, "not json", json.dumps({"version": 1})], ids=["missing", "unreadable", "no-items"])
def test_an_import_that_cannot_be_read_or_saved_says_so_and_changes_nothing(
    mocker: MockerFixture, store: BookmarksStore, state_files: MemoryStateFiles, text: str | None
) -> None:
    """**Test steps:**

    * import a file that is missing, damaged or no bookmarks: verify the problem names it and the tree is as it was
    * import a good one while the store's file cannot be written: verify the same
    """
    store.add("a", "A", Path("T:/a.rehu"))
    if text is not None:
        state_files.files[OTHER] = text
    assert str(OTHER) in store.import_from(OTHER)

    seed(state_files, OTHER, values(bookmark("b")))
    mocker.patch.object(state_file, "write_state_file", return_value=False)
    assert "could not be saved" in store.import_from(OTHER)
    assert outline(store.tree) == ["a"]


# endregion

# region a file a newer version wrote


def newer(*items: object) -> dict[str, Any]:
    """A file's values as a later version would write them.

    :param items: its top level.
    :returns: the values.
    """
    return {"version": 2, "recent_folders": [], "colors": {"a": "red"}, "items": list(items)}


UNREADABLE: Final = [
    {"version": 2, "tree": {}},
    newer({"type": "record", "id": "a"}),
]
"""Files of a later version in a shape this one cannot read."""


@mark.parametrize("items, expected", [([bookmark("a"), {"type": "tag"}], ["a"]), ([], [])], ids=["items", "empty"])
def test_a_newer_file_is_shown_and_never_written(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    store: BookmarksStore,
    file: RehucoFile,
    path: Path,
    state_files: MemoryStateFiles,
    items: list[object],
    expected: list[str],
) -> None:
    """What this version can read is shown, but writing it back would lose the rest.

    **Test steps:**

    * open the catalog over a later version's file, holding an item this one knows and one it does not, or nothing
    * verify what it knows is shown, and the file is not marked to be set aside
    * make each kind of change, export, and import: verify each is refused and no file is touched
    """
    seed(state_files, path, newer(*items))
    seed(state_files, OTHER, values(bookmark("c")))
    before = dict(state_files.files)

    store.open_catalog(file)

    assert store.file_state is FileState.NEWER
    assert outline(store.tree) == expected
    assert path not in state_file.UNREAD
    assert not store.add("b", "B", Path("T:/b.rehu"))
    assert store.create_folder("F") is None
    assert not store.add_separator()
    assert not store.rename(ref("a"), "Z")
    assert not store.set_path("a", Path("D:/a.rehu"))
    assert not store.delete([ref("a")])
    assert store.export_to(SHARED) == READ_ONLY_REASONS[FileState.NEWER]
    assert store.import_from(OTHER) == READ_ONLY_REASONS[FileState.NEWER]
    assert outline(store.tree) == expected
    assert state_files.files == before


@mark.parametrize("content", UNREADABLE, ids=["no-items", "unknown-items"])
def test_a_newer_file_that_cannot_be_read_shows_nothing_and_is_never_written(
    store: BookmarksStore, file: RehucoFile, path: Path, state_files: MemoryStateFiles, content: dict[str, Any]
) -> None:
    """**Test steps:**

    * bookmark a record in one catalog, then open another over a later version's file this one cannot read
    * verify nothing is shown, the first catalog's bookmark included, and a change is refused with the file untouched
    """
    store.open_catalog(catalog())
    store.add("z", "Z", Path("T:/z.rehu"))
    seed(state_files, path, content)
    before = state_files.files[path]

    store.open_catalog(file)

    assert store.file_state is FileState.UNREADABLE
    assert not outline(store.tree)
    assert not store.add("b", "B", Path("T:/b.rehu"))
    assert state_files.files[path] == before


@mark.parametrize(
    "content, expected, tree",
    [(newer(bookmark("b")), FileState.NEWER, ["b"]), (UNREADABLE[0], FileState.UNREADABLE, ["a"])],
    ids=["readable", "unreadable"],
)
def test_a_file_a_newer_version_saves_while_it_is_shown_is_not_written_over(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    store: BookmarksStore,
    path: Path,
    state_files: MemoryStateFiles,
    content: dict[str, Any],
    expected: FileState,
    tree: list[str],
) -> None:
    """Another machine was updated: the change that finds it out is the first one refused.

    **Test steps:**

    * bookmark a record, have a later version save the file, and bookmark another
    * verify it is refused, the file is untouched, the tree is the file's or as last read, and it is announced once
    * have the file fail to read, and verify a change is still refused
    * put this version's file back: verify a change is made, and the file is said to be writable again
    """
    store.add("a", "A", Path("T:/a.rehu"))
    good = state_files.files[path]
    heard: list[FileState] = []
    store.file_state_changed.connect(lambda: heard.append(store.file_state))
    seed(state_files, path, content)
    before = state_files.files[path]

    assert not store.add("c", "C", Path("T:/c.rehu"))
    assert not store.add("c", "C", Path("T:/c.rehu"))
    assert (state_files.files[path], outline(store.tree), heard) == (before, tree, [expected])

    state_files.files[path] = "locked"
    assert not store.add("c", "C", Path("T:/c.rehu"))
    assert state_files.files[path] == "locked"

    state_files.files[path] = good
    assert store.add("c", "C", Path("T:/c.rehu"))
    assert outline(store.tree) == ["a", "c"]
    assert heard[-1] is FileState.WRITABLE


def test_a_newer_file_is_not_imported(store: BookmarksStore, state_files: MemoryStateFiles) -> None:
    """**Test steps:**

    * import a later version's file
    * verify it says why not, and neither the file nor the tree changed
    """
    store.add("a", "A", Path("T:/a.rehu"))
    seed(state_files, OTHER, newer(bookmark("b")))
    before = state_files.files[OTHER]

    assert "newer version" in store.import_from(OTHER)

    assert state_files.files[OTHER] == before
    assert outline(store.tree) == ["a"]


@mark.parametrize("text", ["my notes", json.dumps(newer(bookmark("b")))], ids=["no-bookmarks", "newer"])
def test_an_export_replaces_whatever_the_file_held_and_sets_nothing_aside(
    store: BookmarksStore, state_files: MemoryStateFiles, text: str
) -> None:
    """Whoever chose the file was asked whether to replace it.

    **Test steps:**

    * fail to import a file that is no bookmarks, or a later version's, then export over it
    * verify it holds the tree, and was not marked to be set aside as ``.bak`` at any point
    """
    store.add("a", "A", Path("T:/a.rehu"))
    state_files.files[OTHER] = text
    assert store.import_from(OTHER)
    assert OTHER not in state_file.UNREAD

    assert store.export_to(OTHER) == ""

    assert outline(held(state_files, OTHER)) == ["a"]
    assert OTHER not in state_file.UNREAD


def test_each_change_that_fails_says_what_was_not_done(mocker: MockerFixture, store: BookmarksStore) -> None:
    """A change that changes nothing is no failure, and an import's is its caller's to say.

    **Test steps:**

    * bookmark a record and make a folder, then make every write fail
    * ask for each kind of change, one that would change nothing, and an import
    * verify each change that could not be written was said, with the file, and nothing else
    """
    store.add("a", "A", Path("T:/a.rehu"))
    folder_id = store.create_folder("F")
    assert folder_id is not None
    store.export_to(OTHER)
    refused: list[str] = []
    store.change_refused.connect(refused.append)
    mocker.patch.object(state_file, "write_state_file", return_value=False)

    store.add("b", "B", Path("T:/b.rehu"))
    store.create_folder("G")
    store.add_separator()
    store.rename(ref("a"), "Z")
    store.set_path("a", Path("D:/a.rehu"))
    store.move([ref("a")], folder_id)
    store.delete([ref("a")])
    store.add("a", "A", Path("T:/a.rehu"))
    store.open_catalog(catalog())
    store.import_from(OTHER)

    assert [text.split(". ")[0] for text in refused] == [
        "Failed to add the bookmark B",
        "Failed to create the folder G",
        "Failed to add a separator",
        "Failed to rename to Z",
        "Failed to update the bookmarks' paths",
        "Failed to move the bookmarks",
        "Failed to remove the bookmarks",
    ]
    assert all("could not be written" in text for text in refused)


@mark.parametrize("content", [newer(bookmark("a")), UNREADABLE[0]], ids=["readable", "unreadable"])
def test_a_copied_catalog_gets_a_newer_file_as_it_is(state_files: MemoryStateFiles, content: dict[str, Any]) -> None:
    """**Test steps:**

    * copy the bookmarks of a catalog whose file a later version wrote
    * verify the copy's file holds the same, its version and what this one does not know included
    """
    source, target = uuid4(), uuid4()
    seed(state_files, user_bookmarks_path(source), content)

    copy_bookmarks(source, target)

    assert json.loads(state_files.files[user_bookmarks_path(target)]) == content


# endregion

# region a copied catalog (#730)


def test_a_copied_catalog_gets_the_bookmarks_in_its_own_default_file(state_files: MemoryStateFiles) -> None:
    """They are read from wherever the original keeps them, and are apart from then on.

    **Test steps:**

    * keep an original's bookmarks in a chosen file and copy them to another catalog
    * verify the copy's default file holds them and the original's is as it was
    * copy those of a catalog with none, and verify no file is made
    """
    source, target, empty = uuid4(), uuid4(), UUID(int=7)
    shared_root_catalog_settings().set_bookmarks_file(source, shared_identity_settings().current_username, str(SHARED))
    seed(state_files, SHARED, values(folder("f", bookmark("a")), recent=("f",)))
    before = state_files.files[SHARED]

    copy_bookmarks(source, target)
    copy_bookmarks(empty, empty)

    copied = held(state_files, user_bookmarks_path(target))
    assert outline(copied) == [["f", "a"]]
    assert copied.recent_folder == "f"
    assert state_files.files[SHARED] == before
    assert user_bookmarks_path(empty) not in state_files.files


# endregion
