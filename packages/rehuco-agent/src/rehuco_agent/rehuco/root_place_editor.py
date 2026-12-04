"""Editing where a root is and where its root file is, in the Roots view's details pane (#717).

*Browse...* points a root this machine maps at another folder, which rewrites the root's location -- its identity, so
every machine and catalog listing the file hear of it -- and starts its cache over. *Map...* says where this machine
finds a root it does not map yet: this machine's mapping alone, no file written. *Save As...* moves the root's
``.rehuroot``. All three refuse with a message and change nothing.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Final

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QFileDialog, QMessageBox, QWidget
from rehuco_core import REHUROOT_SUFFIX, MappedRoot, RehucoRoot, path_key

from .root_catalog import RootCatalog
from .root_holds import RootHolds
from .roots_node import ShownRoot, root_title
from .roots_preview import RootsPreview

RECORDS_NAMED: Final = 5
"""How many open records a refusal names before it says how many more there are."""


class RootPlaceEditor(QObject):
    """Connects the details pane's Location and Root file buttons to the root that is current.

    :param catalog: the open catalog, whose file holds the roots.
    :param preview: the details pane holding the buttons.
    :param current_row: asked for the row the actions act on when it is a root row -- its place in the file -- else
        ``-1``.
    :param holds: what keeps a root where it is; ``None`` for a window with none.
    :param owner: the widget a refusal and a dialog are shown over; also this editor's parent.
    """

    def __init__(
        self,
        catalog: RootCatalog,
        preview: RootsPreview,
        current_row: Callable[[], int],
        holds: RootHolds | None,
        owner: QWidget,
    ) -> None:
        super().__init__(owner)
        self.__catalog: Final = catalog
        self.__current_row: Final = current_row
        self.__holds: Final = holds
        self.__owner: Final = owner
        preview.root_edit_pane.location_button.clicked.connect(self.__on_location)
        preview.root_edit_pane.root_file_button.clicked.connect(self.__on_root_file)

    def ask_folder(self, title: str, start: Path | None) -> Path | None:
        """Ask for a folder. The one modal behind Browse and Map, so a test replaces it per instance.

        :param title: the dialog's title.
        :param start: the folder it opens in, if any.
        :returns: the folder chosen; ``None`` when canceled.
        """
        folder = QFileDialog.getExistingDirectory(self.__owner, title, "" if start is None else str(start))
        return Path(folder) if folder else None

    def ask_root_file(self, start: Path) -> Path | None:
        """Ask where the root file goes. The one modal behind Save As, so a test replaces it per instance.

        :param start: the root file now, which the dialog opens at.
        :returns: the file chosen; ``None`` when canceled.
        """
        chosen, _ = QFileDialog.getSaveFileName(
            self.__owner, "Root File", str(start), f"Root files (*{REHUROOT_SUFFIX})"
        )
        return Path(chosen) if chosen else None

    def confirm_location(self, root: MappedRoot, folder: Path, cached: int) -> bool:
        """Ask whether to point a root at another folder, saying what changes. The one modal behind Browse, so a test
        replaces it per instance.

        :param root: the root.
        :param folder: the folder chosen.
        :param cached: how many cached resources go.
        :returns: whether to go ahead.
        """
        entries = "1 cached entry is" if cached == 1 else f"{cached} cached entries are"
        answer = QMessageBox.question(
            self.__owner,
            "Change Location",
            f'Point the root "{root_title(root)}" at {folder}?\n\n'
            "Its location changes for every machine and catalog that lists it; the other machines go on using "
            f"their own folder until they map it again. {entries} dropped from the cache, and the new folder is "
            "scanned.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def __root(self) -> tuple[int, RehucoRoot] | None:
        """The root the buttons act on.

        :returns: its row and the root; ``None`` when there is none.
        """
        file, row = self.__catalog.file, self.__current_row()
        if file is None or row < 0:
            return None
        return row, file.roots[row]

    def __on_location(self) -> None:
        """Map the root when this machine does not, point it at another folder when it does."""
        found = self.__root()
        if found is None:
            return
        row, root = found
        mapped = next((each for each in self.__catalog.mapped_roots() if each.root_id == root.root_id), None)
        if mapped is None:
            self.__map(root)
        elif self.__catalog.editable:
            self.__point(row, mapped)

    def __map(self, root: RehucoRoot) -> None:
        """Say which folder of this machine is the root; nothing in its files changes.

        :param root: the root, which this machine does not map.
        """
        folder = self.ask_folder(f'Map "{root_title(root)}"', None)
        if folder is not None and not self.__catalog.map_root(root.root_id, folder):
            QMessageBox.warning(self.__owner, "Map Root", self.__catalog.save_error)

    def __point(self, row: int, root: MappedRoot) -> None:
        """Point a mapped root at another folder, once nothing holds it and the owner has said yes.

        :param row: the root's place in the file.
        :param root: the root, with the folder it is at now.
        """
        if self.__refuse_if_held("Change Location", root, root.path):
            return
        folder = self.ask_folder(f'Point "{root_title(root)}" at', root.path)
        if folder is None or path_key(folder) == path_key(root.path):
            return
        if not self.confirm_location(root, folder, self.__catalog.resource_count(root)):
            return
        # the dialogs let the app run on: asked again, since a record may have been opened meanwhile
        if self.__refuse_if_held("Change Location", root, root.path):
            return
        if not self.__catalog.relocate_root(row, folder):
            QMessageBox.warning(self.__owner, "Change Location", self.__catalog.save_error)

    def __on_root_file(self) -> None:
        """Move the root's file where the owner says."""
        found = self.__root()
        if found is None or not self.__catalog.editable:
            return
        row, root = found
        current = root.file
        if current is None or self.__refuse_if_held("Move Root File", root, None):
            return
        chosen = self.ask_root_file(current)
        if chosen is None or path_key(chosen) == path_key(current):
            return
        if not self.__catalog.move_root_file(row, chosen):
            QMessageBox.warning(self.__owner, "Move Root File", self.__catalog.save_error)

    def __refuse_if_held(self, title: str, root: ShownRoot, folder: Path | None) -> bool:
        """Say so, in a warning, when a move names the root or -- for a change of folder -- a record under it is open.

        :param title: the warning's title.
        :param root: the root.
        :param folder: its folder when open records hold it; ``None`` for a change no open record cares about.
        :returns: whether it was refused.
        """
        holds = self.__holds
        if holds is None:
            return False
        name = root_title(root)
        move = holds.move_naming(root.root_id)
        if move is not None:
            QMessageBox.warning(
                self.__owner,
                title,
                f'"{move}" is on the Tasks list and names the root "{name}". Wait for it to finish, or clear its row, '
                "then try again.",
            )
            return True
        records = [] if folder is None else holds.open_records(folder)
        if records:
            named = ", ".join(records[:RECORDS_NAMED])
            more = len(records) - RECORDS_NAMED
            QMessageBox.warning(
                self.__owner,
                title,
                f'These records of the root "{name}" are open: {named}{f" and {more} more" if more > 0 else ""}. '
                "Close them, change the location, then open them again.",
            )
            return True
        return False
