"""Where a copying move stages its copy: a folder in the destination root's temporary folder, named after the record
and the move's token, holding a ``.rehumove`` that says whose it is ([[mounts-and-storage#staged-move]], #737).

The copy is written there, checked there, and only then renamed into its place, in the one step that makes the original
stop being a record (:mod:`~rehuco_core.move_promote`). Until then the place holds the move's reservation and nothing a
scan reads as a record, and the temporary folder is never scanned (#735).

**The folder is the move's by its token, and by nothing else**: made only where nothing is, or adopted when it holds
this token -- or holds nothing at all, which a crash between its ``mkdir`` and its ``.rehumove`` leaves. A cancel or a
refusal takes back what the copy put there, by name, then the ``.rehumove`` and the folder; anything else someone put
there stays, and so does the folder holding it (#743).

**The folder never moves, whatever becomes of the move's destination** (#743): sent to another place, the copy stays in
the root it was started in, its files under the names they were written with, and the promote renames it from there. So
a staged copy whose move was sent elsewhere names that root, and those names' stem.
"""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import Any, Final
from uuid import UUID

from borco_core import remove_file

from .move_left_behind import LeftBehind, Trash, holding, remove_if_empty, strangers
from .rehumove_file import (
    REHUMOVE_SUFFIX,
    RehumoveFileError,
    RehumoveHolder,
    create_rehumove,
    read_rehumove,
)

LOG: Final = logging.getLogger(__name__)

STAGED_NAME_KEY: Final = "name"
STAGED_TOKEN_KEY: Final = "token"
STAGED_STEM_KEY: Final = "stem"
STAGED_ROOT_KEY: Final = "root"
STAGED_ROOT_FILE_KEY: Final = "root_file"
"""The keys a :class:`StagedCopy` writes itself down under."""

MAX_STAGED_NAME: Final = 255
"""The longest name a staged folder takes, in UTF-8 bytes: the longest one folder name may be on the file systems a root
lives on -- 255 bytes on ext4 and APFS, 255 UTF-16 units on NTFS, which a name of 255 bytes never exceeds."""


class GivenBack(StrEnum):
    """What taking a staged copy back found."""

    GIVEN = "given"
    """It was the move's, and what the copy put there is gone."""

    GONE = "gone"
    """Nothing holding a ``.rehumove`` is there: nothing was removed."""

    NOT_OURS = "not ours"
    """The ``.rehumove`` there is another's, or cannot be read: nothing was removed."""

    STAYED = "stayed"
    """It was the move's, but something of the copy would not go; what went is gone."""


class StagedFolderError(FileExistsError):
    """A staged folder's name holds something that is not the move's: another token, or files and no token."""


