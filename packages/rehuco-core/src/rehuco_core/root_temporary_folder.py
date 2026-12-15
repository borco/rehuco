"""A root's temporary folder named in its ``.rehuroot``, and the folder renamed with it (#739,
[[mounts-and-storage#rehuroot]]).

**The name is written once a copy needs it.** A root whose file names none reads the default, which another machine may
have set otherwise: the first copying move queued into it writes the name (:func:`settled_temporary_folder`), so from
then on every machine mapping the root stages, and passes over, one folder.

**A rename takes the folder and the file together** (:func:`rename_temporary_folder`), in one step of the rename
barrier, and only while the folder is empty: a copy staged there is found by the folder's name.

Each reads the ``.rehuroot`` afresh, off the GUI thread, and writes it under its lock and only while it is what was read
(:meth:`~rehuco_core.RehurootFile.save`). Whoever holds the file open takes the one written
(:meth:`~rehuco_core.RehucoFile.adopt_root`).
"""

import logging
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final
from uuid import UUID

from .path_keys import path_key
from .rehuroot_file import RehurootChangedError, RehurootFile, RehurootFileError
from .relocation import Relocation
from .rename_coordination import RenameCoordinator
from .sanitized_names import temporary_folder_problem
from .temporary_folders import DEFAULT_TEMPORARY_FOLDER_NAMING

LOG: Final = logging.getLogger(__name__)

SETTLE_ATTEMPTS: Final = 3
"""How many times a name is tried for when another machine keeps writing the file meanwhile: the one that wrote first
most likely wrote this very key, which the next reading finds."""


class TemporaryFolderState(StrEnum):
    """What a root's temporary folder is, as it is looked at."""

    ABSENT = "absent"
    """Not made yet: no copy was ever staged under this name."""

    EMPTY = "empty"
    """Made, and holding nothing."""

    IN_USE = "in_use"
    """Holding something: a copy in transit, or whatever a person put there."""


class TemporaryFolderInUseError(OSError):
    """A temporary folder that is not empty was not renamed."""


@dataclass(frozen=True, slots=True)
class SettledTemporaryFolder:
    """The name a root's ``.rehuroot`` holds.

    :param name: the name.
    :param written: the file as this call wrote it; ``None`` when it named the folder already.
    """

    name: str
    written: RehurootFile | None = None


def stored_temporary_folder(root_file: Path, root_id: UUID) -> RehurootFile:
    """Read the ``.rehuroot`` a name is asked of.

    :param root_file: the file.
    :param root_id: the root it must be the file of.
    :returns: the file, its temporary folder named or not.
    :raises OSError: the file could not be read.
    :raises ValueError: it is no ``.rehuroot`` this build reads, another root's, or stores what cannot name a folder --
        which may be a name another build stages copies under, so no default stands in for it (#735).
    """
    root = RehurootFile.load(root_file)
    if root.root_id != root_id:
        raise RehurootFileError(f"The file is another root's now: {root_file}")
    if root.temporary_folder_problem:
        raise ValueError(f"{root.temporary_folder_problem} Fix it in the Roots view, then retry.")
    return root


def settled_temporary_folder(root_file: Path, root_id: UUID) -> SettledTemporaryFolder:
    """The name of a root's temporary folder, written into its ``.rehuroot`` first when that names none.

    A name already there is never written over. A file another machine wrote meanwhile is read again: it most likely
    has the name now, and that one is taken.

    :param root_file: the root's ``.rehuroot``.
    :param root_id: the root.
    :returns: the name, with the file when this wrote it.
    :raises OSError: the file could not be read or written, or its lock was held for longer than a save waits.
    :raises ValueError: as :func:`stored_temporary_folder`, or the file is read-only.
    :raises RehurootChangedError: the file kept changing.
    """
    attempt = 1
    while True:
        root = stored_temporary_folder(root_file, root_id)
        if root.temporary_folder is not None:
            return SettledTemporaryFolder(root.temporary_folder)
        name = DEFAULT_TEMPORARY_FOLDER_NAMING.default()
        root.temporary_folder = name
        try:
            root.save()
        except RehurootChangedError:
            if attempt == SETTLE_ATTEMPTS:
                raise
            attempt += 1
            continue
        LOG.info("Named the temporary folder of %s: %s", root.label or root.location, name)
        return SettledTemporaryFolder(name, root)


