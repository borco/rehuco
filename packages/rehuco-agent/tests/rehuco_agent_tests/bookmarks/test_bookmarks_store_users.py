"""Tests for BookmarksStore keeping a tree per user: whose is shown, and in which file (#793).

conftest's autouse ``state_files`` keeps every file in memory, by path.
"""

from pathlib import Path
from uuid import uuid4

from rehuco_agent.bookmarks.bookmarks_store import BookmarksStore, copy_bookmarks, default_bookmarks_path
from rehuco_agent.settings.identity_settings import shared_identity_settings
from rehuco_agent.settings.root_catalog_settings import RootCatalogSettings
from rehuco_core import RehucoFile
from rehuco_core.bookmarks import FileState

from rehuco_agent_tests.bookmarks_isolation import user_bookmarks_path
from rehuco_agent_tests.conftest import MemoryStateFiles

from .test_bookmarks_store import (  # noqa: F401  # pylint: disable=unused-import
    SHARED,
    file_fixture,
    held,
    path_fixture,
    seed,
    settings_fixture,
    store_fixture,
)
from .trees import bookmark, outline, values


def test_the_default_file_is_the_users_beside_the_catalogs_state(file: RehucoFile) -> None:
    """**Test steps:**

    * ask for a user's default file for a catalog
    * verify its folder and name
    """
    path = default_bookmarks_path(file.rehuco_id, "Ioan C\u0103lin")
    assert (path.parent.name, path.name) == ("catalogs", f"{file.rehuco_id}.user-ioan_calin.bookmarks.json")


def test_a_user_with_no_file_starts_empty_beside_the_old_one_which_an_import_brings_in(
    store: BookmarksStore, file: RehucoFile, path: Path, state_files: MemoryStateFiles
) -> None:
    """0.5.2 kept one file per catalog, whoever the user was: it is never read by itself, renamed or written.

    **Test steps:**

    * put a file 0.5.2 wrote beside the catalog's state and open the catalog: verify the tree is empty
    * bookmark a record, then import the old file
    * verify the user's own file holds both, and the old one is as it was
    """
    old = path.with_name(f"{file.rehuco_id}.bookmarks.json")
    seed(state_files, old, values(bookmark("a")))
    before = state_files.files[old]

    store.open_catalog(file)
    assert not outline(store.tree)
    assert store.file_state is FileState.WRITABLE
    store.add("b", "B", Path("T:/b.rehu"))
    assert store.import_from(old) == ""

    assert outline(held(state_files, path)) == ["b", "a"]
    assert state_files.files == {old: before, path: state_files.files[path]}


def test_a_change_of_the_user_shows_their_own_tree(
    store: BookmarksStore, file: RehucoFile, path: Path, state_files: MemoryStateFiles
) -> None:
    """**Test steps:**

    * bookmark a record, and change the current user: verify the tree is empty, and each surface is told, the
      user's change last
    * bookmark another as them: verify the first user's file is as it was
    * change back, and verify the first tree is shown again
    """
    identity = shared_identity_settings()
    first = identity.current_username
    store.add("a", "A", Path("T:/a.rehu"))
    before = state_files.files[path]
    heard: list[str] = []
    store.tree_reset.connect(lambda: heard.append("reset"))
    store.changed.connect(lambda: heard.append("changed"))
    store.file_state_changed.connect(lambda: heard.append("file"))
    store.user_changed.connect(lambda: heard.append("user"))

    identity.current_username = "someone else"

    assert not outline(store.tree)
    assert heard == ["reset", "changed", "file", "user"]
    assert store.username == "someone else"
    assert store.path == default_bookmarks_path(file.rehuco_id, "someone else")
    store.add("b", "B", Path("T:/b.rehu"))
    assert state_files.files[path] == before
    identity.current_username = first
    assert outline(store.tree) == ["a"]


def test_a_user_whose_name_folds_alike_has_the_same_file(store: BookmarksStore) -> None:
    """**Test steps:**

    * bookmark a record and respell the current user's name in upper case
    * verify nothing was read again, and the tree is as it was
    """
    identity = shared_identity_settings()
    identity.current_username = "ioan"
    store.add("a", "A", Path("T:/a.rehu"))
    heard: list[bool] = []
    store.file_state_changed.connect(lambda: heard.append(True))

    identity.current_username = "IOAN"

    assert outline(store.tree) == ["a"]
    assert not heard


def test_a_change_of_the_user_with_no_catalog_open_waits_for_one(store: BookmarksStore, file: RehucoFile) -> None:
    """**Test steps:**

    * close the catalog and change the user: verify there is still no file
    * open it again, and verify it is their file
    """
    store.close_catalog()
    shared_identity_settings().current_username = "someone else"
    assert store.path is None

    store.open_catalog(file)

    assert store.path == default_bookmarks_path(file.rehuco_id, "someone else")


def test_a_file_chosen_for_one_user_is_not_the_others(
    store: BookmarksStore, settings: RootCatalogSettings, file: RehucoFile, state_files: MemoryStateFiles
) -> None:
    """**Test steps:**

    * choose a file that holds a bookmark for a user who is not current: verify nothing changes
    * make them current, and verify their file is shown
    """
    seed(state_files, SHARED, values(bookmark("b")))
    settings.set_bookmarks_file(file.rehuco_id, "someone else", str(SHARED))
    assert not outline(store.tree)

    shared_identity_settings().current_username = "someone else"

    assert outline(store.tree) == ["b"]


def test_a_copied_catalog_gets_no_other_users_bookmarks(state_files: MemoryStateFiles) -> None:
    """**Test steps:**

    * keep bookmarks of a catalog for the current user and for another, and copy them to another catalog
    * verify the copy has the current user's alone
    """
    source, target = uuid4(), uuid4()
    seed(state_files, user_bookmarks_path(source), values(bookmark("a")))
    seed(state_files, default_bookmarks_path(source, "someone else"), values(bookmark("b")))

    copy_bookmarks(source, target)

    assert outline(held(state_files, user_bookmarks_path(target))) == ["a"]
    assert len(state_files.files) == 3
