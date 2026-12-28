"""Which record manages a row of the Roots view (#469).

A file or folder is *managed* when a record's content walk takes it: a file-scoped ``foo.rehu`` manages ``foo.*`` and
screenshots, the nearest ``info.rehu`` at or above a folder manages everything under it that no record of its own takes.
The answer is the content walk's own -- :class:`~rehuco_core.DirectoryClassifier` over the listings the model already
holds -- so the menu, the buttons and the checksum verbs cannot disagree with the Files dock, and no disk is read but
for a folder never opened, whose own record is asked of the disk as its Open button already is.
"""

import os
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final, cast
from uuid import UUID

from PySide6.QtCore import QModelIndex
from rehuco_core import (
    DEFAULT_PLUGIN_REGISTRY,
    DIRECTORY_SCOPED_FILENAMES,
    INFO_REHU_FILENAME,
    REFERENCE_IMAGES_PLUGIN,
    SCREENSHOT_STEM_PATTERN,
    DirectoryClassifier,
    DirectoryEntry,
    DirectoryListing,
    FileKind,
    FileType,
    MappedRoot,
    checksum_record_path,
    is_directory_scoped_name,
    is_in_temporary_folder,
    is_record_name,
)

from .roots_folder_model import RootsFolderModel
from .roots_node import RootsNodeKind

MANAGED_KINDS: Final = frozenset(
    {
        FileKind.CONTENT,
        FileKind.OWN_RECORD,
        FileKind.OWN_SCREENSHOT,
        FileKind.OWN_MANIFEST,
        FileKind.OWN_USER_STATE,
        FileKind.OWN_LICENSE,
        FileKind.OWN_SCAN,
        FileKind.DIRECTORY,
    }
)
"""What a record takes as its own, seen from one of its folders: content, its own bookkeeping, and folders (a folder
with a record of its own is its own resource, and is asked as one)."""


@dataclass(frozen=True, slots=True)
class ManagingRecord:
    """The record that manages a row.

    :param record: the record's path.
    :param file_scoped: whether it is a ``foo.rehu`` (its stem's files) rather than an ``info.rehu`` (its folder).
    :param here: whether the row is in the record's own folder, or is that folder.
    :param relative: the row's name under the record's folder, ``/`` separated -- how the record's entries are named.
    :param has_checksum: whether a checksum file of the record is beside it.
    """

    record: Path
    file_scoped: bool
    here: bool
    relative: str
    has_checksum: bool

    @property
    def can_checksum(self) -> bool:
        """Whether the checksum jobs can run over it: a ``.rehu`` record (a legacy ``.tc`` is managed, not hashed)."""
        return self.record.suffix.lower() == ".rehu"

    @property
    def scope_words(self) -> str:
        """What the record's bulk verb covers, as the menu words it: ``all foo.* files``, ``all files in the folder`` or
        ``all files of the parent resource``."""
        if self.file_scoped:
            return f"all {self.record.stem}.* files"
        return "all files in the folder" if self.here else "all files of the parent resource"


def _entry(model: RootsFolderModel, child: QModelIndex) -> DirectoryEntry:
    """One folder or file row, as the classifier reads it.

    :param model: the Roots model.
    :param child: the row.
    :returns: its entry.
    """
    name = str(model.data(child))
    if model.node_kind(child) is RootsNodeKind.FOLDER:
        return DirectoryEntry(name, FileKind.DIRECTORY, FileType.DIRECTORY)
    return DirectoryEntry(name, FileKind.CONTENT, model.file_type_of(child) or FileType.GENERIC)


def _listing(model: RootsFolderModel, holder: QModelIndex) -> DirectoryListing:
    """A root or folder that has rows as a listing -- its placeholder rows left out.

    Every caller asks about a row, whose folders and root were all listed for it to be there.

    :param model: the Roots model.
    :param holder: the root or folder.
    :returns: the listing.
    """
    children = (model.index(row, 0, holder) for row in range(model.rowCount(holder)))
    entries = tuple(
        _entry(model, child)
        for child in children
        if model.node_kind(child) in (RootsNodeKind.FOLDER, RootsNodeKind.FILE)
    )
    return DirectoryListing(cast(Path, model.path_of(holder)), entries=entries)


def _record_in(names: tuple[str, ...]) -> str | None:
    """The directory-scoped record a folder holds: ``info.rehu`` before ``info.tc``.

    :param names: the folder's names.
    :returns: its name, or ``None``.
    """
    return next((name for name in DIRECTORY_SCOPED_FILENAMES if name in names), None)


