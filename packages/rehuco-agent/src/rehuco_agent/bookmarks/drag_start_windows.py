"""Starting a drag from a menu inside a menu, on Windows ([[plugins#bookmarks]], #784).

Windows-only: imported inside an ``if sys.platform == "win32":`` branch.
"""

import ctypes
from ctypes import wintypes
from typing import Final

WM_MOUSEMOVE: Final = 0x0200
MK_LBUTTON: Final = 0x0001


class NativeDragStart:  # pylint: disable=too-few-public-methods
    """Lets Qt start a drag wherever the pointer is.

    Before it hands a drag to the system, Qt (6.11) waits for a mouse move sent to one window: the one under the
    pointer if that holds the mouse, else the one with the keyboard focus. With menus open the first popup holds the
    mouse, so over a menu inside it Qt waits on the main window, which gets no move while a popup is open: the
    application hangs. A move posted to both windows ends the wait in either case.
    """

    @staticmethod
    def wake() -> None:
        """Post the mouse move Qt waits for, the left button down, to the window that holds the mouse and to the one
        with the focus. Called just before ``QDrag.exec``."""
        user32 = ctypes.windll.user32
        user32.GetCapture.restype = wintypes.HWND
        user32.GetFocus.restype = wintypes.HWND
        user32.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
        user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        pointer = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pointer))
        for window in dict.fromkeys((user32.GetCapture(), user32.GetFocus())):
            if window:
                inside = wintypes.POINT(pointer.x, pointer.y)
                user32.ScreenToClient(window, ctypes.byref(inside))
                place = (inside.y & 0xFFFF) << 16 | (inside.x & 0xFFFF)
                user32.PostMessageW(window, WM_MOUSEMOVE, MK_LBUTTON, place)
