"""Tests for a root's temporary folder as walks see it: a path in it, and the folders a walk passes over (#735).

Spelling only, but for :meth:`PassedOverFolders.matches`'s one ``stat`` of two parents, which is mocked.
"""

from pathlib import Path
from typing import Any, Final

from pytest import mark, param
from pytest_mock import MockerFixture
from rehuco_core import (
    DEFAULT_TEMPORARY_FOLDER,
    DEFAULT_TEMPORARY_FOLDER_NAMING,
    PassedOverFolders,
    TemporaryFolderNaming,
    is_in_temporary_folder,
)

SAMEFILE: Final = "rehuco_core.temporary_folders.os.path.samefile"

ROOT: Final = Path("U:/Tutorials")


@mark.parametrize(
    "path",
    [
        param(ROOT / "__TMP", id="the-folder"),
        param(ROOT / "__TMP" / "Intro" / "Intro.rehu", id="beneath-it"),
        param(ROOT / "__tmp" / "Intro", id="other-case"),
        param(Path("u:/tutorials/__Tmp"), id="root-in-other-case"),
    ],
)
def test_a_path_at_or_beneath_the_temporary_folder_is_in_it(path: Path) -> None:
    """The folder itself and anything beneath it is in transit, folding case throughout (#735).

    **Test steps:**

    * ask whether the path is in ``U:/Tutorials``'s ``__TMP``
    * verify it is
    """
    assert is_in_temporary_folder(path, ROOT, "__TMP")


@mark.parametrize(
    "path",
    [
        param(ROOT, id="the-root-itself"),
        param(ROOT / "__TMP2" / "Intro", id="a-longer-name"),
        param(ROOT / "Intro" / "__TMP", id="a-deeper-folder-of-the-name"),
        param(Path("U:/Courses/__TMP"), id="another-root"),
        param(Path("U:/"), id="above-the-root"),
    ],
)
def test_a_path_elsewhere_is_not_in_the_temporary_folder(path: Path) -> None:
    """Only the root's own top-level folder of the name counts (#735).

    **Test steps:**

    * ask whether the path is in ``U:/Tutorials``'s ``__TMP``
    * verify it is not
    """
    assert not is_in_temporary_folder(path, ROOT, "__TMP")


def test_passed_over_folders_at_a_root_holds_its_temporary_folder() -> None:
    """One root's set is its temporary folder, or nothing for a root none is known of (#735).

    **Test steps:**

    * build the set at a root naming ``__TMP``, and at one naming none
    * verify the folders and the truth of each
    """
    named = PassedOverFolders.at(ROOT, "__TMP")
    unnamed = PassedOverFolders.at(ROOT, None)

    assert named.folders == (ROOT / "__TMP",)
    assert named
    assert not unnamed.folders
    assert not unnamed
    assert not PassedOverFolders()


@mark.parametrize(
    "directory",
    [param(ROOT / "__TMP", id="as-spelled"), param(Path("u:/tutorials/__tmp"), id="other-case")],
)
def test_a_spelled_match_is_passed_over_without_a_stat(mocker: MockerFixture, directory: Path) -> None:
    """The folder spelled as it is, in any case, is matched without touching the disk (#735).

    **Test steps:**

    * mock ``os.path.samefile``
    * ask whether the directory matches ``U:/Tutorials/__TMP``
    * verify it does, and the disk was not asked
    """
    samefile = mocker.patch(SAMEFILE)

    assert PassedOverFolders.at(ROOT, "__TMP").matches(directory)
    samefile.assert_not_called()


def test_a_directory_of_another_name_is_not_stat_ed(mocker: MockerFixture) -> None:
    """A directory not carrying the folder's name is never the folder, so the disk is not asked (#735).

    **Test steps:**

    * mock ``os.path.samefile`` to say every pair is one folder
    * ask whether ``U:/Tutorials/Intro`` matches
    * verify it does not, and the disk was not asked
    """
    samefile = mocker.patch(SAMEFILE, return_value=True)

    assert not PassedOverFolders.at(ROOT, "__TMP").matches(ROOT / "Intro")
    samefile.assert_not_called()


