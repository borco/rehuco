"""Naming a root's temporary folder in the Roots view's details pane (#739, [[mounts-and-storage#rehuroot]]).

The folder is renamed only while it is empty, and whether it is is asked of the disk, which may be a share that does not
answer: each look and each rename runs on a daemon thread of its own and answers through
:class:`~rehuco_agent.pool_relay.PoolRelay`.
"""

import logging
import threading
from collections.abc import Callable
from typing import Final
from uuid import UUID

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QMessageBox, QWidget
from rehuco_core import (
    MappedRoot,
    RehurootChangedError,
    RehurootFile,
    RenameCoordinator,
    TemporaryFolderState,
    rename_temporary_folder,
    temporary_folder_problem,
    temporary_folder_state,
)

from ..pool_relay import PoolRelay
from .root_catalog import RootCatalog
from .roots_node import ShownRoot
from .roots_preview import LOOKING_REASON, RootsPreview

LOG: Final = logging.getLogger(__name__)

LOOK_INTERVAL_MS: Final = 3000
"""How often the folder of the root in its editors is looked at again, in milliseconds: no listing says when a move's
copy left it, and a look reads one entry."""

RENAMING_REASON: Final = "The folder is being renamed..."
"""Why the name cannot be edited while a rename of it is out."""

IN_USE_REASON: Final = (
    "The folder is not empty: it holds a copy in transit, or something put there by hand. It can be renamed once it is "
    "empty."
)
"""Why the name of a folder holding something cannot be edited."""

UNMAPPED_REASON: Final = "This root is not mapped on this machine, so whether its folder is empty cannot be seen."
"""Why the name cannot be edited for a root with no folder here."""

AWAY_REASON: Final = "The root cannot be read now, so whether its folder is empty cannot be seen."
"""Why the name cannot be edited while the root does not answer."""


