"""Where a staged move lands, end to end (#740, [[mounts-and-storage#staged-move]]): a record moved from its open
document by a click on its path row, through the window's own queue, catalog and docks, over real roots. The open
document and its dock, the cache row, the table browsers and the Roots view each follow it to its final place, one
entry each, never the staged copy."""

from collections.abc import Iterator
from pathlib import Path
from threading import Event
from typing import Any, Final
from uuid import UUID

from PySide6.QtCore import QModelIndex, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu
from pytest import fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.documents.document_dock import DocumentDock
from rehuco_agent.documents.document_fields import EDITOR_MAIN_TAB
from rehuco_agent.fields.widgets import TaskStateButton
from rehuco_agent.fields.widgets.path_editor import PathEditor
from rehuco_agent.main_window import MainWindow
from rehuco_agent.settings.persistent_settings import set_settings_dir
from rehuco_core import (
    FINISHED_JOB_STATES,
    RECORD_MOVE_KIND,
    CandidateKind,
    CatalogQuery,
    JobControl,
    JobState,
    MappedRoot,
    MoveRecordJob,
    RootCandidate,
    RootPick,
    TaskQueue,
    generate_checksums,
)

from .mapped_roots import location_at

WAIT: Final = 20_000
"""How long an effect is waited for, in milliseconds: a guard against a hang."""

pytestmark = mark.usefixtures("stub_settings_pages", "stub_sub_docks", "real_path_stat")


def part(window: MainWindow, name: str) -> Any:
    """One of the window's own members.

    :param window: the window.
    :param name: the member.
    :returns: it.
    """
    return getattr(window, f"_MainWindow__{name}")


@fixture(name="record")
def fixture_record(tmp_path: Path, real_path_stat: None) -> Path:
    """A folder record with its checksums under ``tutorials``, beside an empty root ``archive``.

    :param tmp_path: pytest's folder.
    :param real_path_stat: the real ``Path.stat``.
    :returns: its ``.rehu`` file.
    """
    del real_path_stat
    (tmp_path / "archive").mkdir()
    folder = tmp_path / "tutorials" / "Old" / "Foo"
    folder.mkdir(parents=True)
    (folder / "content.zip").write_bytes(b"content")
    record = folder / "info.rehu"
    sources = '[{"primary": true, "title": "Foo"}]'
    record.write_text(
        f'{{"format_version": 2, "core": {{"type": "tutorial", "sources": {sources}}}}}', encoding="utf-8"
    )
    generate_checksums(record)
    return record


@fixture(name="window")
def fixture_window(qtbot: QtBot, tmp_path: Path, record: Path) -> Iterator[MainWindow]:
    """A window with a catalog of both roots open and scanned, its state in a folder of its own.

    :param qtbot: pytest-qt fixture.
    :param tmp_path: pytest's folder.
    :param record: the record under the first root.
    :returns: the window.
    """
    del record
    settings = tmp_path / "settings"
    settings.mkdir()
    set_settings_dir(settings)
    window = MainWindow()
    qtbot.addWidget(window)
    catalog = part(window, "root_catalog")
    assert catalog.new_rehuco(tmp_path / "home.rehuco")
    lines = [
        RootCandidate(
            RootPick(tmp_path / name),
            CandidateKind.FOLDER,
            name,
            location_at(tmp_path / name),
            tmp_path / f"{name}.rehuroot",
            tmp_path / name,
            layouts={"*": (template,)},
            fallbacks={"title": "Foo"},
        )
        for name, template in (("tutorials", "Old/{title}"), ("archive", "Jane/{title}"))
    ]
    assert catalog.add_roots(lines) is not None
    catalog.scan()
    idle(qtbot, window)
    yield window
    idle(qtbot, window)
    window.close()


def idle(qtbot: QtBot, window: MainWindow) -> None:
    """Wait for the window's queue to have nothing left to do.

    :param qtbot: pytest-qt fixture.
    :param window: the window.
    """
    queue: TaskQueue = part(window, "task_queue")
    qtbot.waitUntil(lambda: all(status.state in FINISHED_JOB_STATES for status in queue.jobs()), timeout=WAIT)


