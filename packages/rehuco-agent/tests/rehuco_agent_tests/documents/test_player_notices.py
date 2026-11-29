"""Tests for what the player's banner says and does with its notices: which can be dismissed, and what is logged (#709).

What each notice says, and when, is ``test_player_view``'s and ``test_player_view_controls``'. The Qt Multimedia player
is a real one with its playing methods patched (``player_view_support``).
"""

import logging
from collections.abc import Callable, Hashable
from typing import Final, override

from borco_core.logging import LogScope
from borco_pyside.widgets import MessageBanner
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from pytest import LogCaptureFixture, mark, param
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.documents import player_engine
from rehuco_agent.documents.player_format_notes import INTERLACED_NOTICE
from rehuco_agent.documents.player_notices import PlayerNotices
from rehuco_agent.documents.player_view import (
    ERROR_NOTICE,
    LIST_ERROR_NOTICE,
    MISSING_NOTICE,
    NO_VIDEOS_NOTICE,
    VLC_FALLBACK_TEMPLATE,
    PlayerView,
)
from rehuco_agent.settings.videos_settings import VLC_PLAYER, shared_videos_settings
from rehuco_core import VideoFormat, VlcLibrary

from .player_view_support import (  # pylint: disable=unused-import
    RECORD,
    Listing,
    banner_of,
    fixture_coordinator,  # noqa: F401
    fixture_listing,  # noqa: F401
    fixture_media,  # noqa: F401
    fixture_model,  # noqa: F401
    fixture_progress,  # noqa: F401
    fixture_recorder,  # noqa: F401
    fixture_view,  # noqa: F401
    notices,
    player_of,
    start_playing,
)

LOGGER: Final = "rehuco_agent.logged_banner"
"""The logger every banner's record is written to."""

VLC_REASON: Final = "No VLC is set up on the Tools page."
"""Why the VLC chosen in these tests cannot be loaded."""

type Cause = Callable[[PlayerView, Listing, MockerFixture], None]
"""What brings a notice up on a view."""


def fail_listing(view: PlayerView, listing: Listing, mocker: MockerFixture) -> None:
    """Have listing the tutorial's videos fail, and load the last video.

    :param view: the view.
    :param listing: the listing tables.
    :param mocker: pytest-mock fixture, unused.
    """
    del mocker
    listing.listed.side_effect = OSError("share gone")
    view.load_last()


def jump_to_a_missing_video(view: PlayerView, listing: Listing, mocker: MockerFixture) -> None:
    """Jump to a video the tutorial does not have.

    :param view: the view.
    :param listing: the listing tables, unused.
    :param mocker: pytest-mock fixture, unused.
    """
    del listing, mocker
    view.jump("gone.mp4")


def fail_playing(view: PlayerView, listing: Listing, mocker: MockerFixture) -> None:
    """Play a video and have the player report an error.

    :param view: the view.
    :param listing: the listing tables, unused.
    :param mocker: pytest-mock fixture, unused.
    """
    del listing, mocker
    player = start_playing(view)
    player.errorOccurred.emit(player.Error.ResourceError, "no codec")


def play_an_interlaced_video(view: PlayerView, listing: Listing, mocker: MockerFixture) -> None:
    """Play a video whose format reads as interlaced.

    :param view: the view.
    :param listing: the listing tables.
    :param mocker: pytest-mock fixture, unused.
    """
    del mocker
    listing.formats["01.mp4"] = VideoFormat("AVC", interlaced=True)  # pylint: disable=unsupported-assignment-operation  # astroid misreads the Listing field
    view.jump("01.mp4")


def list_no_videos(view: PlayerView, listing: Listing, mocker: MockerFixture) -> None:
    """List a tutorial with no videos, and load the last video.

    :param view: the view.
    :param listing: the listing tables.
    :param mocker: pytest-mock fixture, unused.
    """
    del mocker
    listing.keys.clear()
    view.load_last()


def play_with_vlc_unloadable(view: PlayerView, listing: Listing, mocker: MockerFixture) -> None:
    """Choose VLC while its library cannot be loaded, and play a video, which Qt then plays.

    :param view: the view.
    :param listing: the listing tables, unused.
    :param mocker: pytest-mock fixture.
    """
    del listing
    shared_videos_settings().player = VLC_PLAYER
    mocker.patch.object(player_engine, "shared_vlc_library", return_value=VlcLibrary.unavailable(VLC_REASON))
    view.jump("01.mp4")


def row_widgets(banner: MessageBanner) -> list[MessageBanner.RowWidget]:
    """The banners a strip shows on screen.

    :param banner: the strip.
    :returns: its row widgets.
    """
    return banner.findChildren(MessageBanner.RowWidget)


