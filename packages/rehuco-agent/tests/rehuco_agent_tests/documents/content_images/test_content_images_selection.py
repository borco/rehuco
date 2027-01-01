"""Tests for selecting several images in the Content Images grid, by mouse and by keyboard (#817)."""

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QContextMenuEvent, QKeySequence, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QMainWindow, QVBoxLayout, QWidget
from pytest import MonkeyPatch, fixture, mark
from pytestqt.qtbot import QtBot
from rehuco_agent.commands import SELECT_ALL_IMAGES
from rehuco_agent.documents.content_images import ContentDisplayFlags, ContentImagesModel, ContentImagesView

from rehuco_agent_tests.documents.content_images.conftest import OTHER_PACK, PACK, REHU_DIRECTORY, WIDE, entry
from rehuco_agent_tests.documents.content_images.test_content_images_export import RecordingMenu, center_of
from rehuco_agent_tests.documents.content_images.test_content_images_view import settle

FIRST = "pack.zip/"
MIDDLE = "sub/other.zip/"


NONE = Qt.KeyboardModifier.NoModifier
CTRL = Qt.KeyboardModifier.ControlModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier


@fixture(name="grid")
def fixture_grid(view: ContentImagesView, content_model: ContentImagesModel, qtbot: QtBot) -> ContentImagesView:
    """The plain ``view``, tall enough to show three bannered groups of wide images: 0 to 2, 3 and 4, 5 to 7.

    :param view: the grid.
    :param content_model: its model.
    :param qtbot: pytest-qt fixture.
    :returns: the grid, settled.
    """
    view.resize(1000, 900)
    view.set_flags(ContentDisplayFlags(banners=True))
    content_model.set_entries(
        [entry(PACK, f"{index}.png", WIDE) for index in range(3)]
        + [entry(OTHER_PACK, f"{index}.png", WIDE) for index in range(2)]
        + [entry(REHU_DIRECTORY / "z.zip", f"{index}.png", WIDE) for index in range(3)],
        REHU_DIRECTORY,
    )
    settle(qtbot, view, content_model)
    return view


def click(grid: ContentImagesView, index: int, modifiers: Qt.KeyboardModifier = NONE) -> None:
    """Click an image.

    :param grid: the grid.
    :param index: the image.
    :param modifiers: the keys held.
    """
    QTest.mouseClick(grid.viewport(), Qt.MouseButton.LeftButton, modifiers, center_of(grid, index))