def cached(window: MainWindow) -> list[tuple[UUID, str]]:
    """What the catalog's cache holds, read afresh.

    :param window: the window.
    :returns: each row's root and path.
    """
    return [(row.root_id, row.record.path) for row in part(window, "root_catalog").rows(CatalogQuery())]


def browsed(window: MainWindow) -> list[list[tuple[UUID, str] | None]]:
    """What each table browser shows.

    :param window: the window.
    :returns: each browser's rows.
    """
    return [
        [browser.model.row_key(row) for row in range(browser.model.rowCount())]
        for browser in part(window, "browsers_dock").browsers
    ]


def listed(window: MainWindow) -> set[Path]:
    """The records the Roots view shows, listing every folder under its roots.

    :param window: the window.
    :returns: their ``.rehu`` files -- a folder record by its folder's own entries.
    """
    model = part(window, "roots_panel")._RootsPanel__roots_model  # pylint: disable=protected-access
    found: list[Path] = []

    def walk(parent: QModelIndex) -> None:
        """List a folder and what is under it."""
        if model.canFetchMore(parent):
            model.fetchMore(parent)
        for row in range(model.rowCount(parent)):
            index = model.index(row, 0, parent)
            path = model.path_of(index)
            if path is not None and path.suffix == ".rehu":
                found.append(path)
            walk(index)

    walk(QModelIndex())
    assert len(found) == len(set(found))
    return set(found)


def clickable() -> list[Any]:
    """The places the open document's path row offers as live links: its editor is built with the document, in a dock
    that has no parent while hidden.

    :returns: their labels, the record's own root's place first.
    """
    labels: list[Any] = []
    for editor in QApplication.allWidgets():
        if isinstance(editor, PathEditor):
            labels += editor._PathEditor__destination_labels  # type: ignore[attr-defined]  # pylint: disable=protected-access
    return [label for label in labels if label.isEnabled()]


def test_every_view_follows_a_staged_move_to_its_final_place(  # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals
    qtbot: QtBot, window: MainWindow, record: Path, tmp_path: Path, mocker: MockerFixture, real_sub_docks: None
) -> None:
    """One record, one entry in each view, at its new place, with no scan in between.

    **Test steps:**

    * open the record, and check the cache, a browser and the Roots view hold it where it is
    * click the other root's place on the document's own path row, a copy, and wait for it to land
    * check the document and its dock, the cache, every browser and the Roots view name the final place, once each
    """
    del real_sub_docks
    mocker.patch("rehuco_agent.documents.record_moves.same_volume", return_value=False)
    roots: dict[str, MappedRoot] = {root.label: root for root in part(window, "root_catalog").mapped_roots()}
    source, archive = roots["tutorials"], roots["archive"]
    part(window, "browsers_dock").new_browser_action.trigger()
    before = [(source.root_id, "Old/Foo/info.rehu")]
    qtbot.waitUntil(lambda: all(rows == before for rows in browsed(window)) and browsed(window) != [], timeout=WAIT)
    assert cached(window) == before
    qtbot.waitUntil(lambda: listed(window) == {record}, timeout=WAIT)
    window.open_path(record)
    (document,) = part(window, "documents_dock").open_document_widgets()
    model = document.model
    qtbot.waitUntil(lambda: len(clickable()) == 1, timeout=WAIT)

    clickable()[0].linkActivated.emit("#")

    landed = tmp_path / "archive" / "Jane" / "Foo" / "info.rehu"
    qtbot.waitUntil(landed.is_file, timeout=WAIT)
    idle(qtbot, window)

    states = [status.state for status in part(window, "task_queue").jobs()]
    assert set(states) == {JobState.DONE}
    assert landed.is_file() and not record.exists()
    # the move is announced from its job's thread: the document hears it a moment after the queue says it is done
    qtbot.waitUntil(lambda: model.path == landed, timeout=WAIT)
    after = [(archive.root_id, "Jane/Foo/info.rehu")]
    qtbot.waitUntil(lambda: cached(window) == after, timeout=WAIT)
    qtbot.waitUntil(lambda: all(rows == after for rows in browsed(window)), timeout=WAIT)
    qtbot.waitUntil(lambda: listed(window) == {landed}, timeout=WAIT)
    assert [widget.model.path for widget in part(window, "documents_dock").open_document_widgets()] == [landed]
    (dock,) = part(window, "documents_dock").findChildren(DocumentDock)
    assert dock.objectName() == str(landed)


