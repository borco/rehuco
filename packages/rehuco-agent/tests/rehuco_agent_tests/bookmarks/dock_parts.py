"""The Bookmarks dock over a store in memory, and the parts of it the dock's tests drive."""

import json
from typing import Any, cast
from unittest.mock import Mock

from borco_pyside.widgets import HeaderSectionsMenu
from PySide6.QtCore import QModelIndex, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QLabel, QLineEdit, QSplitter, QStackedWidget, QTreeView
from pytest import fixture
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.bookmarks.bookmark_opener import BookmarkOpener
from rehuco_agent.bookmarks.bookmark_records import BookmarkRecords
from rehuco_agent.bookmarks.bookmarks_dock import BookmarksDock
from rehuco_agent.bookmarks.bookmarks_store import BookmarksStore
from rehuco_agent.settings.identity_settings import shared_identity_settings
from rehuco_agent.settings.root_catalog_settings import RootCatalogSettings
from rehuco_core import RehucoFile

from rehuco_agent_tests.bookmarks_isolation import user_bookmarks_path
from rehuco_agent_tests.conftest import MemoryStateFiles
from rehuco_agent_tests.delete_at_teardown import DeleteAtTeardown

from .fake_catalog import FakeCatalog, catalog_row
from .trees import SEPARATOR, bookmark, folder, values

WAIT_MS = 2000


class DockParts:  # pylint: disable=too-many-instance-attributes
    """A dock with its catalog open, and what a test reads and does in it.

    :param dock: the dock.
    :param store: its bookmarks.
    :param catalog: the catalog its records are looked up in.
    :param open_bookmark: the opener's ``open``, replaced.
    :param file: the open catalog's file.
    """

    def __init__(
        self, dock: BookmarksDock, store: BookmarksStore, catalog: FakeCatalog, open_bookmark: Mock, file: RehucoFile
    ) -> None:
        self.dock = dock
        self.store = store
        self.catalog = catalog
        self.open_bookmark = open_bookmark
        self.file = file
        self.folders_view = self.part(QTreeView, "folders_view")
        self.items_view = self.part(QTreeView, "items_view")
        self.splitter = self.part(QSplitter, "splitter")
        self.name_edit = self.part(QLineEdit, "name_edit")
        self.folder_name_edit = self.part(QLineEdit, "folder_name_edit")

    def part[T](self, kind: type[T], name: str) -> T:
        """A widget of the dock.

        :param kind: its class.
        :param name: its object name.
        :returns: the widget.
        """
        found = self.dock.findChild(cast(Any, kind), name)
        assert found is not None
        return cast(T, found)

    @property
    def sections_menu(self) -> HeaderSectionsMenu:
        """The menu the list's columns are chosen from."""
        menu = self.items_view.header().findChild(HeaderSectionsMenu)
        assert menu is not None
        return menu

    @property
    def names(self) -> list[Any]:
        """What the list shows, by name; ``None`` for a separator."""
        root = self.items_view.rootIndex()
        model = self.items_view.model()
        return [model.index(row, 0, root).data() for row in range(model.rowCount(root))]

    @property
    def page(self) -> str:
        """The object name of the details pane's page."""
        return self.part(QStackedWidget, "details_stack").currentWidget().objectName()

    def item(self, row: int) -> QModelIndex:
        """A row of the list.

        :param row: which.
        :returns: its index.
        """
        return self.items_view.model().index(row, 0, self.items_view.rootIndex())

    def folder(self, *rows: int) -> QModelIndex:
        """A row of the folder tree.

        :param rows: the row at each level under the top one.
        :returns: its index.
        """
        index = self.folders_view.model().index(0, 0)
        for row in rows:
            index = self.folders_view.model().index(row, 0, index)
        return index

    def select(self, *rows: int) -> None:
        """Select rows of the list, the last one current.

        :param rows: which.
        """
        selection = self.items_view.selectionModel()
        selection.clear()
        flags = selection.SelectionFlag.Select | selection.SelectionFlag.Rows
        for row in rows:
            selection.setCurrentIndex(self.item(row), flags)

    def action(self, view: QTreeView, text: str) -> QAction:
        """A command of a view.

        :param view: the view.
        :param text: how the command's text starts, without its mnemonic.
        :returns: its action.
        """
        return next(action for action in view.actions() if action.text().replace("&", "").startswith(text))

    def label(self, name: str) -> str:
        """What a label of the dock reads.

        :param name: its object name.
        :returns: its text.
        """
        return self.part(QLabel, name).text()


@fixture(name="parts")
def fixture_parts(
    qtbot: QtBot, mocker: MockerFixture, delete_at_teardown: DeleteAtTeardown, state_files: MemoryStateFiles
) -> DockParts:
    """A dock over a folder in a folder, a separator, a bookmark the catalog holds and one it does not.

    :param qtbot: pytest-qt fixture.
    :param mocker: pytest-mock fixture.
    :param delete_at_teardown: deletes what no widget owns.
    :param state_files: where the bookmarks file is.
    :returns: the dock and its parts, its records read.
    """
    file = RehucoFile.new()
    items = values(
        folder("anatomy", bookmark("a"), folder("heads", bookmark("b"))), SEPARATOR, bookmark("c"), bookmark("d")
    )
    state_files.files[user_bookmarks_path(file.rehuco_id)] = json.dumps(items)  # pylint: disable=unsupported-assignment-operation
    store = delete_at_teardown(BookmarksStore(delete_at_teardown(RootCatalogSettings()), shared_identity_settings()))
    catalog = delete_at_teardown(FakeCatalog())
    catalog.rows = {uid: [catalog_row(uid)] for uid in "abc"}
    store.open_catalog(file)
    records = BookmarkRecords(store, cast(Any, catalog), store)
    open_bookmark = mocker.patch.object(BookmarkOpener, "open")
    dock = BookmarksDock(store, records, BookmarkOpener(store, cast(Any, catalog), mocker.Mock(), store))
    qtbot.addWidget(dock)
    dock.resize(900, 500)
    qtbot.waitUntil(lambda: not records.holds("d"), timeout=WAIT_MS)
    parts = DockParts(dock, store, catalog, open_bookmark, file)
    assert parts.item(3).data(Qt.ItemDataRole.ForegroundRole) is not None
    return parts
