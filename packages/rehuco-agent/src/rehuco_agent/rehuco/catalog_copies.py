"""Telling a copied ``.rehuco`` from a moved one, and giving the copy an id of its own (#730,
[[data-model#local-file-trio]]).

The cache and the remembered browsers are named by the rehuco id, so a ``.rehuco`` copied to make another catalog would
share its original's both: opening one then the other drops and rescans each other's roots. Nothing in the file says
which it is, so each open remembers the path its id came from, in the catalog's state
(:attr:`~rehuco_agent.settings.catalog_state_store.CatalogState.rehuco_path`).
"""

import logging
import os
from collections.abc import Callable
from pathlib import Path
from typing import Final

from rehuco_core import (
    RecordLockedError,
    RehucoChangedError,
    RehucoFile,
    RehucoFileError,
    RehurootChangedError,
    path_key,
)

from ..bookmarks.bookmarks_store import copy_bookmarks
from ..settings.catalog_state_store import CatalogStateStore
from ..settings.document_session_settings import SessionKey, copy_session
from ..settings.identity_settings import shared_identity_settings

LOG: Final = logging.getLogger(__name__)


class CatalogCopies:
    """What opening a ``.rehuco`` makes of the path its id was last opened from.

    :param store: where each catalog's state, and in it that path, is kept.
    """

    def __init__(self, store: CatalogStateStore) -> None:
        self.__store: Final = store

    def original_of(self, file: RehucoFile) -> Path | None:
        """The file ``file`` is a copy of, as an open of it finds out.

        **A move or a rename is followed quietly**: when the remembered file is gone, cannot be read, or holds another
        id now, the id was moved to ``file``, and its path is remembered as ``file``'s. A copy is the remembered file
        still being there with this id; nothing is remembered then, so a copy left as it is is asked about again.

        **One file reached by two spellings is no copy of itself**: a share by its drive letter and by its UNC path, a
        long path by its short name, a hard link.

        :param file: the file just opened; one never saved, or newer than this build (read-only, whose id cannot be
            changed), is no copy.
        :returns: the original's path; ``None`` when ``file`` is not a copy.
        """
        path = file.path
        if path is None or file.lock_reason is not None:
            return None
        remembered = self.__store.load(file.rehuco_id).rehuco_path
        if remembered is None or self.__same_file(remembered, path):
            if remembered != path:
                self.__store.remember_path(file.rehuco_id, path)
            return None
        if self.__holds_id(remembered, file):
            return remembered
        self.__store.remember_path(file.rehuco_id, path)
        return None

    def remember(self, file: RehucoFile) -> None:
        """Remember that ``file``'s id was opened from its path, as a file just created is.

        :param file: a saved file.
        """
        if file.path is not None:
            self.__store.remember_path(file.rehuco_id, file.path)

    def offer_split(self, file: RehucoFile, ask: Callable[[Path, Path], bool] | None) -> str:
        """Offer ``file`` an id of its own if it is a copy of another ``.rehuco``, and give it one if that is accepted.

        :param file: the file just read.
        :param ask: asked with the file and its original whether to split; ``None`` never asks.
        :returns: why the new id could not be saved; ``""`` otherwise, also when the offer was declined or none was
            made.
        """
        original = self.original_of(file)
        if original is None or ask is None or file.path is None or not ask(file.path, original):
            return ""
        try:
            self.split_copy(file)
        except (RehucoChangedError, RehurootChangedError, RecordLockedError, OSError, ValueError) as error:
            return f"Could not give {file.path} an id of its own: {error}"
        return ""

    def split_copy(self, file: RehucoFile) -> None:
        """Give a copy an id of its own: the new id is saved into it, under its lock and refusing another machine's
        change as any save does, and then the original's browsers, Roots row, and the current user's bookmarks (#780)
        and open documents (#798) become the copy's, its cache starting empty. What the original has is left as it was.

        :param file: the copy, as :meth:`original_of` found it.
        :raises ValueError: the file is read-only.
        :raises RecordLockedError: someone else held its lock for longer than a save waits.
        :raises RehurootChangedError: a root file changed on disk since it was read.
        :raises RehucoChangedError: the file changed on disk since it was read.
        :raises OSError: the file could not be written.
        """
        original = file.rehuco_id
        file.split_copy()
        file.save()
        self.__store.copy_state(original, file.rehuco_id)
        copy_bookmarks(original, file.rehuco_id)
        username = shared_identity_settings().current_username
        copy_session(SessionKey(original, username), SessionKey(file.rehuco_id, username))
        self.remember(file)

    @staticmethod
    def __same_file(remembered: Path, path: Path) -> bool:
        """Whether two paths are one file: spelled alike but for case, or found to be the same file on disk.

        :param remembered: the file the id was last opened from.
        :param path: the file just opened, which is there.
        :returns: ``True`` when they are; ``False`` also when ``remembered`` is gone or cannot be reached.
        """
        if path_key(remembered) == path_key(path):
            return True
        try:
            return os.path.samefile(remembered, path)
        except OSError:
            return False

    @staticmethod
    def __holds_id(remembered: Path, file: RehucoFile) -> bool:
        """Whether ``remembered`` is still a ``.rehuco`` with ``file``'s id.

        :param remembered: the file the id was last opened from.
        :param file: the file just opened.
        :returns: ``True`` when it is; ``False`` when it is gone, cannot be read, or holds another id.
        """
        try:
            return RehucoFile.load(remembered).rehuco_id == file.rehuco_id
        except (OSError, RehucoFileError) as error:
            LOG.debug("The remembered catalog %s cannot be read, so %s is its move: %s", remembered, file.path, error)
            return False
