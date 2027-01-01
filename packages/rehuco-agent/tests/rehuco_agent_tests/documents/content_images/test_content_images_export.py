"""Tests for taking an image out of the Content Images grid -- a drag, or Copy on the selected one (#395)."""

from pathlib import Path
from typing import Final

from borco_pyside.logging.log_model import LogModel
from borco_pyside.logging.log_view import LogView
from borco_pyside.shortcuts import CommandScope
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QAction, QContextMenuEvent, QGuiApplication, QKeySequence, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QMainWindow, QMenu, QToolBar, QVBoxLayout, QWidget
from pytest import MonkeyPatch, fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.commands import COPY_IMAGE
from rehuco_agent.documents.content_images import (
    ContentDisplayFlags,
    ContentImagesModel,
    ContentImagesPanel,
    ContentImagesView,
)
from rehuco_agent.fields.widgets import ImageExporter, ThumbnailLoader

from rehuco_agent_tests.documents.content_images.conftest import PACK, REHU_DIRECTORY, entry
from rehuco_agent_tests.documents.content_images.test_content_images_view import settle

pytestmark = mark.usefixtures("real_path_stat")

ID: Final = "0f8fad5b-d9cb-469f-a165-70867728950e"


class RecordingMenu(QMenu):
    """A menu that records what it was asked to show instead of running a modal loop."""

    shown: list[list[QAction]] = []

    def exec(self, *_args: object) -> None:  # type: ignore[override]
        """Record the menu's actions."""
        RecordingMenu.shown.append(self.actions())


@fixture
def staging(tmp_path: Path) -> Path:
    """The staging folder, not created yet."""
    return tmp_path / "staged"


@fixture
def exporting(
    qtbot: QtBot, content_model: ContentImagesModel, loader: ThumbnailLoader, staging: Path
) -> ContentImagesView:
    """A shown grid, like the plain ``view`` fixture, that stages what leaves it under ``ID``, over two packed images.

    :param qtbot: pytest-qt fixture.
    :param content_model: the model, over the fake archive.
    :param loader: the loader.
    :param staging: the staging folder.
    :returns: the view, settled.
    """
    built = ContentImagesView(
        content_model,
        loader,
        min_height=100,
        max_height=200,
        flags=ContentDisplayFlags(banners=False),
        exporter=ImageExporter(staging, lambda: ID),
    )
    qtbot.addWidget(built)
    built.resize(1000, 400)
    built.show()
    qtbot.waitExposed(built)
    content_model.set_entries([entry(PACK, "a.png"), entry(PACK, "sub/b.png")], REHU_DIRECTORY)
    settle(qtbot, built, content_model)
    return built


