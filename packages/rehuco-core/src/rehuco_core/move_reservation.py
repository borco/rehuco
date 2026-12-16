"""A copying move's reservation of its destination ([[mounts-and-storage#staged-move]], #744): made when the move is
queued, known by its token, and given back without removing anything but itself.

**Reserved** -- a folder record's place is its destination folder, made empty but for a ``.rehumove``; a file record's
is a ``<stem>.rehumove`` in the folder its files land in (:mod:`~rehuco_core.rehumove_file`). A place that is taken --
the record's own entry there, any file its copy would write, another move's reservation -- is refused, and so is one
inside the record itself. **What is about to be made is written down first**: the folders made on the way (a layout
level, a bucket) are named in the reservation, and the caller's ``claim`` has the job's state saved, before any is made
(#736), so a crash finds them named.

**Given back by its token only.** Wherever a reservation is given back, its ``.rehumove`` is read at that path, and the
job goes on only when the token is its own; it then removes, for a folder record, everything else in the
folder -- a folder holding the token is the job's, what a crashed run wrote there after its last save included -- one
file and one folder at a time, deepest first, each by a plain removal that fails on what is not empty, never following
a link; **the ``.rehumove`` goes last**, so a folder that would not empty still says whose it is; then the folders it
made on the way, each only while empty -- also when no ``.rehumove`` is there, which a crash between saving them and
making it leaves. A path holding anything else -- another move's reservation, a record that landed there, a folder
made by hand -- is left exactly as found. Nothing here removes a folder recursively.

Split from :mod:`~rehuco_core.move_record_job`, whose module is at pylint's line cap.
"""

import logging
import os
from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import Any, Final

from borco_core import remove_file, remove_folder

from .rehu_rename import RehuRenamer
from .rehumove_file import (
    REHUMOVE_SUFFIX,
    RehumoveFileError,
    RehumoveHolder,
    create_rehumove,
    read_rehumove,
    rehumove_path,
)
from .resource_scoping import is_directory_scoped

LOG: Final = logging.getLogger(__name__)

RESERVATION_TOKEN_KEY: Final = "token"
RESERVATION_FOLDER_RECORD_KEY: Final = "folder_record"
RESERVATION_MADE_KEY: Final = "made"
"""The keys a :class:`MoveReservation` writes itself down under."""


class PlaceTakenError(FileExistsError):
    """A move's place cannot be reserved: something is there already. Its message is the sentence a reader acts on."""


class GivenBack(StrEnum):
    """What giving a reservation back found."""

    GIVEN = "given"
    """It was the job's, and is gone: the ``.rehumove``, and a folder record's folder with all it held."""

    GONE = "gone"
    """Nothing holding a ``.rehumove`` is there: nothing was removed."""

    NOT_OURS = "not ours"
    """The ``.rehumove`` there is another's, or cannot be read: nothing was removed."""

    STAYED = "stayed"
    """It was the job's, but something in its folder would not go; what went is gone, and the log names the rest."""


def place_holder(destination: Path, name: str, folder_record: bool) -> RehumoveHolder | None:
    """Who holds a place, when a move reserved it (#744, #741).

    :param destination: the folder the record's own entry would land in.
    :param name: its name there.
    :param folder_record: whether it is a folder record.
    :returns: the holder; ``None`` when no move reserved the place, or its ``.rehumove`` cannot be read.
    """
    try:
        return read_rehumove(rehumove_path(destination, name, folder_record))
    except OSError, RehumoveFileError:
        return None


