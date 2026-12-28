"""The file a user's bookmarks of one catalog are kept in, read and never written
([[appendices.settings-pages#bookmarks-file]], #793)."""

import json
import logging
from dataclasses import dataclass, field
from enum import Enum, auto
from pathlib import Path
from typing import Any, Final, Self
from uuid import UUID

from ..user_sidecars import USER_INFIX, user_slug
from .bookmarks_tree import BookmarksTree, TreeListener

LOG: Final = logging.getLogger(__name__)

BOOKMARKS_VERSION: Final = 1
"""Schema version of the file."""

BOOKMARKS_SUFFIX: Final = ".bookmarks.json"

BOOKMARKS_FOLDER_NAME: Final = "catalogs"
"""The folder, in the app's data folder, of the bookmarks files no other place was chosen for."""

CHOSEN_BOOKMARKS_FILES_KEY: Final = "root_catalog/user_bookmarks_files"
"""Where the agent's settings file keeps the files chosen instead (:func:`read_chosen_bookmarks_files`). Not
``bookmarks_files``, which 0.5.2 kept one file per catalog under: that one is left as it is, never read."""


class FileState(Enum):
    """What a bookmarks file is to this build: only one it reads whole is ever written."""

    WRITABLE = auto()
    """This build's, or not there yet: it is read and written."""

    NEWER = auto()
    """A newer build's, shown as far as this one can read it, and never written."""

    UNREADABLE = auto()
    """There, and not read: damaged, locked, of a version this build does not know, or a newer build's in a shape it
    cannot read. Never written."""


def bookmarks_file_name(rehuco_id: UUID, username: str) -> str:
    """The name of the file a user's bookmarks of a catalog are in, unless another was chosen for them.

    :param rehuco_id: the catalog's id.
    :param username: the user; two names that fold alike share one file, as they share a sidecar.
    :returns: ``<rehuco id>.user-<slug>.bookmarks.json``.
    :raises ValueError: ``username`` has no slug (:func:`~rehuco_core.user_slug`).
    """
    return f"{rehuco_id}{USER_INFIX}{user_slug(username)}{BOOKMARKS_SUFFIX}"


def read_chosen_bookmarks_files(text: str) -> dict[str, str]:
    """Read the setting that names the files chosen for users' bookmarks, written as JSON text.

    :param text: the setting's text.
    :returns: the files, by the default file's name; empty, and logged, when they are not an object of strings.
    """
    try:
        value: Any = json.loads(text)
    except ValueError, RecursionError:
        value = None
    if not isinstance(value, dict) or not all(isinstance(item, str) for item in value.values()):
        LOG.warning("The bookmarks files are not an object of paths, and were dropped: %s", text)
        return {}
    return value


@dataclass(frozen=True, slots=True)
class BookmarksFile:
    """What a file of bookmarks holds for this build. A file that is not there holds nothing, and may be written.

    :param state: what the file is to this build.
    :param values: its values, as they are in the file; ``None`` when there is no file, or none that can be read. A
        newer build's are answered whatever they hold, also when they make the file unreadable.
    """

    state: FileState = FileState.WRITABLE
    values: dict[str, Any] | None = field(default=None, repr=False)

    @classmethod
    def read(cls, path: Path) -> Self:
        """Read a file, leniently: one that cannot be read is said to be, and logged.

        :param path: the file.
        :returns: what it holds.
        """
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return cls()
        except OSError, UnicodeDecodeError:
            LOG.exception("The bookmarks file %s could not be read.", path)
            return cls(FileState.UNREADABLE)
        file = cls.parse(text)
        if file.state is FileState.UNREADABLE:
            LOG.warning("The bookmarks file %s is not in a shape this build reads; it is left as it is.", path)
        return file

    @classmethod
    def parse(cls, text: str) -> Self:
        """Read a file's text.

        :param text: the text.
        :returns: what it holds.
        """
        try:
            values: Any = json.loads(text)
        except ValueError, RecursionError:
            return cls(FileState.UNREADABLE)
        version = values.get("version") if isinstance(values, dict) else None
        if not isinstance(version, int) or version < BOOKMARKS_VERSION:
            return cls(FileState.UNREADABLE)
        items = values.get("items")
        if version == BOOKMARKS_VERSION:
            return cls(FileState.WRITABLE, values) if isinstance(items, list) else cls(FileState.UNREADABLE)
        # items of which none could be read are in a shape this build does not know
        shown = items == [] or bool(BookmarksTree.from_values(values).root.children)
        return cls(FileState.NEWER if shown else FileState.UNREADABLE, values)

    @property
    def is_newer(self) -> bool:
        """Whether a newer build wrote the file, readable here or not."""
        return self.values is not None and self.values["version"] > BOOKMARKS_VERSION

    def tree(self, listener: TreeListener | None = None) -> BookmarksTree:
        """The bookmarks the file holds, as far as this build can read them.

        :param listener: what the tree tells of its changes.
        :returns: a new tree; empty when there is nothing to read.
        """
        return BookmarksTree.from_values(self.values or {}, listener)