@mark.parametrize(
    ("cause", "text"),
    [
        param(fail_listing, f"{LIST_ERROR_NOTICE} share gone", id="the list failed"),
        param(jump_to_a_missing_video, MISSING_NOTICE, id="the video is gone"),
        param(fail_playing, f"{ERROR_NOTICE} no codec", id="the video failed"),
    ],
)
def test_a_notice_of_an_outcome_is_dismissed_by_its_button(
    view: PlayerView, listing: Listing, mocker: MockerFixture, cause: Cause, text: str
) -> None:
    """**Test steps:**

    * bring up a notice of an outcome: the list, or the video, that failed
    * verify its banner is dismissible
    * click the banner's dismiss button
    * verify the notice is gone
    """
    cause(view, listing, mocker)
    banner = banner_of(view)
    assert [(row.text, row.dismissible) for row in banner.rows] == [(text, True)]
    (widget,) = row_widgets(banner)
    button = widget.dismiss_button
    assert button is not None and button.isVisible()

    QTest.mouseClick(button, Qt.MouseButton.LeftButton)

    assert notices(view) == []


@mark.parametrize(
    ("cause", "text"),
    [
        param(play_an_interlaced_video, INTERLACED_NOTICE, id="interlaced"),
        param(list_no_videos, NO_VIDEOS_NOTICE, id="no videos"),
        param(play_with_vlc_unloadable, VLC_FALLBACK_TEMPLATE.format(reason=VLC_REASON), id="vlc fallback"),
    ],
)
def test_a_notice_of_a_state_has_no_dismiss_button(
    view: PlayerView, listing: Listing, mocker: MockerFixture, cause: Cause, text: str
) -> None:
    """A notice about the video or the tutorial stands as long as its cause does.

    **Test steps:**

    * bring up a notice of a state: an interlaced video, a tutorial with no videos, VLC that cannot be loaded
    * verify its banner is not dismissible and has no dismiss button
    """
    cause(view, listing, mocker)

    banner = banner_of(view)
    assert [(row.text, row.dismissible) for row in banner.rows] == [(text, False)]
    (widget,) = row_widgets(banner)
    assert widget.dismiss_button is None


def test_each_notice_is_logged_once_as_it_appears(
    view: PlayerView, listing: Listing, mocker: MockerFixture, caplog: LogCaptureFixture
) -> None:
    """**Test steps:**

    * play an interlaced video
    * verify its notice was logged, at WARNING, in its exact words
    * have the player report an error, twice, which shows the strip again each time
    * verify the error's notice was logged once more, at WARNING, in its exact words, and the interlaced one not again
    """
    caplog.set_level(logging.WARNING, logger=LOGGER)

    play_an_interlaced_video(view, listing, mocker)
    assert [(record.levelno, record.getMessage()) for record in caplog.records] == [
        (logging.WARNING, INTERLACED_NOTICE)
    ]
    caplog.clear()
    player = player_of(view)

    player.errorOccurred.emit(player.Error.ResourceError, "no codec")
    player.errorOccurred.emit(player.Error.ResourceError, "no codec")

    assert notices(view) == [INTERLACED_NOTICE, f"{ERROR_NOTICE} no codec"]
    assert [(record.levelno, record.getMessage()) for record in caplog.records] == [
        (logging.WARNING, f"{ERROR_NOTICE} no codec")
    ]


class ScopeRecorder(logging.Handler):
    """Keeps the scopes each record was written under, read while it is written -- the only moment they can be."""

    def __init__(self) -> None:
        super().__init__()
        self.scopes: list[tuple[Hashable, ...]] = []

    @override
    def emit(self, record: logging.LogRecord) -> None:
        """Keep the record's scopes.

        :param record: the record being written.
        """
        self.scopes.append(LogScope.of(record))


def test_a_notice_is_a_record_about_the_players_document(
    view: PlayerView, listing: Listing, mocker: MockerFixture
) -> None:
    """A player's notice is written under its document's path, so that document's own log shows it too.

    **Test steps:**

    * record the scopes of what the banners' logger writes
    * play an interlaced video
    * verify its notice was written under the document's path
    """
    recorder = ScopeRecorder()
    logger = logging.getLogger(LOGGER)
    logger.addHandler(recorder)
    try:
        play_an_interlaced_video(view, listing, mocker)
    finally:
        logger.removeHandler(recorder)

    assert recorder.scopes == [(RECORD,)]


def test_dismissing_a_notice_no_longer_shown_changes_nothing(qtbot: QtBot) -> None:
    """A dismiss for a notice already gone -- the video changed meanwhile -- leaves the banner as it is.

    **Test steps:**

    * show one notice on a fresh banner
    * dismiss another text
    * verify the notice still stands
    """
    banner = MessageBanner()
    qtbot.addWidget(banner)
    player_notices = PlayerNotices(banner, banner)
    player_notices.add(INTERLACED_NOTICE)

    player_notices.dismiss("a notice no longer shown")

    assert [row.text for row in banner.rows] == [INTERLACED_NOTICE]
