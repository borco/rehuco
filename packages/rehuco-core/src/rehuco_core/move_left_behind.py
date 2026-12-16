"""What a move leaves behind where it staged or reserved, and how the folders it made there go
([[mounts-and-storage#staged-move]], #743).

**Only what the move put there is removed**, by name, and the files an operating system drops into a folder
(``.DS_Store``, ``Thumbs.db``), which keep no folder. Anything else is someone else's: it stays, with the folder holding
it, and the move's row says so (:class:`LeftBehind`), since nobody would know otherwise.
"""

import os
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any, Final, override

from borco_core import Presence, presence_of, remove_folder

from .rehu_rename import delete_excluded_files
from .rehu_screenshot_ordering import DEFAULT_DELETER, Deleter
from .rehumove_file import REHUMOVE_SUFFIX

LEFT_PATH_KEY: Final = "path"
LEFT_REASON_KEY: Final = "reason"
"""The keys a :class:`LeftBehind` writes itself down under."""

MAX_NAMED_STRANGERS: Final = 3
"""How many of the things a folder still holds are named."""


@dataclass(frozen=True, slots=True)
class Trash:
    """The files that keep no folder, and how they go.

    :param patterns: the globs naming them, matched in any case.
    :param deleter: how one is deleted.
    """

    patterns: Sequence[str] = ()
    deleter: Deleter = DEFAULT_DELETER

    def takes(self, path: Path) -> bool:
        """Whether a file is one of these.

        :param path: the file.
        :returns: whether it is; never for a folder.
        """
        name = path.name.lower()
        return any(fnmatchcase(name, pattern.lower()) for pattern in self.patterns) and not path.is_dir()


NO_TRASH: Final = Trash()
"""No file that keeps no folder."""


@dataclass(frozen=True, slots=True)
class LeftBehind:
    """Something a move could not, or must not, remove.

    :param path: where it is.
    :param reason: why it stayed.
    :param strange: whether it stayed for what someone else put there, rather than because the system refused. Not
        saved: asked only as it is found.
    """

    path: str
    reason: str
    strange: bool = False

    @override
    def __str__(self) -> str:
        """The item as a sentence names it: ``<path> (<reason>)``."""
        return f"{self.path} ({self.reason})"

    def to_state(self) -> dict[str, Any]:
        """This as JSON primitives.

        :returns: the state.
        """
        return {LEFT_PATH_KEY: self.path, LEFT_REASON_KEY: self.reason}

    @classmethod
    def failed(cls, path: Path, error: Exception) -> LeftBehind:
        """What could not be removed.

        :param path: where it is.
        :param error: what the system said, or why it was not tried.
        :returns: it.
        """
        return cls(str(path), str(getattr(error, "strerror", None) or error))


def restored_left(state: Any) -> tuple[LeftBehind, ...]:
    """What a saved move had left behind.

    :param state: the saved list; anything else reads as nothing.
    :returns: it; an item that is not of the shape written is passed over.
    """
    if not isinstance(state, list):
        return ()
    items = [(item.get(LEFT_PATH_KEY), item.get(LEFT_REASON_KEY)) for item in state if isinstance(item, dict)]
    return tuple(LeftBehind(path, why) for path, why in items if isinstance(path, str) and isinstance(why, str))


def left_behind_text(left: Iterable[LeftBehind]) -> str:
    """What a row says of what a move left behind.

    :param left: the items, not empty.
    :returns: for example ``left behind: D:\\Smith\\Anatomy (holds notes.txt, which this move did not put there)``.
    """
    return "left behind: " + "; ".join(map(str, left))


def still_there(left: Iterable[LeftBehind]) -> tuple[LeftBehind, ...]:
    """Those of ``left`` not gone since, removed by hand.

    :param left: the items.
    :returns: the ones still there, or whose share does not answer.
    """
    return tuple(item for item in left if presence_of(Path(item.path)) is not Presence.GONE)


def strangers(folder: Path, trash: Trash) -> list[str]:
    """What a folder holds beside a ``.rehumove`` and trash.

    :param folder: the folder.
    :param trash: the files that keep no folder.
    :returns: the names, sorted; none when it cannot be read.
    """
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    return sorted(name for name in names if name != REHUMOVE_SUFFIX and not trash.takes(folder / name))


def holding(folder: Path, names: Sequence[str]) -> LeftBehind:
    """A folder left because of what is in it.

    :param folder: the folder.
    :param names: what it holds that is not the move's, not empty.
    :returns: it, naming the first few.
    """
    more = len(names) - MAX_NAMED_STRANGERS
    named = ", ".join(names[:MAX_NAMED_STRANGERS]) + (f" and {more} more" if more > 0 else "")
    return LeftBehind(str(folder), f"holds {named}, which this move did not put there", strange=True)


def remove_if_empty(folder: Path, trash: Trash, *, parent_is_ours: bool = False) -> bool:
    """Remove a folder holding nothing, or nothing but trash, which goes first.

    :param folder: the folder; one already gone is no failure.
    :param trash: the files that keep no folder.
    :param parent_is_ours: whether the folder holding it may be made writable for the moment of the removal.
    :returns: ``False`` when it holds something else, and nothing of it was touched.
    :raises OSError: it, or the trash in it, would not go.
    """
    try:
        delete_excluded_files(folder, trash.patterns, trash.deleter)
        remove_folder(folder, parent_is_ours=parent_is_ours)
    except FileNotFoundError:
        return True
    except OSError:
        if strangers(folder, trash):
            return False
        raise
    return True