@dataclass(frozen=True, slots=True)
class StagedCopy:
    """The folder a move stages its copy in, as its job keeps it.

    :param name: the folder's name, ``<name>_<token>``, fixed when the move reserved its place.
    :param token: what its ``.rehumove`` says, and what alone proves the folder is the move's.
    :param stem: the name a file record's files were staged under, once the move was sent to a place that may give them
        another (#743); empty while that is the move's own.
    :param root: the root whose temporary folder it is in, once the move was sent to another root; ``None`` while that
        is the destination's.
    :param root_file: that root's ``.rehuroot``, as last known (#739); ``None`` with no ``root``, or when not known.
    """

    name: str
    token: str
    stem: str = ""
    root: UUID | None = None
    root_file: Path | None = None

    @classmethod
    def named(cls, seed: str, token: str) -> StagedCopy:
        """The staged folder of a move: its record's name at the place, cut to fit in bytes, never inside a character,
        then the token.

        :param seed: the record's name at its place: its folder's, or its files' stem.
        :param token: the move's token.
        :returns: the staged copy, not yet made.
        """
        room = MAX_STAGED_NAME - len(token.encode()) - 1
        cut = seed.encode()[:room].decode(errors="ignore")
        return cls(f"{cut.rstrip(' .')}_{token}", token)

    def to_state(self) -> dict[str, Any]:
        """This staged copy as JSON primitives.

        :returns: the state.
        """
        state = {STAGED_NAME_KEY: self.name, STAGED_TOKEN_KEY: self.token}
        if self.stem:
            state[STAGED_STEM_KEY] = self.stem
        if self.root is not None:
            state[STAGED_ROOT_KEY] = str(self.root)
        if self.root_file is not None:
            state[STAGED_ROOT_FILE_KEY] = str(self.root_file)
        return state

    @classmethod
    def from_state(cls, state: Any) -> StagedCopy | None:
        """A staged copy from what :meth:`to_state` wrote.

        :param state: the saved value; ``None`` for a move copying straight to its place, as one saved before #737.
        :returns: the staged copy, or ``None``.
        :raises ValueError: the value is not the shape written.
        """
        if state is None:
            return None
        if not isinstance(state, dict):
            raise ValueError("A saved move's staged copy is not an object.")
        name, token = state.get(STAGED_NAME_KEY), state.get(STAGED_TOKEN_KEY)
        if not (isinstance(name, str) and name and isinstance(token, str) and token):
            raise ValueError("A saved move's staged copy names no folder or no token.")
        if name != PurePosixPath(name).name or name in {".", ".."}:
            raise ValueError(f"A saved move's staged copy is not one folder's name: {name!r}")
        stem, root, root_file = (state.get(key) for key in (STAGED_STEM_KEY, STAGED_ROOT_KEY, STAGED_ROOT_FILE_KEY))
        if not all(value is None or isinstance(value, str) for value in (stem, root, root_file)):
            raise ValueError("A saved move's staged copy names a root or a stem that is not text.")
        return cls(
            name,
            token,
            stem or "",
            root=UUID(root) if root else None,
            root_file=Path(root_file) if root_file else None,
        )

    def folder(self, temporary: Path) -> Path:
        """Where the staged folder is.

        :param temporary: the destination root's temporary folder.
        :returns: the folder.
        """
        return temporary / self.name

    def holder(self, *, record_id: str, source_root: str | None, source: str) -> RehumoveHolder:
        """What this folder's ``.rehumove`` says: what a reservation's says, with this folder's token and name.

        :param record_id: the record's id.
        :param source_root: the original's root's id, or ``None``.
        :param source: the original's path, as a ``.rehumove`` spells it.
        :returns: the holder.
        """
        holder = RehumoveHolder.current(self.token, "", record_id=record_id, source_root=source_root, source=source)
        return replace(holder, staged=self.name)

    def held(self, temporary: Path) -> bool | None:
        """Whether the staged folder holds this token.

        :param temporary: the destination root's temporary folder.
        :returns: ``True`` when its ``.rehumove`` holds it; ``False`` for another's, or one that cannot be read;
            ``None`` when there is none.
        :raises OSError: the ``.rehumove`` could not be read.
        """
        try:
            holder = read_rehumove(self.folder(temporary) / REHUMOVE_SUFFIX)
        except RehumoveFileError:
            return False
        return None if holder is None else holder.token == self.token

    def make(self, temporary: Path, holder: RehumoveHolder) -> None:
        """Make the staged folder and its ``.rehumove``, or adopt it: one holding this token, or holding nothing.

        The temporary folder is made too when it is not there, and never removed again: it is the root's.

        :param temporary: the destination root's temporary folder.
        :param holder: what its ``.rehumove`` says (:meth:`holder`).
        :raises StagedFolderError: the folder holds another token, or files and no token.
        :raises OSError: a folder or the ``.rehumove`` could not be made.
        """
        folder = self.folder(temporary)
        temporary.mkdir(exist_ok=True)
        try:
            folder.mkdir()
        except FileExistsError:
            held = self.held(temporary)
            if held:
                return
            if held is False or any(folder.iterdir()):
                raise StagedFolderError(f'"{self.name}" in {temporary} is not this move\'s.') from None
        create_rehumove(folder / REHUMOVE_SUFFIX, holder)

    def restore_token(self, temporary: Path, holder: RehumoveHolder) -> None:
        """Write the ``.rehumove`` back into a staged folder that lost it -- a promote that failed, or one a crash
        interrupted before the rename -- so the copy left in the temporary folder still says whose it is.

        :param temporary: the destination root's temporary folder.
        :param holder: what the ``.rehumove`` says.
        """
        path = self.folder(temporary) / REHUMOVE_SUFFIX
        try:
            if self.folder(temporary).is_dir() and self.held(temporary) is None:
                create_rehumove(path, holder)
        except OSError as error:
            LOG.warning("Could not write %s back: %s", path, error)

    def remove_token(self, temporary: Path) -> None:
        """Remove the staged folder's ``.rehumove``, as its copy is promoted: only when it holds this token.

        :param temporary: the destination root's temporary folder.
        :raises StagedFolderError: it holds another token, or none: the folder is not provably the move's.
        :raises OSError: it could not be read or removed.
        """
        if not self.held(temporary):
            raise StagedFolderError(f'"{self.name}" in {temporary} no longer says it is this move\'s.')
        remove_file(self.folder(temporary) / REHUMOVE_SUFFIX, missing_ok=True, parent_is_ours=True)

    def clear(
        self, temporary: Path, label: str, take: Callable[[], Sequence[LeftBehind]], trash: Trash
    ) -> tuple[GivenBack, tuple[LeftBehind, ...]]:
        """Take the staged folder back, only when it holds this token: what the copy put there, then the ``.rehumove``
        and the folder. **The ``.rehumove`` stays while something of the copy's would not go**: it says whose that is.

        :param temporary: the temporary folder it is in.
        :param label: the move's name, for the log.
        :param take: removes what the copy put there, and says what stayed.
        :param trash: the files that keep no folder.
        :returns: what was found and done, and what stayed.
        :raises OSError: the ``.rehumove`` could not be read or removed.
        """
        folder = self.folder(temporary)
        held = self.held(temporary)
        if not held:
            another = "" if held is None else ", another holding it"
            LOG.warning("%s: its staged copy in %s was gone%s, so nothing there was removed.", label, folder, another)
            there = folder.exists()
            left = (LeftBehind(str(folder), "no longer says it is this move's"),) if there else ()
            return GivenBack.GONE if held is None else GivenBack.NOT_OURS, left
        stayed = list(take())
        if any(not item.strange for item in stayed):
            return GivenBack.STAYED, tuple(stayed)
        remove_file(folder / REHUMOVE_SUFFIX, missing_ok=True, parent_is_ours=True)
        try:
            if not remove_if_empty(folder, trash):
                told = {item.path for item in stayed}
                if names := [name for name in strangers(folder, trash) if str(folder / name) not in told]:
                    stayed.append(holding(folder, names))
        except OSError as error:
            stayed.append(LeftBehind.failed(folder, error))
        return GivenBack.GIVEN, tuple(stayed)
