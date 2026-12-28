"""Tests for the username a fresh install files its own edits under ([[field-schema#per-user-shared]], #412)."""

from pytest import mark
from pytest_mock import MockerFixture
from rehuco_core import DEFAULT_CURRENT_USERNAME, clean_username, default_username, usable_username


def test_the_default_username_is_the_os_login(mocker: MockerFixture) -> None:
    """The OS login name, when the platform can produce one.

    **Test steps:**

    * make ``getpass.getuser`` answer a known name
    * verify the default is that name
    """
    mocker.patch("getpass.getuser", return_value="alice")

    assert default_username() == "alice"


def test_the_default_username_falls_back_when_the_platform_has_none(mocker: MockerFixture) -> None:
    """With no usable environment or password entry, ``getpass`` raises; the default is ``admin`` instead.

    **Test steps:**

    * make ``getpass.getuser`` raise ``OSError``
    * verify the default is :data:`~rehuco_core.DEFAULT_CURRENT_USERNAME`
    """
    mocker.patch("getpass.getuser", side_effect=OSError)

    assert default_username() == DEFAULT_CURRENT_USERNAME


@mark.parametrize(
    ("login", "expected"),
    [(" Ioan \t C\u0103lin ", "Ioan C\u0103lin"), ("???", DEFAULT_CURRENT_USERNAME), ("", DEFAULT_CURRENT_USERNAME)],
    ids=["white-space", "names-no-file", "empty"],
)
def test_the_os_login_is_cleaned_and_left_when_it_names_no_file(
    mocker: MockerFixture, login: str, expected: str
) -> None:
    """**Test steps:**

    * make ``getpass.getuser`` answer a login
    * verify it is cleaned, or that ``admin`` stands for one no file can be named by
    """
    mocker.patch("getpass.getuser", return_value=login)

    assert default_username() == expected


@mark.parametrize(
    ("name", "cleaned", "usable"),
    [
        ("  a\t\r\n  b\u00a0\u00a0c ", "a b c", "a b c"),
        ("\u0418\u0432\u0430\u043d", "\u0418\u0432\u0430\u043d", "\u0418\u0432\u0430\u043d"),
        (" ? ? ", "? ?", ""),
        (" \t ", "", ""),
    ],
    ids=["white-space", "cyrillic", "names-no-file", "blank"],
)
def test_a_username_is_cleaned_and_usable_only_when_it_can_name_a_file(name: str, cleaned: str, usable: str) -> None:
    """**Test steps:**

    * clean a name and ask for it as a usable one
    * verify both answers
    """
    assert clean_username(name) == cleaned
    assert usable_username(name) == usable
