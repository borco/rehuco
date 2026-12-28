"""Which catalog's and user's documents are open, and the switch to another's (#798, [[plugins#session-restore]])."""

import logging
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QWidget
from rehuco_core import RehucoFile

from ..remembered_paths import RememberedPaths
from ..settings.document_session_settings import (
    DocumentSessionSettings,
    SessionKey,
    copy_session,
    is_shared_session_taken,
    set_shared_session_taken,
    shared_session_path,
)
from ..settings.persistent_settings import persistent_settings
from ..settings.session_restore_settings import SessionRestoreSettings
from .confirm_and_save_dirty import confirm_and_save_dirty
from .document_widget import DocumentWidget
from .documents_dock import DocumentsDock
from .pending_saves import PendingSaves
from .unsaved_changes import UnsavedChanges

LOG: Final = logging.getLogger(__name__)

PLAYBACK_WRITE_TIMEOUT: Final = 2.0
"""How long closing the open documents, at a quit or for another session's, waits, in seconds, for the progress a
stopped video recorded to be written (#317): as long as a write inside the rename barrier may wait for holders, so a
share gone silent cannot hold it up."""


def load_first_session(session: DocumentSessionSettings, key: SessionKey) -> None:
    """Load the session a start opens with: ``key``'s, or the one 0.5.2 kept for every catalog and user when none has
    been saved since, which so becomes ``key``'s.

    :param session: what to load it into.
    :param key: whose documents the start opens.
    """
    taken = is_shared_session_taken(persistent_settings())
    session.load(key.path if taken else shared_session_path())


@dataclass(frozen=True, slots=True)
class DocumentSessionsHost:
    """What the sessions are kept and switched over.

    :param window: the window a question is shown over.
    :param dock: where the documents are open.
    :param session: the open session, as last loaded or captured.
    :param remembered: what judges a session's documents, over the same session.
    :param unsaved: what keeps unsaved edits.
    :param pending_saves: the window's save jobs.
    :param reveal: shows the Documents dock.
    """

    window: QWidget
    dock: DocumentsDock
    session: DocumentSessionSettings
    remembered: RememberedPaths
    unsaved: UnsavedChanges
    pending_saves: PendingSaves
    reveal: Callable[[], object]