def _file_scoped_records(names: tuple[str, ...]) -> list[str]:
    """The file-scoped records a folder holds, ``.rehu`` before ``.tc``.

    :param names: the folder's names.
    :returns: their names, in the order they are asked.
    """
    records = (name for name in names if is_record_name(name) and not is_directory_scoped_name(name))
    return sorted(records, key=lambda name: (name.lower().endswith(".tc"), name.lower()))


def _manages(listing: DirectoryListing, record: Path, name: str) -> bool:
    """Whether ``record`` takes the entry called ``name`` of ``listing`` as its own.

    :param listing: a folder, anywhere in or under the record's.
    :param record: the record.
    :param name: the entry.
    :returns: whether the content walk counts it.
    """
    named = DirectoryClassifier(record).reclassify(listing)
    return any(entry.name == name and entry.kind in MANAGED_KINDS for entry in named.entries)


def _has_checksum(listing: DirectoryListing, record: Path) -> bool:
    """Whether a checksum file of ``record`` is in its folder.

    :param listing: the record's own folder.
    :param record: the record.
    :returns: whether one is.
    """
    named = DirectoryClassifier(record).reclassify(listing)
    return any(entry.kind is FileKind.OWN_MANIFEST for entry in named.entries)


def managing_record(model: RootsFolderModel, index: QModelIndex) -> ManagingRecord | None:
    """The record that manages a folder or file row.

    A file-scoped record in the row's folder is asked first, as in the content walk; then the nearest ``info.rehu``
    in the row's folder or above it. A folder with a record of its own is that record's; a folder under an
    ``info.rehu`` is the parent's.

    :param model: the Roots model.
    :param index: the row.
    :returns: the record; ``None`` for a root, a placeholder, a row nothing manages, or folders not yet listed.
    """
    kind = model.node_kind(index)
    path = model.path_of(index)
    if path is None or kind not in (RootsNodeKind.FOLDER, RootsNodeKind.FILE):
        return None
    listing = _listing(model, index.parent())
    if kind is RootsNodeKind.FOLDER:
        # a folder with a record of its own is its own resource -- asked of the listing when it has one and of the
        # disk otherwise, as its Open button is, so the two never disagree on a folder never opened
        record = companion_found(model, index)
        if record is not None:
            has_checksum = (
                checksum_record_path(record).exists()
                if model.child_names(index) is None
                else _has_checksum(_listing(model, index), record)
            )
            return ManagingRecord(record, False, True, "", has_checksum)
    else:
        for file_name in _file_scoped_records(tuple(entry.name for entry in listing.entries)):
            record = listing.directory / file_name
            if _manages(listing, record, path.name):
                return ManagingRecord(record, True, True, path.name, _has_checksum(listing, record))
    return _above(model, index, path)


def _above(model: RootsFolderModel, index: QModelIndex, path: Path) -> ManagingRecord | None:
    """The nearest ``info.rehu`` in a row's folder or above it, if it takes the row.

    :param model: the Roots model.
    :param index: the folder or file row.
    :param path: its path.
    :returns: the record; ``None`` when there is none, or it does not take the row.
    """
    row_listing = _listing(model, index.parent())
    holder = index.parent()
    while holder.isValid():
        listing = _listing(model, holder)
        found = _record_in(tuple(entry.name for entry in listing.entries if not entry.is_directory))
        if found is not None:
            record = listing.directory / found
            if not _manages(row_listing, record, path.name):
                return None
            relative = Path(os.path.relpath(path, record.parent)).as_posix()
            return ManagingRecord(record, False, path.parent == record.parent, relative, _has_checksum(listing, record))
        holder = holder.parent()
    return None


def row_in_transit(model: RootsFolderModel, index: QModelIndex) -> bool:
    """Whether a row is its root's temporary folder or in it: a move's staged copy, which nothing but the move writes
    beside, checks or baselines (#739).

    :param model: the Roots model.
    :param index: the row.
    :returns: whether it is.
    """
    path, root = model.path_of(index), model.root_of(index)
    if path is None or not isinstance(root, MappedRoot):
        return False
    return is_in_temporary_folder(path, root.path, root.temporary_folder)


