"""Tests for the Roots > Catalog Caches page (#731): the caches as a table to read, read off the GUI thread each time
the page is shown, with nothing on it to change and a button to the manager."""

import threading
from pathlib import Path
from unittest.mock import Mock
from uuid import UUID, uuid4

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QPushButton, QTableView, QWidget
from pytest import fixture
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.rehuco.catalog_caches import CacheStatus, CatalogCaches
from rehuco_agent.settings.ui.catalog_caches_page import CatalogCachesPage
from rehuco_agent.settings.ui.settings_dialog import SettingsDialog
from rehuco_agent.settings.ui.settings_page import SettingsPage

from rehuco_agent_tests.rehuco.test_catalog_caches import OpenCatalog
from rehuco_agent_tests.rehuco.test_catalog_caches_table_model import make_entry

CACHE_FOLDER = "rehuco_agent.settings.ui.catalog_caches_page.cache_folder"
REVEAL = "rehuco_agent.settings.ui.catalog_caches_page.reveal_in_file_browser"


class Pages:
    """A page over stand-in caches, and what it was given to show."""

    def __init__(self, page: CatalogCachesPage, caches: Mock, open_catalog: OpenCatalog, first_id: UUID) -> None:
        self.page = page
        self.caches = caches
        self.open_catalog = open_catalog
        self.first_id = first_id
        """The id of the first cache listed."""

    @property
    def table(self) -> QTableView:
        """The page's table."""
        table = self.page.findChild(QTableView, "caches_table")
        assert table is not None
        return table

    @property
    def summary(self) -> str:
        """What the summary line says."""
        label = self.page.findChild(QLabel, "summary_label")
        assert label is not None
        return label.text()

    @property
    def texts(self) -> list[list[str]]:
        """Each row of the table, as its cells read."""
        model = self.table.model()
        return [
            [model.index(row, column).data() for column in range(model.columnCount())]
            for row in range(model.rowCount())
        ]


@fixture(name="pages")
def fixture_pages(qtbot: QtBot, mocker: MockerFixture, tmp_path: Path) -> Pages:
    """A page over caches that answer two entries, its cache folder an existing one.

    :param qtbot: pytest-qt fixture.
    :param mocker: pytest-mock fixture.
    :param tmp_path: pytest's temporary directory.
    :returns: the page, shown, and what it was built over.
    """
    mocker.patch(CACHE_FOLDER, return_value=tmp_path)
    caches = mocker.create_autospec(CatalogCaches, instance=True)
    entries = (
        make_entry(CacheStatus.IN_USE, path=Path("/catalogs/library.rehuco")),
        make_entry(CacheStatus.FILE_GONE, path=Path("/catalogs/old.rehuco")),
    )
    caches.read.return_value = entries
    open_catalog = OpenCatalog()
    page = CatalogCachesPage(open_catalog, caches=caches)
    qtbot.addWidget(page)
    return Pages(page, caches, open_catalog, entries[0].rehuco_id)


def show_and_wait(qtbot: QtBot, pages: Pages, rows: int = 2) -> None:
    """Show the page and wait for the caches to be read into its table.

    :param qtbot: pytest-qt fixture.
    :param pages: the page.
    :param rows: how many rows to wait for.
    """
    pages.page.show()
    qtbot.waitUntil(lambda: pages.table.model().rowCount() == rows)


def test_the_page_is_a_settings_page_that_is_never_dirty_and_holds_nothing(qtbot: QtBot, pages: Pages) -> None:
    """**Test steps:**

    * build the page, show it and read what it shows
    * verify it is a settings page, it is not dirty, and saving, dropping and seeding change nothing it shows
    """
    show_and_wait(qtbot, pages)
    before = pages.texts

    pages.page.save_changes()
    pages.page.drop_changes()
    pages.page.seed_defaults()

    assert isinstance(pages.page, SettingsPage)
    assert pages.page.is_dirty() is False
    assert pages.texts == before


def test_the_caches_are_read_when_the_page_is_shown_and_listed_with_what_became_of_their_catalogs(
    qtbot: QtBot, pages: Pages
) -> None:
    """**Test steps:**

    * show the page
    * verify its table has the five columns and a row for each cache, with the catalog, status and path of each
    * verify the summary counts them, and the caches were read for no open catalog
    """
    show_and_wait(qtbot, pages)

    model = pages.table.model()
    assert [model.headerData(column, Qt.Orientation.Horizontal) for column in range(5)] == [
        "Catalog",
        "Size",
        "Last used",
        "Opened from",
        "Status",
    ]
    assert [(row[0], row[3], row[4]) for row in pages.texts] == [
        ("library", str(Path("/catalogs/library.rehuco")), "In use"),
        ("old", str(Path("/catalogs/old.rehuco")), "Orphan: file gone"),
    ]
    assert pages.summary.startswith("2 caches, ") and "1 orphan, " in pages.summary
    pages.caches.read.assert_called_once_with(None)