@dataclass(frozen=True, slots=True)
class MoveReservation:
    """A place a move holds, as its job keeps it.

    :param token: what the ``.rehumove`` there says, and what alone proves the place is this job's.
    :param folder_record: whether the reserved place is a folder (a folder record's) or a ``<stem>.rehumove``.
    :param made: the folders made on the way to it, each relative to the destination root, POSIX-separated, the topmost
        first; none when they were all there.
    """

    token: str
    folder_record: bool
    made: tuple[str, ...] = ()

    def to_state(self) -> dict[str, Any]:
        """This reservation as JSON primitives.

        :returns: the state.
        """
        return {
            RESERVATION_TOKEN_KEY: self.token,
            RESERVATION_FOLDER_RECORD_KEY: self.folder_record,
            RESERVATION_MADE_KEY: list(self.made),
        }

    @classmethod
    def from_state(cls, state: Any) -> MoveReservation | None:
        """A reservation from what :meth:`to_state` wrote.

        :param state: the saved value; ``None`` for a move holding none -- one saved before #744 among them.
        :returns: the reservation, or ``None``.
        :raises ValueError: the value is not the shape written.
        """
        if state is None:
            return None
        if not isinstance(state, dict):
            raise ValueError("A saved move's reservation is not an object.")
        token, folder_record = state.get(RESERVATION_TOKEN_KEY), state.get(RESERVATION_FOLDER_RECORD_KEY)
        made = state.get(RESERVATION_MADE_KEY, [])
        if not (isinstance(token, str) and token and isinstance(folder_record, bool)):
            raise ValueError("A saved move's reservation names no token.")
        if not (isinstance(made, list) and all(isinstance(folder, str) for folder in made)):
            raise ValueError("A saved move's reservation names a folder that is not a path.")
        return cls(token, folder_record, tuple(made))

    @classmethod
    def reserve(  # pylint: disable=too-many-arguments
        cls,
        record: Path,
        root: Path,
        *,
        into: PurePosixPath,
        name: str,
        holder: RehumoveHolder,
        claim: Callable[[MoveReservation], None],
    ) -> MoveReservation:
        """Reserve the place ``record`` moves to: refuse it when taken, name what is about to be made, have
        ``claim`` save it, then make it.

        :param record: the record's ``.rehu``, as it is now.
        :param root: the destination root's folder.
        :param into: the folder the record's own entry lands in, under the root, its buckets read.
        :param name: the record's name there.
        :param holder: what the ``.rehumove`` says; its token is the reservation's.
        :param claim: told the reservation before anything is made, to have it written down; what it raises leaves
            nothing made.
        :returns: the reservation made, naming only the folders it made.
        :raises PlaceTakenError: something is at the place, or at a name the copy would write.
        :raises RenameRefusedError: the name is not a plain one, or the place is inside the record itself.
        :raises FileNotFoundError: the record is not on disk.
        :raises OSError: a folder or the ``.rehumove`` could not be made; nothing made stays.
        """
        destination = root.joinpath(*into.parts)
        folder_record = cls.__check_free(record, destination, name)
        missing: list[Path] = []
        folder = destination
        while not folder.exists() and folder != root and folder != folder.parent:
            missing.append(folder)
            folder = folder.parent
        missing.reverse()
        planned = cls(holder.token, folder_record, tuple(cls.__relative(root, path) for path in missing))
        claim(planned)
        made: list[Path] = []
        try:
            for path in missing:
                try:
                    path.mkdir()
                except FileExistsError:
                    continue  # made meanwhile by someone else: there, and not this reservation's to give back
                made.append(path)
            cls.__make_place(destination, name, folder_record, holder)
        except BaseException:
            for path in reversed(made):
                try:
                    path.rmdir()
                except OSError:
                    LOG.warning("Could not remove %s, made for a reservation that failed.", path)
            raise
        return replace(planned, made=tuple(cls.__relative(root, path) for path in made))

    def held_at(self, destination: Path, name: str) -> bool | None:
        """Whether the place at ``destination`` holds this reservation, by its token.

        :param destination: the folder the record's own entry lands in, as this machine maps it.
        :param name: the record's name there.
        :returns: ``True`` when its ``.rehumove`` holds this token; ``False`` when another's, or one that cannot be
            read; ``None`` when there is none.
        :raises OSError: the ``.rehumove`` could not be read.
        """
        try:
            holder = read_rehumove(rehumove_path(destination, name, self.folder_record))
        except RehumoveFileError:
            return False
        return None if holder is None else holder.token == self.token

    def holds_only_itself(self, destination: Path, name: str) -> bool:
        """Whether the reserved place holds no copy: a folder record's folder nothing but its ``.rehumove``, or gone. A
        file record's copy writes no file its journal has not named first (#736), so its place never holds one unnamed.

        :param destination: the folder the record's own entry lands in.
        :param name: the record's name there.
        :returns: ``False`` also when the folder could not be read: what it holds is not known.
        """
        if not self.folder_record:
            return True
        try:
            return all(entry == REHUMOVE_SUFFIX for entry in os.listdir(destination / name))
        except FileNotFoundError:
            return True
        except OSError:
            return False

    def release_file(self, destination: Path, name: str, label: str) -> None:
        """Remove only the ``.rehumove``, once the record is at its place: the folder and its parents hold the record.

        :param destination: the folder the record's own entry landed in.
        :param name: the record's name there.
        :param label: the move's name, for the log.
        """
        path = rehumove_path(destination, name, self.folder_record)
        try:
            if self.held_at(destination, name):
                remove_file(path, missing_ok=True, parent_is_ours=True)
        except OSError as error:
            LOG.warning("%s: could not remove its reservation %s: %s", label, path, error)

    def vacate(self, destination: Path, name: str) -> bool:
        """Clear the place for the staged copy's promote (#737): the ``.rehumove``, and a folder record's reserved
        folder while it holds nothing else. **The folders made on the way stay**: the record lands in them.

        :param destination: the folder the record's own entry lands in.
        :param name: the record's name there.
        :returns: whether the place was this reservation's and is now clear; ``False`` leaves it as found, but for a
            ``.rehumove`` of this token removed from a folder that would not then be removed.
        :raises OSError: the ``.rehumove`` could not be read or removed.
        """
        if not self.held_at(destination, name):
            return False
        if self.folder_record and not self.holds_only_itself(destination, name):
            return False
        remove_file(rehumove_path(destination, name, self.folder_record), missing_ok=True, parent_is_ours=True)
        if self.folder_record:
            try:
                remove_folder(destination / name)
            except FileNotFoundError:
                pass
            except OSError:
                return False
        return True

    def give_back(  # pylint: disable=too-many-arguments
        self, root: Path, into: PurePosixPath, name: str, label: str, *, kind: str = "reservation"
    ) -> GivenBack:
        """Give the place back: only when it holds this token, and nothing but what is this reservation's.

        :param root: the destination root's folder.
        :param into: the folder the record's own entry lands in, under the root, as found again by name.
        :param name: the record's name there.
        :param label: the move's name, for the log.
        :param kind: what the log calls it: a reservation, or a staged copy (#737).
        :returns: what was found, and done.
        :raises OSError: the ``.rehumove`` could not be read or removed; nothing else was removed.
        """
        destination = root.joinpath(*into.parts)
        held = self.held_at(destination, name)
        if not held:
            LOG.warning(
                "%s: its %s in %s was gone%s, so nothing there was removed.",
                label,
                kind,
                destination,
                "" if held is None else ", another holding the place",
            )
            if held is None:
                # a crash between saving the folders about to be made and its .rehumove leaves them empty (#744)
                self.__remove_made(root)
                return GivenBack.GONE
            return GivenBack.NOT_OURS
        reservation = rehumove_path(destination, name, self.folder_record)
        # the .rehumove goes last: until the folder is empty, it is what proves the folder the job's
        stayed = self.__clear(destination / name) if self.folder_record else []
        for line in stayed:
            LOG.warning("%s: could not remove %s from its %s.", label, line, kind)
        if stayed:
            return GivenBack.STAYED
        remove_file(reservation, missing_ok=True, parent_is_ours=True)
        if self.folder_record:
            left = self.__remove_empty(destination / name)
            if left is not None:
                LOG.warning("%s: could not remove %s from its %s.", label, left, kind)
                return GivenBack.STAYED
        self.__remove_made(root)
        LOG.info("%s: gave back its %s of %s.", label, kind, destination / name)
        return GivenBack.GIVEN

    def __remove_made(self, root: Path) -> None:
        """Remove the folders this reservation made on the way, the deepest first, each only while empty.

        :param root: the destination root's folder.
        """
        for relative in reversed(self.made):
            try:
                remove_folder(root.joinpath(*PurePosixPath(relative).parts))
            except FileNotFoundError:
                continue
            except OSError:
                break  # holds something now: so do the ones holding it

    @staticmethod
    def __check_free(record: Path, destination: Path, name: str) -> bool:
        """Refuse a place that is taken: the record's own entry there, any file its copy would write, a reservation.

        :param record: the record's ``.rehu``.
        :param destination: the folder its own entry lands in.
        :param name: its name there.
        :returns: whether the record is a folder record, which reserves a folder.
        :raises PlaceTakenError: something is there.
        """
        pairs = RehuRenamer(record, name, into=destination).plan()
        folder_record = is_directory_scoped(record)
        reservation = rehumove_path(destination, name, folder_record)
        for path in (reservation, *(target for _, target in pairs)):
            if path.exists():
                raise PlaceTakenError(MoveReservation.taken_reason(path, destination, name, folder_record))
        return folder_record

    @staticmethod
    def taken_reason(path: Path, destination: Path, name: str, folder_record: bool) -> str:
        """Why a place cannot be reserved, naming who holds it when a move does.

        :param path: what is in the way.
        :param destination: the folder the record's own entry lands in.
        :param name: its name there.
        :param folder_record: whether it is a folder record.
        :returns: the sentence.
        """
        holder = place_holder(destination, name, folder_record)
        if holder is not None:
            return f'"{name}" in {destination} is reserved by a move queued by {holder.describe()}.'
        return f'"{path.name}" already exists in {destination}.'

    @staticmethod
    def __make_place(destination: Path, name: str, folder_record: bool, holder: RehumoveHolder) -> None:
        """Make the reserved place: the folder and its ``.rehumove``, or the ``<stem>.rehumove``.

        :param destination: the folder the record's own entry lands in, there now.
        :param name: its name there.
        :param folder_record: whether it is a folder record.
        :param holder: what the ``.rehumove`` says.
        :raises PlaceTakenError: something came there meanwhile.
        :raises OSError: it could not be made; a folder made for it is removed again.
        """
        path = rehumove_path(destination, name, folder_record)
        try:
            if folder_record:
                path.parent.mkdir()
            try:
                create_rehumove(path, holder)
            except BaseException:
                if folder_record:
                    path.parent.rmdir()
                raise
        except FileExistsError as error:
            raise PlaceTakenError(MoveReservation.taken_reason(path, destination, name, folder_record)) from error

    @staticmethod
    def __relative(root: Path, folder: Path) -> str:
        """A folder under the destination root as the reservation names it: POSIX-separated, relative to the root.

        :param root: the root's folder.
        :param folder: a folder under it.
        :returns: the name.
        """
        return PurePosixPath(*folder.relative_to(root).parts).as_posix()

    @staticmethod
    def __clear(folder: Path) -> list[str]:
        """Empty a reserved folder but for its own ``.rehumove``, a file and a folder at a time, the deepest first: the
        token said it is the job's. **A link is never followed** -- a symbolic link or a Windows junction is removed as
        the link it is, never walked into: what it points at is not the job's.

        :param folder: the reserved folder, its ``.rehumove`` still there.
        :returns: what could not be removed, as a sentence per item.
        """
        stayed: list[str] = []

        def empty(current: Path, top: bool) -> None:
            """Remove what one folder holds, its subfolders emptied and removed first."""
            try:
                with os.scandir(current) as listing:
                    entries = list(listing)
            except FileNotFoundError:
                return
            except OSError as error:
                stayed.append(f"{current} ({error.strerror or error})")
                return
            for entry in entries:
                path = Path(entry.path)
                if top and entry.name == REHUMOVE_SUFFIX:
                    continue
                try:
                    link = entry.is_symlink() or entry.is_junction()
                    if entry.is_dir(follow_symlinks=False) and not link:
                        empty(path, top=False)
                        remove_folder(path, parent_is_ours=True)
                    elif link and entry.is_dir():
                        remove_folder(path, parent_is_ours=True)  # the link alone goes, as an empty folder would
                    else:
                        remove_file(path, missing_ok=True, parent_is_ours=True)
                except FileNotFoundError:
                    continue
                except OSError as error:
                    stayed.append(f"{path} ({error.strerror or error})")

        empty(folder, top=True)
        return stayed

    @staticmethod
    def __remove_empty(folder: Path) -> str | None:
        """Remove the reserved folder itself, once emptied.

        :param folder: the folder.
        :returns: why it stayed, or ``None``.
        """
        try:
            remove_folder(folder)
        except FileNotFoundError:
            pass
        except OSError as error:
            return f"{folder} ({error.strerror or error})"
        return None
