"""Where this machine finds each root -- the per-machine half of a shareable catalog
([[mounts-and-storage#rehuco-scope]], [[mounts-and-storage#rehuroot]], #514, #577).

A ``.rehuroot`` names a root by its location, the same on every box; the folder that location is on *this* machine,
and what it lives on, are facts about this machine and are kept here, in a file of the machine's own data folder, never
in a shared file. A root's id is the same in every catalog that lists it, so a mapping is keyed by the root id alone:
a root mapped once is mapped for every catalog. The agent and the node of one machine read the same file. A root the
user chose not to map is remembered as skipped, so opening a catalog does not ask again; mapping it later replaces the
skip. The shape::

    {
      "format_version": 2,
      "roots": {
        "<root id>": { "path": "U:\\\\Tutorials", "storage": "network" },
        "<root id>": { "skipped": true }
      }
    }

One machine writes the file, so it takes no lock; it is replaced atomically. What this build does not understand is
carried: an unknown top-level key, and an unknown key on an entry, come back out of a save unchanged. A format-1 file,
keyed by catalog as well, is not migrated: it is set aside beside this one (:data:`SET_ASIDE_FILE_NAME`) and the
mappings start empty, its catalogs' roots being added again anyway.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final
from uuid import UUID

from borco_core import atomic_write_text

from .rehuco_file import RehucoFile, RehucoRoot, RootStorage
from .rehuroot_file import DEFAULT_LAYOUTS, Layouts
from .root_location import storage_of
from .sanitized_names import DEFAULT_TEMPORARY_FOLDER
from .temporary_folders import DEFAULT_TEMPORARY_FOLDER_NAMING

ROOT_MAPPINGS_FILE_NAME: Final = "root-mappings.json"
"""The file, in the machine's data folder, holding every root's mapping."""

SET_ASIDE_FILE_NAME: Final = "root-mappings.format-1.json"
"""Where a format-1 mappings file is moved, beside the new one, when it is found."""

FORMAT_VERSION: Final = 2
"""The ``format_version`` this build writes and reads."""

FORMAT_VERSION_KEY: Final = "format_version"
ROOTS_KEY: Final = "roots"
PATH_KEY: Final = "path"
STORAGE_KEY: Final = "storage"
SKIPPED_KEY: Final = "skipped"


class RootMappingsError(ValueError):
    """A mappings file this build cannot read: not text, not JSON, not an object, or stamped by a newer build."""


@dataclass(frozen=True, slots=True)
class RootMapping:
    """Where this machine finds one root.

    :param path: the root's folder on this machine.
    :param storage: what that folder lives on, detected when it was mapped.
    """

    path: Path
    storage: RootStorage


# a value: the shared root's facts and this machine's mapping of it, each a field read where the root is used
@dataclass(frozen=True, slots=True)
class MappedRoot:  # pylint: disable=too-many-instance-attributes
    """A root this machine reaches: the shared root plus this machine's mapping of it.

    :param root_id: the root's stable id.
    :param label: the name the browser shows and a folder filter addresses.
    :param location: where the root is, spelled the same on every machine.
    :param path: the root's folder on this machine.
    :param storage: what that folder lives on.
    :param file: the ``.rehuroot`` it was read from, which the cache keeps so the root's rows outlive the file
        becoming unreadable; ``None`` for a root not read from one.
    :param layouts: the path templates of each type's main key, ``*`` for any type not named, in offer order (#578,
        #638).
    :param fallbacks: what each placeholder renders as when a record leaves it empty (#578).
    :param temporary_folder: the name of the folder at the root's top where a copying move stages its copy: its file's,
        or the default that stood in when its catalog was mapped (#735).
    """

    root_id: UUID
    label: str
    location: str
    path: Path
    storage: RootStorage = RootStorage.LOCAL
    file: Path | None = field(default=None, compare=False)
    layouts: Layouts = field(default=DEFAULT_LAYOUTS, compare=False)
    fallbacks: Mapping[str, str] = field(default_factory=dict, compare=False)
    temporary_folder: str = field(default=DEFAULT_TEMPORARY_FOLDER, compare=False)

    @property
    def temporary_path(self) -> Path:
        """The root's temporary folder on this machine -- never scanned, never a destination (#735)."""
        return self.path / self.temporary_folder

    @property
    def removable(self) -> bool:
        """Whether the folder lives on a medium that can be taken away -- a removable drive or a compact disk. What
        the cache's ``removable`` column and the retention rules read."""
        return self.storage in (RootStorage.REMOVABLE, RootStorage.COMPACT_DISK)


class RootMappings:
    """This machine's mappings of every root it has seen, in memory; :meth:`save` writes them back.

    :param data: the parsed JSON object.
    :param path: the file it was read from and is saved to.
    :raises RootMappingsError: the object is stamped by a newer build.
    """

    def __init__(self, data: dict[str, Any], path: Path) -> None:
        stamp = data.get(FORMAT_VERSION_KEY, FORMAT_VERSION)
        if isinstance(stamp, int) and not isinstance(stamp, bool) and stamp > FORMAT_VERSION:
            raise RootMappingsError(f"{path} was written by a newer build (format_version {stamp})")
        self.__data: Final = data
        self.__path: Final = path

    @classmethod
    def load(cls, path: Path) -> RootMappings:
        """Read the file; a file that does not exist yet is an empty one, and so is a format-1 file, which is moved
        aside first (:data:`SET_ASIDE_FILE_NAME`).

        :param path: the file.
        :returns: the mappings.
        :raises OSError: the file exists and cannot be read, or a format-1 file could not be moved aside.
        :raises RootMappingsError: the file is not a mappings file this build can read.
        """
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return cls({}, path)
        except UnicodeDecodeError as error:
            raise RootMappingsError(f"Not a text file: {path}") from error
        try:
            data = json.loads(text)
        except json.JSONDecodeError as error:
            raise RootMappingsError(f"Not JSON: {path}") from error
        if not isinstance(data, dict):
            raise RootMappingsError(f"Not a JSON object: {path}")
        if data.get(FORMAT_VERSION_KEY) == 1:
            path.replace(path.with_name(SET_ASIDE_FILE_NAME))
            return cls({}, path)
        return cls(data, path)

    def mapping(self, root_id: UUID) -> RootMapping | None:
        """Where this machine finds a root.

        :param root_id: the root.
        :returns: the mapping, or ``None`` when the root is unmapped, skipped, or its entry is malformed.
        """
        entry = self.__entry(root_id)
        path = entry.get(PATH_KEY)
        storage = entry.get(STORAGE_KEY)
        if not isinstance(path, str) or not path or storage not in {member.value for member in RootStorage}:
            return None
        return RootMapping(Path(path), RootStorage(storage))

    def skipped(self, root_id: UUID) -> bool:
        """Whether the user chose not to map a root on this machine.

        :param root_id: the root.
        :returns: whether the root is remembered as skipped.
        """
        return self.__entry(root_id).get(SKIPPED_KEY) is True

    def map(self, root_id: UUID, path: Path) -> RootMapping:
        """Say where this machine finds a root; a skip is replaced.

        :param root_id: the root.
        :param path: the root's folder on this machine; its storage is detected from this machine's tables.
        :returns: the mapping now recorded.
        """
        mapping = RootMapping(path, storage_of(path))
        entry = self.__entry(root_id)
        entry.pop(SKIPPED_KEY, None)
        entry[PATH_KEY] = str(mapping.path)
        entry[STORAGE_KEY] = mapping.storage.value
        self.__roots()[str(root_id)] = entry
        return mapping

    def skip(self, root_id: UUID) -> None:
        """Remember that the user chose not to map a root on this machine; an earlier mapping is dropped.

        :param root_id: the root.
        """
        entry = self.__entry(root_id)
        entry.pop(PATH_KEY, None)
        entry.pop(STORAGE_KEY, None)
        entry[SKIPPED_KEY] = True
        self.__roots()[str(root_id)] = entry

    def mapped(self, file: RehucoFile) -> tuple[MappedRoot, ...]:
        """The roots of a catalog this machine reaches, in display order.

        :param file: the catalog.
        :returns: its readable roots that have a mapping here, each with its temporary folder's name resolved
            (:data:`~rehuco_core.DEFAULT_TEMPORARY_FOLDER_NAMING`, #735).
        """
        mapped: list[MappedRoot] = []
        for root in file.roots:
            mapping = self.mapping(root.root_id) if root.readable else None
            if mapping is not None:
                mapped.append(
                    MappedRoot(
                        root.root_id,
                        root.label,
                        root.location,
                        mapping.path,
                        mapping.storage,
                        root.file,
                        root.layouts,
                        root.fallbacks,
                        DEFAULT_TEMPORARY_FOLDER_NAMING.of(root.temporary_folder),
                    )
                )
        return tuple(mapped)

    def unmapped(self, file: RehucoFile) -> tuple[RehucoRoot, ...]:
        """The roots of a catalog this machine does not reach -- skipped ones too; never an unreadable one, which has
        nothing to map.

        :param file: the catalog.
        :returns: its readable roots that have no mapping here, in display order.
        """
        return tuple(root for root in file.roots if root.readable and self.mapping(root.root_id) is None)

    def save(self) -> None:
        """Write the mappings back atomically, creating the file's folder.

        :raises OSError: the file could not be written.
        """
        payload: dict[str, Any] = {FORMAT_VERSION_KEY: FORMAT_VERSION}
        payload.update({key: value for key, value in self.__data.items() if key != FORMAT_VERSION_KEY})
        self.__path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(self.__path, json.dumps(payload, indent=2, ensure_ascii=False) + "\n")

    def __roots(self) -> dict[str, Any]:
        """Every root's entry, created on demand; a malformed value is replaced.

        :returns: the entries, by root id, held in the data so a change to them is saved.
        """
        roots = self.__data.get(ROOTS_KEY)
        if not isinstance(roots, dict):
            roots = self.__data[ROOTS_KEY] = {}
        return roots

    def __entry(self, root_id: UUID) -> dict[str, Any]:
        """One root's entry, a copy-free read; a missing or malformed one reads as empty (and is not stored).

        :param root_id: the root.
        :returns: the entry.
        """
        roots = self.__data.get(ROOTS_KEY)
        entry = roots.get(str(root_id)) if isinstance(roots, dict) else None
        return entry if isinstance(entry, dict) else {}
