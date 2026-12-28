"""Unsaved edits kept across a quit, or a switch to another catalog or user (#798), and the documents holding them
reopened with them (#497)."""

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Final

from borco_core import Presence
from PySide6.QtCore import QObject
from rehuco_core import LockReasonKind, SavePayload, record_differences
from rehuco_core.access import LoadedRecord, ResourceKey

from ..settings.persistent_settings import config_folder
from ..settings.state_file import decode_bytes, encode_bytes, read_state_file, write_state_file
from ..startup_presence import StartupPresence
from .document_widget import DocumentWidget
from .documents_dock import DocumentsDock
from .record_reader import RecordReader

LOG: Final = logging.getLogger(__name__)

UNSAVED_CHANGES_FILENAME: Final = "unsaved-changes.json"
"""What the kept edits are called, in the app's own config folder."""

UNSAVED_CHANGES_VERSION: Final = 1
"""The shape of the file this build reads and writes."""

ANY_SESSION: Final = ""
"""The session of an entry that names none, as 0.5.2 wrote them: whichever is opened first (#798)."""


@dataclass(frozen=True, slots=True)
class UnsavedEntry:
    """One document's kept edits.

    :param payload: the edits, as a save would write them (:meth:`~.rehu_document_model.RehuDocumentModel.snapshot`).
    :param layout: the document's own dock layout, so it comes back laid out as it was.
    """

    payload: SavePayload
    layout: bytes