@mark.parametrize("same, matched", [param(True, True, id="same-parent"), param(False, False, id="other-parent")])
def test_a_directory_of_the_name_elsewhere_matches_only_under_the_same_folder(
    mocker: MockerFixture, same: bool, matched: bool
) -> None:
    """A directory carrying the folder's name under a parent spelled otherwise is the folder only when the parents are
    one folder on disk -- a share's letter and its UNC path (#735).

    **Test steps:**

    * mock ``os.path.samefile`` to answer for the two parents
    * ask whether ``//nas/data/Tutorials/__tmp`` matches ``U:/Tutorials/__TMP``
    * verify the answer follows the disk's, and the parents were compared
    """
    samefile = mocker.patch(SAMEFILE, return_value=same)
    directory = Path("//nas/data/Tutorials/__tmp")

    assert PassedOverFolders.at(ROOT, "__TMP").matches(directory) is matched
    samefile.assert_called_once_with(directory.parent, ROOT)


def test_a_parent_that_will_not_stat_is_not_matched(mocker: MockerFixture) -> None:
    """A parent the disk cannot answer for is not the folder's: the walk enters it (#735).

    **Test steps:**

    * mock ``os.path.samefile`` to raise ``OSError``
    * ask whether a directory of the folder's name elsewhere matches
    * verify it does not
    """
    mocker.patch(SAMEFILE, side_effect=OSError("offline"))

    assert not PassedOverFolders.at(ROOT, "__TMP").matches(Path("//nas/data/Tutorials/__TMP"))


def test_matches_checks_every_folder(mocker: MockerFixture) -> None:
    """A set spanning roots passes over each root's folder (#735).

    **Test steps:**

    * mock ``os.path.samefile`` to say no two parents are one
    * build a set of two roots' folders
    * verify the second root's folder matches, and a third root's does not
    """
    mocker.patch(SAMEFILE, return_value=False)
    folders = PassedOverFolders((ROOT / "__TMP", Path("V:/Packs/Staging")))

    assert folders.matches(Path("V:/Packs/Staging"))
    assert not folders.matches(Path("W:/Other/Staging"))


@mark.parametrize(
    "path, held",
    [
        param(ROOT / "__TMP", True, id="the-folder"),
        param(ROOT / "__tmp" / "Intro" / "Intro.rehu", True, id="beneath-it-other-case"),
        param(Path("V:/Packs/Staging/Pack"), True, id="beneath-another-folder"),
        param(ROOT / "Intro", False, id="elsewhere-in-the-root"),
        param(ROOT / "__TMP2", False, id="a-longer-name"),
        param(ROOT, False, id="the-root-itself"),
    ],
)
def test_holds_answers_by_spelling_for_every_folder(mocker: MockerFixture, path: Path, held: bool) -> None:
    """A path at or beneath any of the folders is held, folding case, without touching the disk (#735).

    **Test steps:**

    * mock ``os.path.samefile``
    * ask a set of two roots' folders whether it holds the path
    * verify the answer, and the disk was not asked
    """
    samefile = mocker.patch(SAMEFILE)
    folders = PassedOverFolders((ROOT / "__TMP", Path("V:/Packs/Staging")))

    assert folders.holds(path) is held
    samefile.assert_not_called()


# region TemporaryFolderNaming tests


@mark.parametrize("stored", ["Staging", "__TMP", "holding area", "ab"])
def test_a_stored_name_that_can_name_a_folder_is_the_roots(stored: str) -> None:
    """What a root's ``.rehuroot`` stores wins over every default, the Settings one lent or not (#735).

    **Test steps:**

    * ask a naming with no Settings default for the name of a root storing a usable one
    * lend a Settings default and ask again
    * verify the stored name both times
    """
    naming = TemporaryFolderNaming()

    assert naming.of(stored) == stored

    naming.install(lambda: "Holding")

    assert naming.of(stored) == stored


