"""Tests for what a verified copy names in its journal before it makes it, and what it takes back after a crash (#736).

Split from :mod:`test_verified_copy`, whose fixtures and helpers are imported by name, so that module stays under its
size cap.
"""

from pathlib import Path
from typing import Any

from pytest import raises
from pytest_mock import MockerFixture
from rehuco_core import CopyJournal

from rehuco_core_tests.test_verified_copy import (
    CONTENT,
    DENIED,
    NEW_NAME,
    copier,
    make_file_record,
    make_folder_record,
    tree,
)

# region claiming before making


def test_a_folder_record_s_folders_are_claimed_once_before_they_are_made(tmp_path: Path) -> None:
    """The journal names every folder a copy will make before any is made, and the caller is told once, then.

    **Test steps:**

    * copy a folder record into a destination that does not exist yet, noting at each claim what the journal names
      and whether the record's folder exists
    * check there was one claim, the journal then named every folder made, and none existed yet
    """
    record = make_folder_record(tmp_path / "a")
    into = tmp_path / "b" / "Smith"
    journal = CopyJournal()
    claims: list[tuple[list[str], bool]] = []

    copier(record, into).copy(journal, claim=lambda: claims.append((list(journal.made), (into / NEW_NAME).exists())))

    assert claims == [(journal.made, False)]
    assert journal.made[:3] == ["..", ".", NEW_NAME]


def test_a_file_record_s_files_are_claimed_each_before_it_is_written(tmp_path: Path) -> None:
    """A file record's files are its own entry, in a folder that is not the copy's, so each is named and the caller
    told before its first byte is written.

    **Test steps:**

    * copy a file record into a folder that exists, noting at each claim the file the journal last named and whether
      it exists
    * check every file was claimed once, before it existed, and no folder was made
    """
    record = make_file_record(tmp_path / "a")
    into = tmp_path / "b"
    into.mkdir()
    journal = CopyJournal()
    claims: list[tuple[str, bool]] = []

    copier(record, into, "bar").copy(
        journal, claim=lambda: claims.append((journal.written[-1], (into / journal.written[-1]).exists()))
    )

    assert sorted(claims) == [(name, False) for name in ["bar.checksum", "bar.rehu", "bar.zip", "bar00.jpg"]]
    assert not journal.made


def test_the_record_s_own_folder_made_by_someone_else_meanwhile_is_refused_not_adopted(tmp_path: Path) -> None:
    """A folder that appears between the claim and the copy making it is someone else's: the copy refuses it, its
    journal no longer names it, and taking the copy back leaves what is in it.

    **Test steps:**

    * copy a folder record, making its folder at the destination, with a file in it, when the copy claims
    * check the copy refused with *already exists*, its journal names neither that folder nor anything in it
    * take the copy back, and check the other file is still there
    """
    record = make_folder_record(tmp_path / "a")
    into = tmp_path / "b"
    into.mkdir()
    copy = copier(record, into)
    journal = CopyJournal()

    def theirs() -> None:
        """Someone else makes the folder, and puts a file in it."""
        (into / NEW_NAME).mkdir()
        (into / NEW_NAME / "theirs.bin").write_bytes(CONTENT)

    with raises(FileExistsError, match="already exists"):
        copy.copy(journal, claim=theirs)

    assert not journal.made and not journal.written
    assert not copy.remove_copy(journal)
    assert (into / NEW_NAME / "theirs.bin").read_bytes() == CONTENT


def test_a_parent_made_by_someone_else_meanwhile_is_not_the_copy_s(tmp_path: Path) -> None:
    """A parent folder another move makes between the claim and this copy making it is used, and left out of the
    journal, so taking the copy back never counts it as this copy's.

    **Test steps:**

    * copy a folder record into a folder that does not exist, making that folder when the copy claims
    * check the copy is whole and the journal names the record's folders but not that one
    """
    record = make_folder_record(tmp_path / "a")
    into = tmp_path / "b"
    journal = CopyJournal()

    copier(record, into).copy(journal, claim=lambda: into.mkdir(exist_ok=True))

    assert tree(into / NEW_NAME) == tree(record.parent)
    assert "." not in journal.made
    assert NEW_NAME in journal.made


def test_a_folder_that_could_not_be_made_leaves_the_journal(tmp_path: Path, mocker: MockerFixture) -> None:
    """A copy whose folder could not be made holds nothing, so its journal names nothing it did not make (#681: a move
    with nothing there reads its buckets again).

    **Test steps:**

    * make creating the record's folder at the destination refuse, then copy a folder record
    * check the copy raised and its journal names no folder
    """
    record = make_folder_record(tmp_path / "a")
    into = tmp_path / "b"
    into.mkdir()
    real = Path.mkdir

    def refuse(self: Path, *args: Any, **kwargs: Any) -> None:
        if self.name == NEW_NAME:
            raise PermissionError(DENIED, "Access is denied", str(self))
        real(self, *args, **kwargs)

    mocker.patch.object(Path, "mkdir", autospec=True, side_effect=refuse)
    journal = CopyJournal()

    with raises(PermissionError):
        copier(record, into).copy(journal, claim=lambda: None)

    assert not journal.made


