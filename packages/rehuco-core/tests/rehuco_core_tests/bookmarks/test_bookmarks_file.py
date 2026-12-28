"""Tests for the reader of a user's bookmarks file (#793, [[appendices.settings-pages#bookmarks-file]])."""

import json
import logging
from pathlib import Path
from typing import Any
from uuid import UUID

from pytest import LogCaptureFixture, fixture, mark, raises
from pytest_mock import MockerFixture
from rehuco_core.bookmarks import BookmarksFile, FileState, bookmarks_file_name, read_chosen_bookmarks_files

from .trees import bookmark, folder, outline, values

CATALOG = UUID(int=7)


@fixture(name="path")
def path_fixture(tmp_path: Path) -> Path:
    """Where the file is, once a test writes it.

    :param tmp_path: a folder of the test's own.
    :returns: the path.
    """
    return tmp_path / bookmarks_file_name(CATALOG, "ioan")


@mark.parametrize(
    ("username", "slug"),
    [("Ioan C\u0103lin", "ioan_calin"), ("IOAN", "ioan"), ("\u0418\u0432\u0430\u043d", "ivan")],
    ids=["accent", "case", "cyrillic"],
)
def test_the_file_is_named_by_the_catalog_and_the_users_slug(username: str, slug: str) -> None:
    """The name a user's sidecar carries, so names that fold alike share a file.

    **Test steps:**

    * name a user's file
    * verify the name
    """
    assert bookmarks_file_name(CATALOG, username) == f"{CATALOG}.user-{slug}.bookmarks.json"


def test_the_chosen_files_are_read_from_json_text() -> None:
    """**Test steps:**

    * read a setting's text naming one file
    * verify it is answered by its default name
    """
    assert read_chosen_bookmarks_files('{"a.bookmarks.json": "T:/mine.json"}') == {"a.bookmarks.json": "T:/mine.json"}


@mark.parametrize("text", ["not json", "[]", '{"id": 3}', "[" * 200_000], ids=["text", "list", "number", "deep"])
def test_chosen_files_that_are_no_paths_are_dropped(caplog: LogCaptureFixture, text: str) -> None:
    """**Test steps:**

    * read something else than an object of strings
    * verify no file is chosen and the log says so
    """
    assert read_chosen_bookmarks_files(text) == {}
    assert "The bookmarks files are not" in caplog.text


def test_a_name_with_no_slug_names_no_file() -> None:
    """**Test steps:**

    * name the file of a user whose name leaves nothing
    * verify a ``ValueError``
    """
    with raises(ValueError, match="leaves nothing"):
        bookmarks_file_name(CATALOG, "???")


def test_a_file_of_this_version_is_read_whole_and_left_as_it_is(path: Path) -> None:
    """**Test steps:**

    * write a file and read it
    * verify it is writable, its tree and recent folders, and that the file did not change
    """
    path.write_text(json.dumps(values(folder("f", bookmark("a")), bookmark("b"), recent=("f",))), encoding="utf-8")
    before = path.read_bytes()

    file = BookmarksFile.read(path)

    assert file.state is FileState.WRITABLE and not file.is_newer
    tree = file.tree()
    assert outline(tree) == [["f", "a"], "b"]
    assert tree.recent_folders == ["f"]
    assert path.read_bytes() == before


def test_a_file_that_is_not_there_is_empty_and_may_be_written(path: Path, caplog: LogCaptureFixture) -> None:
    """**Test steps:**

    * read a file that is not there
    * verify it holds nothing, is writable, was not made, and nothing was logged
    """
    file = BookmarksFile.read(path)

    assert file == BookmarksFile(FileState.WRITABLE, None)
    assert not file.is_newer and not outline(file.tree())
    assert not path.exists()
    assert not caplog.records


@mark.parametrize(
    ("items", "state", "shown"),
    [
        ([bookmark("a"), {"type": "tag"}], FileState.NEWER, ["a"]),
        ([], FileState.NEWER, []),
        ([{"type": "tag"}], FileState.UNREADABLE, []),
        ({"a": 1}, FileState.UNREADABLE, []),
    ],
    ids=["items", "empty", "unknown-items", "no-list"],
)
def test_a_newer_file_is_read_as_far_as_this_version_can(
    path: Path, items: object, state: FileState, shown: list[Any]
) -> None:
    """**Test steps:**

    * read a later version's file, of items this one knows, none, only unknown ones, or no list of them
    * verify it is newer, whether it can be shown, what it shows, and that its values are answered as they are
    """
    content = {"version": 2, "items": items, "added": "later"}
    path.write_text(json.dumps(content), encoding="utf-8")

    file = BookmarksFile.read(path)

    assert file.state is state and file.is_newer
    assert outline(file.tree()) == shown
    assert file.values == content


@mark.parametrize(
    "data",
    [
        b"not json",
        b"\xff\xfe",
        b"[" * 100_000,
        b"[]",
        json.dumps({**values(bookmark("z")), "version": 0}).encode(),
        json.dumps({**values(bookmark("z")), "version": "2"}).encode(),
        json.dumps({"items": []}).encode(),
        json.dumps({"version": 1, "layout": {}}).encode(),
    ],
    ids=["damaged", "not-text", "nested", "no-object", "older", "version-as-text", "no-version", "no-bookmarks"],
)
def test_a_file_that_is_no_bookmarks_is_unreadable_and_logged(
    path: Path, caplog: LogCaptureFixture, data: bytes
) -> None:
    """**Test steps:**

    * read a file that is damaged, or of a shape or a version this one does not know
    * verify it is unreadable and holds nothing, and the log names it
    """
    path.write_bytes(data)

    with caplog.at_level(logging.WARNING):
        file = BookmarksFile.read(path)

    assert file == BookmarksFile(FileState.UNREADABLE, None)
    assert not file.is_newer and not outline(file.tree())
    assert str(path) in caplog.text


def test_a_locked_file_is_unreadable_and_logged(mocker: MockerFixture, path: Path, caplog: LogCaptureFixture) -> None:
    """**Test steps:**

    * read a file whose read is refused
    * verify it is unreadable, and the log names it
    """
    mocker.patch.object(Path, "read_text", side_effect=PermissionError)

    assert BookmarksFile.read(path).state is FileState.UNREADABLE
    assert str(path) in caplog.text