def test_nothing_in_the_table_can_be_ticked(qtbot: QtBot, pages: Pages) -> None:
    """The page lists the caches and changes nothing, so its table has no box -- not in a row, not in a header.

    **Test steps:**

    * show the page and read every cell of the table, and every header
    * verify none answers a check state or can be checked, and the table is not editable
    """
    show_and_wait(qtbot, pages)
    model = pages.table.model()

    for row in range(model.rowCount()):
        for column in range(model.columnCount()):
            index = model.index(row, column)
            assert index.data(Qt.ItemDataRole.CheckStateRole) is None
            assert not index.flags() & Qt.ItemFlag.ItemIsUserCheckable
    assert all(
        model.headerData(column, Qt.Orientation.Horizontal, Qt.ItemDataRole.CheckStateRole) is None
        for column in range(model.columnCount())
    )
    assert pages.table.editTriggers() == pages.table.EditTrigger.NoEditTriggers


def test_the_open_catalogs_row_reads_open(qtbot: QtBot, pages: Pages) -> None:
    """**Test steps:**

    * make the first cache the open catalog's, and show the page
    * verify the caches were read for that id and its row reads *Open*
    """
    pages.open_catalog.rehuco_id = pages.first_id

    show_and_wait(qtbot, pages)

    pages.caches.read.assert_called_once_with(pages.first_id)
    assert [row[4] for row in pages.texts] == ["Open", "Orphan: file gone"]


def test_the_summary_says_the_caches_are_read_until_they_are(qtbot: QtBot, pages: Pages) -> None:
    """**Test steps:**

    * hold the read, and show the page
    * verify the summary says the caches are being read
    * let the read finish and verify the summary counts the caches
    """
    release = threading.Event()
    answer = pages.caches.read.return_value
    pages.caches.read.side_effect = lambda _open_id: release.wait(5) and answer

    pages.page.show()
    qtbot.waitUntil(lambda: pages.caches.read.call_count == 1)
    assert pages.summary == "Reading the caches…"

    release.set()
    qtbot.waitUntil(lambda: pages.summary.startswith("2 caches"))


def test_a_page_shown_while_it_is_reading_does_not_read_again(qtbot: QtBot, pages: Pages) -> None:
    """**Test steps:**

    * hold the read, show the page, hide it and show it again
    * verify the caches were read once
    """
    release = threading.Event()
    answer = pages.caches.read.return_value
    pages.caches.read.side_effect = lambda _open_id: release.wait(5) and answer

    pages.page.show()
    qtbot.waitUntil(lambda: pages.caches.read.call_count == 1)
    pages.page.hide()
    pages.page.show()
    release.set()
    qtbot.waitUntil(lambda: pages.table.model().rowCount() == 2)

    assert pages.caches.read.call_count == 1


def test_a_read_that_fails_says_so_in_the_summary(qtbot: QtBot, pages: Pages) -> None:
    """**Test steps:**

    * make the read raise, and show the page
    * verify the summary says the caches could not be read, and why
    """
    pages.caches.read.side_effect = PermissionError("denied")

    pages.page.show()
    qtbot.waitUntil(lambda: pages.summary.startswith("The caches could not be read"))

    assert pages.summary == "The caches could not be read: PermissionError: denied"


def test_the_page_reads_again_when_the_open_catalog_changes_while_it_is_shown(qtbot: QtBot, pages: Pages) -> None:
    """**Test steps:**

    * show the page and let it read, then make a cache the open catalog's and tell the page
    * verify it read again for that id, and its row reads *Open*
    """
    show_and_wait(qtbot, pages)
    pages.open_catalog.rehuco_id = pages.first_id

    pages.page.on_catalog_changed()

    qtbot.waitUntil(lambda: pages.texts[0][4] == "Open")
    assert pages.caches.read.call_count == 2


def test_the_page_does_not_read_when_the_open_catalog_changes_while_it_is_hidden(qtbot: QtBot, pages: Pages) -> None:
    """It reads when it is shown, so reading for a page nobody sees would only cost the shares a question.

    **Test steps:**

    * tell a page that was never shown that the open catalog changed
    * verify nothing was read
    """
    pages.page.on_catalog_changed()
    qtbot.wait(50)

    pages.caches.read.assert_not_called()


