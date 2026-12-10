"""A root's temporary folder: where a copying move stages its copy, and so no part of the root's catalog (#735).

The folder sits at the root's top, named by the root's ``.rehuroot``
(:attr:`~rehuco_core.RehurootFile.temporary_folder`) so every machine mapping the root agrees on it
([[mounts-and-storage#rehuroot]]). A staged copy holds a ``.rehu``
before it is promoted, so every walk looking for records passes the folder over: the catalog walk
(:class:`~rehuco_core.rehu_catalog.CatalogScanner`) by :class:`PassedOverFolders`, the cache's lookups by the name its
roots table keeps (:meth:`~rehuco_core.rehudb.CatalogRoot.holds_no_record`), the prefix buckets' listings by the folder
they are handed (:mod:`rehuco_core.prefix_buckets`).

**Which name a root's folder has is answered in one place** (:data:`DEFAULT_TEMPORARY_FOLDER_NAMING`): its
``.rehuroot``'s, then the Settings default the app lent, then the app's own
(:data:`~rehuco_core.DEFAULT_TEMPORARY_FOLDER`) -- each passed by when it is missing or cannot name a folder.
"""

import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final, TypeIs

from .path_keys import path_key
from .sanitized_names import DEFAULT_TEMPORARY_FOLDER, temporary_folder_problem


def is_in_temporary_folder(path: Path, root: Path, temporary_folder: str) -> bool:
    """Whether ``path`` is a root's temporary folder or beneath it -- a copy in transit, never a record (#735).

    Spelling only, folding case on every OS as root folders are matched (#629): no disk is touched.

    :param path: an absolute path.
    :param root: the root's folder, spelled as ``path`` spells it.
    :param temporary_folder: the name of the root's temporary folder.
    :returns: whether ``path`` is at or beneath ``root / temporary_folder``.
    """
    depth = len(root.parts)
    if len(path.parts) <= depth:
        return False
    if tuple(map(path_key, path.parts[:depth])) != tuple(map(path_key, root.parts)):
        return False
    return path_key(path.parts[depth]) == path_key(temporary_folder)


@dataclass(frozen=True, slots=True)
class PassedOverFolders:
    """Folders a walk never enters: the temporary folders of the roots it may cross (#735).

    A directory is one of them by its spelling, folding case, or -- for a directory carrying one's name, the only ones
    worth a ``stat`` -- by its parent being the same folder as that one's: a walk started from a folder a user picked
    may spell a root through a share's letter where the root is mapped by its UNC path.

    :param folders: the folders, absolute.
    """

    folders: tuple[Path, ...] = ()

    @staticmethod
    def at(root: Path, temporary_folder: str | None) -> PassedOverFolders:
        """One root's temporary folder, or none.

        :param root: the root's folder.
        :param temporary_folder: the folder's name, or ``None`` for a root none is known of.
        :returns: the set.
        """
        return PassedOverFolders(() if temporary_folder is None else (root / temporary_folder,))

    def __bool__(self) -> bool:
        return bool(self.folders)

    def matches(self, directory: Path) -> bool:
        """Whether ``directory`` is one of the folders -- a ``stat`` only when its name is one's.

        :param directory: a directory a walk is about to enter.
        :returns: whether to pass it over.
        """
        key = path_key(directory)
        name = path_key(directory.name)
        for folder in self.folders:
            if path_key(folder) == key:
                return True
            if path_key(folder.name) == name and self.__same(directory.parent, folder.parent):
                return True
        return False

    def holds(self, path: Path) -> bool:
        """Whether ``path`` is one of the folders or beneath one, by spelling alone.

        :param path: an absolute path.
        :returns: whether it is a copy in transit.
        """
        return any(is_in_temporary_folder(path, folder.parent, folder.name) for folder in self.folders)

    @staticmethod
    def __same(first: Path, second: Path) -> bool:
        """Whether two folders are one, by identity; ``False`` when either will not ``stat``."""
        try:
            return os.path.samefile(first, second)
        except OSError:
            return False


class TemporaryFolderNaming:
    """Which name a root's temporary folder has (#735): the one its ``.rehuroot`` stores; without one, or with one
    that cannot name a folder (:func:`~rehuco_core.temporary_folder_problem`), the Settings default the app lent; and
    without that, or with a bad one, the app's own (:data:`~rehuco_core.DEFAULT_TEMPORARY_FOLDER`).

    Process-wide (:data:`DEFAULT_TEMPORARY_FOLDER_NAMING`) for the reason
    :data:`~rehuco_core.DEFAULT_RECORD_MOVE_HOST` is: a scan or a move restored from a saved queue is built with no
    window to be handed a setting, and a folder named by one caller and not by another is a staged copy taken for a
    record.
    """

    def __init__(self) -> None:
        self.__settings_default: Callable[[], str] | None = None

    def install(self, settings_default: Callable[[], str] | None) -> None:
        """Lend the app's Settings default, or take it back.

        :param settings_default: reads the default as the settings say now, callable from any thread; ``None`` to go
            back to the app's own name.
        """
        self.__settings_default = settings_default

    def default(self) -> str:
        """The name of a root whose ``.rehuroot`` stores none it can use.

        :returns: the Settings default when one is lent and can name a folder, else the app's own.
        """
        name = None if self.__settings_default is None else self.__settings_default()
        return name if self.__is_usable(name) else DEFAULT_TEMPORARY_FOLDER

    def of(self, stored: object) -> str:
        """The name of a root's temporary folder.

        :param stored: what the root's ``.rehuroot`` stores, or a cache row keeps of it; ``None`` for none.
        :returns: ``stored`` when it can name a folder, else :meth:`default`.
        """
        return stored if self.__is_usable(stored) else self.default()

    @staticmethod
    def __is_usable(name: object) -> TypeIs[str]:
        """Whether a value can name a temporary folder.

        :param name: the value.
        :returns: whether it is a name with no problem.
        """
        return isinstance(name, str) and not temporary_folder_problem(name)


DEFAULT_TEMPORARY_FOLDER_NAMING: Final = TemporaryFolderNaming()
"""The process-wide answer to which name a root's temporary folder has."""
