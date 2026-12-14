"""Tests for `AgentSettingsFile`: the agent's ``.ini`` read without Qt, as ``QSettings`` reads it (#762).

:data:`QT6_TEXT` is what ``QSettings`` (PySide6 6.11, IniFormat) wrote for the values of :data:`QT6_VALUES`, captured
byte for byte on Windows, CRLF line endings and all; :data:`QT6_VALUES` is what ``QSettings`` read back from it.
:data:`QT5_TEXT` spells values the way Qt 5 wrote them, with ``\\x`` escapes in place of UTF-8.
"""

from pathlib import Path
from typing import Final

from pytest import mark, param, raises
from pytest_mock import MockerFixture
from rehuco_core.agent_settings_file import AgentSettingsFile, SettingValue

QT6_TEXT: Final = (
    "[General]\r\n"
    "top_level=plain\r\n"
    "\r\n"
    "[scrapers]\r\n"
    "scripts_folder=C:\\\\Users\\\\me\\\\My Scripts\r\n"
    "browser=chrome\r\n"
    "show_browser=true\r\n"
    "browser_scrapers=rehuco_agent.scraping.sites.udemy.Udemy, rehuco_core.scraping.sites.fab.Fab\r\n"
    "\r\n"
    "[one]\r\n"
    "single_list=only\r\n"
    "empty_list=@Invalid()\r\n"
    "false=false\r\n"
    "unicode=\u00dcn\u00efc\u00f8d\u00e9 \u2014 \u65e5\u672c \U0001f600\r\n"
    'quotes=say \\"hi\\"\r\n'
    'comma="a, b"\r\n'
    'semicolon="a;b"\r\n'
    'equals="a=b"\r\n'
    'lead="  spaced  "\r\n'
    "at=@@literal\r\n"
    "empty=\r\n"
    "tab=a\\tb\r\n"
    "newline=a\\nb\r\n"
    "none=@Invalid()\r\n"
    "int=7\r\n"
    "Mixed%20Case%20Key=v\r\n"
    "slash\\sub=nested\r\n"
    "\r\n"
    "[location_replacements]\r\n"
    "configured=true\r\n"
    'rules\\1\\text=": "\r\n'
    'rules\\1\\replacement=" - "\r\n'
    "rules\\1\\is_regex=false\r\n"
    'rules\\2\\text=" *\\\\| *"\r\n'
    'rules\\2\\replacement=" - "\r\n'
    "rules\\2\\is_regex=true\r\n"
    "rules\\3\\text=\r\n"
    "rules\\3\\replacement=\r\n"
    "rules\\3\\is_regex=false\r\n"
    "rules\\size=3\r\n"
)
"""What ``QSettings`` wrote."""

QT6_VALUES: Final[dict[str, SettingValue]] = {
    "top_level": "plain",
    "scrapers/scripts_folder": "C:\\Users\\me\\My Scripts",
    "scrapers/browser": "chrome",
    "scrapers/show_browser": "true",
    "scrapers/browser_scrapers": ("rehuco_agent.scraping.sites.udemy.Udemy", "rehuco_core.scraping.sites.fab.Fab"),
    "one/single_list": "only",
    "one/empty_list": None,
    "one/false": "false",
    "one/unicode": "\u00dcn\u00efc\u00f8d\u00e9 \u2014 \u65e5\u672c \U0001f600",
    "one/quotes": 'say "hi"',
    "one/comma": "a, b",
    "one/semicolon": "a;b",
    "one/equals": "a=b",
    "one/lead": "  spaced  ",
    "one/at": "@literal",
    "one/empty": "",
    "one/tab": "a\tb",
    "one/newline": "a\nb",
    "one/none": None,
    "one/int": "7",
    "one/Mixed Case Key": "v",
    "one/slash/sub": "nested",
    "location_replacements/configured": "true",
    "location_replacements/rules/1/text": ": ",
    "location_replacements/rules/1/replacement": " - ",
    "location_replacements/rules/1/is_regex": "false",
    "location_replacements/rules/2/text": " *\\| *",
    "location_replacements/rules/2/replacement": " - ",
    "location_replacements/rules/2/is_regex": "true",
    "location_replacements/rules/3/text": "",
    "location_replacements/rules/3/replacement": "",
    "location_replacements/rules/3/is_regex": "false",
    "location_replacements/rules/size": "3",
}
"""What ``QSettings`` read back from :data:`QT6_TEXT`, every key of it, a list as a tuple."""