def test_the_manage_button_asks_for_the_manager(qtbot: QtBot, pages: Pages) -> None:
    """**Test steps:**

    * show the page and click the Manage Caches button
    * verify the page asked for the manager
    """
    show_and_wait(qtbot, pages)
    button = pages.page.findChild(QPushButton, "manage_button")
    assert button is not None

    with qtbot.waitSignal(pages.page.manage_requested):
        QTest.mouseClick(button, Qt.MouseButton.LeftButton, pos=QPoint(button.width() // 2, button.height() // 2))


def test_the_cache_folder_is_a_link_that_reveals_it(
    qtbot: QtBot, pages: Pages, mocker: MockerFixture, tmp_path: Path
) -> None:
    """**Test steps:**

    * show the page over a cache folder that exists, and activate the folder link
    * verify the link names the folder and the folder was revealed
    """
    reveal = mocker.patch(REVEAL)
    show_and_wait(qtbot, pages)
    link = pages.page.findChild(QWidget, "folder_link")
    assert link is not None

    link.linkActivated.emit(link._ElidedLabel__href)  # type: ignore[attr-defined]  # pylint: disable=protected-access

    reveal.assert_called_once_with(tmp_path)


def test_the_cache_folder_is_plain_text_before_the_first_cache_makes_it(
    qtbot: QtBot, pages: Pages, mocker: MockerFixture, tmp_path: Path
) -> None:
    """**Test steps:**

    * show the page over a cache folder that does not exist yet
    * verify the page names it, with no link to reveal
    """
    missing = tmp_path / "not yet"
    mocker.patch(CACHE_FOLDER, return_value=missing)

    show_and_wait(qtbot, pages)

    link = pages.page.findChild(QWidget, "folder_link")
    assert link is not None and link._ElidedLabel__full == str(missing) and link._ElidedLabel__href == ""  # type: ignore[attr-defined]  # pylint: disable=protected-access


def test_a_page_with_no_caches_says_so(qtbot: QtBot, pages: Pages) -> None:
    """**Test steps:**

    * make the read find no caches, and show the page
    * verify the table is empty and the summary says there are no caches
    """
    pages.caches.read.return_value = ()

    pages.page.show()
    qtbot.waitUntil(lambda: pages.summary == "No catalog caches.")

    assert pages.table.model().rowCount() == 0


def test_every_run_of_this_apps_caches_is_built_by_default(mocker: MockerFixture, qtbot: QtBot) -> None:
    """**Test steps:**

    * build a page with no caches given, and show it, over a stand-in for the app's caches
    * verify the app's caches were read for the open catalog
    """
    app_caches = mocker.create_autospec(CatalogCaches, instance=True)
    app_caches.read.return_value = ()
    mocker.patch.object(CatalogCaches, "for_this_app", return_value=app_caches)
    open_id = uuid4()
    page = CatalogCachesPage(lambda: open_id)
    qtbot.addWidget(page)

    page.show()
    qtbot.waitUntil(lambda: app_caches.read.call_count == 1)

    app_caches.read.assert_called_once_with(open_id)


def test_the_caches_are_read_when_the_pages_frame_is_shown_in_its_groups_column(qtbot: QtBot, pages: Pages) -> None:
    """Selecting a group in the settings dialog shows its pages' frames in one column and never the pages themselves,
    so it is the frame coming up that reads.

    **Test steps:**

    * register the page under a group in a real settings dialog, show it and let the page read
    * select the group's row, which borrows the page's frame
    * verify the frame is on screen outside the page, and the caches were read again for it
    * tell the page the open catalog changed and verify it reads once more, the frame being on screen
    """
    dialog = SettingsDialog()
    qtbot.addWidget(dialog)
    dialog.add_page("Roots", "Catalog Caches", pages.page)
    dialog.show()
    qtbot.waitUntil(lambda: pages.table.model().rowCount() == 2)
    read_alone = pages.caches.read.call_count
    frame = pages.table.parentWidget()
    assert frame is not None

    dialog.show_page("Roots")

    assert frame.isVisible() and not pages.page.isAncestorOf(frame)
    qtbot.waitUntil(lambda: pages.caches.read.call_count == read_alone + 1)

    pages.page.on_catalog_changed()
    qtbot.waitUntil(lambda: pages.caches.read.call_count == read_alone + 2)

    # the page is the fixture's to delete: its frame goes home and it leaves the dialog before the dialog goes
    dialog.show_page("Roots/Catalog Caches")
    pages.page.setParent(None)
