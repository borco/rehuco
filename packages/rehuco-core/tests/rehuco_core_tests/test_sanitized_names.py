"""Tests for the sanitize step a rendered name goes through before it names a file or folder (#322, #577)."""

from pytest import mark, param
from rehuco_core import (
    LEADING_DOT_PROBLEM,
    TEMPORARY_FOLDER_LEVEL_PROBLEM,
    location_name_problem,
    location_stem,
    sanitize_name,
    temporary_folder_problem,
)


@mark.parametrize(
    "raw, name",
    [
        param("Intro to Krita", "Intro to Krita", id="kept"),
        param("Ünïcode", "Unicode", id="transliterated"),
        param("What? A/B", "What AB", id="characters-no-name-keeps-dropped"),
        param("  padded  ", "padded", id="trimmed"),
        param("???", None, id="nothing-survives"),
        param("", None, id="empty"),
    ],
)
def test_a_name_is_transliterated_then_sanitized(raw: str, name: str | None) -> None:
    """What no filesystem keeps goes, letters become their ASCII spelling, and a name with nothing left is none.

    **Test steps:**

    * sanitize each name
    * verify the result
    """
    assert sanitize_name(raw) == name


@mark.parametrize(
    "location, stem",
    [
        param("//ryzen-5600/d/__DOWNLOADS/TUTORIALS", "ryzen-5600--d--__DOWNLOADS--TUTORIALS", id="local-drive"),
        param("//nas/data_14t/DATA1/TUTORIALS", "nas--data_14t--DATA1--TUTORIALS", id="share"),
        param("//nas/Ünï: cöde//a", "nas--Uni code--a", id="segments-sanitized-empty-ones-dropped"),
        param("//???/???", None, id="nothing-survives"),
    ],
)
def test_a_location_names_a_file_by_its_segments(location: str, stem: str | None) -> None:
    """A location's segments are sanitized as a name is and joined by ``--``; none surviving is none.

    **Test steps:**

    * name a file for each location
    * verify the stem
    """
    assert location_stem(location) == stem


@mark.parametrize(
    "name, problem",
    [
        param("", "A temporary folder needs a name.", id="empty"),
        param("a/b", "is not one folder name", id="forward-slash"),
        param("a\\b", "is not one folder name", id="backslash"),
        param(".x", "starts with a dot", id="dot-name"),
        param("CON", "is not a folder name every platform accepts", id="reserved-name"),
        param("x:", "is not a folder name every platform accepts", id="colon"),
        param("x?", "is not a folder name every platform accepts", id="question-mark"),
        param("x.", "is not a folder name every platform accepts", id="trailing-dot"),
        param("x ", "is not a folder name every platform accepts", id="trailing-space"),
        param("café", "is not a folder name every platform accepts", id="changed-by-sanitize"),
        param("t", "is one character", id="a-bucket-name"),
    ],
)
def test_a_name_no_temporary_folder_can_have_is_refused(name: str, problem: str) -> None:
    """A temporary folder's name is one legal folder name on every platform, left as it is by the sanitize step, never a
    dot-name (#735).

    **Test steps:**

    * ask for the problem of each name
    * verify the reason
    """
    assert problem in temporary_folder_problem(name)


@mark.parametrize("name", ["__TMP", "Staging"])
def test_a_legal_temporary_folder_name_has_no_problem(name: str) -> None:
    """A plain folder name can name a root's temporary folder (#735).

    **Test steps:**

    * ask for the problem of the name
    * verify there is none
    """
    assert temporary_folder_problem(name) == ""


@mark.parametrize("name", ["__TMP", "__tmp", "__Tmp"])
def test_a_location_named_as_the_temporary_folder_is_refused_folding_case(name: str) -> None:
    """No level of a location is named as its root's temporary folder, in any case (#735).

    **Test steps:**

    * ask for the problem of the name under a root whose temporary folder is ``__TMP``
    * verify the temporary folder's problem
    """
    assert location_name_problem(name, temporary_folder="__TMP") == TEMPORARY_FOLDER_LEVEL_PROBLEM


def test_a_dot_name_is_still_the_dot_problem_beside_a_temporary_folder() -> None:
    """The dot rule stands first, whatever the temporary folder (#680, #735).

    **Test steps:**

    * ask for the problem of a dot-name under a root whose temporary folder is that dot-name
    * verify the leading-dot problem
    """
    assert location_name_problem(".tmp", temporary_folder=".tmp") == LEADING_DOT_PROBLEM


@mark.parametrize("name", ["__TMP", "__TMP2", "Intro"])
def test_no_temporary_folder_refuses_no_name(name: str) -> None:
    """A location outside every root, or under one none is known of, refuses only dot-names (#735).

    **Test steps:**

    * ask for the problem of the name with no temporary folder
    * verify there is none
    """
    assert location_name_problem(name) == ""
    assert location_name_problem(name, temporary_folder=None) == ""


def test_a_longer_name_than_the_temporary_folders_is_kept() -> None:
    """Only the temporary folder's own name is refused, not one it starts (#735).

    **Test steps:**

    * ask for the problem of ``__TMP2`` under a root whose temporary folder is ``__TMP``
    * verify there is none
    """
    assert location_name_problem("__TMP2", temporary_folder="__TMP") == ""
