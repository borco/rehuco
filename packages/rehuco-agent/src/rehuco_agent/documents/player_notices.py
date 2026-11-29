"""What the player's banner says about the video it shows ([[plugins#in-app-player]], #317, #580)."""

from collections.abc import Callable, Hashable
from typing import Final

from borco_pyside.widgets import MessageBanner, MessageBannerSeverity
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QAction
from rehuco_core import EXTERNAL_TOOLS, FFMPEG_LIBRARIES_TOOL

from ..logged_banner import LoggedBanner, Notice
from ..playback_libraries import shared_playback_libraries

AV1_NOTICE: Final = (
    "This video is AV1, and this computer's graphics hardware does not seem to decode it: the sound plays but there "
    "is no picture."
)
AV1_LIBRARIES_HINT: Final = " An external FFmpeg's libraries with the dav1d decoder would play it."
TOOLS_ACTION_TEXT: Final = "Set up in Tools"


class PlayerNotices(QObject):
    """The warnings the player shows for the video selected: added as they are found, cleared with the video.

    A notice ending in :data:`AV1_LIBRARIES_HINT` carries the one remedy a row offers, a button to the Tools page,
    whose press is :attr:`tools_requested`. The same action serves every such row, as the banner asks
    (:class:`~borco_pyside.widgets.MessageBannerRow`).

    Each notice is written to the log as it appears, as a record about the document the player belongs to, and kept
    in the window's log while it stands (#709). One that is an outcome -- the list or the video that failed -- can be
    dismissed; one about the video itself goes with it.

    :param banner: the strip the notices are shown in.
    :param parent: optional Qt parent.
    :param scope: what a notice written now is about ([[appendices.logging#scopes]]): the document's path, read at
        each write since a rename changes it; ``None`` for a player about nothing in particular.
    """

    tools_requested = Signal()
    """The user asked to set up the FFmpeg libraries an AV1 video needs; the window above opens the Tools page."""

    def __init__(
        self,
        banner: MessageBanner,
        parent: QObject | None = None,
        scope: Callable[[], Hashable | None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.__logged_banner: Final = LoggedBanner.for_window(banner, scope)
        self.__texts: Final[list[str]] = []
        self.__dismissible: Final[set[str]] = set()
        """The notices the reader may send away: outcomes, rather than facts about the video."""
        self.__tools_action: Final = QAction(TOOLS_ACTION_TEXT, self)
        self.__tools_action.triggered.connect(self.tools_requested)

    def add(self, text: str, *, dismissible: bool = False) -> None:
        """Add a warning, once.

        :param text: what it says.
        :param dismissible: whether the reader may send it away: an outcome -- the list or the video that failed --
            rather than a fact about the video that stands as long as it is shown.
        """
        if text not in self.__texts:
            self.__texts.append(text)
            if dismissible:
                self.__dismissible.add(text)
            self.__show()

    def dismiss(self, text: str) -> None:
        """Take one warning down at the reader's word: its banner's ``[x]`` (#709).

        :param text: what it says.
        """
        if text in self.__texts:
            self.__texts.remove(text)
            self.__dismissible.discard(text)
            self.__show()

    def add_av1(self) -> None:
        """Say why an AV1 video that plays shows nothing, with the libraries as the remedy where they can still be set
        up for this run: the tool exists here, and this run is not already using it."""
        offers = FFMPEG_LIBRARIES_TOOL.ID in EXTERNAL_TOOLS and shared_playback_libraries().loaded_from is None
        self.add(AV1_NOTICE + (AV1_LIBRARIES_HINT if offers else ""))

    def clear(self) -> None:
        """Show nothing: the video changed, or went."""
        self.__texts.clear()
        self.__dismissible.clear()
        self.__show()

    def __show(self) -> None:
        """Put the warnings on the banner, or empty it."""
        self.__logged_banner.show(
            [
                Notice(
                    MessageBannerSeverity.WARNING,
                    text,
                    self.__tools_action if text.endswith(AV1_LIBRARIES_HINT) else None,
                    dismiss=(lambda text=text: self.dismiss(text)) if text in self.__dismissible else None,
                )
                for text in self.__texts
            ]
        )