class DocumentSessions(QObject):
    """Keeps the open documents apart for each catalog and user.

    **Another catalog or another user closes the open documents and opens its own**, once the unsaved ones were asked
    about as quitting asks (:meth:`may_switch`, :meth:`may_change_user`), or kept, when the Session page says so.

    **Documents opened with no catalog open join the next one opened**: they stay, beside its own, and are saved with
    them from then on. So do those of a catalog that closed by itself or could not be reopened at the start.

    :param host: what it works over.
    :param key: whose session is loaded in ``host.session``.
    :param parent: optional Qt parent.
    """

    def __init__(self, host: DocumentSessionsHost, key: SessionKey, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.__host: Final = host
        self.__key = key
        self.__joined = False
        """Whether the documents opened with no catalog have joined the open one's since the last save."""
        self.__asking = False
        self.__refused = False
        self.__copy: Path | None = None
        """The copy of the open catalog about to be opened, which starts with the open documents."""

    @property
    def key(self) -> SessionKey:
        """Whose documents are open."""
        return self.__key

    # region the questions

    def may_switch(self, file: RehucoFile) -> bool:
        """Whether a catalog may be opened, asking first about the unsaved documents it would close.

        :param file: the catalog.
        :returns: ``False`` when the user canceled, or is being asked already.
        """
        if self.__key.catalog_id in (None, file.rehuco_id):
            return True
        self.__refused = not self.may_change_user()
        return not self.__refused

    def may_change_user(self) -> bool:
        """Whether the open documents may be closed for another user's, asking first about the unsaved ones.

        :returns: ``False`` when the user canceled, or is being asked already.
        """
        if self.__asking:
            return False
        if self.__keeps_unsaved():
            return True
        dirty = [model for model in self.__host.dock.open_document_models() if model.dirty]
        self.__asking = True
        try:
            return confirm_and_save_dirty(self.__host.window, dirty, self.__host.pending_saves)
        finally:
            self.__asking = False

    def take_refusal(self) -> bool:
        """Whether the catalog just asked for was not opened because the user canceled, which is no failure to report.

        :returns: the answer, given once.
        """
        refused, self.__refused = self.__refused, False
        return refused

    @staticmethod
    def __keeps_unsaved() -> bool:
        """Whether unsaved edits are kept rather than asked about, as the Session page says."""
        settings = SessionRestoreSettings()
        settings.load(persistent_settings())
        return settings.keep_unsaved_changes

    # endregion

    # region the switch

    def expect_copy(self, copy: Path) -> None:
        """Have a copy of the open catalog start with the documents open as it is opened, rather than with those last
        saved.

        :param copy: the copy, given an id of its own (#730).
        """
        self.__copy = copy

    def on_catalog_opened(self, file: RehucoFile) -> None:
        """Show the documents of a catalog just opened. The one whose documents are open changes nothing.

        :param file: the catalog.
        """
        is_copy, self.__copy = file.path is not None and file.path == self.__copy, None
        key = SessionKey(file.rehuco_id, self.__key.username)
        if self.__key.catalog_id is None:
            self.__join(key)
        elif key != self.__key:
            self.__switch(key, reveal=True, is_copy=is_copy)

    def on_catalog_lost(self) -> None:
        """Leave the documents open with no catalog: theirs closed by itself, or could not be reopened. Their unsaved
        edits go with them, those not reopened yet included."""
        if self.__key.catalog_id is None:
            return
        self.__key = SessionKey(None, self.__key.username)
        self.__joined = False
        self.__host.unsaved.reopen(self.__key.path.name)

    def on_username_changed(self, username: str) -> None:
        """Show another user's documents. The Documents dock is not brought to the front, where it would cover the
        settings page the name was changed on.

        :param username: the user now current.
        """
        self.__switch(SessionKey(self.__key.catalog_id, username), reveal=False)

    def __switch(self, key: SessionKey, *, reveal: bool, is_copy: bool = False) -> None:
        """Close the open documents, remembered as at a quit, and open another session's.

        :param key: whose.
        :param reveal: whether to show the Documents dock.
        :param is_copy: whether it is to start as a copy of the session just closed.
        """
        host = self.__host
        LOG.info("Session: %s closes for %s", self.__key.path.name, key.path.name)
        # captured before the players stop, as at a quit (#576)
        self.capture()
        self.save()
        host.dock.stop_playback(PLAYBACK_WRITE_TIMEOUT)
        host.unsaved.leave(host.dock.open_document_widgets() if self.__keeps_unsaved() else ())
        host.remembered.leave_session()
        host.dock.close_unasked()
        if is_copy:
            copy_session(self.__key, key)
        self.__key = key
        host.session.load(key.path)
        self.__restore(reveal=reveal)
        host.unsaved.reopen(key.path.name)

    def __join(self, key: SessionKey) -> None:
        """Open a catalog's documents beside those opened with none, which are its own from now on.

        :param key: the catalog's session.
        """
        host = self.__host
        own = OrderedDict(host.session.items)
        front = host.dock.focused_document_widget()
        host.session.load(key.path)
        if front is not None:
            host.session.focused_path = None
        self.__key = key
        # their own file is emptied only once they are saved here, so nothing is lost by a crash in between
        self.__joined = True
        if self.__restore(reveal=True) and front is not None:
            host.dock.focus_document(front)
        host.session.remember_closed(own)
        host.unsaved.reopen(key.path.name)

    def __restore(self, *, reveal: bool) -> bool:
        """Open the documents of the session just loaded.

        :param reveal: whether to show the Documents dock.
        :returns: whether there were any.
        """
        host = self.__host
        now, held = host.remembered.follow_session()
        LOG.info("Session: %d documents of %s opened", len(now), self.__key.path.name)
        if not now:
            return False
        if reveal:
            host.reveal()
        host.dock.restore_session(host.session, now, held)
        return True

    # endregion

    # region remembering

    def save(self) -> None:
        """Write the open session as last captured, and never read 0.5.2's again: what it held is in this one."""
        self.__host.session.save(self.__key.path)
        if self.__joined:
            self.__joined = False
            DocumentSessionSettings().save(SessionKey(None, self.__key.username).path)
        set_shared_session_taken(persistent_settings())

    def capture(self) -> None:
        """Snapshot every open document's dock layout, maximized view and focus, and the open-file set -- before the
        players are stopped, which is what puts a maximized one back and lets go of its video (#576).

        Currently open documents always count as the most-recently-used ones (moved to the end of
        the LRU order); everything else keeps its prior state but is marked closed. A brand-new
        document not yet written to its path (``saved_on_disk`` false) is skipped -- there is nothing
        on disk to restore, and reopening it via the load path would materialize a locked ``MISSING``
        stub for a file that never existed, resurrecting edits the user discarded (#175, #147). The preview (#39) is
        an entry of its own, so it stays out of the list ``Open recents`` is not.
        """
        dock, session = self.__host.dock, self.__host.session
        preview = dock.preview_document_widget()
        open_widgets = {
            widget.model.path: widget
            for widget in dock.open_document_widgets()
            if widget is not preview and widget.model.path is not None and widget.model.saved_on_disk
        }

        for path in open_widgets:
            session.items.pop(path, None)
        for item in session.items.values():
            item.open = False
        for path, widget in open_widgets.items():
            session.items[path] = self.__captured_item(widget)  # pylint: disable=unsupported-assignment-operation
        preview_focused = preview is not None and dock.focused_document_widget() is preview
        session.focused_path = None if preview_focused else dock.focused_document_path()
        # a document whose device never answered is among them: it has its dock, locked, in its place (#698)
        session.docks_layout = dock.save_state()
        session.maximized_dock = dock.maximized_dock_name
        self.__capture_preview(preview)

    def __capture_preview(self, preview: DocumentWidget | None) -> None:
        """Snapshot the preview as the session's entry of it.

        :param preview: the preview's widget, or ``None`` with no preview.
        """
        if preview is None or preview.model.path is None or not preview.model.saved_on_disk:
            self.__host.session.preview = None
            return
        name = self.__host.dock.preview_dock_name()
        self.__host.session.preview = DocumentSessionSettings.Preview(
            preview.model.path, name, self.__captured_item(preview)
        )

    @staticmethod
    def __captured_item(widget: DocumentWidget) -> DocumentSessionSettings.Item:
        """An open document's session entry. What it has maximized is put back first, for the docks to be captured as
        they are under it (owner).

        :param widget: the document's widget.
        :returns: its entry.
        """
        maximized = widget.capture_maximized()
        return DocumentSessionSettings.Item(open=True, state=widget.save_state(), maximized=maximized)

    # endregion
