"""Tests for pointing a root of a ``.rehuco`` at another location and moving its ``.rehuroot`` to another file (#717).

Split from ``test_rehuco_file.py``, whose helpers it uses. Real files in ``tmp_path``.
"""

import logging
from pathlib import Path

import pytest
from pytest import LogCaptureFixture, fixture
from pytest_mock import MockerFixture
from rehuco_core import RehucoChangedError, RehucoFile, RehurootChangedError, RehurootFile

from rehuco_core_tests.test_rehuco_file import HOME, ROOT_IDS, read_json, write_home, write_json


def refuse_deleting(mocker: MockerFixture, refused: Path) -> None:
    """Make deleting one file fail, as a file held open by another program does; every other deletion -- a lock
    file's among them -- goes ahead.

    :param mocker: pytest-mock's fixture.
    :param refused: the file whose deletion fails.
    """
    unlink = Path.unlink

    def refusing(path: Path, missing_ok: bool = False) -> None:
        """``Path.unlink``, failing for ``refused``.

        :param path: the file to delete.
        :param missing_ok: whether a missing file is fine.
        :raises PermissionError: ``path`` is ``refused``.
        """
        if path == refused:
            raise PermissionError("in use")
        unlink(path, missing_ok=missing_ok)

    mocker.patch.object(Path, "unlink", autospec=True, side_effect=refusing)


def warnings_of(caplog: LogCaptureFixture) -> list[str]:
    """What the ``.rehuco`` module logged.

    :param caplog: pytest's log capture.
    :returns: its messages, in order.
    """
    return [record.getMessage() for record in caplog.records if record.name == "rehuco_core.rehuco_file"]


@fixture
def home(tmp_path: Path) -> RehucoFile:
    """A loaded copy of ``HOME``: three roots, one in a subfolder.

    :param tmp_path: pytest's temporary directory.
    :returns: the loaded file.
    """
    return RehucoFile.load(write_home(tmp_path))


# region A root's location


def test_a_new_location_is_written_to_the_root_file_alone(tmp_path: Path, home: RehucoFile) -> None:
    """A root pointed elsewhere keeps its id and writes its ``.rehuroot``; the ``.rehuco`` is not written.

    **Test steps:**

    * set the first root's location and save
    * verify the root as read back, its file's location and the ``.rehuco``'s bytes unchanged
    """
    before = (tmp_path / "home.rehuco").read_bytes()

    home.set_root_location(0, "//nas/data/courses")
    home.save()

    assert (home.roots[0].root_id, home.roots[0].location) == (
        RehucoFile.load(tmp_path / "home.rehuco").roots[0].root_id,
        "//nas/data/courses",
    )
    assert read_json(tmp_path / "tutorials.rehuroot")["location"] == "//nas/data/courses"
    assert (tmp_path / "home.rehuco").read_bytes() == before


def test_a_location_another_root_has_is_refused(home: RehucoFile) -> None:
    """Two roots of one catalog are never one location, whatever its case.

    **Test steps:**

    * point the first root at the second's location, spelled in another case
    * verify ``ValueError`` and the location kept
    """
    with pytest.raises(ValueError, match="Already a root"):
        home.set_root_location(0, "//RYZEN-5600/e/discs")

    assert home.roots[0].location == "//nas/data/tutorials"


def test_a_root_keeps_its_own_location(home: RehucoFile) -> None:
    """A root set to the location it has is not a clash with itself.

    **Test steps:**

    * set the first root's location to its own, in another case
    * verify it is taken
    """
    home.set_root_location(0, "//NAS/data/tutorials")

    assert home.roots[0].location == "//NAS/data/tutorials"


def test_an_unreadable_root_takes_no_location(tmp_path: Path) -> None:
    """A root whose file cannot be read has nothing to point elsewhere.

    **Test steps:**

    * delete a root file, load the catalog and set that root's location
    * verify ``ValueError`` naming the problem
    """
    write_home(tmp_path)
    (tmp_path / "discs.rehuroot").unlink()
    home = RehucoFile.load(tmp_path / "home.rehuco")

    with pytest.raises(ValueError, match="could not be read"):
        home.set_root_location(1, "//nas/data/discs")


# endregion

# region Moving a root file