@mark.parametrize(
    "stored",
    [
        param(None, id="none-stored"),
        param(3, id="not-a-string"),
        param(["__TMP"], id="a-list"),
        param("", id="empty"),
        param("a/b", id="two-segments"),
        param("a\\b", id="two-segments-backslash"),
        param(".tmp", id="dot-name"),
        param("T", id="one-character"),
        param("CON", id="reserved-name"),
        param("tmp.", id="trailing-dot"),
    ],
)
def test_a_missing_or_unusable_stored_name_takes_the_settings_default(stored: object) -> None:
    """A root storing no name, or one that cannot name a folder, has the Settings default the app lent (#735).

    **Test steps:**

    * lend ``Holding`` as the Settings default
    * ask for the name of a root storing nothing usable
    * verify the Settings default, which is the naming's default too
    """
    naming = TemporaryFolderNaming()
    naming.install(lambda: "Holding")

    assert naming.of(stored) == "Holding"
    assert naming.default() == "Holding"


@mark.parametrize(
    "settings_default",
    [
        param("", id="empty"),
        param("a/b", id="two-segments"),
        param(".tmp", id="dot-name"),
        param("T", id="one-character"),
        param("CON", id="reserved-name"),
        param(None, id="not-a-string"),
    ],
)
def test_a_settings_default_that_cannot_name_a_folder_is_passed_by_for_the_apps_own(settings_default: Any) -> None:
    """A Settings default with a problem is no name either: the app's own stands in, for the default and for a root
    storing nothing usable, while a usable stored name still wins (#735).

    **Test steps:**

    * lend a Settings default that cannot name a folder
    * verify the default and a root storing none or a broken name take the app's own name, and a root storing a
      usable one keeps it
    """
    naming = TemporaryFolderNaming()
    naming.install(lambda: settings_default)

    assert naming.default() == DEFAULT_TEMPORARY_FOLDER == "__TMP"
    assert naming.of(None) == DEFAULT_TEMPORARY_FOLDER
    assert naming.of("a/b") == DEFAULT_TEMPORARY_FOLDER
    assert naming.of("Staging") == "Staging"


def test_with_no_settings_default_lent_the_apps_own_name_stands_in() -> None:
    """A naming nothing was lent to answers with the app's own name (#735).

    **Test steps:**

    * build a naming and lend it nothing
    * verify the default and the name of a root storing none are the app's own
    """
    naming = TemporaryFolderNaming()

    assert naming.default() == DEFAULT_TEMPORARY_FOLDER
    assert naming.of(None) == DEFAULT_TEMPORARY_FOLDER


def test_the_settings_default_is_read_at_each_ask_and_taken_back_with_none(mocker: MockerFixture) -> None:
    """The Settings default is asked for each time, never captured, since the settings may change; installing ``None``
    takes it back (#735).

    **Test steps:**

    * lend a Settings default answering ``Holding``, then ``Moving``
    * verify each ask reads it again
    * install ``None`` and verify the app's own name stands in, the lent default no longer asked
    """
    settings_default = mocker.Mock(side_effect=["Holding", "Moving"])
    naming = TemporaryFolderNaming()
    naming.install(settings_default)

    assert naming.default() == "Holding"
    assert naming.of(None) == "Moving"

    naming.install(None)

    assert naming.default() == DEFAULT_TEMPORARY_FOLDER
    assert naming.of(7) == DEFAULT_TEMPORARY_FOLDER
    assert settings_default.call_count == 2


def test_the_process_wide_naming_is_one_nothing_was_lent_to() -> None:
    """The process-wide naming is a :class:`TemporaryFolderNaming` that answers with the app's own name until the app
    lends its Settings default (#735).

    **Test steps:**

    * read the process-wide naming, which no test lends anything
    * verify its kind and its default
    """
    assert isinstance(DEFAULT_TEMPORARY_FOLDER_NAMING, TemporaryFolderNaming)
    assert DEFAULT_TEMPORARY_FOLDER_NAMING.default() == DEFAULT_TEMPORARY_FOLDER


# endregion