QT5_TEXT: Final = '[%General]\nname=\\x65e5\\x672c \\xd83d\\xde00 \\101\nlist="a, b", c ,d ; a comment\n'
"""Qt 5's spelling: a character outside ASCII as a ``\\x`` escape of its UTF-16 code, a pair of them for one past
U+FFFF; an octal escape; a section named ``General`` itself, escaped so it is not the keys with no group."""


def test_every_value_reads_as_qsettings_read_it() -> None:
    """Each value reads as ``QSettings`` read it from its own text: groups, escapes, quotes, lists, ``@`` values,
    percent-escaped keys (#762).

    **Test steps:**

    * parse what ``QSettings`` wrote
    * verify every key holds what ``QSettings`` read back, and a key never written is not there
    """
    file = AgentSettingsFile.parse(QT6_TEXT)

    assert {key: file.value(key) for key in QT6_VALUES} == QT6_VALUES
    assert all(key in file for key in QT6_VALUES)
    assert "one/missing" not in file
    assert file.value("one/missing") is None


def test_qt5_escapes_and_a_section_named_general_read_as_qsettings_wrote_them() -> None:
    """Qt 5's ``\\x`` escapes, a surrogate pair among them, and octal ones read as the characters they stand for; a
    section ``%General`` is the group ``General``; an unquoted ``,`` splits a list, the spaces around an entry trimmed,
    and a ``;`` starts a comment.

    **Test steps:**

    * parse a text in Qt 5's spelling
    * verify the name is its characters and the list its three entries, both under ``General``
    """
    file = AgentSettingsFile.parse(QT5_TEXT)

    assert file.value("General/name") == "\u65e5\u672c \U0001f600 A"
    assert file.value("General/list") == ("a, b", "c", "d")


@mark.parametrize(
    ("value", "expected"),
    [
        param("\\xd83d", "\ufffd", id="lone surrogate"),
        param("\\x110000", "", id="past unicode"),
        param("\\x", "", id="no digits"),
        param("\\x0000004142", "A42", id="eight digits at most"),
        param("\\q", "q", id="unknown escape"),
        param("end\\", "end", id="trailing backslash"),
        param('"open', "open", id="unclosed quote"),
        param('  "a" b  ', "a b", id="quoted then plain"),
    ],
)
def test_an_odd_escape_reads_as_qsettings_reads_it(value: str, expected: str) -> None:
    """An escape that names no character, or more digits than any needs, or a value cut short, reads without failing.

    **Test steps:**

    * parse one value
    * verify what it reads as
    """
    assert AgentSettingsFile.parse(f"k={value}").value("k") == expected


@mark.parametrize(
    ("key", "expected"),
    [
        param("caf%U00e9", "caf\u00e9", id="four digits"),
        param("a%2Fb", "a/b", id="two digits"),
        param("100%zz", "100%zz", id="not hex"),
        param("odd%4", "odd%4", id="cut short"),
    ],
)
def test_a_percent_escape_in_a_key_reads_as_its_character(key: str, expected: str) -> None:
    """A key's ``%XX`` and ``%UXXXX`` are characters; a ``%`` that starts neither stays as it is.

    **Test steps:**

    * parse one key
    * verify its name
    """
    assert expected in AgentSettingsFile.parse(f"{key}=v")


def test_lines_that_are_no_value_are_passed_over() -> None:
    """A byte order mark, a comment, a line with no ``=`` and one with no key are passed over.

    **Test steps:**

    * parse a text holding each, and one value
    * verify the value is read, under no group
    """
    file = AgentSettingsFile.parse("\ufeff; a comment\nnot a value\n=orphan\n[]\nkey=value\n")

    assert file.value("key") == "value"
    assert "" not in file


@mark.parametrize(
    ("key", "expected"),
    [
        param("one/single_list", "only", id="string"),
        param("scrapers/browser_scrapers", "fallback", id="list of two"),
        param("one/none", "fallback", id="invalid"),
        param("one/missing", "fallback", id="absent"),
    ],
)
def test_a_string_read_takes_its_default_when_no_one_string_stands_for_the_value(key: str, expected: str) -> None:
    """A string read answers the string, or the default for a list of more than one, ``@Invalid()`` or no key.

    **Test steps:**

    * read the key as a string with a default
    * verify the answer
    """
    assert AgentSettingsFile.parse(QT6_TEXT).string(key, "fallback") == expected