def companion_record(model: RootsFolderModel, index: QModelIndex) -> Path | None:
    """Where the ``.rehu`` of a folder or file is, or would be.

    :param model: the Roots model.
    :param index: the folder or file.
    :returns: its ``info.rehu`` for a folder, its same-name ``.rehu`` for a file; ``None`` for any other row.
    """
    path = model.path_of(index)
    if path is None:
        return None
    if model.node_kind(index) is RootsNodeKind.FOLDER:
        return path / INFO_REHU_FILENAME
    if index.data(RootsFolderModel.BOOKKEEPING_ROLE) and model.file_type_of(index) is FileType.IMAGE:
        # a screenshot belongs to the record it is numbered after: ``info00.jpg`` to ``info.rehu``, and it is
        # never the start of a record of its own (a listing calls an image a sidecar only when it is numbered)
        return path.with_name(f"{SCREENSHOT_STEM_PATTERN.sub(r'\g<record>', path.stem)}.rehu")
    return path.with_suffix(".rehu")


def companion_found(model: RootsFolderModel, index: QModelIndex) -> Path | None:
    """The rehu a folder or file already has: its ``.rehu``, else its legacy ``.tc``.

    Answered from the listing when it has one -- a file's neighbors are always listed, a folder's only once it
    has been opened -- and from the disk otherwise.

    :param model: the Roots model.
    :param index: the folder or file.
    :returns: its path, or ``None`` when it has none (or the row is neither a folder nor a file).
    """
    record = companion_record(model, index)
    if record is None:
        return None
    holder = index if model.node_kind(index) is RootsNodeKind.FOLDER else index.parent()
    candidates = (record, record.with_suffix(".tc"))
    names = model.child_names(holder)
    if names is None:
        return next((candidate for candidate in candidates if candidate.exists()), None)
    listed = {os.path.normcase(name) for name in names}
    return next((candidate for candidate in candidates if os.path.normcase(candidate.name) in listed), None)


class PackState(StrEnum):
    """Whether an archive is a reference-images pack, as far as the catalog cache knows (#456)."""

    PACK = "pack"
    """A record that manages it is of type reference images."""

    NOT_PACK = "not_pack"
    """Nothing manages it, or what does is of another type."""

    UNSCANNED = "unscanned"
    """A record manages it that the cache has no row for yet, so its type is unknown until Scan runs."""


@dataclass(frozen=True, slots=True)
class PackInfo:
    """What the Roots view knows of an archive's place in a reference pack.

    :param state: whether it is a pack.
    :param record: the record that manages it; ``None`` when nothing does.
    """

    state: PackState
    record: Path | None = None


def pack_info(
    model: RootsFolderModel, index: QModelIndex, resource_type: Callable[[Path], str | None]
) -> PackInfo | None:
    """Whether an archive row is a reference-images pack (#456).

    The type is the **cache's** -- an indexed lookup by the record's place, no record read from disk -- so a record
    scanned since it was last edited may say otherwise until the next scan, and one never scanned says nothing.

    :param model: the Roots model.
    :param index: the row.
    :param resource_type: what the cache holds for a record's path: its type as spelled, or ``None`` for no row.
    :returns: the answer; ``None`` for any row that is not an archive.
    """
    if model.node_kind(index) is not RootsNodeKind.FILE or model.file_type_of(index) is not FileType.ARCHIVE:
        return None
    managing = managing_record(model, index)
    if managing is None:
        return PackInfo(PackState.NOT_PACK)
    spelled = resource_type(managing.record)
    if spelled is None:
        state = PackState.UNSCANNED
    elif DEFAULT_PLUGIN_REGISTRY.main_key(spelled) == REFERENCE_IMAGES_PLUGIN.key:
        state = PackState.PACK
    else:
        state = PackState.NOT_PACK
    return PackInfo(state, managing.record)


def selected_record(model: RootsFolderModel, index: QModelIndex) -> tuple[UUID, str] | None:
    """The record a selected row stands for, as the ``(root_id, relative)`` key a resource is named by (#381): what
    opening the row would open -- a record itself, a folder's ``info.rehu``, a file's same-name ``.rehu``, the ``.tc``
    of either when that is all there is.

    **Asking never creates one**: where opening would offer *Create*, there is nothing to show.

    :param model: the Roots model.
    :param index: the row.
    :returns: the key, or ``None`` for a root, a placeholder, and a row with no record.
    """
    key = model.key(index)
    if key is None:
        return None
    root_id, names = key
    match model.node_kind(index):
        case RootsNodeKind.FOLDER:
            found = companion_found(model, index)
            return None if found is None else (root_id, "/".join((*names, found.name)))
        case RootsNodeKind.FILE:
            if model.file_type_of(index) is FileType.RECORD:
                return root_id, "/".join(names)
            found = companion_found(model, index)
            return None if found is None else (root_id, "/".join((*names[:-1], found.name)))
    return None