def test_a_moved_root_file_is_the_same_root_and_the_old_file_is_gone(tmp_path: Path, home: RehucoFile) -> None:
    """The root file moves whole: the new one is the same root, the ``.rehuco`` names it relative to itself, and the
    old one is deleted.

    **Test steps:**

    * move the first root's file into a subfolder, given relative to the ``.rehuco``
    * verify the root shows the new file, the old file is gone and the new one holds the root
    * verify the ``.rehuco``'s reference, the other references kept, and the catalog read back
    """
    (tmp_path / "moved").mkdir()

    home.move_root_file(0, Path("moved/tutorials.rehuroot"))

    moved = tmp_path / "moved" / "tutorials.rehuroot"
    assert home.roots[0].file == moved
    assert not (tmp_path / "tutorials.rehuroot").exists()
    assert read_json(moved) == {
        "format_version": 1,
        "id": ROOT_IDS[0],
        "label": "tutorials",
        "location": "//nas/data/tutorials",
        "layouts": {"*": ["*"]},
        "fallbacks": {},
    }
    saved = read_json(tmp_path / "home.rehuco")
    assert saved == {
        **HOME,
        "roots": [
            {"file": "moved/tutorials.rehuroot"},
            {"file": "discs.rehuroot", "some_future_reference_key": 7},
            {"file": "shared/refs.rehuroot"},
        ],
    }
    reread = RehucoFile.load(tmp_path / "home.rehuco")
    assert [str(root.root_id) for root in reread.roots] == list(ROOT_IDS)


def test_a_root_file_is_never_moved_onto_a_file_already_there(tmp_path: Path, home: RehucoFile) -> None:
    """A file already there, or one another reference names, is refused before anything is written.

    **Test steps:**

    * put a file where the root file would go, and move the first root's file there
    * move it onto the second root's file
    * verify ``ValueError`` each time, and the files and the reference as they were
    """
    (tmp_path / "taken.rehuroot").write_text("someone else's", encoding="utf-8")
    before = (tmp_path / "home.rehuco").read_bytes()

    with pytest.raises(ValueError, match="already there"):
        home.move_root_file(0, tmp_path / "taken.rehuroot")
    with pytest.raises(ValueError, match="already there"):
        home.move_root_file(0, tmp_path / "discs.rehuroot")

    assert (tmp_path / "taken.rehuroot").read_text(encoding="utf-8") == "someone else's"
    assert (tmp_path / "tutorials.rehuroot").exists()
    assert home.roots[0].file == tmp_path / "tutorials.rehuroot"
    assert (tmp_path / "home.rehuco").read_bytes() == before


def test_a_rehuco_that_cannot_be_saved_puts_the_root_file_back(tmp_path: Path, home: RehucoFile) -> None:
    """When the ``.rehuco`` is refused, the new root file is deleted and the reference names the old one, kept.

    **Test steps:**

    * change the ``.rehuco`` on disk, as another machine would, and move the first root's file
    * verify ``RehucoChangedError``, the new file gone, the old one kept, and the reference as it was
    """
    other = {**HOME, "some_future_key": "another machine's"}
    write_json(tmp_path / "home.rehuco", other)

    with pytest.raises(RehucoChangedError):
        home.move_root_file(0, tmp_path / "moved.rehuroot")

    assert not (tmp_path / "moved.rehuroot").exists()
    assert (tmp_path / "tutorials.rehuroot").exists()
    assert home.roots[0].file == tmp_path / "tutorials.rehuroot"
    assert read_json(tmp_path / "home.rehuco") == other


def test_a_new_root_file_that_cannot_be_written_changes_nothing(
    mocker: MockerFixture, tmp_path: Path, home: RehucoFile
) -> None:
    """A failed write of the new root file is the first step failing: nothing else is touched.

    **Test steps:**

    * make writing fail, and move the first root's file
    * verify the ``OSError``, the old file kept and the reference as it was
    """
    mocker.patch("rehuco_core.rehuroot_file.atomic_write_text", side_effect=OSError("disk full"))

    with pytest.raises(OSError, match="disk full"):
        home.move_root_file(0, tmp_path / "moved.rehuroot")

    assert (tmp_path / "tutorials.rehuroot").exists()
    assert home.roots[0].file == tmp_path / "tutorials.rehuroot"


def test_an_old_root_file_that_cannot_be_deleted_is_logged_and_left(
    mocker: MockerFixture, caplog: LogCaptureFixture, tmp_path: Path, home: RehucoFile
) -> None:
    """The move stands once the ``.rehuco`` names the new file: an old file that will not go is only logged.

    **Test steps:**

    * make deleting fail, and move the first root's file
    * verify the reference names the new file, the ``.rehuco`` was saved, and a warning names the old file
    """
    refuse_deleting(mocker, tmp_path / "tutorials.rehuroot")

    with caplog.at_level(logging.WARNING, logger="rehuco_core.rehuco_file"):
        home.move_root_file(0, tmp_path / "moved.rehuroot")

    assert home.roots[0].file == tmp_path / "moved.rehuroot"
    assert read_json(tmp_path / "home.rehuco")["roots"][0] == {"file": "moved.rehuroot"}
    assert (tmp_path / "tutorials.rehuroot").exists()
    assert warnings_of(caplog) == [
        f"Could not delete the root file moved away from, {tmp_path / 'tutorials.rehuroot'}: in use"
    ]


