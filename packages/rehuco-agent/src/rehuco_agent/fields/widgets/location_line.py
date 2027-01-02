"""One line of middle-elided text that is itself the link revealing the location (#621): how the location
reads in the Main Viewer and the Main Editor ([[plugins#field-toolkit]]).
"""

from pathlib import Path
from typing import override

from borco_pyside.widgets import ElidedLabel
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction, QColor, QContextMenuEvent, QGuiApplication
from PySide6.QtWidgets import QMenu, QWidget

from ...copied_paths import CopiedPath, quoted_paths
from ..colors import WARNING_COLOR


class LocationLine(ElidedLabel):
    """The location text, cut in the middle to fit (`ElidedLabel`'s default, which suits a path), drawn as a link
    while there is something to open.

    The link is underlined in the palette's link color, which `ElidedLabel` re-draws on a palette change,
    so a live theme toggle reaches it. Clicking it emits :attr:`open_requested`; this widget reveals
    nothing itself, its owner decides what "open" means. While :meth:`set_openable` is ``False`` -- a
    document with no local path has nothing to reveal -- the text is plain and nothing is clickable.

    **Its context menu is its own** (#760), never Qt's link menu: one *Copy path*, which puts the full
    location (:meth:`set_path`) on the clipboard in double quotes, as a browser's *Copy paths* writes it
    (#646). It is enabled while the text is a link.

    :param parent: optional Qt parent; first, as a ``.ui`` file's widgets are made.
    :param hint: the tooltip's second line, naming what a click does.
    """

    open_requested = Signal()

    def __init__(self, parent: QWidget | None = None, *, hint: str = "") -> None:
        super().__init__(parent, rich=True)
        self.__hint = hint
        self.__text = ""
        self.__openable = False
        self.__warning = False
        self.__path = ""
        self.__copy_path_action = QAction("Copy path", self)
        self.__copy_path_action.setEnabled(False)
        self.__copy_path_action.triggered.connect(self.__copy_path)
        self.linkActivated.connect(lambda _href: self.open_requested.emit())

    @property
    def copy_path_action(self) -> QAction:
        """Puts the full location on the clipboard, quoted; enabled while there is something to open (#760)."""
        return self.__copy_path_action

    def set_hint(self, hint: str) -> None:
        """Name what a click does, for a line made by a ``.ui`` file.

        :param hint: the tooltip.
        """
        self.__hint = hint
        self.__render()

    def set_path(self, path: str) -> None:
        """Name the full location *Copy path* copies, which the shown text need not be: the editor shows only
        the record's name.

        :param path: the location, in the system's separators; empty for none.
        """
        self.__path = path
        self.__render()

    def set_location(self, text: str) -> None:
        """Show ``text`` as the elided location, a link while openable.

        :param text: the full, un-elided text; empty for none.
        """
        self.__text = text
        self.__render()

    @override
    def set_text(self, text: str, href: str = "", hint: str = "", tooltip: str = "") -> None:
        """:meth:`set_location`; the link target and the hint are this line's own, so a caller's are ignored.

        :param text: the full, un-elided text; empty for none.
        :param href: ignored.
        :param hint: ignored.
        :param tooltip: ignored.
        """
        self.set_location(text)

    def set_openable(self, openable: bool) -> None:
        """Make the text a link, or plain text again.

        :param openable: whether there is something to open.
        """
        self.__openable = openable
        self.__render()

    def set_warning(self, warning: bool) -> None:
        """Draw the text in the warning color, plain or link; through the markup, never a stylesheet or a
        palette, so a theme change keeps reaching the label (`ElidedLabel.link_color`).

        :param warning: whether to warn.
        """
        self.__warning = warning
        self.__render()

    @override
    def link_color(self) -> QColor:
        return QColor(WARNING_COLOR) if self.__warning else super().link_color()

    @override
    def text_color(self) -> QColor | None:
        return QColor(WARNING_COLOR) if self.__warning else None

    @override
    def contextMenuEvent(self, ev: QContextMenuEvent) -> None:  # noqa: N802
        menu = QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.addAction(self.__copy_path_action)
        menu.popup(ev.globalPos())

    def __copy_path(self) -> None:
        """Put the full location on the clipboard, quoted."""
        clipboard = QGuiApplication.clipboard()
        # optional in the binding, never absent in a running GUI application
        if clipboard is not None:  # pragma: no branch
            clipboard.setText(quoted_paths([CopiedPath(Path(self.__path))]))

    def __render(self) -> None:
        """Hand the text to the label, with the link target while openable and there is text."""
        link = self.__openable and bool(self.__text)
        self.__copy_path_action.setEnabled(link and bool(self.__path))
        ElidedLabel.set_text(self, self.__text, href="#open" if link else "", hint=self.__hint)