class RootTemporaryFolders(QObject):  # pylint: disable=too-many-instance-attributes
    """Says whether the root in its editors may have its temporary folder renamed, and renames it.

    :param catalog: the open catalog, which takes a root's file as a rename wrote it.
    :param preview: the details pane whose field the name is edited in.
    :param coordinator: the rename barrier a rename runs inside, the app's one.
    :param owner: the widget a refusal is shown over; also this object's parent.
    """

    def __init__(
        self, catalog: RootCatalog, preview: RootsPreview, coordinator: RenameCoordinator, owner: QWidget
    ) -> None:
        super().__init__(owner)
        self.__catalog: Final = catalog
        self.__preview: Final = preview
        self.__coordinator: Final = coordinator
        self.__owner: Final = owner
        self.__shown: MappedRoot | None = None
        """The mapped root in its editors, whose folder is looked at; ``None`` for none."""
        self.__reason = LOOKING_REASON
        """Why the name of :attr:`__shown`'s folder cannot be edited, as its last look said; empty when it can."""
        self.__looking: Final[set[tuple[UUID, str]]] = set()
        """The roots and names a look is out for, so one that does not answer is never asked a second time."""
        self.__renaming: Final[set[UUID]] = set()
        """The roots a rename is out for."""
        self.__timer: Final = QTimer(self)
        self.__timer.setInterval(LOOK_INTERVAL_MS)
        self.__timer.timeout.connect(self.__on_timeout)
        preview.root_edited.connect(self.__on_root_edited)

    def __on_root_edited(self, root: ShownRoot | None) -> None:
        """Follow the root the pane shows in its editors, and look at its folder.

        :param root: the root; ``None`` when none is in its editors.
        """
        if not isinstance(root, MappedRoot):
            self.__shown = None
            self.__timer.stop()
            self.__preview.set_temporary_folder_note(UNMAPPED_REASON)
            return
        shown = self.__shown
        if shown is None or (shown.root_id, shown.temporary_path) != (root.root_id, root.temporary_path):
            self.__reason = LOOKING_REASON
        self.__shown = root
        self.__timer.start()
        self.__show_reason()
        self.__look(root)

    def __show_reason(self) -> None:
        """Tell the pane why the name shown cannot be edited, or that it can. **A name being typed is left to be
        finished**, whatever a look said meanwhile: the rename looks again, and says why it is refused."""
        shown, edit = self.__shown, self.__preview.root_temporary_folder_edit
        if shown is None:
            return
        if shown.root_id in self.__renaming:
            self.__preview.set_temporary_folder_note(RENAMING_REASON)
        elif not (edit.hasFocus() and edit.text().strip() != shown.temporary_folder):
            self.__preview.set_temporary_folder_note(self.__reason)

    def __on_timeout(self) -> None:
        """Look again at the folder of the root in its editors, while they are on screen."""
        if self.__shown is not None and self.__preview.root_edit_pane.isVisible():
            self.__look(self.__shown)

    def __look(self, root: MappedRoot) -> None:
        """Look at a root's temporary folder, unless a look at it is still out.

        :param root: the root.
        """
        asked = (root.root_id, root.temporary_folder)
        if asked in self.__looking:
            return
        self.__looking.add(asked)
        arguments = (PoolRelay.instance(), self, self.__on_looked, root)
        threading.Thread(
            target=RootTemporaryFolders.__read, args=arguments, name="temporary-folder-look", daemon=True
        ).start()

    @staticmethod
    def __read(relay: PoolRelay, owner: QObject, answer: Callable[..., None], root: MappedRoot) -> None:
        """Look at the folder, on a thread of its own.

        :param relay: the application's relay.
        :param owner: who the answer is for.
        :param answer: takes the root and the reason its folder cannot be renamed.
        :param root: the root.
        """
        try:
            state = temporary_folder_state(root.path, root.temporary_folder)
            reason = IN_USE_REASON if state is TemporaryFolderState.IN_USE else ""
        except (OSError, ValueError) as error:
            LOG.debug("Could not look at %s: %s", root.temporary_path, error)
            reason = AWAY_REASON
        relay.post(owner, answer, root, reason)

    def __on_looked(self, root: MappedRoot, reason: str) -> None:
        """Take a look's answer, unless another root or name is shown by now (GUI thread).

        :param root: the root looked at.
        :param reason: why its folder cannot be renamed; empty when it can.
        """
        self.__looking.discard((root.root_id, root.temporary_folder))
        shown = self.__shown
        if shown is None or (shown.root_id, shown.temporary_path) != (root.root_id, root.temporary_path):
            return
        self.__reason = reason
        self.__show_reason()

    def rename(self, root_id: UUID, typed: str) -> None:
        """Give the temporary folder of a root the name typed for it: the folder, when there is one, and the root's
        file, or neither. Nothing typed, or the name it has, puts the field back.

        :param root_id: the root, mapped here.
        :param typed: what the field says.
        """
        root = next((each for each in self.__catalog.mapped_roots() if each.root_id == root_id), None)
        if root is None or root.file is None or root_id in self.__renaming:
            return
        name = typed.strip()
        if not name or name == root.temporary_folder:
            self.__fill(root_id, root.temporary_folder)
            return
        problem = temporary_folder_problem(name)
        if problem:
            self.__refuse(root, problem)
            return
        self.__renaming.add(root_id)
        self.__fill(root_id, name)
        self.__show_reason()
        arguments = (PoolRelay.instance(), self, self.__on_renamed, root, name, self.__coordinator)
        threading.Thread(
            target=RootTemporaryFolders.__write, args=arguments, name="temporary-folder-rename", daemon=True
        ).start()

    # what a thread of its own is handed: nothing of this object but the method its answer is delivered to
    @staticmethod
    def __write(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        relay: PoolRelay,
        owner: QObject,
        answer: Callable[..., None],
        root: MappedRoot,
        name: str,
        coordinator: RenameCoordinator,
    ) -> None:
        """Rename the folder, on a thread of its own; a refusal because the file was written elsewhere answers the file
        as it is now too.

        :param relay: the application's relay.
        :param owner: who the answer is for.
        :param answer: takes the root, the root's file to show, if any, and why it was refused.
        :param root: the root.
        :param name: the new name.
        :param coordinator: the rename barrier.
        """
        if root.file is None:  # pragma: no cover  (``rename`` asks nothing for a root with no file)
            return
        written: RehurootFile | None = None
        refused = ""
        try:
            written = rename_temporary_folder(
                root.file, root.root_id, root.path, root.temporary_folder, name, coordinator
            )
        except (OSError, ValueError, RehurootChangedError) as error:
            refused = str(error)
            if isinstance(error, RehurootChangedError):
                try:
                    written = RehurootFile.load(root.file)
                except (OSError, ValueError) as unread:
                    LOG.warning("Could not read %s again: %s", root.file, unread)
        relay.post(owner, answer, root, written, refused)

    def __on_renamed(self, root: MappedRoot, written: RehurootFile | None, refused: str) -> None:
        """Show what a rename did, whichever root is shown by now (GUI thread).

        :param root: the root.
        :param written: its file as it is now, when it changed.
        :param refused: why the folder was not renamed; empty once it was.
        """
        self.__renaming.discard(root.root_id)
        if written is not None:
            self.__catalog.adopt_root_file(written)
        self.__show_reason()
        if refused:
            self.__refuse(root, refused)

    def __fill(self, root_id: UUID, name: str) -> None:
        """Put a name in the field, unless another root is in it by now.

        :param root_id: the root the name is of.
        :param name: the name.
        """
        if self.__shown is not None and self.__shown.root_id == root_id:
            self.__preview.root_temporary_folder_edit.setText(name)

    def __refuse(self, root: MappedRoot, reason: str) -> None:
        """Say why a name was refused, and put the name in use back in the field.

        :param root: the root it was typed for.
        :param reason: the sentence.
        """
        if self.__shown is not None:
            # as the catalog has it now: another machine may have named the folder meanwhile
            self.__fill(root.root_id, self.__shown.temporary_folder)
        QMessageBox.warning(self.__owner, "Edit Root", reason)
