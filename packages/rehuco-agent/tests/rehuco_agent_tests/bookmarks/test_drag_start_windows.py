"""Tests for NativeDragStart: the mouse move posted before a drag starts (#784)."""

import ctypes

from pytest import mark
from pytest_mock import MockerFixture


@mark.windows
@mark.parametrize(
    "holds_mouse, has_focus, expected",
    [(11, 22, [11, 22]), (11, 11, [11]), (None, 22, [22]), (None, None, [])],
    ids=["two windows", "one window", "no window holds the mouse", "none"],
)
def test_a_move_is_posted_to_the_window_with_the_mouse_and_the_one_with_the_focus(
    mocker: MockerFixture, holds_mouse: int | None, has_focus: int | None, expected: list[int]
) -> None:
    """**Test steps:**

    * have one window hold the mouse and another, the same or none the focus
    * verify each gets one mouse move with the left button down
    """
    # pylint: disable-next=import-outside-toplevel
    from rehuco_agent.bookmarks.drag_start_windows import MK_LBUTTON, WM_MOUSEMOVE, NativeDragStart

    user32 = mocker.patch.object(ctypes, "windll").user32
    user32.GetCapture.return_value = holds_mouse
    user32.GetFocus.return_value = has_focus

    NativeDragStart.wake()

    posted = [call.args for call in user32.PostMessageW.call_args_list]
    assert [(window, message, keys) for window, message, keys, _place in posted] == [
        (window, WM_MOUSEMOVE, MK_LBUTTON) for window in expected
    ]
