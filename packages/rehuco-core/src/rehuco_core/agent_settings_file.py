"""The agent's settings file read without Qt (#762): what a console command reads of the profile it runs as.

The agent keeps its settings in ``rehuco-agent.ini`` through ``QSettings``' IniFormat, which writes one ``key=value``
line per value under ``[group]`` headers. :class:`AgentSettingsFile` reads that text back the way ``QSettings`` does,
for the value kinds the agent stores: strings, booleans, string lists and ``beginWriteArray`` arrays. Nothing is ever
written: the file is the agent's.

**The text, as Qt writes it.** Keys under ``[General]`` have no group. A key's ``/`` is written ``\\``, and a character
a key cannot hold as is is written ``%XX`` (``%UXXXX`` past ``0xFF``). A value is UTF-8 (Qt 6) or holds ``\\xNNNN``
escapes (Qt 5); ``\\\\``, ``\\"``, ``\\t``, ``\\n`` and their kin are escapes; a value holding ``,``, ``;``, ``=`` or
spaces at its ends is put in double quotes; an unquoted ``,`` separates a list's entries, a list of one is written as a
plain string, and an empty list or a ``None`` as ``@Invalid()``; a string that starts with ``@`` is written with a
second one. A ``;`` outside quotes starts a comment.
"""

from collections.abc import Mapping
from pathlib import Path
from typing import Final

type SettingValue = str | tuple[str | None, ...] | None
"""One value as read: a string, a list (an entry that reads as no string is ``None``), or ``None`` for a value no string
stands for (``@Invalid()``, or a type the agent never stores)."""

AGENT_SETTINGS_FILE_NAME: Final = "rehuco-agent.ini"
"""The agent's settings file, in its settings folder (`~rehuco_core.AppFolders.settings`)."""

GENERAL_SECTION: Final = "general"
"""The section whose keys have no group, matched ignoring case as ``QSettings`` matches it."""

INVALID_VALUE: Final = "@Invalid()"
"""How ``QSettings`` writes an empty list or a ``None``."""

SIMPLE_ESCAPES: Final = {
    "a": "\a",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "v": "\v",
}
"""The one-letter escapes of a value, besides a character escaped as itself (``\\\\``, ``\\"``)."""

HEX_DIGITS: Final = frozenset("0123456789abcdefABCDEF")
OCTAL_DIGITS: Final = frozenset("01234567")
MAX_CODE_DIGITS: Final = 8
"""The most digits an escape's code is read from: more than any character needs, so a run of them is never handed to
`int` whole."""
FALSE_TEXTS: Final = frozenset({"", "0", "false"})
"""The strings a boolean read finds false, ignoring case, as ``QVariant`` converts a string."""


class AgentSettingsFile:
    """The values of one settings file, by key, groups joined by ``/`` (``scrapers/browser``).

    :param values: the values by key; empty for a file that is not there.
    """

    def __init__(self, values: Mapping[str, SettingValue] | None = None) -> None:
        self.__values: Final[dict[str, SettingValue]] = dict(values or {})

    @classmethod
    def read(cls, path: Path) -> AgentSettingsFile:
        """Read a settings file; one that is not there reads as empty, as the agent starts on none.

        :param path: the file.
        :returns: its values.
        :raises OSError: the file is there and cannot be read.
        """
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            return cls()
        return cls.parse(data.decode("utf-8", errors="replace"))

    @classmethod
    def parse(cls, text: str) -> AgentSettingsFile:
        """Read a settings file's text.

        :param text: the text, as ``QSettings`` writes it.
        :returns: its values; a line that is neither a section, a comment nor ``key=value`` is passed over.
        """
        values: dict[str, SettingValue] = {}
        section = ""
        for raw in text.removeprefix("\ufeff").splitlines():
            line = raw.strip()
            if not line or line.startswith(";"):
                continue
            if line.startswith("[") and line.endswith("]"):
                name = line[1:-1].strip()
                if name.casefold() == GENERAL_SECTION:
                    section = ""
                elif name.casefold() == f"%{GENERAL_SECTION}":
                    # a group named General itself, as Qt escapes it
                    section = name[1:]
                else:
                    section = cls.unescaped_key(name)
                continue
            key, separator, value = line.partition("=")
            key = cls.unescaped_key(key.strip())
            if not separator or not key:
                continue
            values[f"{section}/{key}" if section else key] = cls.unescaped_value(value)
        return cls(values)

    @staticmethod
    def unescaped_key(text: str) -> str:
        """A key or section name as ``QSettings`` names it.

        :param text: as written: ``\\`` for ``/``, ``%XX`` and ``%UXXXX`` for a character.
        :returns: the name.
        """
        result: list[str] = []
        index = 0
        while index < len(text):
            char = text[index]
            if char == "\\":
                result.append("/")
            elif char == "%":
                width = 4 if text[index + 1 : index + 2] == "U" else 2
                start = index + (2 if width == 4 else 1)
                digits = text[start : start + width]
                if len(digits) == width and all(digit in HEX_DIGITS for digit in digits):
                    result.append(chr(int(digits, 16)))
                    index = start + width
                    continue
                result.append(char)
            else:
                result.append(char)
            index += 1
        return "".join(result)

    @staticmethod
    def unescaped_value(text: str) -> SettingValue:
        """A value as ``QSettings`` reads it.

        :param text: what follows the key's ``=``.
        :returns: the string, the list when an unquoted ``,`` makes one, or ``None`` for ``@Invalid()``.
        """
        entries = ValueReader(text).entries()
        if len(entries) == 1:
            return AgentSettingsFile.decoded(entries[0])
        return tuple(AgentSettingsFile.decoded(entry) for entry in entries)

    @staticmethod
    def decoded(text: str) -> str | None:
        """One string as the variant ``QSettings`` wrote it as.

        :param text: the unescaped string.
        :returns: the string, its doubled leading ``@`` made one; ``None`` for ``@Invalid()`` or any other ``@``
            type, which the agent never stores as a string.
        """
        if text.startswith("@@"):
            return text[1:]
        if text.startswith("@"):
            return None
        return text

    def value(self, key: str) -> SettingValue:
        """A value as read.

        :param key: the key, groups joined by ``/``.
        :returns: the value; ``None`` when there is none.
        """
        return self.__values.get(key)

    def __contains__(self, key: object) -> bool:
        return key in self.__values

    def string(self, key: str, default: str = "") -> str:
        """A string value.

        :param key: the key.
        :param default: what an absent key, or a value no string stands for, reads as.
        :returns: the string; a list of one reads as its entry, as ``QVariant`` converts it.
        """
        value = self.__values.get(key)
        if isinstance(value, str):
            return value
        if isinstance(value, tuple) and len(value) == 1 and isinstance(value[0], str):
            return value[0]
        return default

    def boolean(self, key: str, default: bool = False) -> bool:
        """A boolean value.

        :param key: the key.
        :param default: what an absent key, or a value no string stands for, reads as.
        :returns: whether the string is other than empty, ``0`` or ``false``, ignoring case.
        """
        value = self.__values.get(key)
        if not isinstance(value, str):
            return default
        return value.casefold() not in FALSE_TEXTS

    def strings(self, key: str) -> tuple[str, ...]:
        """A string list value.

        :param key: the key.
        :returns: its entries; a plain string is a list of one, as ``QSettings`` writes one; an absent key or
            ``@Invalid()`` is none.
        """
        value = self.__values.get(key)
        if isinstance(value, str):
            return (value,)
        if isinstance(value, tuple):
            return tuple(entry for entry in value if isinstance(entry, str))
        return ()

    def group(self, name: str) -> AgentSettingsFile:
        """The values under a group, their keys without its name.

        :param name: the group, nested ones joined by ``/``.
        :returns: its values.
        """
        prefix = f"{name}/"
        return AgentSettingsFile(
            {key.removeprefix(prefix): value for key, value in self.__values.items() if key.startswith(prefix)}
        )

    def array(self, name: str) -> tuple[AgentSettingsFile, ...]:
        """The rows of an array ``beginWriteArray`` wrote: ``name/size``, then ``name/1/...`` onward.

        :param name: the array's key.
        :returns: each row's values, in order; none when the size is absent or not a count.
        """
        size = self.string(f"{name}/size").strip()
        count = int(size) if size.isdecimal() and len(size) < 7 else 0
        return tuple(self.group(f"{name}/{index}") for index in range(1, count + 1))


