"""Tests for telling the app's own files by their names alone (#433)."""

from pytest import mark
from rehuco_core import is_app_file_name


@mark.parametrize(
    "filename",
    [
        "info.rehu",
        "Lesson.REHU",
        "info.tc",
        "info.user-ioan.rehuser",
        "info.rehuterms",
        "info.rehuimg",
        "info.rehuimg-journal",
        "info.checksum",
        "info.rehu.lock",
        "info.checksum.lock",
        ".rehumove",
        "lesson.rehumove",
        "library.rehuco",
        "library.rehuco.lock",
        "tutorials.rehuroot",
        "cache.rehudb",
        "6f9a.user-ioan.bookmarks.json",
        "info.tc.orig",
    ],
)
def test_the_apps_own_files_are_told_by_name(filename: str) -> None:
    """A record, what stands beside it and the catalog's files are the app's, in any casing.

    **Test steps:**

    * ask about each name
    """
    assert is_app_file_name(filename)


@mark.parametrize(
    "filename",
    [
        "lesson.mp4",
        "info00.jpg",
        "notes.md",
        "project.zip",
        "yarn.lock",
        "scene.json",
        "files.md5",
        "rehu",
        "a.rehu.txt",
    ],
)
def test_other_files_are_not_the_apps(filename: str) -> None:
    """Content, a screenshot and a lookalike are not.

    **Test steps:**

    * ask about each name
    """
    assert not is_app_file_name(filename)