def test_a_new_root_file_that_cannot_be_taken_back_is_logged(
    mocker: MockerFixture, caplog: LogCaptureFixture, tmp_path: Path, home: RehucoFile
) -> None:
    """A rollback whose deletion fails still puts the reference back and raises the save's error.

    **Test steps:**

    * change the ``.rehuco`` on disk, make deleting fail, and move the first root's file
    * verify ``RehucoChangedError``, the reference as it was, and a warning naming the new file
    """
    write_json(tmp_path / "home.rehuco", {**HOME, "some_future_key": "another machine's"})
    refuse_deleting(mocker, tmp_path / "moved.rehuroot")

    with caplog.at_level(logging.WARNING, logger="rehuco_core.rehuco_file"), pytest.raises(RehucoChangedError):
        home.move_root_file(0, tmp_path / "moved.rehuroot")

    assert home.roots[0].file == tmp_path / "tutorials.rehuroot"
    assert warnings_of(caplog) == [
        f"Could not delete the root file just written, {tmp_path / 'moved.rehuroot'}: in use"
    ]


def test_a_read_only_catalog_moves_no_root_file(tmp_path: Path) -> None:
    """A ``.rehuco`` newer than this build is not edited: nothing is written.

    **Test steps:**

    * load a catalog stamped newer and move a root's file
    * verify ``ValueError`` and no new file
    """
    write_home(tmp_path, {**HOME, "format_version": 99})
    home = RehucoFile.load(tmp_path / "home.rehuco")

    with pytest.raises(ValueError, match="read-only"):
        home.move_root_file(0, tmp_path / "moved.rehuroot")

    assert not (tmp_path / "moved.rehuroot").exists()


def test_an_unreadable_root_file_is_not_moved(tmp_path: Path) -> None:
    """A root whose file cannot be read has nothing to copy.

    **Test steps:**

    * delete a root file, load the catalog and move that root's file
    * verify ``ValueError`` naming the problem
    """
    write_home(tmp_path)
    (tmp_path / "discs.rehuroot").unlink()
    home = RehucoFile.load(tmp_path / "home.rehuco")

    with pytest.raises(ValueError, match="could not be read"):
        home.move_root_file(1, tmp_path / "moved.rehuroot")


# endregion


# region A root's file written elsewhere in the app


def written_elsewhere(path: Path) -> RehurootFile:
    """A root's file given a temporary folder and saved, by a copy of it read apart from the catalog's.

    :param path: the ``.rehuroot``.
    :returns: the file as written.
    """
    root = RehurootFile.load(path)
    root.temporary_folder = "__STAGING"
    root.save()
    return root


def test_a_root_written_elsewhere_is_taken_and_edited_on(tmp_path: Path, home: RehucoFile) -> None:
    """A copy names its root's temporary folder in a file the catalog holds open: once taken, the next edit of the root
    is made over it rather than refused as changed on disk (#739).

    **Test steps:**

    * write a root's temporary folder apart from the loaded catalog, and verify an edit of the root is refused as
      changed; then load the catalog again and have it take the file
    * relabel the root and save
    * verify the file has both edits
    """
    written = written_elsewhere(tmp_path / "tutorials.rehuroot")
    home.relabel_root(0, "Refused")
    with pytest.raises(RehurootChangedError):
        home.save()

    home = RehucoFile.load(tmp_path / "home.rehuco")
    written.temporary_folder = "__LATER"
    written.save()
    assert home.adopt_root(written)
    home.relabel_root(0, "Courses")
    home.save()

    data = read_json(tmp_path / "tutorials.rehuroot")
    assert (data["label"], data["temporary_folder"]) == ("Courses", "__LATER")


def test_a_root_with_an_edit_not_saved_keeps_it(tmp_path: Path, home: RehucoFile) -> None:
    """An unsaved edit is never dropped for the file as another part wrote it: the save judges it.

    **Test steps:**

    * relabel a root, then hand over its file as written elsewhere
    * verify it is not taken and the label is still the edit's
    """
    home.relabel_root(0, "Edited")

    assert not home.adopt_root(written_elsewhere(tmp_path / "tutorials.rehuroot"))

    assert home.roots[0].label == "Edited"


def test_a_file_the_catalog_does_not_list_is_not_taken(tmp_path: Path, home: RehucoFile) -> None:
    """Another root's file, and the same root in a file moved elsewhere, are not the catalog's.

    **Test steps:**

    * hand over a new root's file, and a copy of a listed root's at another path
    * verify neither is taken
    """
    listed = RehurootFile.load(tmp_path / "tutorials.rehuroot")

    assert not home.adopt_root(RehurootFile.new(tmp_path / "new.rehuroot", "//nas/data/new", "New"))
    assert not home.adopt_root(listed.copy_to(tmp_path / "elsewhere.rehuroot"))


# endregion