def test_parents_made_before_the_record_s_folder_failed_stay_in_the_journal(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    """A parent the copy made is its own even when the record's folder then could not be made: it stays in the
    journal, for a cancel to take back, and the folders after it leave.

    **Test steps:**

    * make creating the record's folder refuse, then copy a folder record into a folder that does not exist yet
    * check the copy raised, the parent was made, and the journal names that parent alone
    """
    record = make_folder_record(tmp_path / "a")
    into = tmp_path / "b"
    real = Path.mkdir

    def refuse(self: Path, *args: Any, **kwargs: Any) -> None:
        if self.name == NEW_NAME:
            raise PermissionError(DENIED, "Access is denied", str(self))
        real(self, *args, **kwargs)

    mocker.patch.object(Path, "mkdir", autospec=True, side_effect=refuse)
    journal = CopyJournal()

    with raises(PermissionError):
        copier(record, into).copy(journal, claim=lambda: None)

    assert into.is_dir()
    assert journal.made == ["."]


# endregion

# region taking back what a crash left


def test_a_copy_resumed_after_a_crash_adopts_what_its_journal_never_named(tmp_path: Path) -> None:
    """A run that crashed wrote files after the journal was last written down; inside the record's own folder they
    are the copy's, so a resumed copy goes on over them rather than refusing its own folder.

    **Test steps:**

    * copy a folder record, then keep only the folders of its journal, as a state written before the files were
    * copy again with that journal
    * check the copy is whole and the journal now names its files
    """
    record = make_folder_record(tmp_path / "a")
    copy = copier(record, tmp_path / "b")
    written = CopyJournal()
    copy.copy(written)
    journal = CopyJournal(made=list(written.made))

    copy.copy(journal)

    assert tree(copy.target.parent) == tree(record.parent)
    assert sorted(journal.written) == sorted(written.written)


def test_a_copy_s_folders_there_and_not_in_its_journal_are_named(tmp_path: Path) -> None:
    """The folders a crashed run made after its journal was last written down are named in it from what is at the
    target, by the names the record carries, so taking the copy back removes them too (#736).

    **Test steps:**

    * copy a folder record, keeping a journal naming its files alone
    * name what is there in it
    * check it names the record's folders the copy made, and taking the copy back leaves none of them
    """
    record = make_folder_record(tmp_path / "a")
    into = tmp_path / "b"
    copy = copier(record, into)
    written = CopyJournal()
    copy.copy(written)
    journal = CopyJournal(written=list(written.written))

    copy.name_there(journal)

    assert sorted(journal.made) == sorted(made for made in written.made if made != ".")
    assert not copy.remove_copy(journal)
    assert not (into / NEW_NAME).exists()


def test_an_undo_leaves_what_its_journal_never_named_and_says_so(tmp_path: Path) -> None:
    """Taking a copy back removes only what its journal names: a file a crashed run wrote unnamed stays, with the
    folders holding it, reported -- nothing proves it is the copy's (#736, the owner's choice until #744).

    **Test steps:**

    * copy a folder record, then take it back with a journal naming its folders only
    * check its content file is still there, and its folder is among what is reported as not removed
    """
    record = make_folder_record(tmp_path / "a")
    into = tmp_path / "b"
    copy = copier(record, into)
    written = CopyJournal()
    copy.copy(written)

    left = copy.remove_copy(CopyJournal(made=list(written.made)))

    assert (into / NEW_NAME / "content.zip").read_bytes() == CONTENT
    assert str(into / NEW_NAME) in [item.path for item in left]


def test_an_undo_says_which_folders_it_named_were_never_made(tmp_path: Path) -> None:
    """A folder named before a crash and never made is not something taken back: the undo says which those are, so
    whoever counts what was removed does not count them.

    **Test steps:**

    * take a copy back that never ran, with a journal naming a folder
    * check nothing is reported as left, and the folder is told as never made
    """
    record = make_folder_record(tmp_path / "a")
    into = tmp_path / "b"
    into.mkdir()
    absent: list[str] = []

    left = copier(record, into).remove_copy(CopyJournal(made=[NEW_NAME]), absent)

    assert not left
    assert absent == [NEW_NAME]


# endregion

# region a claim that is refused


def test_folders_whose_claim_is_refused_are_not_made(tmp_path: Path) -> None:
    """A caller that cannot write the journal down refuses the claim by raising: the folders are then not made, and
    the journal no longer names them.

    **Test steps:**

    * copy a folder record into a folder that does not exist, raising at the claim
    * check the error came out, no folder was made, and the journal names nothing
    """
    record = make_folder_record(tmp_path / "a")
    into = tmp_path / "b" / "Smith"
    journal = CopyJournal()

    def refuse() -> None:
        """The journal could not be written down."""
        raise RuntimeError("not written down")

    with raises(RuntimeError):
        copier(record, into).copy(journal, claim=refuse)

    assert not (tmp_path / "b").exists()
    assert journal == CopyJournal()


def test_a_file_whose_claim_is_refused_is_not_written(tmp_path: Path) -> None:
    """A file record's file whose claim is refused is not written, and leaves the journal.

    **Test steps:**

    * copy a file record into a folder that exists, raising at the first claim
    * check the error came out, the folder holds nothing, and the journal names nothing
    """
    record = make_file_record(tmp_path / "a")
    into = tmp_path / "b"
    into.mkdir()
    journal = CopyJournal()

    def refuse() -> None:
        """The journal could not be written down."""
        raise RuntimeError("not written down")

    with raises(RuntimeError):
        copier(record, into, "bar").copy(journal, claim=refuse)

    assert not list(into.iterdir())
    assert journal == CopyJournal()


# endregion