def banner_point(grid: ContentImagesView, key: str) -> QPoint:
    """The middle of a group's banner, in viewport coordinates.

    :param grid: the grid.
    :param key: the group.
    :returns: the point.
    """
    table = grid.layout_table
    assert table is not None
    (row,) = [row for row in table.rows if row.banner == key]
    return QPoint(200, row.y + row.height // 2)


def click_banner(grid: ContentImagesView, key: str, modifiers: Qt.KeyboardModifier = NONE) -> None:
    """Click a group's banner.

    :param grid: the grid.
    :param key: the group.
    :param modifiers: the keys held.
    """
    QTest.mouseClick(grid.viewport(), Qt.MouseButton.LeftButton, modifiers, banner_point(grid, key))


def collapse(qtbot: QtBot, grid: ContentImagesView, key: str) -> None:
    """Collapse a group and wait for the grid to be packed again.

    :param qtbot: pytest-qt fixture.
    :param grid: the grid.
    :param key: the group.
    """
    before = grid.layout_table
    grid.set_collapsed(key, True)
    qtbot.waitUntil(lambda: grid.layout_table is not before)


def ringed(grid: ContentImagesView, point: QPoint) -> bool:
    """Whether the selection ring's color is painted at a point.

    :param grid: the grid.
    :param point: the point, in viewport coordinates.
    :returns: whether it is.
    """
    color = grid.palette().color(QPalette.ColorRole.Highlight)
    return grid.viewport().grab().toImage().pixelColor(point).name() == color.name()


def test_ctrl_click_adds_and_takes_out_and_a_plain_click_starts_over(grid: ContentImagesView) -> None:
    """Every selected image has the ring, and the status line names the current one.

    **Test steps:**

    * click 0, Ctrl+click 4 and 2, then Ctrl+click 2 again
    * verify the selection, the current image, the status and the rings
    * click 4, one of the two selected, and verify it alone is left; click it again and verify nothing is
    """
    table = grid.layout_table
    assert table is not None
    told: list[object] = []
    grid.selection_changed.connect(told.append)

    click(grid, 0)
    click(grid, 4, CTRL)
    click(grid, 2, CTRL)
    assert grid.selection == (0, 2, 4)
    assert grid.selected == 2
    assert grid.status_text() == "pack.zip/2.png"
    corners = [QPoint(x + 1, y + 1) for x, y, _, _ in table.rects]
    assert [index for index, corner in enumerate(corners) if ringed(grid, corner)] == [0, 2, 4]

    click(grid, 2, CTRL)
    assert grid.selection == (0, 4)
    assert grid.selected == 4
    assert told == [0, 4, 2, 4]

    click(grid, 4)
    assert grid.selection == (4,)
    click(grid, 4)
    assert grid.selection == ()
    assert grid.selected is None


def test_shift_click_takes_the_range_from_where_the_selection_started(grid: ContentImagesView) -> None:
    """In browse order, across groups, either way; the start stays for the next one.

    **Test steps:**

    * with nothing selected, Shift+click 2 and verify it alone is selected
    * Shift+click 5, then 1, and verify each range and its current image
    """
    click(grid, 2, SHIFT)
    assert grid.selection == (2,)

    click(grid, 5, SHIFT)
    assert grid.selection == (2, 3, 4, 5)
    assert grid.selected == 5
    click(grid, 1, SHIFT)
    assert grid.selection == (1, 2)
    assert grid.selected == 1


def test_a_range_takes_a_collapsed_group_whole(grid: ContentImagesView, qtbot: QtBot) -> None:
    """A collapsed group is one item: crossed or clicked, all its images are selected, and its banner has the ring.

    **Test steps:**

    * collapse the middle group, click 2 and Shift+click 5; verify the group's images are in
    * verify the banner's ring, and that the expanded groups' banners have none
    * click 2 and Shift+click the collapsed banner; verify the group is the end of the range, still collapsed
    """
    collapse(qtbot, grid, MIDDLE)
    edge = QPoint(1, banner_point(grid, MIDDLE).y())
    assert not ringed(grid, edge)

    click(grid, 2)
    click(grid, 5, SHIFT)
    assert grid.selection == (2, 3, 4, 5)
    assert ringed(grid, edge)
    assert not ringed(grid, QPoint(1, banner_point(grid, FIRST).y()))

    click(grid, 2)
    click_banner(grid, MIDDLE, SHIFT)
    assert grid.selection == (2, 3, 4)
    assert grid.selected == 4
    assert grid.collapsed == {MIDDLE}


def test_shift_click_on_a_banner_above_ends_at_its_first_image(grid: ContentImagesView) -> None:
    """The far end of a range is current, whichever way it was taken.

    **Test steps:**

    * click 6 and Shift+click the first group's banner
    * verify everything from the group's first image is selected, and that image is current
    """
    click(grid, 6)
    click_banner(grid, FIRST, SHIFT)

    assert grid.selection == (0, 1, 2, 3, 4, 5, 6)
    assert grid.selected == 0
    assert grid.collapsed == frozenset()


def test_a_range_begun_on_a_banner_starts_at_its_first_image(grid: ContentImagesView) -> None:
    """With nothing selected the group is the whole range, and the next one still has all of it.

    **Test steps:**

    * Shift+click the first group's banner, then image 4
    * verify the group, then everything from its first image on
    """
    click_banner(grid, FIRST, SHIFT)
    assert grid.selection == (0, 1, 2)
    assert grid.selected == 2
    click(grid, 4, SHIFT)
    assert grid.selection == (0, 1, 2, 3, 4)


@mark.parametrize("modifiers", [CTRL, SHIFT])
def test_a_banner_selects_nothing_while_the_previews_are_hidden(
    grid: ContentImagesView, modifiers: Qt.KeyboardModifier
) -> None:
    """Nothing would show it.

    **Test steps:**

    * hide the previews and click a banner with Ctrl or Shift
    * verify nothing is selected and no group collapsed
    """
    grid.set_previews_visible(False)
    click_banner(grid, FIRST, modifiers)
    assert grid.selection == ()
    assert grid.collapsed == frozenset()


@mark.parametrize("collapsed", [False, True])
def test_ctrl_click_on_a_banner_adds_its_group_or_takes_it_out(
    grid: ContentImagesView, qtbot: QtBot, collapsed: bool
) -> None:
    """All of a group that is not all selected is added, and a group that is goes; the fold is left alone.

    **Test steps:**

    * with the middle group expanded or collapsed, click 0 and, expanded, Ctrl+click 4, one of the group's
    * Ctrl+click its banner and verify the whole group is added, its first image current
    * Ctrl+click it again and verify the group is out, and the fold as it was
    """
    if collapsed:
        collapse(qtbot, grid, MIDDLE)
    click(grid, 0)
    if not collapsed:
        click(grid, 4, CTRL)

    click_banner(grid, MIDDLE, CTRL)
    assert grid.selection == (0, 3, 4)
    assert grid.selected == 3
    click_banner(grid, MIDDLE, CTRL)
    assert grid.selection == (0,)
    assert grid.selected == 0
    assert grid.collapsed == ({MIDDLE} if collapsed else frozenset())


def test_a_plain_click_on_a_banner_clears_the_selection_both_ways(grid: ContentImagesView, qtbot: QtBot) -> None:
    """Collapsing or expanding a group starts the selection over, whichever group it was in.

    **Test steps:**

    * select an image of the first group and one of the last, click the middle banner, and verify nothing is selected
    * add the collapsed group, click its banner, and verify it expanded with nothing selected
    """
    click(grid, 0)
    click(grid, 6, CTRL)
    before = grid.layout_table
    click_banner(grid, MIDDLE)
    assert grid.collapsed == {MIDDLE}
    assert grid.selection == ()
    qtbot.waitUntil(lambda: grid.layout_table is not before)

    click_banner(grid, MIDDLE, CTRL)
    assert grid.selection == (3, 4)
    click_banner(grid, MIDDLE)
    assert grid.collapsed == frozenset()
    assert grid.selection == ()


def test_shift_and_the_arrows_move_the_end_of_the_range(grid: ContentImagesView, qtbot: QtBot) -> None:
    """The range grows and shrinks from where it started, over collapsed groups too; a plain arrow selects one again.

    **Test steps:**

    * collapse the middle group and click 1; press Shift+Right twice and verify the group was taken in passing
    * press Shift+Left and verify the range is back to 2
    * press Shift+Down and Shift+Up and verify the range reached the row below and came back
    * press Right and verify one image is selected; press Esc and verify none is
    """
    collapse(qtbot, grid, MIDDLE)
    click(grid, 1)

    QTest.keyClick(grid, Qt.Key.Key_Right, SHIFT)
    assert grid.selection == (1, 2)
    QTest.keyClick(grid, Qt.Key.Key_Right, SHIFT)
    assert grid.selection == (1, 2, 3, 4, 5)
    assert grid.selected == 5
    QTest.keyClick(grid, Qt.Key.Key_Left, SHIFT)
    assert grid.selection == (1, 2)

    QTest.keyClick(grid, Qt.Key.Key_Left, SHIFT)
    QTest.keyClick(grid, Qt.Key.Key_Down, SHIFT)
    assert grid.selected is not None and grid.selected >= 5
    assert grid.selection == tuple(range(1, grid.selected + 1))
    QTest.keyClick(grid, Qt.Key.Key_Up, SHIFT)
    assert grid.selection == (1,)

    QTest.keyClick(grid, Qt.Key.Key_Right, SHIFT)
    QTest.keyClick(grid, Qt.Key.Key_Right)
    assert grid.selection == (5,)
    QTest.keyClick(grid, Qt.Key.Key_Right, SHIFT)
    QTest.keyClick(grid, Qt.Key.Key_Escape)
    assert grid.selection == ()


@mark.parametrize(
    ("key", "reached"),
    [(Qt.Key.Key_Left, 2), (Qt.Key.Key_Right, 5), (Qt.Key.Key_Up, 0), (Qt.Key.Key_Down, 5)],
)
def test_an_arrow_leaves_a_collapsed_group_for_the_nearest_image_shown(
    grid: ContentImagesView, qtbot: QtBot, key: Qt.Key, reached: int
) -> None:
    """The current image may be one that is not shown; the arrows go on from its place, not from the first image.

    **Test steps:**

    * collapse the middle group, add it by its banner, and press an arrow
    * verify the image selected is the nearest shown that way
    """
    collapse(qtbot, grid, MIDDLE)
    click_banner(grid, MIDDLE, CTRL)
    assert grid.selected == 3

    QTest.keyClick(grid, key)

    assert grid.selection == (reached,)


def test_the_range_scrolls_its_end_into_view(
    view: ContentImagesView, content_model: ContentImagesModel, qtbot: QtBot
) -> None:
    """A range taken past the bottom by the keyboard brings its end on screen, as a plain arrow does.

    **Test steps:**

    * over a pack taller than the grid, select the first image and press Shift+Down until the last row
    * verify the grid scrolled to the end of the range
    """
    content_model.set_entries([entry(PACK, f"{index}.png", WIDE) for index in range(30)], REHU_DIRECTORY)
    qtbot.waitUntil(lambda: view.layout_table is not None and len(view.layout_table.rows) > 1)
    view.set_selected(0)

    for _ in range(40):  # more than there are rows: past the last one nothing changes
        QTest.keyClick(view, Qt.Key.Key_Down, SHIFT)

    table = view.layout_table
    assert table is not None
    *_, last = table.rows
    assert view.selected is not None and view.selected >= last.first
    qtbot.waitUntil(lambda: view.verticalScrollBar().value() == view.verticalScrollBar().maximum())


def test_select_all_takes_the_whole_pack(grid: ContentImagesView, qtbot: QtBot) -> None:
    """Collapsed groups too; the current image stays, and nothing scrolls. Where no image is shown there is none to
    select.

    **Test steps:**

    * collapse the middle group, click 2, and select all
    * verify all eight images, 2 still current
    * hide the previews, clear the selection, select all again, and verify nothing is selected
    """
    collapse(qtbot, grid, MIDDLE)
    click(grid, 2)
    grid.select_all()
    assert grid.selection == tuple(range(8))
    assert grid.selected == 2

    grid.set_previews_visible(False)
    grid.set_selected(None)
    grid.select_all()
    assert grid.selection == ()


def test_select_all_before_the_first_pack_selects_nothing(
    view: ContentImagesView, content_model: ContentImagesModel
) -> None:
    """There is no image to see yet, so none to select.

    **Test steps:**

    * give a grid new entries and select all before they are packed
    * verify nothing is selected
    """
    content_model.set_entries([entry(PACK, "a.png")], REHU_DIRECTORY)
    view.select_all()
    assert view.selection == ()


def test_ctrl_a_is_the_grids_alone(grid: ContentImagesView, qtbot: QtBot) -> None:
    """The key selects every image with the grid focused, and a text field's own text in a text field.

    **Test steps:**

    * put the grid and a line edit in one active window
    * press Ctrl+A in the line edit and verify its text is selected and no image
    * press it in the grid and verify every image is
    """
    window = QMainWindow()
    qtbot.addWidget(window)
    holder = QWidget()
    layout = QVBoxLayout(holder)
    field = QLineEdit("some text")
    for widget in (grid, field):
        layout.addWidget(widget)
    window.setCentralWidget(holder)
    window.resize(1000, 900)
    window.show()
    window.activateWindow()
    qtbot.waitActive(window)
    (action,) = [action for action in grid.actions() if action is not grid.copy_action]
    assert action.shortcuts() == QKeySequence.keyBindings(QKeySequence.StandardKey.SelectAll)
    assert SELECT_ALL_IMAGES.focus_group == "content_images"

    try:
        field.setFocus()
        qtbot.waitUntil(field.hasFocus)
        field.deselect()
        QTest.keyClick(field, Qt.Key.Key_A, CTRL)
        assert field.selectedText() == "some text"
        assert grid.selection == ()

        grid.setFocus()
        qtbot.waitUntil(grid.hasFocus)
        QTest.keyClick(grid, Qt.Key.Key_A, CTRL)
        assert grid.selection == tuple(range(8))
    finally:
        # the grid is the fixture's, closed by qtbot at teardown: give it back before the window takes it along
        grid.setParent(None)


def test_a_right_click_keeps_a_selection_it_lands_on(grid: ContentImagesView, monkeypatch: MonkeyPatch) -> None:
    """The menu acts on the selection: one clicked inside it stays, and an image outside it becomes it.

    **Test steps:**

    * with the menu recorded, select 0 and 2, and right-click 0, then 1
    * verify both were still selected at the first, and 1 alone at the second
    """
    monkeypatch.setattr("rehuco_agent.documents.content_images.content_images_view.QMenu", RecordingMenu)
    RecordingMenu.shown = []
    click(grid, 0)
    click(grid, 2, CTRL)
    viewport = grid.viewport()

    for index, selection in ((0, (0, 2)), (1, (1,))):
        point = center_of(grid, index)
        QApplication.sendEvent(
            viewport, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, viewport.mapToGlobal(point))
        )
        assert grid.selection == selection
    assert len(RecordingMenu.shown) == 2


def test_a_double_click_leaves_the_image_it_opens_alone_selected(grid: ContentImagesView, qtbot: QtBot) -> None:
    """Opening an image starts the selection over, as a plain click does.

    **Test steps:**

    * select three images and double-click one of them
    * verify it was opened, and is the only one selected
    """
    for index in (0, 1, 2):
        click(grid, index, CTRL)
    opened: list[int] = []
    grid.image_activated.connect(opened.append)

    click(grid, 1)
    qtbot.mouseDClick(grid.viewport(), Qt.MouseButton.LeftButton, pos=center_of(grid, 1))
    qtbot.mouseRelease(grid.viewport(), Qt.MouseButton.LeftButton, pos=center_of(grid, 1))

    assert opened == [1]
    assert grid.selection == (1,)
