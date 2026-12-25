"""Finds the file a bookmark opens ([[plugins#bookmarks]], #781)."""

import logging
from functools import partial
from pathlib import Path
from typing import Final

from PySide6.QtCore import QObject, Signal
from rehuco_core import CatalogUnreadable, LockReasonKind
from rehuco_core.access import LoadedRecord, ResourceKey
from rehuco_core.bookmarks import Bookmark

from ..documents.record_reader import RecordReader
from ..rehuco.root_catalog import RootCatalog
from .bookmarks_store import BookmarksStore

LOG: Final = logging.getLogger(__name__)


class BookmarkOpener(QObject):
    """Turns a bookmark into the file to open, for every surface that opens one.

    **Through the cache first**: the first copy of the record whose root is online, and the bookmark's path becomes
    that copy's. A record whose every copy is under a root that cannot be reached opens nothing: its stored path is one
    of them.

    **Through the bookmark's own path** when the cache has no row for the record: the file there opens only if its own
    uid is the bookmark's, read off the GUI thread by the reader the documents use.

    A bookmark that opens nothing says why, in the log and through :attr:`refused`.

    :param store: the bookmarks.
    :param catalog: the open catalog.
    :param reader: reads the file at a bookmark's path; whoever owns it stops it before the window goes.
    :param parent: optional Qt parent.
    """

    open_requested = Signal(object)
    """Emitted with the :class:`~pathlib.Path` of the record to open."""

    preview_requested = Signal(object)
    """Emitted with the :class:`~pathlib.Path` of the record to show in the preview, in place of opening it."""

    refused = Signal(str)
    """Emitted with why a bookmark opened nothing."""

    def __init__(
        self, store: BookmarksStore, catalog: RootCatalog, reader: RecordReader, parent: QObject | None = None
    ) -> None:
        super().__init__(parent)
        self.__store: Final = store
        self.__catalog: Final = catalog
        self.__reader: Final = reader

    def open(self, uid: str, *, preview: bool = False) -> None:
        """Open a bookmark's record.

        :param uid: the record's id; one with no bookmark opens nothing.
        :param preview: whether it is shown in the preview rather than opened.
        """
        bookmark = self.__store.find(uid)
        if bookmark is None:
            return
        try:
            rows = self.__catalog.find_by_uuid(uid)
        except CatalogUnreadable as error:
            LOG.warning("%s", error)
            rows = []
        if not rows:
            self.__open_by_path(bookmark, preview)
            return
        unreachable = self.__catalog.unreachable_roots()
        for row in rows:
            key = self.__catalog.resource_key(row.root_id, row.record.path)
            if key is not None and row.root_id not in unreachable:
                # asked only when it differs: a file this build never writes would refuse even the same path aloud
                if key.path.as_posix() != bookmark.path:
                    self.__store.set_path(uid, key.path)
                self.__emit(key.path, preview)
                return
        roots = ", ".join(dict.fromkeys(row.root_label for row in rows))
        self.__refuse(bookmark.name, f"Its root cannot be reached: {roots}.")

    def __open_by_path(self, bookmark: Bookmark, preview: bool) -> None:
        """Read the file at a bookmark's path, to open it if it is still the record's.

        :param bookmark: the bookmark.
        :param preview: whether it is for the preview.
        """
        if not bookmark.path:
            self.__refuse(bookmark.name, "The open catalog does not hold its record, and it has no path.")
            return
        try:
            key = ResourceKey(Path(bookmark.path))
        except ValueError:
            self.__refuse(
                bookmark.name, f"The open catalog does not hold its record, and {bookmark.native_path} is no path."
            )
            return
        self.__reader.read(key, partial(self.__on_read, bookmark.uid, bookmark.name, key.path, preview))

    def __emit(self, path: Path, preview: bool) -> None:
        """Ask for a record to be opened or previewed.

        :param path: its file.
        :param preview: which of the two.
        """
        (self.preview_requested if preview else self.open_requested).emit(path)

    def __on_read(self, uid: str, name: str, path: Path, preview: bool, record: LoadedRecord) -> None:
        """Open the file a bookmark names, if it is the record's (GUI thread).

        :param uid: the record's id.
        :param name: what the bookmark reads.
        :param path: the file.
        :param preview: whether it is for the preview.
        :param record: what was read from it.
        """
        document = record.document
        if document.load_failed:
            is_missing = any(reason.kind == LockReasonKind.MISSING for reason in document.lock_reasons)
            self.__refuse(name, f"{path} is not there." if is_missing else f"{path} cannot be read.")
        elif document.id != uid:
            self.__refuse(name, f"{path} is another record's now.")
        else:
            self.__emit(path, preview)

    def __refuse(self, name: str, why: str) -> None:
        """Say a bookmark opened nothing.

        :param name: what the bookmark reads.
        :param why: the reason, a sentence.
        """
        LOG.warning("The bookmark %s was not opened. %s", name, why)
        self.refused.emit(f"Failed to open the bookmark {name}. {why}")