def test_the_path_rows_button_leads_to_the_move_in_tasks(  # pylint: disable=too-many-locals
    qtbot: QtBot, window: MainWindow, record: Path, mocker: MockerFixture, real_sub_docks: None
) -> None:
    """The way from a record to its move (#741): the button on its path row, while the move is pending.

    **Test steps:**

    * hold the move as it starts, and send the record to the other root from its open document, in a window on screen
    * ask for the button's menu and pause the move from it, let it reach its pause, and check the Tasks dock stays
      closed
    * click the button with the mouse, and check the dock is open on the move's row
    * maximize the documents over the open dock, click again, and check the dock is seen
    * resume the move, and check the button is gone once it landed
    """
    del real_sub_docks
    mocker.patch("rehuco_agent.documents.record_moves.same_volume", return_value=False)
    go, run = Event(), MoveRecordJob.run

    def held_run(job: MoveRecordJob, control: JobControl) -> None:
        """Run the move once it is let go."""
        go.wait(WAIT / 1000)
        run(job, control)

    mocker.patch.object(MoveRecordJob, "run", held_run)
    window.resize(1400, 900)
    window.show()
    window.open_path(record)
    (document,) = part(window, "documents_dock").open_document_widgets()
    toggle = document.sub_docks.toggle_action(EDITOR_MAIN_TAB)
    if not toggle.isChecked():
        toggle.trigger()
    qtbot.waitUntil(lambda: len(clickable()) == 1, timeout=WAIT)
    queue, tasks = part(window, "task_queue"), part(window, "task_queue_dock")
    button = document.findChild(TaskStateButton)
    assert button is not None
    assert button.isHidden()

    clickable()[0].linkActivated.emit("#")

    qtbot.waitUntil(button.isVisible, timeout=WAIT)
    assert not clickable()
    assert tasks.isClosed()
    (status,) = [status for status in queue.jobs() if status.kind == RECORD_MOVE_KIND]
    button.customContextMenuRequested.emit(QPoint(1, 1))
    (menu,) = [menu for menu in QApplication.topLevelWidgets() if isinstance(menu, QMenu) and menu.isVisible()]
    entries = {action.text(): action for action in menu.actions()}
    entries["Pause"].trigger()
    menu.close()
    qtbot.waitUntil(lambda: "Pausing" in button.toolTip(), timeout=WAIT)
    go.set()
    qtbot.waitUntil(lambda: "Paused" in button.toolTip(), timeout=WAIT)
    assert tasks.isClosed()

    QTest.mouseClick(button, Qt.MouseButton.LeftButton)

    assert not tasks.isClosed()
    assert tasks.isCurrentTab()
    assert part(window, "task_queue_widget")._TaskQueueWidget__selected_serials() == [status.serial]  # pylint: disable=protected-access
    handler = part(window, "maximize_handler")
    handler.maximize(part(window, "documents_dock_widget"))
    assert not tasks.isVisible()
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(tasks.isVisible, timeout=WAIT)
    assert handler.maximized_dock is None

    queue.resume_job(status.serial)
    idle(qtbot, window)
    qtbot.waitUntil(
        lambda: not any(shown.isVisible() for shown in document.findChildren(TaskStateButton)), timeout=WAIT
    )