def test_a_list_of_one_reads_as_its_one_string() -> None:
    """A list of one entry reads as that entry, as ``QVariant`` converts it.

    **Test steps:**

    * build a file holding a list of one
    * verify the string read is its entry
    """
    assert AgentSettingsFile({"k": ("only",)}).string("k") == "only"


@mark.parametrize(
    ("text", "expected"),
    [
        param("true", True, id="true"),
        param("yes", True, id="any other text"),
        param("false", False, id="false"),
        param("FALSE", False, id="false in capitals"),
        param("0", False, id="zero"),
        param("", False, id="empty"),
    ],
)
def test_a_boolean_is_any_text_but_an_empty_one_zero_or_false(text: str, expected: bool) -> None:
    """A boolean read is what ``QVariant`` makes of the string.

    **Test steps:**

    * read a value as a boolean, with a default of the opposite
    * verify the answer
    """
    assert AgentSettingsFile({"k": text}).boolean("k", not expected) is expected


@mark.parametrize("key", ["one/none", "scrapers/browser_scrapers", "one/missing"])
def test_a_boolean_takes_its_default_for_a_value_no_string_stands_for(key: str) -> None:
    """A list, ``@Invalid()`` or no key reads as the default.

    **Test steps:**

    * read the key as a boolean with a default of `True`
    * verify the default
    """
    assert AgentSettingsFile.parse(QT6_TEXT).boolean(key, True) is True


@mark.parametrize(
    ("value", "expected"),
    [
        param("only", ("only",), id="one string"),
        param(("a", None, "b"), ("a", "b"), id="list"),
        param(None, (), id="invalid"),
    ],
)
def test_a_string_list_reads_a_plain_string_as_a_list_of_one(value: SettingValue, expected: tuple[str, ...]) -> None:
    """A string list read answers a plain string as one entry, a list's strings, and nothing for ``@Invalid()``.

    **Test steps:**

    * read a value as a string list
    * verify the entries
    """
    assert AgentSettingsFile({"k": value}).strings("k") == expected
    assert not AgentSettingsFile().strings("k")


def test_an_array_is_its_rows_in_order() -> None:
    """An array ``beginWriteArray`` wrote reads as its rows, each with its own keys.

    **Test steps:**

    * read the Location Replacements' rule array
    * verify its three rows' texts and flags, in order
    """
    rows = AgentSettingsFile.parse(QT6_TEXT).group("location_replacements").array("rules")

    assert [(row.string("text"), row.boolean("is_regex")) for row in rows] == [
        (": ", False),
        (" *\\| *", True),
        ("", False),
    ]


@mark.parametrize("size", [param(None, id="absent"), param("lots", id="not a count"), param("9" * 9, id="too many")])
def test_an_array_with_no_count_has_no_rows(size: str | None) -> None:
    """An array whose size is absent, not a count, or past any table's has no rows.

    **Test steps:**

    * build a file holding one row under an array, with the size given
    * verify the array has none
    """
    values: dict[str, SettingValue] = {"rules/1/text": "a"}
    if size is not None:
        values["rules/size"] = size

    assert not AgentSettingsFile(values).array("rules")


def test_a_file_is_read_as_utf8_and_a_missing_one_as_empty(mocker: MockerFixture) -> None:
    """The file's bytes are read as UTF-8, a byte that is none replaced; a file that is not there reads as empty, as
    the agent starts on none.

    **Test steps:**

    * read a file whose bytes hold a name in UTF-8 and a stray byte
    * verify both values; then read one that is not there and verify it holds nothing
    """
    read = mocker.patch.object(Path, "read_bytes", return_value="a=caf\u00e9\nb=x\xff".encode() + b"\xff")

    file = AgentSettingsFile.read(Path("rehuco-agent.ini"))

    assert (file.value("a"), file.value("b")) == ("caf\u00e9", "x\u00ff\ufffd")
    read.side_effect = FileNotFoundError
    assert "a" not in AgentSettingsFile.read(Path("rehuco-agent.ini"))


def test_a_file_that_cannot_be_read_says_so(mocker: MockerFixture) -> None:
    """A file that is there but cannot be read is no fresh install: the error is raised.

    **Test steps:**

    * make the read fail with a permission error
    * verify the error is raised
    """
    mocker.patch.object(Path, "read_bytes", side_effect=PermissionError("denied"))

    with raises(PermissionError):
        AgentSettingsFile.read(Path("rehuco-agent.ini"))
