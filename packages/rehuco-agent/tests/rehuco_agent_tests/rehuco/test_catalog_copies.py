"""Tests for telling a copied ``.rehuco`` from a moved one, and giving the copy an id of its own (#730,
[[data-model#local-file-trio]]).

Every file is real, under ``tmp_path``; the catalogs' state is kept in memory.
"""

import json
import os
from pathlib import Path
from typing import Final
from uuid import UUID, uuid4

import pytest
from pytest import mark
from rehuco_agent.bookmarks.bookmarks_store import default_bookmarks_path
from rehuco_agent.rehuco.catalog_copies import CatalogCopies
from rehuco_agent.settings.catalog_state_store import CatalogState
from rehuco_core import CURRENT_REHUCO_VERSION, RehucoChangedError, RehucoFile

from rehuco_agent_tests.conftest import MemoryCatalogStateStore, MemoryStateFiles

pytestmark = mark.usefixtures("real_path_stat")

REHUCO_ID: Final = uuid4()
LAYOUT: Final = {"format": 1, "main": {"split": "h", "sizes": [300, 500], "children": []}}


def write_rehuco(path: Path, rehuco_id: UUID = REHUCO_ID, *, version: int = CURRENT_REHUCO_VERSION) -> RehucoFile:
    """Write a ``.rehuco`` with no roots and read it back.

    :param path: where to write it.
    :param rehuco_id: the id it holds.
    :param version: the format version it is stamped with.
    :returns: the file as read.
    """
    path.write_text(json.dumps({"format_version": version, "id": str(rehuco_id), "roots": []}), encoding="utf-8")
    return RehucoFile.load(path)


def copy_of(original: Path, name: str = "copy.rehuco") -> Path:
    """Copy a ``.rehuco`` beside itself.

    :param original: the file to copy.
    :param name: the copy's name.
    :returns: the copy's path.
    """
    copy = original.with_name(name)
    copy.write_bytes(original.read_bytes())
    return copy


def test_the_first_open_of_an_id_remembers_its_path_and_is_no_copy(tmp_path: Path) -> None:
    """An id never opened before has no original, and its file is remembered as where it came from.

    **Test steps:**

    * open a file whose id has no state
    * verify there is no original, and that its path is remembered
    """
    store = MemoryCatalogStateStore()
    home = write_rehuco(tmp_path / "home.rehuco")

    assert CatalogCopies(store).original_of(home) is None

    assert store.load(REHUCO_ID).rehuco_path == home.path


def test_the_same_file_opened_again_is_no_copy_whatever_its_spelling(tmp_path: Path) -> None:
    """A file reopened is not its own copy, also when its path is spelled in another case or form.

    **Test steps:**

    * open a file twice
    * verify there is no original either time
    * remember the file's path spelled in capitals, then open it again
    * verify there is no original, and that the path is remembered as the file spells it now
    """
    store = MemoryCatalogStateStore()
    home = write_rehuco(tmp_path / "home.rehuco")
    copies = CatalogCopies(store)
    assert copies.original_of(home) is None
    assert copies.original_of(home) is None
    store.states[REHUCO_ID].rehuco_path = Path(str(tmp_path / "home.rehuco").upper())

    assert copies.original_of(home) is None

    assert store.load(REHUCO_ID).rehuco_path == home.path


def test_one_file_reached_by_another_path_is_no_copy_of_itself(tmp_path: Path) -> None:
    """A file opened by a second spelling of its path -- a share's UNC path after its drive letter, here a hard link --
    is the same file, not a copy to give another id.

    **Test steps:**

    * open a file, then open it through a hard link to it
    * verify there is no original
    """
    store = MemoryCatalogStateStore()
    home = write_rehuco(tmp_path / "home.rehuco")
    copies = CatalogCopies(store)
    copies.original_of(home)
    os.link(tmp_path / "home.rehuco", tmp_path / "linked.rehuco")

    assert copies.original_of(RehucoFile.load(tmp_path / "linked.rehuco")) is None


def test_a_file_copied_from_a_remembered_one_is_offered_and_nothing_is_remembered(tmp_path: Path) -> None:
    """A second file with the id of one still there is its copy, and a copy left as it is stays one.

    **Test steps:**

    * open a file, then a byte-for-byte copy of it
    * verify the original is found, and that the remembered path is still the original's
    * open the copy again
    * verify the original is found again
    """
    store = MemoryCatalogStateStore()
    home = write_rehuco(tmp_path / "home.rehuco")
    copies = CatalogCopies(store)
    copies.original_of(home)
    copy = RehucoFile.load(copy_of(tmp_path / "home.rehuco"))

    assert copies.original_of(copy) == home.path

    assert store.load(REHUCO_ID).rehuco_path == home.path
    assert copies.original_of(copy) == home.path


@mark.parametrize("change", ["gone", "other-id", "unreadable"])
def test_a_file_whose_original_is_gone_or_changed_is_its_move(tmp_path: Path, change: str) -> None:
    """A remembered file that is gone, holds another id now, or cannot be read means the id moved: it is followed.

    **Test steps:**

    * open a file, copy it, then remove the original, give it another id, or damage it
    * open the copy
    * verify there is no original, and that the copy's path is remembered
    """
    store = MemoryCatalogStateStore()
    home = write_rehuco(tmp_path / "home.rehuco")
    copies = CatalogCopies(store)
    copies.original_of(home)
    moved = RehucoFile.load(copy_of(tmp_path / "home.rehuco"))
    if change == "gone":
        (tmp_path / "home.rehuco").unlink()
    elif change == "other-id":
        write_rehuco(tmp_path / "home.rehuco", uuid4())
    else:
        (tmp_path / "home.rehuco").write_text("not json", encoding="utf-8")

    assert copies.original_of(moved) is None

    assert store.load(REHUCO_ID).rehuco_path == moved.path


