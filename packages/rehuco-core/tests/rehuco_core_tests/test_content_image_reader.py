"""Tests for reading content images one after another (#323), over real zips and files under ``tmp_path``."""

import zipfile
from pathlib import Path
from typing import Final

from pytest import fixture, raises, warns
from pytest_mock import MockerFixture
from rehuco_core import ContentImageEntry, ContentImageReader, ContentUnreadableError, read_archive_images

from rehuco_core_tests.scan_images_helpers import write_pack

EXTENSIONS: Final = (".jpg",)


@fixture(name="pack")
def fixture_pack(tmp_path: Path) -> Path:
    """An archive of two images.

    :param tmp_path: the test's folder.
    :returns: its path.
    """
    return write_pack(tmp_path / "pack.zip", {"a.jpg": b"first", "b.jpg": b"second"})


def entries(pack: Path) -> list[ContentImageEntry]:
    """An archive's images.

    :param pack: the archive.
    :returns: its entries.
    """
    listed = read_archive_images(pack, EXTENSIONS)
    assert listed is not None
    return listed


def read(reader: ContentImageReader, entry: ContentImageEntry) -> bytes:
    """One image's bytes.

    :param reader: what to read through.
    :param entry: the image.
    :returns: the bytes.
    """
    with reader.opened(entry) as image:
        return image.read()


def test_an_archive_is_opened_once_for_its_images(pack: Path, tmp_path: Path, mocker: MockerFixture) -> None:
    """Images of one archive are read from one open of it; one of another archive closes it.

    **Test steps:**

    * read both images of one archive, then one of another
    * verify the bytes, and that each archive was opened once
    * verify nothing is held after the reader closed: the archive can be deleted
    """
    other = write_pack(tmp_path / "other.zip", {"c.jpg": b"third"})
    opener = mocker.spy(zipfile, "ZipFile")
    first, second = entries(pack)
    (third,) = entries(other)
    opener.reset_mock()

    with ContentImageReader() as reader:
        assert [read(reader, entry) for entry in (first, second, third)] == [b"first", b"second", b"third"]

    assert opener.call_count == 2
    pack.unlink()
    other.unlink()


def test_a_loose_image_is_read_from_its_file(tmp_path: Path) -> None:
    """An image outside any archive is read as the file it is.

    **Test steps:**

    * read a loose image
    * verify its bytes
    """
    path = tmp_path / "loose.jpg"
    path.write_bytes(b"loose")

    with ContentImageReader() as reader:
        assert read(reader, ContentImageEntry(None, "loose.jpg", 5, file=path, mtime=1)) == b"loose"


def test_a_file_that_cannot_be_read_is_named(pack: Path, tmp_path: Path) -> None:
    """A missing file, an archive that is none, and one that was packed again since it was listed each raise naming the
    file, not the image.

    **Test steps:**

    * read a loose image that is gone, an image of a file that is no zip, and one whose archive changed
    * verify each error carries the file's path
    """
    gone = tmp_path / "gone.jpg"
    no_zip = tmp_path / "text.zip"
    no_zip.write_bytes(b"not a zip")
    first = entries(pack)[0]
    write_pack(pack, {"a.jpg": b"repacked"})

    for entry, path in (
        (ContentImageEntry(None, "gone.jpg", 1, file=gone), gone),
        (ContentImageEntry(no_zip, "a.jpg", 1), no_zip),
        (first, pack),
    ):
        with ContentImageReader() as reader, raises(ContentUnreadableError) as raised:
            read(reader, entry)
        assert raised.value.path == path
        assert str(path) in str(raised.value)


def test_two_members_of_one_name_are_told_apart(tmp_path: Path) -> None:
    """An archive may hold a name twice; each entry reads its own bytes.

    **Test steps:**

    * write a zip with one name twice, and read both entries
    * verify both contents come back
    """
    pack = tmp_path / "twice.zip"
    with zipfile.ZipFile(pack, "w") as archive, warns(UserWarning, match="Duplicate name"):
        archive.writestr("a.jpg", b"one")
        archive.writestr("a.jpg", b"other")

    with ContentImageReader() as reader:
        assert {read(reader, entry) for entry in entries(pack)} == {b"one", b"other"}
