"""Tests for what is trash on every machine (#804)."""

from pytest import mark
from rehuco_core import is_known_trash


@mark.parametrize(
    "name",
    [
        "Thumbs.db",
        "poses/THUMBS.DB",
        "._photo.jpg",
        "__MACOSX/photo.jpg",
        "poses/__MacOSX/deep/photo.jpg",
        ".Trash/photo.jpg",
        ".Trashes/501/photo.jpg",
        ".Trash-1000/files/photo.jpg",
        "$RECYCLE.BIN/S-1-5/photo.jpg",
        "@Recycle/photo.jpg",
        "#recycle/photo.jpg",
        "poses/.@__thumb/photo.jpg",
        "poses/@eaDir/photo.jpg/SYNOPHOTO_THUMB_M.jpg",
    ],
)
def test_trash_is_told(name: str) -> None:
    """A file of the systems' own, or anything in a folder they or a NAS keep, is trash whatever the case.

    **Test steps:**

    * ask of each name
    * verify it is trash
    """
    assert is_known_trash(name)


@mark.parametrize("name", ["", "photo.jpg", "trash/photo.jpg", "poses/__MACOSX", ".trash.jpg", "poses/my @eaDir/a.jpg"])
def test_content_is_not_trash(name: str) -> None:
    """A name that only resembles one of those is content: a folder's name counts whole, and only as a folder's.

    **Test steps:**

    * ask of each name
    * verify it is not trash
    """
    assert not is_known_trash(name)