def test_a_file_newer_than_this_build_is_no_copy(tmp_path: Path) -> None:
    """A read-only file's id cannot be changed, so it is not offered one, and nothing is remembered of it.

    **Test steps:**

    * open a file, then a copy of it stamped newer than this build
    * verify there is no original, and that the remembered path is the first file's
    """
    store = MemoryCatalogStateStore()
    home = write_rehuco(tmp_path / "home.rehuco")
    copies = CatalogCopies(store)
    copies.original_of(home)
    newer = write_rehuco(tmp_path / "newer.rehuco", version=CURRENT_REHUCO_VERSION + 1)

    assert copies.original_of(newer) is None

    assert store.load(REHUCO_ID).rehuco_path == home.path


def test_a_file_never_saved_is_no_copy() -> None:
    """A file with no path has nowhere it was copied from, and nothing to remember.

    **Test steps:**

    * ask about a new file
    * verify there is no original and no state was written
    """
    store = MemoryCatalogStateStore()

    assert CatalogCopies(store).original_of(RehucoFile.new()) is None

    assert not store.states


def test_a_copy_split_has_an_id_of_its_own_and_its_originals_browsers(tmp_path: Path) -> None:
    """The new id is saved into the copy, its browsers are the original's, and the original is left as it was.

    **Test steps:**

    * remember a file and its browsers, then open a copy of it
    * split the copy
    * verify the copy on disk has a new id, and the original file the old one
    * verify the new id holds the browsers and the copy's path, and the old id still holds the browsers and its path
    """
    store = MemoryCatalogStateStore()
    home = write_rehuco(tmp_path / "home.rehuco")
    copies = CatalogCopies(store)
    copies.original_of(home)
    store.states[REHUCO_ID].layout = LAYOUT
    copy_path = copy_of(tmp_path / "home.rehuco")
    copy = RehucoFile.load(copy_path)

    copies.split_copy(copy)

    assert copy.rehuco_id != REHUCO_ID
    assert json.loads(copy_path.read_text(encoding="utf-8"))["id"] == str(copy.rehuco_id)
    assert json.loads((tmp_path / "home.rehuco").read_text(encoding="utf-8"))["id"] == str(REHUCO_ID)
    assert store.load(copy.rehuco_id) == CatalogState(LAYOUT, "", None, copy_path)
    assert store.load(REHUCO_ID) == CatalogState(LAYOUT, "", None, home.path)


def test_a_copy_split_has_its_originals_bookmarks(tmp_path: Path, state_files: MemoryStateFiles) -> None:
    """They are the copy's own from then on, as its browsers are (#780).

    **Test steps:**

    * keep a bookmark of a file, and split a copy of it
    * verify the copy's bookmarks file holds it, and the original's is as it was
    """
    copies = CatalogCopies(MemoryCatalogStateStore())
    copies.original_of(write_rehuco(tmp_path / "home.rehuco"))
    bookmarks = {
        "version": 1,
        "recent_folders": [],
        "items": [{"type": "bookmark", "uid": "a", "name": "A", "path": ""}],
    }
    original_file = default_bookmarks_path(REHUCO_ID)
    state_files.files[original_file] = json.dumps(bookmarks)
    copy = RehucoFile.load(copy_of(tmp_path / "home.rehuco"))

    copies.split_copy(copy)

    assert json.loads(state_files.files[default_bookmarks_path(copy.rehuco_id)]) == bookmarks
    assert json.loads(state_files.files[original_file]) == bookmarks


def test_a_copy_that_cannot_be_saved_gets_no_state(tmp_path: Path) -> None:
    """A copy changed on disk since it was read is not overwritten, and no state is made for the id it would have had.

    **Test steps:**

    * remember a file, open a copy of it, and change the copy on disk
    * split the copy
    * verify the save was refused, and that only the original's id has a state
    """
    store = MemoryCatalogStateStore()
    home = write_rehuco(tmp_path / "home.rehuco")
    copies = CatalogCopies(store)
    copies.original_of(home)
    copy_path = copy_of(tmp_path / "home.rehuco")
    copy = RehucoFile.load(copy_path)
    copy_path.write_text(copy_path.read_text(encoding="utf-8") + "\n", encoding="utf-8")

    with pytest.raises(RehucoChangedError):
        copies.split_copy(copy)

    assert list(store.states) == [REHUCO_ID]


def test_a_file_just_created_is_remembered(tmp_path: Path) -> None:
    """A file the app created is where its id came from, so a copy of it is found.

    **Test steps:**

    * remember a saved file, and a file never saved
    * verify the state of the first id holds its path, and that nothing was written for the second
    """
    store = MemoryCatalogStateStore()
    home = write_rehuco(tmp_path / "home.rehuco")
    copies = CatalogCopies(store)

    copies.remember(home)
    copies.remember(RehucoFile.new())

    assert store.load(REHUCO_ID).rehuco_path == home.path
    assert list(store.states) == [REHUCO_ID]