def temporary_folder_state(root: Path, name: str) -> TemporaryFolderState:
    """What a root's temporary folder holds.

    :param root: the root's folder.
    :param name: the temporary folder's name.
    :returns: whether it is there, and empty.
    :raises OSError: the root does not answer, or the folder could not be listed.
    """
    # the root first: a share that is off answers for the folder as one that was never made
    root.stat()
    try:
        return TemporaryFolderState.IN_USE if any((root / name).iterdir()) else TemporaryFolderState.EMPTY
    except FileNotFoundError:
        return TemporaryFolderState.ABSENT


# the file, the root, where it is, the two names and the barrier: grouping them would only move the list
def rename_temporary_folder(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    root_file: Path, root_id: UUID, root: Path, shown: str, name: str, coordinator: RenameCoordinator
) -> RehurootFile:
    """Give a root's temporary folder another name: the folder renamed, when it is there, and the ``.rehuroot``
    written, in one step inside the rename barrier -- a move making its staged folder asks for the name holding that
    barrier, so it never makes one between the two. **Refused, everything is as it was.**

    :param root_file: the root's ``.rehuroot``.
    :param root_id: the root.
    :param root: the root's folder on this machine.
    :param shown: the name the edit was made over: the stored one, or the default for a file naming none.
    :param name: the new name.
    :param coordinator: the rename barrier.
    :returns: the file, as written.
    :raises TemporaryFolderInUseError: the folder is not empty.
    :raises FileExistsError: something already has the name at the root's top.
    :raises RehurootChangedError: the file no longer stores ``shown``, or changed as it was written.
    :raises ValueError: ``name`` cannot name a temporary folder, or the file is not one this build may edit.
    :raises OSError: the root does not answer, a reader did not let go in time, or the folder or the file could not be
        written.
    """
    problem = temporary_folder_problem(name)
    if problem:
        raise ValueError(problem)
    folder, renamed = root / shown, root / name
    read: list[RehurootFile] = []

    def step() -> Relocation:
        """Check, rename the folder, then write the file; a file refused has the folder renamed back."""
        file = stored_temporary_folder(root_file, root_id)
        read.append(file)
        if DEFAULT_TEMPORARY_FOLDER_NAMING.of(file.temporary_folder) != shown:
            raise RehurootChangedError(f"The temporary folder was renamed meanwhile: {root_file}")
        in_use = TemporaryFolderInUseError(f"{folder} is not empty, so it was not renamed.")
        state = temporary_folder_state(root, shown)
        if state is TemporaryFolderState.IN_USE:
            raise in_use
        if is_taken(folder, renamed):
            raise FileExistsError(f"{renamed} already exists, so {folder.name} was not renamed.")
        file.temporary_folder = name
        if state is TemporaryFolderState.ABSENT:
            file.save()
            return Relocation()
        folder.rename(renamed)
        try:
            # another machine is not held by this barrier: a copy it staged since the look was carried along
            if temporary_folder_state(root, name) is TemporaryFolderState.IN_USE:
                raise in_use
            file.save()
        except BaseException:
            restore(renamed, folder)
            raise
        return Relocation(((folder, renamed),))

    coordinator.run_folder(folder, step)
    LOG.info("Renamed the temporary folder %s to %s", folder, name)
    return read[0]


def is_taken(folder: Path, renamed: Path) -> bool:
    """Whether the new name is something else's: a change of case only finds the folder itself, where case folds.

    :param folder: the temporary folder as it is.
    :param renamed: as it would be.
    :returns: whether something other than ``folder`` has the name.
    """
    try:
        renamed.lstat()
    except FileNotFoundError:
        return False
    if path_key(folder.name) != path_key(renamed.name):
        return True
    try:
        return not folder.samefile(renamed)
    except FileNotFoundError:
        return True


def restore(renamed: Path, folder: Path) -> None:
    """Rename the folder back after a refused write; a failure is logged, since the refusal is what the caller hears.

    :param renamed: the folder under its new name.
    :param folder: its name before.
    """
    try:
        renamed.rename(folder)
    except OSError as error:
        LOG.error("Could not rename %s back to %s: %s", renamed, folder.name, error)