def center_of(view: ContentImagesView, index: int) -> QPoint:
    """The middle of an image's cell, in viewport coordinates.

    :param view: the grid.
    :param index: the image.
    :returns: the point.
    """
    table = view.layout_table
    assert table is not None
    x, y, w, h = table.rects[index]
    return QPoint(x + w // 2, y + h // 2)


def move_to(view: ContentImagesView, point: QPoint) -> None:
    """Move the pointer to ``point`` with the left button held, as a hand starting a drag does.

    :param view: the grid.
    :param point: where to, in viewport coordinates.
    """
    viewport = view.viewport()
    at = QPointF(point)
    QApplication.sendEvent(
        viewport,
        QMouseEvent(
            QEvent.Type.MouseMove,
            at,
            viewport.mapToGlobal(at),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        ),
    )


def press_and_drag(view: ContentImagesView, index: int) -> None:
    """Press the left button on an image and move well past the drag distance.

    :param view: the grid.
    :param index: the image pressed.
    """
    start = center_of(view, index)
    QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    move_to(view, start + QPoint(3 * QApplication.startDragDistance(), 0))


def test_pressing_and_moving_an_image_drags_a_copy_of_it_out(
    exporting: ContentImagesView, staging: Path, mocker: MockerFixture
) -> None:
    """A press on an image that moves the drag distance drags it out as a copy: one file URL to the staged image,
    named by the resource and the member's path with the archive as a segment; the image becomes the selection.

    **Test steps:**

    * with ``QDrag`` replaced, press the second image and move
    * verify one copy drag carrying the staged file, holding the member's bytes, and the image selected
    """
    drag_class = mocker.patch("rehuco_agent.fields.widgets.image_export.QDrag")

    press_and_drag(exporting, 1)

    drag = drag_class.return_value
    drag.exec.assert_called_once_with(Qt.DropAction.CopyAction)
    (mime,) = drag.setMimeData.call_args.args
    (url,) = mime.urls()
    staged = Path(url.toLocalFile())
    assert staged == staging / f"rehu-{ID}__pack.zip__sub__b.png"
    assert staged.read_bytes() == exporting.source.read(1)
    assert exporting.selected == 1


def test_a_press_that_moves_less_than_the_drag_distance_still_selects(
    exporting: ContentImagesView, mocker: MockerFixture
) -> None:
    """A hand that shakes a little while clicking clicks: no drag, and the release selects.

    **Test steps:**

    * with ``QDrag`` replaced, press an image, move one pixel, release
    * verify no drag and the image selected
    """
    drag_class = mocker.patch("rehuco_agent.fields.widgets.image_export.QDrag")
    start = center_of(exporting, 0)

    QTest.mousePress(exporting.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    move_to(exporting, start + QPoint(1, 0))
    QTest.mouseRelease(exporting.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)

    drag_class.assert_not_called()
    assert exporting.selected == 0


def test_the_release_that_ends_a_drag_is_no_click(exporting: ContentImagesView, mocker: MockerFixture) -> None:
    """A platform that delivers the release after the drag must not have it toggle the dragged image off; the next
    press is a click again.

    **Test steps:**

    * drag the first image, then send the release
    * verify it stays selected
    * click it again and verify the click toggles it off as usual
    """
    mocker.patch("rehuco_agent.fields.widgets.image_export.QDrag")
    start = center_of(exporting, 0)

    press_and_drag(exporting, 0)
    QTest.mouseRelease(exporting.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    assert exporting.selected == 0

    QTest.mouseClick(exporting.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    assert exporting.selected is None


def test_a_press_off_an_image_or_with_another_button_drags_nothing(
    exporting: ContentImagesView, mocker: MockerFixture
) -> None:
    """Only a left press on an image starts a drag: a gap below the images and a right press do not.

    **Test steps:**

    * with ``QDrag`` replaced, press-and-move in the empty area, then right-press an image and move
    * verify no drag was built
    """
    drag_class = mocker.patch("rehuco_agent.fields.widgets.image_export.QDrag")
    empty = QPoint(5, exporting.viewport().height() - 5)
    assert exporting.index_at(empty) is None

    QTest.mousePress(exporting.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, empty)
    move_to(exporting, empty + QPoint(50, 0))
    QTest.mouseRelease(exporting.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, empty)
    start = center_of(exporting, 0)
    QTest.mousePress(exporting.viewport(), Qt.MouseButton.RightButton, Qt.KeyboardModifier.NoModifier, start)
    move_to(exporting, start + QPoint(50, 0))

    drag_class.assert_not_called()


def test_a_grid_with_no_exporter_drags_nothing_and_offers_no_copy(
    view: ContentImagesView, content_model: ContentImagesModel, qtbot: QtBot, mocker: MockerFixture
) -> None:
    """Without an exporter nothing leaves the grid: a press-and-move only selects, and Copy stays disabled.

    **Test steps:**

    * with ``QDrag`` replaced, press-and-move an image on a grid built with no exporter
    * select one and copy
    * verify no drag was built and Copy is disabled
    """
    drag_class = mocker.patch("rehuco_agent.fields.widgets.image_export.QDrag")
    content_model.set_entries([entry(PACK, "a.png")], REHU_DIRECTORY)
    settle(qtbot, view, content_model)

    press_and_drag(view, 0)
    view.set_selected(0)
    view.copy_selected()

    drag_class.assert_not_called()
    assert not view.copy_action.isEnabled()


def test_copy_is_enabled_by_a_selection_and_puts_the_staged_file_on_the_clipboard(
    exporting: ContentImagesView, staging: Path, clipboard: None
) -> None:
    """Copy follows the selection, and copies the selected image as the drag does.

    **Test steps:**

    * verify Copy is disabled with nothing selected
    * select the first image and trigger Copy
    * verify the clipboard holds the staged file; clear the selection and verify Copy is disabled again
    """
    del clipboard
    assert not exporting.copy_action.isEnabled()

    exporting.set_selected(0)
    assert exporting.copy_action.isEnabled()
    exporting.copy_action.trigger()

    held = QGuiApplication.clipboard().mimeData()
    assert held is not None
    assert [Path(url.toLocalFile()) for url in held.urls()] == [staging / f"rehu-{ID}__pack.zip__a.png"]
    exporting.set_selected(None)
    assert not exporting.copy_action.isEnabled()


def test_an_image_that_cannot_be_read_says_so_on_the_status_line(
    qtbot: QtBot, content_model: ContentImagesModel, loader: ThumbnailLoader, staging: Path, mocker: MockerFixture
) -> None:
    """A member that reads as nothing -- an offline share, a re-packed zip -- is neither copied nor dragged, and the
    status line says which.

    **Test steps:**

    * over a pack with an unreadable member, copy it, then drag it with ``QDrag`` replaced
    * verify the status line named it each time and no drag was built
    """
    drag_class = mocker.patch("rehuco_agent.fields.widgets.image_export.QDrag")
    grid = ContentImagesView(
        content_model, loader, flags=ContentDisplayFlags(banners=False), exporter=ImageExporter(staging, lambda: ID)
    )
    qtbot.addWidget(grid)
    grid.resize(1000, 400)
    grid.show()
    qtbot.waitExposed(grid)
    content_model.set_entries([entry(PACK, "broken.png")], REHU_DIRECTORY)
    qtbot.waitUntil(lambda: grid.layout_table is not None and len(grid.layout_table.rects) == 1)
    said: list[str] = []
    grid.status_changed.connect(said.append)

    grid.set_selected(0)
    grid.copy_selected()
    assert said[-1] == "Could not copy pack.zip/broken.png"

    said.clear()
    press_and_drag(grid, 0)
    assert said[-1] == "Could not copy pack.zip/broken.png"
    drag_class.assert_not_called()


def test_the_context_menu_selects_the_image_and_offers_copy(
    exporting: ContentImagesView, monkeypatch: MonkeyPatch
) -> None:
    """A right-click on an image makes it the selection and offers Copy; over empty space there is no menu.

    **Test steps:**

    * with the menu recorded, ask for it over the second image, then over empty space
    * verify one menu holding Copy, and the second image selected
    """
    monkeypatch.setattr("rehuco_agent.documents.content_images.content_images_view.QMenu", RecordingMenu)
    RecordingMenu.shown = []
    viewport = exporting.viewport()

    for point in (center_of(exporting, 1), QPoint(5, viewport.height() - 5)):
        QApplication.sendEvent(
            viewport, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, viewport.mapToGlobal(point))
        )

    assert len(RecordingMenu.shown) == 1
    assert RecordingMenu.shown[0] == [exporting.copy_action]
    assert exporting.selected == 1


def test_the_menu_key_acts_on_the_selection_not_on_the_image_under_a_synthetic_position(
    exporting: ContentImagesView, monkeypatch: MonkeyPatch
) -> None:
    """The Menu key sends a context-menu event at a position that means nothing here, so it offers Copy for the
    selected image and leaves the selection where it was; with nothing selected there is no menu.

    **Test steps:**

    * with the menu recorded, send a keyboard context-menu event with nothing selected
    * select the second image and send one whose position lies over the first
    * verify no menu the first time, then one holding Copy, and the second image still selected
    """
    monkeypatch.setattr("rehuco_agent.documents.content_images.content_images_view.QMenu", RecordingMenu)
    RecordingMenu.shown = []
    viewport = exporting.viewport()
    over_first = center_of(exporting, 0)

    QApplication.sendEvent(
        viewport,
        QContextMenuEvent(QContextMenuEvent.Reason.Keyboard, over_first, viewport.mapToGlobal(over_first)),
    )
    assert not RecordingMenu.shown
    exporting.set_selected(1)
    QApplication.sendEvent(
        viewport,
        QContextMenuEvent(QContextMenuEvent.Reason.Keyboard, over_first, viewport.mapToGlobal(over_first)),
    )

    assert len(RecordingMenu.shown) == 1
    assert RecordingMenu.shown[0] == [exporting.copy_action]
    assert exporting.selected == 1


def test_the_grids_ctrl_c_is_scoped_to_the_grid_and_armed_by_nothing_else(
    qtbot: QtBot, exporting: ContentImagesView, clipboard: None
) -> None:
    """Copy is a focused-document command of the ``images`` focus group, carried by the grid's own subtree: Ctrl+C
    reaches it once the grid has focus, and never from a text field or the log view beside it.

    **Test steps:**

    * verify the command's scope and focus group, and that the grid's action carries the Copy keys within its subtree
    * put the grid, a line edit and a log view in one active window, with an image selected
    * press Ctrl+C with the line edit focused, then the log view, then the grid
    * verify the grid's Copy fired only for the last
    """
    del clipboard  # the grid's Ctrl+C really copies
    assert COPY_IMAGE.scopes == (CommandScope.DOCUMENT_FOCUSED,)
    assert COPY_IMAGE.focus_group == "images"
    action = exporting.copy_action
    assert action.shortcuts() == QKeySequence.keyBindings(QKeySequence.StandardKey.Copy)
    assert action.shortcutContext() == Qt.ShortcutContext.WidgetWithChildrenShortcut
    assert action in exporting.actions()

    window = QMainWindow()
    qtbot.addWidget(window)
    holder = QWidget()
    layout = QVBoxLayout(holder)
    field = QLineEdit()
    log_model = LogModel(limit=10)
    log = LogView()
    log.setModel(log_model)
    for widget in (exporting, field, log):
        layout.addWidget(widget)
    window.setCentralWidget(holder)
    window.resize(1000, 700)
    window.show()
    window.activateWindow()
    qtbot.waitActive(window)
    exporting.set_selected(0)
    fired: list[bool] = []
    action.triggered.connect(lambda: fired.append(True))

    try:
        for focused in (field, log, exporting):
            focused.setFocus()
            qtbot.waitUntil(focused.hasFocus)
            QTest.keyClick(focused, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
            assert len(fired) == (1 if focused is exporting else 0)
    finally:
        # the grid is the fixture's, closed by qtbot at teardown: give it back before the window takes it along
        exporting.setParent(None)


def test_the_panel_puts_copy_on_its_toolbar(
    content_model: ContentImagesModel, loader: ThumbnailLoader, staging: Path, qtbot: QtBot
) -> None:
    """The toolbar carries the grid's own Copy beside Refresh -- one action, every surface.

    **Test steps:**

    * build the panel around a grid
    * verify its toolbar holds Refresh then Copy
    """
    grid = ContentImagesView(content_model, loader, exporter=ImageExporter(staging, lambda: ID))
    panel = ContentImagesPanel(grid)
    qtbot.addWidget(panel)

    toolbar = panel.findChild(QToolBar)
    assert isinstance(toolbar, QToolBar)
    assert toolbar.actions() == [panel.refresh_action, grid.copy_action]


# region Several images


@fixture
def three(
    exporting: ContentImagesView, content_model: ContentImagesModel, qtbot: QtBot, mocker: MockerFixture
) -> ContentImagesView:
    """The exporting grid over three images, all selected, with redacted exports on and the second one held back.

    :param exporting: the grid.
    :param content_model: its model.
    :param qtbot: pytest-qt fixture.
    :param mocker: pytest-mock fixture.
    :returns: the grid.
    """
    content_model.set_entries([entry(PACK, name) for name in ("a.png", "b.png", "c.png")], REHU_DIRECTORY)
    settle(qtbot, exporting, content_model)
    exporter = getattr(exporting, "_ContentImagesView__exporter")
    mocker.patch.object(exporter, "_ImageExporter__redacts", lambda: True)
    mocker.patch("rehuco_agent.fields.widgets.image_export.is_held", side_effect=lambda _source, index: index == 1)
    mocker.patch("rehuco_agent.fields.widgets.image_export.redaction_of", return_value=None)
    exporting.select_all()
    return exporting


STAGED: Final = [f"rehu-{ID}__pack.zip__a.png", f"rehu-{ID}__pack.zip__c.png"]
LEFT_OUT: Final = "Left out 1 image still to be redacted"


@mark.usefixtures("clipboard")
def test_a_lone_image_still_to_be_redacted_says_so(three: ContentImagesView) -> None:
    """Why it is not copied, as it is on the disk and could be read (#817).

    **Test steps:**

    * with the second image held back, copy it alone
    * verify the status line
    """
    said: list[str] = []
    three.set_selected(1)
    three.status_changed.connect(said.append)

    three.copy_selected()

    assert said == ["Could not copy pack.zip/b.png before it is redacted"]


def test_a_drag_from_a_selected_image_takes_them_all(three: ContentImagesView, mocker: MockerFixture) -> None:
    """A file for each, in browse order, with no pixels; what is left out is said (#817).

    **Test steps:**

    * with ``QDrag`` replaced and three images selected, one held back, drag the last
    * verify the two files, no pixels, the status line, and the selection as it was
    """
    drag_class = mocker.patch("rehuco_agent.fields.widgets.image_export.QDrag")
    said: list[str] = []
    three.status_changed.connect(said.append)

    press_and_drag(three, 2)

    (mime,) = drag_class.return_value.setMimeData.call_args.args
    assert [Path(url.toLocalFile()).name for url in mime.urls()] == STAGED
    assert not mime.hasImage()
    assert said[-1] == LEFT_OUT
    assert three.selection == (0, 1, 2)


def test_a_drag_from_an_image_that_is_not_selected_takes_it_alone(
    three: ContentImagesView, mocker: MockerFixture
) -> None:
    """It becomes the selection first, as a click on it would make it (#817).

    **Test steps:**

    * with ``QDrag`` replaced and the first two selected, drag the third
    * verify the third's file, and it alone selected
    """
    drag_class = mocker.patch("rehuco_agent.fields.widgets.image_export.QDrag")
    three.set_selected(0)
    QTest.keyClick(three, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
    assert three.selection == (0, 1)

    press_and_drag(three, 2)

    (mime,) = drag_class.return_value.setMimeData.call_args.args
    assert [Path(url.toLocalFile()).name for url in mime.urls()] == STAGED[1:]
    assert three.selection == (2,)


@mark.usefixtures("clipboard")
def test_copy_puts_a_file_for_each_selected_image_on_the_clipboard(three: ContentImagesView, qtbot: QtBot) -> None:
    """In browse order and with no pixels, once all are staged; what is left out is said (#817).

    **Test steps:**

    * with three images selected, one held back, copy
    * verify the clipboard and the status line
    """
    copies = three.copies
    assert copies is not None
    said: list[str] = []
    three.status_changed.connect(said.append)

    with qtbot.waitSignal(copies.finished):
        three.copy_action.trigger()

    held = QGuiApplication.clipboard().mimeData()
    assert held is not None
    assert [Path(url.toLocalFile()).name for url in held.urls()] == STAGED
    assert not held.hasImage()
    assert said == [LEFT_OUT]


@mark.usefixtures("clipboard")
@mark.parametrize("what", ["another copy", "another list"])
def test_a_running_copy_ends_with_what_it_was_asked_of(
    three: ContentImagesView, content_model: ContentImagesModel, mocker: MockerFixture, what: str
) -> None:
    """A lone image copied meanwhile is what stays on the clipboard, and a pack listed again is not the one that was
    asked for (#817).

    **Test steps:**

    * start a copy whose thread never runs, and copy one image, or list the pack anew
    * verify the running one's thread was told to stop
    """
    mocker.patch("rehuco_agent.documents.content_images.image_copies.threading.Thread")
    three.copy_selected()
    stop = getattr(three.copies, "_ImageCopies__stop")
    assert not stop.is_set()

    if what == "another copy":
        three.set_selected(0)
        three.copy_selected()
    else:
        content_model.set_entries([entry(PACK, "a.png")], REHU_DIRECTORY)
        assert three.selection == ()

    assert stop.is_set()


@mark.usefixtures("clipboard")
def test_a_complete_copy_takes_back_what_an_earlier_one_left_out(
    three: ContentImagesView, qtbot: QtBot, mocker: MockerFixture
) -> None:
    """The status line goes back to the current image (#817).

    **Test steps:**

    * copy three images with one held back, release it, and copy again
    * verify the status line said what was left out, then the current image
    """
    copies = three.copies
    assert copies is not None
    said: list[str] = []
    three.status_changed.connect(said.append)

    with qtbot.waitSignal(copies.finished):
        three.copy_selected()
    mocker.patch("rehuco_agent.fields.widgets.image_export.is_held", return_value=False)
    with qtbot.waitSignal(copies.finished):
        three.copy_selected()

    assert said == [LEFT_OUT, "pack.zip/a.png"]


# endregion