class ValueReader:
    """Splits one value into its list entries, unescaping each, as ``QSettings`` reads a value.

    :param text: what follows the key's ``=``.
    """

    def __init__(self, text: str) -> None:
        self.__text: Final = text
        self.__index = 0

    def entries(self) -> list[str]:
        """Read the value.

        :returns: its entries: one for a plain value, more when an unquoted ``,`` separates them.
        """
        entries: list[str] = []
        current: list[str] = []
        # where the unquoted spaces at the end of an entry begin: they are trimmed, the quoted ones never
        kept = 0
        quoted = False
        text = self.__text
        while self.__index < len(text):
            char = text[self.__index]
            self.__index += 1
            if char == '"':
                quoted = not quoted
                kept = len(current)
            elif char == "\\":
                current.append(self.escaped())
                kept = len(current)
            elif quoted:
                current.append(char)
                kept = len(current)
            elif char == ";":
                break
            elif char == ",":
                entries.append(self.joined(current[:kept]))
                current, kept = [], 0
            elif char.isspace() and not current:
                continue
            else:
                current.append(char)
                if not char.isspace():
                    kept = len(current)
        entries.append(self.joined(current[:kept]))
        return entries

    @staticmethod
    def joined(chars: list[str]) -> str:
        """One entry's characters as a string, a surrogate pair Qt 5 wrote as two ``\\x`` escapes made one character.

        :param chars: the characters read.
        :returns: the entry; a lone surrogate reads as U+FFFD.
        """
        return "".join(chars).encode("utf-16-le", "surrogatepass").decode("utf-16-le", errors="replace")

    def escaped(self) -> str:
        """Read the escape after a ``\\``.

        :returns: the character it stands for; a ``\\`` ending the value stands for nothing.
        """
        text = self.__text
        if self.__index >= len(text):
            return ""
        char = text[self.__index]
        self.__index += 1
        if char in SIMPLE_ESCAPES:
            return SIMPLE_ESCAPES[char]
        if char == "x":
            return self.number(HEX_DIGITS, 16)
        if char in OCTAL_DIGITS:
            self.__index -= 1
            return self.number(OCTAL_DIGITS, 8)
        return char

    def number(self, digits: frozenset[str], base: int) -> str:
        """Read a character's code, as many digits as follow.

        :param digits: the digits of its base.
        :param base: 16 or 8.
        :returns: the character, its code read from at most :data:`MAX_CODE_DIGITS` digits; none when no digit
            follows, or the code names no character.
        """
        text = self.__text
        start = self.__index
        while self.__index < len(text) and self.__index - start < MAX_CODE_DIGITS and text[self.__index] in digits:
            self.__index += 1
        code = int(text[start : self.__index] or "0", base)
        if start == self.__index or code > 0x10FFFF:
            return ""
        return chr(code)