class UnsavedChanges(QObject):
    """Keeps the open documents' unsaved edits when the app quits, and reopens them on the next start.

    **Edits belong to the session their document was open in** (#798): a catalog's and user's, named by its file. They
    are kept too when another session takes its place, reopen with their own, and are still there after a run that
    never opened it, whether or not that run kept any.

    **Nothing is dropped for being gone**: an entry whose file or folder is not there -- its device having answered --
    reopens all the same, with its edits and the document's *gone* banner, and the decision is the user's. One whose
    device does not answer at start is kept for the next, and so is never lost because a server was off.

    **Edits being made now are never replaced by kept ones** (#798): a document open with unsaved edits when its
    session is opened keeps them, and the kept ones are dropped, which the log says.

    :param dock: the Documents dock the documents reopen in.
    :param reader: what a reopened document's file is read through, off the GUI thread (#564).
    :param path: the file; ``unsaved-changes.json`` in the config folder unless a test says otherwise.
    :param parent: optional Qt parent.
    """

    def __init__(
        self, dock: DocumentsDock, reader: RecordReader, path: Path | None = None, parent: QObject | None = None
    ) -> None:
        super().__init__(parent)
        self.__dock: Final = dock
        self.__reader: Final = reader
        self.__path: Final = path if path is not None else config_folder() / UNSAVED_CHANGES_FILENAME
        self.__waiting: Final[dict[Path, UnsavedEntry]] = {}
        """The open session's entries not reopened yet, their folder not heard from or their file still being read, by
        record."""
        self.__session = ANY_SESSION
        """The open session's name, which its entries are kept under."""
        self.__others: dict[str, list[UnsavedEntry]] | None = None
        """The other sessions' entries, by session; ``None`` until the file has been read."""
        self.__presences: Final[list[StartupPresence]] = []
        """What the open session's entries' folders were asked through."""

    def reopen(self, session: str) -> None:
        """Reopen every document kept for a session with its edits: at once on a local drive, as its device answers
        otherwise. Entries that name no session, as 0.5.2 kept them, go to the first one opened. An entry of the session
        open until now that is not reopened yet becomes this one's; :meth:`leave` it first to have it stay behind.

        :param session: the session's name.
        """
        others = self.__other_sessions()
        self.__session = session
        entries = [*others.pop(session, []), *others.pop(ANY_SESSION, [])]
        if not entries:
            return
        for entry in entries:
            self.__waiting[entry.payload.path] = entry  # pylint: disable=unsupported-assignment-operation
        presence = StartupPresence([entry.payload.path.parent for entry in entries], self)
        self.__presences.append(presence)
        for folder, verdict in presence.local_paths.items():
            self.__arrived(folder, verdict)
        presence.answered.connect(self.__arrived)
        presence.start()

    def stop(self) -> None:
        """Deliver no more answers, before the window goes or another session takes this one's place."""
        for presence in self.__presences:
            presence.stop()

    def leave(self, widgets: Iterable[DocumentWidget]) -> None:
        """Set the open session's edits aside, before its documents close for another's (#798): the dirty ones' among
        ``widgets``, and those not reopened yet.

        :param widgets: the open documents whose edits are kept; none when the user was asked about them instead.
        """
        entries = self.__collect(widgets)
        self.stop()
        for presence in self.__presences:
            presence.deleteLater()
        self.__presences.clear()
        self.__waiting.clear()
        if entries:
            self.__other_sessions()[self.__session] = entries
        self.__write([])

    def keep(self, widgets: Iterable[DocumentWidget]) -> None:
        """Write down the edits of every dirty document among ``widgets``, with those not reopened yet this run.

        :param widgets: the open documents.
        """
        self.__write(self.__collect(widgets))

    def __collect(self, widgets: Iterable[DocumentWidget]) -> list[UnsavedEntry]:
        """The edits of every dirty document among ``widgets``, behind those not reopened yet.

        :param widgets: the open documents.
        :returns: the entries.
        """
        entries = list(self.__waiting.values())
        kept = {entry.payload.path for entry in entries}
        for widget in widgets:
            model = widget.model
            if not model.dirty or model.path is None or model.path in kept:
                continue
            try:
                payload = model.snapshot()
            except ValueError as error:
                LOG.warning("The unsaved edits of %s cannot be kept: %s", model.path, error)
                continue
            entries.append(UnsavedEntry(payload, widget.save_state()))
            kept.add(model.path)
        return entries

    def forget(self) -> None:
        """Keep nothing of the open session: quitting asked about its edits instead. The other sessions' stay."""
        self.__write([])

    def __arrived(self, folder: Path, presence: Presence) -> None:
        """Reopen the kept documents in a folder that answered.

        :param folder: the folder.
        :param presence: whether it is there; an offline one keeps its entries for the next start.
        """
        if presence is Presence.OFFLINE:
            return
        for path, entry in list(self.__waiting.items()):
            if path.parent != folder:
                continue
            if presence is Presence.GONE:
                self.__on_read(entry, None)
            else:
                # read once, off the GUI thread: what the edits are compared with is also what the document is built
                # from
                self.__reader.read(ResourceKey(path), partial(self.__on_read, entry))

    def __on_read(self, entry: UnsavedEntry, record: LoadedRecord | None) -> None:
        """Reopen a kept document whose file was read, unless its session was left meanwhile, or it was reopened.

        :param entry: the kept edits.
        :param record: as :meth:`__open` takes it.
        """
        path = entry.payload.path
        if self.__waiting.get(path) is not entry:
            return
        del self.__waiting[path]  # pylint: disable=unsupported-delete-operation
        self.__open(entry, record)
        if not self.__waiting:
            self.__write([])

    def __open(self, entry: UnsavedEntry, record: LoadedRecord | None) -> None:
        """Reopen one kept document with its edits.

        :param entry: the kept edits.
        :param record: the record's file as just read -- a locked stub when it could not be -- or ``None`` when its
            folder is gone.
        """
        payload = entry.payload
        if any(model.path == payload.path and model.dirty for model in self.__dock.open_document_models()):
            LOG.warning("%s is open with newer unsaved edits: those it was left with were dropped", payload.path)
            return
        key = ResourceKey(payload.path)
        folder_gone = record is None
        file_there = record is not None and not any(
            reason.kind == LockReasonKind.MISSING for reason in record.lock_reasons
        )
        widget = self.__dock.open_document(
            key, state=entry.layout, new=payload.first_save and not file_there, record=record
        )
        current = record if record is not None and record.version is not None else None
        model = widget.model
        if current is not None and not record_differences(
            payload.base_payload or {}, payload.payload, current.document.payload_to_write(), payload.username
        ):
            # the file already holds these edits -- a save of them that was pending landed before this reopen
            LOG.info("%s already holds the edits it was left with", payload.path)
            return
        model.adopt_unsaved(payload, current)
        if folder_gone:
            model.gone = f"The resource's folder is gone: {payload.path.parent}"
        elif payload.base is not None and not file_there:
            model.gone = f"The file is gone: {payload.path}"
        LOG.info("Reopened %s with the edits it was left with", payload.path)

    def __other_sessions(self) -> dict[str, list[UnsavedEntry]]:
        """The entries of the sessions not open, read from the file the first time.

        :returns: them, by session.
        """
        if self.__others is None:
            self.__others = self.__read()
        return self.__others

    def __read(self) -> dict[str, list[UnsavedEntry]]:
        """Read the kept edits; an entry this build cannot read is logged and dropped.

        :returns: the entries, by session.
        """
        values = read_state_file(self.__path, UNSAVED_CHANGES_VERSION)
        documents = [] if values is None else values.get("documents")
        entries: dict[str, list[UnsavedEntry]] = {}
        for item in documents if isinstance(documents, list) else []:
            try:
                payload = SavePayload.from_json(item.get("payload") if isinstance(item, dict) else None)
            except ValueError as error:
                LOG.warning("Kept unsaved edits could not be read and were dropped: %s", error)
                continue
            session = item.get("session")
            entry = UnsavedEntry(payload, decode_bytes(item.get("layout")))
            entries.setdefault(session if isinstance(session, str) else ANY_SESSION, []).append(entry)
        return entries

    def __write(self, entries: list[UnsavedEntry]) -> None:
        """Write the kept edits whole, the other sessions' with them.

        :param entries: what to keep of the open session.
        """
        kept = [(session, entry) for session, others in self.__other_sessions().items() for entry in others]
        kept += [(self.__session, entry) for entry in entries]
        write_state_file(
            self.__path,
            UNSAVED_CHANGES_VERSION,
            {
                "documents": [
                    {"session": session, "payload": entry.payload.to_json(), "layout": encode_bytes(entry.layout)}
                    for session, entry in kept
                ]
            },
        )
